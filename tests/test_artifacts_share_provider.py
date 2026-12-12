"""The share provider (ADR 0412): a device answers for the person's Public
links through a relay, here a fake one that reads frames only when a test
asks, so a test can hold a device back mid-bundle."""

from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import patch

from websockets.asyncio.server import serve

from imprint import artifacts, sync_ws
from imprint.artifacts import bundle, links, share_provider, store

from test_artifacts import AGENT, DESCRIPTION, ArtifactsTestCase

HOST = 'share.example'


class FakeRelay:
    """Accepts share connections on /_share and keeps the latest; reads
    nothing until asked."""

    def __init__(self):
        self.ws = None
        self.connections = 0
        self.connected = asyncio.Event()
        self.closed = asyncio.Event()
        self.origins = []
        self.req = 0

    async def __aenter__(self):
        async def handler(ws):
            self.origins.append(ws.request.headers.get('Origin'))
            assert ws.request.path == '/_share', ws.request.path
            self.ws, self.connections = ws, self.connections + 1
            self.closed.clear()
            self.connected.set()
            await ws.wait_closed()
            self.closed.set()
        self.server = await serve(handler, '127.0.0.1', 0, max_queue=1, max_size=None, compression=None)
        self.relay = sync_ws.Relay('ws', f'127.0.0.1:{self.server.sockets[0].getsockname()[1]}')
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
        links._hosts.clear()
        self.addCleanup(links._hosts.clear)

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
        state = artifacts.create(title='Data', description=DESCRIPTION, actor=AGENT, roots=[str(folder)],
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
                with patch.object(share_provider, 'RETRY_MAX', 0.1):
                    task = asyncio.create_task(provider.run())
                    await asyncio.wait_for(relay.connected.wait(), 10)
                    self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [proof]})
                    relay.connected.clear()
                    await relay.ws.close()
                    await asyncio.wait_for(relay.connected.wait(), 10)
                    self.assertEqual(await relay.frame(), {'type': 'announce', 'proofs': [proof]})
                    self.assertEqual(relay.connections, 2)
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())


class WantedTests(ProviderTestCase):
    def setUp(self):
        super().setUp()
        self.relay = sync_ws.Relay('wss', 'relay.example')
        patcher = patch.object(links, 'share_relay', return_value=(self.relay, HOST, ''))
        self.share_relay = patcher.start()
        self.addCleanup(patcher.stop)

    def test_live_links_for_the_relays_host_whose_version_is_held_are_answered(self):
        _, mine = self.make_shared()
        _, elsewhere = self.make_shared(host='other.example')
        _, short = self.make_shared(hours=1)
        missing_state, missing = self.make_shared(files={'index.html': '<!DOCTYPE html><p>gone soon</p>'})
        sha = artifacts.version_of(missing_state, None)['files'][0]['sha256']
        store.file_path('default', sha).unlink()
        found = share_provider.wanted(now=short['expires_at'] + 1)
        self.assertEqual(list(found), [(self.relay, HOST)])
        self.assertEqual(set(found[(self.relay, HOST)]), {mine['link']})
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
        served = {('default', state['id'], created['link']): 2}
        share_provider.record_views(served)
        self.assertEqual(served, {})
        served[('default', state['id'], created['link'])] = 3
        share_provider.record_views(served)
        self.assertEqual(self.views_by_device(created['link']), [('device-a', 2), ('device-a', 5)])
        self.assertEqual([e['actor'] for e in self.events() if e['kind'] == 'share_views'], ['system', 'system'])
        self.assertEqual(artifacts.get(state['id'])['links'][0]['views'], 5)

    def test_counts_that_cannot_be_written_wait_and_a_deleted_artifacts_are_dropped(self):
        state, created = self.make_shared()
        served = {('default', state['id'], created['link']): 2, ('default', 'A-zzzzz', 'b' * 24): 1}
        with patch.object(links, 'record_views', side_effect=[OSError('busy'), LookupError('gone')]):
            share_provider.record_views(served)
        self.assertEqual(served, {('default', state['id'], created['link']): 2})


class ManageTests(ProviderTestCase):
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
