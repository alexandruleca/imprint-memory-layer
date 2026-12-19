"""Paired sync through a real untrusted relay, with isolated device profiles."""
import asyncio
import contextlib
import contextvars
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from websockets.asyncio.server import serve

from imprint import cli_sync, config, satellite, sync_delta, sync_pairs, sync_ws
from imprint.sync_pair_lock import owner
from test_sync_live import Relay, EXPORT, STATS
from emulation import slack, until
from dashboard_client import person_headers



def _trust_as_earlier_releases_did(peer):
    """The trust list an earlier release kept: removing the pairing still clears it."""
    path = config.get_data_dir() / 'trusted_devices.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{'Fingerprint': peer['fingerprint'], 'Hostname': peer.get('hostname', ''), 'Added': 1}]))

class ReconnectingRelay(Relay):
    async def handler(self, ws):
        room = ws.request.path.lstrip('/').partition('?')[0]
        try:
            await super().handler(ws)
        finally:
            peers = self.rooms.get(room, {})
            if ws in peers.values():
                self.rooms.pop(room, None)


class PairedSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.side = contextvars.ContextVar('device', default='a')
        self.dirs = {side: Path(self.temp.name) / side for side in ('a', 'b')}
        self.identities = {side: {'fingerprint': side * 8, 'hostname': 'device-' + side,
                                  'user': side, 'os': 'linux'} for side in ('a', 'b')}
        self.imports = []
        self.export = Mock(return_value=EXPORT)
        # Each device holds a memory the other lacks, so both directions move data.
        self.sent = []  # (device, keys it was asked to send)
        self.manifests = {side: {'memories': {side * 16: 0.0}, 'facts': {}, 'sources': {}} for side in ('a', 'b')}

        def importer(path, workspace, on_progress=None, datasets=None):
            self.imports.append((self.side.get(), workspace, Path(path).read_text()))
            return STATS

        patches = [patch.object(config, 'get_data_dir', side_effect=lambda: self.dirs[self.side.get()]),
                   patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''}),
                   patch.object(sync_ws, 'get_device_identity', side_effect=lambda: self.identities[self.side.get()]),
                   patch.object(sync_ws, 'export_lines', self.export),
                   patch.object(sync_ws, 'process_import_buffer', side_effect=importer),
                   patch.object(sync_delta, 'manifest', side_effect=lambda ws: self.manifests[self.side.get()]),
                   patch.object(sync_delta, 'export_chunks', side_effect=self.chunks)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        for side in ('a', 'b'):
            token = self.side.set(side)
            config.register_workspace('from-' + side)
            self.side.reset(token)

    def chunks(self, workspace, keys, count=1, stop=None, *, peer_identity=None):
        self.sent.append((self.side.get(), {dataset: k for dataset, k in keys.items() if k}))
        return iter([EXPORT] * count if any(keys.values()) else [])

    async def at(self, side, fn):
        token = self.side.set(side)
        try:
            return await fn()
        finally:
            self.side.reset(token)

    async def initial(self, endpoint, *, remember_a=True, remember_b=True, direction='both', send='accept',
                      errors_ok=False):
        ready = asyncio.get_running_loop().create_future()
        provider_events, consumer_events = [], []

        async def provider():
            room = None
            async for event in sync_ws.serve_session('from-a', relay=endpoint, remember=remember_a):
                provider_events.append(event)
                if event['type'] == 'room':
                    room = event
                elif event.get('status') == 'waiting':
                    ready.set_result(room)
                elif event['type'] == 'approval_required':
                    sync_ws.submit_approval(room['session_id'], 'accept')

        task = asyncio.create_task(self.at('a', provider))
        room = await asyncio.wait_for(ready, slack(10))

        async def consumer():
            session_id = None
            async for event in sync_ws.receive_session(endpoint, room['room_id'], room['pin'], 'from-b',
                                                       sync_ws.SyncPolicy.parse(direction), remember=remember_b):
                consumer_events.append(event)
                if event['type'] == 'session':
                    session_id = event['session_id']
                elif event['type'] == 'confirm_push':
                    sync_ws.submit_approval(session_id, send)

        await asyncio.wait_for(self.at('b', consumer), slack(10))
        await asyncio.wait_for(task, slack(10))
        if not errors_ok:
            self.assertFalse([e for e in provider_events + consumer_events if e['type'] == 'error'],
                             provider_events + consumer_events)
        return provider_events, consumer_events

    async def repeat(self, timeout=10, pair_id=None):
        async def attempt():
            await sync_pairs._attempt(sync_pairs.get(pair_id) if pair_id else sync_pairs.pairs()[0])
        a = asyncio.create_task(self.at('a', attempt))
        await asyncio.sleep(slack(.02))
        b = asyncio.create_task(self.at('b', attempt))
        async with asyncio.timeout(slack(timeout)):  # not wait_for, which short_waits shortens
            await asyncio.gather(a, b)

    def scenario(self, fn):
        async def run():
            relay = ReconnectingRelay()
            async with serve(relay.handler, '127.0.0.1', 0) as server:
                endpoint = sync_ws.Relay('ws', f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
                await fn(endpoint, relay)
        asyncio.run(run())

    def test_both_directions_use_the_current_greeting_for_full_and_delta_export(self):
        async def scenario(endpoint, relay):
            self.identities['a']['embedding_identity'] = 'a' * 64
            self.identities['b']['embedding_identity'] = 'b' * 64
            await self.initial(endpoint)
            self.assertEqual(sync_pairs.pairs()[0]['peer']['embedding_identity'], 'b' * 64)
            self.assertEqual([(c.args[0], c.kwargs['peer_identity']) for c in self.export.call_args_list],
                             [('from-a', 'b' * 64), ('from-b', 'a' * 64)])
            # One device changed its profile, the other now runs an older release.
            self.identities['a']['embedding_identity'] = 'c' * 64
            del self.identities['b']['embedding_identity']
            await self.repeat()
            calls = sync_delta.export_chunks.call_args_list
            self.assertEqual([(c.args[0], c.kwargs['peer_identity']) for c in calls],
                             [('from-a', None), ('from-b', 'c' * 64)])
        self.scenario(scenario)

    def satellite_side(self, side):
        """Device ``side`` as a satellite (ADR 0509), for the rest of the test."""
        item = patch.object(satellite, 'enabled', side_effect=lambda: self.side.get() == side)
        item.start()
        self.addCleanup(item.stop)

    def paired_on_both(self):
        found = {}
        for side in ('a', 'b'):
            token = self.side.set(side)
            found[side] = len(sync_pairs.pairs())
            self.side.reset(token)
        return found

    def test_a_satellite_that_pairs_ends_the_session_there_and_no_workspace_moves(self):
        self.satellite_side('b')

        async def scenario(endpoint, relay):
            provider, consumer = await self.initial(endpoint)
            self.assertIn('paired', [e['type'] for e in consumer])
            self.assertEqual(consumer[-1]['type'], 'done')
            statuses = [e.get('status') for e in provider + consumer]
            self.assertNotIn('pulling', statuses)
            self.assertNotIn('pushing', statuses)
            self.export.assert_not_called()  # neither whole workspace was read ...
            self.assertEqual(self.imports, [])  # ... nor stored
            self.assertEqual(self.paired_on_both(), {'a': 1, 'b': 1})
        self.scenario(scenario)

    def test_a_desktop_that_pairs_with_a_satellite_showing_the_code_ends_the_session_there(self):
        self.satellite_side('a')

        async def scenario(endpoint, relay):
            provider, consumer = await self.initial(endpoint)
            self.assertEqual(consumer[-1]['type'], 'done')
            self.assertNotIn('pulling', [e.get('status') for e in consumer])
            self.export.assert_not_called()
            self.assertEqual(self.imports, [])
            self.assertEqual(self.paired_on_both(), {'a': 1, 'b': 1})
        self.scenario(scenario)

    def test_a_satellite_refuses_the_whole_workspace_an_older_desktop_asks_for(self):
        self.satellite_side('a')

        async def scenario(endpoint, relay):
            # A desktop release from before satellites reads no satellite flag.
            with patch.object(sync_ws, '_satellite_session', return_value=False):
                provider, consumer = await self.initial(endpoint, remember_a=False, remember_b=False,
                                                        direction='receive', errors_ok=True)
            self.assertEqual([e['type'] for e in provider if e['type'] == 'error'], ['error'])
            told = [e['message'] for e in consumer if e['type'] == 'error']
            self.assertEqual(len(told), 1, consumer)
            self.assertIn(sync_ws.SATELLITE_ONLY_PAIRED, told[0])  # the desktop is told why
            self.export.assert_not_called()
            self.assertEqual(self.imports, [])
        self.scenario(scenario)

    def test_a_satellite_without_a_pairing_takes_no_one_time_sync(self):
        self.satellite_side('b')

        async def scenario(endpoint, relay):
            provider, consumer = await self.initial(endpoint, remember_a=False, remember_b=False,
                                                    direction='receive', errors_ok=True)
            self.assertEqual([e['message'] for e in provider + consumer if e['type'] == 'error'],
                             [sync_ws.SATELLITE_ONLY_PAIRED])
            self.export.assert_not_called()
            self.assertEqual(self.imports, [])
        self.scenario(scenario)

    def test_mutual_opt_in_and_reconnect_without_approval_or_llm(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            self.assertEqual(pair['workspace'], 'from-a')
            self.assertEqual(pair['remote_workspace'], 'from-b')
            self.assertNotIn('secret', sync_pairs.pairs(public=True)[0])
            self.assertNotIn('room', sync_pairs.pairs(public=True)[0])
            self.imports.clear()
            began = time.time()
            await self.repeat()
            self.assertEqual([(s, w) for s, w, _ in self.imports], [('b', 'from-b'), ('a', 'from-a')])
            self.assertIsNotNone(sync_pairs.pairs()[0]['last_sync'])
            # Only completed outbound Board reconciliation confirms delivery (ADR 0224).
            self.assertGreaterEqual(sync_pairs.pairs()[0]['last_exchange_began'], began)
            delivered = sync_pairs.pairs()[0]['last_board_exchange_began']
            self.assertGreaterEqual(delivered, began)
            self.imports.clear()
            began = time.time()
            await self.repeat()  # unchanged signatures: control only
            self.assertEqual(self.imports, [])
            self.assertGreaterEqual(sync_pairs.pairs()[0]['last_exchange_began'], began)
            self.assertEqual(sync_pairs.pairs()[0]['last_board_exchange_began'], delivered)
            # A failed import/checkpoint on just one endpoint must make BOTH
            # endpoints retry, rather than one closing an apparently idle room.
            sync_pairs.update(pair['id'], local_digest=None)
            await self.repeat()
            self.assertEqual(len(self.imports), 2)
            self.imports.clear()
            self.manifests['a']['memories']['c' * 16] = 0.0
            await self.repeat()
            self.assertEqual(len(self.imports), 2)
            wire = b''.join(f.encode() if isinstance(f, str) else f for _, f in relay.frames)
            for secret in (pair['secret'], pair['peer']['fingerprint'], 'from-a', 'from-b'):
                self.assertNotIn(secret.encode(), wire)
        self.scenario(scenario)

    def test_one_time_consent_does_not_pair_devices(self):
        for a, b in ((False, True), (True, False), (False, False)):
            async def scenario(endpoint, relay):
                await self.initial(endpoint, remember_a=a, remember_b=b)
                self.assertEqual(sync_pairs.pairs(), [])
                token = self.side.set('b')
                try:
                    self.assertEqual(sync_pairs.pairs(), [])
                finally:
                    self.side.reset(token)
            self.scenario(scenario)

    def test_an_older_peer_does_not_keep_receiving_an_end_it_cannot_apply(self):
        extras_offered = sync_delta.extras_offered

        def capabilities():
            offered = extras_offered()
            if self.side.get() == 'b':
                offered.pop('fact_ends', None)
            return offered

        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            key = '["api", "uses", "redis", 1]'
            self.manifests['a']['facts'][key] = 2.0
            self.manifests['b']['facts'][key] = 0.0
            with patch.object(sync_delta, 'extras_offered', side_effect=capabilities):
                await self.repeat()
                self.assertFalse([keys['facts'] for _, keys in self.sent if 'facts' in keys])
                self.sent.clear()
                await self.repeat()
                self.assertEqual(self.sent, [])
                self.manifests['a']['memories']['c' * 16] = 0.0
                await self.repeat()
                self.assertTrue(self.sent)
                self.assertFalse([keys['facts'] for _, keys in self.sent if 'facts' in keys])
            # Upgrading changes the digest even though the peer's records
            # are identical, so the end can move on the very next exchange.
            self.sent.clear()
            await self.repeat()
            self.assertEqual([(side, keys['facts']) for side, keys in self.sent if 'facts' in keys], [('a', [key])])

        self.scenario(scenario)

    def test_receive_only_and_declined_push_cannot_widen_on_reconnect(self):
        for direction, decision in (('receive', 'accept'), ('both', 'reject')):
            async def scenario(endpoint, relay):
                await self.initial(endpoint, direction=direction, send=decision)
                self.assertEqual(sync_pairs.pairs()[0]['direction'], 'send')
                self.imports.clear()
                await self.repeat()
                self.assertEqual([(s, w) for s, w, _ in self.imports], [('b', 'from-b')])
                self.assertIsNotNone(sync_pairs.pairs()[0].get('last_board_exchange_began'))
                token = self.side.set('b')
                try:
                    self.assertIsNone(sync_pairs.pairs()[0].get('last_board_exchange_began'))
                finally:
                    self.side.reset(token)
            self.scenario(scenario)

    def test_pause_on_either_endpoint_stops_data_and_can_resume(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            token = self.side.set('b')
            pair_id = sync_pairs.pairs()[0]['id']
            sync_pairs.set_enabled(pair_id, False)
            self.side.reset(token)
            self.imports.clear()
            await self.repeat()
            self.assertEqual(self.imports, [])
            self.assertIsNone(sync_pairs.pairs()[0].get('last_board_exchange_began'))
            self.assertTrue(sync_pairs.pairs()[0]['peer_paused'])
            token = self.side.set('b')
            sync_pairs.set_enabled(pair_id, True)
            self.side.reset(token)
            await self.repeat()
            self.assertEqual(len(self.imports), 2)
            self.assertFalse(sync_pairs.pairs()[0]['peer_paused'])
        self.scenario(scenario)

    def test_forget_requires_confirmation_and_deletes_both_capabilities_after_ack(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            _trust_as_earlier_releases_did(pair['peer'])
            with self.assertRaisesRegex(ValueError, 'confirmation'):
                sync_pairs.forget(pair['id'])
            sync_pairs.forget(pair['id'], confirmed=True)
            self.assertEqual(sync_pairs.get(pair['id'])['state'], 'forget_pending')
            self.assertNotIn(pair['peer']['fingerprint'], sync_ws.load_trusted_devices())
            with self.assertRaises(ValueError):
                sync_pairs.set_enabled(pair['id'], True)
            self.imports.clear()
            await self.repeat()
            self.assertEqual(self.imports, [])
            self.assertEqual(sync_pairs.pairs(), [])
            token = self.side.set('b')
            self.assertEqual(sync_pairs.pairs(), [])
            self.side.reset(token)
        self.scenario(scenario)

    def test_wrong_device_identity_or_workspace_does_not_transfer(self):
        for field, value in (('remote_workspace', 'wrong'),):
            async def scenario(endpoint, relay):
                await self.initial(endpoint)
                pair = sync_pairs.pairs()[0]
                sync_pairs.update(pair['id'], **{field: value})
                self.imports.clear()
                with self.assertRaises(Exception):
                    await self.repeat()
                self.assertEqual(self.imports, [])
            self.scenario(scenario)

    def test_forget_does_not_need_an_index_or_an_existing_workspace(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            sync_pairs.forget(pair['id'], confirmed=True)
            self.imports.clear()
            with patch.object(config, 'get_known_workspaces', return_value=[]), \
                 patch.object(sync_delta, 'manifest', side_effect=RuntimeError('index unavailable')) as read:
                await self.repeat()
                read.assert_not_called()
            self.assertFalse(sync_pairs.pairs())
            self.assertFalse(self.imports)
        self.scenario(scenario)

    def test_credentials_are_private_and_lock_has_one_owner(self):
        sync_pairs.pairs()
        path = self.dirs['a'] / 'sync-pairs.sqlite3'
        if os.name != 'nt':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with owner() as first:
            self.assertTrue(first)
            with owner() as second:
                self.assertFalse(second)
        with owner() as again:
            self.assertTrue(again)

    def test_worker_observes_persisted_pause_and_releases_ownership_on_shutdown(self):
        record = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        sync_pairs.save(record)
        starts, cancelled = [], []

        async def attempt(pair):
            starts.append((pair['enabled'], pair['state']))
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(pair['enabled'])
                raise

        async def run():
            with patch.object(sync_pairs, '_attempt', side_effect=attempt):
                task = asyncio.create_task(sync_pairs.watch(interval=.02, tick=.01))
                try:
                    await until(lambda: starts)
                    # Simulate a separate CLI process: update the database only.
                    sync_pairs.update(record['id'], enabled=False)
                    await until(lambda: (False, 'active') in starts)
                    self.assertIn(True, cancelled)
                    self.assertIn((False, 'active'), starts)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(sync_pairs._running)
        asyncio.run(run())
        with owner() as acquired:
            self.assertTrue(acquired)

    def test_a_relay_restart_brings_the_next_attempt_within_seconds_and_other_ends_wait_the_interval(self):
        """ADR 0416: an attempt the relay closed with 1012 is followed within
        seconds; one that ended any other way waits the interval."""
        record = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        sync_pairs.save(record)
        starts = []

        async def attempt(pair):
            starts.append(time.monotonic())
            if len(starts) == 1:
                # What _connect notes when the relay closes the connection with 1012.
                sync_ws._restarts.get().append(pair['room'])
            raise sync_pairs.AttemptFailed('The other device disconnected before the sync finished')

        async def run():
            with patch.object(sync_pairs, '_attempt', side_effect=attempt), \
                    patch.object(sync_ws, 'restart_delay', return_value=0.05) as delay:
                task = asyncio.create_task(sync_pairs.watch(interval=60, tick=.01))
                try:
                    self.assertTrue(await until(lambda: len(starts) == 2, seconds=5))
                    self.assertEqual(delay.call_count, 1)
                    await asyncio.sleep(0.5)
                    self.assertEqual(len(starts), 2)  # the second waits the interval
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        asyncio.run(run())

    def test_a_pairing_saved_with_the_default_relays_former_host_syncs_through_where_it_is_now(self):
        """The default relay moved from sync.alexandruleca.com to
        sync.quentistaryo.com: a pairing saved before shows the new host and
        connects to it, without pairing again."""
        record = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b',
                                  sync_ws.Relay('wss', 'sync.alexandruleca.com'))
        self.assertEqual(record['relay'], 'wss://sync.alexandruleca.com')  # as releases before the move saved it
        sync_pairs.save(record)
        self.assertEqual(sync_pairs.get(record['id'])['relay'], 'wss://sync.quentistaryo.com')
        self.assertEqual([pair['relay'] for pair in sync_pairs.pairs(public=True)], ['wss://sync.quentistaryo.com'])
        dialled = []

        def offline(url, **kwargs):
            dialled.append(url)
            raise OSError('offline')

        with patch.object(sync_ws, 'ws_connect', side_effect=offline), self.assertRaises(sync_pairs.AttemptFailed):
            asyncio.run(sync_pairs._attempt(sync_pairs.get(record['id'])))
        # This device ('a') serves the pair's room, which the lower fingerprint does.
        self.assertEqual(dialled, [f'wss://sync.quentistaryo.com/{record["room"]}?role=provider'])

    def test_the_relay_connection_notes_only_a_close_for_a_restart(self):
        async def run():
            for code, noted in ((1012, ['room1012']), (1000, []), (1001, []), (None, [])):
                async def handler(ws, code=code):
                    if code is None:
                        ws.transport.abort()
                    else:
                        await ws.close(code)
                async with serve(handler, '127.0.0.1', 0) as server:
                    relay = sync_ws.Relay('ws', f"127.0.0.1:{server.sockets[0].getsockname()[1]}")

                    async def session():
                        closed = sync_ws.watch_restarts()
                        with contextlib.suppress(Exception):
                            async with sync_ws._connect(relay, f'room{code}', 'provider') as ws:
                                await ws.recv()
                        return closed
                    self.assertEqual(await asyncio.create_task(session()), noted, code)
        asyncio.run(run())

    def test_forget_covers_all_workspaces_with_the_same_device(self):
        one = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        two = sync_pairs.offer('other', self.identities['b'], sync_ws.SyncPolicy(), 'other', sync_ws.parse_relay(None))
        sync_pairs.save(one)
        sync_pairs.save(two)
        sync_pairs.forget(one['id'], confirmed=True)
        self.assertEqual([p['state'] for p in sync_pairs.pairs()], ['forget_pending'] * 2)

    def other_pairing(self):
        """A second workspace both devices keep in step, beside the first."""
        first = sync_pairs.pairs()[0]
        for side, peer in (('a', 'b'), ('b', 'a')):
            token = self.side.set(side)
            config.register_workspace('other')
            record = sync_pairs.offer('other', self.identities[peer], sync_ws.SyncPolicy(), 'other',
                                      sync_ws.parse_relay(first['relay']))
            sync_pairs.save({**record, 'id': 'f' * 32, 'room': 'paired_' + 'e' * 32, 'secret': 'd' * 64})
            self.side.reset(token)
        return first

    def test_ending_one_pairing_leaves_the_devices_other_workspace_syncing(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            first = self.other_pairing()
            with self.assertRaisesRegex(ValueError, 'confirmation'):
                sync_pairs.end(first['id'])
            sync_pairs.end(first['id'], confirmed=True)
            self.assertEqual([(p['workspace'], p['state'], p['enabled']) for p in sync_pairs.pairs()],
                             [('from-a', 'end_pending', False), ('other', 'active', True)])
            with self.assertRaises(ValueError):
                sync_pairs.set_enabled(first['id'], True)
            self.imports.clear()
            with patch.object(config, 'get_known_workspaces', return_value=['other']):  # it may be deleted by now
                await self.repeat(pair_id=first['id'])
            self.assertEqual(self.imports, [])
            for side in ('a', 'b'):
                token = self.side.set(side)
                self.assertEqual([(p['workspace'], p['state']) for p in sync_pairs.pairs()], [('other', 'active')], side)
                self.side.reset(token)
            await self.repeat()  # the one pairing left
            self.assertEqual({(side, workspace) for side, workspace, _ in self.imports}, {('a', 'other'), ('b', 'other')})
        self.scenario(scenario)

    def test_the_last_pairing_to_end_forgets_the_device(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            _trust_as_earlier_releases_did(pair['peer'])
            sync_pairs.end(pair['id'], confirmed=True)
            await self.repeat()
            self.assertEqual(sync_pairs.pairs(), [])
            self.assertNotIn(pair['peer']['fingerprint'], sync_ws.load_trusted_devices())
        self.scenario(scenario)

    def test_a_release_that_cannot_end_one_pairing_takes_it_for_a_pause(self):
        exchange = sync_pairs.exchange

        class Older:
            """A channel of the release before: it neither sends nor reads the new field."""
            def __init__(self, channel):
                self.channel = channel

            async def send(self, message):
                await self.channel.send({k: v for k, v in message.items() if k != 'ends_one'})

            async def recv(self, **options):
                return {k: v for k, v in (await self.channel.recv(**options)).items() if k != 'ends_one'}

        async def either(channel, pair, peer, *, provider):
            return await exchange(Older(channel) if self.side.get() == 'b' else channel, pair, peer, provider=provider)

        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            sync_pairs.end(pair['id'], confirmed=True)
            self.imports.clear()
            with patch.object(sync_pairs, 'exchange', side_effect=either):
                await self.repeat()
            self.assertEqual(self.imports, [])
            self.assertEqual(sync_pairs.pairs()[0]['state'], 'end_pending')
            self.assertTrue(self.record('b')['peer_paused'])
            await self.repeat()  # the other device was updated
            self.assertEqual(sync_pairs.pairs(), [])
        self.scenario(scenario)

    def test_an_ended_pairing_can_be_dropped_here_without_the_other_device(self):
        one, two = (sync_pairs.offer(name, self.identities['b'], sync_ws.SyncPolicy(), name, sync_ws.parse_relay(None))
                    for name in ('from-a', 'other'))
        sync_pairs.save(one)
        sync_pairs.save(two)
        sync_pairs.end(one['id'], confirmed=True)
        sync_pairs.end(one['id'], confirmed=True, here=True)
        self.assertEqual([p['id'] for p in sync_pairs.pairs()], [two['id']])
        sync_pairs.forget(two['id'], confirmed=True)
        with self.assertRaisesRegex(ValueError, 'forgotten'):
            sync_pairs.end(two['id'], confirmed=True)

    def test_deleting_a_workspace_ends_only_its_pairings(self):
        for name, peer in (('from-a', 'b'), ('other', 'b')):
            sync_pairs.save(sync_pairs.offer(name, self.identities[peer], sync_ws.SyncPolicy(), name,
                                             sync_ws.parse_relay(None)))
        self.assertEqual([p['peer']['hostname'] for p in sync_pairs.end_workspace('from-a')], ['device-b'])
        self.assertEqual({p['workspace']: p['state'] for p in sync_pairs.pairs()},
                         {'from-a': 'end_pending', 'other': 'active'})
        self.assertEqual(sync_pairs.end_workspace('from-a'), [])

    def test_the_approval_route_takes_an_earlier_dashboards_trust_answer_as_accept(self):
        """ADR 0366: a dashboard page loaded before the upgrade still sends "trust"."""
        from imprint.api import app

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420',
                                         headers=person_headers(app)) as client:
                answers = []
                for decision in ('accept', 'TRUST', 'reject', 'maybe', ''):
                    with patch.object(sync_ws, 'submit_approval', return_value=True) as submit:
                        response = await client.post('/api/sync/approve', json={'session_id': 's1', 'decision': decision})
                    answers.append((decision, response.status_code, [c.args for c in submit.call_args_list]))
                return answers

        self.assertEqual(asyncio.run(run()), [
            ('accept', 200, [('s1', 'accept')]), ('TRUST', 200, [('s1', 'trust')]), ('reject', 200, [('s1', 'reject')]),
            ('maybe', 400, []), ('', 400, [])])

    def test_http_controls_validate_confirmation_and_do_not_expose_credentials(self):
        from imprint.api import app
        peer = self.identities['b']
        record = sync_pairs.offer('from-a', peer, sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        sync_pairs.save(record)

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420', headers=person_headers(app)) as client:
                response = await client.get('/api/sync/peers')
                self.assertNotIn(record['secret'], response.text)
                self.assertNotIn(record['room'], response.text)
                for body in ({'action': 'forget'}, {'action': 'forget', 'confirm': 'yes'},
                             {'action': 'end'}, {'action': 'end', 'confirm': 'yes'}, {'action': 'end_here'},
                             {'action': 'enabled', 'enabled': 'false'}, ['bad']):
                    response = await client.post('/api/sync/peers/' + record['id'], json=body)
                    self.assertEqual(response.status_code, 400)
                response = await client.post('/api/sync/peers/' + record['id'], json={'action': 'forget', 'confirm': True})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['peers'][0]['state'], 'forget_pending')
        asyncio.run(run())

    def test_http_ends_one_pairing_and_leaves_the_others(self):
        from imprint.api import app
        peer = self.identities['b']
        records = [sync_pairs.offer(name, peer, sync_ws.SyncPolicy(), name, sync_ws.parse_relay(None))
                   for name in ('from-a', 'other')]
        for record in records:
            sync_pairs.save(record)

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420', headers=person_headers(app)) as client:
                states = []
                for action in ('end', 'end_here'):
                    response = await client.post('/api/sync/peers/' + records[0]['id'],
                                                 json={'action': action, 'confirm': True})
                    self.assertEqual(response.status_code, 200)
                    states.append({item['workspace']: item['state'] for item in response.json()['peers']})
                return states
        self.assertEqual(asyncio.run(run()), [{'from-a': 'end_pending', 'other': 'active'}, {'other': 'active'}])

    def assert_gone_from_this_device(self, pair):
        """No record, credential, digest or trust for the peer is left here."""
        self.assertEqual(sync_pairs.pairs(), [])
        with self.assertRaisesRegex(ValueError, 'Unknown pairing'):
            sync_pairs.get(pair['id'])
        self.assertNotIn(pair['peer']['fingerprint'], sync_ws.load_trusted_devices())
        stored = (self.dirs[self.side.get()] / 'sync-pairs.sqlite3').read_bytes()
        for value in (pair['secret'], pair['room'], pair['id']):
            self.assertNotIn(value.encode(), stored)  # secure_delete overwrote the rows

    def test_remove_deletes_this_side_at_once_from_active_and_pending_states(self):
        for pending in (False, True):
            async def scenario(endpoint, relay):
                await self.initial(endpoint)
                await self.repeat()  # checkpoints digests into the records
                pair = sync_pairs.pairs()[0]
                self.assertIsNotNone(pair['local_digest'])
                _trust_as_earlier_releases_did(pair['peer'])
                if pending:
                    sync_pairs.forget(pair['id'], confirmed=True)
                for confirmed in (False, 'yes', 1):
                    with self.assertRaisesRegex(ValueError, 'confirmation'):
                        sync_pairs.remove(pair['id'], confirmed=confirmed)
                self.assertEqual(len(sync_pairs.pairs()), 1)
                sync_pairs.remove(pair['id'], confirmed=True)
                self.assert_gone_from_this_device(pair)
                with self.assertRaisesRegex(ValueError, 'Unknown pairing'):
                    sync_pairs.remove(pair['id'], confirmed=True)
                # Nothing was sent: the other device still holds its pairing.
                token = self.side.set('b')
                try:
                    self.assertEqual([p['state'] for p in sync_pairs.pairs()], ['active'])
                finally:
                    self.side.reset(token)
            self.scenario(scenario)

    @contextlib.contextmanager
    def short_waits(self, limit=1, wait=.5):
        """A one-second attempt limit and key-exchange wait instead of 10 minutes and 30 s."""
        real_wait_for = asyncio.wait_for

        async def wait_for(awaitable, timeout):
            return await real_wait_for(awaitable, None if timeout is None else min(timeout, wait))

        with patch.object(sync_pairs, 'ATTEMPT_LIMIT', limit), patch('asyncio.wait_for', wait_for):
            yield

    @staticmethod
    async def worker_until(done):
        """Run this side's worker until ``done()``; return its last result."""
        task = asyncio.create_task(sync_pairs.watch(interval=60, tick=.05))
        try:
            return await until(done, every=.05)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def test_the_device_left_behind_records_that_the_other_one_does_not_answer(self):
        # 'a' < 'b': a opens the paired room (provider), b joins it (consumer).
        for remover, left in (('a', 'b'), ('b', 'a')):
            async def scenario(endpoint, relay):
                await self.initial(endpoint)
                await self.repeat()  # both answered: last_seen is set on each side
                await self.at(remover, lambda: asyncio.to_thread(
                    lambda: sync_pairs.remove(sync_pairs.pairs()[0]['id'], confirmed=True)))
                self.imports.clear()

                async def worker():
                    with self.short_waits():
                        await self.worker_until(lambda: sync_pairs.pairs()[0]['last_error'])
                    return sync_pairs.pairs()[0]
                pair = await self.at(left, worker)
                since = time.strftime('%Y-%m-%d %H:%M', time.localtime(pair['last_seen']))
                self.assertEqual(pair['last_error'], f"The other device hasn't answered since {since}; "
                                                     'it may be offline or have removed this pairing')
                self.assertEqual(pair['state'], 'active')
                self.assertEqual(self.imports, [])
                # The paired-device list shows it as it is stored.
                out = io.StringIO()
                with patch('sys.argv', ['imprint sync', 'peers']), contextlib.redirect_stdout(out):
                    await self.at(left, lambda: asyncio.to_thread(cli_sync.main))
                self.assertEqual(json.loads(out.getvalue())[0]['last_error'], pair['last_error'])
            self.scenario(scenario)

    def test_a_joining_device_waits_for_the_other_ones_next_attempt(self):
        # 'a' < 'b': b joins the room. An exchange asked for out of turn (the
        # Dispatcher's, ADR 0224) can start while a waits its interval between
        # attempts; b must still be waiting when a opens the room again, not
        # give up after a one-time session's wait (T-15ek7).
        self.assertGreater(sync_pairs.ANSWER_WAIT, sync_pairs.INTERVAL)

        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            await self.repeat()
            seen = sync_pairs.pairs()[0]['last_seen']

            async def attempt():
                await sync_pairs._attempt(sync_pairs.pairs()[0])
            with patch.object(sync_ws, 'ANSWER_WAIT', slack(.2)), \
                    patch.object(sync_pairs, 'ANSWER_WAIT', slack(5)):
                b = asyncio.create_task(self.at('b', attempt))
                await asyncio.sleep(slack(.6))  # past a one-time session's wait
                a = asyncio.create_task(self.at('a', attempt))
                async with asyncio.timeout(slack(10)):
                    await asyncio.gather(a, b)
            pair = await self.at('b', lambda: asyncio.to_thread(lambda: sync_pairs.pairs()[0]))
            self.assertEqual(pair['last_error'], '')
            self.assertGreater(pair['last_seen'], seen)
        self.scenario(scenario)

    def test_a_device_that_never_answered_is_counted_from_the_pairing(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            self.assertIsNone(pair['last_seen'])
            with self.short_waits():
                await self.worker_until(lambda: sync_pairs.pairs()[0]['last_error'])  # b is not running
            since = time.strftime('%Y-%m-%d %H:%M', time.localtime(pair['created_at']))
            self.assertIn(f"hasn't answered since {since};", sync_pairs.pairs()[0]['last_error'])
        self.scenario(scenario)

    def test_an_attempt_past_its_limit_after_the_other_device_answered_says_so(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.manifests['a']['memories']['c' * 16] = 0.0  # a change, so data moves
            importer = sync_ws.process_import_buffer.side_effect
            # The key exchange must finish within the limit and the import must
            # not; a slow machine needs a wider margin for both.
            limit = slack(1)

            def slow(*args, **kwargs):
                time.sleep(limit + .5)
                return importer(*args, **kwargs)

            async def attempt():
                await sync_pairs._attempt(sync_pairs.pairs()[0])

            with self.short_waits(limit, wait=limit / 2), patch.object(sync_ws, 'process_import_buffer', side_effect=slow):
                a = asyncio.create_task(self.at('a', attempt))
                await asyncio.sleep(slack(.02))
                with self.assertRaisesRegex(sync_pairs.AttemptFailed, '^The sync made no progress for'):
                    await self.at('b', attempt)  # b stores what it pulled: slower than the limit
                await asyncio.gather(a, return_exceptions=True)
        self.scenario(scenario)

    def slow_store(self, seconds):
        importer = sync_ws.process_import_buffer.side_effect

        def slow(*args, **kwargs):
            time.sleep(seconds)
            return importer(*args, **kwargs)
        return patch.object(sync_ws, 'process_import_buffer', side_effect=slow)

    def frames(self):
        """Every frame a device sends, as (device, kind)."""
        sent, real = [], sync_ws._Channel.send

        async def send(channel, msg):
            sent.append((self.side.get(), msg.get('kind')))
            return await real(channel, msg)
        return sent, patch.object(sync_ws._Channel, 'send', send)

    def test_a_store_slower_than_the_limit_still_finishes_while_it_says_so(self):
        # Privacy Filter can take a second a memory: a 200-memory chunk takes
        # minutes, longer than either side waits for the other's next frame.
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.manifests['a']['memories']['c' * 16] = 0.0
            limit = slack(1)
            sent, frames = self.frames()
            # The sender waits for the first storing frame, a heartbeat after
            # the store starts; the whole limit leaves room for a stalled VM.
            with self.short_waits(limit, wait=limit), self.slow_store(limit * 2.5), frames, \
                    patch.object(sync_ws, 'STORE_HEARTBEAT', limit / 5):
                await self.repeat()  # slack(10), ten limits: each device stores for 2.5
            self.assertIn(('a', 'storing'), sent)
            self.assertIn(('b', 'storing'), sent)
            for side in 'ab':
                self.assertIsNotNone(self.record(side)['last_sync'])
                self.assertEqual(self.record(side)['last_error'], '')
        self.scenario(scenario)

    def test_a_device_that_does_not_take_storing_frames_gets_none(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.manifests['a']['memories']['c' * 16] = 0.0
            sent, frames = self.frames()
            older_b = lambda: self.side.get() != 'b'
            with self.slow_store(.3), frames, patch.object(sync_ws, 'STORE_HEARTBEAT', .05), \
                    patch.object(sync_delta, 'storing_offered', side_effect=older_b):
                await self.repeat()
            self.assertNotIn(('a', 'storing'), sent)  # a stores b's records without telling b
            self.assertIn(('b', 'storing'), sent)
            self.assertIsNotNone(self.record('a')['last_sync'])
        self.scenario(scenario)

    def test_pause_and_shutdown_end_an_attempt_waiting_for_the_other_device_quietly(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]  # a opens the paired room; b never comes

            def provider_waiting():
                return any(room.startswith('paired_') for room in relay.rooms)

            task = asyncio.create_task(sync_pairs.watch(interval=60, tick=.02))
            try:
                await until(lambda: provider_waiting() and pair['id'] in sync_pairs._running)
                first, _ = sync_pairs._running[pair['id']]
                sync_pairs.set_enabled(pair['id'], False)
                await asyncio.gather(first, return_exceptions=True)
                self.assertTrue(first.cancelled())
                # A paused pairing still opens the room for control frames.
                await until(lambda: sync_pairs._running.get(pair['id'], (first,))[0] is not first
                            and provider_waiting())
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(sync_pairs._running)
            self.assertEqual(sync_pairs.get(pair['id'])['last_error'], '')
        self.scenario(scenario)

    def test_remove_covers_every_workspace_with_that_device_only(self):
        one = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        two = sync_pairs.offer('other', self.identities['b'], sync_ws.SyncPolicy(), 'other', sync_ws.parse_relay(None))
        other = sync_pairs.offer('from-a', {**self.identities['b'], 'fingerprint': 'c' * 8}, sync_ws.SyncPolicy(),
                                 'from-c', sync_ws.parse_relay(None))
        for record in (one, two, other):
            sync_pairs.save(record)
        sync_pairs.remove(two['id'], confirmed=True)
        self.assertEqual([p['id'] for p in sync_pairs.pairs()], [other['id']])

    def test_remove_stops_the_running_worker_in_this_and_other_processes(self):
        for other_process in (False, True):
            sync_pairs.save(sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b',
                                             sync_ws.parse_relay(None)))
            record = sync_pairs.pairs()[0]
            starts, cancelled = [], []

            async def attempt(pair):
                starts.append(pair['id'])
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.append(pair['id'])
                    raise

            async def run():
                with patch.object(sync_pairs, '_attempt', side_effect=attempt):
                    task = asyncio.create_task(sync_pairs.watch(interval=.02, tick=.01))
                    try:
                        await until(lambda: starts)
                        # Another process (CLI) only changes the database; this
                        # one also cancels its own sessions at once.
                        with patch.object(sync_pairs, 'cancel_peer') if other_process else contextlib.nullcontext():
                            sync_pairs.remove(record['id'], confirmed=True)
                        if not other_process:
                            await asyncio.sleep(0)
                            self.assertEqual(cancelled, [record['id']])
                        await until(lambda: not sync_pairs._running)
                        await asyncio.sleep(.1)  # several ticks: nothing starts again
                        self.assertEqual((starts, cancelled), ([record['id']], [record['id']]))
                        self.assertFalse(sync_pairs._running)
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
            asyncio.run(run())

    def test_http_remove_validates_confirmation_and_the_local_origin(self):
        from imprint.api import app
        record = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        sync_pairs.save(record)
        sync_pairs.forget(record['id'], confirmed=True)

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420', headers=person_headers(app)) as client:
                for body in ({'action': 'remove'}, {'action': 'remove', 'confirm': 'yes'},
                             {'action': 'remove', 'confirm': 1}, {'action': 'delete', 'confirm': True}):
                    response = await client.post('/api/sync/peers/' + record['id'], json=body)
                    self.assertEqual(response.status_code, 400, body)
                response = await client.post('/api/sync/peers/' + record['id'], json={'action': 'remove', 'confirm': True},
                                             headers={'origin': 'https://evil.test'})
                self.assertEqual(response.status_code, 403)
                response = await client.post('/api/sync/peers/' + 'f' * 32, json={'action': 'remove', 'confirm': True})
                self.assertEqual((response.status_code, response.json()), (400, {'error': 'Unknown pairing'}))
                self.assertEqual(len(sync_pairs.pairs()), 1)
                response = await client.post('/api/sync/peers/' + record['id'], json={'action': 'remove', 'confirm': True})
                self.assertEqual((response.status_code, response.json()), (200, {'peers': []}))
        asyncio.run(run())

    def test_cli_remove_asks_first_and_reports_unknown_pairings(self):
        record = sync_pairs.offer('from-a', self.identities['b'], sync_ws.SyncPolicy(), 'from-b', sync_ws.parse_relay(None))
        sync_pairs.save(record)

        def cli(*args, answer=None):
            out = io.StringIO()
            prompts = []

            def ask(prompt):
                prompts.append(prompt)
                return answer

            with patch('sys.argv', ['imprint sync', *args]), patch('builtins.input', side_effect=ask), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    cli_sync.main()
                    code = 0
                except SystemExit as exit:
                    code = exit.code
            return code, prompts, out.getvalue()

        code, prompts, _ = cli('remove', record['id'], answer='n')
        self.assertEqual(code, 0)
        self.assertIn('device-b', prompts[0])
        self.assertIn('not notified', prompts[0])
        self.assertEqual(len(sync_pairs.pairs()), 1)
        code, _, output = cli('remove', record['id'], answer='y')
        self.assertEqual(code, 0)
        self.assertIn('Removed the pairing with device-b', output)
        self.assertEqual(sync_pairs.pairs(), [])
        code, prompts, output = cli('remove', record['id'], answer='y')
        self.assertEqual((code, prompts), (1, []))
        self.assertIn('Unknown pairing', output)

        sync_pairs.save(record)
        code, prompts, _ = cli('end', record['id'], answer='n')
        self.assertEqual((code, sync_pairs.pairs()[0]['state']), (0, 'active'))
        self.assertIn('from-a', prompts[0])
        self.assertIn('Other workspaces', prompts[0])
        code, _, output = cli('end', record['id'], answer='y')
        self.assertEqual((code, sync_pairs.pairs()[0]['state']), (0, 'end_pending'))
        self.assertIn('--here', output)
        self.assertEqual(cli('end', record['id'], '--here', answer='y')[0], 0)
        self.assertEqual(sync_pairs.pairs(), [])


    async def attempts(self, b_started=None):
        """Both devices' attempts, a first; their exceptions, not raised."""
        async def attempt():
            await sync_pairs._attempt(sync_pairs.pairs()[0])
        a = asyncio.create_task(self.at('a', attempt))
        await asyncio.sleep(slack(.02))
        b = asyncio.create_task(self.at('b', attempt))
        if b_started:
            b_started(b)
        return await asyncio.wait_for(asyncio.gather(a, b, return_exceptions=True), slack(10))

    def record(self, side):
        token = self.side.set(side)
        try:
            return sync_pairs.pairs()[0]
        finally:
            self.side.reset(token)

    def test_only_what_the_other_device_lacks_is_sent(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.manifests['b']['memories']['a' * 16] = 0.0  # b already holds a's memory
            self.sent.clear()
            self.imports.clear()
            self.export.reset_mock()
            await self.repeat()
            self.assertEqual(self.sent, [('a', {}), ('b', {'memories': ['b' * 16]})])
            self.assertEqual([side for side, _, _ in self.imports], ['a'])
            self.export.assert_not_called()  # no whole-workspace export
        self.scenario(scenario)

    def deleted_on(self, side, workspace, keys, copies=None):
        from imprint import sync_deletions
        token = self.side.set(side)
        try:
            sync_deletions.record(workspace, {key: time.time() for key in keys}, copies=copies)
        finally:
            self.side.reset(token)

    def applying(self, applied, copies=None):
        from imprint import sync_deletions

        def apply(workspace, requested, local, sent=None):
            applied.append((self.side.get(), workspace, set(requested['memories'])))
            if copies is not None:
                copies.append(sent)
            return {'memories': sorted(requested['memories'])}
        return patch.object(sync_deletions, 'apply', side_effect=apply)

    def test_a_deletion_reaches_the_other_device_naming_only_what_it_holds(self):
        # ADR 0176.
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            # a deleted a memory b holds, and one b never had.
            self.manifests['b']['memories']['c' * 16] = 0.0
            self.deleted_on('a', 'from-a', ['c' * 16, 's' * 16])
            self.sent.clear()
            applied = []
            with self.applying(applied):
                await self.repeat()
            self.assertEqual(applied, [('b', 'from-b', {'c' * 16})])
            # b does not send back what it deleted.
            self.assertEqual(dict(self.sent)['b'], {'memories': ['b' * 16]})
            self.assertEqual(self.record('b')['last_result']['deleted'], {'memories': 1})
            self.assertNotIn('deleted', self.record('a')['last_result'])
        self.scenario(scenario)

    def test_a_deletion_travels_with_when_its_copy_was_recorded_and_without_it_from_an_older_release(self):
        # ADR 0353: the copy's time goes beside the deletion; a deletion
        # recorded without one (as an older release records them) goes without.
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.manifests['b']['memories']['c' * 16] = 0.0
            self.manifests['b']['memories']['d' * 16] = 0.0
            self.deleted_on('a', 'from-a', ['c' * 16], copies={'c' * 16: 1234.5})
            self.deleted_on('a', 'from-a', ['d' * 16])
            applied, copies = [], []
            with self.applying(applied, copies):
                await self.repeat()
            self.assertEqual(applied, [('b', 'from-b', {'c' * 16, 'd' * 16})])
            self.assertEqual([sent['memories'] for sent in copies], [{'c' * 16: 1234.5}])
            self.manifests['b']['memories']['e' * 16] = 0.0
            self.deleted_on('a', 'from-a', ['e' * 16])
            from imprint import sync_deletions
            with self.applying(applied, copies), patch.object(sync_deletions, 'copies_of', return_value={}):
                await self.repeat()
            self.assertEqual(copies[-1], {})  # no copies frame: compared by time, as before
        self.scenario(scenario)

    def test_a_device_that_may_not_send_cannot_make_the_other_delete(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint, direction='receive')  # b only receives
            self.manifests['b']['memories']['c' * 16] = 0.0
            self.deleted_on('b', 'from-b', ['a' * 16])
            applied = []
            with self.applying(applied), self.held_by_a({'a' * 16: time.time() - 60}):
                await self.repeat()
            self.assertEqual(applied, [])
        self.scenario(scenario)

    def held_by_a(self, copies):
        """a holds these memories, recorded at their origin at these times."""
        return self.held_by({'a': copies})

    def held_by(self, sides):
        """Each device holds these memories, recorded at their origin at these times."""
        from imprint import vectorstore as vs

        def retrieve(ids, fields, workspace=None, with_vectors=False):
            copies = sides[self.side.get()]
            return [{'_mid': mid, 'recorded_at': copies[mid]} for mid in ids if mid in copies]
        return patch.object(vs, 'retrieve_payloads', side_effect=retrieve)

    def on(self, side, fn, *args, **kwargs):
        token = self.side.set(side)
        try:
            return fn(*args, **kwargs)
        finally:
            self.side.reset(token)

    def expecting(self, expected):
        """Record, per device, the memories each receiving side expects."""
        receive = sync_delta._receive

        def expect(channel, workspace, keys, *rest):
            expected.append((self.side.get(), keys['memories']))
            return receive(channel, workspace, keys, *rest)
        return patch.object(sync_delta, '_receive', side_effect=expect)

    def test_a_receive_only_device_keeps_its_deletion_and_the_sender_stops_offering_it(self):
        # T-094b2, ADR 0365: b only receives, so its deletions never reach a.
        from types import SimpleNamespace
        from imprint import sync_deletions, vectorstore as vs
        now = time.time()
        deleted, newer = 'c' * 16, 'n' * 16

        async def scenario(endpoint, relay):
            await self.initial(endpoint, direction='receive')
            self.manifests['b']['memories']['a' * 16] = 0.0  # b holds a's first memory already
            self.manifests['a']['memories'][deleted] = 0.0
            self.deleted_on('b', 'from-b', [deleted], copies={deleted: now - 3600})
            copies = {deleted: now - 3600}
            expected = []
            with self.held_by_a(copies), patch.object(vs, 'delete_memories') as delete:
                self.sent.clear()
                with self.expecting(expected):
                    await self.repeat()
                # b refuses it, so a no longer offers it, and keeps its own copy.
                self.assertEqual(self.sent, [('a', {})])
                self.assertEqual(expected, [('b', [])])  # nor does b count on it
                self.assertEqual(self.on('a', sync_deletions.held, 'from-a'), {})
                # 181 days later, past the deletion's retention, b still refuses it.
                self.manifests['a']['memories'][newer] = 0.0
                self.sent.clear()
                with patch.object(sync_deletions, 'time', SimpleNamespace(time=lambda: now + 181 * 86400)):
                    await self.repeat()
                    self.assertEqual(self.sent, [('a', {'memories': [newer]})])
                    old = [{'id': deleted, 'recorded_at': now - 3600}]
                    self.assertEqual(self.on('b', sync_deletions.blocked, 'from-b', old), {deleted})
                    # Stored again later on a, it is offered and b takes it.
                    self.manifests['b']['memories'][newer] = 0.0
                    copies[deleted] = now + 180 * 86400
                    self.manifests['a']['memories'][deleted] = 1.0
                    self.sent.clear()
                    await self.repeat()
                    self.assertEqual(self.sent, [('a', {'memories': [deleted]})])
                    again = [{'id': deleted, 'recorded_at': copies[deleted]}]
                    self.assertEqual(self.on('b', sync_deletions.blocked, 'from-b', again), set())
            delete.assert_not_called()
            self.assertNotIn('deleted', self.record('a')['last_result'])
        self.scenario(scenario)

    def test_a_device_that_sends_keeps_nothing_refused_for_the_pairing(self):
        # ADR 0365: once it sends, its deletions reach the other device.
        from imprint import sync_deletions
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            kept = 'k' * 16
            self.on('a', sync_deletions.refuse, 'from-a', self.record('a')['id'],
                    {'memories': {kept: time.time() - 200 * 86400}})
            self.assertEqual(set(self.on('a', sync_deletions.held, 'from-a', refusals=True)), {kept})
            self.manifests['b']['memories']['a' * 16] = 0.0
            await self.repeat()
            self.assertEqual(self.on('a', sync_deletions.held, 'from-a', refusals=True), {})
        self.scenario(scenario)

    def refused_long_ago_on_a(self, direction):
        """a deleted a memory b holds 181 days ago and still refuses it from
        another device; it syncs with b, sending to it: what b was asked to
        delete, what it sent, and what a refuses afterwards."""
        from types import SimpleNamespace
        from imprint import sync_deletions
        now = time.time()
        kept = 'k' * 16
        outcome = {}

        async def scenario(endpoint, relay):
            await self.initial(endpoint, direction=direction)
            self.deleted_on('a', 'from-a', [kept], copies={kept: now - 3600})
            # a's pairing with a third device, which keeps a's refusal. Its id sorts after
            # every real one (hex), so repeat() still syncs a's pairing with b.
            mine = self.record('a')
            self.on('a', sync_pairs.save, {**mine, 'id': 'zz-another-pairing',
                                            'peer': {**mine['peer'], 'fingerprint': 'c' * 16}})
            self.on('a', sync_deletions.refuse, 'from-a', 'zz-another-pairing', {'memories': {kept: now}},
                    {'memories': {kept: now - 3600}})
            self.manifests['b']['memories'].update({kept: 0.0, 'a' * 16: 0.0})
            self.manifests['a']['memories']['b' * 16] = 0.0
            applied = []
            self.sent.clear()
            with self.applying(applied), self.held_by({'a': {}, 'b': {kept: now - 3600}}), \
                    patch.object(sync_deletions, 'time', SimpleNamespace(time=lambda: now + 181 * 86400)):
                await self.repeat()
                outcome.update(applied=applied, sent=dict(self.sent),
                               blocked=self.on('a', sync_deletions.blocked, 'from-a',
                                               [{'id': kept, 'recorded_at': now - 3600}]))
                # Nothing is kept for this pairing, on which a sends: once the
                # other pairing goes, so does the refusal.
                self.on('a', sync_deletions.forget_pairs, ['zz-another-pairing'])
                outcome['kept'] = self.on('a', sync_deletions.held, 'from-a', refusals=True)
        self.scenario(scenario)
        return kept, outcome

    def test_a_refusal_past_its_retention_is_not_asked_of_a_device_this_one_only_sends_to(self):
        # T-094b2 review: b would delete its copy and record the deletion
        # already expired, then take the memory back from another sender and
        # be asked to delete it again at every sync.
        kept, outcome = self.refused_long_ago_on_a('receive')  # b only receives
        self.assertEqual(outcome['applied'], [])
        self.assertEqual(outcome['sent'], {'a': {}})
        self.assertEqual(outcome['blocked'], {kept})
        self.assertEqual(outcome['kept'], {})

    def test_a_refusal_past_its_retention_is_named_as_refused_to_a_device_that_sends_both_ways(self):
        # Not deleted there either; that device stops sending it instead.
        kept, outcome = self.refused_long_ago_on_a('both')
        self.assertEqual(outcome['applied'], [])
        self.assertEqual(outcome['sent'], {'a': {}, 'b': {}})
        self.assertEqual(outcome['blocked'], {kept})
        self.assertEqual(outcome['kept'], {})

    def test_a_pairing_is_saved_even_when_dropping_what_its_predecessor_kept_fails(self):
        import sqlite3
        from imprint import sync_deletions

        async def scenario(endpoint, relay):
            await self.initial(endpoint, direction='receive')
            with patch.object(sync_deletions, 'forget_pairs', side_effect=sqlite3.OperationalError('locked')):
                self.on('b', sync_pairs.save, {**self.record('b'), 'id': 'again'})
            self.assertEqual([record['id'] for record in self.on('b', sync_pairs.pairs)], ['again'])
        self.scenario(scenario)

    def test_removing_a_pairing_drops_what_was_kept_for_it(self):
        from types import SimpleNamespace
        from imprint import sync_deletions
        later = SimpleNamespace(time=lambda: time.time() + 181 * 86400)

        def kept_on_b():
            with patch.object(sync_deletions, 'time', later):
                return set(self.on('b', sync_deletions.held, 'from-b', refusals=True))

        async def scenario(endpoint, relay):
            await self.initial(endpoint, direction='receive')  # b only receives
            kept = 'k' * 16
            self.manifests['a']['memories'][kept] = 0.0
            self.deleted_on('b', 'from-b', [kept])
            with self.held_by_a({kept: time.time() - 60}):
                await self.repeat()
            # Another pairing of b, with a third device, keeps its own refusals (its id sorts last).
            mine = self.record('b')
            self.on('b', sync_pairs.save, {**mine, 'id': 'zz-another-pairing',
                                            'peer': {**mine['peer'], 'fingerprint': 'c' * 16}})
            self.on('b', sync_deletions.refuse, 'from-b', 'zz-another-pairing', {'memories': {'o' * 16: 1.0}})
            self.assertEqual(kept_on_b(), {kept, 'o' * 16})
            # Pairing the same device again replaces its record, and drops what was kept for it.
            self.on('b', sync_pairs.save, {**mine, 'id': 'again'})  # mine: a's pairing, read before the other existed
            self.assertEqual(kept_on_b(), {'o' * 16})
            self.on('b', sync_deletions.refuse, 'from-b', 'again', {'memories': {kept: 1.0}})
            self.on('b', sync_pairs.remove, 'again', confirmed=True)
            self.assertEqual(kept_on_b(), {'o' * 16})
        self.scenario(scenario)

    def test_an_interrupted_sync_keeps_what_was_stored_and_records_no_sync(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            stored = []

            def importer(path, workspace, on_progress=None, datasets=None):
                if self.side.get() == 'b' and stored:
                    raise RuntimeError('disk full')
                stored.append(self.side.get())
                return STATS

            with patch.object(sync_ws, 'process_import_buffer', side_effect=importer), \
                 patch.object(sync_delta, 'export_chunks', side_effect=lambda ws, keys, **kw: self.chunks(ws, keys, 2, **kw)):
                a, b = await self.attempts()
            self.assertEqual(stored, ['b'])  # the first chunk stays stored
            self.assertIsInstance(a, sync_pairs.AttemptFailed)
            self.assertIn('did not store the sync', str(a))
            self.assertIsInstance(b, sync_pairs.AttemptFailed)
            self.assertIn('disk full', str(b))
            for side in 'ab':
                self.assertIsNone(self.record(side)['last_sync'])
                self.assertIsNone(self.record(side).get('local_digest'))
        self.scenario(scenario)

    def test_the_serving_device_does_not_count_a_sync_the_other_one_left(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            loop = asyncio.get_running_loop()
            consumer = []

            def importer(path, workspace, on_progress=None, datasets=None):
                loop.call_soon_threadsafe(consumer[0].cancel)  # b goes away while storing
                time.sleep(slack(.1))
                return STATS

            with patch.object(sync_ws, 'process_import_buffer', side_effect=importer):
                a, b = await self.attempts(b_started=consumer.append)
            self.assertIsInstance(b, asyncio.CancelledError)
            self.assertIsInstance(a, sync_pairs.AttemptFailed)
            self.assertIn('disconnected before the sync finished', str(a))
            self.assertIsNone(self.record('a')['last_sync'])
        self.scenario(scenario)

    def test_a_device_without_delta_sync_gets_and_sends_whole_workspaces(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            self.imports.clear()
            self.export.reset_mock()
            self.sent.clear()
            older_b = lambda: None if self.side.get() == 'b' else sync_delta.VERSION
            with patch.object(sync_delta, 'offered', side_effect=older_b):
                await self.repeat()
            self.assertEqual([(s, w) for s, w, _ in self.imports], [('b', 'from-b'), ('a', 'from-a')])
            self.assertEqual(self.export.call_count, 2)
            self.assertEqual(self.sent, [])
            self.assertIsNotNone(self.record('a')['last_sync'])
        self.scenario(scenario)


    def test_each_side_shows_what_an_attempt_does_and_what_it_moved(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            seen = []
            importer = sync_ws.process_import_buffer.side_effect

            def storing(*args, **kwargs):
                seen.append((self.side.get(), sync_pairs.pairs()[0].get('activity')))
                return importer(*args, **kwargs)

            with patch.object(sync_ws, 'process_import_buffer', side_effect=storing):
                await self.repeat()
            # b stores a's records while the devices reconcile; a stores b's after sending its own.
            self.assertEqual([(side, activity['stage']) for side, activity in seen], [('b', 'storing'), ('a', 'storing')])
            for _, activity in seen:
                self.assertLessEqual(activity['since'], activity['at'])
            for side in 'ab':
                record = self.record(side)
                self.assertIsNone(record['activity'])
                self.assertEqual(record['last_result'], {'received': {'memories': 1, 'facts': 0},
                                                         'sent': {'memories': 1}})
                self.assertEqual(record['last_checked'], record['last_sync'])
            synced = self.record('a')['last_sync']
            await self.repeat()  # unchanged: checked, not synced
            self.assertEqual(self.record('a')['last_sync'], synced)
            self.assertGreater(self.record('a')['last_checked'], synced)
            self.assertIsNone(self.record('a')['activity'])
        self.scenario(scenario)

    def test_a_worker_clears_progress_a_stopped_process_left(self):
        async def scenario(endpoint, relay):
            await self.initial(endpoint)
            pair = sync_pairs.pairs()[0]
            sync_pairs.update(pair['id'], activity={'stage': 'receiving', 'since': 1.0, 'at': 2.0})
            # A real attempt would overwrite the stale progress itself; this one does nothing.
            async def attempt(pair):
                await asyncio.Event().wait()
            with patch.object(sync_pairs, '_attempt', side_effect=attempt):
                self.assertTrue(await self.worker_until(lambda: sync_pairs.pairs()[0].get('activity') is None))
        self.scenario(scenario)


if __name__ == '__main__':
    unittest.main()
