"""A controller for tests, doing what the controller page does in a browser
(ADRs 0510, 0511): it scans a pairing QR's URL, joins the device on the
relay's ``/_remote``, sends its hello, derives the join's keys and code, and
then speaks sealed requests. ``SoftwarePasskey`` stands in for the phone's
passkey: it registers and signs as WebAuthn does, with a key of its own."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
from urllib.parse import parse_qs, unquote

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from websockets.asyncio.client import connect

from imprint import remote_crypto

ORIGIN = 'https://viewer.example'
RP_ID = 'viewer.example'


class SoftwarePasskey:
    def __init__(self, origin: str = ORIGIN, rp_id: str = RP_ID):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential = os.urandom(16)
        self.origin, self.rp_id, self.count = origin, rp_id, 0

    def _client_data(self, kind: str, challenge: bytes, origin: str | None) -> bytes:
        return json.dumps({'type': kind, 'challenge': remote_crypto.b64(challenge),
                           'origin': origin or self.origin, 'crossOrigin': False}).encode('utf-8')

    def registration(self, controller_hash: str, *, origin: str | None = None) -> dict:
        spki = self.key.public_key().public_bytes(serialization.Encoding.DER,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo)
        data = self._client_data('webauthn.create', remote_crypto.registration_challenge(controller_hash), origin)
        return {'credential': remote_crypto.b64(self.credential), 'public_key': remote_crypto.b64(spki),
                'algorithm': remote_crypto.ES256, 'client_data': remote_crypto.b64(data)}

    def assertion(self, challenge: bytes, *, flags: int = remote_crypto.USER_PRESENT | remote_crypto.USER_VERIFIED,
                  origin: str | None = None, rp_id: str | None = None, count: int | None = None,
                  credential: bytes | None = None) -> dict:
        self.count = self.count + 1 if count is None else count
        authenticator = (hashlib.sha256((rp_id or self.rp_id).encode('ascii')).digest() + bytes([flags])
                         + self.count.to_bytes(4, 'big'))
        data = self._client_data('webauthn.get', challenge, origin)
        signature = self.key.sign(authenticator + hashlib.sha256(data).digest(), ec.ECDSA(hashes.SHA256()))
        return {'credential': remote_crypto.b64(credential or self.credential),
                'authenticator_data': remote_crypto.b64(authenticator), 'client_data': remote_crypto.b64(data),
                'signature': remote_crypto.b64(signature)}


def read_url(url: str) -> dict:
    """What the controller page reads from a pairing QR: its fragment."""
    fragment = url.split('#', 1)[1]
    fields = {key: values[0] for key, values in parse_qs(fragment).items()}
    return {'relay': unquote(fields['r']), 'device': fields['d'], 'token': remote_crypto.unb64(fields['t'])}


class Ended(Exception):
    """The device ended the join, or the relay refused it."""


class Controller:
    def __init__(self):
        self.key = remote_crypto.new_private()
        self.hash = remote_crypto.key_hash(remote_crypto.public_raw(self.key))
        self.relay = self.device = None
        self.code = None
        self.welcome: dict | None = None
        self.pushes: asyncio.Queue = asyncio.Queue()
        self._answers: dict[str, asyncio.Future] = {}
        self._asked = 0
        self._ws = self._session = self._reader = None
        self.ended: str | None = None

    async def pair(self, url: str, *, token: bytes | None = None) -> dict:
        """Scan the QR: join by the pairing token's hash."""
        found = read_url(url)
        self.relay, self.device = found['relay'], found['device']
        token = found['token'] if token is None else token
        return await self._join(remote_crypto.pairing_hash(token), token)

    async def connect(self) -> dict:
        """Come back as the controller: join by this browser's own key hash."""
        return await self._join(self.hash, b'')

    async def _join(self, hashed: str, token: bytes) -> dict:
        self.ended = None
        url = f'{self.relay}/_remote/{remote_crypto.relay_id(hashed)}'
        try:
            self._ws = await connect(url, max_size=2 << 20, compression=None, open_timeout=10)
        except Exception as error:  # the relay's 404 when nothing announces the id
            raise Ended(f'refused: {error}') from error
        try:
            first = await asyncio.wait_for(self._ws.recv(), 10)
        except Exception as error:
            raise Ended(f'no hello: {error}') from error
        key, device_nonce = remote_crypto.read_hello(first)
        if remote_crypto.key_hash(key) != self.device:
            raise Ended('that is not the device the QR names')
        nonce = remote_crypto.new_nonce()
        await self._ws.send(remote_crypto.hello(remote_crypto.public_raw(self.key), nonce))
        self._session = remote_crypto.session(self.key, key, device=False, device_nonce=device_nonce,
                                              controller_nonce=nonce, token=token)
        self.code = self._session.code
        try:
            welcome = json.loads(self._session.cipher.open(await asyncio.wait_for(self._ws.recv(), 10)))
        except Exception as error:
            raise Ended(f'no welcome: {error}') from error
        if welcome.get('push') == 'ended':
            raise Ended(welcome['reason'])
        self.welcome = welcome
        self._reader = asyncio.create_task(self._read())
        return welcome

    async def _read(self) -> None:
        try:
            async for frame in self._ws:
                message = json.loads(self._session.cipher.open(frame))
                if 'push' in message:
                    if message['push'] == 'ended':
                        self.ended = message['reason']
                    await self.pushes.put(message)
                elif message.get('id') in self._answers:
                    self._answers.pop(message['id']).set_result(message)
        except Exception:
            pass
        finally:
            self.ended = self.ended or 'closed'
            for waiting in self._answers.values():
                if not waiting.done():
                    waiting.set_exception(Ended(self.ended))

    async def request(self, op: str, body: dict | None = None, timeout: float = 15) -> dict:
        """The device's answer: ``{"ok": true, "body": …}`` or ``{"ok": false, "error": …}``."""
        if self.ended:
            raise Ended(self.ended)
        self._asked += 1
        ask = str(self._asked)
        self._answers[ask] = asyncio.get_running_loop().create_future()
        await self._ws.send(self._session.cipher.seal(json.dumps({'id': ask, 'op': op, 'body': body or {}}).encode()))
        return await asyncio.wait_for(self._answers[ask], timeout)

    async def push(self, kind: str, timeout: float = 15) -> dict:
        async with asyncio.timeout(timeout):
            while True:
                message = await self.pushes.get()
                if message['push'] == kind:
                    return message

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
