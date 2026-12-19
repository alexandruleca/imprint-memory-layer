"""The share provider (ADR 0412): a device answers for the person's Public
links through a relay, here a fake one that reads frames only when a test
asks, so a test can hold a device back mid-bundle."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from unittest.mock import patch

import websockets
from websockets.asyncio.server import serve

from imprint import artifacts, config_schema, sync_ws
from imprint.artifacts import bundle, links, share_provider, store

from test_artifacts import AGENT, DESCRIPTION, ArtifactsTestCase
from test_artifacts_links import forget_relays

HOST = 'share.example'


class FakeRelay:
    """Accepts share connections on /_share and keeps the latest; reads
    nothing until asked."""

    def __init__(self, token=None, name='127.0.0.1', access='open'):
        self.ws = None
        self.connections = 0
        self.connected = asyncio.Event()
        self.closed = asyncio.Event()
        self.origins = []
        self.req = 0
        # With a token, upgrades without "Bearer <token>" get 401, as from
        # a relay that asks for its operator's tokens (ADR 0413), and its
        # /health says so; without one, /health reports ``access`` (None: a
        # relay built before ADR 0413). Reached by ``name``.
        self.token, self.name, self.access = token, name, access
        self.authorizations = []  # of every request, /health's included
        self.refused = asyncio.Event()

    async def __aenter__(self):
        def check(connection, request):
            self.authorizations.append(request.headers.get('Authorization'))
            if request.path == '/health':
                body = {'ok': True, 'public_links': HOST}
                access = 'token' if self.token is not None else self.access
                if access is not None:
                    body['public_links_access'] = access
                return connection.respond(200, json.dumps(body))
            if self.token is not None and request.headers.get('Authorization') != f'Bearer {self.token}':
                self.refused.set()
                return connection.respond(401, 'no listed share token\n')
            return None

        async def handler(ws):
            self.origins.append(ws.request.headers.get('Origin'))
            assert ws.request.path == '/_share', ws.request.path
            self.ws, self.connections = ws, self.connections + 1
            self.closed.clear()
            self.connected.set()
            await ws.wait_closed()
            self.closed.set()
        # The relay's side of the log is not this device's: only the device's is checked for tokens.
        quiet = logging.getLogger('test.fake_relay')
        quiet.setLevel(logging.INFO)
        self.server = await serve(handler, '127.0.0.1', 0, max_queue=1, max_size=None, compression=None,
                                  process_request=check, logger=quiet)
        self.relay = sync_ws.Relay('ws', f'{self.name}:{self.server.sockets[0].getsockname()[1]}')
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()

    async def frame(self):
        message = await asyncio.wait_for(self.ws.recv(), 10)
        return message if isinstance(message, bytes) else json.loads(message)

    async def get(self, link):
        self.req += 1
        await self.ws.send(json.dumps({'type': 'get', 'req': self.req, 'link': link}))
        return self.req

    async def fetch(self, link):
        """One visitor's request: the head, the body and the sizes of its
        binary frames."""
        req = await self.get(link)
        head, body, sizes = None, b'', []
        while True:
            frame = await self.frame()
            if isinstance(frame, bytes):
                self.assert_req(frame, req)
                body += frame[4:]
                sizes.append(len(frame))
            elif frame['type'] == 'head':
                head = frame
            elif frame['type'] == 'end':
                assert frame['req'] == req
                return head, body, sizes

    @staticmethod
    def assert_req(frame, req):
        assert int.from_bytes(frame[:4], 'big') == req, (frame[:4], req)


class ProviderTestCase(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        forget_relays()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_SHARE_VIEWER_MODE': 'embedded'}))
        self.addCleanup(forget_relays)

    def make_shared(self, files=None, host=HOST, hours=24):
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files=files or {'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'})
        created = links.create(state['id'], None, hours, host=host)
        return state, created

    def items(self, host=HOST):
        return {item['link']: item for item in links.answerable('default', host)}

    def run_async(self, coro):
        return asyncio.run(asyncio.wait_for(coro, 60))


class ProviderTests(ProviderTestCase):
    def test_a_provider_announces_answers_and_withdraws(self):
        state, created = self.make_shared()
        secrets = links.secrets_of('default', created['link'])
        served = {}

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, served)
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                self.assertEqual(relay.origins, [None])
                self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [secrets['proof']]})

                head, body, sizes = await relay.fetch(created['link'])
                self.assertEqual((head['status'], head['size']), (200, len(body)))
                self.assertTrue(all(size <= 4 + share_provider.FRAME for size in sizes))
                plain = bundle.open_sealed(body, bundle.unb64(secrets['key']))
                header, contents = bundle.unpack(plain)
                self.assertEqual((header['entry'], header['number'], header['expires_at']),
                                 ('index.html', 1, created['expires_at']))
                self.assertEqual(contents, {'index.html': b'<!DOCTYPE html><h1>Plans</h1>', 'style.css': b'h1{}'})
                self.assertEqual(served, {('default', state['id'], created['link']): 1})
                # Each answer is sealed afresh: another nonce prefix, the same page.
                _, again, _ = await relay.fetch(created['link'])
                self.assertNotEqual(again[16:24], body[16:24])
                self.assertEqual(bundle.open_sealed(again, bundle.unb64(secrets['key'])), plain)

                head, body, _ = await relay.fetch('a' * 24)
                self.assertEqual((head['status'], head['size'], body), (404, 0, b''))

                # Revoked while still announced: the kept bundle is not served.
                await asyncio.to_thread(links.revoke, state['id'], created['link'])
                head, body, _ = await relay.fetch(created['link'])
                self.assertEqual((head['status'], body), (410, b''))
                self.assertEqual(served, {('default', state['id'], created['link']): 2})

                await provider.set_links({})
                self.assertEqual(await relay.frame(), {'type': 'withdraw', 'proofs': [secrets['proof']]})
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_cancel_stops_the_frames_and_the_request_still_ends(self):
        big = os.urandom(20 * 1024 * 1024)  # more than loopback buffers hold
        folder = self.data / 'upload'
        folder.mkdir()
        (folder / 'data.bin').write_bytes(big)
        state = artifacts.create(title='Data', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(folder)],
                                 files={'index.html': '<!DOCTYPE html>'}, paths={'data.bin': str(folder / 'data.bin')})
        created = links.create(state['id'], None, host=HOST)
        served = {}

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, served)
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                await relay.frame()  # announce
                req = await relay.get(created['link'])
                head = await relay.frame()
                self.assertEqual(head['status'], 200)
                # The relay reads nothing for a while: the device waits on the socket.
                await asyncio.sleep(0.3)
                await relay.ws.send(json.dumps({'type': 'cancel', 'req': req}))
                received = 0
                while True:
                    frame = await relay.frame()
                    if isinstance(frame, bytes):
                        relay.assert_req(frame, req)
                        received += len(frame) - 4
                    else:
                        self.assertEqual(frame, {'type': 'end', 'req': req})
                        break
                self.assertLess(received, head['size'])
                self.assertEqual(served, {})  # a cancelled answer is no view
                # The connection still answers.
                head, body, _ = await relay.fetch('a' * 24)
                self.assertEqual(head['status'], 404)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def start(self, relay, served=None):
        provider = share_provider.Provider(relay.relay, HOST, {} if served is None else served)
        return provider

    def test_requests_of_one_link_at_once_share_one_packing(self):
        _, created = self.make_shared()
        packed = []
        real = share_provider.answer

        def slow(item, now=None):
            packed.append(item['link'])
            import time
            time.sleep(0.3)
            return real(item, now)

        async def scenario():
            async with FakeRelay() as relay:
                provider = self.start(relay)
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                await relay.frame()
                with patch.object(share_provider, 'answer', side_effect=slow):
                    reqs = [await relay.get(created['link']) for _ in range(8)]
                    heads, ends = {}, set()
                    while len(ends) < len(reqs):
                        frame = await relay.frame()
                        if isinstance(frame, dict) and frame['type'] == 'head':
                            heads[frame['req']] = frame['status']
                        elif isinstance(frame, dict) and frame['type'] == 'end':
                            ends.add(frame['req'])
                self.assertEqual(packed, [created['link']])
                self.assertEqual(set(heads.values()), {200})
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_packed_version_nobody_asked_for_lately_is_let_go(self):
        _, created = self.make_shared()

        async def scenario():
            async with FakeRelay() as relay:
                provider = self.start(relay)
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                await relay.frame()
                await relay.fetch(created['link'])
                self.assertIn(created['link'], provider._packed)
                later = share_provider.time.monotonic() + share_provider.PACKED_FOR + 1
                with patch.object(share_provider.time, 'monotonic', return_value=later):
                    await provider.set_links(self.items())
                self.assertEqual(provider._packed, {})
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_failure_before_the_head_still_answers_and_ends(self):
        _, created = self.make_shared()

        async def scenario():
            async with FakeRelay() as relay:
                provider = self.start(relay)
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                await relay.frame()
                with patch.object(share_provider, 'answer', side_effect=PermissionError('locked')), \
                        self.assertLogs(share_provider.log, 'ERROR'):
                    head, body, _ = await relay.fetch(created['link'])
                self.assertEqual((head['status'], head['size'], body), (404, 0, b''))
                self.assertEqual(provider._packed, {})  # the failure is not kept
                head, _, _ = await relay.fetch(created['link'])
                self.assertEqual(head['status'], 200)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_change_on_a_closing_connection_is_left_to_the_next_one(self):
        self.make_shared()

        class Closing:
            async def send(self, message):
                raise websockets.exceptions.ConnectionClosedOK(None, None)

        async def scenario():
            provider = share_provider.Provider(sync_ws.Relay('ws', '127.0.0.1:9'), HOST, {})
            provider._ws = Closing()
            await provider.set_links(self.items())  # does not raise ...
            self.assertEqual(provider._announced, set())  # ... and announces them all on the next connection

        self.run_async(scenario())

    def test_frames_the_relay_should_not_send_are_ignored(self):
        _, created = self.make_shared()

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, {})
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                await relay.frame()
                for odd in ('not json', '[]', '{"type":"get","req":"1","link":"x"}',
                            '{"type":"get","req":4294967296,"link":"x"}', '{"type":"get","req":-1,"link":"x"}',
                            '{"type":"cancel","req":99}', '{"type":"later","req":1}'):
                    await relay.ws.send(odd)
                await relay.ws.send(b'\x00\x00\x00\x01binary')
                relay.req = 100
                head, _, _ = await relay.fetch(created['link'])
                self.assertEqual(head['status'], 200)
                self.assertEqual(relay.connections, 1)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_dropped_connection_is_made_again_and_announces_again(self):
        _, created = self.make_shared()
        proof = links.secrets_of('default', created['link'])['proof']

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, {})
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [proof]})
                relay.connected.clear()
                await relay.ws.close()
                # Changes while the connection closes are left to the next one, never raised.
                await provider.set_links({})
                await provider.set_links(self.items())
                await asyncio.wait_for(relay.connected.wait(), 10)
                self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [proof]})
                self.assertEqual(relay.connections, 2)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_relay_restart_brings_the_device_back_at_once_and_other_closes_keep_the_wait(self):
        """ADR 0416: after 1012 the device connects again within seconds,
        whatever its usual wait; a connection that drops (1006) waits as before."""
        self.make_shared()

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, {})
                await provider.set_links(self.items())
                with patch.object(sync_ws, 'restart_delay', return_value=0.0) as delay:
                    task = asyncio.create_task(provider.run())
                    try:
                        await asyncio.wait_for(relay.connected.wait(), 10)
                        provider.retry = 30.0  # as after failures: the usual wait is long
                        await relay.ws.close(1012, 'service restart')
                        for _ in range(500):
                            if relay.connections == 2 and relay.ws.state is websockets.protocol.State.OPEN:
                                break
                            await asyncio.sleep(0.01)
                        self.assertEqual((relay.connections, delay.call_count), (2, 1))
                        self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [
                            item['proof'] for item in self.items().values()]})
                        provider.retry = 30.0
                        relay.ws.transport.abort()  # no close frame: 1006
                        await asyncio.sleep(1.5)
                        self.assertEqual((relay.connections, delay.call_count), (2, 1))
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())


class ShareTokenTests(ProviderTestCase):
    """ADR 0413: the share token goes to the relay that issued it alone,
    protected, and only when that relay's /health asks for one: from the
    provider and from Share's check alike. Any other relay is untrusted
    (ADR 0018) and must never see it."""
    TOKEN = 'q5Yv3Jx2mWnR8sKdT0bLhPzA7uEgC1oFiN4yVwX6eQ9'
    OTHER = 'Zk8_Ue2-Wq5Lr1Xc9Vb3Nm7Ah0Sd4Fg6Jh2Kl8Pt1Qy'

    def setUp(self):
        super().setUp()
        _, created = self.make_shared()
        self.proof = links.secrets_of('default', created['link'])['proof']

    @staticmethod
    def bind(relay, token=None):
        config_schema.set_value('share.token', f'{relay.relay.host}/{token or ShareTokenTests.TOKEN}')

    @staticmethod
    async def share_host(*relays):
        """What Share says, asking each relay's /health and checking a token
        it would take, as the dashboard does: off the loop the relays run on."""
        def ask():
            with patch.object(links, '_relays', return_value=[relay.relay for relay in relays]):
                return links.share_host('default', fresh=True)
        return await asyncio.to_thread(ask)

    @staticmethod
    async def answering(*relays):
        """The relay a share provider would answer through."""
        def ask():
            with patch.object(links, '_relays', return_value=[relay.relay for relay in relays]):
                return links.share_relay('default', answering=True)
        return await asyncio.to_thread(ask)

    async def refused(self, relay):
        """One provider for the relay, until the relay refuses it and the
        provider takes that in."""
        provider = share_provider.Provider(relay.relay, HOST, {})
        await provider.set_links(self.items())
        task = asyncio.create_task(provider.run())
        await asyncio.wait_for(relay.refused.wait(), 10)
        for _ in range(500):
            if provider.retry == share_provider.RETRY_MAX:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return provider

    def test_an_open_relay_never_sees_the_token(self):
        async def scenario():
            for access in ('open', None):  # None: a relay built before ADR 0413
                forget_relays()
                async with FakeRelay(name='localhost', access=access) as relay:
                    self.bind(relay)  # even one bound to it
                    self.assertEqual(await self.share_host(relay), (HOST, ''))
                    self.assertEqual(await self.answering(relay), (relay.relay, HOST, ''))
                    provider = share_provider.Provider(relay.relay, HOST, {})
                    await provider.set_links(self.items())
                    task = asyncio.create_task(provider.run())
                    await asyncio.wait_for(relay.connected.wait(), 10)
                    self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [self.proof]})
                    self.assertEqual(relay.authorizations, [None, None])  # /health, then the provider
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())

    def test_a_relay_that_did_not_issue_the_token_never_sees_it(self):
        async def scenario():
            # Two relays asking for tokens; the person's is bound to one. The
            # same name on another port is another relay.
            async with FakeRelay(token=self.OTHER, name='localhost') as other, \
                    FakeRelay(token=self.TOKEN, name='localhost') as issuer:
                self.bind(issuer)
                # Share asks both what they serve and checks the token with the issuer alone.
                self.assertEqual(await self.share_host(other, issuer), (HOST, ''))
                self.assertEqual(other.authorizations, [None])
                self.assertEqual(issuer.authorizations, [None, f'Bearer {self.TOKEN}'])
                self.assertEqual(await self.answering(other, issuer), (issuer.relay, HOST, ''))
                self.assertEqual(await self.share_host(other), (None, links.token_missing(other.relay.host)))
                self.assertNotIn(f'Bearer {self.TOKEN}', other.authorizations)
                # A provider for the other relay connects without it, is
                # refused and asks again what the relay serves.
                provider = await self.refused(other)
                self.assertNotIn(f'Bearer {self.TOKEN}', other.authorizations)
                self.assertEqual(other.authorizations[-1], None)
                self.assertEqual(provider.retry, share_provider.RETRY_MAX)
                self.assertIsNone(links._access(other.relay))
                self.assertEqual(other.connections, 0)

        with self.assertLogs(level='DEBUG') as logs:
            self.run_async(scenario())
        self.assertTrue(any('asks for a share token' in line for line in logs.output), logs.output)
        self.assertNotIn(self.TOKEN, '\n'.join(logs.output))

    def test_a_relay_reached_without_tls_off_this_computer_never_sees_it(self):
        async def scenario():
            async with FakeRelay(token=self.TOKEN, name='127.0.0.1') as relay:
                self.bind(relay)  # bound to it, but reached by ws:// and not as localhost
                self.assertEqual(await self.share_host(relay), (None, links.token_unprotected(relay.relay.host)))
                provider = await self.refused(relay)
                self.assertEqual(relay.authorizations, [None, None])  # /health, then the provider
                self.assertEqual(provider.retry, share_provider.RETRY_MAX)

        self.run_async(scenario())

    def test_the_issuing_relay_gets_the_token_and_the_provider_waits_after_a_refusal(self):
        async def scenario():
            async with FakeRelay(token=self.TOKEN, name='localhost') as relay:
                self.bind(relay)
                self.assertEqual(await self.answering(relay), (relay.relay, HOST, ''))  # asks /health, checks nothing
                provider = share_provider.Provider(relay.relay, HOST, {})
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                await asyncio.wait_for(relay.connected.wait(), 10)
                self.assertEqual(relay.authorizations, [None, f'Bearer {self.TOKEN}'])
                self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [self.proof]})
                self.assertIs(links._verdict(relay.relay, self.TOKEN), True)
                # The operator withdraws the token: the connection ends and the next one is refused.
                relay.token = self.OTHER
                await relay.ws.close(1008, "the relay's operator withdrew this share token")
                await asyncio.wait_for(relay.refused.wait(), 10)
                for _ in range(100):
                    if links._verdict(relay.relay, self.TOKEN) is False:
                        break
                    await asyncio.sleep(0.01)
                self.assertIs(links._verdict(relay.relay, self.TOKEN), False)
                self.assertEqual(relay.authorizations[-1], f'Bearer {self.TOKEN}')
                self.assertEqual(provider.retry, share_provider.RETRY_MAX)  # not asked again for a minute
                self.assertEqual(relay.connections, 1)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        # Every logger at DEBUG: websockets would log the request's headers.
        with self.assertLogs(level='DEBUG') as logs:
            self.run_async(scenario())
        self.assertTrue(any('refused this device' in line for line in logs.output), logs.output)
        self.assertNotIn(self.TOKEN, '\n'.join(logs.output))


class WantedTests(ProviderTestCase):
    def setUp(self):
        super().setUp()
        self.relay = sync_ws.Relay('wss', 'relay.example')
        patcher = patch.object(links, 'share_relay', return_value=(self.relay, HOST, ''))
        self.share_relay = patcher.start()
        self.addCleanup(patcher.stop)

    def test_live_links_for_the_relays_host_whose_version_is_held_are_answered(self):
        _, mine = self.make_shared(hours=168)
        _, elsewhere = self.make_shared(host='other.example')
        _, short = self.make_shared(hours=1)
        missing_state, missing = self.make_shared(files={'index.html': '<!DOCTYPE html><p>gone soon</p>'})
        sha = artifacts.version_of(missing_state, None)['files'][0]['sha256']
        store.file_path('default', sha).unlink()
        found = share_provider.wanted(now=short['expires_at'] + 1)
        self.assertEqual(list(found), [(self.relay, HOST)])
        # The link that just expired is still answered, with 410, for a day.
        self.assertEqual(set(found[(self.relay, HOST)]), {mine['link'], short['link']})
        a_day_on = share_provider.wanted(now=short['expires_at'] + links.ENDED_ANSWERED + 2)
        self.assertEqual(set(a_day_on[(self.relay, HOST)]), {mine['link']})
        # The expired link was recorded as ended, by Imprint, and is no longer answered.
        [ended] = [link for state in artifacts.listing() for link in state['links'] if link['link'] == short['link']]
        self.assertEqual((ended['ended']['reason'], ended['ended']['by']['kind']), ('expired', 'system'))
        self.assertNotIn(elsewhere['link'], found[(self.relay, HOST)])
        self.assertNotIn(missing['link'], found[(self.relay, HOST)])

    def test_no_relay_is_asked_while_nothing_is_shared(self):
        artifacts.create(title='Plain', description=DESCRIPTION, actor=AGENT, files={'index.html': '<!DOCTYPE html>'})
        self.assertEqual(share_provider.wanted(), {})
        self.share_relay.assert_not_called()

    def test_a_relay_that_serves_no_links_gets_no_provider(self):
        self.make_shared()
        self.share_relay.return_value = (None, None, 'Your relay does not serve Public links')
        self.assertEqual(share_provider.wanted(), {})

    def test_answers_carry_the_status_a_link_has_now(self):
        state, created = self.make_shared()
        [item] = self.items().values()
        status, plain = share_provider.answer(item)
        self.assertEqual(status, 200)
        self.assertEqual(bundle.unpack(plain)[0]['expires_at'], created['expires_at'])
        self.assertEqual(share_provider.answer(item, now=created['expires_at'] + 1), (410, None))
        self.assertEqual(share_provider.answer({**item, 'link': 'a' * 24}), (404, None))
        self.assertEqual(share_provider.answer({**item, 'artifact': 'A-zzzzz'}), (404, None))
        for file in artifacts.version_of(state, None)['files']:
            store.file_path('default', file['sha256']).unlink()
        self.assertEqual(share_provider.answer(item), (404, None))


class ViewTests(ProviderTestCase):
    def views_by_device(self, link):
        return [(event['data']['device'], event['data']['count']) for event in self.events()
                if event['kind'] == 'share_views' and event['data']['link'] == link]

    def events(self):
        with store.reading('default') as conn:
            return [store._event(row) for row in conn.execute('SELECT * FROM events ORDER BY hlc, id')]

    def test_bundles_served_become_this_devices_running_count(self):
        state, created = self.make_shared()
        self.assertEqual(share_provider.record_views({('default', state['id'], created['link']): 2}), {})
        self.assertEqual(share_provider.record_views({('default', state['id'], created['link']): 3}), {})
        self.assertEqual(self.views_by_device(created['link']), [('device-a', 2), ('device-a', 5)])
        self.assertEqual([e['actor'] for e in self.events() if e['kind'] == 'share_views'], ['system', 'system'])
        self.assertEqual(artifacts.get(state['id'])['links'][0]['views'], 5)

    def test_counts_that_cannot_be_written_wait_and_deleted_ones_are_dropped(self):
        state, created = self.make_shared()
        batch = {('default', state['id'], created['link']): 2, ('default', 'A-zzzzz', 'b' * 24): 1,
                 ('gone', 'A-yyyyy', 'c' * 24): 4}
        with patch.object(links, 'record_views',
                          side_effect=[OSError('busy'), LookupError('no Artifact'), ValueError('Unknown workspace')]):
            unwritten = share_provider.record_views(batch)
        self.assertEqual(unwritten, {('default', state['id'], created['link']): 2})

    def test_a_count_made_while_views_are_written_is_kept(self):
        served = {('default', 'A-aaaaa', 'a' * 24): 2}
        batch = share_provider._take(served)
        served[('default', 'A-aaaaa', 'a' * 24)] = 1  # a provider counted meanwhile
        share_provider._give_back(served, {('default', 'A-aaaaa', 'a' * 24): 2})  # and the write failed
        self.assertEqual((batch, served), ({('default', 'A-aaaaa', 'a' * 24): 2}, {('default', 'A-aaaaa', 'a' * 24): 3}))


class ManageTests(ProviderTestCase):
    def test_a_link_made_while_the_links_are_read_is_read_again_at_once(self):
        reads = []

        def wanted():
            reads.append(len(reads))
            if len(reads) == 1:
                share_provider.wake()  # a link made during this read
            return {}

        async def scenario():
            with patch.object(share_provider, 'wanted', side_effect=wanted):
                manager = asyncio.create_task(share_provider.manage(tick=30))
                for _ in range(100):
                    await asyncio.sleep(0.02)
                    if len(reads) >= 2:
                        break
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)
            self.assertGreaterEqual(len(reads), 2)

        self.run_async(scenario())

    def test_the_server_keeps_a_provider_while_links_remain_and_records_views(self):
        state, created = self.make_shared()

        async def scenario():
            async with FakeRelay() as relay:
                found = {(relay.relay, HOST): self.items()}
                with patch.object(share_provider, 'wanted', side_effect=lambda: found):
                    manager = asyncio.create_task(share_provider.manage(tick=0.05, views_every=0))
                    await asyncio.wait_for(relay.connected.wait(), 10)
                    await relay.frame()
                    head, _, _ = await relay.fetch(created['link'])
                    self.assertEqual(head['status'], 200)
                    for _ in range(100):
                        await asyncio.sleep(0.05)
                        if artifacts.get(state['id'])['links'][0]['views']:
                            break
                    self.assertEqual(artifacts.get(state['id'])['links'][0]['views'], 1)
                    found.clear()  # nothing left to answer for: the connection closes
                    share_provider.wake()
                    await asyncio.wait_for(relay.closed.wait(), 10)
                    manager.cancel()
                    await asyncio.gather(manager, return_exceptions=True)
            self.assertIsNone(share_provider._wake)

        self.run_async(scenario())
