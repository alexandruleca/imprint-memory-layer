"""Web Push for paired devices and browsers (ADR 0511).

A subscription is a bearer capability. Only the push service's origin goes
in VAPID, and neither URLs nor response bodies belong in errors.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config

_LIMIT = 4096


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _decode(value, size: int) -> bytes:
    if not isinstance(value, str) or len(value) > 88 or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', value):
        raise ValueError('Invalid Web Push key')
    data = base64.urlsafe_b64decode(value + '==')
    if len(data) != size:
        raise ValueError('Invalid Web Push key length')
    return data


def _public(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _receiver(keys):
    if not isinstance(keys, dict):
        raise ValueError('Missing Web Push keys')
    point = _decode(keys.get('p256dh'), 65)
    receiver = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    return receiver, point, _decode(keys.get('auth'), 16)


def _origin(endpoint: str) -> str:
    if (not isinstance(endpoint, str) or len(endpoint) > 4096 or not endpoint.isascii()
            or any(c <= ' ' or c in '\\#\x7f' for c in endpoint)):
        raise ValueError('Invalid Web Push endpoint')
    url = urlsplit(endpoint)
    if (url.scheme != 'https' or not url.hostname or url.username is not None or not url.path
            or not re.fullmatch(r'[a-zA-Z0-9.-]+(?::[0-9]+)?', url.netloc) or url.port == 0):
        raise ValueError('Invalid Web Push origin')
    return 'https://' + url.hostname + (f':{url.port}' if url.port not in (None, 443) else '')


def subscription(value, *, paired=False) -> dict | None:
    """Keep only a usable subscription. A peer cannot choose arbitrary POST targets."""
    from .config_schema import resolve
    if not isinstance(value, dict):
        return None
    try:
        endpoint = value.get('endpoint')
        origin = _origin(endpoint)
        if paired:
            hosts = resolve('sync.push_hosts')[0].split(',')
            if origin.removeprefix('https://') not in {host.strip().lower() for host in hosts}:
                return None
        keys = value.get('keys')
        _receiver(keys)
    except ValueError:
        return None
    return {'endpoint': endpoint, 'keys': {key: keys[key] for key in ('p256dh', 'auth')}}


def _derive(secret: bytes, salt: bytes, info: bytes, size: int) -> bytes:
    return HKDF(hashes.SHA256(), size, salt, info).derive(secret)


def encrypt(keys: dict, plaintext: bytes) -> bytes:
    """RFC 8291, one final RFC 8188 record with a fresh sender key and salt."""
    receiver, point, auth = _receiver(keys)
    sender = ec.generate_private_key(ec.SECP256R1())
    public = _public(sender)
    salt = secrets.token_bytes(16)
    info = b'WebPush: info\x00' + point + public
    ikm = _derive(sender.exchange(ec.ECDH(), receiver), auth, info, 32)
    key = _derive(ikm, salt, b'Content-Encoding: aes128gcm\x00', 16)
    nonce = _derive(ikm, salt, b'Content-Encoding: nonce\x00', 12)
    header = salt + _LIMIT.to_bytes(4, 'big') + bytes([len(public)]) + public
    if len(header) + len(plaintext) + 17 > _LIMIT:
        raise ValueError('Web Push payload too large')
    return header + AESGCM(key).encrypt(nonce, plaintext + b'\x02', None)


def _vapid_key():
    """Publish a complete 0600 key once, even when two processes first send together."""
    path = config.get_data_dir() / 'vapid.pem'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        descriptor, name = tempfile.mkstemp(dir=path.parent)
        partial = Path(name)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
            os.link(partial, path)
        except FileExistsError:
            pass  # The other process published its key first.
        finally:
            partial.unlink()
    if os.name != 'nt':
        path.chmod(0o600)
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError('Invalid VAPID key')
    return key


def vapid_public_key() -> str:
    """The applicationServerKey for a browser subscription."""
    return _b64(_public(_vapid_key()))


def _json(value: dict) -> bytes:
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def _authorization(origin: str) -> str:
    key = _vapid_key()
    claims = {'aud': origin, 'exp': int(time.time()) + 3600, 'sub': 'https://istaryo.com'}
    signed = _b64(_json({'typ': 'JWT', 'alg': 'ES256'})) + '.' + _b64(_json(claims))
    signature = key.sign(signed.encode('ascii'), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(signature)
    raw = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    return f'vapid t={signed}.{_b64(raw)}, k={_b64(_public(key))}'


def send(endpoint: str, keys: dict, payload: dict, urgency: str = 'normal') -> int:
    """Send once without redirects. Return the status so callers can retire a 410."""
    if urgency not in ('very-low', 'low', 'normal', 'high'):
        raise ValueError('Invalid Web Push urgency')
    origin = _origin(endpoint)
    body = encrypt(keys, _json(payload))
    headers = {'Authorization': _authorization(origin), 'Content-Encoding': 'aes128gcm',
               'Content-Type': 'application/octet-stream', 'TTL': '300', 'Urgency': urgency}
    # HTTPX's high-level client logs the complete request URL at INFO.
    try:
        request = httpx.Request('POST', endpoint, headers=headers, content=body,
                                extensions={'timeout': httpx.Timeout(10).as_dict()})
        with httpx.HTTPTransport() as transport:
            response = transport.handle_request(request)
            response.close()
            return response.status_code
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise OSError('Web Push request failed') from None
