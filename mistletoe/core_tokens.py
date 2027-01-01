import re
import sys
from unicodedata import category


whitespace = {' ', '\t', '\n', '\x0b', '\x0c', '\r'}
unicode_whitespace = {'\t', '\n', '\x0b', '\x0c', '\r', '\x1c', '\x1d', '\x1e',
        '\x1f', ' ', '\x85', '\xa0', '\u1680', '\u2000', '\u2001', '\u2002',
        '\u2003', '\u2004', '\u2005', '\u2006', '\u2007', '\u2008', '\u2009',
        '\u200a', '\u2028', '\u2029', '\u202f', '\u205f', '\u3000'}

# punctuation: _ASCII and Unicode punctuation characters_ as defined at
# <https://spec.commonmark.org/0.31.2/#ascii-punctuation-character> and
# <https://spec.commonmark.org/0.31.2/#unicode-punctuation-character>
# (since 0.31, Unicode symbols, category S, count as punctuation too)
unicode_chrs = (chr(i) for i in range(sys.maxunicode + 1))
punctuation = set.union(
        {'!', '"', '#', '$', '%', '&', '\'', '(', ')', '*', '+', ',',
        '-', '.', '/', ':', ';', '<', '=', '>', '?', '@', '[', '\\',
        ']', '^', '_', '`', '{', '|', '}', '~'},
        {c for c in unicode_chrs if category(c)[0] in ('P', 'S')},
)

code_pattern = re.compile(r"(?<!\\|`)(?:\\\\)*(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)


_code_matches: list[re.Match[str]] = []


# Stands for the text of a MatchObj field that is read from the match's
# string only when it is asked for.
UNREAD = object()


def find_core_tokens(string, root):
    delimiters = []
    matches = []
    escaped = False
    in_delimiter_run = None
    in_image = False
    start = 0
    i = 0
    code_matches = iter(code_pattern.finditer(string))
    code_match = next(code_matches, None)
    bracket_prefix = _unescaped_bracket_prefix(string) if root and root.footnotes else None
    while i < len(string):
        while code_match is not None and code_match.start() < i:
            # A link can skip an opening backtick. If its match crosses the
            # end of that link, search again from the first unskipped position.
            # Refer to test_code_spans_inside_and_after_links in test/test_core_tokens.py.
            if code_match.end() > i:
                code_matches = iter(code_pattern.finditer(string, i))
            code_match = next(code_matches, None)
        if code_match is not None and i == code_match.start():
            if in_delimiter_run is not None:
                delimiters.append(Delimiter(start, i if not escaped else i - 1, string))
                in_delimiter_run = None
                escaped = False
            _code_matches.append(code_match)
            i = code_match.end()
            code_match = next(code_matches, None)
            continue
        c = string[i]
        if c == '\\' and not escaped:
            escaped = True
            i += 1
            continue
        if in_delimiter_run is not None and (c != in_delimiter_run or escaped):
            delimiters.append(Delimiter(start, i if not escaped else i - 1, string))
            in_delimiter_run = None
        if in_delimiter_run is None and (c == '*' or c == '_') and not escaped:
            in_delimiter_run = c
            start = i
        if not escaped:
            if c == '[':
                if not in_image:
                    delimiters.append(Delimiter(i, i + 1, string))
                else:
                    delimiters.append(Delimiter(i - 1, i + 1, string))
                    in_image = False
            elif c == '!':
                in_image = True
            elif c == ']':
                i = find_link_image(string, i, delimiters, matches, root, bracket_prefix)
            elif in_image:
                in_image = False
        else:
            escaped = False
        i += 1
    if in_delimiter_run:
        delimiters.append(Delimiter(start, i, string))
    process_emphasis(string, None, delimiters, matches)
    return matches


def _unescaped_bracket_prefix(string):
    """Count unescaped square brackets up to each position in a span."""
    counts = [0]
    escaped = False
    for c in string:
        if c == '\\' and not escaped:
            escaped = True
            counts.append(counts[-1])
            continue
        counts.append(counts[-1] + (not escaped and c in '[]'))
        escaped = False
    return counts


def find_link_image(string, offset, delimiters, matches, root=None, bracket_prefix=None):
    for i in range(len(delimiters) - 1, -1, -1):
        delimiter = delimiters[i]
        # found a link/image delimiter
        if delimiter.type in ('[', '!['):
            # not active, remove delimiter
            if not delimiter.active:
                delimiters.pop(i)
                return offset
            match = match_link_image(string, offset, delimiter, root, bracket_prefix)
            # found match
            if match:
                # parse for emphasis
                process_emphasis(string, i, delimiters, matches)
                # append current match
                matches.append(match)
                # if match is a link, set all previous links to be inactive
                if delimiter.type == '[':
                    deactivate_delimiters(delimiters, i, '[')
                # shift index till end of match
                return match.end() - 1
            # no match, remove delimiter
            delimiters.pop(i)
            return offset
    # no link/image delimiter
    return offset


def process_emphasis(string, stack_bottom, delimiters, matches):
    # The delimiters from stack_bottom on are kept in two lists: those read so far and still
    # in play, in order (passed), and those not read yet, nearest last (ahead). The closer
    # being read is at curr_pos = base + len(passed) in the delimiter list. Each delimiter
    # that is dropped or read comes off the end of a list, so no list is copied or shifted.
    base = stack_bottom or 0
    passed = []
    ahead = delimiters[base:][::-1]
    star_bottom = stack_bottom
    underscore_bottom = stack_bottom
    closer = next_closer(passed, ahead)
    while closer is not None:
        curr_pos = base + len(passed)
        bottom = star_bottom if closer.type[0] == '*' else underscore_bottom
        open_pos = matching_opener(passed, closer, 0 if bottom is None else bottom + 1 - base)
        if open_pos is not None:
            opener = passed[open_pos]
            n = 2 if closer.number >= 2 and opener.number >= 2 else 1
            start = opener.end - n
            end = closer.start + n
            match = MatchObj(start, end, (start + n, end - n, UNREAD), string=string)
            match.type = 'Strong' if n == 2 else 'Emphasis'
            match.delimiter = string[start]
            matches.append(match)
            # remove all delimiters in between
            del passed[open_pos + 1:]
            # remove appropriate number of chars from delimiters
            if not opener.remove(n, left=False):
                passed.pop()
            if not closer.remove(n, left=True):
                ahead.pop()
                # read on from the delimiter before the closer
                if passed:
                    ahead.append(passed.pop())
        else:
            bottom = curr_pos - 1 if curr_pos > 1 else None
            if closer.type[0] == '*':
                star_bottom = bottom
            else:
                underscore_bottom = bottom
            ahead.pop()
            if closer.open:
                passed.append(closer)
        closer = next_closer(passed, ahead)
    del delimiters[stack_bottom:]


def match_link_image(string, offset, delimiter, root=None, bracket_prefix=None):
    image = delimiter.type == '!['
    start = delimiter.start
    text_start = start + delimiter.number
    text_end = offset
    # inline link
    if follows(string, offset, '('):
        # link destination
        match_info = match_link_dest(string, offset + 1)
        if match_info is not None:
            dest_start, dest_end, dest = match_info
            # link title
            match_info = match_link_title(string, dest_end)
            if match_info is not None:
                title_start, title_end, title = match_info
                # assert closing paren
                paren_index = shift_whitespace(string, title_end)
                if paren_index < len(string) and string[paren_index] == ')':
                    end = paren_index + 1
                    match = MatchObj(start, end,
                                      (text_start, text_end, UNREAD),
                                      (dest_start, dest_end, dest),
                                      (title_start, title_end, title), string=string)
                    match.type = 'Link' if not image else 'Image'
                    match.dest_type = "angle_uri" if dest_start < dest_end and string[dest_start] == "<" else "uri"
                    match.title_delimiter = string[title_start] if title_start < title_end else None
                    return match
    # footnote link
    if follows(string, offset, '['):
        # full footnote link: [label][dest]
        result = match_link_label(string, offset + 1, root)
        if result:
            match_info, (dest, title) = result
            end = match_info[1]
            match = MatchObj(start, end,
                              (text_start, text_end, UNREAD),
                              (-1, -1, dest),
                              (-1, -1, title), string=string)
            match.type = 'Link' if not image else 'Image'
            match.label = match_info[2]
            match.dest_type = "full"
            return match
        ref = None
        text = None
        if root and root.footnotes and (bracket_prefix is None or bracket_prefix[text_start] == bracket_prefix[text_end]):
            text = string[text_start:text_end]
            ref = get_link_label(text, root)
        if ref:
            # compact (collapsed) footnote link: [dest][]
            if follows(string, offset + 1, ']'):
                dest, title = ref
                end = offset + 3
                match = MatchObj(start, end,
                                  (text_start, text_end, text),
                                  (-1, -1, dest),
                                  (-1, -1, title))
                match.type = 'Link' if not image else 'Image'
                match.dest_type = "collapsed"
                return match
        return None
    # shortcut footnote link: [dest]
    ref = None
    text = None
    if root and root.footnotes and (bracket_prefix is None or bracket_prefix[text_start] == bracket_prefix[text_end]):
        text = string[text_start:text_end]
        ref = get_link_label(text, root)
    if ref:
        dest, title = ref
        end = offset + 1
        match = MatchObj(start, end,
                          (text_start, text_end, text),
                          (-1, -1, dest),
                          (-1, -1, title))
        match.type = 'Link' if not image else 'Image'
        match.dest_type = "shortcut"
        return match
    return None


def match_link_dest(string, offset):
    offset = shift_whitespace(string, offset + 1)
    if offset == len(string):
        return None
    if string[offset] == '<':
        escaped = False
        for i in range(offset + 1, len(string)):
            c = string[i]
            if c == '\\' and not escaped:
                escaped = True
            elif c == '\n' or (c == '<' and not escaped):
                return None
            elif c == '>' and not escaped:
                return offset, i + 1, string[offset + 1:i]
            elif escaped:
                escaped = False
        return None
    else:
        escaped = False
        count = 1
        for i in range(offset, len(string)):
            c = string[i]
            if c == '\\' and not escaped:
                escaped = True
            elif c in whitespace:
                return offset, i, string[offset:i]
            elif is_control_char(c):
                # No ASCII control character, escaped or not (CommonMark 6.3).
                return None
            elif not escaped:
                if c == '(':
                    count += 1
                elif c == ')':
                    count -= 1
            else:
                escaped = False
            if count == 0:
                return offset, i, string[offset:i]
        return None


def match_link_title(string, offset):
    offset = shift_whitespace(string, offset)
    if offset == len(string):
        return None
    if string[offset] == ')':
        return offset, offset, ''
    if string[offset] == '"':
        closing = '"'
    elif string[offset] == "'":
        closing = "'"
    elif string[offset] == '(':
        closing = ')'
    else:
        return None
    escaped = False
    for i in range(offset + 1, len(string)):
        c = string[i]
        if c == '\\' and not escaped:
            escaped = True
        elif c == closing and not escaped:
            return offset, i + 1, string[offset + 1:i]
        elif escaped:
            escaped = False
    return None


def match_link_label(string, offset, root=None):
    start = -1
    end = -1
    escaped = False
    for i in range(offset, len(string)):
        c = string[i]
        if c == '\\' and not escaped:
            escaped = True
        elif c == '[' and not escaped:
            if start == -1:
                start = i
            else:
                return None
        elif c == ']' and not escaped:
            end = i
            label = string[start + 1:end]
            match_info = start, end + 1, label
            if label.strip() != '':
                ref = root.footnotes.get(normalize_label(label), None)
                if ref is not None:
                    return match_info, ref
                return None
            return None
        elif escaped:
            escaped = False
    return None


def get_link_label(text, root):
    """
    Normalize and look up `text` among the footnotes.
    Returns (destination, title) if successful, otherwise None.
    """
    if not root:
        return None
    escaped = False
    for c in text:
        if c == '\\' and not escaped:
            escaped = True
        elif (c == '[' or c == ']') and not escaped:
            return None
        elif escaped:
            escaped = False
    if text.strip() != '':
        return root.footnotes.get(normalize_label(text), None)
    return None


def normalize_label(text):
    return ' '.join(text.split()).casefold()


def next_closer(passed, ahead):
    """
    Moves the delimiters before the next closer from the end of ahead to passed,
    and returns that closer, which stays at the end of ahead, or None.
    """
    while ahead:
        delimiter = ahead[-1]
        if hasattr(delimiter, 'close') and delimiter.close:
            return delimiter
        passed.append(ahead.pop())
    return None


def matching_opener(passed, closer, lowest):
    """
    The index of the last delimiter in passed, from lowest on, that is an opener
    closer closes, or None.
    """
    for index in range(len(passed) - 1, lowest - 1, -1):
        delimiter = passed[index]
        if (hasattr(delimiter, 'open')
                and delimiter.open
                and delimiter.closed_by(closer)):
            return index
    return None


def is_opener(start, end, string):
    if string[start] == '*':
        return is_left_delimiter(start, end, string)
    is_right = is_right_delimiter(start, end, string)
    return (is_left_delimiter(start, end, string)
            and (not is_right
                 or (is_right and preceded_by(start, string, punctuation))))


def is_closer(start, end, string):
    if string[start] == '*':
        return is_right_delimiter(start, end, string)
    is_left = is_left_delimiter(start, end, string)
    return (is_right_delimiter(start, end, string)
            and (not is_left
                 or (is_left and succeeded_by(end, string, punctuation))))


def is_left_delimiter(start, end, string):
    return (not succeeded_by(end, string, unicode_whitespace)
            and (not succeeded_by(end, string, punctuation)
                 or preceded_by(start, string, punctuation)
                 or preceded_by(start, string, unicode_whitespace)))


def is_right_delimiter(start, end, string):
    return (not preceded_by(start, string, unicode_whitespace)
            and (not preceded_by(start, string, punctuation)
                 or succeeded_by(end, string, unicode_whitespace)
                 or succeeded_by(end, string, punctuation)))


def preceded_by(start, string, charset):
    preceding_char = string[start - 1] if start > 0 else ' '
    return preceding_char in charset


def succeeded_by(end, string, charset):
    succeeding_char = string[end] if end < len(string) else ' '
    return succeeding_char in charset


def is_control_char(char):
    return ord(char) < 32 or ord(char) == 127


def follows(string, index, char):
    return index + 1 < len(string) and string[index + 1] == char


def shift_whitespace(string, index):
    for i in range(index, len(string)):
        if string[i] not in whitespace:
            return i
    return len(string)


def deactivate_delimiters(delimiters, index, delimiter_type):
    for delimiter in delimiters[:index]:
        if delimiter.type == delimiter_type:
            delimiter.active = False


class Delimiter:
    def __init__(self, start, end, string):
        self.type = string[start:end]
        self.number = end - start
        self.active = True
        self.start = start
        self.end = end
        if self.type.startswith(('*', '_')):
            self.open = is_opener(start, end, string)
            self.close = is_closer(start, end, string)

    def remove(self, n, left=True):
        if self.number - n == 0:
            return False
        if left:
            self.start = self.start + n
            self.number = self.end - self.start
            self.type = self.type[n:]
            return True
        # Trim closing markers from the right so type matches start/end.
        self.end = self.end - n
        self.number = self.end - self.start
        self.type = self.type[:-n]
        return True

    def closed_by(self, other):
        if self.type[0] != other.type[0]:
            return False
        if self.open and self.close or other.open and other.close:
            # if either of the delimiters can both open and close emphasis, then additional
            # restrictions apply: the sum of the lengths of the delimiter runs
            # containing the opening and closing delimiters must not be a multiple of 3
            # unless both lengths are multiples of 3.
            return ((self.number + other.number) % 3 != 0
                    or (self.number % 3 == 0 and other.number % 3 == 0))
        return True

    def __repr__(self):
        if not self.type.startswith(('*', '_')):
            return '<Delimiter type={} active={}>'.format(repr(self.type), self.active)
        return '<Delimiter type={} active={} open={} close={}>'.format(repr(self.type), self.active, self.open, self.close)


class MatchObj:
    # Populated by the parser for the corresponding emphasis or link match.
    type: str
    delimiter: str
    dest_type: str
    title_delimiter: str | None
    label: str

    def __init__(self, start, end, *fields, string=''):
        self._start = start
        self._end = end
        self._fields = fields
        self._string = string

    @property
    def fields(self):
        # A field given as (start, end, UNREAD) reads its text from the string
        # only when asked for it.
        return tuple((start, end, self._string[start:end] if text is UNREAD else text)
                     for start, end, text in self._fields)

    def start(self, n=0):
        if n == 0:
            return self._start
        return self._fields[n - 1][0]

    def end(self, n=0):
        if n == 0:
            return self._end
        return self._fields[n - 1][1]

    def group(self, n=0):
        if n == 0:
            return ''.join([field[2] for field in self.fields])
        return self.fields[n - 1][2]

    def __repr__(self):
        return '<MatchObj fields={} start={} end={}>'.format(self.fields, self._start, self._end)
