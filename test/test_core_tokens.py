from unittest import TestCase
from time import perf_counter
from mistletoe import markdown
from mistletoe.core_tokens import (MatchObj, Delimiter, follows, shift_whitespace,
        is_control_char, deactivate_delimiters, preceded_by, succeeded_by,
        match_link_dest)


class TestCoreTokens(TestCase):
    def test_link_dest_rejects_ascii_controls(self):
        controls = [chr(i) for i in range(32) if chr(i) not in '\t\n\v\f\r']
        controls.append('\x7f')
        for control in controls:
            for escape in ('', '\\'):
                with self.subTest(control=repr(control), escape=escape):
                    source = '(b' + escape + control + 'c)'
                    self.assertIsNone(match_link_dest(source, 0))

    def test_control_link_destinations_render_as_text(self):
        for marker in ('', '!'):
            for escape in ('', '\\'):
                with self.subTest(marker=marker, escape=escape):
                    source = marker + '[a](b' + escape + '\x01c)'
                    self.assertEqual(markdown(source), '<p>' + source + '</p>\n')

    def test_link_destination_boundaries(self):
        for destination in ('b\x80c', 'b\x85c', 'b\x9fc', 'b\xa0c',
                            r'b\(c\)d', r'b\\c'):
            with self.subTest(destination=destination):
                self.assertEqual(
                    match_link_dest('(' + destination + ')', 0),
                    (1, len(destination) + 1, destination),
                )
        for separator in (' ', '\t', '\n'):
            with self.subTest(separator=repr(separator)):
                self.assertEqual(
                    markdown('[a](b' + separator + '"title")'),
                    '<p><a href="b" title="title">a</a></p>\n',
                )

    def test_angle_link_destinations_still_allow_controls(self):
        for control in ('\x00', '\x01', '\x1f', '\x7f'):
            with self.subTest(control=repr(control)):
                destination = 'b' + control + 'c'
                self.assertEqual(
                    match_link_dest('(<' + destination + '>)', 0),
                    (1, len(destination) + 3, destination),
                )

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
