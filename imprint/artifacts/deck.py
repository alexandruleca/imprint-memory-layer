"""The deck Kind: HTML slides shown one at a time (ADR 0448).

A deck's entry is HTML whose slides are the ``<section>`` elements that are
direct children of ``<body>``. Each slide needs a unique ``id`` so Comments,
notes and the dashboard can name it. Speaker notes live in ``notes.json``
beside the entry: an object from slide id to text. That file stays on the
person's devices; Public links, Presentations and Demos leave it out.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser

KIND = 'deck'
# Speaker notes: one object, slide id → text. Never leaves through a Public
# link, a Presentation or a Demo.
NOTES = 'notes.json'
# A slide's id: a letter, then letters, digits, "_" or "-", at most 64 chars.
SLIDE_ID = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
NOTES_CHARS = 20_000


_HEAD = frozenset({'base', 'link', 'meta', 'title', 'style', 'script', 'noscript', 'template'})


class _Slides(HTMLParser):
    """Top-level ``<section>`` children of ``<body>`` and each one's id.
    Markup without an explicit ``<body>`` is treated as the body, as browsers do."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.in_body = False
        self.sections: list[tuple[str | None, str]] = []  # (id, title-ish text start)
        self._section_depth = 0
        self._text: list[str] = []
        self._capture = False
        self._in_head = False

    def _open_body(self) -> None:
        self.in_body = True
        self._in_head = False
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ('html',):
            return
        if tag == 'head':
            self._in_head = True
            return
        if tag == 'body':
            self._open_body()
            return
        if self._in_head or (not self.in_body and tag in _HEAD):
            return
        if not self.in_body:
            self._open_body()
        if self.depth == 0 and tag == 'section':
            found = {name.lower(): value for name, value in attrs}
            self.sections.append((found.get('id'), ''))
            self._section_depth = 1
            self._text = []
            self._capture = True
            self.depth += 1
            return
        if self._capture and tag == 'section':
            self._section_depth += 1
        self.depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == 'head':
            self._in_head = False
            return
        if tag == 'body':
            self.in_body = False
            self.depth = 0
            self._capture = False
            return
        if tag in ('html',) or not self.in_body or self.depth <= 0:
            return
        self.depth -= 1
        if self._capture and tag == 'section':
            self._section_depth -= 1
            if self._section_depth == 0:
                text = ' '.join(''.join(self._text).split())
                identity, _ = self.sections[-1]
                self.sections[-1] = (identity, text[:80])
                self._capture = False
                self._text = []

    def handle_data(self, data):
        if self._capture and self._section_depth == 1:
            self._text.append(data)


def slides_of(html: str) -> list[dict]:
    """The slides of a deck's entry HTML: each ``{id, title}``, in order.
    ValueError when there are none, or when Istaryo cannot tell them apart
    (a missing or duplicate id)."""
    if not isinstance(html, str) or not html.strip():
        raise ValueError('A deck\'s entry is HTML with one <section> per slide')
    reader = _Slides()
    try:
        reader.feed(html)
        reader.close()
    except Exception as error:  # malformed markup the parser cannot finish
        raise ValueError(f'The deck\'s HTML could not be read: {error}') from None
    if not reader.sections:
        raise ValueError('A deck needs at least one slide: a <section> that is a direct child of <body>, '
                         'each with its own id')
    seen: set[str] = set()
    found = []
    for index, (identity, title) in enumerate(reader.sections, start=1):
        if not identity or not SLIDE_ID.fullmatch(identity):
            raise ValueError(f'Slide {index} needs an id Istaryo can tell apart: a letter, then letters, digits, '
                             '"_" or "-", at most 64 characters (for example id="pricing")')
        if identity in seen:
            raise ValueError(f'Two slides share the id {identity!r}: give each <section> its own id')
        seen.add(identity)
        found.append({'id': identity, 'title': title or identity})
    return found


def check_entry(data: bytes) -> list[dict]:
    """The slides of a deck entry's bytes, or ValueError naming what to change."""
    text = data.decode('utf-8')
    try:
        return slides_of(text)
    except UnicodeDecodeError as error:
        raise ValueError('A deck\'s entry is UTF-8 HTML') from error


def check_notes(data: bytes | None, slides: list[dict]) -> dict[str, str] | None:
    """``notes.json`` as stored, or None when the Version has none. ValueError
    when it is present but not an object from known slide ids to text."""
    if data is None:
        return None
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as error:
        raise ValueError(f'{NOTES} must be UTF-8 JSON') from error
    try:
        found = json.loads(text)
    except ValueError as error:
        raise ValueError(f'{NOTES} must be JSON: {error}') from None
    if not isinstance(found, dict) or any(not isinstance(key, str) for key in found):
        raise ValueError(f'{NOTES} is an object whose keys are slide ids and whose values are the notes\' text')
    known = {slide['id'] for slide in slides}
    notes: dict[str, str] = {}
    for key, value in found.items():
        if key not in known:
            raise ValueError(f'{NOTES} names {key!r}, which is not a slide id in the entry; '
                             f'known slides: {", ".join(sorted(known))}')
        if not isinstance(value, str):
            raise ValueError(f'{NOTES}[{key!r}] must be text')
        if len(value) > NOTES_CHARS:
            raise ValueError(f'{NOTES}[{key!r}] is {len(value):,} characters; at most {NOTES_CHARS:,}')
        notes[key] = value
    return notes


def check_version(entry_data: bytes, files: dict[str, bytes | None], *, notes_sha: str | None = None,
                  load=None) -> list[dict]:
    """Validate a deck Version's entry and optional notes. ``files`` maps path
    to bytes for files this publish adds (None removes); ``load(sha)`` reads a
    carried notes file by SHA when it is not in ``files``. Returns the slides."""
    slides = check_entry(entry_data)
    if NOTES in files:
        data = files[NOTES]
        if data is None:
            return slides
        check_notes(data, slides)
        return slides
    if notes_sha and load is not None:
        check_notes(load(notes_sha), slides)
    return slides


def is_notes(path: str) -> bool:
    """Whether ``path`` is the reserved speaker-notes file."""
    return path == NOTES


def without_notes(files: list[dict]) -> list[dict]:
    """A Version's files with speaker notes left out (Public links, Demos)."""
    return [item for item in files if not is_notes(item['path'])]


def shows_itself(kind: str) -> bool:
    """Whether the Artifact origin serves the entry as the page itself, with
    no ``?view`` wrapper: pages and decks."""
    return kind in ('page', KIND)


def slide_of(pin: dict | None, html: str) -> dict | None:
    """The slide a pin sits on, or None when the pin is not an element under
    a top-level section, or the HTML has no slides Istaryo can read."""
    if not pin or pin.get('type') != 'element':
        return None
    try:
        slides = slides_of(html)
    except ValueError:
        return None
    path = pin.get('path') or ''
    # Top-level sections are section:nth-of-type(n) as the pin script counts
    # siblings of that tag under the body.
    if not path:
        return None
    first = path.split(' > ', 1)[0]
    match = re.fullmatch(r'section:nth-of-type\(([1-9][0-9]{0,4})\)', first)
    if match is None:
        return None
    index = int(match.group(1)) - 1
    if index < 0 or index >= len(slides):
        return None
    return slides[index]


def slide_label(slide: dict | None) -> str:
    """What a Comment lists for its slide, or empty."""
    if not slide:
        return ''
    title = (slide.get('title') or '').strip()
    if title and title != slide['id']:
        return f"slide {slide['id']} ({title})"
    return f"slide {slide['id']}"


__all__ = ['KIND', 'NOTES', 'NOTES_CHARS', 'SLIDE_ID', 'slides_of', 'check_entry', 'check_notes', 'check_version',
           'is_notes', 'without_notes', 'shows_itself', 'slide_of', 'slide_label']
