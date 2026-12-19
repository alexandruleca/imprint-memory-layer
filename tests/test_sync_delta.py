"""Paired sync sends only what the other device lacks, in chunks (ADR 0116)."""
import asyncio
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from imprint import cli_sync, config, core_memories, imprint_graph, source_snapshots, sync_delta, sync_ws, vectorstore


def stream_ok(lines):
    """Every line passes the receiver's check, in a stream's order."""
    frames = [json.loads(line) for line in lines]
    after_meta = False
    for frame in frames:
        if not sync_ws._stream_line_ok(frame, after_meta):
            return False
        after_meta = True
    return frames[-1]['kind'] == 'done'


class WantedTests(unittest.TestCase):
    def test_missing_and_newer_records_are_sent_older_and_equal_ones_are_not(self):
        local = {'memories': {'new': 0.0, 'retagged': 5.0, 'older': 1.0, 'same': 2.0},
                 'facts': {'f1': 0.0, 'f2': 0.0}, 'sources': {'s1': 10.0}}
        remote = {'memories': {'retagged': 3.0, 'older': 4.0, 'same': 2.0},
                  'facts': {'f2': 0.0}, 'sources': {'s1': 10.0}}
        self.assertEqual(sync_delta.wanted(local, remote),
                         {'memories': ['new', 'retagged'], 'facts': ['f1'], 'sources': [], 'core': [],
                          'placements': [], 'organize': [], 'backlog': [], 'registry': [], 'recordings': [], 'tasks': [],
                          'artifacts': [], 'notes': []})
        # The other side then lacks nothing newer than this one holds: no ping-pong.
        self.assertEqual(sync_delta.wanted(remote, local), {'memories': ['older'], 'facts': [], 'sources': [], 'core': [],
                                                            'placements': [], 'organize': [], 'backlog': [],
                                                            'registry': [], 'recordings': [], 'tasks': [],
                                                            'artifacts': [], 'notes': []})

    def test_what_the_other_device_refused_is_left_out_with_its_tagging_note_and_audio(self):
        # ADR 0365.
        rid, other = 'r' * 32, 's' * 32
        keys = {'memories': ['m1', 'm2'], 'backlog': ['m1', 'm2'], 'facts': ['f1'],
                'recordings': [rid, rid + '#audio', rid + '#part', other, other + '#audio']}
        self.assertEqual(sync_delta.withhold(keys, {'memories': {'m1'}, 'recordings': {rid}}),
                         {'memories': ['m2'], 'backlog': ['m2'], 'facts': ['f1'],
                          'recordings': [other, other + '#audio']})
        self.assertIs(sync_delta.withhold(keys, {}), keys)

    def test_digest_ignores_order_and_follows_versions(self):
        a = {'memories': {'x': 1.0, 'y': 2.0}, 'facts': {}, 'sources': {}}
        b = {'memories': {'y': 2.0, 'x': 1.0}, 'facts': {}, 'sources': {}}
        self.assertEqual(sync_delta.digest(a), sync_delta.digest(b))
        b['memories']['x'] = 3.0
        self.assertNotEqual(sync_delta.digest(a), sync_delta.digest(b))


class ManifestCodingTests(unittest.TestCase):
    def test_round_trip(self):
        local = {'memories': {'m' * 16: 1.5}, 'facts': {'["s","p","o",0]': 0.0}, 'sources': {'["p","s"]': 9.0},
                 'core': {'c' * 32: 2.0}, 'placements': {'["Desktop","Desktop/a.md"]': 3.0},
                 'organize': {'["Desktop","Desktop/a.md"]': 4.0}, 'backlog': {'m' * 16: 0.0},
                 'registry': {'r' * 32: 5.0}, 'recordings': {'d' * 32: 6.0, 'd' * 32 + '#audio': 1024.0},
                 'tasks': {'e:' + 'e' * 32: 0.0, 'l:' + 'f' * 32: 7.0},
                 'artifacts': {'e:' + 'a' * 32: 0.0, 'f:' + 'b' * 64: 1024.0, 'f:' + 'c' * 64: -1.0},
                 'notes': {'n' * 32: 11.0}}
        self.assertEqual(sync_delta.decode(sync_delta.encode(local)), local)
        # An older device's manifest has no core memories, rules, proposals, backlog, skills, recordings, Board
        # or Artifacts.
        older = {key: value for key, value in local.items() if key not in sync_delta.EXTRAS}
        self.assertEqual(sync_delta.decode(sync_delta.encode(older)),
                         {**older, 'core': {}, 'placements': {}, 'organize': {}, 'backlog': {}, 'registry': {},
                          'recordings': {}, 'tasks': {}, 'artifacts': {}, 'notes': {}})

    def test_malformed_or_oversized_manifests_are_refused(self):
        for data in (None, 'not base64!', sync_delta.encode({'memories': {'x': 'new'}}),
                     sync_delta.encode({'memories': ['x']}), sync_delta.encode(['memories'])):
            with self.assertRaisesRegex(ValueError, 'manifest'):
                sync_delta.decode(data)
        with patch.object(sync_delta, 'MANIFEST_BYTES', 64), self.assertRaisesRegex(ValueError, 'oversized'):
            sync_delta.decode(sync_delta.encode({'memories': {str(i): 0.0 for i in range(100)}}))


class StreamTests(unittest.TestCase):
    def test_source_snapshot_frames_are_part_of_a_stream(self):
        frame = {'kind': 'source_snapshot', 'transfer': 'abc', 'part': 0, 'parts': 1, 'data': 'eHg='}
        self.assertTrue(sync_ws._stream_line_ok(frame, True))
        self.assertFalse(sync_ws._stream_line_ok(frame, False))  # not before the meta line
        for broken in ({**frame, 'part': '0'}, {**frame, 'data': None}, {k: v for k, v in frame.items() if k != 'transfer'}):
            self.assertFalse(sync_ws._stream_line_ok(broken, True))

    def test_a_stream_that_stops_fails_instead_of_waiting_forever(self):
        class Silent:
            async def recv(self, timeout=None):
                await asyncio.wait_for(asyncio.Event().wait(), timeout)

        async def receive():
            async for _ in sync_ws._receive_stream(Silent(), io.StringIO(), 'pull', asyncio.Event()):
                pass
        with patch.object(sync_ws, 'STREAM_WAIT', .05), self.assertRaisesRegex(RuntimeError, 'sent nothing'):
            asyncio.run(receive())

    def test_chunks_are_complete_streams_of_bounded_size(self):
        payloads = {f'{i:016x}': {'_mid': f'{i:016x}', 'content': f'memory {i}', '_vector': [0.1, 0.2]}
                    for i in range(5)}

        def retrieve(mids, fields, workspace, with_vectors=False):
            self.assertTrue(with_vectors)
            return [payloads[mid] for mid in mids if mid in payloads]

        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE facts (subject, predicate, object, valid_from, ended, source, recorded_device)')
        conn.executemany('INSERT INTO facts VALUES (?, ?, ?, ?, NULL, "", "{}")',
                         [('a', 'knows', 'b', 1), ('c', 'knows', 'd', 2)])

        @contextmanager
        def connection(workspace):
            yield conn

        snapshot = {'project': 'p', 'source': 's', 'updated_at': 1.0}
        parts = [{'kind': 'source_snapshot', 'transfer': 't', 'part': i, 'parts': 2, 'data': 'eA=='} for i in range(2)]
        keys = {'memories': sorted(payloads) + ['ffffffffffffffff'],  # one went away meanwhile
                'facts': [sync_delta._fact_key({'subject': 'c', 'predicate': 'knows', 'object': 'd', 'valid_from': 2})],
                'sources': [sync_delta._source_key(snapshot)]}
        with patch.object(sync_delta, 'CHUNK_RECORDS', 2), \
             patch.object(vectorstore, 'retrieve_payloads', side_effect=retrieve), \
             patch.object(imprint_graph, '_connection', connection), \
             patch.object(source_snapshots, 'list_metadata', return_value=[snapshot, {**snapshot, 'source': 'other'}]), \
             patch.object(source_snapshots, 'export_parts', return_value=iter(parts)) as export, \
             patch('imprint.config.embedding_identity', return_value='profile'):
            chunks = list(sync_delta.export_chunks('ws', keys))
        self.assertEqual(len(chunks), 5)  # 2 + 2 + 1 memories, 1 fact chunk, 1 snapshot
        self.assertTrue(all(stream_ok(chunk) for chunk in chunks))
        memories = [r['id'] for chunk in chunks[:3] for r in json.loads(chunk[1])['records']]
        self.assertEqual(memories, sorted(payloads))
        self.assertEqual(json.loads(chunks[3][1])['records'][0]['subject'], 'c')
        self.assertEqual([json.loads(line)['kind'] for line in chunks[4]],
                         ['meta', 'source_snapshot', 'source_snapshot', 'done'])
        export.assert_called_once_with('ws', [snapshot])


class ManifestTests(unittest.TestCase):
    def test_a_fact_end_reaches_the_peer_and_an_open_copy_cannot_reopen_it(self):
        fact = {'subject': 'api', 'predicate': 'uses', 'object': 'redis', 'valid_from': 1.0}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, 'get_data_dir', return_value=Path(directory)), \
             patch.dict(imprint_graph._conns, clear=True), \
             patch.object(vectorstore, '_scroll_all', return_value=[]), \
             patch.object(source_snapshots, 'list_versions', return_value=[]):
            try:
                config.register_workspace('peer')
                imprint_graph.import_fact(fact, 'default')
                imprint_graph.import_fact(fact, 'peer')
                [original] = imprint_graph.query(workspace='default')
                imprint_graph.invalidate(original['id'], 'default')
                [ended] = imprint_graph.query(active_only=False, workspace='default')
                keys = sync_delta.wanted(sync_delta.manifest('default'), sync_delta.manifest('peer'))
                self.assertEqual(keys['facts'], [sync_delta._fact_key(fact)])
                [stream] = sync_delta.export_chunks('default', keys)
                buffer = Path(directory) / 'sync.jsonl'
                buffer.write_text('\n'.join(stream), encoding='utf-8')
                stats = sync_ws.process_import_buffer(str(buffer), 'peer')
                self.assertEqual(stats['facts'], {'inserted': 0, 'updated': 1, 'skipped': 0})
                self.assertIn('0 new facts, 1 updated', cli_sync._stats(stats))
                repeated = sync_ws.process_import_buffer(str(buffer), 'peer')
                self.assertEqual(repeated['facts'], {'inserted': 0, 'updated': 0, 'skipped': 1})
                self.assertEqual(imprint_graph.query(workspace='peer'), [])
                self.assertFalse(imprint_graph.import_fact(fact, 'peer'))
                self.assertFalse(imprint_graph.import_fact({**fact, 'ended': ended['ended'] - 1}, 'peer'))
                self.assertTrue(imprint_graph.import_fact({**fact, 'ended': ended['ended'] + 1}, 'peer'))
                [received] = imprint_graph.query(active_only=False, workspace='peer')
                self.assertEqual(received['ended'], ended['ended'] + 1)
            finally:
                imprint_graph._close_all()

    def test_lists_what_sync_can_change_without_vectors(self):
        def scroll(fields, workspace=None, with_vectors=False):
            self.assertFalse(with_vectors)
            # m2 waits for LLM tagging; m3 was tagged since, so its stale marker does not count.
            return [{'_mid': 'm1', 'tagged_at': 7.5}, {'_mid': 'm2', 'tag_pending': True},
                    {'_mid': 'm3', 'tagged_at': 2.0, 'tag_pending': True}, {'content': 'no id'}]

        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE facts (subject, predicate, object, valid_from, ended)')
        conn.execute("INSERT INTO facts VALUES ('a', 'knows', 'b', 1, NULL)")

        @contextmanager
        def connection(workspace):
            yield conn

        with patch.object(vectorstore, '_scroll_all', side_effect=scroll), \
             patch.object(imprint_graph, '_connection', connection), \
             patch.object(source_snapshots, 'list_versions',
                          return_value=[{'project': 'p', 'source': 's', 'updated_at': 3}]), \
             patch.object(core_memories, 'manifest', return_value={'c' * 32: 4.0}), \
             patch('imprint.placement_sync.manifest', return_value={'["o", ""]': 5.0}), \
             patch('imprint.organize.manifest', return_value={'["o", "s"]': 6.0}), \
             patch('imprint.registry.manifest', return_value={'r' * 32: 8.0}), \
             patch('imprint.recording_sync.manifest', return_value={'d' * 32: 9.0}), \
             patch('imprint.tasks.sync_manifest', return_value={'e:' + 'e' * 32: 0.0}), \
             patch('imprint.artifacts.sync.manifest', return_value={'f:' + 'b' * 64: 10.0}), \
             patch('imprint.person_notes_sync.manifest', return_value={'n' * 32: 11.0}):
            local = sync_delta.manifest('ws')
        self.assertEqual(local, {'memories': {'m1': 7.5, 'm2': 0.0, 'm3': 2.0},
                                 'facts': {'["a", "knows", "b", 1]': 0.0},
                                 'sources': {'["p", "s"]': 3.0},
                                 'core': {'c' * 32: 4.0},
                                 'placements': {'["o", ""]': 5.0},
                                 'organize': {'["o", "s"]': 6.0},
                                 'backlog': {'m2': 0.0},
                                 'registry': {'r' * 32: 8.0},
                                 'recordings': {'d' * 32: 9.0}, 'tasks': {'e:' + 'e' * 32: 0.0},
                                 'artifacts': {'f:' + 'b' * 64: 10.0},
                                 'notes': {'n' * 32: 11.0}})


class SnapshotDeletionTests(unittest.TestCase):
    def test_an_imported_head_whose_chunks_were_deleted_here_is_refused(self):
        """A peer must not restore a snapshot head for memories deleted here,
        including a differently redacted copy of the same source; a newer
        re-ingest still publishes."""
        from qdrant_client import QdrantClient
        from imprint import sync_deletions
        # An imported publish reads the vector store: an in-memory one, rather
        # than a Qdrant daemon started in the temp folder.
        client = QdrantClient(':memory:')
        self.addCleanup(client.close)
        vectorstore._collections_ready.clear()
        self.addCleanup(vectorstore._collections_ready.clear)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, 'get_data_dir', return_value=Path(directory)), \
             patch.object(vectorstore, '_get_client', return_value=client):
            doc = {'text': 'hello world\n', 'kind': 'text', 'metadata': {}}
            rows = [{'content': doc['text'], 'source_start': 0, 'source_end': len(doc['text']),
                     'source_prefix': '', 'chunk_index': 0}]
            snap = source_snapshots.prepare(doc, rows, 'file.txt', 'shop')
            self.assertTrue(source_snapshots.publish(snap, 'default'))
            mid = snap['metadata']['manifest'][0]['id']
            when = snap['metadata']['updated_at']
            sync_deletions.record('default', [mid])
            source_snapshots.remove('file.txt', 'shop', 'default')
            # Same chunk ids.
            peer = source_snapshots.prepare(doc, rows, 'file.txt', 'shop')
            peer['metadata']['updated_at'] = when + 10
            self.assertFalse(source_snapshots.publish(peer, 'default', imported=True))
            # Differently redacted text → different chunk ids, same source age.
            other = {'text': 'hello [REDACTED:secret:5]\n', 'kind': 'text', 'metadata': {}}
            other_rows = [{'content': other['text'], 'source_start': 0, 'source_end': len(other['text']),
                           'source_prefix': '', 'chunk_index': 0}]
            alt = source_snapshots.prepare(other, other_rows, 'file.txt', 'shop')
            alt['metadata']['updated_at'] = when
            self.assertNotEqual(alt['metadata']['manifest'][0]['id'], mid)
            self.assertFalse(source_snapshots.publish(alt, 'default', imported=True))
            # Newer re-ingest after the removal.
            doc2 = {'text': 'hello world!\n', 'kind': 'text', 'metadata': {}}
            rows2 = [{'content': doc2['text'], 'source_start': 0, 'source_end': len(doc2['text']),
                      'source_prefix': '', 'chunk_index': 0}]
            fresh = source_snapshots.prepare(doc2, rows2, 'file.txt', 'shop')
            fresh['metadata']['updated_at'] = when + 20
            self.assertNotEqual(fresh['metadata']['manifest'][0]['id'], mid)
            self.assertTrue(source_snapshots.publish(fresh, 'default', imported=True))


# Run in a process of its own where the vector store cannot be imported, as on
# a device that has none (the Android satellite, Feature T-qyb18).
_WITHOUT_VECTOR_STORE = """
import json, os, sys
sys.modules['imprint.vectorstore'] = None  # any import of it raises ImportError
from imprint import config, sync_delta, sync_ws, tasks
config.register_workspace('other')
made = tasks.create('Made where there is no vector store', project='demo', workspace='default')
keys = {dataset: [] for dataset in sync_delta.DATASETS}
keys['tasks'] = sorted(tasks.sync_manifest('default'))
lines = [line for chunk in sync_delta.export_chunks('default', keys) for line in chunk]
path = os.path.join(os.environ['IMPRINT_DATA_DIR'], 'stream.jsonl')
with open(path, 'w', encoding='utf-8') as out:
    out.write(''.join(line + chr(10) for line in lines))
stats = sync_ws.process_import_buffer(path, 'other', datasets=frozenset({'tasks'}))
print(json.dumps({'made': made['id'], 'stats': stats,
                  'arrived': [task['id'] for task in tasks.listing(workspace='other')]}))
"""


class ExtrasWithoutVectorStoreTests(unittest.TestCase):
    def test_the_board_is_sent_and_stored_without_importing_the_vector_store(self):
        with tempfile.TemporaryDirectory() as data:
            env = {**os.environ, 'IMPRINT_DATA_DIR': data,
                   'PYTHONPATH': os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[1]),
                                                               os.environ.get('PYTHONPATH')]))}
            done = subprocess.run([sys.executable, '-c', _WITHOUT_VECTOR_STORE], env=env, capture_output=True,
                                  text=True, encoding='utf-8', timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            result = json.loads(done.stdout.strip().splitlines()[-1])
            self.assertEqual(result['arrived'], [result['made']])
            self.assertNotIn('memories', {k for k, v in result['stats'].items() if any(v.values())})


if __name__ == '__main__':
    unittest.main()
