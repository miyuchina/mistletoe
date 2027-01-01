"""
Inline tokenizer for mistletoe.
"""

import html
import re


# replacement for html._charref which matches only entitydefs ending with ';',
# according to the CommonMark spec.
_markdown_charref = re.compile(r'&(#[0-9]{1,7};'
                               r'|#[xX][0-9a-fA-F]{1,6};'
                               r'|[^\t\n\f <&#;]{1,32};)')
_stdlib_charref: re.Pattern[str] = getattr(html, '_charref')


def tokenize(string, token_types):
    try:
        setattr(html, '_charref', _markdown_charref)
        *token_types, fallback_token = token_types
        tokens = find_tokens(string, token_types, fallback_token)
        token_buffer = []
        if tokens:
            prev = tokens[0]
            for curr in tokens[1:]:
                prev = eval_tokens(prev, curr, token_buffer)
            token_buffer.append(prev)
        return make_tokens(token_buffer, 0, len(string), string, fallback_token)
    finally:
        setattr(html, '_charref', _stdlib_charref)


def find_tokens(string, token_types, fallback_token):
    tokens = []
    for token_type in token_types:
        for m in token_type.find(string):
            tokens.append(ParseToken(m.start(), m.end(), m, string, token_type, fallback_token))
    return sorted(tokens)


def eval_tokens(x, y, token_buffer):
    r = relation(x, y)
    if r == 0:
        token_buffer.append(x)
        return y
    if r == 1:
        return x if x.cls.precedence >= y.cls.precedence else y
    if r == 2:
        x.append_child(y)
        return x
    return x


def eval_new_child(parent, child):
    """
    Places child, which parent contains, in the tree below parent, where a
    descent through the last child at each level would place it. The descent
    is a binary search over parent.spine, without recursion: each token on the
    spine contains whatever the next one contains, so the tokens that contain
    child come first.
    """
    spine = parent.spine
    lo, hi = 0, len(spine)
    while lo < hi:
        mid = (lo + hi) // 2
        if relation(spine[mid], child) == 2:
            lo = mid + 1
        else:
            hi = mid
    if lo == len(spine):
        innermost = spine[-1]
        if innermost.cls.parse_inner:
            innermost.children.append(child)
            spine.append(child)
        return
    owner = spine[lo - 1] if lo else parent
    last_child = spine[lo]
    r = relation(last_child, child)
    if r == 0:
        owner.children.append(child)
    elif r == 1 and last_child.cls.precedence < child.cls.precedence:
        owner.children[-1] = child
    else:
        return
    del spine[lo:]
    spine.append(child)


def relation(x, y):
    if x.end <= y.start:
        return 0      # x precedes y
    if x.end >= y.end:
        if x.parse_start <= y.start and x.parse_end >= y.end:
            return 2  # x contains y
        if x.parse_end <= y.start:
            return 3  # ignore y
    return 1          # x intersects y


def make_tokens(tokens, start, end, string, fallback_token):
    """
    Makes span tokens from tokens, the ParseTokens in string[start:end], and
    from the text around them. Each token is made after the tokens inside it,
    as in a recursive descent, but the descent keeps a stack of its own, so
    how deeply tokens nest is not limited by Python's recursion limit.
    """
    outermost = _Span(None, tokens, start, end, string, fallback_token)
    spans = [outermost]
    while spans:
        span = spans[-1]
        token = next(span.tokens, None)
        if token is None:
            spans.pop()
            children = span.finish()
            if span.owner is not None:
                t = span.owner.cls(span.owner.match)
                t.children = children
                spans[-1].add(t, span.owner.end)
        else:
            span.add_text(token.start)
            if token.cls.parse_inner:
                spans.append(_Span(token, token.children, token.parse_start, token.parse_end,
                                   token.string, token.fallback_token))
            else:
                span.add(token.cls(token.match), token.end)
    return outermost.made


class _Span:
    """
    One span of make_tokens' descent: the ParseToken it belongs to (None for
    the outermost), its ParseTokens not yet made, and the tokens made so far.
    """
    def __init__(self, owner, tokens, start, end, string, fallback_token):
        self.owner = owner
        self.tokens = iter(tokens)
        self.made = []
        self.prev_end = start
        self.end = end
        self.string = string
        self.fallback_token = fallback_token

    def add_text(self, end):
        if end > self.prev_end:
            t = self.fallback_token(html.unescape(self.string[self.prev_end:end]))
            if t is not None:
                self.made.append(t)

    def add(self, token, end):
        if token is not None:
            self.made.append(token)
        self.prev_end = end

    def finish(self):
        if self.prev_end != self.end:
            self.made.append(self.fallback_token(html.unescape(self.string[self.prev_end:self.end])))
        return self.made


class ParseToken:
    def __init__(self, start, end, match, string, cls, fallback_token):
        self.start = start
        self.end = end
        self.parse_start = match.start(cls.parse_group)
        self.parse_end = match.end(cls.parse_group)
        self.match = match
        self.string = string
        self.cls = cls
        self.fallback_token = fallback_token
        self.children = []
        # The last child, its last child, and so on down: kept by append_child
        # and eval_new_child for the token the tree is built from.
        self.spine = []

    def append_child(self, child):
        if self.cls.parse_inner:
            if not self.children:
                self.children.append(child)
                self.spine.append(child)
            else:
                eval_new_child(self, child)

    def make(self):
        if not self.cls.parse_inner:
            return self.cls(self.match)
        return make_tokens([self], self.start, self.end, self.string, self.fallback_token)[0]

    def __lt__(self, other):
        return self.start < other.start

    def __repr__(self):
        pattern = '<ParseToken span=({},{}) parse_span=({},{}) cls={} children={}>'
        return pattern.format(self.start, self.end,
                              self.parse_start, self.parse_end,
                              repr(self.cls.__name__), self.children)
