"""The keys, codes and signatures of remote control (ADRs 0510 and 0511).

A controller is a browser paired with this device. The relay joins them on
``/_remote`` by an id it derives from a hash of the controller's public key,
or from a hash of a pairing QR's one-time token while that is valid, and
passes frames it cannot read. Each join starts with one clear frame each
way, then every frame is sealed:

1. The device sends ``{"remote": 1, "key": <device public key>, "nonce": …}``.
2. The controller answers ``{"remote": 1, "key": <its public key>, "nonce": …}``.
3. Both take a P-256 ECDH secret from their keys and derive, with HKDF over
   that secret (followed by the QR's token while pairing), both nonces and
   both keys, one AES-256-GCM key per direction and, while pairing, the
   6-character code both screens show. Frames then go as
   ``sync_crypto.Cipher`` seals them: the frame's number is its nonce.

The relay knows neither the token nor a private key, so it can neither read
nor alter a join, and it cannot pair a browser of its own: the QR names the
device's key hash, a hello without the token opens nothing the device
sends, and the pairing stays free until a sealed frame proves the token.
A relay that answers with another key gets a code the person does not see
on their phone.

Allow and Allow always need a passkey, every time: the controller signs
``approval_challenge`` with WebAuthn and the device checks the assertion
with ``verify_assertion`` against the passkey registered at pairing.
Registration takes the public key from the attestation's authenticator
data, and only when that ceremony verified the person.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .sync_crypto import Cipher

VERSION = 1
KEY_LABEL = b'imprint-remote-key-v1\0'      # a key hash, as cmd/relay_remote.go reads it
ID_LABEL = b'imprint-remote-v1\0'           # the relay's id of a key hash (remoteID in cmd/relay_remote.go)
PAIR_LABEL = b'imprint-remote-pair-v1\0'    # the key hash a pairing QR's token stands for
SESSION_LABEL = b'imprint-remote-session-v1 '
REGISTER_LABEL = b'imprint-remote-register-v1\0'
APPROVE_LABEL = b'imprint-remote-approve-v1\0'
NONCE_BYTES = 16
TOKEN_BYTES = 32
PUBLIC_BYTES = 65  # an uncompressed P-256 point
CODE_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'  # Crockford's: no I, L, O or U to misread
CODE_LENGTH = 6
ES256 = -7  # the only passkey algorithm taken: P-256 with SHA-256, which every platform authenticator offers
# WebAuthn's authenticator data flags (§6.1).
USER_PRESENT, USER_VERIFIED, ATTESTED = 0x01, 0x04, 0x40
_AUTH_DATA_LIMIT = 4096


class RemoteCryptoError(ValueError):
    """A key, a frame's hello or a passkey's signature that does not hold."""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def unb64(text, *, size: int | None = None, limit: int = 1 << 16) -> bytes:
    """base64url without padding, one spelling for each value."""
    if not isinstance(text, str) or not text or len(text) > limit or '=' in text:
        raise RemoteCryptoError('expected base64url without padding')
    try:
        data = base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    except (ValueError, TypeError) as error:
        raise RemoteCryptoError('expected base64url without padding') from error
    if b64(data) != text or (size is not None and len(data) != size):
        raise RemoteCryptoError('expected base64url without padding' if size is None else f'expected {size} bytes')
    return data


# ── Keys and ids ─────────────────────────────────────────────────

def new_private() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def public_raw(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> bytes:
    public = key.public_key() if isinstance(key, ec.EllipticCurvePrivateKey) else key
    return public.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def load_public(raw: bytes) -> ec.EllipticCurvePublicKey:
    """A peer's public key, refused unless it is a point on P-256."""
    if len(raw) != PUBLIC_BYTES or raw[0] != 4:
        raise RemoteCryptoError('a key is an uncompressed P-256 point')
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError as error:
        raise RemoteCryptoError('a key is an uncompressed P-256 point') from error


def private_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def load_private(pem: bytes) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise RemoteCryptoError("this device's remote key is not a P-256 key")
    return key


def key_hash(raw_public: bytes) -> str:
    """What the device announces for a key: the relay never sees the key."""
    return b64(hashlib.sha256(KEY_LABEL + raw_public).digest())


def pairing_hash(token: bytes) -> str:
    """What the device announces while a pairing QR is valid. The relay takes
    it as any key hash; only someone with the QR's token can compute it."""
    return b64(hashlib.sha256(PAIR_LABEL + token).digest())


def relay_id(hash_text: str) -> str:
    """The id the relay joins a controller by: what remoteID in
    cmd/relay_remote.go derives, so a browser can compute it too."""
    digest = hashlib.sha256(ID_LABEL + unb64(hash_text, size=32)).digest()
    return base64.b32encode(digest[:15]).decode('ascii').lower()


def new_token() -> bytes:
    return secrets.token_bytes(TOKEN_BYTES)


def new_nonce() -> bytes:
    return secrets.token_bytes(NONCE_BYTES)


# ── A join ───────────────────────────────────────────────────────

def hello(raw_public: bytes, nonce: bytes) -> bytes:
    """The one clear frame each side sends first."""
    return json.dumps({'remote': VERSION, 'key': b64(raw_public), 'nonce': b64(nonce)},
                      separators=(',', ':')).encode('utf-8')


def read_hello(frame: bytes) -> tuple[bytes, bytes]:
    """The other side's public key and nonce from its clear first frame."""
    try:
        message = json.loads(frame)
    except (ValueError, UnicodeDecodeError) as error:
        raise RemoteCryptoError('the first frame is a hello') from error
    if not isinstance(message, dict) or message.get('remote') != VERSION:
        raise RemoteCryptoError(f'this device speaks remote control version {VERSION}')
    return unb64(message.get('key'), size=PUBLIC_BYTES), unb64(message.get('nonce'), size=NONCE_BYTES)


class Session:
    """What both sides derive once the hellos crossed: a cipher for this
    side and, while pairing, the code both screens show."""

    def __init__(self, cipher: Cipher, code: str):
        self.cipher, self.code = cipher, code


def session(own: ec.EllipticCurvePrivateKey, peer_raw: bytes, *, device: bool, device_nonce: bytes,
            controller_nonce: bytes, token: bytes = b'') -> Session:
    """Derive the join's keys. ``device`` says which side this is; the
    transcript of both keys and both nonces binds them, so a relay that
    changes one key or replays an old hello derives nothing the other side
    opens. While pairing, the QR's ``token`` joins the secret."""
    peer = load_public(peer_raw)
    own_raw = public_raw(own)
    device_raw, controller_raw = (own_raw, peer_raw) if device else (peer_raw, own_raw)
    secret = own.exchange(ec.ECDH(), peer) + token
    salt = hashlib.sha256(device_nonce + controller_nonce).digest()
    transcript = device_raw + controller_raw

    def derive(purpose: bytes) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                    info=SESSION_LABEL + purpose + b'\0' + transcript).derive(secret)

    to_device, to_controller = derive(b'controller to device'), derive(b'device to controller')
    cipher = Cipher(to_controller, to_device) if device else Cipher(to_device, to_controller)
    return Session(cipher, _code(derive(b'pairing code')))


def _code(material: bytes) -> str:
    """Six of Crockford's base32 letters: 30 bits from the derived secret."""
    number = int.from_bytes(material[:4], 'big') >> 2
    return ''.join(CODE_ALPHABET[(number >> shift) & 31] for shift in range(25, -1, -5))


# ── Passkeys ─────────────────────────────────────────────────────

def registration_challenge(controller_hash: str) -> bytes:
    """What the controller's passkey creation signs: its own key hash, so a
    passkey registered for one controller is not taken for another."""
    return hashlib.sha256(REGISTER_LABEL + controller_hash.encode('ascii')).digest()


def approval_challenge(device_hash: str, prompt: str, decision: str) -> bytes:
    """What a passkey signs to allow one prompt on one device: its id and the
    decision. A signature is good for that prompt and that decision only,
    and a prompt is answered once."""
    return hashlib.sha256(APPROVE_LABEL + device_hash.encode('ascii') + b'\0' + prompt.encode('utf-8') + b'\0'
                          + decision.encode('utf-8')).digest()


def _client_data(text, kind: str, challenge: bytes, origin: str) -> bytes:
    raw = unb64(text)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        raise RemoteCryptoError('the passkey sent no client data') from error
    if not isinstance(data, dict) or data.get('type') != kind:
        raise RemoteCryptoError('the passkey signed something else')
    if data.get('challenge') != b64(challenge):
        raise RemoteCryptoError('the passkey signed another request')
    if data.get('origin') != origin or data.get('crossOrigin') is True:
        raise RemoteCryptoError("the passkey was used outside the controller's page")
    return raw


def registered_passkey(given, *, controller_hash: str, rp_id: str, origin: str) -> dict:
    """The passkey a controller registers after pairing, as the device keeps
    it: its credential id, its public key and where it signs.

    The public key comes from the registration's authenticator data, inside
    the attestation object the browser returns. A key the page merely names
    is not that proof. The creation must be for this controller on the
    controller's page, for this relying party, with the user present and
    verified."""
    if not isinstance(given, dict):
        raise RemoteCryptoError('A passkey is an object')
    if given.get('algorithm') not in (None, ES256):
        raise RemoteCryptoError('Register a passkey that signs with ES256 (P-256)')
    _client_data(given.get('client_data'), 'webauthn.create', registration_challenge(controller_hash), origin)
    auth_data = _attested_auth_data(given.get('attestation_object'))
    credential, spki, count = _registered_credential(auth_data, rp_id)
    if given.get('credential') is not None and unb64(given.get('credential'), limit=1366) != credential:
        raise RemoteCryptoError("That is not this controller's passkey")
    return {'credential': b64(credential), 'public_key': b64(spki), 'rp_id': rp_id, 'origin': origin,
            'sign_count': count}


def _attested_auth_data(text) -> bytes:
    """Authenticator data from a WebAuthn attestation object."""
    raw = unb64(text, limit=_AUTH_DATA_LIMIT * 2)
    try:
        decoded, end = _cbor(raw, 0)
    except (RemoteCryptoError, IndexError, ValueError) as error:
        raise RemoteCryptoError('The passkey sent no attestation') from error
    if end != len(raw) or not isinstance(decoded, dict):
        raise RemoteCryptoError('The passkey sent no attestation')
    auth_data = decoded.get('authData')
    if not isinstance(auth_data, bytes):
        raise RemoteCryptoError('The passkey sent no attestation')
    return auth_data


def _registered_credential(data: bytes, rp_id: str) -> tuple[bytes, bytes, int]:
    """The credential id, SPKI and signature count a registration attested."""
    if len(data) < 37 or data[:32] != hashlib.sha256(rp_id.encode('ascii')).digest():
        raise RemoteCryptoError('The passkey signed for another site')
    flags = data[32]
    if not flags & USER_PRESENT or not flags & USER_VERIFIED:
        raise RemoteCryptoError('The passkey did not verify you: use your fingerprint, face or PIN')
    if not flags & ATTESTED:
        raise RemoteCryptoError('The passkey sent no credential')
    count = int.from_bytes(data[33:37], 'big')
    if len(data) < 55:
        raise RemoteCryptoError('The passkey sent no credential')
    length = int.from_bytes(data[53:55], 'big')
    start = 55
    end = start + length
    if length < 1 or length > 1023 or end >= len(data):
        raise RemoteCryptoError('The passkey sent no credential')
    credential = data[start:end]
    try:
        cose, stopped = _cbor(data, end)
        if stopped != len(data):
            if not flags & 0x80:
                raise RemoteCryptoError("The passkey's public key does not read")
            _, stopped = _cbor(data, stopped)
    except (RemoteCryptoError, IndexError, ValueError) as error:
        raise RemoteCryptoError("The passkey's public key does not read") from error
    if stopped != len(data):
        raise RemoteCryptoError("The passkey's public key does not read")
    return credential, _es256_spki(cose), count


def _es256_spki(cose) -> bytes:
    """The SPKI of a COSE EC2 P-256 key that signs with ES256."""
    if not isinstance(cose, dict) or cose.get(1) != 2 or cose.get(3) != ES256 or cose.get(-1) != 1:
        raise RemoteCryptoError('Register a passkey that signs with ES256 (P-256)')
    x, y = cose.get(-2), cose.get(-3)
    if not isinstance(x, bytes) or not isinstance(y, bytes) or len(x) != 32 or len(y) != 32:
        raise RemoteCryptoError("The passkey's public key does not read")
    try:
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b'\x04' + x + y)
    except ValueError as error:
        raise RemoteCryptoError("The passkey's public key does not read") from error
    return public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _cbor(data: bytes, at: int, depth: int = 0):
    """One definite-length CBOR item a WebAuthn attestation or COSE key uses.

    Returns the value and the index after it. Maps, arrays, byte strings,
    text, integers and the simple values false, true and null are read;
    anything else is refused."""
    if depth > 4 or at >= len(data):
        raise RemoteCryptoError('The passkey sent no attestation')
    initial = data[at]
    major, extra = initial >> 5, initial & 31
    at += 1
    if extra >= 28:
        raise RemoteCryptoError('The passkey sent no attestation')
    if extra < 24:
        value = extra
    else:
        width = 1 << (extra - 24)
        if at + width > len(data):
            raise RemoteCryptoError('The passkey sent no attestation')
        value, at = int.from_bytes(data[at:at + width], 'big'), at + width
    if major == 0:
        return value, at
    if major == 1:
        return -1 - value, at
    if major in (2, 3):
        end = at + value
        if value > _AUTH_DATA_LIMIT or end > len(data):
            raise RemoteCryptoError('The passkey sent no attestation')
        chunk = data[at:end]
        if major == 3:
            try:
                chunk = chunk.decode('utf-8')
            except UnicodeDecodeError as error:
                raise RemoteCryptoError('The passkey sent no attestation') from error
        return chunk, end
    if major == 4:
        if value > 16:
            raise RemoteCryptoError('The passkey sent no attestation')
        items = []
        for _ in range(value):
            item, at = _cbor(data, at, depth + 1)
            items.append(item)
        return items, at
    if major == 5:
        if value > 16:
            raise RemoteCryptoError('The passkey sent no attestation')
        items = {}
        for _ in range(value):
            key, at = _cbor(data, at, depth + 1)
            item, at = _cbor(data, at, depth + 1)
            if key in items or not isinstance(key, (int, str)):
                raise RemoteCryptoError('The passkey sent no attestation')
            items[key] = item
        return items, at
    if major == 7 and extra in (20, 21, 22):
        return {20: False, 21: True, 22: None}[extra], at
    raise RemoteCryptoError('The passkey sent no attestation')


def verify_assertion(passkey: dict, assertion, challenge: bytes) -> int:
    """Check a WebAuthn assertion over ``challenge`` against the registered
    ``passkey``: the same credential, on the controller's page and its
    relying party, with the user present and verified (a fingerprint, a face
    or the phone's PIN), a signature count that went up when it counts, and
    a valid signature. Returns the new signature count."""
    if not isinstance(assertion, dict):
        raise RemoteCryptoError('Allow needs your passkey')
    if assertion.get('credential') != passkey['credential']:
        raise RemoteCryptoError("That is not this controller's passkey")
    client = _client_data(assertion.get('client_data'), 'webauthn.get', challenge, passkey['origin'])
    data = unb64(assertion.get('authenticator_data'), limit=4096)
    if len(data) < 37 or data[:32] != hashlib.sha256(passkey['rp_id'].encode('ascii')).digest():
        raise RemoteCryptoError("The passkey signed for another site")
    flags = data[32]
    if not flags & USER_PRESENT or not flags & USER_VERIFIED:
        raise RemoteCryptoError('The passkey did not verify you: use your fingerprint, face or PIN')
    count = int.from_bytes(data[33:37], 'big')
    if (count or passkey.get('sign_count')) and count <= passkey.get('sign_count', 0):
        raise RemoteCryptoError('The passkey signed with a count it used before: it may have been copied')
    signature = unb64(assertion.get('signature'), limit=256)
    public = serialization.load_der_public_key(unb64(passkey['public_key']))
    try:
        public.verify(signature, data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as error:
        raise RemoteCryptoError("The passkey's signature does not hold") from error
    return count
