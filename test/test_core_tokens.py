from unittest import TestCase
from unittest.mock import patch
from time import perf_counter
from mistletoe import Document, core_tokens, markdown, span_token
from mistletoe.core_tokens import (MatchObj, Delimiter, find_core_tokens, follows,
        shift_whitespace, is_control_char, deactivate_delimiters, preceded_by,
        succeeded_by)
from mistletoe.html_renderer import HtmlRenderer


class Code(span_token.InlineCode):
    pass


class CodeExtraRenderer(HtmlRenderer):
    """Renders inline code through an extra InlineCode subclass, which
    add_token places before CoreTokens."""

    def __init__(self):
        super().__init__(Code)
        span_token.remove_token(span_token.InlineCode)

    def render_code(self, token):
        return self.render_inline_code(token)


class TestCoreTokens(TestCase):
    def setUp(self):
        # Code spans that a broken test here leaves must not reach the next test.
        self.addCleanup(setattr, core_tokens, '_code_matches_source', None)
        self.addCleanup(setattr, core_tokens, '_code_matches', [])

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

    def test_code_spans_do_not_outlive_a_render_without_inline_code(self):
        class NoInlineCode(HtmlRenderer):
            def __init__(self):
                super().__init__()
                span_token.remove_token(span_token.InlineCode)

        with NoInlineCode() as renderer:
            self.assertEqual(renderer.render(Document('`stale code` here\n')),
                             '<p>`stale code` here</p>\n')
        self.assertEqual(markdown('plain text that is long enough\n'),
                         '<p>plain text that is long enough</p>\n')

    def test_a_direct_call_leaves_no_code_spans_for_the_next_render(self):
        find_core_tokens('`direct` call', None)
        self.assertEqual(markdown('plain text that is long enough\n'),
                         '<p>plain text that is long enough</p>\n')

    def test_an_inline_code_extra_finds_the_spans_of_its_own_string(self):
        with CodeExtraRenderer() as renderer:
            self.assertEqual(
                renderer.render(Document('`one` x\n\nplain text that is long enough\n')),
                '<p><code>one</code> x</p>\n<p>plain text that is long enough</p>\n',
            )

    def test_an_inline_code_extra_reads_no_scan_of_another_document(self):
        # The same paragraph scans differently under another document's
        # link definitions.
        paragraph = '[x][a`b] `c`\n'
        with CodeExtraRenderer() as renderer:
            alone = renderer.render(Document(paragraph))
        with CodeExtraRenderer() as renderer:
            renderer.render(Document(paragraph + '\n[a`b]: /u\n'))
            self.assertEqual(renderer.render(Document(paragraph)), alone)

    def test_each_string_is_scanned_once(self):
        with patch.object(core_tokens, 'find_core_tokens',
                          wraps=core_tokens.find_core_tokens) as scan:
            markdown('`a` *b*\n\n`c`\n')
        self.assertEqual(scan.call_count, 2)

    def test_code_spans_are_found_without_core_tokens(self):
        class NoCoreTokens(HtmlRenderer):
            def __init__(self):
                super().__init__()
                span_token.remove_token(span_token.CoreTokens)

        find_core_tokens('`direct` call', None)
        with NoCoreTokens() as renderer:
            self.assertEqual(renderer.render(Document('plain text that is long enough\n')),
                             '<p>plain text that is long enough</p>\n')
            self.assertEqual(renderer.render(Document('`one` *x*\n\n`one` *x*\n')),
                             '<p><code>one</code> *x*</p>\n<p><code>one</code> *x*</p>\n')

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
