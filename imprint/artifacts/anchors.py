"""Where a Comment is pinned in a Version, and where that spot is in a later
one (ADR 0417).

A pin is one of three spots, or none for the whole Artifact:

- ``element``: an element of the page, by its path from the document's body
  (``main:nth-of-type(1) > p:nth-of-type(3)``, each step a tag and its place
  among its siblings of that tag; an empty path is the body), and the spot
  inside it as fractions of its box (``x``, ``y``);
- ``point``: a point of a picture, as fractions of the picture (``x``, ``y``);
- ``passage``: a passage of a document or code, by its ``quote`` and the
  ``prefix`` and ``suffix`` around it, all with their whitespace collapsed.

The pin script (``pin.js``) takes these spots in the Artifact's frame and
draws them; here they are checked, and ``refind`` says where a pin made on
one Version is in a later one: the same element, point or passage when it is
still there, else nowhere, and the Comment is listed as on its own Version.
A later Version is read as the browser first reads it, before its scripts
run, so a page its scripts build carries its pins only while its entry file
stays the same.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

PIN_TYPES = ('element', 'point', 'passage', 'board')
# A step of an element path: a tag name and its place among its siblings of
# that tag. The pin script stops at the last ancestor whose tag fits.
STEP = re.compile(r'[A-Za-z][A-Za-z0-9-]{0,63}:nth-of-type\([1-9][0-9]{0,4}\)')
MAX_STEPS = 64
QUOTE_CHARS = 500
CONTEXT_CHARS = 64
# How much text around a re-found passage its new pin keeps, as the pin
# script takes it.
CONTEXT = 32
# Kinds a point pin fits: the viewer shows them as one picture.
PICTURES = ('image', 'svg')

# Whitespace as the pin script counts it, the same characters in both.
_SPACE = re.compile('[\t\n\x0b\x0c\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+')


def collapse(text: str) -> str:
    """Text as pins quote it: every run of whitespace one space."""
    return _SPACE.sub(' ', text)


def _fraction(value) -> bool:
    # The range comes first: math.isfinite raises on an int too big for a float.
    return type(value) in (int, float) and 0 <= value <= 1 and math.isfinite(value)


def _context(value, limit: int, *, required: bool = False) -> bool:
    return isinstance(value, str) and len(value) <= limit and (bool(value.strip()) or not required)


def valid(pin) -> bool:
    """Whether ``pin`` is a spot in one of the forms above (None, the whole
    Artifact, is one too). Sync takes a Comment only with a valid pin."""
    if pin is None:
        return True
    if not isinstance(pin, dict):
        return False
    kind = pin.get('type')
    if kind == 'board':
        return (set(pin) == {'type', 'page', 'x', 'y'} and _context(pin['page'], 240, required=True)
                and all(type(pin[k]) in (float, int) and -100_000_000 <= pin[k] <= 100_000_000 for k in ('x', 'y')))
    if kind == 'element':
        if 'screen' in pin:
            return (isinstance(pin['screen'], str) and bool(re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', pin['screen']))
                    and valid({k: v for k, v in pin.items() if k != 'screen'}))
        path = pin.get('path')
        if not isinstance(path, str) or len(path) > 2048:
            return False
        steps = path.split(' > ') if path else []
        return (set(pin) == {'type', 'path', 'x', 'y'} and len(steps) <= MAX_STEPS
                and all(STEP.fullmatch(step) for step in steps) and _fraction(pin['x']) and _fraction(pin['y']))
    if kind == 'point':
        return set(pin) == {'type', 'x', 'y'} and _fraction(pin['x']) and _fraction(pin['y'])
    if kind == 'passage':
        return (set(pin) == {'type', 'quote', 'prefix', 'suffix'} and _context(pin['quote'], QUOTE_CHARS, required=True)
                and _context(pin['prefix'], CONTEXT_CHARS) and _context(pin['suffix'], CONTEXT_CHARS))
    return False


def clean(pin, kind: str) -> dict | None:
    """A pin the person made on a Version of ``kind``, in the form it is
    stored: ValueError when it is not one of the forms above or does not fit
    the Kind (a point is on a picture)."""
    if pin is None:
        return None
    if not isinstance(pin, dict):
        raise ValueError('pin is an object: an element, point or passage')
    if kind == 'canvas':
        if valid(pin) and (pin['type'] == 'board' or 'screen' in pin):
            return pin
        raise ValueError('Pin a canvas Comment to a board page or an element with a screen id.')
    if 'screen' in pin or pin.get('type') == 'board':
        raise ValueError('A screen or board pin is only for a canvas.')
    if pin.get('type') == 'element':
        pin = {'type': 'element', 'path': pin.get('path'), 'x': pin.get('x'), 'y': pin.get('y')}
    elif pin.get('type') == 'point':
        pin = {'type': 'point', 'x': pin.get('x'), 'y': pin.get('y')}
    elif pin.get('type') == 'passage':
        pin = {'type': 'passage', **{key: collapse(str(pin.get(key) or '')) for key in ('quote', 'prefix', 'suffix')}}
    if not valid(pin):
        raise ValueError('pin is not a spot Istaryo knows: an element path with fractions of its box, a point as '
                         f'fractions of the picture, or a quoted passage of at most {QUOTE_CHARS} characters')
    if pin['type'] == 'point' and kind not in PICTURES:
        raise ValueError(f'a point pin is on a picture; this Version is a {kind}')
    return pin


# ── A Version as the browser first reads it ──

@dataclass(frozen=True)
class Surface:
    """What ``refind`` reads of a Version: its Kind, its entry file's
    SHA-256, the paths of its elements (lower case) with the start of each
    one's text, and its readable text, whitespace collapsed."""
    kind: str
    entry: str
    elements: dict = field(default_factory=dict)
    text: str = ''
    screens: frozenset[str] = frozenset()
    pages: frozenset[str] = frozenset()


_VOID = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track',
                   'wbr', 'param', 'keygen', 'frame'})
_HEAD = frozenset({'base', 'link', 'meta', 'title', 'style', 'script', 'noscript', 'template'})
_UNREAD = frozenset({'script', 'style', 'noscript', 'template'})
_CLOSES_P = frozenset({'address', 'article', 'aside', 'blockquote', 'details', 'div', 'dl', 'fieldset', 'figcaption',
                       'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header', 'hgroup', 'hr',
                       'main', 'menu', 'nav', 'ol', 'p', 'pre', 'section', 'table', 'ul', 'li', 'dd', 'dt'})
# A start tag of the key closes an open element among the values, up to the
# nearest of the scope's boundaries.
_CLOSES = {'li': ({'li'}, {'ul', 'ol'}), 'dt': ({'dt', 'dd'}, {'dl'}), 'dd': ({'dt', 'dd'}, {'dl'}),
           'td': ({'td', 'th'}, {'tr', 'table'}), 'th': ({'td', 'th'}, {'tr', 'table'}),
           'tr': ({'tr', 'td', 'th'}, {'tbody', 'thead', 'tfoot', 'table'}),
           'tbody': ({'tbody', 'thead', 'tfoot', 'tr', 'td', 'th'}, {'table'}),
           'thead': ({'tbody', 'thead', 'tfoot', 'tr', 'td', 'th'}, {'table'}),
           'tfoot': ({'tbody', 'thead', 'tfoot', 'tr', 'td', 'th'}, {'table'}),
           'option': ({'option'}, {'select', 'datalist', 'optgroup'}),
           'optgroup': ({'option', 'optgroup'}, {'select'})}
_FOREIGN = frozenset({'svg', 'math'})


class Node:
    """An element of a page's body."""
    __slots__ = ('tag', 'attrs', 'items')

    def __init__(self, tag: str, attrs: dict | None = None):
        self.tag = tag
        self.attrs: dict[str, str | None] = attrs or {}
        self.items: list = []  # child elements and text, in document order

    def walk(self):
        """The elements inside this one, in document order."""
        waiting = self.items[::-1]
        while waiting:
            item = waiting.pop()
            if isinstance(item, Node):
                yield item
                waiting.extend(item.items[::-1])

    def text(self) -> str:
        """The text it shows, without scripts, styles, templates and noscript."""
        return ''.join(item if isinstance(item, str) else '' if item.tag in _UNREAD else item.text()
                       for item in self.items)


class _Reader(HTMLParser):
    """The body of an HTML document as a tree, with the end tags HTML lets
    a page leave out put back as browsers do for common markup. Not the full
    HTML parsing algorithm: a pin it cannot place is listed as on its own
    Version, never put on a wrong element."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.body: Node | None = None
        self.stack: list[Node] = []

    def _in_head(self) -> bool:
        return bool(self.stack) and self.stack[0].tag == '#head'

    def _open_body(self) -> None:
        if self.body is None:
            self.body = Node('body')
        self.stack = [self.body]

    def _foreign(self) -> bool:
        return any(node.tag in _FOREIGN for node in self.stack)

    def _close(self, closed: set[str], bounds: set[str]) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[index].tag
            if tag in bounds:
                return
            if tag in closed:
                del self.stack[index:]
                return

    def _start(self, tag: str, attrs: list, empty: bool) -> None:
        if tag in ('html', 'head'):
            return
        if tag == 'body':
            if self.body is None or self._in_head():
                self._open_body()
            return
        if self.body is None and tag in _HEAD:
            head = Node('#head')
            self.stack = [head] if tag in _VOID or empty else [head, Node(tag)]
            return
        if self.body is None or self._in_head():
            self._open_body()
        if not self._foreign():
            if tag in _CLOSES_P:
                self._close({'p'}, {'button', 'table', 'td', 'th'})
            if tag in _CLOSES:
                self._close(*_CLOSES[tag])
            if tag == 'tr' and self.stack[-1].tag == 'table':
                tbody = Node('tbody')
                self.stack[-1].items.append(tbody)
                self.stack.append(tbody)
        foreign = self._foreign() or tag in _FOREIGN
        node = Node(tag, dict(reversed(attrs)))  # of an attribute given twice, the first counts
        self.stack[-1].items.append(node)
        if not (tag in _VOID or (empty and foreign)):
            self.stack.append(node)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def handle_endtag(self, tag):
        if self._in_head():
            if len(self.stack) > 1 and self.stack[-1].tag == tag:
                self.stack.pop()
            return
        if self.body is None or tag in ('html', 'body', 'head'):
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if self.body is None or self._in_head():
            if len(self.stack) > 1 or not data.strip():
                return  # a title or style in the head, or the space between tags there
            self._open_body()
        self.stack[-1].items.append(data)


def read_tree(html: str) -> tuple[Node, list[str]]:
    """The body of an HTML document, and the tags of the elements it opens
    and never closes."""
    reader = _Reader()
    reader.feed(html)
    reader.close()
    if reader.body is None:
        return Node('body'), []
    return reader.body, [node.tag for node in reader.stack[1:]]


def read_html(html: str) -> tuple[dict[str, str], str]:
    """The element paths of an HTML document's body (lower case), each with
    the start of its text, and the body's readable text, whitespace
    collapsed, as the pin script reads them: without what scripts, styles,
    templates and noscript hold."""
    body, _ = read_tree(html)
    elements: dict[str, str] = {}

    def walk(node: Node, path: str) -> str:
        counts: dict[str, int] = {}
        text = []
        for item in node.items:
            if isinstance(item, str):
                text.append(item)
                continue
            counts[item.tag] = counts.get(item.tag, 0) + 1
            step = f'{item.tag}:nth-of-type({counts[item.tag]})'
            inner = walk(item, f'{path} > {step}' if path else step)
            if item.tag not in _UNREAD:
                text.append(inner)
        whole = ''.join(text)
        elements[path] = collapse(whole).strip()[:80]
        return whole

    text = walk(body, '')
    return elements, collapse(text)


def surface(kind: str, entry_sha: str, html: str | None) -> Surface:
    """A Version as ``refind`` reads it: ``html`` is its page, or the viewer
    page Imprint shows it through; None for a picture."""
    if html is None:
        return Surface(kind, entry_sha)
    elements, text = read_html(html)
    return Surface(kind, entry_sha, elements, text)


# ── Finding a spot again ──

def _common_end(a: str, b: str) -> int:
    count = 0
    while count < len(a) and count < len(b) and a[-1 - count] == b[-1 - count]:
        count += 1
    return count


def _common_start(a: str, b: str) -> int:
    count = 0
    while count < len(a) and count < len(b) and a[count] == b[count]:
        count += 1
    return count


def find_passage(text: str, quote: str, prefix: str = '', suffix: str = '') -> int | None:
    """Where ``quote`` is in ``text``: its one place, else the place whose
    text before and after is most like ``prefix`` and ``suffix``, the first
    of equals. None when it is not there. The pin script finds a passage in
    the frame the same way."""
    if not quote:
        return None
    best, score, start = None, -1, text.find(quote)
    while start != -1:
        end = start + len(quote)
        found = _common_end(text[max(0, start - len(prefix)):start], prefix) \
            + _common_start(text[end:end + len(suffix)], suffix)
        if found > score:
            best, score = start, found
        start = text.find(quote, start + 1)
    return best


def refind(pin: dict | None, made_on: dict, target: Surface) -> dict | None:
    """The pin of a Comment made on the Version ``made_on`` (its ``kind``
    and the SHA-256 of its entry file, ``entry``) as it is drawn on the later
    Version ``target``, or None when its spot is not there: the same element
    path, a point while the Version is still a picture, the same passage with
    the text now around it. An entry file that did not change keeps every
    pin."""
    if pin is None or not valid(pin):
        return None
    if 'screen' in pin:
        return pin if pin['screen'] in target.screens else None
    if pin['type'] == 'board':
        return pin if pin['page'] in target.pages else None
    if made_on.get('entry') == target.entry and made_on.get('kind') == target.kind:
        return pin
    if pin['type'] == 'element':
        return pin if target.elements and pin['path'].lower() in target.elements else None
    if pin['type'] == 'point':
        return pin if target.kind in PICTURES and made_on.get('kind') in PICTURES else None
    return on_text(pin, target)


def on_text(pin: dict, target: Surface) -> dict | None:
    """A passage pin as the text of ``target`` has it: the quote where
    ``find_passage`` finds it, with the text around it there, or None when
    the quote is not in it."""
    quote = collapse(pin['quote'])
    start = find_passage(target.text, quote, collapse(pin['prefix']), collapse(pin['suffix']))
    if start is None:
        return None
    end = start + len(quote)
    return {'type': 'passage', 'quote': quote, 'prefix': target.text[max(0, start - CONTEXT):start],
            'suffix': target.text[end:end + CONTEXT]}


def describe(pin: dict | None, hint: str = '') -> str:
    """A pin in words, for agents and the command line."""
    if pin is None:
        return 'the whole Artifact'
    if pin['type'] == 'element':
        screen = f'screen {pin["screen"]} · ' if 'screen' in pin else ''
        where = f'{screen}element {pin["path"] or "body"}'
        return f'{where} ({hint!r})' if hint else where
    if pin['type'] == 'point':
        return f'the picture at {round(pin["x"] * 100)}% across, {round(pin["y"] * 100)}% down'
    if pin['type'] == 'board':
        return f'board {pin["page"]!r} at ({pin["x"]}, {pin["y"]})'
    quote = pin['quote'] if len(pin['quote']) <= 120 else pin['quote'][:119] + '…'
    return f'the passage {quote!r}'
