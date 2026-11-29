import sys
import types
from unittest import SkipTest, TestCase
from unittest.mock import patch
from mistletoe import core_tokens, markdown
from mistletoe.core_tokens import (MatchObj, Delimiter, follows, shift_whitespace,
        is_control_char, deactivate_delimiters, preceded_by, succeeded_by)


def code_objects(module):
    """The code objects of a module's functions and methods, nested ones too."""
    found, todo = [], []
    for value in vars(module).values():
        if getattr(value, '__module__', None) != module.__name__:
            continue
        if isinstance(value, types.FunctionType):
            todo.append(value.__code__)
        elif isinstance(value, type):
            todo.extend(f.__code__ for f in vars(value).values()
                        if isinstance(f, types.FunctionType))
    while todo:
        code = todo.pop()
        found.append(code)
        todo.extend(c for c in code.co_consts if isinstance(c, types.CodeType))
    return found


def lines_run(module, call):
    """How many lines of `module` a call runs: the same count on every run."""
    codes = code_objects(module)
    count = 0
    monitoring = getattr(sys, 'monitoring', None)
    if monitoring is None:
        # Python 3.11 has no sys.monitoring, and a tracer of its own would
        # stop another one.
        if sys.gettrace() is not None:
            raise SkipTest('another tracer is running')
        wanted = set(codes)

        def trace(frame, event, arg):
            nonlocal count
            if frame.f_code not in wanted:
                return None
            if event == 'line':
                count += 1
            return trace

        sys.settrace(trace)
        try:
            call()
        finally:
            sys.settrace(None)
        return count

    def line(code, number):
        nonlocal count
        count += 1

    tool = next(tool for tool in range(6) if monitoring.get_tool(tool) is None)
    monitoring.use_tool_id(tool, 'mistletoe test work count')
    try:
        monitoring.register_callback(tool, monitoring.events.LINE, line)
        for code in codes:
            monitoring.set_local_events(tool, code, monitoring.events.LINE)
        call()
    finally:
        for code in codes:
            monitoring.set_local_events(tool, code, 0)
        monitoring.register_callback(tool, monitoring.events.LINE, None)
        monitoring.free_tool_id(tool)
    return count


class CountedPattern:
    """A compiled pattern that counts the characters its calls are handed."""

    def __init__(self, pattern):
        self.pattern = pattern
        self.offered = 0

    def __getattr__(self, name):
        # Whichever of search, match and finditer core_tokens calls: all three
        # take the string and the range to look in.
        method = getattr(self.pattern, name)

        def counted(string, pos=0, endpos=sys.maxsize):
            self.offered += len(string[pos:endpos])
            return method(string, pos, endpos)

        return counted


class CountedList(list):
    """A list that counts the items its slices copy."""

    def __init__(self, items):
        super().__init__(items)
        self.copied = 0

    def __getitem__(self, index):
        item = super().__getitem__(index)
        if isinstance(index, slice):
            self.copied += len(item)
        return item


def work_of(source):
    """The work of rendering `source`, counted rather than timed: the lines of
    core_tokens that run, the characters handed to its code span pattern,
    which a search from every closing bracket made quadratic before 2d404e2,
    and the delimiters copied by slicing the list find_link_image is handed,
    which a walk over a copy would do in C rather than in counted lines."""
    counted = CountedPattern(core_tokens.code_pattern)
    copied = 0
    real = core_tokens.find_link_image

    def find_link_image(string, offset, delimiters, *rest):
        nonlocal copied
        handed = CountedList(delimiters)
        try:
            return real(string, offset, handed, *rest)
        finally:
            delimiters[:] = handed
            copied += handed.copied

    def render():
        # Patched here, inside the count: lines_run reads the module's
        # functions when it starts, and must find the real find_link_image.
        with patch.object(core_tokens, 'code_pattern', counted), \
                patch.object(core_tokens, 'find_link_image', find_link_image):
            markdown(source)

    lines = lines_run(core_tokens, render)
    return lines + counted.offered + copied


class TestCoreTokens(TestCase):
    def test_balanced_brackets_take_linear_work(self):
        # Doubling the brackets doubles the work; a quadratic parse would
        # quadruple it.
        for reference in ('', '\n\n[ref]: /url\n'):
            with self.subTest(reference=bool(reference)):
                small, large = (work_of('[' * n + ']' * n + reference)
                                for n in (1000, 2000))
                self.assertLess(large, 3 * small)
                source = '[' * 31000 + ']' * 31000
                self.assertEqual(markdown(source + reference),
                                 '<p>{}</p>\n'.format(source))

    def test_links_after_unclosed_openers_take_linear_work(self):
        # Every link sets the `[` openers before it inactive, and those stay
        # in the list beside `![` openers and emphasis runs. Going over all of
        # them again for every link would quadruple the work as `n` doubles.
        # Each link also has an unclosed opener of its own just before it.
        # The links are shortcut references, which read nothing after their
        # closing bracket: an inline link reads its destination from a copy of
        # the rest of the string, a separate defect.
        n = 1000
        definition = '\n\n[a]: b\n'
        for before in ('[', '![', '* '):
            with self.subTest(before=before):
                small, large = (
                    work_of('a ' + before * size + (' ' + before + '[a]') * size + definition)
                    for size in (n, 2 * n))
                self.assertLess(large, 3 * small)
                self.assertEqual(
                    markdown('a ' + before * n + (' ' + before + '[a]') * n + definition),
                    '<p>a {}{}</p>\n'.format(
                        before * n, (' ' + before + '<a href="b">a</a>') * n),
                )

    def test_reference_links_with_nested_brackets(self):
        source = '[ref] [[ref]] [a][ref] [ref][]\n\n[ref]: /url\n'
        self.assertEqual(
            markdown(source),
            '<p><a href="/url">ref</a> [<a href="/url">ref</a>] '
            '<a href="/url">a</a> <a href="/url">ref</a></p>\n',
        )

    def test_links_set_every_earlier_link_opener_inactive(self):
        # Both openers below the link, not only the nearest.
        self.assertEqual(
            markdown('[a [x [b](c) ] ](d)'),
            '<p>[a [x <a href="c">b</a> ] ](d)</p>\n',
        )
        # `[x` came after the first link and is set inactive by the second.
        self.assertEqual(
            markdown('[a [b](c) [x [d](e) ](f)'),
            '<p>[a <a href="c">b</a> [x <a href="e">d</a> ](f)</p>\n',
        )
        # An image opener stays active under links.
        self.assertEqual(
            markdown('![a [b](c) [d](e)](f)'),
            '<p><img src="f" alt="a b d" /></p>\n',
        )

    def test_code_spans_inside_and_after_links(self):
        self.assertEqual(
            markdown('[a `inside`](url) `after`'),
            '<p><a href="url">a <code>inside</code></a> <code>after</code></p>\n',
        )
        self.assertEqual(
            markdown('[x](url`skip`) `after`'),
            '<p><a href="url%60skip%60">x</a> <code>after</code></p>\n',
        )
        self.assertEqual(
            markdown('[x](u`v) `good`'),
            '<p><a href="u%60v">x</a> <code>good</code></p>\n',
        )

    def test_match_obj(self):
        match = MatchObj(0, 2, (0, 1, 'a'), (1, 2, 'b'))
        self.assertEqual(match.start(), 0)
        self.assertEqual(match.start(1), 0)
        self.assertEqual(match.start(2), 1)
        self.assertEqual(match.end(), 2)
        self.assertEqual(match.end(1), 1)
        self.assertEqual(match.end(2), 2)
        self.assertEqual(match.group(), 'ab')
        self.assertEqual(match.group(1), 'a')
        self.assertEqual(match.group(2), 'b')

    def test_delimiter(self):
        delimiter = Delimiter(4, 6, 'abcd**')
        self.assertEqual(delimiter.type, '**')
        self.assertEqual(delimiter.number, 2)
        self.assertEqual(delimiter.active, True)
        self.assertEqual(delimiter.start, 4)
        self.assertEqual(delimiter.end, 6)

    def test_delimiter_remove_left(self):
        delimiter = Delimiter(4, 6, 'abcd**')
        self.assertTrue(delimiter.remove(1, left=True))
        self.assertEqual(delimiter.number, 1)
        self.assertEqual(delimiter.start, 5)
        self.assertEqual(delimiter.end, 6)
        self.assertEqual(delimiter.type, '*')

    def test_delimiter_remove_right(self):
        delimiter = Delimiter(4, 6, 'abcd**')
        self.assertTrue(delimiter.remove(1, left=False))
        self.assertEqual(delimiter.number, 1)
        self.assertEqual(delimiter.start, 4)
        self.assertEqual(delimiter.end, 5)
        self.assertEqual(delimiter.type, '*')

    def test_delimiter_remove_right_from_longer_run(self):
        delimiter = Delimiter(4, 8, 'abcd****')
        self.assertTrue(delimiter.remove(1, left=False))
        self.assertEqual(delimiter.number, 3)
        self.assertEqual(delimiter.start, 4)
        self.assertEqual(delimiter.end, 7)
        self.assertEqual(delimiter.type, '***')

    def test_delimiter_remove_empty(self):
        delimiter = Delimiter(4, 6, 'abcd**')
        self.assertFalse(delimiter.remove(2))

    def test_follows(self):
        string = '(foobar)'
        self.assertTrue(follows(string, 6, ')'))
        self.assertFalse(follows(string, 6, '('))
        self.assertFalse(follows(string, 7, ')'))

    def test_shift_whitespace(self):
        string = ' \n\t\rfoo'
        self.assertEqual(shift_whitespace(string, 0), 4)
        self.assertEqual(shift_whitespace('', 0), 0)

    def test_is_control_char(self):
        char = chr(0)
        self.assertTrue(is_control_char(char))
        self.assertFalse(is_control_char('a'))

    def test_deactivate_delimiters(self):
        s = 'abc'
        delimiters = [Delimiter(0, 1, s), Delimiter(1, 2, s), Delimiter(2, 3, s)]
        deactivate_delimiters(delimiters, 2, 'b')
        self.assertTrue(delimiters[0].active)
        self.assertFalse(delimiters[1].active)
        self.assertTrue(delimiters[2].active)

    def test_preceded_by(self):
        whitespace = ' \t\n\r'
        self.assertTrue(preceded_by(1, ' abc', whitespace))
        self.assertTrue(preceded_by(0, 'aabc', whitespace))
        self.assertFalse(preceded_by(1, 'aabc', whitespace))
        self.assertFalse(preceded_by(0, 'aabc', 'abc'))

    def test_succeeded_by(self):
        whitespace = ' \t\n\r'
        self.assertTrue(succeeded_by(3, 'abc ', whitespace))
        self.assertTrue(succeeded_by(4, 'abcc', whitespace))
        self.assertFalse(succeeded_by(3, 'abcc', whitespace))
        self.assertFalse(succeeded_by(4, 'abcc', 'abc'))
