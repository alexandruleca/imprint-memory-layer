"""Sealing a Presentation's batches (ADR 0418; the contract is
docs/public-link-channels.md, "Sealing").

A Public link's channels use AES-256-GCM under a key derived from the
link's 32-byte key with HKDF-SHA256, an empty salt and the channel's own
info string, and the link's id in ASCII as the associated data of every
sealed message, so one sealed for a link does not open on another.

A Presentation's batch ``{"events": [...]}`` is encoded as compact UTF-8
JSON, compressed with raw deflate and cut into pieces of at most 512 KiB.
Each piece is sealed under the key derived with ``imprint-present-v1``; its
12-byte nonce is the Presentation's random 8-byte session and a 4-byte
big-endian counter that starts at 0 and grows by one for every piece, and
the sealed piece is that nonce, the ciphertext and the 16-byte tag, sent as
base64url without padding. A new Presentation takes a new session, so no
nonce repeats under a key. The device seals; the visitor's viewer opens,
and so do tests here.
"""

from __future__ import annotations

import json
import secrets
import threading
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .bundle import b64, unb64

PRESENT_INFO = b'imprint-present-v1'
PIECE = 512 * 1024
SESSION = 8
NONCE = 12
TAG = 16
KEY = 32
# A Presentation seals at most this many pieces: its counter is 4 bytes.
PIECES = 2 ** 32
# What one batch may inflate to when opened.
INFLATED_LIMIT = 256 * 1024 * 1024


class SealError(ValueError):
    """A piece that does not open under the key and link, or a batch whose
    pieces do not join into one."""


def channel_key(link_key: bytes, info: bytes) -> bytes:
    """The key of one channel of a link: HKDF-SHA256 of the link's key with
    an empty salt and the channel's info string."""
    if not isinstance(link_key, bytes) or len(link_key) != KEY:
        raise ValueError(f'A link\'s key is {KEY} bytes')
    return HKDF(algorithm=hashes.SHA256(), length=KEY, salt=None, info=info).derive(link_key)


def present_key(link_key: bytes) -> bytes:
    """The key Presentation pieces are sealed under."""
    return channel_key(link_key, PRESENT_INFO)


def new_session() -> bytes:
    """A new Presentation's random session, the first 8 bytes of every
    nonce it seals with."""
    return secrets.token_bytes(SESSION)


def deflate(batch: dict) -> bytes:
    """A batch as compact UTF-8 JSON in raw deflate (the browser's
    ``deflate-raw``)."""
    text = json.dumps(batch, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    packer = zlib.compressobj(wbits=-15)
    return packer.compress(text) + packer.flush()


def inflate(data: bytes, limit: int = INFLATED_LIMIT) -> dict:
    """The batch raw-deflated ``data`` holds."""
    unpacker = zlib.decompressobj(wbits=-15)
    try:
        text = unpacker.decompress(data, limit)
    except zlib.error as error:
        raise SealError(f'A batch does not inflate: {error}') from None
    if unpacker.unconsumed_tail or not unpacker.eof:
        raise SealError('A batch is cut or inflates past its limit')
    batch = json.loads(text)
    if not isinstance(batch, dict) or not isinstance(batch.get('events'), list):
        raise SealError('A batch is an object with its events')
    return batch


def seal_pieces(key: bytes, link: str, session: bytes, counter: int, deflated: bytes,
                piece: int = PIECE) -> list[str]:
    """``deflated`` cut into pieces of at most ``piece`` bytes, each sealed
    with the next counter from ``counter`` on, as base64url text."""
    if len(session) != SESSION:
        raise ValueError(f'A session is {SESSION} bytes')
    if not deflated or piece < 1:
        raise ValueError('A batch has bytes to seal, in pieces of at least one byte')
    cuts = range(0, len(deflated), piece)
    if counter < 0 or counter + len(cuts) > PIECES:
        raise ValueError('The Presentation has no counters left for this batch')
    cipher, aad = AESGCM(key), link.encode('ascii')
    sealed = []
    for number, start in enumerate(cuts, counter):
        nonce = session + number.to_bytes(4, 'big')
        sealed.append(b64(nonce + cipher.encrypt(nonce, deflated[start:start + piece], aad)))
    return sealed


def open_piece(key: bytes, link: str, sealed: str | bytes) -> tuple[bytes, int, bytes]:
    """A sealed piece's session, counter and bytes."""
    data = unb64(sealed) if isinstance(sealed, str) else sealed
    if len(data) < NONCE + TAG:
        raise SealError('A sealed piece is its nonce, ciphertext and tag')
    nonce = data[:NONCE]
    try:
        plain = AESGCM(key).decrypt(nonce, data[NONCE:], link.encode('ascii'))
    except InvalidTag:
        raise SealError('A piece does not open under this link\'s key') from None
    return nonce[:SESSION], int.from_bytes(nonce[SESSION:], 'big'), plain


def open_batch(key: bytes, link: str, pieces: list[str | bytes]) -> tuple[bytes, int, dict]:
    """The session, first counter and batch of a batch's pieces, which must
    be one session's consecutive counters, as a viewer takes them."""
    if not pieces:
        raise SealError('A batch has at least one piece')
    opened = [open_piece(key, link, item) for item in pieces]
    session, first = opened[0][0], opened[0][1]
    for at, (piece_session, counter, _) in enumerate(opened):
        if piece_session != session or counter != first + at:
            raise SealError('A batch\'s pieces are one session\'s consecutive counters')
    return session, first, inflate(b''.join(plain for _, _, plain in opened))


class Sealer:
    """One Presentation's sealing: its key, link, session and next counter."""

    def __init__(self, link_key: bytes, link: str, session: bytes | None = None, piece: int = PIECE):
        self.key, self.link, self.piece = present_key(link_key), link, piece
        self.session = new_session() if session is None else session
        self.counter = 0
        # Taking a counter and moving past it is one step, so a nonce never
        # repeats even if two seals ever run at once, as one left running in
        # its thread by a cancelled caller would.
        self._lock = threading.Lock()

    def seal(self, batch: dict) -> list[str]:
        """A batch's sealed pieces, in order; the counter moves past them."""
        return self.seal_deflated(deflate(batch))

    def seal_deflated(self, deflated: bytes) -> list[str]:
        with self._lock:
            sealed = seal_pieces(self.key, self.link, self.session, self.counter, deflated, self.piece)
            self.counter += len(sealed)
            return sealed


__all__ = ['PRESENT_INFO', 'PIECE', 'SealError', 'Sealer', 'channel_key', 'present_key', 'new_session', 'deflate',
           'inflate', 'seal_pieces', 'open_piece', 'open_batch']
