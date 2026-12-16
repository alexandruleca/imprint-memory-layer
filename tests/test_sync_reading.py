"""What a sync reads before it sends anything, beside a busy server (T-322kb)."""
import asyncio
import contextlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, core_memories, imprint_graph, source_snapshots, sync_deletions, sync_delta, sync_pairs
from imprint import vectorstore

ROWS = 6000  # of each kind; read row by row beside a busy thread they took about 12 s together


@contextlib.contextmanager
def busy_thread():
    stop = threading.Event()

    def busy():
        count = 0
        while not stop.is_set():
            count += 1
    thread = threading.Thread(target=busy, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


class SyncReadingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(imprint_graph._close_all)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.dict(imprint_graph._conns, clear=True), patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''}),
                        patch.object(vectorstore, '_scroll_all', return_value=[])):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fill(self):
        now = time.time()
        with source_snapshots._db() as conn:
            conn.executemany('INSERT INTO heads VALUES (?, ?, ?, ?, ?, ?, ?)', [
                ('default', 'shop', f'src/{n}.py', 'v', now + n / 7, json.dumps(
                    {'project': 'shop', 'source': f'src/{n}.py', 'updated_at': now + n / 7,
                     'provenance': {'origin': f'“{n}”'} if n % 2 else {}}), b'') for n in range(ROWS)])
            conn.commit()
        sync_deletions.record('default', [f'{n:032x}' for n in range(ROWS)], at=now)
        with imprint_graph._connection('default') as conn:
            columns = [row[1] for row in conn.execute('PRAGMA table_info(facts)')]
            self.assertLessEqual({'subject', 'predicate', 'object', 'valid_from', 'ended'}, set(columns))
        imprint_graph.import_fact({'subject': 'api', 'predicate': 'uses', 'object': 'redis', 'valid_from': 1.0},
                                  'default')
        with imprint_graph._connection('default') as conn:
            copied = [name for name in columns if name not in ('id', 'subject')]
            conn.execute(f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {ROWS}) "
                         f"INSERT INTO facts (subject, {', '.join(copied)}) SELECT 'api' || i, {', '.join(copied)} "
                         f'FROM facts, n')
            conn.commit()

    def test_the_lists_are_read_quickly_beside_a_thread_that_never_waits(self):
        self.fill()
        with busy_thread():
            began = time.perf_counter()
            manifest = sync_delta.manifest('default')
            listed = time.perf_counter() - began
            held = sync_deletions.held('default')
            took = time.perf_counter() - began
        self.assertEqual((len(manifest['sources']), len(manifest['facts']), len(held)), (ROWS, ROWS + 1, ROWS))
        self.assertLess(listed, 4.0)
        self.assertLess(took, 5.0)

    def test_the_versions_sync_compares_are_those_of_the_whole_manifests(self):
        self.fill()
        self.assertEqual(source_snapshots.list_versions('default'),
                         [{name: head[name] for name in ('project', 'source', 'updated_at', 'provenance')}
                          for head in source_snapshots.list_metadata('default')])

    def test_core_memories_are_listed_with_their_exact_times(self):
        saved = core_memories.add('Prefers short answers')
        self.assertEqual(core_memories.manifest(), {saved['id']: saved['updated_at']})


class End:
    """One end of a channel in this process."""

    def __init__(self, inbox, outbox):
        self.inbox, self.outbox = inbox, outbox

    async def send(self, frame):
        await self.outbox.put(json.loads(json.dumps(frame)))

    async def recv(self, timeout=None):
        return await asyncio.wait_for(self.inbox.get(), 30)


class EventLoopTests(unittest.TestCase):
    def test_lists_are_packed_and_compared_off_the_servers_event_loop(self):
        """360,000 keys take seconds to pack: on the event loop, no page is answered meanwhile."""
        threads = {}

        def noting(name):
            real = getattr(sync_delta, name)

            def noted(*args, **kwargs):
                threads.setdefault(name, set()).add(threading.current_thread())
                return real(*args, **kwargs)
            return patch.object(sync_delta, name, noted)

        async def both():
            one, two = asyncio.Queue(), asyncio.Queue()

            async def end(channel, provider):
                async for _ in sync_delta.reconcile(channel, 'default', {}, provider=provider, provider_sends=True,
                                                    consumer_sends=True, cancel=asyncio.Event(), result={}):
                    pass
            await asyncio.gather(end(End(one, two), True), end(End(two, one), False))

        with noting('encode'), noting('decode'), noting('wanted'):
            asyncio.run(both())
        self.assertEqual(set(threads), {'encode', 'decode', 'wanted'})
        for name, used in threads.items():
            self.assertNotIn(threading.main_thread(), used, name)

    def test_the_digest_is_computed_off_the_servers_event_loop(self):
        used = []

        class Stopped(Exception):
            pass

        def digest(*_, **__):
            used.append(threading.current_thread())
            raise Stopped

        from test_tag_backlog_sync import Channel, pair
        record = pair()
        channel = Channel({'pair_id': 'pair-1', 'state': 'active', 'enabled': True, 'workspace': 'default'}, {})
        with patch.object(sync_delta, 'digest', digest), patch.object(sync_delta, 'manifest', return_value={}), \
             patch.object(sync_pairs, 'get', return_value=record), patch.object(sync_pairs, 'update'), \
             self.assertRaises(Stopped):
            asyncio.run(sync_pairs.exchange(channel, record, record['peer'], provider=True))
        self.assertEqual(len(used), 1)
        self.assertIsNot(used[0], threading.main_thread())


if __name__ == '__main__':
    unittest.main()
