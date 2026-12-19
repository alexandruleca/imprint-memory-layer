"""Remote control 06 (ADRs 0510, 0511): pairing a browser controller with a
QR and a confirmation code, its passkey, and the remote host that answers it
through the relay's ``/_remote``.

The store and the crypto are tested on their own; the rest goes end to end:
the relay built from this checkout carries the frames, the remote host runs
as the dashboard server runs it, and ``remote_client.Controller`` does what
the controller page does in a browser. Needs Go to build the relay, as CI
has; skipped without it unless IMPRINT_TEST_RELAY names a built binary."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization

from imprint import config, live_link, remote_controllers, remote_crypto, remote_host
from imprint.sync_crypto import FrameError

import test_artifacts_share_relay as share_relay
from remote_client import ORIGIN, RP_ID, Controller, Ended, SoftwarePasskey, read_url

RELAY = 'ws://relay.example'
BOARD = 'conversation:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'


def tearDownModule():
    share_relay.tearDownModule()


class DataCase(unittest.TestCase):
    """A data folder of its own, the default and a private workspace, and the
    controller page on ``ORIGIN``."""

    def setUp(self):
        from imprint import agent_activity
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        env = {key: value for key, value in os.environ.items()
               if key not in ('IMPRINT_DISPATCH_RUN', 'IMPRINT_WORKSPACE')}
        self.enterContext(patch.dict(os.environ, {**env, 'IMPRINT_DATA_DIR': str(self.data),
                                                  'IMPRINT_WORKSPACE': 'default'}, clear=True))
        self.enterContext(patch.object(remote_controllers, 'viewer_origin', return_value=ORIGIN))
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        config.register_workspace('private')

    def paired(self, *, now=None, name='Alex phone', permissions=remote_controllers.DEFAULT_PERMISSIONS,
               workspaces=None, relay=RELAY):
        """A controller paired without the relay: what the remote host does
        on a hello, then the person's confirmation."""
        pairing = remote_controllers.start_pairing('dashboard', relay=relay, now=now)
        key = remote_crypto.new_private()
        self.assertTrue(remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(key), 'ABC123', now=now))
        controller = remote_controllers.confirm(pairing['id'], 'ABC123', name, permissions=permissions,
                                                workspaces=workspaces, now=now)
        return controller, key


class StoreTests(DataCase):
    def test_a_pairing_needs_the_code_and_its_token_opens_it_once(self):
        pairing = remote_controllers.start_pairing('cli', relay=RELAY)
        found = read_url(pairing['url'])
        self.assertTrue(pairing['url'].startswith(f'{ORIGIN}/remote#v=1&'))
        self.assertEqual((found['relay'], found['device']), (RELAY, remote_controllers.device_hash()))
        hashed = remote_crypto.pairing_hash(found['token'])
        self.assertEqual(remote_controllers.announced(), {RELAY: {hashed: ('pairing', pairing['id'])}})
        self.assertEqual(remote_controllers.pairing_secret(hashed)['token'], found['token'])
        with self.assertRaisesRegex(LookupError, 'No browser has scanned'):
            remote_controllers.confirm(pairing['id'], 'ABC123', 'Alex phone')

        first, second = remote_crypto.new_private(), remote_crypto.new_private()
        self.assertTrue(remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(first), 'ABC123', 'Pixel'))
        self.assertFalse(remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(second), 'XYZ789'))
        self.assertIsNone(remote_controllers.pairing_secret(hashed))
        self.assertEqual(remote_controllers.announced(), {})
        state = remote_controllers.pairing_state(pairing['id'])
        self.assertEqual((state['state'], state['code'], state['suggested_name']), ('arrived', 'ABC123', 'Pixel'))

        with self.assertRaisesRegex(ValueError, 'not the code'):
            remote_controllers.confirm(pairing['id'], 'ABC124', 'Alex phone')
        self.assertEqual(remote_controllers.controllers(), [])
        controller = remote_controllers.confirm(pairing['id'], ' abc123 ', 'Alex  phone')
        self.assertEqual((controller['name'], controller['permissions'], controller['workspaces'], controller['passkey']),
                         ('Alex phone', ['see', 'write', 'approve', 'stop'], ['default'], False))
        self.assertEqual(remote_controllers.pairing_state(pairing['id'])['controller'], controller['id'])
        key_hash = remote_crypto.key_hash(remote_crypto.public_raw(first))
        self.assertEqual(remote_controllers.announced(), {RELAY: {key_hash: ('controller', controller['id'])}})
        self.assertEqual(remote_controllers.by_hash(key_hash), controller['id'])
        with self.assertRaisesRegex(LookupError, 'done'):
            remote_controllers.confirm(pairing['id'], 'ABC123', 'Again')

    def test_a_revoked_or_expired_controller_pairs_again_with_the_same_key(self):
        start = time.time()
        controller, key = self.paired(now=start)
        remote_controllers.register_passkey(
            controller['id'], {'credential': 'AA', 'public_key': 'BB', 'rp_id': RP_ID, 'origin': ORIGIN, 'sign_count': 0},
            now=start + 10)
        remote_controllers.revoke(controller['id'], now=start + 20)
        again = self._pair_key(key, name='Pixel', now=start + 30)
        self.assertEqual(again['id'], controller['id'])
        self.assertTrue(again['usable'])
        self.assertFalse(again['passkey'])
        self.assertEqual(again['name'], 'Pixel')
        self.assertIsNone(again['revoked_at'])

        quiet, quiet_key = self.paired(now=start, name='Tablet')
        month = start + remote_controllers.EXPIRES_AFTER
        self.assertTrue(remote_controllers.get(quiet['id'], now=month)['expired'])
        renewed = self._pair_key(quiet_key, name='Tablet', now=month)
        self.assertEqual(renewed['id'], quiet['id'])
        self.assertTrue(renewed['usable'])

        with self.assertRaisesRegex(ValueError, 'controller already'):
            self._pair_key(key, name='Again', now=start + 40)

    def _pair_key(self, key, *, name, now):
        pairing = remote_controllers.start_pairing('dashboard', relay=RELAY, now=now)
        self.assertTrue(remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(key), 'ABC123', now=now))
        return remote_controllers.confirm(pairing['id'], 'ABC123', name, now=now)

    def test_a_pairing_ends_after_ten_minutes_or_when_another_starts(self):
        pairing = remote_controllers.start_pairing('dashboard', relay=RELAY, now=1000)
        hashed = remote_crypto.pairing_hash(read_url(pairing['url'])['token'])
        key = remote_crypto.public_raw(remote_crypto.new_private())
        self.assertIsNotNone(remote_controllers.pairing_secret(hashed, now=1599))
        self.assertIsNone(remote_controllers.pairing_secret(hashed, now=1600))
        self.assertEqual(remote_controllers.announced(now=1600), {})
        self.assertFalse(remote_controllers.arrive(pairing['id'], key, 'ABC123', now=1600))
        self.assertEqual(remote_controllers.pairing_state(pairing['id'], now=1600)['state'], 'expired')

        late = remote_controllers.start_pairing('dashboard', relay=RELAY, now=2000)
        self.assertTrue(remote_controllers.arrive(late['id'], key, 'ABC123', now=2599))
        with self.assertRaisesRegex(LookupError, 'expired'):
            remote_controllers.confirm(late['id'], 'ABC123', 'Alex phone', now=2600)

        waiting = remote_controllers.start_pairing('dashboard', relay=RELAY)
        newer = remote_controllers.start_pairing('dashboard', relay=RELAY)
        self.assertEqual(remote_controllers.pairing_state(waiting['id'])['state'], 'cancelled')
        self.assertEqual(remote_controllers.pairing_state(newer['id'])['state'], 'waiting')
        self.assertEqual(remote_controllers.cancel(newer['id'])['state'], 'cancelled')
        self.assertEqual(remote_controllers.announced(), {})

    def test_only_the_person_pairs_never_a_dispatched_session(self):
        pairing = remote_controllers.start_pairing('dashboard', relay=RELAY)
        remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(remote_crypto.new_private()), 'ABC123')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            with self.assertRaisesRegex(PermissionError, 'Dispatched'):
                remote_controllers.start_pairing('dashboard', relay=RELAY)
            with self.assertRaisesRegex(PermissionError, 'Dispatched'):
                remote_controllers.confirm(pairing['id'], 'ABC123', 'Alex phone')
        with self.assertRaisesRegex(ValueError, 'Only the person'):
            remote_controllers.start_pairing('agent', relay=RELAY)

    def test_permissions_and_workspaces_are_the_known_ones(self):
        controller, _ = self.paired(permissions=['see'], workspaces=['default', 'private'])
        self.assertEqual((controller['permissions'], controller['workspaces']), (['see'], ['default', 'private']))
        for change in ({'permissions': ['fly']}, {'workspaces': ['nowhere']}, {'workspaces': []}, {'name': ' '}):
            with self.assertRaises(ValueError):
                remote_controllers.change(controller['id'], **change)
        changed = remote_controllers.change(controller['id'], name='Tablet', permissions=['stop', 'see', 'start'])
        self.assertEqual((changed['name'], changed['permissions']), ('Tablet', ['see', 'stop', 'start']))
        self.assertEqual(remote_controllers.label(changed), 'Tablet (remote control)')

    def test_a_revoked_or_quiet_controller_acts_no_more(self):
        start = time.time()
        revoked, _ = self.paired(now=start)
        quiet, _ = self.paired(now=start, name='Tablet')
        remote_controllers.revoke(revoked['id'])
        self.assertIsNone(remote_controllers.secret(revoked['id']))
        self.assertNotIn(revoked['id'], [whose for _, whose in remote_controllers.announced()[RELAY].values()])
        self.assertFalse(remote_controllers.get(revoked['id'])['usable'])

        month = start + remote_controllers.EXPIRES_AFTER
        self.assertIsNone(remote_controllers.secret(quiet['id'], now=month))
        self.assertTrue(remote_controllers.get(quiet['id'], now=month)['expired'])
        self.assertEqual(remote_controllers.announced(now=month), {})
        remote_controllers.seen(quiet['id'], now=start + 86400)
        self.assertIsNotNone(remote_controllers.secret(quiet['id'], now=month))

    def test_a_passkey_is_registered_once_right_after_pairing(self):
        start = time.time()
        controller, key = self.paired(now=start)
        record = {'credential': 'AA', 'public_key': 'BB', 'rp_id': RP_ID, 'origin': ORIGIN, 'sign_count': 0}
        with self.assertRaisesRegex(PermissionError, 'right after pairing'):
            remote_controllers.register_passkey(controller['id'], record, now=start + 601)
        remote_controllers.register_passkey(controller['id'], record, now=start + 10)
        with self.assertRaisesRegex(PermissionError, 'already'):
            remote_controllers.register_passkey(controller['id'], {**record, 'credential': 'CC'}, now=start + 20)
        self.assertEqual(remote_controllers.secret(controller['id'])['passkey_record']['credential'], 'AA')
        self.assertTrue(remote_controllers.passkey_used(controller['id'], 5))
        self.assertFalse(remote_controllers.passkey_used(controller['id'], 5))
        self.assertFalse(remote_controllers.passkey_used(controller['id'], 3))
        self.assertTrue(remote_controllers.passkey_used(controller['id'], 6))

    def test_the_store_is_private_to_this_user(self):
        self.paired()
        if os.name == 'posix':
            self.assertEqual(remote_controllers.path().stat().st_mode & 0o777, 0o600)


class RemoteApiTests(DataCase):
    """``/api/remote``: what Devices → Controllers calls, acting for the person (ADR 0320)."""

    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient
        from dashboard_client import dashboard_client
        from imprint.api import app
        self.enterContext(patch.object(remote_controllers, 'default_relay', return_value=RELAY))
        self.api = dashboard_client(app)
        self.stranger = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))

    def test_the_person_pairs_changes_and_revokes_a_controller(self):
        pairing = self.api.post('/api/remote/pairings').json()['pairing']
        self.assertTrue(pairing['url'].startswith(f'{ORIGIN}/remote#'))
        self.assertTrue(pairing['qr'].startswith('<svg '))
        self.assertEqual((pairing['state'], pairing['code'], pairing['relay']), ('waiting', None, RELAY))
        route = f"/api/remote/pairings/{pairing['id']}"
        remote_controllers.arrive(pairing['id'], remote_crypto.public_raw(remote_crypto.new_private()), 'ABC123', 'Pixel')
        arrived = self.api.get(route).json()['pairing']
        self.assertEqual((arrived['state'], arrived['code'], arrived['suggested_name']), ('arrived', 'ABC123', 'Pixel'))
        self.assertNotIn('url', arrived)

        wrong = self.api.post(f'{route}/confirm', json={'code': 'ABC124', 'name': 'Pixel'})
        self.assertEqual(wrong.status_code, 400)
        self.assertIn('not the code', wrong.json()['error'])
        bad = self.api.post(f'{route}/confirm', json={'code': 'ABC123', 'name': 'Pixel', 'workspaces': ['nowhere']})
        self.assertEqual(bad.status_code, 400)
        controller = self.api.post(f'{route}/confirm', json={'code': 'ABC123', 'name': 'Pixel',
                                                             'permissions': ['see'], 'workspaces': ['private']}).json()
        controller = controller['controller']
        self.assertEqual((controller['permissions'], controller['workspaces']), (['see'], ['private']))

        listed = self.api.get('/api/remote/controllers').json()
        self.assertEqual([c['id'] for c in listed['controllers']], [controller['id']])
        self.assertEqual((listed['defaults'], listed['active']), (['see', 'write', 'approve', 'stop'], 'default'))
        self.assertIn('private', listed['workspaces'])
        changed = self.api.patch(f"/api/remote/controllers/{controller['id']}", json={'permissions': ['see', 'stop']})
        self.assertEqual(changed.json()['controller']['permissions'], ['see', 'stop'])
        self.assertEqual(self.api.patch(f"/api/remote/controllers/{controller['id']}",
                                        json={'permissions': ['fly']}).status_code, 400)
        revoked = self.api.post(f"/api/remote/controllers/{controller['id']}/revoke").json()['controller']
        self.assertFalse(revoked['usable'])
        self.assertEqual(self.api.post('/api/remote/controllers/c-nobody/revoke').status_code, 404)
        self.assertEqual(self.api.get('/api/remote/pairings/p-nobody').status_code, 404)

    def test_only_the_persons_dashboard_pairs_or_reads_the_code(self):
        pairing = self.api.post('/api/remote/pairings').json()['pairing']
        route = f"/api/remote/pairings/{pairing['id']}"
        for method, path in (('post', '/api/remote/pairings'), ('get', route), ('post', f'{route}/confirm'),
                             ('post', f'{route}/cancel'), ('get', '/api/remote/controllers'),
                             ('patch', '/api/remote/controllers/c-abc234'),
                             ('post', '/api/remote/controllers/c-abc234/revoke')):
            with self.subTest(method=method, path=path):
                self.assertEqual(getattr(self.stranger, method)(path).status_code, 403)
        self.assertEqual(self.api.get(route).json()['pairing']['state'], 'waiting')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            refused = self.api.post('/api/remote/pairings')
        self.assertEqual(refused.status_code, 403)
        self.assertIn('Dispatched', refused.json()['error'])
        self.assertEqual(self.api.post(f'{route}/cancel').json()['pairing']['state'], 'cancelled')


class CryptoTests(unittest.TestCase):
    def sessions(self, *, device_token=b'', controller_token=b''):
        device, controller = remote_crypto.new_private(), remote_crypto.new_private()
        device_nonce, controller_nonce = remote_crypto.new_nonce(), remote_crypto.new_nonce()
        mine = remote_crypto.session(device, remote_crypto.public_raw(controller), device=True,
                                     device_nonce=device_nonce, controller_nonce=controller_nonce, token=device_token)
        theirs = remote_crypto.session(controller, remote_crypto.public_raw(device), device=False,
                                       device_nonce=device_nonce, controller_nonce=controller_nonce,
                                       token=controller_token)
        return mine, theirs

    def test_both_sides_derive_the_same_keys_and_code(self):
        token = remote_crypto.new_token()
        device, controller = self.sessions(device_token=token, controller_token=token)
        self.assertEqual(device.code, controller.code)
        self.assertEqual(len(device.code), remote_crypto.CODE_LENGTH)
        self.assertTrue(set(device.code) <= set(remote_crypto.CODE_ALPHABET))
        self.assertEqual(controller.cipher.open(device.cipher.seal(b'to the browser')), b'to the browser')
        self.assertEqual(device.cipher.open(controller.cipher.seal(b'to the device')), b'to the device')
        with self.assertRaises(FrameError):  # a side never opens its own frames
            device.cipher.open(device.cipher.seal(b'echo'))

    def test_a_relay_without_the_token_derives_nothing_the_device_opens(self):
        device, controller = self.sessions(device_token=remote_crypto.new_token(),
                                           controller_token=remote_crypto.new_token())
        self.assertNotEqual(device.code, controller.code)
        with self.assertRaises(FrameError):
            device.cipher.open(controller.cipher.seal(b'hello'))

    def test_hellos_are_read_strictly(self):
        key = remote_crypto.public_raw(remote_crypto.new_private())
        nonce = remote_crypto.new_nonce()
        self.assertEqual(remote_crypto.read_hello(remote_crypto.hello(key, nonce)), (key, nonce))
        for frame in (b'not json', b'{"remote":2}', b'{"remote":1,"key":"AA","nonce":"AA"}'):
            with self.assertRaises(remote_crypto.RemoteCryptoError):
                remote_crypto.read_hello(frame)

    def test_an_assertion_holds_only_for_its_prompt_decision_page_and_passkey(self):
        controller_hash = remote_crypto.key_hash(remote_crypto.public_raw(remote_crypto.new_private()))
        device = remote_crypto.key_hash(remote_crypto.public_raw(remote_crypto.new_private()))
        authenticator = SoftwarePasskey()
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'another request'):
            remote_crypto.registered_passkey(authenticator.registration('x' * 43), controller_hash=controller_hash,
                                             rp_id=RP_ID, origin=ORIGIN)
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'outside'):
            remote_crypto.registered_passkey(authenticator.registration(controller_hash, origin='https://evil.example'),
                                             controller_hash=controller_hash, rp_id=RP_ID, origin=ORIGIN)
        bare = authenticator.registration(controller_hash)
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'base64url|attestation'):
            remote_crypto.registered_passkey({key: bare[key] for key in ('credential', 'algorithm', 'client_data')},
                                             controller_hash=controller_hash, rp_id=RP_ID, origin=ORIGIN)
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'did not verify you'):
            remote_crypto.registered_passkey(
                authenticator.registration(controller_hash, flags=remote_crypto.USER_PRESENT | remote_crypto.ATTESTED),
                controller_hash=controller_hash, rp_id=RP_ID, origin=ORIGIN)
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'another site'):
            remote_crypto.registered_passkey(authenticator.registration(controller_hash, rp_id='evil.example'),
                                             controller_hash=controller_hash, rp_id=RP_ID, origin=ORIGIN)
        passkey = remote_crypto.registered_passkey(authenticator.registration(controller_hash),
                                                   controller_hash=controller_hash, rp_id=RP_ID, origin=ORIGIN)
        spki = authenticator.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(passkey['public_key'], remote_crypto.b64(spki))
        challenge = remote_crypto.approval_challenge(device, 'prompt-1', 'allow')
        refused = {
            'another request': authenticator.assertion(remote_crypto.approval_challenge(device, 'prompt-1', 'allow_always')),
            'another request ': authenticator.assertion(remote_crypto.approval_challenge(device, 'prompt-2', 'allow')),
            'did not verify you': authenticator.assertion(challenge, flags=remote_crypto.USER_PRESENT),
            'outside': authenticator.assertion(challenge, origin='https://evil.example'),
            'another site': authenticator.assertion(challenge, rp_id='evil.example'),
            "not this controller's": authenticator.assertion(challenge, credential=b'other'),
            'does not hold': {**authenticator.assertion(challenge),
                              'signature': SoftwarePasskey().assertion(challenge)['signature']},
        }
        for why, assertion in refused.items():
            with self.subTest(why), self.assertRaisesRegex(remote_crypto.RemoteCryptoError, why.strip()):
                remote_crypto.verify_assertion(passkey, assertion, challenge)
        good = authenticator.assertion(challenge, count=7)
        self.assertEqual(remote_crypto.verify_assertion(passkey, good, challenge), 7)
        with self.assertRaisesRegex(remote_crypto.RemoteCryptoError, 'count it used before'):
            remote_crypto.verify_assertion({**passkey, 'sign_count': 7}, good, challenge)


@unittest.skipUnless(share_relay.GO or share_relay.GIVEN, share_relay.NO_RELAY)
class RemoteHostTests(DataCase):
    """The relay built from this checkout, the remote host as the dashboard
    server runs it, and browsers on the other side."""

    def setUp(self):
        super().setUp()
        binary, port = share_relay.relay_binary(), share_relay.free_port()
        log = self.data / 'relay.log'
        with log.open('wb') as out:
            relay = subprocess.Popen([binary, 'relay', '--port', str(port)], stdout=out, stderr=subprocess.STDOUT)
        self.addCleanup(relay.wait, 10)
        self.addCleanup(relay.terminate)
        for _ in range(200):
            with contextlib.suppress(OSError), \
                    contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=2)) as probe:
                probe.request('GET', '/health')
                if probe.getresponse().status == 200:
                    break
            time.sleep(0.05)
        else:
            self.fail(f'the relay did not start: {log.read_text(encoding="utf-8")}')
        self.relay = f'ws://127.0.0.1:{port}'
        self.shown = {'now': 0, 'device': {'name': 'here'}, 'agents': []}
        self.enterContext(patch.object(live_link, '_report', side_effect=lambda: self.shown))
        self.controllers: list[Controller] = []

    def run_host(self, scenario):
        """Run ``scenario`` beside the remote host, as the dashboard server runs it."""
        async def main():
            host = asyncio.create_task(remote_host.manage(tick=0.2))
            try:
                return await asyncio.wait_for(scenario(), 90)
            finally:
                for controller in self.controllers:
                    await controller.close()
                host.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await host
        return asyncio.run(main())

    async def until(self, check, what, timeout=15.0):
        deadline = time.monotonic() + timeout
        while True:
            try:
                return await check()
            except Ended:
                if time.monotonic() > deadline:
                    raise AssertionError(f'{what} did not happen in time')
                await asyncio.sleep(0.1)

    async def scan(self, url, controller=None):
        """A browser scanning the QR, once the host announced its token."""
        controller = controller or Controller()
        self.controllers.append(controller)
        welcome = await self.until(lambda: controller.pair(url), 'joining by the pairing token')
        return controller, welcome

    async def pair(self, *, name='Alex phone', passkey: SoftwarePasskey | None = None, **settings):
        pairing = await asyncio.to_thread(remote_controllers.start_pairing, 'dashboard', relay=self.relay)
        controller, _ = await self.scan(pairing['url'])
        record = await asyncio.to_thread(remote_controllers.confirm, pairing['id'], controller.code, name, **settings)
        await controller.push('paired')
        if passkey is not None:
            answer = await controller.request('passkey', passkey.registration(controller.hash))
            self.assertEqual(answer, {'id': answer['id'], 'ok': True, 'body': {'passkey': True}})
        return controller, record

    def refused(self, answer, why):
        self.assertFalse(answer['ok'], answer)
        self.assertIn(why, answer['error'])

    def test_pairing_over_the_relay_takes_the_code_and_the_token_works_once(self):
        async def scenario():
            pairing = await asyncio.to_thread(remote_controllers.start_pairing, 'dashboard', relay=self.relay)
            browser, welcome = await self.scan(pairing['url'])
            self.assertEqual(welcome['device']['key_hash'], remote_controllers.device_hash())
            self.assertEqual((welcome['controller'], welcome['pairing']['id']), (None, pairing['id']))
            state = remote_controllers.pairing_state(pairing['id'])
            self.assertEqual((state['state'], state['code']), ('arrived', browser.code))
            self.refused(await browser.request('live'), 'Confirm the code on the device first')
            self.refused(await browser.request('whoami'), 'Confirm the code on the device first')

            # The token opened the pairing once: a second browser with the same QR gets nothing.
            late = Controller()
            self.controllers.append(late)
            with self.assertRaises(Ended):
                await late.pair(pairing['url'])
            with self.assertRaises(ValueError):
                await asyncio.to_thread(remote_controllers.confirm, pairing['id'], 'WRONG1', 'Alex phone')
            self.refused(await browser.request('live'), 'Confirm the code on the device first')

            record = await asyncio.to_thread(remote_controllers.confirm, pairing['id'], browser.code, 'Alex phone')
            paired = await browser.push('paired')
            self.assertEqual(paired['controller']['id'], record['id'])
            whoami = await browser.request('whoami')
            self.assertEqual(whoami['body'], {'id': record['id'], 'name': 'Alex phone',
                                              'permissions': ['see', 'write', 'approve', 'stop'],
                                              'workspaces': ['default'], 'passkey': False})

            # It comes back by its own key, and the device never held that key's private half.
            await browser.close()
            welcome = await self.until(browser.connect, 'coming back as the controller')
            self.assertEqual((welcome['controller']['id'], welcome['pairing']), (record['id'], None))
            stored = remote_controllers.path().read_bytes()
            private = browser.key.private_numbers().private_value.to_bytes(32, 'big')
            for form in (private, private.hex().encode(), remote_crypto.b64(private).encode(),
                         remote_crypto.private_pem(browser.key)):
                self.assertNotIn(form, stored)
            with self.assertRaises(Ended):
                await Controller().pair(pairing['url'])
        self.run_host(scenario)

    def test_a_hello_without_the_token_does_not_take_the_pairing(self):
        async def scenario():
            pairing = await asyncio.to_thread(remote_controllers.start_pairing, 'dashboard', relay=self.relay)
            stranger = Controller()
            self.controllers.append(stranger)

            async def tokenless():
                try:
                    await stranger.pair(pairing['url'], token=b'')
                except Ended as error:
                    if str(error).startswith('refused'):
                        raise
                    return str(error)
                self.fail('a tokenless hello took the pairing')

            await self.until(tokenless, 'a tokenless hello')
            await stranger.close()
            hashed = remote_crypto.pairing_hash(read_url(pairing['url'])['token'])
            self.assertEqual(remote_controllers.pairing_state(pairing['id'])['state'], 'waiting')
            self.assertIsNotNone(remote_controllers.pairing_secret(hashed))
            browser, _ = await self.scan(pairing['url'])
            self.assertEqual(remote_controllers.pairing_state(pairing['id'])['state'], 'arrived')
            self.assertEqual(remote_controllers.pairing_state(pairing['id'])['code'], browser.code)
        self.run_host(scenario)

    def test_an_expired_or_cancelled_pairing_opens_nothing(self):
        async def scenario():
            pairing = await asyncio.to_thread(remote_controllers.start_pairing, 'dashboard', relay=self.relay)
            with remote_controllers.connection() as conn:
                conn.execute('UPDATE pairings SET expires_at = ? WHERE id = ?', (time.time() - 1, pairing['id']))
            remote_host.wake()
            browser = Controller()
            self.controllers.append(browser)
            with self.assertRaises(Ended):
                await browser.pair(pairing['url'])
            self.assertEqual(remote_controllers.pairing_state(pairing['id'])['state'], 'expired')

            # Cancelled while the browser waits for the person: the join ends.
            pairing = await asyncio.to_thread(remote_controllers.start_pairing, 'dashboard', relay=self.relay)
            browser, _ = await self.scan(pairing['url'])
            await asyncio.to_thread(remote_controllers.cancel, pairing['id'])
            self.assertIn('cancelled', (await browser.push('ended'))['reason'])
            self.assertEqual(remote_controllers.controllers(), [])
        self.run_host(scenario)

    def test_a_controller_sees_and_acts_on_switched_on_sessions_in_its_workspaces_only(self):
        on = {'on': True}
        self.shown['agents'] = [
            {'id': 'a', 'workspace': 'default', 'state': 'working', 'remote_control': on, 'prompts': [{'id': 'p-a'}]},
            {'id': 'b', 'workspace': 'default', 'state': 'working', 'remote_control': {'on': False}},
            {'id': 'c', 'workspace': 'private', 'state': 'waiting', 'remote_control': on},
        ]

        async def scenario():
            browser, record = await self.pair()
            live = (await browser.request('live'))['body']
            self.assertEqual([agent['id'] for agent in live['agents']], ['a'])
            self.assertEqual((live['counts']['working'], live['counts']['waiting']), (1, 0))
            for op, body in (('trail', {'agent': 'b'}), ('trail', {'agent': 'c'}), ('message', {'agent': 'b', 'text': 'hi'}),
                             ('answer', {'agent': 'c', 'prompt': 'p', 'answer': {'decision': 'deny'}})):
                self.refused(await browser.request(op, body), 'not open to remote control')
            self.refused(await browser.request('claim', {}), "does not serve 'claim'")
            # Allow needs a passkey, and this controller registered none.
            allow = {'agent': 'a', 'prompt': 'p-a', 'answer': {'decision': 'allow'}}
            self.refused(await browser.request('answer', allow), 'has no passkey')

            self.assertTrue((await browser.request('watch', {'on': True}))['body']['watching'])
            self.assertEqual([agent['id'] for agent in (await browser.push('live'))['body']['agents']], ['a'])
            await asyncio.to_thread(remote_controllers.change, record['id'], workspaces=['default', 'private'],
                                    permissions=['see'])
            live = (await browser.request('live'))['body']
            self.assertEqual([agent['id'] for agent in live['agents']], ['a', 'c'])
            self.refused(await browser.request('message', {'agent': 'a', 'text': 'hi'}), 'may not write')
            self.refused(await browser.request('stop', {'agent': 'a', 'run': 'r'}), 'may not stop')

            # Revoked: ended at once, refused on the way back.
            await asyncio.to_thread(remote_controllers.revoke, record['id'])
            self.assertIn('revoked', (await browser.push('ended', timeout=5))['reason'])
            with self.assertRaises(Ended):
                await browser.request('live')
            with self.assertRaises(Ended):
                await browser.connect()
        self.run_host(scenario)

    def test_allow_needs_the_passkey_and_reaches_the_real_hook_naming_the_controller(self):
        from imprint import agent_activity, agent_messages, permission_prompts, processes, tasks
        from imprint.dispatch import store
        sid = agent_activity.start_session(None, 'default')
        self.addCleanup(agent_activity.name_client, None, None)
        self.addCleanup(agent_activity.end_session)
        agent_activity.name_client('claude-code', '2.1')
        agent_activity.set_board(BOARD)
        task = tasks.create('Fixture task', project='fixture', acceptance=['x'], status='ready', workspace='default')
        tasks.claim(task['id'], actor=tasks.agent(BOARD, client='claude-code'), workspace='default')
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        self.addCleanup(lambda: child.poll() is None and (child.kill(), child.wait()))
        store.add({'id': 'fixture-run', 'workspace': 'default', 'task': task['id'], 'project': 'fixture',
                   'title': 'Fixture task', 'role': 'work', 'client': 'claude-code', 'session': BOARD,
                   'pid': child.pid, 'pid_started': processes.started(child.pid)})
        passkey = SoftwarePasskey()
        label = 'Alex phone (remote control)'

        async def scenario():
            payload = {'session_id': BOARD.split(':')[1], 'tool_name': 'Bash', 'tool_input': {'command': 'printf hi'}}
            hook = asyncio.create_task(asyncio.to_thread(permission_prompts.wait, payload, self.data, 60))
            while not (prompts := permission_prompts.pending(self.data)):
                await asyncio.sleep(0.02)
            prompt = prompts[0]['id']
            self.shown['agents'] = [{'id': sid, 'workspace': 'default', 'state': 'waiting', 'client': 'claude-code',
                                     'remote_control': {'on': True}, 'prompts': prompts,
                                     'dispatched': {'run': 'fixture-run'}}]
            browser, _ = await self.pair(passkey=passkey)
            device = remote_controllers.device_hash()

            def allow(decision='allow', signed=None, **changes):
                challenge = remote_crypto.approval_challenge(device, prompt, signed or decision)
                return {'agent': sid, 'prompt': prompt, 'answer': {'decision': decision},
                        'passkey': passkey.assertion(challenge, **changes)}

            self.refused(await browser.request('answer', {'agent': sid, 'prompt': prompt,
                                                          'answer': {'decision': 'allow'}}), 'Allow needs your passkey')
            self.refused(await browser.request('answer', allow('allow', signed='deny')), 'another request')
            self.refused(await browser.request('answer', allow(flags=remote_crypto.USER_PRESENT)), 'did not verify you')
            self.refused(await browser.request('answer', allow('allow_always', signed='allow')), 'another request')
            self.assertFalse(permission_prompts.pending(self.data)[0].get('answered'))
            self.assertFalse(hook.done())

            granted = allow()
            self.assertEqual((await browser.request('answer', granted))['body']['state'], 'delivered')
            output = await asyncio.wait_for(hook, 20)
            self.assertEqual(output['hookSpecificOutput']['decision']['behavior'], 'allow')
            # The same signature again: its count was used.
            self.refused(await browser.request('answer', granted), 'count it used before')

            sent = (await browser.request('message', {'agent': sid, 'text': 'Check the fixture'}))['body']
            self.assertEqual(sent['message']['text'], f'From {label}: Check the fixture')
            self.assertEqual((await browser.request('stop', {'agent': sid, 'run': 'fixture-run'}))['body'],
                             {'stopped': True})
            trail = (await browser.request('trail', {'agent': sid}))['body']
            self.assertIn(f'Answered from {label}', [entry['text'] for entry in trail['remote_actions']])
            self.assertEqual(trail['messages'][0]['text'], f'From {label}: Check the fixture')

        self.run_host(scenario)
        self.assertNotEqual(child.wait(20), 0)
        self.assertEqual(store.get('fixture-run')['stop_reason'], f'was stopped by the person from {label}')
        self.assertEqual([c['text'] for c in tasks.get(task['id'], workspace='default')['comments']],
                         [f'From {label}: Check the fixture'])
        self.assertEqual([entry['text'] for entry in permission_prompts.remote_answers(self.data, sid)],
                         [f'Answered from {label}'])
        self.assertEqual(agent_messages.messages(BOARD)[0]['text'], f'From {label}: Check the fixture')


if __name__ == '__main__':
    unittest.main()
