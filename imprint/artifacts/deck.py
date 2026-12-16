"""The deck Kind: HTML slides shown one at a time (ADR 0457).

A deck's entry is HTML whose slides are the ``<section>`` elements directly
under ``<body>``, each with an ``id`` of its own, so a Comment, a speaker
note and the dashboard can name it. ``deck.js``, which the Artifact origin
adds to the entry, shows them.

Agents write speaker notes as the file ``notes.json``: an object from slide
id to text. A Version keeps them apart from its ``files``, as ``notes``
(``{'sha256', 'size'}``), because everything that leaves the person's devices
is made from ``files``: a Public link's bundle, a Presentation, a Demo, also
on a paired device whose release knows no decks.
"""

from __future__ import annotations

import json
import re

from . import anchors

KIND = 'deck'
NOTES = 'notes.json'
SLIDE_ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,63}')
NOTE_CHARS = 20_000
TITLE_CHARS = 80
_HEADINGS = ('h1', 'h2', 'h3')
_SLIDE_STEP = re.compile(r'section:nth-of-type\(([1-9][0-9]{0,4})\)')


# ── Slides ──

def _title(slide: anchors.Node) -> str:
    """What names a slide: its ``data-title``, ``aria-label`` or first
    heading, else its id. ``deck.js`` names them the same way."""
    heading = next((node for node in slide.walk() if node.tag in _HEADINGS), None)
    for found in (slide.attrs.get('data-title'), slide.attrs.get('aria-label'),
                  heading.text() if heading else None, slide.attrs.get('id')):
        text = anchors.collapse(found or '').strip()
        if text:
            return text[:TITLE_CHARS]
    return ''


def slides_of(html: str) -> list[dict]:
    """A deck's slides in order, each ``{'id', 'title'}``. ValueError when it
    has none, or when one cannot be told from the others."""
    body, unclosed = anchors.read_tree(html)
    sections = [item for item in body.items if isinstance(item, anchors.Node) and item.tag == 'section']
    if not sections:
        raise ValueError('A deck needs at least one slide: a <section id="..."> directly under <body>')
    if 'section' in unclosed:
        raise ValueError('A <section> has no closing </section>, so the slides after it would be inside it: '
                         'close every slide')
    slides: list[dict] = []
    for number, section in enumerate(sections, 1):
        slide = section.attrs.get('id') or ''
        if not SLIDE_ID.fullmatch(slide):
            raise ValueError(f'Slide {number} needs an id: a letter, then letters, digits, "_" or "-", at most 64 '
                             'characters, for example <section id="pricing">')
        if any(slide == other['id'] for other in slides):
            raise ValueError(f'Two slides have the id {slide!r}: give each <section> its own')
        slides.append({'id': slide, 'title': _title(section)})
    return slides


def check_entry(data: bytes) -> list[dict]:
    """The slides of an entry's bytes, or ValueError saying what to change."""
    try:
        html = data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('A deck\'s entry is UTF-8 HTML') from None
    return slides_of(html)


def slide_of(pin: dict | None, html: str) -> dict | None:
    """The slide an element pin is on; None when it is on none."""
    if not pin or pin.get('type') != 'element':
        return None
    step = _SLIDE_STEP.fullmatch(pin['path'].split(' > ', 1)[0])
    try:
        slides = slides_of(html) if step else []
    except ValueError:
        return None
    number = int(step.group(1)) if step else 0
    return slides[number - 1] if 0 < number <= len(slides) else None


# ── Speaker notes ──

def check_notes(data: bytes, slides: list[dict]) -> dict[str, str]:
    """The notes in ``notes.json``, or ValueError saying what to change."""
    try:
        found = json.loads(data.decode('utf-8'))
    except ValueError as error:  # not UTF-8, or not JSON
        raise ValueError(f'{NOTES} is not UTF-8 JSON: {error}') from None
    if not isinstance(found, dict):
        raise ValueError(f'{NOTES} is an object from slide id to that slide\'s notes')
    known = [slide['id'] for slide in slides]
    for slide, text in found.items():
        if slide not in known:
            raise ValueError(f'{NOTES} has notes for {slide!r}, which is no slide of this deck: {", ".join(known)}')
        if not isinstance(text, str):
            raise ValueError(f'The notes for {slide!r} in {NOTES} are not text')
        if len(text) > NOTE_CHARS:
            raise ValueError(f'The notes for {slide!r} have {len(text):,} characters; at most {NOTE_CHARS:,}')
    return found


def misnamed_notes(paths) -> str | None:
    """A file that looks meant as the speaker notes but would be an ordinary
    file, which a Public link shows: ``Notes.json``, ``slides/notes.json``."""
    return next((path for path in paths if path != NOTES and path.rsplit('/', 1)[-1].lower() == NOTES), None)


def every_file(version: dict) -> list[dict]:
    """A Version's files with its speaker notes, for the person, their agents
    and their paired devices. What others are given is made from
    ``version['files']`` alone."""
    notes = version.get('notes')
    if not notes:
        return version['files']
    return [*version['files'], {'path': NOTES, 'type': 'application/json', 'sha256': notes['sha256'],
                                'size': notes['size']}]


def shows_itself(kind: str) -> bool:
    """Whether the Artifact origin serves the entry itself rather than a
    viewer page around it (``?view``): pages and decks."""
    return kind in ('page', KIND)
