import ast
import inspect
import operator
import re
import types
from contextlib import ExitStack
from html import unescape
from unittest import TestCase
from unittest.mock import patch
from mistletoe import block_token, block_tokenizer, core_tokens, markdown, span_token
from mistletoe.core_tokens import (MatchObj, Delimiter, follows, shift_whitespace,
        is_control_char, deactivate_delimiters, preceded_by, succeeded_by)


SEQUENCES = (str, list, tuple)
COMPARE = {'Eq': operator.eq, 'NotEq': operator.ne, 'Lt': operator.lt,
           'LtE': operator.le, 'Gt': operator.gt, 'GtE': operator.ge,
           'Is': operator.is_, 'IsNot': operator.is_not,
           'In': lambda a, b: a in b, 'NotIn': lambda a, b: a not in b}


def size(value):
    return len(value) if isinstance(value, SEQUENCES) else 0


def popped(items, args):
    # list.pop moves the items after the one it takes; `items` has lost it.
    at = operator.index(args[0]) % (len(items) + 1) if args else len(items)
    return len(items) - at + 1


# What each built-in that the rewritten code calls while rendering costs: the most
# elements it can read, copy or move, given its receiver r, its arguments a
# and its result x. A built-in missing here stops the count with a KeyError
# that names it.
PRICES = {
    len: lambda r, a, x: 1, ord: lambda r, a, x: 1, hasattr: lambda r, a, x: 1,
    iter: lambda r, a, x: 1, next: lambda r, a, x: 1, range: lambda r, a, x: 1,
    enumerate: lambda r, a, x: 1,
    (list, 'append'): lambda r, a, x: 1,
    (list, 'pop'): lambda r, a, x: popped(r, a),
    (list, 'remove'): lambda r, a, x: len(r) + 1,
    (str, 'strip'): lambda r, a, x: len(r),
    (str, 'split'): lambda r, a, x: len(r),
    (str, 'casefold'): lambda r, a, x: len(r),
    (str, 'startswith'): lambda r, a, x: max(map(len, a[0] if isinstance(a[0], tuple) else [a[0]])),
    (str, 'join'): lambda r, a, x: len(x),
    (dict, 'get'): lambda r, a, x: max(1, size(a[0])),
    isinstance: lambda r, a, x: 1,
    (str, 'lstrip'): lambda r, a, x: len(r),
    (str, 'count'): lambda r, a, x: len(r),
    (str, 'find'): lambda r, a, x: x + len(a[0]) if x >= 0 else len(r),
    # A function of the standard library is priced like a built-in.
    unescape: lambda r, a, x: len(a[0]) + len(x),
    (re.Match, 'start'): lambda r, a, x: 1,
    (re.Match, 'end'): lambda r, a, x: 1,
    (re.Match, 'group'): lambda r, a, x: size(x),
    # A search or match reads from where it starts to the end of its match, or
    # of the string when there is none; finditer's are counted as they run.
    (re.Pattern, 'search'): lambda r, a, x: (x.end() if x else len(a[0])) - (a[1] if a[1:] else 0),
    (re.Pattern, 'match'): lambda r, a, x: (x.end() if x else len(a[0])) - (a[1] if a[1:] else 0),
    (re.Pattern, 'finditer'): lambda r, a, x: 0,
    (re.Pattern, 'sub'): lambda r, a, x: len(a[1]) + len(x),
}


class Work:
    """The operations the rewritten core_tokens reports, counted."""

    def __init__(self, codes, classes):
        self.codes = codes
        self.classes = classes
        self.count = 0

    def step(self):
        self.count += 1

    def sliced(self, value, index):
        # A slice copies what it returns, unless that is the value itself.
        result = value[index]
        self.count += 0 if result is value else len(result)
        return result

    def built(self, value):
        self.count += size(value)
        return value

    def compare(self, left, op, right):
        if op in ('In', 'NotIn'):
            # A set or dict hashes the item; a sequence is searched in full.
            self.count += max(1, size(left)) if isinstance(right, (set, frozenset, dict)) else len(right)
        elif op not in ('Is', 'IsNot') and isinstance(left, SEQUENCES) and isinstance(right, SEQUENCES):
            self.count += min(len(left), len(right))
        return COMPARE[op](left, right)

    def delete(self, items, index):
        # del removes the items it names and moves the ones after them.
        span = range(*index.indices(len(items))) if isinstance(index, slice) else [index % len(items)]
        self.count += len(items) - span[0] if span else 0
        del items[index]

    def assign(self, items, index, value):
        # A slice assignment writes its new items and moves the ones after it.
        value = list(value)
        self.count += len(items) - index.indices(len(items))[0] + len(value)
        items[index] = value

    def number(self, value):
        return operator.index(value)

    def each(self, iterable):
        for item in iterable:
            self.count += 1
            yield item

    def unpacked(self, iterable):
        # Unpacking each item with * copies its elements.
        for item in iterable:
            self.count += size(item)
            yield item

    def searched(self, matches, string, pos=0):
        for match in matches:
            self.count += match.end() - pos
            pos = match.end()
            yield match
        self.count += len(string) - pos

    def call(self, function, *args, **kwargs):
        result = function(*args, **kwargs)
        code = getattr(getattr(function, '__func__', function), '__code__', None)
        if code in self.codes or function in self.classes:
            # Rewritten Python code: its own statements are counted.
            self.count += 1
            return result
        receiver = getattr(function, '__self__', None)
        # A method is priced by the type it belongs to: the receiver's type, or
        # the receiver itself for a class method such as dict.fromkeys.
        key = function if receiver is None or isinstance(receiver, types.ModuleType) \
            else (receiver if isinstance(receiver, type) else type(receiver), function.__name__)
        self.count += PRICES[key](receiver, args, result)
        return self.searched(result, *args) if key == (re.Pattern, 'finditer') else result


def at(node, new):
    # On the first line of `node` only: CPython puts an attribute's load on
    # its last line, and the rewritten code must report the lines it did.
    new.lineno = new.end_lineno = node.lineno
    new.col_offset = new.end_col_offset = node.col_offset
    return new


def hook(name, node, *args):
    function = at(node, ast.Attribute(at(node, ast.Name('_work', ast.Load())), name, ast.Load()))
    return at(node, ast.Call(function, list(args), []))


def as_slice(node):
    parts = [part or at(node, ast.Constant(None)) for part in (node.lower, node.upper, node.step)]
    return at(node, ast.Call(at(node, ast.Name('slice', ast.Load())), parts, []))


def runs(node, index, statement):
    # A docstring, a global and a nonlocal compile to no instructions.
    docstring = index == 0 and isinstance(node, ast.FunctionDef) and isinstance(statement, ast.Expr) \
        and isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str)
    return not (docstring or isinstance(statement, (ast.Global, ast.Nonlocal)))


class Priced(ast.NodeTransformer):
    """Rewrite core_tokens so that each statement that runs, and each
    operation in it, reports to `_work`."""

    def generic_visit(self, node):
        assert not isinstance(node, ast.Starred) or isinstance(node.ctx, ast.Store), 'no price for unpacking'
        super().generic_visit(node)
        for field, value in ast.iter_fields(node):
            if value and isinstance(value, list) and isinstance(value[0], ast.stmt) \
                    and not isinstance(node, (ast.Module, ast.ClassDef)):
                setattr(node, field, [s for index, statement in enumerate(value) for s in (
                    [at(statement, ast.Expr(hook('step', statement))), statement]
                    if runs(node, index, statement) else [statement])])
        return node

    def visit_Subscript(self, node):
        self.generic_visit(node)
        if isinstance(node.slice, ast.Slice) and isinstance(node.ctx, ast.Load):
            return hook('sliced', node, node.value, as_slice(node.slice))
        return node

    def visit_For(self, node):
        self.generic_visit(node)
        if any(isinstance(n, ast.Starred) for n in ast.walk(node.target)):
            node.iter = hook('unpacked', node.iter, node.iter)
        return node

    def visit_Assign(self, node):
        self.generic_visit(node)
        if any(isinstance(n, ast.Starred) for target in node.targets for n in ast.walk(target)):
            node.value = hook('built', node.value, node.value)
        stored = [t for t in node.targets if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Slice)]
        if not stored:
            return node
        assert node.targets == stored[:1], 'no price for assigning a slice among other targets'
        return at(node, ast.Expr(hook('assign', node, stored[0].value, as_slice(stored[0].slice), node.value)))

    def visit_Delete(self, node):
        self.generic_visit(node)
        return [ast.copy_location(ast.Delete([target]), node) if not isinstance(target, ast.Subscript)
                else at(node, ast.Expr(hook('delete', node, target.value, as_slice(target.slice)
                                            if isinstance(target.slice, ast.Slice) else target.slice)))
                for target in node.targets]

    def visit_Compare(self, node):
        self.generic_visit(node)
        assert len(node.ops) == 1, 'no price for a chained comparison'
        return hook('compare', node, node.left, at(node, ast.Constant(type(node.ops[0]).__name__)),
                    node.comparators[0])

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return hook('built', node, node)

    visit_JoinedStr = visit_BinOp

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        assert not isinstance(getattr(node.target, 'slice', None), ast.Slice), 'no price for this assignment'
        node.value = hook('number', node.value, node.value)
        return node

    def visit_comprehension(self, node):
        self.generic_visit(node)
        starred = any(isinstance(n, ast.Starred) for n in ast.walk(node.target))
        node.iter = hook('unpacked' if starred else 'each', node.iter, node.iter)
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        call = hook('call', node, node.func, *node.args)
        call.keywords = node.keywords
        return call


def work_of(source, *more):
    """The operations that core_tokens, and each class in `more`, perform to
    render `source`: one for each of their statements that runs, and for each
    operation in them whose cost grows with its operands, the most elements
    that operation can read, copy or move, whether in Python or in C."""
    priced, functions, classes = {}, [], set()
    for unit in (core_tokens, *more):
        module = inspect.getmodule(unit)
        tree = ast.parse(inspect.getsource(module))
        if unit is not module:
            tree.body = [node for node in tree.body if getattr(node, 'name', None) == unit.__name__]
        todo = [compile(ast.fix_missing_locations(Priced().visit(tree)), module.__file__, 'exec')]
        while todo:
            for const in todo.pop().co_consts:
                if isinstance(const, types.CodeType):
                    priced[const.co_filename, const.co_name, const.co_firstlineno] = const
                    todo.append(const)
        owned = [value for value in vars(unit).values()
                 if getattr(value, '__module__', None) == module.__name__] if unit is module else [unit]
        classes |= {value for value in owned if isinstance(value, type)}
        # Methods include class and static methods, through their functions.
        functions += [function for value in owned
                      for f in (vars(value).values() if isinstance(value, type) else [value])
                      for function in [getattr(f, '__func__', f)] if isinstance(function, types.FunctionType)]
    originals = [f.__code__ for f in functions]
    work = Work(set(priced.values()), classes)
    try:
        for f, code in zip(functions, originals):
            f.__code__ = priced[code.co_filename, code.co_name, code.co_firstlineno]
        with ExitStack() as stack:
            for module in {inspect.getmodule(unit) for unit in (core_tokens, *more)}:
                stack.enter_context(patch.object(module, '_work', work, create=True))
            markdown(source)
    finally:
        for f, code in zip(functions, originals):
            f.__code__ = code
    return work.count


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

    def test_links_take_linear_work(self):
        # A link's destination, title and label are read where they stand in
        # the string. Copying the rest of the string for each link would
        # quadruple the work as `n` doubles.
        n = 1000
        reference = '\n\n[b]: /u\n'
        for link, html in (('[a](b)', '<a href="b">a</a>'),
                           ('[a](<b>)', '<a href="b">a</a>'),
                           ('[a](b "t")', '<a href="b" title="t">a</a>'),
                           ('[a][b]', '<a href="/u">a</a>')):
            with self.subTest(link=link):
                small, large = (work_of(link * size + reference)
                                for size in (n, 2 * n))
                self.assertLess(large, 3 * small)
                self.assertEqual(markdown(link * n + reference),
                                 '<p>{}</p>\n'.format(html * n))

    def test_link_reference_definitions_take_linear_work(self):
        # The same for the label, destination and title of each definition,
        # which is read from the string of the whole run of definitions.
        n = 1000
        for definition, attributes in (('[a]: b\n', 'href="b"'),
                                       ('[a]: <b> "t"\n', 'href="b" title="t"'),
                                       ("[a]:\n  b\n  'c'\n", 'href="b" title="c"')):
            with self.subTest(definition=definition):
                # Footnote reads definitions; FileWrapper and EscapeSequence
                # are the other code it calls.
                small, large = (work_of(definition * size + '\n[a]\n', block_token.Footnote,
                                        block_tokenizer.FileWrapper, span_token.EscapeSequence)
                                for size in (n, 2 * n))
                self.assertLess(large, 3 * small)
                self.assertEqual(markdown(definition * n + '\n[a]\n'),
                                 '<p><a {}>a</a></p>\n'.format(attributes))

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
