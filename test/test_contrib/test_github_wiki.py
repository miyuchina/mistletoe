import re
from unittest import TestCase, mock
from mistletoe import span_token, Document, token
from mistletoe.span_token import tokenize_inner
from mistletoe.contrib.github_wiki import GithubWiki, GithubWikiRenderer


class TestGithubWiki(TestCase):
    def setUp(self):
        token._root_node = Document([])
        self.renderer = GithubWikiRenderer()
        self.renderer.__enter__()
        self.addCleanup(self.renderer.__exit__, None, None, None)

    def test_parse(self):
        MockRawText = mock.Mock()
        RawText = span_token._token_types.pop()
        span_token._token_types.append(MockRawText)
        try:
            tokens = tokenize_inner('text with [[wiki | target]]')
            token = tokens[1]
            self.assertIsInstance(token, GithubWiki)
            self.assertEqual(token.target, 'target')
            MockRawText.assert_has_calls([mock.call('text with '), mock.call('wiki')])
        finally:
            span_token._token_types[-1] = RawText

    def test_render(self):
        token = next(iter(tokenize_inner('[[wiki|target]]')))
        output = '<a href="target">wiki</a>'
        self.assertEqual(self.renderer.render(token), output)

    def test_parse_variant_spacing_and_pipes(self):
        for source, label, target in [
            ('[[wiki | target]]', 'wiki', 'target'),
            ('[[ wiki | target ]]', 'wiki', 'target'),
            ('[[a | b | c]]', 'a', 'b | c'),
        ]:
            with self.subTest(source=source):
                token = next(iter(tokenize_inner(source)))
                self.assertIsInstance(token, GithubWiki)
                self.assertEqual(token.target, target)
                self.assertEqual(self.renderer.render_inner(token), label)

    def test_malformed_input_is_rejected_by_the_lookahead(self):
        # A regex match's work cannot be counted, so this checks what makes
        # the rejection quick (5ce15a9): the pattern opens with a lookahead
        # that needs a pipe and a closing `]]` on the line, and that alone
        # rejects the input.
        lookahead = r'\[\[(?=[^\n|]*\|[^\n]*\]\])'
        self.assertTrue(GithubWiki.pattern.pattern.startswith(lookahead))
        link = GithubWiki.pattern.match('[[ a | b ]]')
        self.assertEqual(link.groups(), ('a', 'b'))
        for name, source in [
            ('missing_closing_marker', '[[' + ' ' * 200 + '|' + ' ' * 200 + ']'),
            ('missing_pipe', '[[' + ' ' * 6000 + ']]'),
        ]:
            with self.subTest(name=name):
                self.assertIsNone(re.match(lookahead, source))
                self.assertIsNone(GithubWiki.pattern.match(source))
