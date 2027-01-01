import sys
import unittest
from unittest.mock import ANY, Mock, call, patch
from mistletoe import markdown, span_token, span_tokenizer
from test.test_core_tokens import work_of


class TestBranchToken(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: span_token._token_types.__setitem__(-1, span_token.RawText))
        self.raw_text_cls = span_token.RawText
        patcher = patch('mistletoe.span_token.RawText', wraps=self.raw_text_cls)
        self.mock = patcher.start()
        span_token._token_types[-1] = self.mock
        self.addCleanup(patcher.stop)

    def _test_parse(self, token_cls, raw, arg, **kwargs):
        token = next(iter(span_token.tokenize_inner(raw)))
        self.assertIsInstance(token, token_cls)
        self._test_token(token, arg, **kwargs)
        return token

    def _test_token(self, token, arg, children=True, **kwargs):
        for attr, value in kwargs.items():
            self.assertEqual(getattr(token, attr), value)
        if children:
            self.mock.assert_any_call(arg)
        else:
            self.assertFalse(getattr(token, 'children', None))
            if isinstance(token, self.raw_text_cls):
                self.assertEqual(token.content, arg)


class TestStrong(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.Strong, '**some text**', 'some text')
        self._test_parse(span_token.Strong, '__some text__', 'some text')

    def test_strong_when_both_delimiter_run_lengths_are_multiples_of_3(self):
        tokens = iter(span_token.tokenize_inner('foo******bar*********baz'))
        self._test_token(next(tokens), 'foo', children=False)
        self._test_token(next(tokens), 'bar', children=True)
        self._test_token(next(tokens), '***baz', children=False)

    def test_overlapping_delimiter_runs_do_not_crash(self):
        tokens = list(span_token.tokenize_inner('**a****a*'))
        self.assertEqual(len(tokens), 3)
        self.assertIsInstance(tokens[0], span_token.Strong)
        self.assertIsInstance(tokens[2], span_token.Emphasis)
        self.mock.assert_any_call('*')

    def test_issue_261_asterisk_sequences_do_not_crash(self):
        cases = [
            '**IKXZXPTB****AJFHV *Pbjovp*VSN*',
            '**IKXZXPTB****AJFHV*Pbjovp*',
            'Ch******her R**a, Bu*****ly In****nt, j**n ko***ob, '
            'ji*yu, M**s, Ch****us, M*',
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertTrue(list(span_token.tokenize_inner(case)))


class TestEmphasis(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.Emphasis, '*some text*', 'some text')
        self._test_parse(span_token.Emphasis, '_some text_', 'some text')

    def test_emphasis_with_straight_quote(self):
        tokens = iter(span_token.tokenize_inner('_Book Title_\'s author'))
        self._test_token(next(tokens), 'Book Title', children=True)
        self._test_token(next(tokens), '\'s author', children=False)

    def test_emphasis_with_smart_quote(self):
        tokens = iter(span_token.tokenize_inner('_Book Title_’s author'))
        self._test_token(next(tokens), 'Book Title', children=True)
        self._test_token(next(tokens), '’s author', children=False)

    def test_no_emphasis_for_underscore_without_punctuation(self):
        tokens = iter(span_token.tokenize_inner('_an example without_punctuation'))
        self._test_token(next(tokens), '_an example without_punctuation', children=True)

    def test_emphasis_for_asterisk_without_punctuation(self):
        tokens = iter(span_token.tokenize_inner('*an example without*punctuation'))
        self._test_token(next(tokens), 'an example without', children=True)
        self._test_token(next(tokens), 'punctuation', children=False)

    def test_unicode_symbols_are_punctuation(self):
        # CommonMark 0.31 counts Unicode symbols (category S) as punctuation
        tokens = list(span_token.tokenize_inner('*£*bravo'))
        self.assertEqual(len(tokens), 1)
        self._test_token(tokens[0], '*£*bravo', children=False)

        tokens = iter(span_token.tokenize_inner('_foo_€'))
        self._test_token(next(tokens), 'foo', children=True)
        self._test_token(next(tokens), '€', children=False)


class TestInlineCode(TestBranchToken):
    def _test_parse_enclosed(self, encl_type, encl_delimiter):
        token = self._test_parse(encl_type, '{delim}`some text`{delim}'.format(delim=encl_delimiter), 'some text')
        self.assertEqual(len(token.children), 1)
        self.assertIsInstance(token.children[0], span_token.InlineCode)

    def test_parse(self):
        self._test_parse(span_token.InlineCode, '`some text`', 'some text')

    def test_parse_in_bold(self):
        self._test_parse_enclosed(span_token.Strong, '**')
        self._test_parse_enclosed(span_token.Strong, '__')

    def test_parse_in_emphasis(self):
        self._test_parse_enclosed(span_token.Emphasis, '*')
        self._test_parse_enclosed(span_token.Emphasis, '_')

    def test_parse_in_strikethrough(self):
        self._test_parse_enclosed(span_token.Strikethrough, '~~')

    def test_remove_space_if_present_on_both_sides(self):
        self._test_parse(span_token.InlineCode, '``` ```', ' ')
        self._test_parse(span_token.InlineCode, '`  ``  `', ' `` ')

    def test_preserve_escapes(self):
        self._test_parse(span_token.InlineCode, '`\\xa0b\\xa0`', '\\xa0b\\xa0')
        self._test_parse(span_token.InlineCode, '``\\`\\[``', '\\`\\[')


class TestStrikethrough(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.Strikethrough, '~~some text~~', 'some text')

    def test_parse_multiple(self):
        tokens = iter(span_token.tokenize_inner('~~one~~ ~~two~~'))
        self._test_token(next(tokens), 'one')
        self._test_token(next(tokens), 'two')


class TestLink(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.Link, '[name 1](target1)', 'name 1',
                         target='target1', title='')

    def test_parse_multi_links(self):
        tokens = iter(span_token.tokenize_inner('[n1](t1) & [n2](t2)'))
        self._test_token(next(tokens), 'n1', target='t1')
        self._test_token(next(tokens), ' & ', children=False)
        self._test_token(next(tokens), 'n2', target='t2')

    def test_parse_children(self):
        token = next(iter(span_token.tokenize_inner('[![alt](src)](target)')))
        child = next(iter(token.children))
        self._test_token(child, 'alt', src='src')

    def test_parse_angle_bracketed_inline_link_with_space(self):
        self._test_parse(span_token.Link, '[link](</my uri> \'a title\')',
            'link', target='/my uri', title='a title')

    def test_destination_rejects_control_characters(self):
        # CommonMark 6.3: a link destination does not include ASCII control
        # characters, so each of these stays text.
        for source in ('[a](b\x01c)', '[a](b\\\x01c)', '[a](b\x7fc)'):
            with self.subTest(source=source):
                self._test_parse(self.raw_text_cls, source, source, children=False)


class TestAutoLink(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.AutoLink, '<ftp://foo.com>', 'ftp://foo.com', target='ftp://foo.com')


class TestImage(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.Image, '![alt](link)', 'alt', src='link')
        self._test_parse(span_token.Image, '![alt](link "title")', 'alt',
                         src='link', title='title')

    def test_no_alternative_text(self):
        self._test_parse(span_token.Image, '![](link)', '', children=False, src='link')


class TestEscapeSequence(TestBranchToken):
    def test_parse(self):
        self._test_parse(span_token.EscapeSequence, r'\*', '*')

    def test_parse_in_text(self):
        tokens = iter(span_token.tokenize_inner(r'some \*text*'))
        self._test_token(next(tokens), 'some ', children=False)
        self._test_token(next(tokens), '*')
        self._test_token(next(tokens), 'text*', children=False)


class TestRawText(unittest.TestCase):
    def test_attribute(self):
        token = span_token.RawText('some text')
        self.assertEqual(token.content, 'some text')

    def test_no_children(self):
        token = span_token.RawText('some text')
        self.assertIsNone(token.children)

    def test_valid_html_entities(self):
        tokens = span_token.tokenize_inner('&nbsp; &#21512;')
        self.assertEqual(tokens[0].content, '\xa0 \u5408')

    def test_invalid_html_entities(self):
        text = '&nbsp &x; &#; &#x; &#87654321; &#abcdef0; &ThisIsNotDefined; &hi?;'
        tokens = span_token.tokenize_inner(text)
        self.assertEqual(tokens[0].content, text)


class TestLineBreak(unittest.TestCase):
    def test_parse_soft_break(self):
        token, = span_token.tokenize_inner('\n')
        self.assertIsInstance(token, span_token.LineBreak)
        self.assertTrue(token.soft)

    def test_parse_hard_break_with_double_blanks(self):
        token, = span_token.tokenize_inner('  \n')
        self.assertIsInstance(token, span_token.LineBreak)
        self.assertFalse(token.soft)

    def test_parse_hard_break_with_backslash(self):
        _, token, = span_token.tokenize_inner(' \\\n')
        self.assertIsInstance(token, span_token.LineBreak)
        self.assertFalse(token.soft)


class TestContains(unittest.TestCase):
    def test_contains(self):
        token = next(iter(span_token.tokenize_inner('**with some *emphasis* text**')))
        self.assertTrue('text' in token)
        self.assertTrue('emphasis' in token)
        self.assertFalse('foo' in token)


class TestParent(unittest.TestCase):
    def test_parent(self):
        token, = span_token.tokenize_inner('**some text**')
        self.assertIsInstance(token.children[0], span_token.RawText)
        self.assertEqual(token.children[0].parent, token)


class TestNesting(unittest.TestCase):
    @staticmethod
    def _chain(token):
        """The token, then each span token nested in the one before it."""
        chain = []
        while token is not None:
            chain.append(token)
            token = next((child for child in token.children
                          if not isinstance(child, span_token.RawText)), None)
        return chain

    def test_nesting_deeper_than_the_recursion_limit(self):
        # At two stack frames a level, a recursive descent fails well before this depth.
        n = sys.getrecursionlimit()
        nested_text = [['a ', ' a']] * (n - 1) + [['a b a']]
        cases = [
            ('*a ' * n + 'b' + ' a*' * n, span_token.Emphasis, nested_text),
            ('_a ' * n + 'b' + ' a_' * n, span_token.Emphasis, nested_text),
            ('**a ' * n + 'b' + ' a**' * n, span_token.Strong, nested_text),
            ('![' * n + 'b' + '](c)' * n, span_token.Image, [[]] * (n - 1) + [['b']]),
        ]
        for source, token_type, text in cases:
            with self.subTest(source=source[:4]):
                token, = span_token.tokenize_inner(source)
                chain = self._chain(token)
                self.assertEqual([type(t) for t in chain], [token_type] * n)
                self.assertEqual([[c.content for c in t.children if isinstance(c, span_token.RawText)]
                                  for t in chain], text)
                self.assertTrue(all(inner.parent is outer for outer, inner in zip(chain, chain[1:])))

    def test_nesting_takes_no_quadratic_work(self):
        # The operations of the span tokenizer and the span tokens: work_of always
        # counts core_tokens, so its count alone is taken away. A binary search per
        # token makes them about 2.1 times as many at 2n as at n. Walking down every
        # level for every token, or copying the chain of last children for every
        # sibling, makes them 3 to 3.9 times as many.
        def work(source):
            return work_of(source, span_tokenizer, span_token) - work_of(source)

        shapes = [
            ('nested', lambda n: '*a ' * n + 'b' + ' a*' * n),
            ('siblings in the innermost', lambda n: '*a ' * n + ' '.join(['`b`'] * (4 * n)) + ' a*' * n),
            ('images', lambda n: '![' * n + 'b' + '](c)' * n),
        ]
        n = 100
        for name, shape in shapes:
            with self.subTest(name):
                small, large = (work(shape(size)) for size in (n, 2 * n))
                self.assertLess(large, 2.5 * small)

    def test_children_are_made_before_their_parent(self):
        made = Mock()
        self.addCleanup(span_token._token_types.__setitem__, -1, span_token.RawText)
        span_token._token_types[-1] = made.RawText
        with patch('mistletoe.span_token.Emphasis', made.Emphasis), patch('mistletoe.span_token.Strong', made.Strong):
            span_token.tokenize_inner('*a **b** c* d')
        self.assertEqual(made.mock_calls, [call.RawText('a '), call.RawText('b'), call.Strong(ANY),
                                           call.RawText(' c'), call.Emphasis(ANY), call.RawText(' d')])

    def test_tokens_go_where_a_recursive_descent_put_them(self):
        cases = [
            # at the top, in place of a token it overlaps or nowhere
            ('*a <http://x.org*>', '*a <a href="http://x.org*">http://x.org*</a>'),
            ('`a <http://x.org` b>', '<code>a &lt;http://x.org</code> b&gt;'),
            # after the last child, below the outermost token and below its child
            ('*a `b` `c` **d `e` f** g*',
             '<em>a <code>b</code> <code>c</code> <strong>d <code>e</code> f</strong> g</em>'),
            ('*a **b `c` `d`** e*', '<em>a <strong>b <code>c</code> <code>d</code></strong> e</em>'),
            # nowhere, inside a token that takes no children
            ('**a `b <c>` d**', '<strong>a <code>b &lt;c&gt;</code> d</strong>'),
            # in place of a child it overlaps, which has lower precedence
            ('~~x *a <http://x.org*> y~~', '<del>x *a <a href="http://x.org*">http://x.org*</a> y</del>'),
            # nowhere, overlapping a child of the same precedence
            ('*a `<http://x.org`>` b*', '<em>a <code>&lt;http://x.org</code>&gt;` b</em>'),
        ]
        for source, html in cases:
            with self.subTest(source=source):
                self.assertEqual(markdown(source + '\n'), '<p>{}</p>\n'.format(html))

    def test_parse_tokens(self):
        string = '~~a <http://x\\*y>~~'

        def parse_token(token_type):
            m = next(iter(token_type.find(string)))
            return span_tokenizer.ParseToken(m.start(), m.end(), m, string, token_type, span_token.RawText)

        strikethrough, link, escape = (parse_token(span_token.Strikethrough), parse_token(span_token.AutoLink),
                                       parse_token(span_token.EscapeSequence))
        strikethrough.append_child(link)
        # The escape is inside the link, which takes no children, so it goes nowhere.
        strikethrough.append_child(escape)
        self.assertEqual(repr(strikethrough),
                         "<ParseToken span=(0,19) parse_span=(2,17) cls='Strikethrough' children="
                         "[<ParseToken span=(4,17) parse_span=(5,16) cls='AutoLink' children=[]>]>")
        token = strikethrough.make()
        self.assertIsInstance(token, span_token.Strikethrough)
        text, inner = token.children
        self.assertEqual(text.content, 'a ')
        self.assertIsInstance(inner, span_token.AutoLink)
        self.assertEqual(inner.target, 'http://x\\*y')
        self.assertIs(inner.parent, token)
        leaf = link.make()
        self.assertIsInstance(leaf, span_token.AutoLink)
        self.assertEqual(leaf.target, 'http://x\\*y')
        self.assertIsNone(leaf.parent)


class TestHtmlSpan(unittest.TestCase):
    def setUp(self):
        span_token.add_token(span_token.HtmlSpan)
        self.addCleanup(span_token.reset_tokens)

    def test_parse(self):
        tokens = span_token.tokenize_inner('<a>')
        self.assertIsInstance(tokens[0], span_token.HtmlSpan)
        self.assertEqual('<a>', tokens[0].content)

    def test_parse_with_illegal_whitespace(self):
        tokens = span_token.tokenize_inner('< a><\nfoo><bar/ >\n<foo bar=baz\nbim!bop />')
        for t in tokens:
            self.assertNotIsInstance(t, span_token.HtmlSpan)


class TestRemoveToken(unittest.TestCase):
    def setUp(self):
        self.addCleanup(span_token.reset_tokens)

    def test_remove_token_from_processing(self):
        # Check that token exists
        self.assertIn(span_token.RawText, span_token._token_types)

        span_token.remove_token(span_token.RawText)
        self.assertNotIn(span_token.RawText, span_token._token_types)

        # Check that second removal does not raise error (see issue #262)
        try:
            span_token.remove_token(span_token.RawText)
        except ValueError:
            self.fail("Idempotent removal failed")
