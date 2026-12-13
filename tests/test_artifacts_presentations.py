"""Presentations on the person's device (ADR 0418): the seal against the
shared vectors, the device's state machine against a fake relay, and the
dashboard's local API with its person-only guard."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from imprint.artifacts import bundle, demos, links, present_seal as P, presentations, share_provider
from imprint.tasks.actors import USER

from dashboard_client import dashboard_client
from test_artifacts import ArtifactsTestCase
from test_artifacts_share_provider import HOST, FakeRelay, ProviderTestCase

VECTORS = Path(__file__).resolve().parents[1] / 'cmd' / 'share' / 'testdata' / 'channel-seal-vectors.json'


def without_times(batch: dict) -> dict:
    """A batch with the device's presence events' ``t`` left out."""
    return {'events': [{key: value for key, value in event.items() if key != 't'}
                       if event.get('k') in ('presence', 'pointers') else event for event in batch['events']]}


class SealVectorTests(unittest.TestCase):
    def setUp(self):
        self.vectors = json.loads(VECTORS.read_text())
        self.link_key = bundle.unb64(self.vectors['link_key'])
        self.link = self.vectors['link_id']

    def test_the_channel_keys_follow_the_vectors(self):
        present = self.vectors['present']
        self.assertEqual(present['info'], P.PRESENT_INFO.decode())
        self.assertEqual(bundle.b64(P.present_key(self.link_key)), present['key'])
        comment = self.vectors['comment']
        self.assertEqual(bundle.b64(P.channel_key(self.link_key, comment['info'].encode())), comment['key'])
        with self.assertRaises(ValueError):
            P.channel_key(self.link_key[:31], P.PRESENT_INFO)

    def test_every_vector_opens(self):
        present = self.vectors['present']
        key, session = bundle.unb64(present['key']), bundle.unb64(present['session'])
        counter = present['first_counter']
        for frame in present['frames']:
            with self.subTest(key=frame['key']):
                got_session, first, batch = P.open_batch(key, self.link, frame['pieces'])
                self.assertEqual((got_session, first, batch), (session, counter, frame['batch']))
                self.assertEqual(P.inflate(bundle.unb64(frame['deflated'])), frame['batch'])
                counter += len(frame['pieces'])

    def test_each_frame_seals_to_exactly_its_pieces(self):
        present = self.vectors['present']
        key, session = bundle.unb64(present['key']), bundle.unb64(present['session'])
        counter = present['first_counter']
        for frame in present['frames']:
            with self.subTest(key=frame['key']):
                deflated = bundle.unb64(frame['deflated'])
                # The vectors cut a batch into pieces of the first one's size.
                piece = len(bundle.unb64(frame['pieces'][0])) - P.NONCE - P.TAG
                self.assertEqual(P.seal_pieces(key, self.link, session, counter, deflated, piece), frame['pieces'])
                # The device's own deflate makes the vector's bytes.
                self.assertEqual(P.deflate(frame['batch']), deflated)
                counter += len(frame['pieces'])
        # A Sealer from the same session and counter seals the same.
        sealer = P.Sealer(self.link_key, self.link, session, piece=48)
        self.assertEqual(sealer.seal(present['frames'][0]['batch']), present['frames'][0]['pieces'])
        self.assertEqual(sealer.counter, 4)

    def test_a_piece_opens_only_for_its_link_and_key(self):
        sealer = P.Sealer(self.link_key, self.link)
        sealed = sealer.seal({'events': [{'k': 'where', 'heading': 'Plans', 't': 1}]})
        key = P.present_key(self.link_key)
        with self.assertRaises(P.SealError):
            P.open_batch(key, 'b' * 24, sealed)
        with self.assertRaises(P.SealError):
            P.open_batch(P.channel_key(self.link_key, b'imprint-comment-v1'), self.link, sealed)
        tampered = bytearray(bundle.unb64(sealed[0]))
        tampered[-1] ^= 1
        with self.assertRaises(P.SealError):
            P.open_piece(key, self.link, bytes(tampered))

    def test_nonces_never_repeat_within_or_across_presentations(self):
        random_text = base64.b64encode(os.urandom(700 * 1024)).decode()
        first = P.Sealer(self.link_key, self.link)
        nonces = []
        for batch in ({'events': [{'k': 'rr', 'e': random_text}]}, {'events': []}, {'events': [{'k': 'chapter'}]}):
            nonces += [bundle.unb64(piece)[:P.NONCE] for piece in first.seal(batch)]
        self.assertGreater(len(nonces), 3)  # the large batch took several pieces
        self.assertEqual([int.from_bytes(n[8:], 'big') for n in nonces], list(range(len(nonces))))
        second = P.Sealer(self.link_key, self.link)
        self.assertNotEqual(first.session, second.session)
        nonces += [bundle.unb64(piece)[:P.NONCE] for piece in second.seal({'events': []})]
        self.assertEqual(len(set(nonces)), len(nonces))
        with self.assertRaises(ValueError):
            P.seal_pieces(P.present_key(self.link_key), self.link, first.session, P.PIECES - 1, b'ab', 1)

    def test_a_large_batch_is_cut_into_pieces_of_512_kib(self):
        events = [{'k': 'rr', 'e': base64.b64encode(os.urandom(1024 * 1024)).decode()}]
        sealer = P.Sealer(self.link_key, self.link)
        pieces = sealer.seal({'events': events})
        sizes = [len(bundle.unb64(piece)) - P.NONCE - P.TAG for piece in pieces]
        self.assertEqual(sizes[:-1], [P.PIECE] * (len(sizes) - 1))
        self.assertLessEqual(sizes[-1], P.PIECE)
        self.assertTrue(all(len(piece) <= 1 << 20 for piece in pieces))  # within the relay's limit
        self.assertEqual(P.open_batch(P.present_key(self.link_key), self.link, pieces)[2], {'events': events})


class PresentationTestCase(ProviderTestCase):
    """A device sharing one link through a fake relay, with its provider
    registered as the share provider's loop keeps it."""

    def present_setup(self):
        self.state, self.created = self.make_shared()
        self.secrets = links.secrets_of('default', self.created['link'])
        self.link = self.created['link']
        self.key = P.present_key(bundle.unb64(self.secrets['key']))
        self.addCleanup(presentations._presentations.clear)
        self.addCleanup(share_provider._providers.clear)

    async def connect(self, relay):
        provider = share_provider.Provider(relay.relay, HOST, {})
        await provider.set_links(self.items())
        task = asyncio.create_task(provider.run())
        share_provider._providers[(relay.relay, HOST)] = (provider, task)
        await asyncio.wait_for(relay.connected.wait(), 10)
        self.assertEqual((await relay.frame())['type'], 'announce')
        return provider, task

    async def stop_provider(self, task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def pieces(self, relay, count=None):
        """The frames of the next batch, up to its last piece."""
        frames = []
        while True:
            frame = await relay.frame()
            self.assertEqual(frame['type'], 'frame', frame)
            self.assertEqual(frame['link'], self.link)
            frames.append(frame)
            if not frame['more']:
                return frames


class PresentationTests(PresentationTestCase):
    def setUp(self):
        super().setUp()
        self.present_setup()

    def test_a_presentation_carries_sealed_batches_and_the_relays_answers(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                session = await presentations.start(self.state['id'], self.link)
                self.assertEqual(await relay.frame(), {'type': 'present', 'link': self.link})
                _, queue = presentations.listen(self.state['id'], self.link)

                # The person's place and pointer (ADR 0426) are sealed as posted, as every kind is.
                spot = {'type': 'element', 'path': 'h1:nth-of-type(1)', 'x': 0.5, 'y': 0.1}
                key_batch = [{'k': 'meta', 'name': 'Alex', 'version': self.created['version'],
                              'base': 'https://version.imprint.invalid/', 'page': 'index.html'},
                             {'k': 'rr', 'e': {'type': 4, 'data': {}, 'timestamp': 1}},
                             {'k': 'place', 'page': 'index.html', 'spot': spot, 't': 2},
                             {'k': 'pointer', 'at': {'page': 'index.html', 'spot': spot}, 't': 3}]
                await presentations.post(self.state['id'], self.link, True, key_batch)
                frames = await self.pieces(relay)
                self.assertEqual([(f['key'], f['more']) for f in frames], [(True, False)])
                got_session, counter, batch = P.open_batch(self.key, self.link, [f['data'] for f in frames])
                self.assertEqual((got_session.hex(), counter), (session, 0))
                # A key batch carries the roster and pointers after the
                # dashboard's events (ADR 0425): nobody is present yet.
                self.assertEqual(without_times(batch), {'events': key_batch + [
                    {'k': 'presence', 'visitors': []}, {'k': 'pointers', 'p': []}]})

                # An empty batch only keeps it alive: nothing goes to the relay.
                await presentations.post(self.state['id'], self.link, False, [])
                # A large one goes in pieces; only the first is marked key.
                large = [{'k': 'rr', 'e': base64.b64encode(os.urandom(800 * 1024)).decode()}]
                await presentations.post(self.state['id'], self.link, True, large)
                frames = await self.pieces(relay)
                self.assertEqual([(f['key'], f['more']) for f in frames], [(True, True), (False, False)])
                _, counter, batch = P.open_batch(self.key, self.link, [f['data'] for f in frames])
                self.assertEqual((counter, batch['events'][:-2]), (1, large))
                await presentations.post(self.state['id'], self.link, False, [{'k': 'chapter', 'title': 'Pricing'}])
                _, counter, _ = P.open_batch(self.key, self.link, [f['data'] for f in await self.pieces(relay)])
                self.assertEqual(counter, 3)

                # The relay's answers become the dashboard's events.
                await relay.ws.send(json.dumps({'type': 'visitors', 'link': self.link, 'count': 2}))
                await relay.ws.send(json.dumps({'type': 'snapshot', 'link': self.link}))
                await relay.ws.send(json.dumps({'type': 'snapshot', 'link': 'b' * 24}))  # another link's
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'visitors', 'count': 2})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'snapshot'})
                presentations.visitor_commented(self.link, 'C-abcde')
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'comment', 'id': 'C-abcde'})
                # A listener that comes later starts from the count.
                _, later = presentations.listen(self.state['id'], self.link)
                self.assertEqual(later.get_nowait(), {'type': 'visitors', 'count': 2})

                presentations.stop(self.state['id'], self.link)
                self.assertEqual(await relay.frame(), {'type': 'stop', 'link': self.link, 'reason': 'stopped'})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'stopped'})
                self.assertIsNone(await asyncio.wait_for(queue.get(), 10))
                with self.assertRaises(presentations.Refused):
                    await presentations.post(self.state['id'], self.link, False, [])
                with self.assertRaises(presentations.Refused):
                    presentations.listen(self.state['id'], self.link)
                presentations.stop(self.state['id'], self.link)  # stopping again changes nothing
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_demos_link_is_not_presented(self):
        # A Demo replays a Presentation (ADR 0419); presented, its player would
        # lose the origin it reaches the replay with.
        from test_artifacts_demos import recording
        demo = demos.save(self.state['id'], recording(self.state['latest']), actor=USER)['state']
        shared = links.create(demo['id'], None, 24, host=HOST)['link']

        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                with self.assertRaisesRegex(presentations.Refused, 'is not presented'):
                    await presentations.start(demo['id'], shared)
                self.assertNotIn(shared, presentations._presentations)
                await presentations.start(self.state['id'], self.link)  # the page it replays still is
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_link_nobody_announced_or_that_ended_is_not_presented(self):
        async def scenario():
            with self.assertRaises(presentations.Refused):
                await presentations.start(self.state['id'], self.link)  # no provider at all
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                with self.assertRaises(LookupError):
                    await presentations.start('A-zzzzz', self.link)
                with self.assertRaises(presentations.Refused):
                    await presentations.start(self.state['id'], 'a' * 24)
                # Revoked here, before the provider withdrew it.
                await asyncio.to_thread(links.revoke, self.state['id'], self.link)
                with self.assertRaises(presentations.Refused):
                    await presentations.start(self.state['id'], self.link)
                await self.stop_provider(task)

        self.run_async(scenario())

    async def gone(self, relay, presentation) -> float:
        """When the Presentation ended for want of its dashboard, which the
        relay hears as a stop."""
        while not presentation.ended:
            await asyncio.sleep(0.01)
        at = time.monotonic()
        self.assertEqual(presentation.ended, 'presenter-gone')
        self.assertEqual(await relay.frame(), {'type': 'stop', 'link': self.link, 'reason': 'presenter-gone'})
        return at

    def test_a_presentation_ends_30_seconds_after_the_dashboards_last_post(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                with patch.object(presentations, 'IDLE', 0.4):
                    await presentations.start(self.state['id'], self.link)
                    await relay.frame()  # present
                    presentation = presentations._presentations[self.link]
                    for _ in range(3):  # posts, empty ones too, keep it alive
                        await asyncio.sleep(0.2)
                        await presentations.post(self.state['id'], self.link, False, [])
                    self.assertIsNone(presentation.ended)
                    posted = time.monotonic()
                    self.assertGreaterEqual(await self.gone(relay, presentation) - posted, 0.35)
                    self.assertIsNone(presentations._presentations.get(self.link))
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_an_open_event_stream_keeps_a_presentation_without_posts(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                with patch.object(presentations, 'IDLE', 0.4):
                    await presentations.start(self.state['id'], self.link)
                    await relay.frame()  # present
                    # The dashboard's tab is hidden: its timers slow and it
                    # posts nothing, but its event stream stays open.
                    presentation, first = presentations.listen(self.state['id'], self.link)
                    _, second = presentations.listen(self.state['id'], self.link)
                    await asyncio.sleep(1.2)  # three times IDLE
                    self.assertIsNone(presentation.ended)
                    presentations.unlisten(presentation, first)
                    await asyncio.sleep(0.6)  # one stream is still open
                    self.assertIsNone(presentation.ended)
                    # The tab closed: its last stream with it.
                    presentations.unlisten(presentation, second)
                    closed = time.monotonic()
                    self.assertGreaterEqual(await self.gone(relay, presentation) - closed, 0.35)
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_post_after_the_last_stream_closes_starts_the_countdown_again(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                with patch.object(presentations, 'IDLE', 0.4):
                    await presentations.start(self.state['id'], self.link)
                    await relay.frame()  # present
                    presentation, queue = presentations.listen(self.state['id'], self.link)
                    await asyncio.sleep(0.6)
                    presentations.unlisten(presentation, queue)
                    await asyncio.sleep(0.25)
                    await presentations.post(self.state['id'], self.link, False, [])
                    posted = time.monotonic()
                    await asyncio.sleep(0.25)  # past IDLE since the stream closed
                    self.assertIsNone(presentation.ended)
                    self.assertGreaterEqual(await self.gone(relay, presentation) - posted, 0.35)
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_presentation_ends_when_its_link_is_revoked(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                await asyncio.to_thread(links.revoke, self.state['id'], self.link)
                # The provider reads its links again: the revoked one stays
                # announced for its 410, and the relay is told it ended.
                await provider.set_links(self.items())
                self.assertIn(self.link, provider.links)
                self.assertEqual(await relay.frame(), {'type': 'stop', 'link': self.link, 'reason': 'link-ended'})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'link-ended'})
                with self.assertRaises(presentations.Refused):
                    await presentations.post(self.state['id'], self.link, True, [{'k': 'chapter'}])
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_presentation_ends_when_its_link_is_withdrawn(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                # This device answers for it no more (it lost the Version):
                # the relay ends the Presentation at the withdraw, no stop.
                await provider.set_links({})
                self.assertEqual(await relay.frame(), {'type': 'withdraw', 'proofs': [self.secrets['proof']]})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'link-ended'})
                with self.assertRaises(presentations.Refused):
                    await presentations.post(self.state['id'], self.link, True, [{'k': 'chapter'}])
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_presentation_ends_at_its_links_expiry(self):
        self.state, self.created = self.make_shared(hours=1.5 / 3600)
        self.link = self.created['link']

        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                self.assertEqual(await relay.frame(), {'type': 'stop', 'link': self.link, 'reason': 'link-ended'})
                self.assertGreaterEqual(time.time(), self.created['expires_at'])
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'link-ended'})
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_takedown_the_relay_reports_ends_it(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                await relay.ws.send(json.dumps({'type': 'ended', 'link': self.link, 'reason': 'link-ended'}))
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'link-ended'})
                self.assertEqual(await relay.frame(), {'type': 'stop', 'link': self.link, 'reason': 'link-ended'})
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_new_presentation_of_the_link_replaces_the_old(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                first = await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                second = await presentations.start(self.state['id'], self.link)
                self.assertNotEqual(first, second)
                # The relay hears a present again, no stop: its visitors follow
                # from the new session's first key batch.
                self.assertEqual(await relay.frame(), {'type': 'present', 'link': self.link})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'end', 'reason': 'stopped'})
                await presentations.post(self.state['id'], self.link, True, [{'k': 'meta'}])
                session, counter, _ = P.open_batch(self.key, self.link, [f['data'] for f in await self.pieces(relay)])
                self.assertEqual((session.hex(), counter), (second, 0))
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_a_new_connection_presents_again_and_asks_for_a_key_batch(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                _, queue = presentations.listen(self.state['id'], self.link)
                relay.connected.clear()
                await relay.ws.close(1012, 'service restart')
                with patch.object(share_provider.sync_ws, 'restart_delay', return_value=0.05):
                    await asyncio.wait_for(relay.connected.wait(), 10)
                self.assertEqual((await relay.frame())['type'], 'announce')
                self.assertEqual(await relay.frame(), {'type': 'present', 'link': self.link})
                self.assertEqual(await asyncio.wait_for(queue.get(), 10), {'type': 'snapshot'})
                await presentations.post(self.state['id'], self.link, True, [{'k': 'meta'}])
                _, counter, _ = P.open_batch(self.key, self.link, [f['data'] for f in await self.pieces(relay)])
                self.assertEqual(counter, 0)
                await self.stop_provider(task)

        self.run_async(scenario())


class ApiTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        self.anyone = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.base = f'/api/artifacts/A-abcde/links/{"a" * 24}/present'

    def test_every_route_is_the_persons(self):
        from imprint import dashboard_auth
        with patch.object(presentations, 'start', AsyncMock(return_value='00' * 8)) as start, \
                patch.object(presentations, 'post', AsyncMock()) as post, \
                patch.object(presentations, 'stop') as stop:
            for path in (self.base, self.base + '/frames', self.base + '/stop'):
                with self.subTest(path=path):
                    self.assertTrue(dashboard_auth.person_action('POST', path))
                    self.assertEqual(self.anyone.post(path, json={'key': True, 'events': []}).status_code, 403)
            refused = self.anyone.get(self.base + '/events')
            self.assertEqual(refused.status_code, 403)
            wrong = self.anyone.get(self.base + '/events', headers={dashboard_auth.HEADER: 'not the secret'})
            self.assertEqual(wrong.status_code, 403)
            start.assert_not_called()
            post.assert_not_called()
            stop.assert_not_called()

    def test_the_routes_take_and_answer_as_the_contract_says(self):
        with patch.object(presentations, 'start', AsyncMock(return_value='0123456789abcdef')) as start, \
                patch.object(presentations, 'post', AsyncMock()) as post, \
                patch.object(presentations, 'stop') as stop:
            answer = self.client.post(self.base)
            self.assertEqual((answer.status_code, answer.json()), (200, {'presentation': '0123456789abcdef'}))
            start.assert_awaited_with('A-abcde', 'a' * 24)
            answer = self.client.post(self.base + '/frames', json={'key': True, 'events': [{'k': 'meta'}]})
            self.assertEqual(answer.status_code, 204)
            post.assert_awaited_with('A-abcde', 'a' * 24, True, [{'k': 'meta'}])
            for body in ({'key': 'yes', 'events': []}, {'events': {}}, [1], 'text'):
                with self.subTest(body=body):
                    self.assertEqual(self.client.post(self.base + '/frames', json=body).status_code, 400)
            self.assertEqual(self.client.post(self.base + '/stop').status_code, 204)
            stop.assert_called_with('A-abcde', 'a' * 24)
        with patch.object(presentations, 'start', AsyncMock(side_effect=presentations.Refused('not live'))), \
                patch.object(presentations, 'post', AsyncMock(side_effect=presentations.Refused('not presented'))):
            self.assertEqual(self.client.post(self.base).status_code, 409)
            self.assertEqual(self.client.post(self.base + '/frames', json={'events': []}).status_code, 409)
        # Without a running share provider nothing is presented.
        self.assertEqual(self.client.post(self.base).status_code, 409)
        self.assertEqual(self.client.get(self.base + '/events').status_code, 409)

    def test_the_events_stream_is_server_sent_events_until_the_end(self):
        queue = asyncio.Queue()
        for event in ({'type': 'visitors', 'count': 3}, {'type': 'snapshot'}, {'type': 'comment', 'id': 'C-abcde'},
                      {'type': 'end', 'reason': 'stopped'}, None):
            queue.put_nowait(event)
        unlistened = []
        with patch.object(presentations, 'listen', return_value=('presentation', queue)), \
                patch.object(presentations, 'unlisten', side_effect=lambda *args: unlistened.append(args)):
            with self.client.stream('GET', self.base + '/events') as response:
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
                text = ''.join(response.iter_text())
        data = [json.loads(line[6:]) for line in text.splitlines() if line.startswith('data: ')]
        self.assertEqual(data, [{'type': 'visitors', 'count': 3}, {'type': 'snapshot'},
                                {'type': 'comment', 'id': 'C-abcde'}, {'type': 'end', 'reason': 'stopped'}])
        self.assertEqual(unlistened, [('presentation', queue)])

    def test_a_closed_tab_closes_its_events_stream_at_once(self):
        # The Presentation outlives its posts while a stream is open, so a
        # tab that closes must close the stream through the server and its
        # middleware at once, not at the next keepalive.
        import uvicorn
        from imprint import dashboard_auth
        listening = socket.create_server(('127.0.0.1', 0))
        port = listening.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(self.app, lifespan='off', log_level='warning'))
        closed = threading.Event()
        with patch.object(presentations, 'listen', side_effect=lambda *args: ('presentation', asyncio.Queue())), \
                patch.object(presentations, 'unlisten', side_effect=lambda *args: closed.set()):
            running = threading.Thread(target=server.run, kwargs={'sockets': [listening]}, daemon=True)
            running.start()
            self.addCleanup(running.join, 10)
            self.addCleanup(setattr, server, 'should_exit', True)
            tab = socket.create_connection(('127.0.0.1', port), timeout=10)
            tab.sendall((f'GET {self.base}/events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                         f'{dashboard_auth.HEADER}: {self.app.state.dashboard_secret}\r\n\r\n').encode())
            self.assertTrue(tab.recv(4096).startswith(b'HTTP/1.1 200'))
            self.assertFalse(closed.wait(0.3))
            tab.close()
            self.assertTrue(closed.wait(5), 'the stream outlived the tab')


if __name__ == '__main__':
    unittest.main()


class VisitorCommentTests(unittest.TestCase):
    """A visitor's Comment stored through a presented link reaches the
    presenter's dashboard at once (ADRs 0417 and 0418)."""

    def test_a_stored_visitor_comment_tells_the_presented_links_dashboard(self):
        from imprint.artifacts import visitor_comments

        class Shown:
            def __init__(self):
                self.events = []

            def emit(self, event):
                self.events.append(event)

        shown, elsewhere = Shown(), Shown()
        loop = asyncio.new_event_loop()
        try:
            with patch.object(presentations, '_loop', loop), \
                    patch.dict(presentations._presentations, {'presented': shown, 'other': elsewhere}):
                visitor_comments._tell_stored('presented', 'C-abc')  # as the worker thread does once it is kept
                loop.run_until_complete(asyncio.sleep(0))
                loop.run_until_complete(asyncio.sleep(0))
        finally:
            loop.close()
        self.assertEqual(shown.events, [{'type': 'comment', 'id': 'C-abc'}])
        self.assertEqual(elsewhere.events, [])
