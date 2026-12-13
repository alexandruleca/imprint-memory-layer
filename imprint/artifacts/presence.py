"""Presence during a Presentation, the person's device's side (ADR 0425; the
contract is docs/public-link-channels.md, "Presence").

A visitor's viewer seals each presence message (``hello``, ``pointer``,
``ping``, ``where``) as a visitor Comment is sealed, under its own key:
AES-256-GCM under HKDF-SHA256(link key, info ``imprint-presence-v1``), 12
random bytes of nonce before the ciphertext and tag, the link's id as the
associated data, in base64url without padding. The relay forwards it to the
presenting device as ``{"type": "presence", "link", "from": N, "data"}``,
where ``from`` is the number it gave the visitor's connection, and says
``{"type": "gone", "link", "from": N}`` when that connection closes.

Here a message is opened and checked (``open_message``), and the
Presentation's ``Roster`` keeps it when its sender is within the limits:
visitors are named by the relay's number alone, never by anything inside a
message. The roster says what changed since it was last asked (``flush``):
the Presentation events visitors get in its sealed stream (``presence``,
``pointers``, ``ping`` and ``follow``) and the events the dashboard's stream
adds, which also carry what only the person sees (a visitor's ``touch`` and
``where``). Times are passed in, so the limits and the 30 seconds of
silence are checked without waiting.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import unicodedata
from collections import deque
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import anchors
from .bundle import b64, unb64
from .present_seal import channel_key

INFO = b'imprint-presence-v1'
NONCE = 12
TAG = 16
# A visitor's frame on the relay is at most 1 KiB, its sealed text with it.
SEALED_TEXT = 1024
NAME_CHARS = 60
PAGE_CHARS = 512
HEADING_CHARS = 200
VIEW_MAX = 100_000
SPOTS = ('element', 'point')
# The relay numbers a visitor's connection from 1 to 2147483647.
FROM_MAX = 2 ** 31 - 1
KINDS = ('hello', 'pointer', 'ping', 'where')
# A visitor leaves after this many seconds without a message the device kept.
SILENCE = 30.0
# Visitors the roster holds: the relay's default --presentation-visitors,
# or its latest count of visitors when that is more, never more than the
# most a relay takes of one link.
VISITORS = 50
VISITORS_ALL = 4096
# Presence batches go out at most this often.
FLUSH = 0.1
# Per visitor and kind, at most this many messages are kept within any
# window of this many seconds; the first ones count. A hello carries the
# visitor's whole state and comes again every 10 seconds, so one dropped
# is made good by the next.
LIMITS = {'hello': (2, 1.0), 'pointer': (10, 1.0), 'ping': (1, 2.0), 'where': (1, 0.3)}
# The person asks everyone to follow at most this often.
FOLLOW_EVERY = 5.0
# The numbers of visitors who went quiet are kept for when they speak
# again, as many as this.
NUMBERS_KEPT = 2 * VISITORS_ALL

# What a shown name or heading leaves out: control characters and the marks
# that reorder how text reads, as a visitor's Comment name.
_HIDDEN = re.compile('[\x00-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]')
# What a name is compared without, beside the format characters (Cf): the
# other default-ignorable code points, which draw nothing or blank (combining
# grapheme joiner, Hangul fillers, variation selectors, Mongolian selectors,
# Khmer inherent vowels, tags), so "Alex" with one of them is still "Alex".
_IGNORED = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0'
                      '\ufff0-\ufff8\U000e0000-\U000e0fff]')


# ── The seal ──

def key_of(link_key: bytes) -> bytes:
    """A link's presence key."""
    return channel_key(link_key, INFO)


def seal(message: dict, link_key: bytes, link: str, nonce: bytes | None = None) -> str:
    """A presence message sealed as a viewer seals it. ``nonce`` is for
    tests; each message takes 12 random bytes."""
    nonce = secrets.token_bytes(NONCE) if nonce is None else nonce
    if len(nonce) != NONCE:
        raise ValueError(f'A nonce is {NONCE} bytes')
    data = json.dumps(message, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return b64(nonce + AESGCM(key_of(link_key)).encrypt(nonce, data, link.encode('ascii')))


def open_message(key: bytes, link: str, data) -> dict | None:
    """The message sealed in ``data`` under the presence ``key`` for
    ``link``, rebuilt field by field, or None when it does not open or is
    not a message the contract describes."""
    if not isinstance(data, str) or len(data) > SEALED_TEXT:
        return None
    try:
        sealed = unb64(data)
    except ValueError:
        return None
    if len(sealed) <= NONCE + TAG:
        return None
    try:
        plain = AESGCM(key).decrypt(sealed[:NONCE], sealed[NONCE:], link.encode('ascii'))
        return parse(json.loads(plain.decode('utf-8')))
    except (InvalidTag, UnicodeDecodeError, RecursionError, ValueError, ArithmeticError):
        return None


# ── What a visitor sends ──

def _text(value, limit: int) -> str:
    # Text the device sends on is UTF-8: a lone surrogate cannot be.
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('not text within its limit')
    value.encode('utf-8')
    return value


def _flag(value) -> bool:
    if type(value) is not bool:
        raise ValueError('not a boolean')
    return value


def _coordinate(value) -> float:
    # The range comes first: math.isfinite raises on an int too big for a float,
    # and NaN and the infinities are outside it.
    if type(value) not in (int, float) or not 0 <= value <= VIEW_MAX or not math.isfinite(value):
        raise ValueError('not a coordinate of the view')
    return value


def _at(value) -> dict:
    """A place a visitor points at: the page, a spot on it and, while they
    follow, the point in the person's view."""
    if not isinstance(value, dict):
        raise ValueError('a place is an object')
    spot = value.get('spot')
    if not isinstance(spot, dict) or spot.get('type') not in SPOTS or not anchors.valid(spot):
        raise ValueError('a spot is an element or a point')
    at = {'page': _text(value.get('page'), PAGE_CHARS), 'spot': dict(spot)}
    view = value.get('view')
    if view is not None:
        if not isinstance(view, dict):
            raise ValueError('a view is an object')
        at['view'] = {'x': _coordinate(view.get('x')), 'y': _coordinate(view.get('y'))}
    return at


def parse(message) -> dict:
    """An opened message in the contract's shape, with only the fields it
    names (a newer viewer's others are left out, not refused); ValueError
    otherwise."""
    if not isinstance(message, dict) or message.get('k') not in KINDS:
        raise ValueError('a message is an object with a known k')
    kind = message['k']
    if kind == 'hello':
        return {'k': kind, 'name': _text(message.get('name'), SEALED_TEXT), 'following': _flag(message.get('following')),
                'hidden': _flag(message.get('hidden')), 'touch': _flag(message.get('touch'))}
    if kind == 'pointer':
        if 'at' not in message:
            raise ValueError('a pointer has its place, or null')
        return {'k': kind, 'at': None if message['at'] is None else _at(message['at'])}
    if kind == 'ping':
        return {'k': kind, 'at': _at(message.get('at'))}
    return {'k': kind, 'page': _text(message.get('page'), PAGE_CHARS),
            'heading': _text(message.get('heading'), HEADING_CHARS)}


def _shown(text: str, limit: int) -> str:
    """Text as it is shown: one line, its spaces collapsed, without control
    characters, trimmed, at most ``limit`` characters. Invisible marks are
    taken out rather than read as spaces, so a name that only looks like the
    person's is compared as it looks."""
    return ' '.join(_HIDDEN.sub('', ' '.join(text.split())).split())[:limit].rstrip()


def shown_name(name: str) -> str:
    """A name as it is shown, at most 60 characters; empty when nothing of
    it would show, so the visitor is Visitor N."""
    name = _shown(name, NAME_CHARS)
    return name if _alike(name).strip() else ''


def shown_heading(heading: str) -> str:
    """A heading as it is shown, at most 200 characters."""
    return _shown(heading, HEADING_CHARS)


def _alike(name: str) -> str:
    """A name as it is compared with the person's: without invisible
    characters (a zero-width space or a variation selector keeps no name
    apart), ignoring case."""
    return ''.join(char for char in _IGNORED.sub('', name) if unicodedata.category(char) != 'Cf').casefold()


# ── The roster ──

@dataclass
class Visitor:
    id: int
    number: int
    name: str
    following: bool
    hidden: bool
    touch: bool
    heard: float
    where: dict | None = None
    at: dict | None = None
    # Per kind, when the messages kept within its window came.
    kept: dict[str, deque] = field(default_factory=dict)

    def allow(self, kind: str, now: float) -> bool:
        """Whether a message of ``kind`` at ``now`` is within its limit; if
        it is, it counts."""
        most, window = LIMITS[kind]
        times = self.kept.setdefault(kind, deque())
        while times and now - times[0] >= window:
            times.popleft()
        if len(times) >= most:
            return False
        times.append(now)
        return True


class Roster:
    """One Presentation's visitors, by the relay's numbers for their
    connections, and what changed since ``flush`` was last asked."""

    def __init__(self, person: str = ''):
        self.person = shown_name(person)
        self.visitors: dict[int, Visitor] = {}  # in the order they joined
        # The relay's latest count of the link's visitors.
        self.relay_count = 0
        self._numbers: dict[int, int] = {}  # relay number → Visitor N, for this Presentation
        self._given = 0
        self._followed = -math.inf
        # Whether anyone joined yet: until then the dashboard knows the roster.
        self.ever = False
        # What changed since the last flush.
        self._shared = False  # what visitors see of the roster
        self._shown = False  # what the dashboard sees of it
        self._moved: dict[int, dict | None] = {}
        self._pings: list[dict] = []
        self._follow: int | None = None

    @property
    def cap(self) -> int:
        return min(max(VISITORS, self.relay_count), VISITORS_ALL)

    def label(self, visitor: Visitor) -> str:
        if not visitor.name:
            return f'Visitor {visitor.number}'
        if self.person and _alike(visitor.name) == _alike(self.person):
            return f'{visitor.name} (visitor)'
        return visitor.name

    def set_person(self, name: str) -> None:
        """The person's display name, as the dashboard's ``meta`` gives it."""
        name = shown_name(name)
        if name != self.person:
            self.person = name
            if self.visitors:
                self._shared = self._shown = True

    def take(self, sender: int, message: dict, now: float, t: int) -> bool:
        """Keep one opened message from the visitor the relay numbers
        ``sender``, at ``now`` (monotonic seconds) and ``t`` (Unix
        milliseconds); whether it was kept."""
        kind = message['k']
        visitor = self.visitors.get(sender)
        if visitor is None:
            if kind != 'hello' or len(self.visitors) >= self.cap:
                return False
            visitor = self._join(sender, message, now)
        elif not visitor.allow(kind, now):
            return False
        elif kind == 'hello':
            self._hello(visitor, message)
        elif kind == 'pointer':
            at = message['at']
            if at is not None and (visitor.hidden or visitor.touch):
                return False  # never while hidden, never from a touch screen
            self._point(visitor, at)
        elif kind == 'ping':
            self._pings.append({'id': sender, 'at': message['at'], 't': t})
        elif visitor.following:
            return False  # a where: one who follows is where the person is
        else:
            visitor.where = {'page': message['page'], 'heading': shown_heading(message['heading'])}
            self._shown = True
        visitor.heard = now
        return True

    def _join(self, sender: int, hello: dict, now: float) -> Visitor:
        number = self._numbers.get(sender)
        if number is None:
            self._given += 1
            number = self._numbers[sender] = self._given
            while len(self._numbers) > NUMBERS_KEPT:
                self._numbers.pop(next(iter(self._numbers)))
        visitor = Visitor(sender, number, shown_name(hello['name']), hello['following'], hello['hidden'],
                          hello['touch'], now)
        visitor.allow('hello', now)
        self.visitors[sender] = visitor
        self.ever = self._shared = self._shown = True
        return visitor

    def _hello(self, visitor: Visitor, hello: dict) -> None:
        name = shown_name(hello['name'])
        if (name, hello['following'], hello['hidden']) != (visitor.name, visitor.following, visitor.hidden):
            self._shared = self._shown = True
        if hello['touch'] != visitor.touch:
            self._shown = True
        if hello['following'] and not visitor.following:
            visitor.where = None  # with the person now
        visitor.name, visitor.following, visitor.hidden, visitor.touch = \
            name, hello['following'], hello['hidden'], hello['touch']
        if visitor.hidden or visitor.touch:
            self._point(visitor, None)

    def _point(self, visitor: Visitor, at: dict | None) -> None:
        if at is None and visitor.at is None:
            return
        visitor.at = at
        self._moved[visitor.id] = at

    def _leave(self, visitor: Visitor) -> None:
        del self.visitors[visitor.id]
        self._point(visitor, None)
        self._shared = self._shown = True

    def gone(self, sender: int) -> None:
        """The relay closed the visitor's connection: its number is never
        heard again."""
        self._numbers.pop(sender, None)
        visitor = self.visitors.get(sender)
        if visitor is not None:
            self._leave(visitor)

    def expire(self, now: float) -> None:
        """Let go of visitors silent for SILENCE seconds."""
        for visitor in list(self.visitors.values()):
            if now - visitor.heard >= SILENCE:
                self._leave(visitor)

    def next_silence(self) -> float | None:
        """When the next visitor goes for silence, if nothing comes."""
        if not self.visitors:
            return None
        return min(visitor.heard for visitor in self.visitors.values()) + SILENCE

    def follow(self, now: float, t: int) -> bool:
        """The person asks everyone to follow; False within FOLLOW_EVERY
        seconds of the last time."""
        if now - self._followed < FOLLOW_EVERY:
            return False
        self._followed, self._follow = now, t
        return True

    def pending(self) -> bool:
        return bool(self._shared or self._shown or self._moved or self._pings or self._follow is not None)

    # ── What goes out ──

    def _shared_visitors(self) -> list[dict]:
        return [{'id': v.id, 'name': self.label(v), 'following': v.following, 'hidden': v.hidden}
                for v in self.visitors.values()]

    def _shown_visitors(self) -> list[dict]:
        return [{'id': v.id, 'name': self.label(v), 'following': v.following, 'hidden': v.hidden, 'touch': v.touch,
                 'where': v.where} for v in self.visitors.values()]

    def _pointers(self) -> list[dict]:
        return [{'id': v.id, 'at': v.at} for v in self.visitors.values() if v.at is not None]

    def flush(self, t: int) -> tuple[list[dict], list[dict]]:
        """What changed since the last flush: the Presentation events for
        visitors, timed ``t`` but pings and follow requests, which keep
        their own times, and the dashboard's stream events."""
        shared, shown = [], []
        if self._shared:
            shared.append({'k': 'presence', 'visitors': self._shared_visitors(), 't': t})
        if self._shown:
            shown.append({'type': 'presence', 'visitors': self._shown_visitors()})
        if self._moved:
            moved = [{'id': sender, 'at': at} for sender, at in self._moved.items()]
            shared.append({'k': 'pointers', 'p': moved, 't': t})
            shown.append({'type': 'pointers', 'p': moved})
        for ping in self._pings:
            shared.append({'k': 'ping', **ping})
            shown.append({'type': 'ping', 'id': ping['id'], 'at': ping['at']})
        if self._follow is not None:
            shared.append({'k': 'follow', 't': self._follow})
        self._shared = self._shown = False
        self._moved, self._pings, self._follow = {}, [], None
        return shared, shown

    def key_events(self, t: int) -> list[dict]:
        """What a key batch carries after the dashboard's events: everyone
        present and every pointer shown."""
        return [{'k': 'presence', 'visitors': self._shared_visitors(), 't': t},
                {'k': 'pointers', 'p': self._pointers(), 't': t}]

    def dashboard_now(self) -> list[dict]:
        """What a dashboard stream that opens now starts from, once anyone
        joined: the roster and the pointers shown."""
        if not self.ever:
            return []
        now = [{'type': 'presence', 'visitors': self._shown_visitors()}]
        pointers = self._pointers()
        if pointers:
            now.append({'type': 'pointers', 'p': pointers})
        return now


__all__ = ['INFO', 'SEALED_TEXT', 'FROM_MAX', 'SILENCE', 'VISITORS', 'VISITORS_ALL', 'FLUSH', 'LIMITS',
           'FOLLOW_EVERY', 'Roster', 'Visitor', 'key_of', 'seal', 'open_message', 'parse', 'shown_name']
