"""The encrypted bundle a Public link serves: one Version packed and sealed
under the link's key (ADR 0412, "The link" and "The bundle").

A link has two random 32-byte secrets. The key encrypts the bundle and
travels in the link's fragment; the proof lets the person's devices answer
for the link, and the link's id is derived from it, so only a holder of the
proof can announce the link to the relay.

The packed Version is a 4-byte big-endian header length, a UTF-8 JSON
header {format, title, kind, number, version, entry, expires_at, files} and
the files' bytes in the header's order. The bundle is ``MAGIC``, a random
8-byte nonce prefix and the packed bytes in 65,536-byte chunks, each sealed
with AES-256-GCM under the key, its nonce the prefix and the chunk's 4-byte
big-endian number, its additional data ``0x01`` for the last chunk and
``0x00`` for every other, so a cut, reordered or extended bundle fails.
The visitor's browser decrypts it; this module seals it, and opens it for
tests and checks.

A Version that is not a page travels with its view (``VIEW_NAME``) beside
its entry when the two fit. A Demo's view (ADR 0419) is its player, which
replays the presented Version's files from ``.presented/`` beside it: the
bundle carries them there, all of them when they fit, else only those the
recorded events name, else none.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from pathlib import PurePosixPath
from typing import Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import demos, files as F, render
from .store import get_file, workspace_name


FORMAT = 1
MAGIC = b'imprint-share-1\n'
CHUNK = 65536
TAG = 16
PREFIX = 8
SECRET = 32
MAX_BUNDLE = 64 * 1024 * 1024

_ID_LABEL = b'imprint-share-v1\x00'
# A Version that is not a page travels with the view the dashboard shows of
# it, beside its entry so the view's relative addresses still reach it. No
# file of a Version has a part starting with a dot, so this name is free.
VIEW_NAME = '.imprint-view.html'
_HEAD = len(MAGIC) + PREFIX
_RECORD = CHUNK + TAG
_MIDDLE, _LAST = b'\x00', b'\x01'
_SHA256 = re.compile(r'[0-9a-f]{64}')


class BundleError(ValueError):
    """A bundle that cannot be opened or unpacked: a wrong key, or one cut,
    reordered, extended or altered; or one too large to seal."""


# ── The link ──

def new_secrets() -> tuple[bytes, bytes]:
    """A new link's (key, proof)."""
    return secrets.token_bytes(SECRET), secrets.token_bytes(SECRET)


def link_id(proof: bytes) -> str:
    """The link's id: the first 15 bytes of SHA-256 of the label, a zero
    byte and the proof, in base32 lower case, 24 characters."""
    if not isinstance(proof, bytes) or len(proof) != SECRET:
        raise ValueError(f'A link\'s proof is {SECRET} bytes')
    return base64.b32encode(hashlib.sha256(_ID_LABEL + proof).digest()[:15]).decode('ascii').lower()


def b64(data: bytes) -> str:
    """``data`` in base64url without padding, as a secret appears in text."""
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def unb64(text: str) -> bytes:
    """The bytes of base64url text without padding; ValueError for any
    other form, so each value has one spelling."""
    if isinstance(text, str):
        try:
            data = base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
        except ValueError:
            data = None
        if data is not None and b64(data) == text:
            return data
    raise ValueError('Not base64url without padding')


# ── Packing a Version ──

def pack(state: dict, version: dict | str, workspace: str | None, expires_at: int | float) -> bytes:
    """The packed bytes of one Version of an Artifact: ``version`` as
    ``version_of`` returns it, or its id. LookupError when the Version was
    pruned or this device does not hold one of its files intact."""
    ws = workspace_name(workspace)
    found = version
    if not isinstance(found, dict):
        found = next((v for v in state.get('versions') or [] if v['id'] == version), None)
        if found is None:
            raise LookupError(f'{state.get("id")} has no Version {version}')
    if found['pruned']:
        raise LookupError(f'v{found["number"]} of {state["id"]} was pruned: only its line in the history is left')
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        raise ValueError('expires_at is a Unix time in seconds')
    entries, contents = [], []
    for item in found['files']:
        data = get_file(ws, item['sha256'])
        if F.digest(data) != item['sha256']:
            raise LookupError(f'This device\'s copy of {item["path"]} does not match its SHA-256')
        media = item.get('type') or ''
        if not F.MEDIA_TYPE.fullmatch(media):
            media = F.media_type(item['path'])
        entries.append({'path': item['path'], 'type': media, 'size': len(data), 'sha256': item['sha256']})
        contents.append(data)
    # The Version's id names it in a visitor's Comments (ADR 0417).
    header = {'format': FORMAT, 'title': state['title'], 'kind': found['kind'], 'number': found['number'],
              'version': found['id'], 'entry': found['entry'], 'expires_at': expires_at, 'files': entries}
    shown = next((data for item, data in zip(found['files'], contents) if item['path'] == found['entry']), b'')
    page = render.view(found['kind'], found['entry'], shown, state['title'])
    if page is not None:
        data = page.encode('utf-8')
        entry = str(PurePosixPath(found['entry']).parent / VIEW_NAME).removeprefix('./')
        view = {'path': entry, 'type': 'text/html', 'size': len(data), 'sha256': F.digest(data)}
        # A Demo's replay loads the presented Version's files from beside its
        # player (ADR 0419): all of them when they fit, else those it names.
        choices = [[]]
        if found['kind'] == demos.KIND:
            choices = demos.bundle_assets(ws, found, {item['path']: body for item, body
                                                      in zip(found['files'], contents)})
        for assets in choices:
            viewed = _packed({**header, 'entry': entry, 'files': [
                *entries, view, *({'path': path, 'type': media, 'size': len(body), 'sha256': F.digest(body)}
                                  for path, media, body in assets)]},
                [*contents, data, *(body for _, _, body in assets)])
            # A view is several times its source; one that cannot travel leaves
            # the entry to show itself, so every Version Imprint keeps fits.
            if sealed_size(len(viewed)) <= MAX_BUNDLE:
                return viewed
    return _packed(header, contents)


def _packed(header: dict, contents: list[bytes]) -> bytes:
    text = json.dumps(header, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return b''.join([len(text).to_bytes(4, 'big'), text, *contents])


def unpack(plain: bytes) -> tuple[dict, dict[str, bytes]]:
    """(header, {path: bytes}) of packed bytes, each file checked against
    the header's size and SHA-256; BundleError for anything else."""
    if len(plain) < 4:
        raise BundleError('The bundle has no header')
    length = int.from_bytes(plain[:4], 'big')
    if 4 + length > len(plain):
        raise BundleError('The bundle\'s header is cut')
    try:
        header = json.loads(plain[4:4 + length].decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BundleError('The bundle\'s header is not JSON') from None
    entries = _check_header(header)
    body = memoryview(plain)[4 + length:]
    if sum(entry['size'] for entry in entries) != len(body):
        raise BundleError('The bundle\'s files do not add up to the sizes its header gives')
    found, at = {}, 0
    for entry in entries:
        data = bytes(body[at:at + entry['size']])
        at += entry['size']
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise BundleError(f'{entry["path"]} does not match its SHA-256')
        found[entry['path']] = data
    return header, found


def _check_header(header) -> list[dict]:
    if not isinstance(header, dict) or type(header.get('format')) is not int:
        raise BundleError('The bundle\'s header is not a header')
    if header['format'] != FORMAT:
        raise BundleError(f'The bundle is format {header["format"]}; this release reads format {FORMAT}')
    entries = header.get('files')
    if not isinstance(entries, list) or not entries:
        raise BundleError('The bundle\'s header lists no files')
    paths = set()
    for entry in entries:
        if not (isinstance(entry, dict) and isinstance(entry.get('path'), str) and entry['path']
                and isinstance(entry.get('type'), str) and type(entry.get('size')) is int and entry['size'] >= 0
                and isinstance(entry.get('sha256'), str) and _SHA256.fullmatch(entry['sha256'])):
            raise BundleError('The bundle\'s header lists a file it does not describe')
        if entry['path'] in paths:
            raise BundleError(f'The bundle lists {entry["path"]} twice')
        paths.add(entry['path'])
    if not isinstance(header.get('entry'), str) or header['entry'] not in paths:
        raise BundleError('The bundle\'s entry is not one of its files')
    return entries


# ── Sealing ──

def sealed_size(length: int) -> int:
    """How many bytes ``length`` packed bytes seal into, to announce before
    streaming them."""
    chunks = max(1, -(-length // CHUNK))
    return _HEAD + length + chunks * TAG


def _cipher(key: bytes) -> AESGCM:
    if not isinstance(key, bytes) or len(key) != SECRET:
        raise BundleError(f'A link\'s key is {SECRET} bytes')
    return AESGCM(key)


def iter_sealed(plain: bytes, key: bytes, *, prefix: bytes | None = None) -> Iterator[bytes]:
    """The bundle of ``plain`` in pieces: ``MAGIC`` and the nonce prefix,
    then each sealed chunk (65,552 bytes but the last). A key or size that
    cannot be sealed raises here, before the first piece. ``prefix`` is
    random but for test vectors."""
    cipher = _cipher(key)
    if prefix is None:
        prefix = secrets.token_bytes(PREFIX)
    if len(prefix) != PREFIX:
        raise ValueError(f'A nonce prefix is {PREFIX} bytes')
    size = sealed_size(len(plain))
    if size > MAX_BUNDLE:
        raise BundleError(f'The bundle would hold {size:,} bytes; a Public link serves at most {MAX_BUNDLE:,}')
    return _pieces(plain, cipher, prefix)


def _pieces(plain: bytes, cipher: AESGCM, prefix: bytes) -> Iterator[bytes]:
    yield MAGIC + prefix
    chunks = max(1, -(-len(plain) // CHUNK))
    for number in range(chunks):
        aad = _LAST if number == chunks - 1 else _MIDDLE
        yield cipher.encrypt(prefix + number.to_bytes(4, 'big'), plain[number * CHUNK:(number + 1) * CHUNK], aad)


def seal(plain: bytes, key: bytes, *, prefix: bytes | None = None) -> bytes:
    """The bundle of ``plain`` sealed under ``key``."""
    return b''.join(iter_sealed(plain, key, prefix=prefix))


def open_sealed(data: bytes, key: bytes) -> bytes:
    """The packed bytes of a bundle; BundleError for a wrong key, a bad
    magic, or a bundle too large, cut, reordered, extended or altered."""
    cipher = _cipher(key)
    if len(data) > MAX_BUNDLE:
        raise BundleError(f'The bundle holds {len(data):,} bytes; a Public link serves at most {MAX_BUNDLE:,}')
    if data[:len(MAGIC)] != MAGIC:
        raise BundleError('Not a Public link bundle')
    if len(data) <= _HEAD:
        raise BundleError('The bundle is cut')
    prefix, body = data[len(MAGIC):_HEAD], memoryview(data)[_HEAD:]
    plain = []
    for number, start in enumerate(range(0, len(body), _RECORD)):
        aad = _LAST if start + _RECORD >= len(body) else _MIDDLE
        try:
            plain.append(cipher.decrypt(prefix + number.to_bytes(4, 'big'), bytes(body[start:start + _RECORD]), aad))
        except InvalidTag:
            raise BundleError(f'Chunk {number} of the bundle does not decrypt: a wrong key, or the bundle was '
                              'cut, reordered, extended or altered') from None
    return b''.join(plain)
