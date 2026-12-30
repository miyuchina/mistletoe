import unittest

from mistletoe import markdown


class TestOverlap(unittest.TestCase):
    # The autolink takes the emphasis' closer (CommonMark 0.30, example 479), so
    # the emphasis loses; the tokens inside it that end before the link stay.
    def test_tokens_inside_a_losing_token_stay(self):
        link = '<a href="http://x.org*">http://x.org*</a>'
        for source, html in [
            ('*a\\\nb <http://x.org*>', '*a<br />\nb ' + link),
            ('*a `c` <http://x.org*>', '*a <code>c</code> ' + link),
            ('*a \\* b <http://x.org*>', '*a * b ' + link),
            ('~~x *a `c` <http://x.org*> y~~',
             '<del>x *a <code>c</code> ' + link + ' y</del>'),
        ]:
            with self.subTest(source=source):
                self.assertEqual(markdown(source + '\n'),
                                 '<p>{}</p>\n'.format(html))
