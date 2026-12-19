"""A satellite device pairs without memories, facts or source snapshots, and
the Dispatcher does not wait for it (ADR 0509)."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from imprint import config, live_link, person_notes, sync_delta, sync_pairs, sync_ws, tasks
from imprint.dispatch import claimcheck
from imprint.tasks import platforms

ROOT = Path(__file__).resolve().parent.parent
# A satellite's handshake, as extras_offered gives it there.
SATELLITE = {'core': True, 'placements': False, 'organize': False, 'backlog': False, 'registry': True,
             'recordings': True, 'tasks': True, 'artifacts': True, 'notes': True, 'reminders': True, 'core_tiers': True,
             'deletions': True, 'fact_ends': True, 'satellites': True, 'satellite': True}
# A desktop release from before satellites.
OLDER = {'core': True, 'placements': True, 'organize': True, 'backlog': True, 'registry': True, 'tasks': True,
         'artifacts': True, 'notes': True, 'core_tiers': True, 'deletions': True, 'fact_ends': True}


class Satellite:
    """This device as a satellite, for the length of a ``with`` block."""

    def __enter__(self):
        self.patch = patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': 'true'})
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


class HandshakeTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop('IMPRINT_SYNC_SATELLITE', None)

    def test_a_desktop_says_it_serves_satellites_and_is_none(self):
        offered = sync_delta.extras_offered()
        self.assertIs(offered['satellites'], True)
        self.assertNotIn('satellite', offered)
        self.assertTrue({'memories', 'facts'} <= sync_delta.paired_datasets())

    def test_a_satellite_offers_and_takes_only_the_small_datasets(self):
        with Satellite():
            offered = sync_delta.extras_offered()
            taken = sync_delta.paired_datasets()
        self.assertIs(offered['satellite'], True)
        for dataset in ('placements', 'organize', 'backlog'):
            self.assertIs(offered[dataset], False)
        self.assertTrue({'tasks', 'core', 'registry', 'artifacts', 'reminders'} <= taken)
        self.assertFalse(taken & set(sync_delta.MEMORY_DATASETS))

    def test_a_satellite_peer_is_sent_only_the_extras_it_offers_and_may_take(self):
        extras = sync_delta.extras_of({**SATELLITE, 'placements': True, 'backlog': True})
        self.assertIn('satellite', extras)
        self.assertEqual(extras & set(sync_delta.EXTRAS), set(sync_delta.SATELLITE_EXTRAS))
        self.assertNotIn('recordings', sync_delta.extras_of({**SATELLITE, 'recordings': False}))

    def test_an_older_desktop_is_neither_a_satellite_nor_serves_one(self):
        extras = sync_delta.extras_of(OLDER)
        self.assertNotIn('satellite', extras)
        self.assertNotIn('satellites', extras)
        self.assertIn('placements', extras)

    def test_nothing_of_the_memories_goes_to_a_satellite_peer(self):
        local = {**{dataset: {} for dataset in sync_delta.DATASETS},
                 'memories': {'m1': 1.0}, 'facts': {'f1': 0.0}, 'sources': {'s1': 1.0}, 'backlog': {'m1': 0.0},
                 'tasks': {'e1': 1.0}}

        async def run(extras):
            sent = []

            class Channel:
                async def send(self, frame):
                    pass

                async def recv(self, timeout=None):
                    return {'kind': 'manifest', 'data': sync_delta.encode({})}

            async def capture(channel, workspace, keys, cancel, peer_identity=None):
                sent.append(keys)
                if False:
                    yield
            with patch.object(sync_delta, '_send', capture):
                async for _ in sync_delta.reconcile(Channel(), 'default', local, provider=True, provider_sends=True,
                                                    consumer_sends=False, cancel=asyncio.Event(), result={},
                                                    extras=extras):
                    pass
            return sent[0]
        to_satellite = asyncio.run(run(sync_delta.extras_of(SATELLITE)))
        for dataset in sync_delta.MEMORY_DATASETS:
            self.assertEqual(to_satellite[dataset], [], dataset)
        self.assertEqual(to_satellite['tasks'], ['e1'])
        to_older = asyncio.run(run(sync_delta.extras_of(OLDER)))
        self.assertEqual((to_older['memories'], to_older['facts'], to_older['sources']), (['m1'], ['f1'], ['s1']))

    def test_a_satellite_is_sent_back_only_the_recordings_it_made(self):
        own, phones = 'a' * 32, 'b' * 32
        # The laptop holds its own meeting and, transcribed, the one the phone made.
        local = {**{dataset: {} for dataset in sync_delta.DATASETS},
                 'recordings': {own: 5.0, own + '#audio': 9e6, phones: 7.0, phones + '#audio': 2e5}}
        remote = {'recordings': {phones: 3.0, phones + '#audio': 2e5}}

        async def run(extras):
            sent = []

            class Channel:
                async def send(self, frame):
                    pass

                async def recv(self, timeout=None):
                    return {'kind': 'manifest', 'data': sync_delta.encode(remote)}

            async def capture(channel, workspace, keys, cancel, peer_identity=None):
                sent.append(keys)
                if False:
                    yield
            from imprint import recording_sync
            with patch.object(sync_delta, '_send', capture), \
                    patch.object(recording_sync, 'plan', lambda keys, held: sorted({k.split('#')[0] for k in keys})):
                async for _ in sync_delta.reconcile(Channel(), 'default', local, provider=True, provider_sends=True,
                                                    consumer_sends=False, cancel=asyncio.Event(), result={},
                                                    extras=extras):
                    pass
            return sent[0]
        self.assertEqual(asyncio.run(run(sync_delta.extras_of(SATELLITE)))['recordings'], [phones])
        self.assertEqual(asyncio.run(run(sync_delta.extras_of({**OLDER, 'recordings': True})))['recordings'],
                         [own, phones])


class StoringTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for item in (patch.object(config, 'get_data_dir', return_value=self.data),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)

    def test_a_satellite_refuses_a_source_snapshot_a_misbehaving_peer_sends(self):
        frame = {'kind': 'source_snapshot', 'project': 'shop', 'source': 'a.py', 'part': 0}
        path = self.data / 'stream.jsonl'
        path.write_text('\n'.join(sync_delta._stream(snapshot=[frame])), encoding='utf-8')
        with Satellite(), patch('imprint.source_snapshots.Importer.feed',
                                side_effect=AssertionError('a snapshot was stored')):
            stats = sync_ws.process_import_buffer(str(path), 'default', datasets=sync_delta.paired_datasets())
        self.assertEqual(stats['refused'], {'sources': 1})


class ExchangeTests(unittest.TestCase):
    """The handshake in sync_pairs.exchange, between this device and a scripted peer."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for item in (patch.object(config, 'get_data_dir', return_value=Path(directory.name)),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_SYNC_SATELLITE', None)
        self.pair = {'id': 'pair-1', 'room': 'r', 'secret': 's', 'workspace': 'default', 'remote_workspace': 'default',
                     'peer': {'fingerprint': 'device-b', 'hostname': 'pixel', 'user': 'u', 'os': 'linux'},
                     'relay': 'wss://relay', 'direction': 'both', 'enabled': True, 'state': 'active',
                     'created_at': time.time() - 3600, 'last_seen': time.time(), 'last_sync': None, 'last_error': ''}
        sync_pairs.save(self.pair)

    def exchange(self, snapshot):
        frames = [{'pair_id': 'pair-1', 'state': 'active', 'enabled': True, 'workspace': 'default', 'ends_one': True},
                  {'digest': 'a' * 64, 'delta': sync_delta.VERSION, 'storing': True, **snapshot}]

        class Channel:
            async def send(self, frame):
                pass

            async def recv(self, timeout=None):
                return frames.pop(0)
        # The manifest is not what this handshake is about, and a desktop's reads Qdrant.
        with patch.object(sync_delta, 'manifest', return_value={dataset: {} for dataset in sync_delta.DATASETS}):
            return asyncio.run(sync_pairs.exchange(Channel(), self.pair, self.pair['peer'], provider=True))

    def test_a_desktop_records_that_its_peer_is_a_satellite_and_leaves_tagging_to_it_never(self):
        self.exchange({**SATELLITE, 'tagging': True})
        record = sync_pairs.get('pair-1')
        self.assertIs(record['peer_satellite'], True)
        self.assertIs(record['peer_tags'], False)
        self.exchange(OLDER)
        self.assertIs(sync_pairs.get('pair-1')['peer_satellite'], False)

    def test_a_desktop_lists_a_satellite_peer_only_the_small_datasets_and_reads_no_memories(self):
        frames = [{'pair_id': 'pair-1', 'state': 'active', 'enabled': True, 'workspace': 'default',
                   'ends_one': True, 'satellite': True},
                  {'digest': 'a' * 64, 'delta': sync_delta.VERSION, 'storing': True, **SATELLITE}]
        sent = []

        class Channel:
            async def send(self, frame):
                sent.append(frame)

            async def recv(self, timeout=None):
                return frames.pop(0)
        tasks.create(title='Made on the laptop', project='istaryo', workspace='default')
        with patch.object(sync_delta, 'manifest', side_effect=AssertionError('listed the whole workspace')):
            exchanged = asyncio.run(sync_pairs.exchange(Channel(), self.pair, self.pair['peer'], provider=True))
        listed = exchanged['_manifest']
        self.assertEqual({dataset: listed[dataset] for dataset in sync_delta.MEMORY_DATASETS},
                         {dataset: {} for dataset in sync_delta.MEMORY_DATASETS})
        self.assertEqual(len(listed['tasks']), 1)
        snapshot = next(frame for frame in sent if 'digest' in frame)
        self.assertEqual(snapshot['digest'], sync_delta.digest(sync_delta.small_manifest('default'), fact_ends=True))

    def test_a_satellite_stops_before_any_transfer_with_a_release_that_cannot_serve_it(self):
        with Satellite(), self.assertRaisesRegex(ValueError, 'pixel .*cannot sync with a satellite'):
            self.exchange(OLDER)
        with Satellite():
            self.assertTrue(self.exchange({**OLDER, 'satellites': True}))


    def ended_early(self, first):
        """A handshake the other device ends after its first message, as a phone that sleeps: what this device sent."""
        sent = []
        frames = [first]

        class Channel:
            async def send(self, frame):
                sent.append(frame)

            async def recv(self, timeout=None):
                if not frames:
                    raise ConnectionError('the other device went away')
                return frames.pop(0)
        with patch.object(sync_delta, 'manifest', return_value={dataset: {} for dataset in sync_delta.DATASETS}), \
                self.assertRaises(ConnectionError):
            asyncio.run(sync_pairs.exchange(Channel(), self.pair, self.pair['peer'], provider=True))
        return sent

    def test_a_satellite_is_known_as_one_from_its_first_message_even_when_the_handshake_ends_there(self):
        sync_pairs.update('pair-1', last_seen=time.time() - 3600)
        first = {'pair_id': 'pair-1', 'state': 'active', 'enabled': True, 'workspace': 'default', 'ends_one': True}
        self.ended_early({**first, 'satellite': True})
        record = sync_pairs.get('pair-1')
        self.assertGreater(record['last_seen'], time.time() - 60)  # seen now ...
        self.assertIs(record['peer_satellite'], True)  # ... and known as a satellite in the same update
        self.assertEqual(claimcheck.peers('default'), [])
        sync_pairs.update('pair-1', last_error='The other device went away')
        self.assertIsNone(claimcheck.hold_reason('default'))
        self.ended_early(first)  # a laptop that ends early is still waited for, as before (ADR 0352)
        self.assertIs(sync_pairs.get('pair-1')['peer_satellite'], False)
        self.assertEqual([pair['id'] for pair in claimcheck.peers('default')], ['pair-1'])

    def test_a_satellite_says_so_in_its_first_message_and_a_desktop_does_not(self):
        first = {'pair_id': 'pair-1', 'state': 'active', 'enabled': True, 'workspace': 'default', 'ends_one': True}
        self.assertNotIn('satellite', self.ended_early(first)[0])
        with Satellite():
            self.assertIs(self.ended_early(first)[0]['satellite'], True)


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for item in (patch.object(config, 'get_data_dir', return_value=Path(directory.name)),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_SYNC_SATELLITE', None)

    def pair(self, pair_id, **fields):
        record = {'id': pair_id, 'room': 'r', 'secret': 's', 'workspace': 'default', 'remote_workspace': 'default',
                  'peer': {'fingerprint': f'device-{pair_id}', 'hostname': pair_id, 'user': 'u', 'os': 'linux'},
                  'relay': 'wss://relay', 'direction': 'both', 'enabled': True, 'state': 'active',
                  'created_at': time.time() - 3600, 'last_seen': time.time() - 30, 'last_sync': None,
                  'last_error': '', **fields}
        sync_pairs.save(record)
        return record

    def test_a_satellite_pair_is_not_waited_for_held_on_or_sent_a_claim(self):
        self.pair('phone', peer_satellite=True, last_error='The other device has not answered')
        with patch.object(claimcheck, '_linked', return_value=True), \
                patch.object(claimcheck, '_carry', side_effect=AssertionError('a claim went to the satellite')), \
                patch.object(sync_pairs, 'request_exchange', side_effect=AssertionError('an exchange was asked')):
            self.assertEqual(claimcheck.peers('default'), [])
            self.assertIsNone(claimcheck.hold_reason('default'))
            begun = time.monotonic()
            self.assertIsNone(claimcheck.exchange('default', time.time(), task='T-aaaaa'))
            self.assertLess(time.monotonic() - begun, 5)

    def test_a_laptop_beside_the_satellite_is_still_waited_for(self):
        self.pair('phone', peer_satellite=True)
        self.pair('laptop', last_error='Board delivery failed')
        self.assertEqual([pair['id'] for pair in claimcheck.peers('default')], ['laptop'])
        self.assertIn('laptop', claimcheck.hold_reason('default'))

    def test_a_linked_satellite_is_left_out_and_sent_no_claim_before_its_first_sync(self):
        """Its live hello said satellite; no paired handshake has stored that yet."""
        self.pair('phone', last_seen=time.time(), last_error='The other device has not answered')
        hello = SimpleNamespace(online=True, claims=True, peer_satellite=True, seen_at=time.time(),
                                theirs={'sends': {'phone'}, 'receives': {'phone'}})
        with patch.dict(live_link._links, {'device-phone': hello}), \
                patch.object(live_link, 'call', side_effect=AssertionError('a claim went to the satellite')), \
                patch.object(sync_pairs, 'request_exchange', side_effect=AssertionError('an exchange was asked')):
            self.assertFalse(live_link.takes_claims('device-phone', 'phone'))
            self.assertEqual(claimcheck.peers('default'), [])
            self.assertIsNone(claimcheck.hold_reason('default'))
            self.assertIsNone(claimcheck.exchange('default', time.time(), task='T-aaaaa', wait=2))

    def test_a_satellite_whose_hello_was_not_written_stays_left_out_once_its_link_drops(self):
        """The hello said satellite, writing that into its pairs failed, and the
        phone slept: its link is down, seen_at recent, the pair unmarked."""
        self.pair('phone', last_seen=time.time() - 30, last_error='The other device has not answered')
        plan = live_link.Plan('device-phone', 'room', 'secret', 'ws://127.0.0.1', False, 'phone')
        link = live_link.Link(plan, live_link.Scope(), {})
        link.online, link.claims, link.peer_satellite, link.seen_at = True, False, True, time.time()
        link._down()
        self.assertFalse(link.online)
        with patch.dict(live_link._links, {'device-phone': link}), \
                patch.object(sync_pairs, 'request_exchange', side_effect=AssertionError('an exchange was asked')):
            self.assertTrue(live_link.peer_is_satellite('device-phone'))
            self.assertFalse(live_link.takes_claims('device-phone', 'phone'))
            self.assertEqual(claimcheck.peers('default'), [])
            self.assertIsNone(claimcheck.hold_reason('default'))
            self.assertIsNone(claimcheck.exchange('default', time.time(), task='T-aaaaa', wait=2))
        link.peer_satellite = False  # a later hello from a laptop replaces it
        with patch.dict(live_link._links, {'device-phone': link}):
            self.assertEqual([pair['id'] for pair in claimcheck.peers('default')], ['phone'])

    def test_a_live_hello_writes_whether_the_device_is_a_satellite_into_its_pairs(self):
        self.pair('phone')
        self.pair('phone-other', peer={'fingerprint': 'device-phone', 'hostname': 'phone', 'user': 'u', 'os': 'linux'},
                  workspace='other')
        self.pair('laptop')
        live_link._remember_satellite('device-phone', True)
        self.assertEqual({p['id']: p.get('peer_satellite') for p in sync_pairs.pairs()},
                         {'phone': True, 'phone-other': True, 'laptop': None})
        self.assertEqual(claimcheck.peers('default'), [sync_pairs.get('laptop')])
        with patch.object(sync_pairs, 'update', side_effect=sqlite3.OperationalError('database is locked')):
            live_link._remember_satellite('device-laptop', True)  # the link carries on; the next hello writes it

    def test_a_satellite_refuses_a_claim_and_hellos_that_it_takes_none(self):
        link = SimpleNamespace(theirs={'sends': {'laptop'}, 'receives': {'laptop'}})
        with Satellite(), self.assertRaisesRegex(live_link.LinkError, 'satellite takes no claims'):
            live_link._take_claim(link, {'pair': 'laptop', 'task': 'a' * 32, 'records': []})

    def test_a_satellite_publishes_that_it_takes_no_board_work(self):
        with patch('imprint.platform_profile.current',
                   return_value={'os': 'linux', 'arch': 'arm64', 'device': 'Pixel', 'session_os': 'linux'}):
            self.assertNotIn('board', platforms.this_device())
            with Satellite():
                self.assertIs(platforms.this_device()['board'], False)


class SatelliteExchangeTests(unittest.TestCase):
    """A real exchange between this process as the desktop and a satellite in
    a fresh interpreter that refuses Qdrant's client, numpy and llama.cpp."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.desktop, self.phone = Path(directory.name, 'desktop'), Path(directory.name, 'phone')
        self.desktop.mkdir()
        self.phone.mkdir()
        for item in (patch.object(config, 'get_data_dir', return_value=self.desktop),
                     patch.object(person_notes, '_unindex'),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_SYNC_SATELLITE', None)

    def test_the_board_and_notes_travel_both_ways_and_no_memory_reaches_the_phone(self):
        from imprint import artifacts, core_memories, registry, schedule
        artifacts.create(title='On disk', description='A local page. Read it offline.',
                         files={'index.html': '<p>On the laptop</p>'}, entry='index.html', workspace='default')
        core_memories.add('Keep it short.')
        registry.create('skill', registry.compose('skill', 'review', 'Check it', 'Read carefully.'))
        registry.create('persona', registry.compose('persona', 'reader', 'Reader', 'Be precise.'))
        tasks.create(title='Made on the laptop', project='istaryo', workspace='default')
        person_notes.create('Buy the long cable before the demo.', workspace='default')
        schedule.create('reminder', message='Call Dan', in_='2h')
        local = sync_delta._small_manifest('default')
        # The laptop's memories, facts and snapshots: listed, never sent.
        local = {**{dataset: {} for dataset in sync_delta.DATASETS}, **local,
                 'memories': {'m1': 1.0}, 'facts': {'f1': 0.0}, 'sources': {'s1': 1.0}, 'backlog': {'m1': 0.0}}

        async def desktop():
            done = asyncio.get_running_loop().create_future()

            async def serve(reader, writer):
                end = End(reader, writer)
                extras = sync_delta.extras_of(await end.recv(timeout=60))
                await end.send(sync_delta.extras_offered())
                result = {}
                try:
                    async for _ in sync_delta.reconcile(end, 'default', local, provider=True, provider_sends=True,
                                                        consumer_sends=True, cancel=asyncio.Event(), result=result,
                                                        extras=extras, pair='pair-phone'):
                        pass
                    done.set_result((extras, result))
                except Exception as error:  # reported with the phone's output below
                    done.set_exception(error)
            server = await asyncio.start_server(serve, '127.0.0.1', 0, limit=1 << 26)
            port = server.sockets[0].getsockname()[1]
            env = {**os.environ, 'IMPRINT_DATA_DIR': str(self.phone), 'PYTHONDONTWRITEBYTECODE': '1'}
            phone = await asyncio.create_subprocess_exec(
                sys.executable, '-I', str(ROOT / 'tests' / 'satellite_peer.py'), str(port), str(ROOT), env=env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(phone.communicate(), 120)
            server.close()
            self.assertEqual(phone.returncode, 0, err.decode('utf-8', 'replace')[-3000:])
            return await asyncio.wait_for(done, 10), json.loads(out.decode('utf-8').strip().splitlines()[-1])

        (extras, result), phone = asyncio.run(desktop())
        self.assertIn('satellite', extras)
        self.assertEqual(phone['attempted'], [])
        self.assertEqual(phone['loaded'], [])
        self.assertEqual(phone['tasks'], ['Made on the laptop', 'Made on the phone'])
        self.assertEqual(phone['notes'], ['Buy the long cable before the demo.', 'Written offline.'])
        self.assertEqual(phone['artifact'], '<p>On the laptop</p>')
        self.assertEqual(phone['core'], ['Keep it short.'])
        self.assertEqual(sorted(phone['skills']), ['reader', 'review'])
        self.assertFalse(phone['applied'])
        laptop_notes = person_notes.list_notes('default')['notes']
        self.assertIn('Written offline.', [person_notes.get(n['id'], 'default')['body'] for n in laptop_notes])
        phone_task = next(t for t in tasks.listing(workspace='default') if t['title'] == 'Made on the phone')
        self.assertEqual(phone_task['comments'][0]['text'], 'On the train')
        self.assertEqual(phone['reminders'], ['Call Dan'])
        for dataset in sync_delta.MEMORY_DATASETS:
            self.assertEqual(phone['shown'][dataset], 0, dataset)  # not even a fact's or snapshot's key
            self.assertEqual(phone['held'][dataset], 0, dataset)
            self.assertEqual(sum((phone['received'].get(dataset) or {}).values()), 0, dataset)
        self.assertEqual((phone['received']['tasks']['inserted'], phone['received']['notes']['inserted']), (1, 1))
        self.assertEqual(sorted(task['title'] for task in tasks.listing(workspace='default')),
                         ['Made on the laptop', 'Made on the phone'])


class SatellitePairingTests(unittest.TestCase):
    """The Android app pairing through a real relay, in a fresh interpreter
    that refuses Qdrant's client, numpy and llama.cpp, then its first paired
    sync with this process as the desktop (ADR 0509)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.desktop, self.phone = Path(directory.name, 'desktop'), Path(directory.name, 'phone')
        self.desktop.mkdir()
        self.phone.mkdir()
        # What a desktop with memories would list, were it to list them to the phone.
        fact = json.dumps(['Istaryo', 'keeps', 'the laptop fact', 1.0])
        whole = {**{dataset: {} for dataset in sync_delta.DATASETS}, 'memories': {'m1': 1.0}, 'facts': {fact: 0.0},
                 'sources': {json.dumps(['istaryo', 'README.md']): 1.0}, 'backlog': {'m1': 0.0}}
        for item in (patch.object(config, 'get_data_dir', return_value=self.desktop),
                     patch.object(person_notes, '_unindex'),
                     patch.object(sync_ws, 'get_device_identity',
                                  return_value={'fingerprint': 'desktop1', 'hostname': 'laptop', 'user': 'alex', 'os': 'linux'}),
                     patch.object(sync_delta, 'manifest',
                                  side_effect=lambda workspace: {**whole, **sync_delta._small_manifest(workspace)}),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_SYNC_SATELLITE', None)

    def test_pairing_moves_no_workspace_and_the_first_paired_sync_brings_only_the_small_datasets(self):
        from test_sync_live import Relay
        from websockets.asyncio.server import serve
        tasks.create(title='Made on the laptop', project='istaryo', workspace='default')

        async def run():
            relay = Relay()
            async with serve(relay.handler, '127.0.0.1', 0) as server:
                address = f'127.0.0.1:{server.sockets[0].getsockname()[1]}'
                env = {**os.environ, 'IMPRINT_DATA_DIR': str(self.phone), 'PYTHONDONTWRITEBYTECODE': '1'}
                events, room, phone = [], None, None
                try:
                    async with asyncio.timeout(120):
                        async for event in sync_ws.serve_session('default', relay=sync_ws.Relay('ws', address),
                                                                 remember=True):
                            events.append(event)
                            if event['type'] == 'room':
                                room = event
                            elif event.get('status') == 'waiting' and phone is None:
                                phone = await asyncio.create_subprocess_exec(
                                    sys.executable, '-I', str(ROOT / 'tests' / 'satellite_peer.py'), 'pair', address,
                                    room['room_id'], room['pin'], str(ROOT), env=env,
                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                            elif event['type'] == 'approval_required':
                                sync_ws.submit_approval(room['session_id'], 'accept')
                        line = await phone.stdout.readline()
                        if line.strip() == b'PAIRED':  # the phone runs the first paired sync now, and so does this
                            await sync_pairs._attempt(sync_pairs.pairs()[0])
                        out, err = await phone.communicate()
                finally:
                    if phone is not None and phone.returncode is None:
                        phone.kill()
                        await phone.wait()
                self.assertEqual((line.strip(), phone.returncode), (b'PAIRED', 0), err.decode('utf-8', 'replace')[-3000:])
                return events, json.loads(out.decode('utf-8').strip().splitlines()[-1])

        desktop, phone = asyncio.run(run())
        self.assertEqual([event for event in desktop if event['type'] == 'error'], [])
        self.assertIn('paired', phone['session'])
        self.assertEqual(phone['session'][-1], 'done')
        self.assertFalse({'pulling', 'pushing', 'storing'} & set(phone['session']), phone['session'])
        self.assertEqual(phone['errors'], [])
        self.assertEqual((phone['attempted'], phone['loaded']), ([], []))
        # The first paired sync: the Board both ways, nothing of the memories, not even their keys.
        self.assertEqual((phone['pairs'], phone['synced'], phone['last_error']), (1, True, ''))
        self.assertEqual(phone['tasks'], ['Made on the laptop', 'Made on the phone'])
        self.assertEqual(sorted(task['title'] for task in tasks.listing(workspace='default')),
                         ['Made on the laptop', 'Made on the phone'])
        self.assertTrue(phone['shown'])
        for listed in phone['shown']:
            for dataset in sync_delta.MEMORY_DATASETS:
                self.assertEqual(listed[dataset], 0, dataset)
        for dataset in sync_delta.MEMORY_DATASETS:
            self.assertEqual(phone['held'][dataset], 0, dataset)
        self.assertIs(sync_pairs.pairs()[0]['peer_satellite'], True)


class ManifestFrameTests(unittest.TestCase):
    """The manifest frame itself, which reaches the other device before any
    record does (ADR 0509)."""
    FACT = json.dumps(['Istaryo', 'keeps', 'the laptop fact', 1.0])

    def shown(self, extras, provider):
        """What the other device decodes from this device's manifest frame."""
        local = {**{dataset: {} for dataset in sync_delta.DATASETS}, 'memories': {'m1': 1.0}, 'facts': {self.FACT: 0.0},
                 'sources': {json.dumps(['istaryo', 'README.md']): 1.0}, 'backlog': {'m1': 0.0}, 'tasks': {'t1': 1.0}}
        sent = []

        class Stop(Exception):
            pass

        class Channel:
            async def send(self, frame):
                sent.append(frame)
                raise Stop()  # nothing after the manifest matters here

            async def recv(self, timeout=None):
                return {'kind': 'manifest', 'data': sync_delta.encode({dataset: {} for dataset in sync_delta.DATASETS})}

        async def run():
            async for _ in sync_delta.reconcile(Channel(), 'default', local, provider=provider, provider_sends=True,
                                                consumer_sends=True, cancel=asyncio.Event(), result={},
                                                extras=extras, pair='pair-1'):
                pass
        with self.assertRaises(Stop):
            asyncio.run(run())
        return sync_delta.decode(sent[0]['data'])

    def test_a_satellite_is_shown_no_key_of_the_memories_in_either_role_and_a_desktop_is(self):
        satellite = sync_delta.extras_of(SATELLITE)
        desktop = sync_delta.extras_of({**OLDER, 'satellites': True})
        for provider in (True, False):
            with self.subTest(provider=provider):
                to_desktop = self.shown(desktop, provider)
                self.assertIn(self.FACT, to_desktop['facts'])
                self.assertIn('m1', to_desktop['memories'])
                to_phone = self.shown(satellite, provider)
                self.assertEqual({dataset: to_phone[dataset] for dataset in sync_delta.MEMORY_DATASETS},
                                 {dataset: {} for dataset in sync_delta.MEMORY_DATASETS})
                self.assertEqual(to_phone['tasks'], {'t1': 1.0})


class End:
    """One end of the paired channel, as JSON lines over a socket."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    async def send(self, frame):
        await self.send_line(json.dumps(frame))

    async def send_line(self, line):
        self.writer.write(line.encode('utf-8') + b'\n')
        await self.writer.drain()

    async def recv(self, timeout=None):
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        if not line:
            raise ConnectionResetError('the phone closed the connection')
        return json.loads(line)


if __name__ == '__main__':
    unittest.main()
