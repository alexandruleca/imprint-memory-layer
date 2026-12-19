"""Encrypted Board notifications through a paired phone (ADR 0511)."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from imprint import cli_sync, config, permission_prompts, sync_delta, sync_pairs, tasks, web_push
from imprint.tasks import push
from dashboard_client import person_headers
from test_sync_bundle import FakeClient

# RFC 8291 section 5 and Appendix A, https://www.rfc-editor.org/rfc/rfc8291#appendix-A
KEYS = {'auth': 'BTBZMqHH6r4Tts7J_aSIgg',
        'p256dh': 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4'}
ENDPOINT = 'https://push.quentistaryo.com/v1/private-endpoint'
SUBSCRIPTION = {'endpoint': ENDPOINT, 'keys': KEYS}
AGENT = tasks.agent('worker', name='smith', client='codex')


def decode(text):
    return base64.urlsafe_b64decode(text + '==')


def private(text):
    return ec.derive_private_key(int.from_bytes(decode(text), 'big'), ec.SECP256R1())


def decrypt(body):
    """Independent receiver using extract and one expand block directly."""
    ua = private('q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94')
    salt, size, length = body[:16], int.from_bytes(body[16:20], 'big'), body[20]
    if length != 65 or size != 4096 or len(body) > size:
        raise ValueError('bad framing')
    public = body[21:21 + length]
    sender = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
    raw = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def mac(key, value):
        return hmac.new(key, value, hashlib.sha256).digest()

    prk_key = mac(decode(KEYS['auth']), ua.exchange(ec.ECDH(), sender))
    ikm = mac(prk_key, b'WebPush: info\x00' + raw + public + b'\x01')
    prk = mac(salt, ikm)
    key = mac(prk, b'Content-Encoding: aes128gcm\x00\x01')[:16]
    nonce = mac(prk, b'Content-Encoding: nonce\x00\x01')[:12]
    record = AESGCM(key).decrypt(nonce, body[21 + length:], None).rstrip(b'\x00')
    if not record.endswith(b'\x02'):
        raise ValueError('missing final delimiter')
    return record[:-1]


class PushCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name, 'IMPRINT_WORKSPACE': 'default',
                                     'IMPRINT_SYNC_PUSH': 'true', 'IMPRINT_SYNC_PUSH_HOSTS': 'push.quentistaryo.com'})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(sync_pairs.set_push_subscription, None)
        transport = patch.object(httpx.HTTPTransport, 'handle_request', return_value=httpx.Response(201))
        self.post = transport.start()
        self.addCleanup(transport.stop)
        self.addCleanup(push._pending.join)

    def pair(self, **fields):
        pair = {'id': 'pair', 'room': 'room', 'secret': 'secret', 'workspace': 'default',
                'remote_workspace': 'mobile', 'direction': 'both', 'enabled': True, 'state': 'active',
                'peer': {'hostname': 'phone', 'fingerprint': '12345678'}, 'relay': 'wss://relay.example.org',
                'created_at': time.time(), 'last_seen': None, 'last_error': '', **fields}
        sync_pairs.save(pair)
        return pair


class EncryptionTests(PushCase):
    def test_appendix_a_both_directions(self):
        body = decode('DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml'
                      'mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT'
                      'pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN')
        plaintext = b'When I grow up, I want to be a watermelon'
        self.assertEqual(decrypt(body), plaintext)
        with patch.object(ec, 'generate_private_key',
                          return_value=private('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw')), \
                patch('imprint.web_push.secrets.token_bytes', return_value=decode('DGv6ra1nlYgDCS1FRnbzlw')):
            self.assertEqual(web_push.encrypt(KEYS, plaintext), body)

    def test_fresh_sender_and_salt_and_maximum_record(self):
        plaintext = os.urandom(3993)
        first, second = (web_push.encrypt(KEYS, plaintext) for _ in range(2))
        self.assertEqual(len(first), 4096)
        self.assertNotEqual(first[:16], second[:16])
        self.assertNotEqual(first[21:86], second[21:86])
        self.assertEqual(decrypt(first), plaintext)
        self.assertEqual(decrypt(second), plaintext)
        with self.assertRaises(ValueError):
            web_push.encrypt(KEYS, plaintext + b'x')

    def test_browser_post_vapid_and_private_device_key(self):
        payload = {'kind': 'question', 'title': 'Café 東京'}
        endpoint = 'https://browser.example.org:8443/path/private'
        with self.assertNoLogs('httpx', level='INFO'):
            self.assertEqual(web_push.send(endpoint, KEYS, payload, 'normal'), 201)
        request = self.post.call_args.args[0]
        self.assertEqual((request.method, str(request.url)), ('POST', endpoint))
        self.assertEqual(json.loads(decrypt(request.content)), payload)
        self.assertEqual(request.headers['content-encoding'], 'aes128gcm')
        self.assertEqual(request.headers['urgency'], 'normal')
        self.assertEqual(request.headers['ttl'], '300')
        auth, public = request.headers['authorization'].split(', k=')
        self.assertTrue(auth.startswith('vapid t='))
        header, claims, signature = auth[8:].split('.')
        self.assertEqual(json.loads(decode(header))['alg'], 'ES256')
        data = json.loads(decode(claims))
        self.assertEqual(data['aud'], 'https://browser.example.org:8443')
        self.assertTrue(time.time() < data['exp'] <= time.time() + 86400)
        raw = decode(signature)
        self.assertEqual(len(raw), 64)
        der = utils.encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(public))
        key.verify(der, f'{header}.{claims}'.encode('ascii'), ec.ECDSA(hashes.SHA256()))
        self.assertEqual(public, web_push.vapid_public_key())
        self.assertNotEqual(decode(public), request.content[21:86])
        if os.name != 'nt':
            self.assertEqual((self.data / 'vapid.pem').stat().st_mode & 0o777, 0o600)
        with patch.object(config, 'get_data_dir', return_value=self.data / 'second'):
            self.assertNotEqual(public, web_push.vapid_public_key())

    def test_transport_error_never_reports_endpoint(self):
        self.post.side_effect = httpx.ConnectError(ENDPOINT)
        with self.assertRaises(OSError) as caught:
            web_push.send(ENDPOINT, KEYS, {})
        self.assertNotIn(ENDPOINT, str(caught.exception))


class HandshakeTests(PushCase):
    def exchange(self, pair, **extra):
        sent = []
        replies = [{'pair_id': 'pair', 'workspace': 'mobile', 'state': 'active', 'enabled': True},
                   {'digest': 'a' * 64, 'last_local_digest': 'a' * 64, 'last_remote_digest': 'a' * 64,
                    'tasks': True, **extra}]

        class Channel:
            async def send(self, frame):
                sent.append(frame)

            async def recv(self, timeout=None):
                return replies.pop(0)

        with patch.object(sync_delta, 'manifest', return_value={}), patch.object(sync_delta, 'digest', return_value='a' * 64):
            change = asyncio.run(sync_pairs.exchange(Channel(), pair, pair['peer'], provider=True))
        return change, sent

    def test_legacy_rotation_and_withdrawal_even_when_idle(self):
        pair = self.pair(local_digest='a' * 64, remote_digest='a' * 64)
        change, sent = self.exchange(pair)
        self.assertFalse(change)
        self.assertNotIn('web_push', sent[1])
        self.assertNotIn('peer_push', sync_pairs.get('pair'))
        sync_pairs.set_push_subscription(SUBSCRIPTION)
        change, sent = self.exchange(pair, web_push=SUBSCRIPTION)
        self.assertFalse(change)
        self.assertNotIn('web_push', sent[0])
        self.assertEqual(sent[1]['web_push'], SUBSCRIPTION)
        self.assertEqual(sync_pairs.get('pair')['peer_push'], SUBSCRIPTION)
        newer = dict(SUBSCRIPTION, endpoint=ENDPOINT + '2')
        self.exchange(pair, web_push=newer)
        self.assertEqual(sync_pairs.get('pair')['peer_push'], newer)
        sync_pairs.set_push_subscription(None)
        _, sent = self.exchange(pair)
        self.assertNotIn('web_push', sent[1])
        self.assertIsNone(sync_pairs.get('pair').get('peer_push'))

    def test_only_valid_keys_and_trusted_endpoints(self):
        pair = self.pair()
        for value in ('http://push.quentistaryo.com/a', 'https://user@push.quentistaryo.com/path',
                      'https://push.quentistaryo.com.evil.example/a', 'https://127.0.0.1/a',
                      ENDPOINT + 'a' * 4096, ENDPOINT + '#fragment', 'https://[bad', 123):
            self.exchange(pair, web_push=dict(SUBSCRIPTION, endpoint=value))
            self.assertIsNone(sync_pairs.get('pair').get('peer_push'))
        for keys in ({}, dict(KEYS, p256dh='A' * 87), dict(KEYS, auth='A'), dict(KEYS, auth=[])):
            self.exchange(pair, web_push=dict(SUBSCRIPTION, keys=keys))
            self.assertIsNone(sync_pairs.get('pair').get('peer_push'))
        os.environ['IMPRINT_SYNC_PUSH_HOSTS'] = 'push.example.org,ntfy.example.org'
        other = dict(SUBSCRIPTION, endpoint='https://ntfy.example.org/topic?up=1')
        self.exchange(pair, web_push=other)
        self.assertEqual(sync_pairs.get('pair')['peer_push'], other)
        self.exchange(pair, web_push={'endpoint': 'malformed'})
        self.assertIsNone(sync_pairs.get('pair').get('peer_push'))

    def test_subscription_respects_the_direction_and_opt_out(self):
        sync_pairs.set_push_subscription(SUBSCRIPTION)
        _, sent = self.exchange(self.pair(direction='send'), web_push=SUBSCRIPTION)
        self.assertNotIn('web_push', sent[1])
        self.assertEqual(sync_pairs.get('pair')['peer_push'], SUBSCRIPTION)
        _, sent = self.exchange(self.pair(direction='receive'), web_push=SUBSCRIPTION)
        self.assertEqual(sent[1]['web_push'], SUBSCRIPTION)
        self.assertNotIn('peer_push', sync_pairs.get('pair'))
        os.environ['IMPRINT_SYNC_PUSH'] = 'false'
        _, sent = self.exchange(self.pair())
        self.assertNotIn('web_push', sent[1])

    def test_pair_apis_and_export_omit_credentials(self):
        from imprint.api import app
        self.exchange(self.pair(), web_push=SUBSCRIPTION)
        self.assertEqual(sync_pairs.get('pair')['peer_push'], SUBSCRIPTION)
        public = web_push.vapid_public_key()

        async def responses():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420',
                                         headers=person_headers(app)) as client:
                for response in (await client.get('/api/sync/peers'),
                                 await client.post('/api/sync/peers/pair', json={'action': 'enabled', 'enabled': False})):
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['peers'][0]['id'], 'pair')
                    for secret in ('peer_push', ENDPOINT, *KEYS.values()):
                        self.assertNotIn(secret, response.text)

        asyncio.run(responses())
        with patch.object(cli_sync.vectorstore, '_ensure_collection', return_value=(FakeClient(self.data), 'memories')):
            bundle = cli_sync.export_snapshot(workspace='default')
        exported = b''.join(p.read_bytes() for p in bundle.rglob('*') if p.is_file())
        for secret in (ENDPOINT, *KEYS.values(), public, 'PRIVATE KEY'):
            self.assertNotIn(secret.encode(), exported)


class BoardTests(PushCase):
    def setUp(self):
        super().setUp()
        self.pair(peer_push=SUBSCRIPTION)
        self.task = tasks.create('Rotate ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8', project='shop',
                                 acceptance=['It works'], status='ready')['id']

    def test_only_visible_local_events_notify_once_and_sync_is_silent(self):
        tasks.block(self.task, 'An ordinary block', actor=AGENT)
        tasks.comment(self.task, 'For @holder and `@user`', actor=AGENT)
        tasks.comment(self.task, 'My own note', to=['user'])
        asked = tasks.block(self.task, 'Secret question text', options=['One', 'Two'], category='decision',
                            recommendation='One', actor=AGENT)
        push._pending.join()
        tasks.unblock(self.task)
        tasks.move(self.task, 'review', actor=AGENT)
        push._pending.join()
        tasks.move(self.task, 'review', position=1)
        tasks.comment(self.task, 'Secret comment text @user', actor=AGENT)
        push._pending.join()
        messages = [json.loads(decrypt(call.args[0].content)) for call in self.post.call_args_list]
        self.assertEqual([m['kind'] for m in messages], ['question', 'review', 'comment'])
        self.assertEqual(messages[0]['event'], asked['blocked']['question'])
        for message, call in zip(messages, self.post.call_args_list):
            self.assertEqual(set(message), {'kind', 'title', 'task', 'uid', 'event'})
            self.assertEqual(message['task'], self.task)
            self.assertIn('[REDACTED:', message['title'])
            self.assertEqual(call.args[0].headers['urgency'], 'high')
            self.assertEqual(str(call.args[0].url), ENDPOINT)
        records = tasks.sync_export(list(tasks.sync_manifest()))
        config.register_workspace('other')
        self.pair(workspace='other')
        with patch.object(push, 'enqueue') as enqueue:
            self.assertGreater(tasks.sync_import(records, workspace='other')['inserted'], 0)
            enqueue.assert_not_called()

    def test_no_notification_when_dispatcher_reviews_or_transaction_rolls_back(self):
        tasks.announce_dispatching('other', 'desktop', True, workspace='default', roles=['review'])
        tasks.move(self.task, 'review')
        push._pending.join()
        with patch.object(push, 'enqueue') as enqueue, patch('imprint.tasks.changes._project', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                tasks.comment(self.task, 'To you', to=['user'], actor=AGENT)
            enqueue.assert_not_called()
        self.post.assert_not_called()

    def test_disabled_paused_receive_only_and_other_workspaces_are_silent(self):
        for fields in ({'enabled': False}, {'peer_paused': True}, {'direction': 'receive'},
                       {'workspace': 'other'}, {'state': 'forget_pending'}, {'peer_push': None}):
            self.pair(**{'peer_push': SUBSCRIPTION, **fields})
            tasks.comment(self.task, 'To you', to=['user'], actor=AGENT)
            push._pending.join()
        self.pair(peer_push=SUBSCRIPTION)
        os.environ['IMPRINT_SYNC_PUSH'] = 'false'
        tasks.comment(self.task, 'To you', to=['user'], actor=AGENT)
        push._pending.join()
        os.environ['IMPRINT_SYNC_PUSH'] = 'true'
        os.environ['IMPRINT_SYNC_PUSH_HOSTS'] = 'other.example.org'
        tasks.comment(self.task, 'To you', to=['user'], actor=AGENT)
        push._pending.join()
        self.post.assert_not_called()

    def test_network_failure_cannot_block_a_write_or_disclose_the_endpoint(self):
        started, release = threading.Event(), threading.Event()
        timed_out = threading.Event()

        def fail(request):
            started.set()
            if not release.wait(5):
                timed_out.set()
            raise httpx.ConnectError(str(request.url))

        self.post.side_effect = fail
        with self.assertLogs('imprint.tasks.push', level='WARNING') as logs:
            try:
                state = tasks.comment(self.task, 'A message', to=['user'], actor=AGENT)
                self.assertEqual(state['comment_count'], 1)
                self.assertTrue(started.wait(5))
                self.assertTrue(tasks.tag(self.task, add=['ok']))
                self.assertFalse(timed_out.is_set())
            finally:
                release.set()
                push._pending.join()
        self.assertNotIn(ENDPOINT, str(logs.output))
        self.assertIn('delivery failed', str(logs.output))


class AgentTests(PushCase):
    """An agent on this device waits for the person's answer (ADR 0511)."""

    def setUp(self):
        super().setUp()
        self.pair(peer_push=SUBSCRIPTION)
        config.register_workspace('other')
        self.pair(id='pair-other', workspace='other', peer_push=SUBSCRIPTION)  # the same phone: notified once
        grace = patch.object(push, 'PROMPT_GRACE', 0.05)
        grace.start()
        self.addCleanup(grace.stop)

    def record(self, **fields):
        now = time.time()
        return {'id': 'a1b2c3d4e5f60718', 'session': 's1', 'hosted': 's1', 'client': 'cursor', 'kind': 'permission',
                'tool': 'Shell', 'preview': 'cat ~/.ssh/id_ed25519', 'description': 'Read the deploy key',
                'cwd': '/home/me/secret-project', 'pid': os.getpid(), 'created_at': now, 'expires_at': None, **fields}

    def sent(self, count, within=5.0):
        end = time.monotonic() + within
        while self.post.call_count < count and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.2)  # and nothing more
        return [json.loads(decrypt(call.args[0].content)) for call in self.post.call_args_list]

    def test_a_waiting_agent_notifies_each_phone_once_without_what_it_asks(self):
        record = self.record()
        permission_prompts.hold(self.data, record)
        messages = self.sent(1)
        self.assertEqual(messages, [{'kind': 'agent', 'title': 'Cursor asks for your permission',
                                     'prompt': record['id'], 'event': record['id']}])
        self.assertEqual(self.post.call_args.args[0].headers['urgency'], 'high')
        self.assertEqual(str(self.post.call_args.args[0].url), ENDPOINT)

    def test_a_question_from_claude_code_says_so(self):
        record = self.record(id='0f1e2d3c4b5a6978', kind='question', client=None, hosted=None)
        permission_prompts.hold(self.data, record)
        self.assertEqual([m['title'] for m in self.sent(1)], ['Claude Code asks you a question'])

    def test_a_prompt_answered_or_expired_within_the_grace_sends_nothing(self):
        with patch.object(push, 'PROMPT_GRACE', 0.3):
            answered = self.record()
            permission_prompts.hold(self.data, answered)
            permission_prompts.release(self.data, answered)
            permission_prompts.hold(self.data, self.record(id='1111222233334444', expires_at=time.time() + 0.1))
            self.assertEqual(self.sent(1, within=0.8), [])
        os.environ['IMPRINT_SYNC_PUSH'] = 'false'
        try:
            permission_prompts.hold(self.data, self.record(id='5555666677778888'))
            self.assertEqual(self.sent(1, within=0.5), [])
        finally:
            os.environ['IMPRINT_SYNC_PUSH'] = 'true'

    def test_the_claude_code_hook_announces_the_prompt_it_waits_on(self):
        payload = {'session_id': 's1', 'tool_name': 'Bash', 'tool_input': {'command': 'make deploy'},
                   'transcript_path': None, 'cwd': str(self.data)}
        with patch.object(push, 'prompt_waiting') as waiting:
            self.assertIsNone(permission_prompts.wait(payload, self.data, wait_seconds=0.2, poll=0.05))
        path, record = waiting.call_args.args
        self.assertEqual(path, permission_prompts.folder(self.data) / f"{record['id']}.json")
        self.assertEqual(record['tool'], 'Bash')

    def test_a_failing_notification_never_stops_an_agent_from_asking(self):
        with patch.object(push, '_targets', side_effect=RuntimeError('the pairing database is locked')), \
                self.assertLogs('imprint.tasks.push', level='WARNING'):
            path = permission_prompts.hold(self.data, self.record())
            self.assertTrue(path.exists())
            time.sleep(0.3)
        with patch.object(push, 'prompt_waiting', side_effect=RuntimeError('no threads')):
            self.assertTrue(permission_prompts.hold(self.data, self.record(id='9999aaaabbbbcccc')).exists())
