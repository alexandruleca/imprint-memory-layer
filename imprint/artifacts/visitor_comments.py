"""Visitor Comments through a Public link (ADR 0417): the device's side.

A visitor's viewer seals a Comment under the link's Comment key and posts it
to the link's own address. The relay passes it over this device's share
connection (``share_provider``) as ``{"type": "comment", "req": N, "link":
id, "data": sealed}``; here it is opened, checked and stored as a visitor
Comment through ``comments.add``, and answered ``{"type": "commented", "req":
N, "status": "accepted" | "refused", "reason": ...}``, whose reason the viewer
shows. docs/public-link-channels.md is the contract.

The seal is AES-256-GCM under HKDF-SHA256(link key, empty salt, info
``imprint-comment-v1``), its nonce 12 random bytes before the ciphertext and
tag, its associated data the link's id; ``cmd/share/comment.js`` seals the
same way, and both check cmd/share/testdata/channel-seal-vectors.json.

A stored Comment is passed to each listener registered with ``on_stored``:
the Presentations side (ADR 0418) shows a presented link's new Comments to
its visitors from there.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import sqlite3
from typing import Callable

import websockets
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..tasks.actors import SYSTEM
from . import comments
from .bundle import b64, unb64

log = logging.getLogger(__name__)

INFO = b'imprint-comment-v1'
NONCE = 12
TAG = 16
KEY = 32
# The sealed text a relay passes (cmd/relay_comment.go shareCommentLimit).
SEALED_TEXT = 16 * 1024
# What a sealed Comment holds.
FIELDS = ('text', 'name', 'visitor', 'version', 'pin')
# A refusal's reason is a sentence for the visitor; the relay takes 500 bytes.
REASON_CHARS = 300
UNKEPT = 'This Comment could not be kept on the device right now. Try again later.'


class Refused(Exception):
    """A Comment this device does not take; the message is said to the visitor."""


# ── The seal ──

def key_of(link_key: bytes) -> bytes:
    """A link's Comment key: HKDF-SHA256 of the link's key, empty salt."""
    if not isinstance(link_key, bytes) or len(link_key) != KEY:
        raise ValueError(f'A link\'s key is {KEY} bytes')
    return HKDF(algorithm=hashes.SHA256(), length=KEY, salt=b'', info=INFO).derive(link_key)


def seal(plain: dict, link_key: bytes, link: str, nonce: bytes | None = None) -> str:
    """A Comment sealed as a viewer seals it, in base64url without padding.
    ``nonce`` is for tests; each Comment takes 12 random bytes."""
    nonce = secrets.token_bytes(NONCE) if nonce is None else nonce
    if len(nonce) != NONCE:
        raise ValueError(f'A nonce is {NONCE} bytes')
    data = json.dumps(plain, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return b64(nonce + AESGCM(key_of(link_key)).encrypt(nonce, data, link.encode('ascii')))


def open_sealed(data, link_key: bytes, link: str) -> dict:
    """A sealed Comment's JSON object; Refused when it is not one sealed for
    this link under its key."""
    if not isinstance(data, str):
        raise Refused('This is not a sealed Comment.')
    if len(data) > SEALED_TEXT:
        raise Refused('This Comment is too long to send.')
    try:
        sealed = unb64(data)
    except ValueError:
        raise Refused('This is not a sealed Comment.') from None
    if len(sealed) <= NONCE + TAG:
        raise Refused('This is not a sealed Comment.')
    try:
        plain = AESGCM(key_of(link_key)).decrypt(sealed[:NONCE], sealed[NONCE:], link.encode('ascii'))
    except InvalidTag:
        raise Refused('This Comment does not open with this link\'s key: open the whole link again.') from None
    try:
        found = json.loads(plain.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise Refused('This Comment is not in a form this device reads.') from None
    if not isinstance(found, dict):
        raise Refused('This Comment is not in a form this device reads.')
    return found


# ── Taking one ──

def _fields(plain: dict) -> tuple[str, dict | None, dict]:
    """The text, pin and visitor of an opened Comment, each in the form
    ``comments.add`` checks further."""
    extra = sorted(set(plain) - set(FIELDS))
    if extra:
        raise Refused('This Comment is not in a form this device reads.')
    text, name, visitor, pin = plain.get('text'), plain.get('name'), plain.get('visitor'), plain.get('pin')
    if not isinstance(text, str):
        raise Refused('A Comment is plain text.')
    if not isinstance(name, str) or not name.strip():
        raise Refused('A visitor gives a name with their Comment.')
    if not isinstance(visitor, str) or not comments.VISITOR_ID.fullmatch(visitor):
        raise Refused('This browser\'s visitor id is not one this device takes.')
    if pin is not None and not isinstance(pin, dict):
        raise Refused('This Comment\'s spot is not one this device reads.')
    return text, pin, {'name': name, 'visitor': visitor}


def take(item: dict | None, link: str, data) -> dict:
    """Open, check and store one visitor's Comment through the link ``item``
    (a ``links.answerable`` entry): the Comment as stored. Refused with what
    to tell the visitor when it is not taken."""
    if item is None:
        raise Refused('This device no longer shares that link.')
    plain = open_sealed(data, unb64(item['key']), link)
    text, pin, visitor = _fields(plain)
    if plain.get('version') != item['version']:
        raise Refused('That Public link does not show this Version.')
    try:
        _, stored = comments.add(item['artifact'], item['version'], text, pin,
                                 visitor={**visitor, 'link': link}, actor=SYSTEM, workspace=item['workspace'])
    except (ValueError, PermissionError) as error:
        raise Refused(str(error)) from None
    except LookupError:
        raise Refused('This device no longer shares that link.') from None
    _tell_stored(link, stored['id'])
    return stored


def answer(item: dict | None, link: str, data) -> tuple[str, str]:
    """``take`` as the relay is answered: ("accepted", "") or ("refused",
    why). A failure of this device's own is a refusal too, said plainly."""
    try:
        take(item, link, data)
    except Refused as refusal:
        return 'refused', _reason(str(refusal))
    except (OSError, sqlite3.Error) as error:
        log.warning('A visitor\'s Comment through Public link %s was not kept: %s', link, error)
        return 'refused', UNKEPT
    except Exception:
        log.exception('A visitor\'s Comment through Public link %s failed', link)
        return 'refused', UNKEPT
    return 'accepted', ''


def _reason(text: str) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS - 1] + '…'


# ── Who hears of a stored one ──

_stored: list[Callable[[str, str], None]] = []


def on_stored(listener: Callable[[str, str], None]) -> Callable[[str, str], None]:
    """Call ``listener(link, comment)``, a Public link's id and a Comment's id,
    each time a visitor's Comment through that link is stored here. The
    Presentations side registers ``presentations.visitor_commented``, so a
    presented link's visitors see the new pin. It runs in the worker thread
    that stored the Comment, right after; one that needs an event loop hands
    the call over. Returns ``listener``, so it works as a decorator."""
    if listener not in _stored:
        _stored.append(listener)
    return listener


def forget_listener(listener: Callable[[str, str], None]) -> None:
    with contextlib.suppress(ValueError):
        _stored.remove(listener)


def _tell_stored(link: str, comment: str) -> None:
    for listener in list(_stored):
        try:
            listener(link, comment)
        except Exception:  # a listener's defect must not refuse a Comment that is kept
            log.exception('A listener of visitor Comments failed for %s', comment)


# ── The share connection ──

_running: set[asyncio.Task] = set()


def receive(provider, frame: dict) -> None:
    """A relay's ``comment`` frame on ``provider``'s connection (called by
    ``share_provider.Provider``, on its event loop, with ``frame['req']``
    checked): the Comment is taken in a worker thread and answered on the
    same connection, if it still runs."""
    ws, req, link = provider._ws, frame['req'], frame.get('link')
    item = provider.links.get(link) if isinstance(link, str) else None

    async def reply() -> None:
        status, reason = ('refused', 'This is not a sealed Comment.') if not isinstance(link, str) else \
            await asyncio.to_thread(answer, item, link, frame.get('data'))
        if ws is None or provider._ws is not ws:
            return  # the connection ended: the visitor already heard it was not delivered
        message = {'type': 'commented', 'req': req, 'status': status}
        if reason:
            message['reason'] = reason
        with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
            await provider._send(message)

    task = asyncio.create_task(reply())
    _running.add(task)
    task.add_done_callback(_running.discard)


__all__ = ['INFO', 'Refused', 'key_of', 'seal', 'open_sealed', 'take', 'answer', 'on_stored', 'forget_listener',
           'receive']
