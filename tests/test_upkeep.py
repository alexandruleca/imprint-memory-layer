"""Synced memories keep the time they were first stored (ADR 0200), and
upkeep brings what is stored up to date in the idle slot (ADR 0201)."""
import base64
import contextlib
import io
import json
import os
import struct
import tempfile
import threading
import time
import unittest
import uuid
import zlib
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient, models as qm

import test_indexing_retrieval as indexing
from imprint import cli_restore, cli_scrub, config, device, imprint_graph as kg, note_journal, queue, tag_backlog, upkeep
from imprint.redaction import redact
from imprint import workspace_policy as policy
from imprint import source_snapshots as ss, vectorstore as vs

_write_log = vs._wal_log

A = {'id': 'aaaaaaaa', 'name': 'laptop-A', 'os': 'windows'}
B = {'id': 'bbbbbbbb', 'name': 'desktop-B', 'os': 'linux'}
OCTOBER = 1790000000.0   # 2026-09-21
NOVEMBER = 1794000000.0  # 2026-11-06


class FirstStoredTests(unittest.TestCase):
    def test_the_origin_s_record_time_then_the_sender_s_never_the_future(self):
        now = 1800000000.0
        self.assertEqual(vs.first_stored({'recorded_at': OCTOBER, 'timestamp': NOVEMBER}, now), OCTOBER)
        self.assertEqual(vs.first_stored({'recorded_at': None, 'timestamp': NOVEMBER}, now), NOVEMBER)
        self.assertEqual(vs.first_stored({'recorded_at': now + 3600}, now), now)
        for broken in ({}, {'recorded_at': 'yesterday'}, {'timestamp': float('nan')}, {'recorded_at': True},
                       {'recorded_at': 0, 'timestamp': -5}):
            with self.subTest(record=broken):
                self.assertEqual(vs.first_stored(broken, now), now)


class SyncKeepsTheTimeTests(unittest.TestCase):
    setUp = indexing.StorageTests.setUp
    cleanup = indexing.StorageTests.cleanup

    def payload(self, mid, workspace):
        client, coll = vs._ensure_collection(workspace)
        (point,) = client.retrieve(coll, [vs._point_uuid(mid)], with_payload=True)
        return point.payload

    def test_a_received_memory_is_dated_when_its_origin_stored_it(self):
        from imprint.sync_ws import process_import_buffer, stream_export_lines
        self.addCleanup(kg._close_all)
        config.register_workspace('received')
        with patch.object(device, 'current', return_value=A):
            kept = vs.store('We chose local storage so the app works offline.', project='p', source='s1')
            relayed = vs.store('The relay forwards encrypted frames only.', project='p', source='s2')
            legacy = vs.store('A note from before provenance was recorded.', project='p', source='s3')
        client, coll = vs._ensure_collection()
        # As A holds them: recorded in October; one A itself received in
        # November (the old bug), one from before recorded_at existed.
        client.set_payload(coll, {'timestamp': OCTOBER, 'recorded_at': OCTOBER}, [vs._point_uuid(kept)])
        client.set_payload(coll, {'timestamp': NOVEMBER, 'recorded_at': OCTOBER}, [vs._point_uuid(relayed)])
        client.set_payload(coll, {'timestamp': OCTOBER}, [vs._point_uuid(legacy)])
        client.delete_payload(coll, ['recorded_at'], [vs._point_uuid(legacy)])
        buffer = Path(self.data_directory.name) / 'sync.jsonl'
        buffer.write_text('\n'.join(stream_export_lines('default')))
        with patch.object(device, 'current', return_value=B):
            stats = process_import_buffer(str(buffer), 'received')
        self.assertEqual(stats['memories']['inserted'], 3)
        self.assertEqual(self.payload(kept, 'received')['timestamp'], OCTOBER)
        self.assertEqual(self.payload(relayed, 'received')['timestamp'], OCTOBER)
        self.assertEqual(self.payload(legacy, 'received')['timestamp'], OCTOBER)
        self.assertEqual(self.payload(legacy, 'received')['recorded_at'], OCTOBER)


class Store(unittest.TestCase):
    """An in-memory store, a data folder and this device's identity."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(kg._close_all)  # Windows cannot delete an open database
        self.data = Path(self.temp.name) / 'data'
        self.data.mkdir()
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': 'default',
                                      'IMPRINT_LLM_TAGS': '0', 'IMPRINT_REDACT_PRIVACY_FILTER': 'false'})
        env.start(); self.addCleanup(env.stop)
        for key in ('IMPRINT_UPKEEP_BACKGROUND', 'IMPRINT_INGEST_DATA_FILES', 'IMPRINT_INGEST_DATA_FILE_MIN_KB'):
            os.environ.pop(key, None)
        self.client = QdrantClient(':memory:')
        self.addCleanup(self.client.close)
        for item in (patch.object(vs, '_get_client', return_value=self.client),
                     patch.object(vs, '_wal_log'),
                     patch.object(self.client, 'create_payload_index'),
                     patch.object(config, 'EMBEDDING_DIM', 3),
                     patch('imprint.embeddings.embed_documents_batch', side_effect=lambda xs, **_: [[1., 0., 0.] for _ in xs]),
                     patch('imprint.embeddings.embed_document', return_value=[1., 0., 0.]),
                     patch('imprint.embeddings.default_batch_size', return_value=8),
                     patch('imprint.tagger.derive_zero_shot', return_value=[]),
                     patch('imprint.tagger.build_payload_tags', return_value={}),
                     patch.object(upkeep, '_lower_priority', side_effect=AssertionError('priority lowered in a test'))):
            item.start(); self.addCleanup(item.stop)
        vs._collections_ready.clear(); vs._id_caches.clear()
        self.addCleanup(vs._collections_ready.clear)
        self.addCleanup(vs._id_caches.clear)
        upkeep.reset(); self.addCleanup(upkeep.reset)
        self.me = device.current()['id']

    def paired(self):
        """As a device that paired with another: it may hold synced memories."""
        import sqlite3
        conn = sqlite3.connect(self.data / 'sync-pairs.sqlite3')
        with conn:
            conn.execute('CREATE TABLE pairs (id TEXT PRIMARY KEY, body TEXT NOT NULL)')
            conn.execute("INSERT INTO pairs VALUES ('p1', '{}')")
        conn.close()

    def run_upkeep(self, *args, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = upkeep.run(*args, **kwargs)
        return code, out.getvalue()

    def ledger(self, step, workspace='default'):
        return upkeep.read().get('workspaces', {}).get(workspace, {}).get(step, {})


class ProvisionalVectorTests(Store):
    def setUp(self):
        super().setUp()
        os.environ.pop('IMPRINT_SYNC_REEMBED_RECEIVED', None)
        self.enterContext(patch.object(config, 'sibling_identity', return_value='sibling'))

    def receive(self, count=1, prefix='note'):
        vs.store_batch_precomputed([
            {'content': f'{prefix} {i}', 'chunk_index': i, 'embedding_identity': 'sibling', 'vector': [0., 1., 0.]}
            for i in range(count)])

    def test_due_without_opening_the_store_and_disabled_until_switched_back_on(self):
        step = ('default', 'provisional-vectors')
        self.assertNotIn(step, upkeep.due(fresh=True))
        with patch.dict(os.environ, {'IMPRINT_SYNC_REEMBED_RECEIVED': 'false'}):
            self.receive()
            self.assertNotIn(step, upkeep.due(fresh=True))
            self.assertEqual(self.run_upkeep()[0], 0)
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')) as client:
            self.assertIn(step, upkeep.due(fresh=True))
            client.assert_not_called()
        code, out = self.run_upkeep(dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn('would re-embed 1', out)
        self.assertIn(step, upkeep.due(fresh=True))
        before, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(before['_vector'], [0., 1., 0.])
        self.assertIs(before.pop('vector_provisional'), True)
        self.assertEqual(before.pop('vector_identity'), 'sibling')
        with patch('imprint.embeddings.embed_documents_batch', return_value=[[1., 0., 0.]]) as embed:
            code, out = self.run_upkeep()
            self.assertEqual(code, 0, out)
            embed.assert_called_once_with(['note 0'])
        after, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(after.pop('received_identity'), 'sibling')
        self.assertEqual(base64.b64decode(after.pop('received_vector')), struct.pack('<3e', 0., 1., 0.))
        self.assertEqual(after, {**before, '_vector': [1., 0., 0.]})
        self.assertNotIn(step, upkeep.due(fresh=True))
        self.receive(prefix='later')
        self.assertIn(step, upkeep.due())

    def test_upkeep_keeps_only_the_sibling_vector_until_force_reindex(self):
        vs.store_batch_precomputed([
            {'content': 'fractional', 'chunk_index': 0, 'embedding_identity': 'sibling', 'vector': [-.6, .8, 0.]},
            {'content': 'other', 'chunk_index': 1, 'embedding_identity': 'sibling', 'vector': [0., 0., 1.]}])
        client, coll = vs._ensure_collection()
        other = vs._make_id('other', '', '', 1)
        client.set_payload(coll, {'vector_identity': 'unrelated'}, [vs._point_uuid(other)])
        self.assertEqual(self.run_upkeep()[0], 0)
        points = {p['content']: p for p in vs._scroll_all(True, with_vectors=True)}
        self.assertNotIn('received_vector', points['other'])
        self.assertNotIn('received_identity', points['other'])
        stored = points['fractional']
        self.assertEqual(stored['received_identity'], 'sibling')
        self.assertEqual(base64.b64decode(stored['received_vector'], validate=True), struct.pack('<3e', -.6, .8, 0.))
        self.assertEqual(stored['_vector'], [1., 0., 0.])
        with patch('imprint.embeddings.embed_query', return_value=stored['_vector']):
            hits = vs.search('fractional', mode='semantic')
        self.assertEqual(len(hits), 2)
        # Without a query vector, search ranks by words alone.
        with patch('imprint.embeddings.embed_query', side_effect=RuntimeError('model unavailable')):
            words = vs.search('fractional')
        self.assertEqual([hit['content'] for hit in words], ['fractional'])
        for hit in hits + words:
            self.assertNotIn('received_vector', hit)
            self.assertNotIn('received_identity', hit)
        vs.store_batch([stored], force=True)
        local, = vs.retrieve_payloads([stored['_mid']], True)
        self.assertNotIn('received_vector', local)
        self.assertNotIn('received_identity', local)

    def test_search_and_store_finish_while_a_batch_is_still_embedding(self):
        # A batch can take most of a minute on a busy PC (ADR 0471).
        self.receive()
        embedding, go_on, answers = threading.Event(), threading.Event(), {}

        def slow(texts, **_):
            embedding.set()
            self.assertTrue(go_on.wait(30))
            return [[1., 0., 0.] for _ in texts]

        def use_memory():
            with patch('imprint.embeddings.embed_query', return_value=[0., 1., 0.]):
                answers['found'] = [hit['content'] for hit in vs.search('note 0', mode='semantic')]
            answers['stored'] = vs.store('written during the batch')

        with patch('imprint.embeddings.embed_documents_batch', side_effect=slow):
            upkeeping = threading.Thread(target=self.run_upkeep, daemon=True)
            upkeeping.start()
            try:
                self.assertTrue(embedding.wait(30))
                agent = threading.Thread(target=use_memory, daemon=True)
                agent.start()
                agent.join(20)
                self.assertFalse(agent.is_alive(), 'search or store waited for the batch')
            finally:
                go_on.set()
                upkeeping.join(30)
        self.assertIn('note 0', answers['found'])
        self.assertTrue(answers['stored'])
        self.assertNotIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))

    def test_a_queued_job_waits_for_one_memory_without_a_gpu(self):
        self.receive(3)
        with patch('imprint.embeddings.default_batch_size', return_value=1), \
                patch('imprint.embeddings.embed_documents_batch', return_value=[[1., 0., 0.]]) as embed:
            self.assertEqual(self.run_upkeep(stop=lambda: embed.called)[0], tag_backlog.YIELDED)
            self.assertEqual([len(call.args[0]) for call in embed.call_args_list], [1])
            self.assertEqual(self.run_upkeep()[0], 0)
            self.assertEqual([len(call.args[0]) for call in embed.call_args_list], [1, 1, 1])

    def test_a_queued_job_stops_the_pass_between_batches_and_it_resumes(self):
        self.receive(33)
        vs.store('local note')
        with patch('imprint.embeddings.embed_documents_batch',
                   side_effect=lambda texts: [[1., 0., 0.] for _ in texts]) as embed, \
                patch.object(upkeep.Pass, 'rest') as rest:
            code, out = self.run_upkeep(stop=lambda: embed.called)
            self.assertEqual(code, tag_backlog.YIELDED, out)
            rest.assert_called_once()
            self.assertIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))
            code, out = self.run_upkeep()
            self.assertEqual(code, 0, out)
        batches = [call.args[0] for call in embed.call_args_list]
        self.assertEqual([len(batch) for batch in batches], [8, 8, 8, 8, 1])
        self.assertCountEqual(sum(batches, []), [f'note {i}' for i in range(33)])
        self.assertNotIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))

    def test_an_import_during_the_last_batch_is_still_due(self):
        self.receive()

        def embed(texts):
            self.receive(prefix='during upkeep')
            return [[1., 0., 0.]]

        with patch('imprint.embeddings.embed_documents_batch', side_effect=embed):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))
        self.assertEqual(self.run_upkeep()[0], 0)
        self.assertNotIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))

    def test_an_unconfirmed_save_does_not_replace_the_received_vector(self):
        self.receive()
        with patch.object(self.client, 'batch_update_points', return_value=[]), \
                patch.object(self.client, 'update_vectors') as write:
            code, out = self.run_upkeep()
        self.assertEqual(code, 1, out)
        write.assert_not_called()
        point, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(point['vector_identity'], 'sibling')
        self.assertEqual(point['_vector'], [0., 1., 0.])
        self.assertNotIn('received_vector', point)

    def test_a_failed_vector_write_keeps_the_markers_for_retry(self):
        self.receive()
        with patch.object(self.client, 'update_vectors') as write:
            write.return_value.status = qm.UpdateStatus.ACKNOWLEDGED
            code, out = self.run_upkeep()
        self.assertEqual(code, 1, out)
        point, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(point['_vector'], [0., 1., 0.])
        self.assertEqual(point['vector_identity'], vs.REEMBEDDING)  # forwarded as unknown until the retry
        self.assertIs(point['vector_provisional'], True)
        self.assertIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))
        self.assertEqual(self.run_upkeep()[0], 0)
        retried, = vs._scroll_all(True)
        self.assertEqual(retried['received_identity'], 'sibling')
        self.assertEqual(base64.b64decode(retried['received_vector']), struct.pack('<3e', 0., 1., 0.))
        self.assertNotIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))

    def test_a_workspace_copy_gets_its_own_marker(self):
        from imprint import cli_migrate

        vs.store_batch_precomputed([{'content': 'copied note', 'project': 'p', 'embedding_identity': 'sibling',
                                     'vector': [0., 1., 0.]}])
        cli_migrate.migrate('default', 'other', project='p', copy=True)
        self.assertIn(('other', 'provisional-vectors'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        for workspace in ('default', 'other'):
            point, = vs._scroll_all(True, workspace, with_vectors=True)
            self.assertEqual(point['_vector'], [1., 0., 0.])
            self.assertNotIn('vector_identity', point)
            self.assertNotIn('vector_provisional', point)

    def test_interruption_after_vector_write_retries_marker_removal(self):
        from imprint import sync_ws
        self.receive()
        with patch.object(self.client, 'delete_payload', side_effect=TimeoutError('busy')):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        point, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(point['_vector'], [1., 0., 0.])
        self.assertIs(point['vector_provisional'], True)
        # This device's vector must not travel as the other runtime's: a peer
        # of that runtime would keep it as its own for good.
        self.assertEqual(sync_ws.memory_record(point, 'own')['embedding_identity'], vs.REEMBEDDING)
        forwarded = sync_ws.memory_record(point, 'own', peer_identity='sibling')
        self.assertEqual((forwarded['embedding_identity'], forwarded['vector']), ('sibling', [0., 1., 0.]))
        self.assertIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        point, = vs._scroll_all(True)
        self.assertNotIn('vector_identity', point)
        self.assertNotIn('vector_provisional', point)
        self.assertEqual(point['received_identity'], 'sibling')
        self.assertEqual(base64.b64decode(point['received_vector']), struct.pack('<3e', 0., 1., 0.))
        self.assertNotIn(('default', 'provisional-vectors'), upkeep.due(fresh=True))

    def test_retag_keeps_the_marker_and_force_reindex_removes_it(self):
        self.receive()
        point, = vs._scroll_all(True)
        vs.set_classifications(self.client, config.collection_name(), [(vs._point_uuid(point['_mid']), {}, 'note')])
        retagged, = vs._scroll_all(True)
        self.assertEqual(retagged['vector_identity'], 'sibling')
        self.assertIs(retagged['vector_provisional'], True)
        vs.store_batch([retagged], force=True)
        local, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(local['_mid'], point['_mid'])
        self.assertEqual(local['_vector'], [1., 0., 0.])
        self.assertNotIn('vector_identity', local)
        self.assertNotIn('vector_provisional', local)


class NoteJournalStepTests(Store):
    def legacy_note(self, content, source='', **extra):
        from imprint import qdrant_runner

        client, coll = vs._ensure_collection()
        (qdrant_runner._storage_dir() / 'collections' / coll).mkdir(parents=True, exist_ok=True)
        mid = vs._make_id(content, 'p', source)
        client.upsert(coll, [qm.PointStruct(
            id=vs._point_uuid(mid), vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'_mid': mid, 'content': content, 'project': 'p', 'source': source, **extra})])
        return mid

    def test_a_folder_whose_creation_stopped_settles_and_a_written_one_still_fails(self):
        from imprint import qdrant_runner

        for name in ('cut', 'damaged'):
            config.register_workspace(name)
        storage = qdrant_runner._storage_dir() / 'collections'
        cut = storage / config.collection_name('cut')
        (cut / '0').mkdir(parents=True)
        damaged = storage / config.collection_name('damaged')
        (damaged / '0' / 'wal').mkdir(parents=True)
        (damaged / '0' / 'wal' / 'open-1').write_bytes(b'x')
        with patch.object(qdrant_runner, 'DISABLE_SPAWN', False):
            code, out = self.run_upkeep()
        self.assertEqual(code, 1, out)
        self.assertIn(config.collection_name('damaged'), out)
        self.assertNotIn(config.collection_name('cut'), out)
        pending = upkeep.due(fresh=True)
        self.assertNotIn(('cut', 'note-journal'), pending)
        self.assertIn(('damaged', 'note-journal'), pending)
        # Upkeep leaves the folder to the next write, which sets it aside.
        self.assertTrue(cut.is_dir())

    def test_upgraded_store_resumes_then_recovers_legacy_notes(self):
        kept = self.legacy_note('A note saved before the upgrade.')
        raw = 'The old AWS access key is ' + 'AKIA' + 'IOSFODNN7EXAMPLE'
        clean = redact(raw)
        self.assertIn('[REDACTED:', clean)
        redacted = self.legacy_note(raw, received_identity='sibling', received_vector='old-secret-vector')
        self.legacy_note('A purged source must stay absent.', source='removed.md')
        self.legacy_note('A snapshot chunk has its own recovery path.', source_format=1)
        policy.exclude('removed.md', 'source', False, 'default')
        self.assertEqual(note_journal.count(), 0)
        with patch.object(upkeep, '_WRITE', 1), \
                patch('imprint.embeddings.embed_documents_batch', side_effect=AssertionError('backfill embedded')), \
                patch('imprint.embeddings.embed_document', side_effect=AssertionError('backfill embedded')):
            self.assertEqual(self.run_upkeep(dry_run=True)[0], 0)
            self.assertEqual(note_journal.count(), 0)
            self.assertEqual(upkeep.read(), {})
            polls = iter([False, True])
            self.assertEqual(self.run_upkeep(lambda: next(polls))[0], tag_backlog.YIELDED)
            self.assertIsNotNone(self.ledger('note-journal')['cursor'])
            self.assertNotIn('version', self.ledger('note-journal'))
            self.assertEqual(self.run_upkeep()[0], 0)
            rows = note_journal.all_payloads()
            self.assertEqual({row['mid'] for row in rows}, {kept, redacted})
            for row in rows:
                self.assertNotIn('received_vector', row['payload'])
                self.assertNotIn('received_identity', row['payload'])
            self.assertEqual(self.ledger('note-journal')['fixed'], 2)
            self.assertEqual(self.run_upkeep()[0], 0)
            self.assertEqual(note_journal.all_payloads(), rows)
            # If the ledger is lost, a fresh scan still leaves the journal intact.
            ledger = upkeep.read()
            del ledger['workspaces']['default']['note-journal']
            upkeep._write(ledger)
            self.assertEqual(self.run_upkeep()[0], 0)
            self.assertEqual(self.ledger('note-journal')['fixed'], 0)
            self.assertEqual(note_journal.all_payloads(), rows)
        self.assertEqual({row['payload']['content'] for row in rows},
                         {'A note saved before the upgrade.', clean})
        client, coll = vs._ensure_collection()
        client.delete_collection(coll)
        vs._collections_ready.discard(coll)
        with patch('imprint.queue_lock.acquire', return_value=3), patch('imprint.queue_lock.release'):
            self.assertEqual(cli_restore.restore_notes(apply=True)['restored'], 2)
        self.assertEqual({payload['_mid'] for payload in vs._scroll_all(['_mid'])},
                         {kept, vs._make_id(clean, 'p', '')})
        self.assertEqual({row['payload']['content'] for row in note_journal.all_payloads()},
                         {'A note saved before the upgrade.', clean})

    def test_deleted_or_scrubbed_note_is_not_backfilled_after_redaction(self):
        gone = self.legacy_note('A note deleted during backfill.')
        raw = 'The old AWS access key is ' + 'AKIA' + 'IOSFODNN7EXAMPLE'
        clean = redact(raw)
        old = self.legacy_note(raw)
        redactor = vs._redacted

        def interleave(records, workspace):
            result = redactor(records, workspace)
            vs.delete(gone)
            with patch.object(vs, '_redacted', redactor):
                cli_scrub.scrub(workspace, apply=True, record=False)
            return result

        with patch.object(vs, '_redacted', side_effect=interleave):
            self.assertEqual(self.run_upkeep()[0], 0)
        self.assertEqual([row['payload']['content'] for row in note_journal.all_payloads()], [clean])
        self.assertNotIn(old, {payload['_mid'] for payload in vs._scroll_all(['_mid'])})



class TimestampStepTests(Store):
    def setUp(self):
        super().setUp()
        self.paired()
        client, coll = vs._ensure_collection()
        now = time.time()
        peer = {'id': 'peer0001', 'name': 'peer', 'os': 'linux'}
        me = device.current()
        rows = {  # name: (recorded_device, recorded_at, timestamp)
            'late-1': (peer, OCTOBER, NOVEMBER), 'late-2': (peer, OCTOBER + 60, NOVEMBER),
            'late-3': (peer, OCTOBER + 120, NOVEMBER), 'on-time': (peer, OCTOBER, OCTOBER + 5),
            'mine': (me, OCTOBER, NOVEMBER), 'before-provenance': (None, None, NOVEMBER),
            # A peer whose clock runs a day ahead.
            'ahead': (peer, now + 86400, now + 2 * 86400),
        }
        client.upsert(coll, points=[qm.PointStruct(
            id=index + 1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'content': name, 'project': 'p', 'source': name, 'timestamp': stamp,
                     **({'recorded_device': origin} if origin else {}),
                     **({'recorded_at': recorded} if recorded else {})})
            for index, (name, (origin, recorded, stamp)) in enumerate(rows.items())])

    def stamps(self):
        client, coll = vs._ensure_collection()
        points, _ = client.scroll(coll, limit=100, with_payload=['content', 'timestamp'])
        return {p.payload['content']: p.payload['timestamp'] for p in points}

    def test_received_memories_take_back_their_origin_s_time_once(self):
        self.assertIn(('default', 'timestamps'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        stamps = self.stamps()
        self.assertEqual((stamps['late-1'], stamps['late-2'], stamps['late-3']), (OCTOBER, OCTOBER + 60, OCTOBER + 120))
        self.assertEqual(stamps['on-time'], OCTOBER + 5)       # within a minute: left alone
        self.assertEqual(stamps['mine'], NOVEMBER)             # recorded here
        self.assertEqual(stamps['before-provenance'], NOVEMBER)
        self.assertLessEqual(stamps['ahead'], time.time())      # a clock ahead never dates the future
        self.assertIn('4 memories from paired devices dated', out)
        self.assertEqual((self.ledger('timestamps')['version'], self.ledger('timestamps')['fixed']), (1, 4))
        self.assertNotIn(('default', 'timestamps'), upkeep.due(fresh=True))

    def test_it_resumes_where_a_queued_job_stopped_it(self):
        asked = []

        def stop():
            asked.append(1)
            return len(asked) == 2  # after the first page

        with patch.object(upkeep, '_PAGE', 2):
            code, _ = self.run_upkeep(stop)
            self.assertEqual(code, tag_backlog.YIELDED)
            cursor = self.ledger('timestamps')['cursor']
            self.assertIsNotNone(cursor)
            self.assertNotIn('version', self.ledger('timestamps'))
            # One page of two done: late-1 and late-2.
            self.assertEqual(sum(stamp == NOVEMBER for stamp in self.stamps().values()), 3)
            code, _ = self.run_upkeep()
        self.assertEqual(code, 0)
        self.assertEqual(self.ledger('timestamps')['fixed'], 4)
        self.assertEqual(self.stamps()['late-3'], OCTOBER + 120)

    def test_writes_go_in_small_requests(self):
        writes = []
        real = self.client.batch_update_points

        def counted(collection, operations, **options):
            writes.append(sum(len(op.set_payload.points) for op in operations))
            return real(collection, operations, **options)

        with patch.object(upkeep, '_WRITE', 2), patch.object(self.client, 'batch_update_points', side_effect=counted):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertEqual(writes, [2, 2])  # four memories to date, two per request
        self.assertEqual(self.ledger('timestamps')['fixed'], 4)

    def test_it_steps_aside_between_writes_and_passes_over_what_it_dated(self):
        asked = []
        with patch.object(upkeep, '_WRITE', 2):
            # Asked at the page's start, then before its second write.
            code, _ = self.run_upkeep(lambda: asked.append(1) or len(asked) == 2)
            self.assertEqual(code, tag_backlog.YIELDED)
            self.assertEqual(self.ledger('timestamps')['fixed'], 2)
            self.assertIsNone(self.ledger('timestamps').get('cursor'))  # the page is read again
            code, _ = self.run_upkeep()
        self.assertEqual(code, 0)
        self.assertEqual(self.ledger('timestamps')['fixed'], 4)
        stamps = self.stamps()
        self.assertEqual((stamps['late-1'], stamps['late-3']), (OCTOBER, OCTOBER + 120))

    def test_a_store_too_busy_to_answer_ends_the_run_and_only_repeated_timeouts_fail(self):
        import httpx
        from qdrant_client.http.exceptions import ResponseHandlingException

        def busy(workspace, entry, run):
            entry['cursor'] = 'half-way'
            run.save()
            raise ResponseHandlingException(httpx.ReadTimeout('timed out'))

        step = upkeep.Step('timestamps', 'a step the store is too busy for', upkeep._timestamps_due, busy)
        with patch.dict(upkeep._BY_NAME, {'timestamps': step}):
            for attempt in range(1, upkeep.TIMEOUTS_BEFORE_FAILING):
                code, out = self.run_upkeep()
                self.assertEqual(code, 0, out)
                self.assertIn('too busy to answer in time (timed out); the next idle run goes on', out)
                self.assertNotIn('failed', out)
                self.assertNotIn('data files', out)  # the run ends there
                self.assertEqual(self.ledger('timestamps')['timeouts'], attempt)
                self.assertEqual(self.ledger('timestamps')['cursor'], 'half-way')
            code, out = self.run_upkeep()
            self.assertEqual(code, 1)
            self.assertIn('failed: timed out', out)
        # A run that gets through starts the count again.
        through = upkeep.Step('timestamps', 'a step that gets through', upkeep._timestamps_due, lambda *_: True)
        with patch.dict(upkeep._BY_NAME, {'timestamps': through}):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertNotIn('timeouts', self.ledger('timestamps'))

    def test_other_errors_still_fail_at_once(self):
        def broken(workspace, entry, run):
            raise ValueError('no such field')

        step = upkeep.Step('timestamps', 'a broken step', upkeep._timestamps_due, broken)
        with patch.dict(upkeep._BY_NAME, {'timestamps': step}):
            code, out = self.run_upkeep()
        self.assertEqual(code, 1)
        self.assertIn('failed: no such field', out)
        self.assertNotIn('timeouts', self.ledger('timestamps'))

    def test_a_dry_run_changes_nothing(self):
        before = self.stamps()
        code, out = self.run_upkeep(dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn('would date 4 memories', out)
        self.assertEqual(self.stamps(), before)
        self.assertEqual(upkeep.read(), {})

    def test_a_workspace_without_a_collection_is_settled_without_creating_one(self):
        config.register_workspace('empty')
        self.assertIn(('empty', 'timestamps'), upkeep.due(fresh=True))
        self.run_upkeep()
        self.assertFalse(self.client.collection_exists(config.collection_name('empty')))
        self.assertEqual(upkeep.due(fresh=True), [])


class OriginStepTests(Store):
    """Memories stored before write-path origin was stamped get one (ADR 0372)."""

    LEGACY = {  # content: (payload without origin, the origin upkeep derives)
        'note': ({'type': 'decision'}, 'agent-store'),
        'chat': ({'source_type': 'conversation', 'source': 'conversation/abc'}, 'learned'),
        'file': ({'source_type': 'file', 'source': 'app/main.py'}, 'indexed'),
        'page': ({'source_type': 'url', 'source': 'https://example.com'}, 'agent-ingest'),
        'profile': ({'source': 'profile/app'}, 'model-summary'),
    }

    def setUp(self):
        super().setUp()
        client, coll = vs._ensure_collection()
        client.upsert(coll, points=[qm.PointStruct(
            id=index + 1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'content': name, 'project': 'p', **payload})
            for index, (name, (payload, _)) in enumerate(self.LEGACY.items())] + [qm.PointStruct(
            id=99, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'content': 'kept', 'project': 'p', 'origin': 'sync-legacy'})])
        # Written to by a release before origins were stamped.
        (self.data / 'wal.jsonl').write_text('{"ts": 1, "op": "store_batch", "count": 6}\n', encoding='utf-8')

    def origins(self):
        client, coll = vs._ensure_collection()
        points, _ = client.scroll(coll, limit=100, with_payload=['content', 'origin'])
        return {p.payload['content']: p.payload.get('origin') for p in points}

    def test_memories_without_an_origin_get_the_one_their_fields_give_once(self):
        self.assertIn(('default', 'origins'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.origins(), {**{name: derived for name, (_, derived) in self.LEGACY.items()},
                                          'kept': 'sync-legacy'})
        self.assertIn('5 memories stamped with write-path origin', out)
        self.assertEqual((self.ledger('origins')['version'], self.ledger('origins')['fixed']), (1, 5))
        self.assertNotIn(('default', 'origins'), upkeep.due(fresh=True))

    def assert_origins_due_without_store(self, workspace):
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')) as client, \
                patch.object(vs, '_ensure_collection', side_effect=AssertionError('store reached')) as collection:
            self.assertIn((workspace, 'origins'), upkeep.due(fresh=True))
        client.assert_not_called()
        collection.assert_not_called()

    def test_migrated_workspace_is_due_and_stamped(self):
        from imprint import cli_migrate

        with patch.object(vs, '_wal_log', wraps=_write_log):
            cli_migrate.migrate('default', 'migrated', project='p', copy=True, batch_size=2)
        self.assert_origins_due_without_store('migrated')
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        points, _ = self.client.scroll(config.collection_name('migrated'), limit=100)
        self.assertEqual({p.payload['content']: p.payload.get('origin') for p in points},
                         {**{name: derived for name, (_, derived) in self.LEGACY.items()}, 'kept': 'sync-legacy'})

    def test_snapshot_import_without_archive_is_due_and_stamped(self):
        from imprint import cli_sync

        config.register_workspace('restored')
        source = self.data / 'bundle'
        source.mkdir()
        (source / 'qdrant.snapshot').touch()
        (source / 'manifest.json').write_text(json.dumps({'embedding_identity': config.embedding_identity()}))

        def recover(*, collection_name, location):
            self.client.upsert(collection_name, points=[qm.PointStruct(
                id=1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
                payload={'content': 'legacy snapshot note', 'type': 'decision',
                         'vector_provisional': True, 'vector_identity': 'sibling'})])

        with patch.object(self.client, 'recover_snapshot', side_effect=recover), \
                patch.object(vs, '_wal_log', wraps=_write_log):
            cli_sync.import_snapshot(source, workspace='restored')
        self.assert_origins_due_without_store('restored')
        self.assertIn(('restored', 'provisional-vectors'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        [point] = self.client.retrieve(config.collection_name('restored'), [1], with_payload=True)
        self.assertEqual(point.payload['origin'], 'agent-store')
        self.assertNotIn('vector_provisional', point.payload)
        self.assertNotIn('vector_identity', point.payload)

    def test_snapshot_head_without_a_write_log_can_make_origins_due(self):
        with ss._db() as conn:
            conn.execute('INSERT INTO heads VALUES (?, ?, ?, ?, ?, ?, ?)',
                         ('archived', 'p', 'p/old.txt', 'v1', 1, '{}', b''))
        config.register_workspace('archived')
        config.register_workspace('fresh')
        self.assertFalse(config.wal_path('archived').exists())
        self.assert_origins_due_without_store('archived')
        self.assertNotIn(('fresh', 'origins'), upkeep.due(fresh=True))

    def test_writes_go_in_small_requests_and_it_steps_aside_between_them(self):
        writes = []
        real = self.client.batch_update_points

        def counted(collection, operations, **options):
            writes.append(sum(len(op.set_payload.points) for op in operations))
            return real(collection, operations, **options)

        asked = []
        with patch.object(upkeep, '_WRITE', 2), patch.object(self.client, 'batch_update_points', side_effect=counted):
            # Asked at the page's start, then before its second write.
            code, _ = self.run_upkeep(lambda: asked.append(1) or len(asked) == 2)
            self.assertEqual(code, tag_backlog.YIELDED)
            self.assertEqual(writes, [2])
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertEqual(writes, [2, 2, 1])  # the stamped two no longer match when the page is read again
        self.assertEqual(self.ledger('origins')['fixed'], 5)
        self.assertNotIn(None, self.origins().values())

    def test_a_workspace_without_a_collection_is_settled_without_creating_one(self):
        config.register_workspace('empty')
        (self.data / 'wal_empty.jsonl').write_text('{"ts": 1, "op": "store", "count": 1}\n', encoding='utf-8')
        self.assertIn(('empty', 'origins'), upkeep.due(fresh=True))
        self.run_upkeep()
        self.assertFalse(self.client.collection_exists(config.collection_name('empty')))
        self.assertNotIn(('empty', 'origins'), upkeep.due(fresh=True))


def records(n):
    return json.dumps([{'id': i, 'room': f'Room {i}', 'polygon': [[i, 0], [i + 1, 0], [i + 1, 1], [i, 1]],
                        'tags': ['floor', 'import', 'fixture']} for i in range(n)], indent=2)


class DataFileStepTests(Store):
    def setUp(self):
        super().setUp()
        self.folder = Path(self.temp.name) / 'app'
        (self.folder / 'fixtures').mkdir(parents=True)
        (self.folder / 'fixtures' / 'plan.json').write_text(records(300), encoding='utf-8')
        (self.folder / 'small.json').write_text('{"name": "app"}', encoding='utf-8')
        (self.folder / 'main.py').write_text('def main():\n    return 1\n', encoding='utf-8')
        # Indexed by a release that kept data files as record chunks.
        self.index(imprint_ingest_data_files='records')
        self.source = 'app/fixtures/plan.json'

    def index(self, **env):
        from imprint import cli_index
        with patch('sys.argv', ['index', str(self.folder), f'{self.folder}:app']), \
                patch.dict(os.environ, {key.upper(): value for key, value in env.items()}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli_index.main(command='ingest')

    def chunks(self, source):
        _, coll = vs._ensure_collection()
        rows, _ = self.client.scroll(coll, scroll_filter=qm.Filter(must=[
            qm.FieldCondition(key='source', match=qm.MatchValue(value=source))]), limit=1000)
        return rows

    def head(self, source):
        return next(h for h in ss.list_files() if h['source'] == source)

    def test_a_data_file_held_as_records_is_kept_whole_without_a_refresh(self):
        before = len(self.chunks(self.source))
        self.assertGreater(before, 3)
        text = (self.folder / 'fixtures' / 'plan.json').read_bytes().decode('utf-8')
        self.assertIn(('default', 'data-files'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        after = self.chunks(self.source)
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0].payload['doc_metadata']['data_file']['reason'], 'fixtures')
        self.assertEqual(self.head(self.source)['data_format'], 'json')
        self.assertEqual(ss.get(self.source, 'app')['text'], text)  # restorable byte for byte
        self.assertIn(f'{self.source}: {before:,} chunks -> 1, kept whole', out)
        # Small data files and code stay as they were.
        self.assertEqual(self.head('app/small.json')['data_format'], '')
        self.assertTrue(self.chunks('app/main.py'))
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_dry_run_names_the_files_and_changes_nothing(self):
        before = len(self.chunks(self.source))
        code, out = self.run_upkeep(dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn(f'would keep whole: {self.source} ({before:,} chunks now)', out)
        self.assertEqual(len(self.chunks(self.source)), before)
        self.assertEqual(upkeep.read(), {})

    def test_a_file_in_a_stopped_wsl_distribution_waits_for_it(self):
        before = len(self.chunks(self.source))
        with patch.object(upkeep, '_distribution', return_value='Ubuntu-26.04'), \
                patch.object(upkeep, '_running', return_value=set()):
            code, out = self.run_upkeep()
            self.assertEqual(code, 0)
            self.assertEqual(len(self.chunks(self.source)), before)
            self.assertIn('wait until WSL runs it', out)
            self.assertEqual(self.ledger('data-files')['waiting'], ['Ubuntu-26.04'])
            self.assertNotIn(('default', 'data-files'), upkeep.due(fresh=True))
        with patch.object(upkeep, '_distribution', return_value='Ubuntu-26.04'), \
                patch.object(upkeep, '_running', return_value={'ubuntu-26.04'}):
            self.assertIn(('default', 'data-files'), upkeep.due(fresh=True))
            self.run_upkeep()
        self.assertEqual(len(self.chunks(self.source)), 1)

    def test_a_file_gone_from_disk_is_left_alone_and_tried_again_after_a_week(self):
        before = len(self.chunks(self.source))
        (self.folder / 'fixtures' / 'plan.json').unlink()
        code, out = self.run_upkeep()
        self.assertEqual(code, 0)
        self.assertIn('left as it is', out)
        self.assertEqual(len(self.chunks(self.source)), before)
        self.assertIn('not on disk', self.ledger('data-files')['skipped'][self.source]['why'])
        self.assertEqual(upkeep.due(fresh=True), [])
        later = time.time() + (upkeep.RETRY_DAYS + 1) * 86400
        with patch('imprint.upkeep.time.time', return_value=later):
            self.assertIn(('default', 'data-files'), upkeep.due(fresh=True))

    def test_an_expired_retry_without_a_candidate_does_not_restart_the_worker_forever(self):
        (self.folder / 'fixtures' / 'plan.json').unlink()
        self.run_upkeep()
        self.assertIn(self.source, self.ledger('data-files')['skipped'])
        later = time.time() + (upkeep.RETRY_DAYS + 1) * 86400
        with patch('imprint.upkeep.time.time', return_value=later), patch.object(device, 'current', return_value=B):
            self.assertIn(('default', 'data-files'), upkeep.due(fresh=True))
            self.run_upkeep()
            self.assertNotIn(('default', 'data-files'), upkeep.due(fresh=True))
            self.assertNotIn(self.source, self.ledger('data-files')['skipped'])

    def test_lowering_the_size_setting_looks_again(self):
        self.run_upkeep()
        self.assertEqual(upkeep.due(fresh=True), [])
        with patch.dict(os.environ, {'IMPRINT_INGEST_DATA_FILE_MIN_KB': '1'}):
            self.assertIn(('default', 'data-files'), upkeep.due(fresh=True))

    def test_another_device_s_files_are_left_to_it(self):
        with patch.object(device, 'current', return_value=B):
            upkeep.reset()
            code, out = self.run_upkeep()
        self.assertEqual(code, 0)
        self.assertGreater(len(self.chunks(self.source)), 1)
        self.assertNotIn('chunks ->', out)


class BackgroundTests(Store):
    def setUp(self):
        super().setUp()
        self.paired()
        queue._init_db()
        queue._pending_cache.update(at=0.0, value=None, organize_at=0.0, upkeep_at=0.0)
        self.addCleanup(queue._pending_cache.update, at=0.0, value=None, organize_at=0.0, upkeep_at=0.0)

    def test_the_idle_slot_runs_upkeep_last_and_counts_it_as_work(self):
        vs._ensure_collection()
        with patch.object(tag_backlog, 'deferring', return_value=False), \
                patch.object(queue, 'foreground_waiting', return_value=False), \
                patch.object(queue, '_organizing', return_value=False):
            self.assertEqual(queue._work_total(), 1)  # timestamps, once; no data file is indexed
            state = queue.background_state()
            self.assertEqual((state['enabled'], state['upkeep']), (True, {'enabled': True, 'due': 1}))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tag_backlog._upkeep(), 0)
            upkeep.reset()
            self.assertEqual(queue._work_total(), 0)
        with patch.dict(os.environ, {'IMPRINT_UPKEEP_BACKGROUND': 'false'}):
            self.assertEqual(upkeep.due_count(), 0)
            self.assertEqual(tag_backlog._upkeep(), 0)

    def test_it_steps_aside_for_a_queued_job_and_rests_between_pieces(self):
        vs._ensure_collection()
        with patch.object(queue, 'foreground_waiting', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(tag_backlog._upkeep(), tag_backlog.YIELDED)
        run = upkeep.Pass(lambda: False, background=True)
        started = time.monotonic()
        run.rest(0.2)
        self.assertGreaterEqual(time.monotonic() - started, 0.19)
        self.assertLess(time.monotonic() - started, 1.0)
        foreground = upkeep.Pass(lambda: False)
        started = time.monotonic()
        foreground.rest(5)
        self.assertLess(time.monotonic() - started, 0.1)

    def test_its_share_of_a_run_ends_it_and_the_next_goes_on(self):
        vs._ensure_collection()
        def out_of_time(workspace, entry, run):
            # The share runs out while this step works. (Python 3.12's
            # monotonic clock on Windows ticks every ~16 ms, so a tiny
            # budget alone may not have passed yet.)
            run.deadline = time.monotonic() - 1
            return not run.halt()

        step = upkeep.Step('timestamps', 'a step that never finishes', upkeep._timestamps_due, out_of_time)
        with patch.dict(upkeep._BY_NAME, {'timestamps': step}), patch.object(upkeep.time, 'sleep'):
            code, out = self.run_upkeep(budget=600, background=True)
        self.assertEqual(code, 0)
        self.assertIn('next idle run goes on', out)
        self.assertNotIn('data files', out)  # the rest waits for the next run

    def test_only_the_job_s_own_process_lowers_its_priority(self):
        vs._ensure_collection()
        with patch.object(upkeep, '_lower_priority') as lowered, contextlib.redirect_stdout(io.StringIO()), \
                patch.object(queue, 'foreground_waiting', return_value=False):
            tag_backlog._upkeep()
            lowered.assert_not_called()
            upkeep.reset()
            config.register_workspace('second')
            with patch.object(tag_backlog, '_JOB_PROCESS', True):
                tag_backlog._upkeep()
            lowered.assert_called_once()

    def test_checking_what_is_due_never_reaches_the_store(self):
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')), \
                patch.object(vs, '_ensure_collection', side_effect=AssertionError('store reached')):
            self.assertEqual(upkeep.due(fresh=True), [('default', 'timestamps')])

    def test_a_fresh_store_has_nothing_due(self):
        import sqlite3
        conn = sqlite3.connect(self.data / 'sync-pairs.sqlite3')
        with conn:
            conn.execute('DELETE FROM pairs')  # forgotten, or created empty by the API
        conn.close()
        upkeep._wal_scan.clear()
        self.assertEqual(upkeep.due(fresh=True), [])
        self.assertEqual(queue._work_total(), 0)
        # An unpaired device that received a share-code sync says so in its write log.
        # A store written to may hold memories from before origins were
        # stamped (ADR 0372); dating back still needs a sync import.
        (self.data / 'wal.jsonl').write_text('{"ts": 1, "op": "store", "count": 1}\n', encoding='utf-8')
        self.assertEqual(upkeep.due(fresh=True), [('default', 'origins'), ('default', 'note-journal')])
        with open(self.data / 'wal.jsonl', 'a', encoding='utf-8') as log:
            log.write('{"ts": 2, "op": "store_batch_precomputed", "count": 3}\n')
        self.assertEqual(upkeep.due(fresh=True),
                         [('default', 'timestamps'), ('default', 'origins'), ('default', 'note-journal')])


class BoardProjectStepTests(Store):
    """Tasks stored with a folder as their project take the name of the
    project it holds (ADR 0226)."""

    def folder_task(self, folder, task=None):
        """A Task whose project is a folder, as agents stored them before
        names were checked."""
        from imprint import tasks
        from imprint.tasks import store
        task = task or tasks.create('Send mail', project='placeholder', workspace='default')['id']
        with store._writing('default') as conn:
            uid = store._uid(conn, task)
            store._append(conn, uid, 'edited', {'project': folder}, tasks.actors._actor(None))
            store._project(conn, uid)
        return task

    def test_a_folder_project_takes_its_name_once_as_imprint_without_reaching_the_store(self):
        from imprint import tasks
        task = self.folder_task('/home/alex/code/gdpr-web-compliance')
        named = tasks.create('Already named', project='gdpr-web-compliance', workspace='default')['id']
        self.assertEqual(upkeep.due(fresh=True), [('default', 'board-projects')])
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')):
            code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertEqual(tasks.get(task, workspace='default')['project'], 'gdpr-web-compliance')
        self.assertEqual(tasks.history(task, workspace='default')[-1]['actor'], 'system')
        self.assertEqual(len(tasks.history(named, workspace='default')), 1)
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_dry_run_names_the_project_and_changes_nothing(self):
        from imprint import tasks
        task = self.folder_task('/home/alex/code/gdpr-web-compliance')
        code, out = self.run_upkeep(dry_run=True)
        self.assertIn(f"would name {task}'s project gdpr-web-compliance", out)
        self.assertEqual(tasks.get(task, workspace='default')['project'], '/home/alex/code/gdpr-web-compliance')

    def test_a_folder_this_device_cannot_name_waits_a_week_or_until_the_project_changes(self):
        from imprint import tasks
        with tempfile.TemporaryDirectory() as plain:  # no manifest, and not a code folder in a home
            task = self.folder_task(plain)
            code, out = self.run_upkeep()
            self.assertIn('no project found', out)
            self.assertEqual(tasks.get(task, workspace='default')['project'], plain)
            self.assertEqual(upkeep.due(fresh=True), [])
            later = time.time() + (upkeep.RETRY_DAYS + 1) * 86400
            with patch.object(upkeep.time, 'time', return_value=later):
                self.assertEqual(upkeep.due(fresh=True), [('default', 'board-projects')])
            self.folder_task(os.path.join(plain, 'elsewhere'), task)
            self.assertEqual(upkeep.due(fresh=True), [('default', 'board-projects')])


class OrphanHeadStepTests(Store):
    """Snapshot heads an interrupted move or purge leaves without chunks
    are removed, and a purged source's head never leaves for a peer."""

    def setUp(self):
        super().setUp()
        self.addCleanup(kg._close_all)
        self.folder = Path(self.temp.name) / 'app'
        self.folder.mkdir()
        (self.folder / 'main.py').write_text('def main():\n    return "the moved file"\n' * 12, encoding='utf-8')
        (self.folder / 'notes.md').write_text('Design notes nobody should read again.\n\n' * 12, encoding='utf-8')
        self.index('ingest')
        self.code, self.notes = 'app/main.py', 'app/notes.md'

    def index(self, command):
        """Ingest or refresh the folder; returns how many sources it indexed."""
        from imprint import cli_index
        with patch('sys.argv', [command, str(self.folder), f'{self.folder}:app']), \
                patch.object(vs, 'replace_source', wraps=vs.replace_source) as replaced, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli_index.main(command=command)
        return replaced.call_count

    def projects_of(self, source):
        return [head['project'] for head in ss.list_files() if head['source'] == source]

    def chunks(self, source):
        return DataFileStepTests.chunks(self, source)

    def exported(self):
        """The sources whose snapshots an export sends."""
        blobs = {}
        for frame in ss.export_parts('default'):
            blobs.setdefault(frame['transfer'], []).append(base64.b64decode(frame['data']))
        return {json.loads(zlib.decompress(b''.join(parts)))['metadata']['source'] for parts in blobs.values()}

    def interrupted(self, function, *args, **kwargs):
        """``function`` stopped where it would remove a snapshot head."""
        with patch.object(ss, 'remove', side_effect=RuntimeError('interrupted')), \
                self.assertRaisesRegex(RuntimeError, 'interrupted'):
            function(*args, **kwargs)

    def move(self):
        """A move of main.py stopped after it published the moved head."""
        from imprint import projects
        self.interrupted(projects.move, 'app', 'moved', [self.code], apply=True)
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])

    def purge(self, target, **options):
        """A purge stopped after it deleted the chunks."""
        from imprint import purge
        self.interrupted(purge.purge, target, apply=True, **options)

    def test_after_an_interrupted_move_one_pass_leaves_one_head_and_refresh_does_not_index_again(self):
        self.move()
        with self.assertRaisesRegex(ValueError, 'multiple projects'):
            ss.get(self.code)
        self.assertIn(('default', 'orphan-heads'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(f'removed the snapshot of {self.code} in app: its chunks are in moved', out)
        self.assertEqual(self.projects_of(self.code), ['moved'])
        self.assertEqual(ss.get(self.code)['metadata']['project'], 'moved')
        self.assertTrue(ss.integrity(ss.get(self.code))['complete'])
        self.assertEqual(self.index('refresh'), 0)
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_refresh_after_an_interrupted_move_indexes_the_source_once_not_every_time(self):
        self.move()
        self.assertEqual(self.index('refresh'), 1)
        self.assertEqual(self.projects_of(self.code), ['moved'])
        self.assertEqual(self.index('refresh'), 0)

    def test_after_an_interrupted_purge_one_pass_removes_the_head_and_sync_never_sends_it(self):
        from imprint import sync_delta
        self.purge(self.notes, kind='source')
        self.assertEqual(self.chunks(self.notes), [])
        self.assertIsNotNone(ss.get(self.notes, 'app'))  # readable here until upkeep runs
        key = sync_delta._source_key({'project': 'app', 'source': self.notes})
        offered = sync_delta.manifest('default')['sources']
        self.assertNotIn(key, offered)
        self.assertIn(sync_delta._source_key({'project': 'app', 'source': self.code}), offered)
        self.assertEqual(list(sync_delta.export_chunks('default', {'sources': [key]})), [])
        self.assertEqual(self.exported(), {self.code})
        self.assertIn(('default', 'orphan-heads'), upkeep.due(fresh=True))
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(f'removed the snapshot of {self.notes} in app: its source was purged', out)
        self.assertIsNone(ss.get(self.notes, 'app'))
        self.assertIsNotNone(ss.get(self.code, 'app'))
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_folder_purge_interrupted_leaves_heads_one_pass_removes(self):
        self.purge(str(self.folder), kind='path')
        self.assertEqual(len(ss.list_files()), 2)
        self.assertEqual(self.exported(), set())
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertEqual(ss.list_files(), [])

    def test_a_purged_source_that_still_has_chunks_keeps_its_head_but_is_never_sent(self):
        from imprint import workspace_policy as policy
        policy.exclude(self.notes, 'source', False, 'default')  # a purge stopped before deleting chunks
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertIn(f'{self.notes} in app is excluded but still has', out)
        self.assertIsNotNone(ss.get(self.notes, 'app'))
        self.assertTrue(self.chunks(self.notes))
        self.assertEqual(self.exported(), {self.code})
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_head_marked_missing_or_without_a_live_head_beside_it_stays(self):
        # Beside a live head, one marked missing from disk keeps its snapshot (ADR 0196).
        self.move()
        ss.mark_missing(self.code, 'app')
        # A paired device's copy of a file gone from its disk arrives unmarked
        # and without chunks; here no head of that source has chunks either.
        ss.publish(ss.rehome(ss.get(self.notes, 'app'), 'peer'))
        vs.delete_by_source(self.notes, project='app', keep_snapshot=True)
        ss.unmark_missing(self.notes, 'app')
        self.assertEqual(self.chunks(self.notes), [])
        code, out = self.run_upkeep()
        self.assertEqual(code, 0, out)
        self.assertNotIn('removed', out)
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])
        self.assertEqual(self.projects_of(self.notes), ['app', 'peer'])
        self.assertEqual(upkeep.due(fresh=True), [])

    def test_a_refresh_keeps_a_head_under_another_project_that_chunks_still_back(self):
        self.move()
        client, coll = vs._ensure_collection()
        (point,) = client.retrieve(coll, [self.chunks(self.code)[0].id], with_vectors=True)
        client.upsert(coll, [qm.PointStruct(id=str(uuid.uuid4()), vector=point.vector,
                                            payload={**point.payload, 'project': 'app'})])
        self.assertEqual(vs.source_chunk_count('app', self.code), 1)
        self.assertEqual(self.index('refresh'), 1)  # indexes it again under moved
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])

    def test_replacing_a_source_keeps_a_head_marked_missing_under_another_project(self):
        # Refresh clears the mark of a file it finds on disk first; any other
        # replacement of the source keeps a head that is gone from disk (ADR 0196).
        self.move()
        ss.mark_missing(self.code, 'app')
        client, coll = vs._ensure_collection()
        vs._drop_stale_heads(client, coll, self.code, 'moved', 'default')
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])
        ss.unmark_missing(self.code, 'app')
        vs._drop_stale_heads(client, coll, self.code, 'moved', 'default')
        self.assertEqual(self.projects_of(self.code), ['moved'])

    def test_a_paired_devices_head_under_a_purged_folder_keeps_syncing(self):
        from imprint import sync_delta
        from imprint import workspace_policy as policy
        # The peer's copy names a path under the purged folder, on its own disk.
        self.assertTrue(ss.publish(ss.rehome(ss.get(self.code, 'app'), 'peer'), imported=True))
        policy.exclude(str(self.folder), 'path', True, 'default')
        offered = sync_delta.manifest('default')['sources']
        self.assertIn(sync_delta._source_key({'project': 'peer', 'source': self.code}), offered)
        self.assertNotIn(sync_delta._source_key({'project': 'app', 'source': self.code}), offered)
        self.assertEqual(self.exported(), {self.code})  # the peer's head only
        self.assertEqual(len([h for h in ss.list_files() if h['project'] == 'app']), 2)

    def test_a_chunk_stored_without_a_project_backs_the_empty_project_s_head(self):
        client, coll = vs._ensure_collection()
        ids = [point.id for point in self.chunks(self.notes)]
        client.delete_payload(coll, ['project'], points=ids)
        self.assertEqual(vs.source_chunk_count('', self.notes), len(ids))
        self.assertEqual(vs.source_chunk_count('app', self.notes), 0)

    def test_a_head_published_since_the_check_stays(self):
        self.move()
        (stale,) = [head for head in ss.heads_of(self.code) if head['project'] == 'app']
        self.assertFalse(ss.discard({**stale, 'version': 'another'}, forget_associations=False))
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])
        self.assertTrue(ss.discard(stale, forget_associations=False))
        self.assertEqual(self.projects_of(self.code), ['moved'])

    def test_a_dry_run_names_the_heads_and_changes_nothing(self):
        self.move()
        code, out = self.run_upkeep(dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn(f'would remove the snapshot of {self.code} in app', out)
        self.assertEqual(self.projects_of(self.code), ['app', 'moved'])
        self.assertIn(('default', 'orphan-heads'), upkeep.due(fresh=True))

    def test_checking_what_is_due_never_reaches_the_store(self):
        self.move()
        self.purge(self.notes, kind='source')
        with patch.object(vs, '_get_client', side_effect=AssertionError('store reached')), \
                patch.object(vs, '_ensure_collection', side_effect=AssertionError('store reached')):
            self.assertEqual(upkeep.due(fresh=True), [('default', 'origins'), ('default', 'orphan-heads')])


class CommandTests(unittest.TestCase):
    def test_the_dashboard_queues_it_with_its_dry_run(self):
        from imprint import commands
        self.assertIn('upkeep', commands.ALLOWED)
        self.assertEqual(queue.build_command_args('upkeep', {'dry_run': True}), ['--dry-run'])
        self.assertEqual(queue.build_command_args('upkeep', {}), [])

    def test_the_cli_refuses_unknown_arguments(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(upkeep.main(['--force']), 2)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(upkeep.main(['--help']), 0)
        self.assertIn('istaryo upkeep [--dry-run]', out.getvalue())


if __name__ == '__main__':
    unittest.main()
