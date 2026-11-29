from unittest import TestCase
from unittest.mock import patch
from time import perf_counter
from mistletoe import core_tokens, markdown
from mistletoe.core_tokens import (MatchObj, Delimiter, follows, shift_whitespace,
        is_control_char, deactivate_delimiters, preceded_by, succeeded_by)


class CountedList(list):
    """A list that counts the items it copies, shifts or searches in C."""

    def __init__(self, items):
        super().__init__(items)
        self.moved = 0

    def __getitem__(self, index):
        item = super().__getitem__(index)
        if isinstance(index, slice):
            self.moved += len(item)
        return item

    def __delitem__(self, index):
        # Every item after the ones deleted moves down; an empty slice moves none.
        if isinstance(index, slice):
            start, stop = index.indices(len(self))[:2]
        else:
            start = index % len(self)
            stop = start + 1
        if stop > start:
            self.moved += len(self) - stop
        super().__delitem__(index)

    def remove(self, value):
        self.moved += len(self)
        super().remove(value)


def emphasis_work(source):
    """The delimiters that the lists process_emphasis is handed for `source`
    copy, shift or search in C, counted rather than timed."""
    real = core_tokens.process_emphasis
    moved = 0

    def process_emphasis(string, stack_bottom, delimiters, matches):
        nonlocal moved
        handed = CountedList(delimiters)
        try:
            real(string, stack_bottom, handed, matches)
        finally:
            delimiters[:] = handed
            moved += handed.moved

    with patch.object(core_tokens, 'process_emphasis', process_emphasis):
        core_tokens.find_core_tokens(source, None)
    return moved


class TestCoreTokens(TestCase):
    def test_balanced_brackets_complete_promptly(self):
        source = '[' * 31000 + ']' * 31000
        for reference in ('', '\n\n[ref]: /url\n'):
            with self.subTest(reference=bool(reference)):
                start = perf_counter()
                rendered = markdown(source + reference)
                self.assertLess(perf_counter() - start, 5)
                self.assertEqual(rendered, '<p>{}</p>\n'.format(source))

    def test_reference_links_with_nested_brackets(self):
        source = '[ref] [[ref]] [a][ref] [ref][]\n\n[ref]: /url\n'
        self.assertEqual(
            markdown(source),
            '<p><a href="/url">ref</a> [<a href="/url">ref</a>] '
            '<a href="/url">a</a> <a href="/url">ref</a></p>\n',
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

    def test_emphasis_takes_linear_work(self):
        # Copying or shifting the delimiters still to come at every closer makes the work at 2n
        # four times that at n.
        shapes = [
            ('pairs', lambda n: '*a* ' * n),
            ('nested', lambda n: '*a ' * n + 'b' + ' a*' * n),
            ('closers', lambda n: 'a* ' * n),
            ('pairs in a link', lambda n: '[' + '*a* ' * n + '](b)'),
        ]
        n = 1000
        for name, shape in shapes:
            with self.subTest(name):
                self.assertLess(emphasis_work(shape(2 * n)), 3 * emphasis_work(shape(n)))

    def test_emphasis_pairs_as_commonmark_says(self):
        # Each output is what CommonMark gives, and each changes if process_emphasis reads on
        # from the wrong delimiter after a match, keeps a delimiter it should drop, or looks for
        # an opener too far down or outside the link it is processing.
        cases = [
            ('(b)_*__*_', '<p>(b)<em><em>__</em></em></p>\n'),
            ('**a__*[**"', '<p><strong>a__*[</strong>"</p>\n'),
            ('**_*__*', '<p>**_<em>__</em></p>\n'),
            ('a*_[_](b)*', '<p>a*_<a href="b">_</a>*</p>\n'),
            ('*" **"*', '<p>*" *<em>"</em></p>\n'),
            ('[**(b)  ![****__]* [', '<p>[**(b)  ![***<em>__]</em> [</p>\n'),
        ]
        for source, html in cases:
            with self.subTest(source=source):
                self.assertEqual(markdown(source + '\n'), html)

    def test_match_obj_reads_a_text_left_out_from_its_string(self):
        match = MatchObj(0, 5, (1, 4, None), string='*abc*')
        self.assertEqual(match.fields, ((1, 4, 'abc'),))
        self.assertEqual((match.start(1), match.end(1), match.group(1), match.group()), (1, 4, 'abc', 'abc'))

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
