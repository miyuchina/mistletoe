import unittest

from pygments import highlight
from pygments.formatters.html import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.styles import get_style_by_name
from pygments.util import ClassNotFound

from mistletoe import Document
from mistletoe.contrib.pygments_renderer import PygmentsRenderer


class TestPygmentsRenderer(unittest.TestCase):
    def test_render_no_language(self):
        for fail_on_unsupported_language in [True, False]:
            with self.subTest(fail_on_unsupported_language=fail_on_unsupported_language):
                self._render_no_language(fail_on_unsupported_language)

    def _render_no_language(self, fail_on_unsupported_language: bool):
        renderer = PygmentsRenderer(fail_on_unsupported_language=fail_on_unsupported_language)
        token = Document(['```\n', 'no language\n', '```\n'])
        output = renderer.render(token)
        expected = (
            '<div class="highlight" style="background: #f8f8f8"><pre style="line-height: 125%;">'
            '<span></span>no language\n</pre></div>\n\n'
        )
        self.assertEqual(output, expected)

    def test_render_known_language(self):
        renderer = PygmentsRenderer()
        token = Document(['```python\n', '# python language\n', '```\n'])
        output = renderer.render(token)
        expected = (
            '<div class="highlight" style="background: #f8f8f8"><pre style="line-height: 125%;">'
            '<span></span><span style="color: #3D7B7B; font-style: italic"># python language</span>\n'
            '</pre></div>\n\n'
        )
        self.assertEqual(output, expected)

    def test_render_unknown_language(self):
        renderer = PygmentsRenderer()
        token = Document(['```foobar\n', 'unknown language\n', '```\n'])
        output = renderer.render(token)
        expected = (
            '<div class="highlight" style="background: #f8f8f8"><pre style="line-height: 125%;">'
            '<span></span>unknown language\n</pre></div>\n\n'
        )
        self.assertEqual(output, expected)

    def test_render_fail_on_unsupported_language(self):
        renderer = PygmentsRenderer(fail_on_unsupported_language=True)
        token = Document(['```foobar\n', 'unknown language\n', '```\n'])
        with self.assertRaises(ClassNotFound):
            renderer.render(token)

    def test_render_custom_style(self):
        code = 'def foo():\n    return 1\n'
        markdown = ['```python\n', *code.splitlines(keepends=True), '```\n']
        lexer = get_lexer_by_name('python')
        with PygmentsRenderer() as default_renderer:
            default_output = default_renderer.render(Document(markdown))

        for style in ('monokai', 'emacs', get_style_by_name('monokai')):
            with self.subTest(style=style):
                with PygmentsRenderer(style=style) as renderer:
                    output = renderer.render(Document(markdown))
                expected = highlight(
                    code, lexer, HtmlFormatter(noclasses=True, style=style)
                ) + '\n'
                self.assertEqual(output, expected)
                self.assertNotEqual(output, default_output)

    def test_render_instances_do_not_share_formatter(self):
        code = 'def foo():\n    return 1\n'
        markdown = ['```python\n', *code.splitlines(keepends=True), '```\n']
        lexer = get_lexer_by_name('python')
        with PygmentsRenderer(style='default') as default_renderer:
            with PygmentsRenderer(style='monokai') as monokai_renderer:
                self.assertIsNot(default_renderer.formatter, monokai_renderer.formatter)
                default_output = default_renderer.render(Document(markdown))
                monokai_output = monokai_renderer.render(Document(markdown))

        expected_default = highlight(
            code, lexer, HtmlFormatter(noclasses=True, style='default')
        ) + '\n'
        expected_monokai = highlight(
            code, lexer, HtmlFormatter(noclasses=True, style='monokai')
        ) + '\n'
        self.assertEqual(default_output, expected_default)
        self.assertEqual(monokai_output, expected_monokai)

    def test_render_invalid_style_raises(self):
        from mistletoe import block_token, span_token

        block_tokens = list(block_token._token_types)
        span_tokens = list(span_token._token_types)
        with self.assertRaises(ClassNotFound):
            PygmentsRenderer(style='nonexistent_style')
        self.assertEqual(block_token._token_types, block_tokens)
        self.assertEqual(span_token._token_types, span_tokens)
