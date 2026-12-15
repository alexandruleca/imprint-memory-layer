"""Stored notes are journaled outside Qdrant (ADR 0399)."""
from __future__ import annotations

import json
import sqlite3
import time
import unittest
from contextlib import contextmanager, closing
from types import SimpleNamespace
from unittest.mock import Mock, patch

from httpx import Headers
from qdrant_client import models as qm
from qdrant_client.http.exceptions import UnexpectedResponse

import test_indexing_retrieval as indexing
from imprint import cli_restore, cli_scrub, config, note_journal, projects, purge, vectorstore as vs
from imprint import source_memory as sm, source_snapshots as ss
from imprint import workspace_policy as policy


class NoteJournalTests(indexing.StorageTests):
    def test_store_journals_a_note_and_replace_source_does_not(self):
        mid = vs.store('We keep notes outside the vector index.', project='p', type='decision')
        rows = note_journal.all_payloads()
        self.assertEqual([row['mid'] for row in rows], [mid])
        self.assertEqual(rows[0]['payload']['content'], 'We keep notes outside the vector index.')
        self.assertEqual(rows[0]['embedding_identity'], config.embedding_identity())

        client, coll = vs._ensure_collection()
        chunk_mid = 'c' * 16
        vs._persist_points(client, coll, [qm.PointStruct(
            id=vs._point_uuid(chunk_mid),
            vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'_mid': chunk_mid, 'content': 'chunk one', 'project': 'p', 'source': 'p/a.py',
                     'source_format': 1, 'chunk_index': 0})], 'default')
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [mid])
        self.assertFalse(note_journal.is_note({'content': 'x', 'source_format': 1, '_mid': 'a'}))

    def test_delete_removes_the_journal_row(self):
        mid = vs.store('A note that will be deleted.', project='p')
        self.assertTrue(vs.delete(mid))
        self.assertEqual(note_journal.all_payloads(), [])

    def test_scrub_replaces_the_journal_with_the_redacted_mid(self):
        secret = 'sk-ant-api03-' + ('a' * 95)
        # Store skips redaction so scrub is the write that redacts (ADR 0060).
        with patch('imprint.vectorstore._redacted', side_effect=lambda records, workspace: records):
            mid = vs.store(f'Key is {secret}', project='p', type='finding')
        self.assertIn(secret, note_journal.all_payloads()[0]['payload']['content'])
        client, coll = vs._ensure_collection()
        found = [(vs._point_uuid(mid), f'Key is [REDACTED:anthropic-key:{len(secret)}]')]
        cli_scrub._rewrite_memories(client, coll, found, 'default')
        rows = note_journal.all_payloads()
        self.assertEqual(len(rows), 1)
        self.assertNotEqual(rows[0]['mid'], mid)
        self.assertIn('REDACTED', rows[0]['payload']['content'])
        self.assertNotIn(secret, rows[0]['payload']['content'])

    def test_restore_notes_reembeds_what_the_collection_lacks(self):
        mids = [vs.store(f'Note {i} for restore.', project='p', type='decision') for i in range(3)]
        client, coll = vs._ensure_collection()
        client.delete(collection_name=coll, points_selector=qm.PointIdsList(
            points=[vs._point_uuid(mid) for mid in mids]), wait=True)
        self.assertEqual(note_journal.count(), 3)

        preview = cli_restore.restore_notes(apply=False)
        self.assertEqual(preview['missing'], 3)
        self.assertEqual(preview['restored'], 0)
        self.assertEqual(client.count(coll).count, 0)

        with patch('imprint.queue_lock.acquire', return_value=3), \
                patch('imprint.queue_lock.release'):
            applied = cli_restore.restore_notes(apply=True)
        self.assertEqual(applied['restored'], 3)
        present = {pl['_mid'] for pl in vs._scroll_all(['_mid', 'content'])}
        self.assertEqual(present, set(mids))

    def test_restoring_a_provisional_note_gives_it_a_local_vector(self):
        with patch.object(config, 'sibling_identity', return_value='sibling'):
            vs.store_batch_precomputed([{'content': 'Travel notes', 'embedding_identity': 'sibling',
                                         'vector': [0., 1., 0.]}])
        row, = note_journal.all_payloads()
        client, coll = vs._ensure_collection()
        # Even if the journal contains a whole point payload, restore must
        # discard the old vector's provenance.
        legacy = {**row['payload'], 'vector_identity': vs.REEMBEDDING, 'vector_provisional': True,
                  'received_identity': 'sibling', 'received_vector': 'AAAAPAAA'}
        with note_journal._writing('default') as conn:
            conn.execute('UPDATE notes SET payload=? WHERE mid=?', (json.dumps(legacy), row['mid']))
        client.delete(coll, [vs._point_uuid(row['mid'])], wait=True)
        with patch('imprint.queue_lock.acquire', return_value=3), patch('imprint.queue_lock.release'):
            self.assertEqual(cli_restore.restore_notes(apply=True)['restored'], 1)
        restored, = vs._scroll_all(True, with_vectors=True)
        self.assertEqual(restored['_vector'], [1., 0., 0.])
        self.assertNotIn('vector_identity', restored)
        self.assertNotIn('vector_provisional', restored)
        self.assertNotIn('received_identity', restored)
        self.assertNotIn('received_vector', restored)

    def test_restore_skips_a_different_embedding_identity(self):
        mid = vs.store('Kept under another identity.', project='p')
        with note_journal._writing('default') as conn:
            conn.execute('UPDATE notes SET embedding_identity=? WHERE mid=?',
                         ('other-model', mid))
        with patch('imprint.queue_lock.acquire', return_value=3), \
                patch('imprint.queue_lock.release'):
            result = cli_restore.restore_notes(apply=True)
        self.assertEqual(result['skipped_identity'], 1)
        self.assertEqual(result['restored'], 0)

    def test_retry_repairs_the_journal_without_reembedding(self):
        text = 'Retry preserves the original classification.'
        with patch.object(note_journal, 'upsert', side_effect=sqlite3.OperationalError('journal unavailable')):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'journal unavailable'):
                vs.store(text, project='p', type='decision')
        with patch('imprint.embeddings.embed_document', side_effect=AssertionError('already embedded')):
            mid = vs.store(text, project='p', type='bug')
        row, = note_journal.all_payloads()
        self.assertEqual((row['mid'], row['payload']['type']), (mid, 'decision'))

    def test_delete_waits_for_the_journal_and_can_be_retried(self):
        mid = vs.store('Delete only after the journal is clear.', project='p')
        with patch.object(note_journal, 'forget', side_effect=sqlite3.OperationalError('journal unavailable')):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'journal unavailable'):
                vs.delete(mid)
        self.assertEqual(note_journal.count(), 1)
        self.assertTrue(vs.delete(mid))
        self.assertEqual(note_journal.count(), 0)

    def test_stricter_version_retires_the_older_journal_row(self):
        before = 'Token is retention-fixture-value'
        after = 'Token is [REDACTED:fixture:23]'
        with patch('imprint.vectorstore._redacted', side_effect=lambda records, workspace: records):
            old = vs.store(before, project='p', source='note')
            new = vs.store(after, project='p', source='note')
        self.assertNotEqual(old, new)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [new])
        self.assertEqual([p['_mid'] for p in vs._scroll_all(['_mid'])], [new])

    def test_synced_stricter_version_retires_the_older_journal_row(self):
        before = 'Token is retention-fixture-value'
        after = 'Token is [REDACTED:fixture:23]'
        old = vs.store(before, project='p', source='note')
        new = vs._make_id(after, 'p', 'note')
        received = self.received(new, content=after, project='p', source='note')
        self.assertEqual(vs.store_batch_precomputed([received]), (1, 0, 0))
        self.assertNotEqual(old, new)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [new])
        self.assertEqual([p['_mid'] for p in vs._scroll_all(['_mid'])], [new])

    def test_restore_redacts_a_legacy_journal_row_before_embedding(self):
        content = 'Token is retention-fixture-value'
        mid = vs._make_id(content, 'p', '')
        note_journal.upsert([{'_mid': mid, 'content': content, 'project': 'p', 'source': ''}])
        clean = 'Token is [REDACTED:fixture:23]'
        with patch('imprint.queue_lock.acquire', return_value=3), patch('imprint.queue_lock.release'), \
                patch('imprint.redaction.redact_all', return_value=[clean]), \
                patch('imprint.embeddings.embed_documents_batch', return_value=[[1., 0., 0.]]) as embed:
            self.assertEqual(cli_restore.restore_notes(apply=True)['restored'], 1)
        embed.assert_called_once_with([clean])
        row, = note_journal.all_payloads()
        self.assertEqual(row['payload']['content'], clean)
        self.assertNotEqual(row['mid'], mid)
        point, = vs._scroll_all(['_mid', 'content'])
        self.assertEqual(point, {'_mid': row['mid'], 'content': clean})

    def test_restore_rechecks_the_journal_after_embedding(self):
        content = 'An old note is removed while recovery is running.'
        mid = vs._make_id(content, 'p', '')
        note_journal.upsert([{'_mid': mid, 'content': content, 'project': 'p', 'source': ''}])

        def embed(texts):
            self.assertEqual(texts, [content])
            note_journal.forget([mid])
            return [[1., 0., 0.]]

        with patch('imprint.queue_lock.acquire', return_value=3), patch('imprint.queue_lock.release'), \
                patch('imprint.embeddings.embed_documents_batch', side_effect=embed):
            self.assertEqual(cli_restore.restore_notes(apply=True)['restored'], 0)
        self.assertEqual(list(vs._scroll_all(['_mid'])), [])
        self.assertEqual(note_journal.count(), 0)

    def test_forget_erases_the_fixture_from_the_database_and_wal(self):
        content = 'unique journal delete fixture for on-disk verification'
        mid = vs.store(content, project='p')
        db = note_journal.notes_db_path()
        with closing(sqlite3.connect(db)) as kept_open:
            self.assertTrue(content.encode() in db.read_bytes())
            self.assertEqual(note_journal.forget([mid]), 1)
            self.assertEqual(kept_open.execute('SELECT COUNT(*) FROM notes').fetchone()[0], 0)
            self.assertFalse(content.encode() in db.read_bytes())
            wal = db.with_name(db.name + '-wal')
            self.assertTrue(not wal.exists() or wal.stat().st_size == 0)

    def test_a_busy_wal_truncate_after_forget_does_not_raise(self):
        """Overlapping forgets: a busy truncate after COMMIT must not strand
        the caller before the Qdrant delete runs."""
        mid = vs.store('Busy truncate must not fail the forget.', project='p')
        with patch.object(note_journal, '_truncate_wal'):
            self.assertEqual(note_journal.forget([mid]), 1)
        self.assertEqual(note_journal.count(), 0)

        conn = Mock()
        conn.execute.return_value.fetchone.return_value = (1,)  # always busy
        started = time.monotonic()
        note_journal._truncate_wal(conn, timeout=0.05)
        self.assertGreaterEqual(time.monotonic() - started, 0.04)
        self.assertTrue(conn.execute.called)

    def test_rebuild_discovers_notes_before_taking_the_writer_lock(self):
        mid = vs.store('Kept during rebuild.', project='p')
        order = []

        def discover(*args):
            order.append('discover')
            yield {'_mid': mid}
            order.append('discover-done')

        real_writing = note_journal._writing

        @contextmanager
        def watching(workspace, *, truncate=False):
            order.append('lock')
            with real_writing(workspace, truncate=truncate) as conn:
                yield conn

        with patch.object(note_journal, '_writing', watching), \
                patch.object(vs, '_scroll_all', side_effect=discover):
            note_journal.rebuild()
        self.assertEqual(order, ['discover', 'discover-done', 'lock'])
        rows = note_journal.all_payloads()
        self.assertEqual([row['mid'] for row in rows], [mid])
        self.assertEqual(rows[0]['payload']['content'], 'Kept during rebuild.')

    def test_rebuild_preserves_the_journal_if_live_lookup_fails(self):
        vs.store('Keep this row if Qdrant goes away.', project='p')
        before = note_journal.all_payloads()
        with patch.object(vs, 'retrieve_payloads', side_effect=RuntimeError('lookup failed')):
            with self.assertRaisesRegex(RuntimeError, 'lookup failed'):
                note_journal.rebuild()
        self.assertEqual(note_journal.all_payloads(), before)

    @contextmanager
    def before_the_guard(self, action):
        """Run ``action`` after the rebuild read every note, as it takes the guard."""
        real, ran = policy.write_guard, []

        @contextmanager
        def guard(records, workspace=None):
            if not ran:
                ran.append(True)
                action()
            with real(records, workspace) as rules:
                yield rules

        with patch.object(policy, 'write_guard', guard):
            yield
        self.assertTrue(ran)

    @staticmethod
    def guard_held() -> bool:
        """Whether another writer, such as an import rebuild, would wait for the policy guard now."""
        with closing(sqlite3.connect(config.get_data_dir() / 'workspace-policy.sqlite3', timeout=0)) as conn:
            try:
                conn.execute('BEGIN IMMEDIATE')
            except sqlite3.OperationalError:
                return True
            return False

    @contextmanager
    def rebuilt_after_each_forget(self):
        """Run an import rebuild right after each forget, where one could run,
        unless the forgetting write holds the guard, which a rebuild waits for.
        Yields each forget's ids with whether the guard was held, and whether
        it was held at each Qdrant delete."""
        real, forgets = note_journal.forget, []
        client = vs._get_client()
        real_delete, deletes = client.delete, []

        def forget(mids, workspace=None):
            removed, held = real(mids, workspace), self.guard_held()
            forgets.append(([mid for mid in mids if mid], held))
            if not held:
                note_journal.rebuild(workspace)
            return removed

        def delete(*args, **kwargs):
            deletes.append(self.guard_held())
            return real_delete(*args, **kwargs)

        with patch.object(note_journal, 'forget', forget), patch.object(client, 'delete', delete):
            yield forgets, deletes

    def test_a_move_forgets_and_deletes_before_a_rebuild_can_journal_the_retired_note(self):
        old = vs.store('A decision filed under the wrong project.', project='p', type='decision')
        with self.rebuilt_after_each_forget() as (forgets, deletes):
            projects.move('p', 'q', apply=True)
        self.assertEqual((forgets, deletes), ([([old], True)], [True]))
        [row] = note_journal.all_payloads()
        self.assertNotEqual(row['mid'], old)
        self.assertEqual(row['payload']['project'], 'q')

    def test_a_scrub_forgets_and_deletes_before_a_rebuild_can_journal_the_secret(self):
        secret = 'sk-ant-api03-' + ('b' * 95)
        with patch('imprint.vectorstore._redacted', side_effect=lambda records, workspace: records):
            mid = vs.store(f'Deploy key is {secret}', project='p', type='finding')
        client, coll = vs._ensure_collection()
        found = [(vs._point_uuid(mid), f'Deploy key is [REDACTED:anthropic-key:{len(secret)}]')]
        with self.rebuilt_after_each_forget() as (forgets, deletes):
            cli_scrub._rewrite_memories(client, coll, found, 'default')
        self.assertEqual((forgets, deletes), ([([mid], True)], [True]))
        [row] = note_journal.all_payloads()
        self.assertNotIn(secret, row['payload']['content'])

    def test_a_purge_forgets_and_deletes_under_the_guard(self):
        kept = vs.store('A note from another source.', project='p', source='p/kept.md')
        gone = vs.store('A note from a purged source.', project='p', source='p/purged.md')
        with self.rebuilt_after_each_forget() as (forgets, deletes):
            purge.purge('p/purged.md', kind='source', apply=True)
        self.assertEqual((forgets, deletes), ([([gone], True)], [True]))
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def test_replacing_a_source_forgets_the_notes_it_deletes_under_the_guard(self):
        kept = vs.store('A note from another source.', project='p', source='p/kept.md')
        old = {vs.store(f'Version one, part {i}.', project='p', source='p/f.md', chunk_index=i) for i in range(2)}
        new = vs._make_id('Version two.', 'p', 'p/f.md', 0)
        with self.rebuilt_after_each_forget() as (forgets, deletes):
            vs.replace_source(self.records(['Version two.'], project='p', source='p/f.md'), 'p/f.md', 'p')
        self.assertEqual([(set(mids), held) for mids, held in forgets], [(old, True)])
        self.assertEqual(deletes, [True])
        self.assertEqual({p['_mid'] for p in vs._scroll_all(['_mid'])}, {kept, new})
        self.assertEqual({row['mid'] for row in note_journal.all_payloads()}, {kept, new})

    def test_replacing_a_source_takes_the_guard_a_batch_at_a_time(self):
        # A store waits only 10 s for the guard, so a large replacement lets go between batches.
        old = {vs.store(f'Version one, part {i}.', project='p', source='p/f.md', chunk_index=i) for i in range(3)}
        real, forgets_per_hold = policy.write_guard, []
        with patch.object(vs, '_GUARDED_BATCH', 2), self.rebuilt_after_each_forget() as (forgets, deletes):
            @contextmanager
            def guard(records, workspace=None):
                before = len(forgets)
                with real(records, workspace) as rules:
                    yield rules
                forgets_per_hold.append(len(forgets) - before)

            with patch.object(policy, 'write_guard', guard):
                vs.replace_source(self.records(['Version two.'], project='p', source='p/f.md'), 'p/f.md', 'p')
        self.assertEqual([(len(mids), held) for mids, held in forgets], [(2, True), (1, True)])
        self.assertEqual({mid for mids, _ in forgets for mid in mids}, old)
        self.assertEqual(deletes, [True, True])
        self.assertEqual([count for count in forgets_per_hold if count], [1, 1])
        self.assertEqual([row['payload']['content'] for row in note_journal.all_payloads()], ['Version two.'])

    @contextmanager
    def deletion_steps(self):
        """Yield the steps of deletions in the order they ran, as (step, memory
        IDs, hold): ``record`` (deletions recorded for paired devices),
        ``forget`` (journal rows) and ``delete`` (the points Qdrant deletes;
        None for a filter), with the policy guard hold each ran in, counted
        from 1, or None outside one."""
        from imprint import sync_deletions
        steps, holds, current = [], [0], [None]
        real_guard, real_record, real_forget = policy.write_guard, sync_deletions.record, note_journal.forget
        client = vs._get_client()
        real_delete = client.delete

        @contextmanager
        def guard(records, workspace=None):
            with real_guard(records, workspace) as rules:
                holds[0] += 1
                current[0] = holds[0]
                try:
                    yield rules
                finally:
                    current[0] = None

        def record(workspace, keys, *args, **kwargs):
            steps.append(('record', set(keys), current[0]))
            return real_record(workspace, keys, *args, **kwargs)

        def forget(mids, workspace=None):
            steps.append(('forget', {mid for mid in mids if mid}, current[0]))
            return real_forget(mids, workspace)

        def delete(*args, points_selector=None, **kwargs):
            points = getattr(points_selector, 'points', None)
            mids = None if points is None else {point.payload['_mid'] for point in client.retrieve(
                kwargs['collection_name'], ids=points, with_payload=['_mid'], with_vectors=False)}
            steps.append(('delete', mids, current[0]))
            return real_delete(*args, points_selector=points_selector, **kwargs)

        with patch.object(policy, 'write_guard', guard), patch.object(sync_deletions, 'record', record), \
                patch.object(note_journal, 'forget', forget), patch.object(client, 'delete', delete):
            yield steps

    @staticmethod
    def stored_mids(source):
        return {payload['_mid'] for payload in vs._scroll_all(['_mid', 'source']) if payload.get('source') == source}

    @staticmethod
    def recorded_deletions():
        from imprint import sync_deletions
        return set(sync_deletions.held(None))

    def test_deleting_a_source_records_forgets_and_deletes_it_a_batch_at_a_time(self):
        kept = vs.store('A note from another source.', project='p', source='p/kept.md')
        old = {vs.store(f'Part {i} of a large source.', project='p', source='p/f.md', chunk_index=i) for i in range(5)}
        with patch.object(vs, '_GUARDED_BATCH', 2), self.deletion_steps() as steps:
            self.assertTrue(vs.delete_by_source('p/f.md', project='p', propagate='all'))
        batches = [mids for step, mids, _ in steps if step == 'forget']
        self.assertEqual([len(batch) for batch in batches], [2, 2, 1])
        self.assertEqual(set().union(*batches), old)
        # Each batch's deletions are recorded before its notes leave the
        # journal and Qdrant, and name exactly the points it deletes.
        self.assertEqual([(step, mids) for step, mids, _ in steps],
                         [(step, batch) for batch in batches for step in ('record', 'forget', 'delete')])
        self.assertEqual(self.stored_mids('p/f.md'), set())
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])
        self.assertEqual(self.recorded_deletions(), old)

    def test_deleting_a_source_takes_the_guard_a_batch_at_a_time(self):
        # A store waits only 10 s for the guard, so a large source's deletion lets go between batches (T-nhbxz).
        vs.store('A note from another source.', project='p', source='p/kept.md')
        old = {vs.store(f'Part {i} of a large source.', project='p', source='p/f.md', chunk_index=i) for i in range(5)}
        real, steps_per_hold = policy.write_guard, []
        with patch.object(vs, '_GUARDED_BATCH', 2), self.rebuilt_after_each_forget() as (forgets, deletes):
            @contextmanager
            def guard(records, workspace=None):
                before = len(forgets), len(deletes)
                with real(records, workspace) as rules:
                    yield rules
                steps_per_hold.append((len(forgets) - before[0], len(deletes) - before[1]))

            with patch.object(policy, 'write_guard', guard):
                vs.delete_by_source('p/f.md', project='p', propagate='all')
        self.assertEqual([(len(mids), held) for mids, held in forgets], [(2, True), (2, True), (1, True)])
        self.assertEqual({mid for mids, _ in forgets for mid in mids}, old)
        self.assertEqual(deletes, [True, True, True])
        # One forget and one delete per hold.
        self.assertEqual([steps for steps in steps_per_hold if steps != (0, 0)], [(1, 1)] * 3)

    def test_a_source_deletion_that_fails_in_its_second_batch_is_finished_by_a_retry(self):
        kept = vs.store('A note from another source.', project='p', source='p/kept.md')
        old = {vs.store(f'Part {i} of a large source.', project='p', source='p/f.md', chunk_index=i) for i in range(5)}
        client = vs._get_client()
        real_delete, calls = client.delete, []

        def delete(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 2:
                raise RuntimeError('storage went away')
            return real_delete(*args, **kwargs)

        with patch.object(vs, '_GUARDED_BATCH', 2), patch.object(client, 'delete', delete), \
                self.deletion_steps() as steps, self.assertRaisesRegex(RuntimeError, 'storage went away'):
            vs.delete_by_source('p/f.md', project='p', propagate='all')
        first, second = [mids for step, mids, _ in steps if step == 'forget']
        # The first batch is gone. The second left the journal and was
        # recorded, never the other way round, and its points wait for a retry.
        self.assertEqual(self.stored_mids('p/f.md'), old - first)
        self.assertEqual({row['mid'] for row in note_journal.all_payloads()}, {kept} | (old - first - second))
        self.assertEqual(self.recorded_deletions(), first | second)

        vs.delete_by_source('p/f.md', project='p', propagate='all')
        self.assertEqual(self.stored_mids('p/f.md'), set())
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])
        self.assertEqual(self.recorded_deletions(), old)

    def test_deleting_a_source_also_deletes_what_is_stored_to_it_meanwhile(self):
        # A store can land between batches, now that the deletion lets go of
        # the guard. The deletion looks again until nothing of the source is
        # left, as when one hold covered it all, so it never leaves part of a
        # concurrent store behind.
        old = {vs.store(f'Part {i} of the source.', project='p', source='p/f.md', chunk_index=i) for i in range(2)}
        real, late = policy.write_guard, []

        @contextmanager
        def guard(records, workspace=None):
            with real(records, workspace) as rules:
                yield rules
            if not late:
                late.append(None)
                late[0] = vs.store('Stored to the source during its deletion.', project='p', source='p/f.md',
                                   chunk_index=2)

        with patch.object(vs, '_GUARDED_BATCH', 1), patch.object(policy, 'write_guard', guard):
            vs.delete_by_source('p/f.md', project='p', propagate='all')
        self.assertNotIn(late[0], old)
        self.assertEqual(self.stored_mids('p/f.md'), set())
        self.assertEqual(note_journal.all_payloads(), [])
        self.assertEqual(self.recorded_deletions(), old | {late[0]})

    def legacy_chunks(self, contents):
        """Chunks of p/a.md stored before source snapshots: they have no
        source_format, so upkeep's backfill journals them as notes (ADR 0403)."""
        client, coll = vs._ensure_collection()
        legacy = [vs._make_id(content, 'p', 'p/a.md', i) for i, content in enumerate(contents)]
        client.upsert(coll, [qm.PointStruct(
            id=vs._point_uuid(mid), vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'_mid': mid, 'content': content, 'project': 'p', 'source': 'p/a.md', 'chunk_index': i})
            for i, (mid, content) in enumerate(zip(legacy, contents))])
        self.assertEqual(note_journal.backfill_page(legacy, 'default'), len(legacy))
        return legacy

    @staticmethod
    def file_rows(text):
        """p/a.md's chunks with its source snapshot, at most 40 characters each."""
        doc = sm.document(text)
        with patch.object(config, 'CHUNK_SIZE_PROSE', 40), patch.object(config, 'CHUNK_OVERLAP', 0):
            rows = [{**row, 'project': 'p', 'source': 'p/a.md', 'source_type': 'file'} for row in sm.records(doc)]
        return [{**rows[0], '_source_document': doc}, *rows[1:]]

    def index_file(self, text):
        vs.replace_source(self.file_rows(text), 'p/a.md', 'p')

    def test_a_file_indexed_again_forgets_the_legacy_chunks_upkeep_journaled(self):
        [legacy] = self.legacy_chunks(['The file as it read before snapshots.'])
        self.index_file('The file as it reads today.\n')
        self.assertNotIn(legacy, {p['_mid'] for p in vs._scroll_all(['_mid'])})
        self.assertEqual(note_journal.all_payloads(), [])

    def test_a_file_indexed_again_forgets_a_legacy_chunk_it_keeps_under_the_guard(self):
        # An unchanged chunk keeps its ID and point, and gains the snapshot's
        # span fields: it is no longer a note.
        [legacy] = self.legacy_chunks(['The file as it reads today.\n'])
        with self.rebuilt_after_each_forget() as (forgets, deletes):
            self.index_file('The file as it reads today.\n')
        [payload] = vs.retrieve_payloads([legacy], ['source_format'], 'default')
        self.assertEqual(payload['source_format'], sm.FORMAT_VERSION)
        self.assertEqual((forgets, deletes), ([([legacy], True)], []))
        self.assertEqual(note_journal.all_payloads(), [])

    def test_a_kept_legacy_chunk_leaves_the_journal_before_it_becomes_a_chunk(self):
        # When the forget fails, the chunk is still a note, so indexing again
        # forgets its row. Had it become a chunk first, no later replacement
        # would forget the row.
        [legacy] = self.legacy_chunks(['The file as it reads today.\n'])
        with patch.object(note_journal, 'forget', side_effect=sqlite3.OperationalError('journal unavailable')), \
             self.assertRaisesRegex(sqlite3.OperationalError, 'journal unavailable'):
            self.index_file('The file as it reads today.\n')
        [payload] = vs.retrieve_payloads([legacy], ['_mid', 'source_format'], 'default')
        self.assertNotIn('source_format', payload)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [legacy])
        self.index_file('The file as it reads today.\n')
        self.assertEqual(note_journal.all_payloads(), [])

    def test_a_file_indexed_again_forgets_kept_legacy_chunks_a_batch_at_a_time(self):
        rows = self.file_rows('The first paragraph of the file.\n\nThe second paragraph of the file.\n')
        legacy = self.legacy_chunks([row['content'] for row in rows])
        self.assertEqual(len(legacy), 2)
        with patch.object(vs, '_GUARDED_BATCH', 1), self.rebuilt_after_each_forget() as (forgets, deletes):
            vs.replace_source(rows, 'p/a.md', 'p')
        self.assertEqual((forgets, deletes), ([([mid], True) for mid in legacy], []))
        self.assertEqual(note_journal.all_payloads(), [])

    def test_a_note_a_received_snapshot_makes_its_chunk_leaves_the_journal(self):
        text = 'A note a peer indexed as part of a file.'
        mid = vs.store(text, project='p')
        other = vs.store('A note no snapshot names.', project='p')
        meta = {'manifest': [{'id': mid, 'prefix': '', 'start': 0, 'end': len(text)}], 'version': 'v1',
                'schema': 1, 'indexer_profile': 'test', 'content_hash': 'h'}
        ss._align_received_chunks(meta, text, 'default')
        [payload] = vs.retrieve_payloads([mid], ['source_format'], 'default')
        self.assertEqual(payload['source_format'], 1)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [other])

    @staticmethod
    def journal_clock() -> SimpleNamespace:
        """A stand-in for note_journal's ``time`` whose ``time()`` reads ``now``,
        so a test decides whether a write and a rebuild share a clock tick."""
        clock = SimpleNamespace(now=1000.0, monotonic=time.monotonic, sleep=time.sleep)
        clock.time = lambda: clock.now
        return clock

    def test_rebuild_reads_notes_in_full_only_before_the_guard(self):
        clock = self.journal_clock()
        with patch.object(note_journal, 'time', clock):
            mids = sorted(vs.store(f'Note {i} kept through the import.', project='p') for i in range(3))
        # A row written in the tick the rebuild starts counts as changed (see
        # test_a_row_rewritten_within_one_clock_tick_still_counts). Windows'
        # clock moves in 15.6 ms ticks, so start the rebuild a tick later here.
        clock.now = 2000.0
        held, calls = [], []
        real_guard, real_retrieve = policy.write_guard, vs.retrieve_payloads

        @contextmanager
        def guard(records, workspace=None):
            with real_guard(records, workspace) as rules:
                held.append(True)
                try:
                    yield rules
                finally:
                    held.pop()

        def retrieve(ids, fields, *args, **kwargs):
            ids = list(ids)
            calls.append((bool(held), fields, sorted(ids)))
            return real_retrieve(ids, fields, *args, **kwargs)

        with patch.object(note_journal, 'time', clock), patch.object(policy, 'write_guard', guard), \
                patch.object(vs, 'retrieve_payloads', retrieve):
            note_journal.rebuild()
        self.assertEqual([call for call in calls if not call[0]], [(False, True, mids)])
        under = [call[1:] for call in calls if call[0]]
        self.assertEqual(under[0], (['_mid', 'tagged_at', 'source_format'], mids))
        self.assertEqual([ids for fields, ids in under if fields is True and ids], [])
        self.assertEqual(sorted(row['mid'] for row in note_journal.all_payloads()), mids)

    def test_rebuild_leaves_out_a_note_deleted_after_its_first_read(self):
        kept = vs.store('Kept through the import.', project='p')
        gone = vs.store('Deleted by an agent during the import.', project='p')
        with self.before_the_guard(lambda: vs.delete(gone)):
            note_journal.rebuild()
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def test_rebuild_leaves_out_an_unjournaled_note_deleted_after_its_first_read(self):
        snap = vs.store('Came with the imported snapshot.', project='p')
        note_journal.forget([snap])  # no row, so its delete changes nothing in the journal
        with self.before_the_guard(lambda: vs.delete(snap)):
            note_journal.rebuild()
        self.assertEqual(note_journal.all_payloads(), [])

    def test_rebuild_leaves_out_a_journaled_note_made_a_chunk_after_its_first_read(self):
        # A received snapshot names the note as its chunk: the point keeps its
        # ID, gains source_format, and its journal row is forgotten.
        kept = vs.store('Kept through the import.', project='p')
        text = 'A note a peer indexed as part of a file.'
        chunk = vs.store(text, project='p')
        meta = {'manifest': [{'id': chunk, 'prefix': '', 'start': 0, 'end': len(text)}], 'version': 'v1',
                'schema': 1, 'indexer_profile': 'test', 'content_hash': 'h'}
        with self.before_the_guard(lambda: ss._align_received_chunks(meta, text, 'default')):
            note_journal.rebuild()
        [payload] = vs.retrieve_payloads([chunk], ['source_format'], 'default')
        self.assertEqual(payload['source_format'], 1)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def test_rebuild_leaves_out_an_unjournaled_note_made_a_chunk_after_its_first_read(self):
        # A legacy chunk upkeep has not journaled yet, kept under its ID when
        # its file is indexed again: with no row to forget and no new
        # classification, nothing says it changed since the first read.
        kept = vs.store('Kept through the import.', project='p')
        [legacy] = self.legacy_chunks(['The file as it reads today.\n'])
        note_journal.forget([legacy])
        with self.before_the_guard(lambda: self.index_file('The file as it reads today.\n')):
            note_journal.rebuild()
        [payload] = vs.retrieve_payloads([legacy], ['source_format'], 'default')
        self.assertEqual(payload['source_format'], sm.FORMAT_VERSION)
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def test_rebuild_keeps_a_note_stored_after_the_first_read(self):
        made = []
        with self.before_the_guard(lambda: made.append(vs.store('Stored during the import.', project='p'))):
            note_journal.rebuild()
        rows = note_journal.all_payloads()
        self.assertEqual([row['mid'] for row in rows], made)
        self.assertEqual(rows[0]['payload']['content'], 'Stored during the import.')

    def test_rebuild_takes_a_classification_made_after_the_first_read(self):
        snap = vs.store('Classified while the import ran.', project='p')
        note_journal.forget([snap])  # tagging patches no row the journal lacks
        client, coll = vs._ensure_collection()
        with self.before_the_guard(lambda: vs.set_classifications(
                client, coll, [(vs._point_uuid(snap), {'topics': ['imports']}, 'decision')])):
            note_journal.rebuild()
        [row] = note_journal.all_payloads()
        self.assertEqual((row['payload']['type'], row['payload']['llm_tagged']), ('decision', True))

    def relate(self, mid):
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'related_projects': ['q']}, points=[vs._point_uuid(mid)], wait=True)
        note_journal.patch(mid, {'related_projects': ['q']})

    def test_rebuild_takes_a_journaled_change_made_after_the_first_read(self):
        mid = vs.store('Related to another project during the import.', project='p')
        with self.before_the_guard(lambda: self.relate(mid)):
            note_journal.rebuild()
        [row] = note_journal.all_payloads()
        self.assertEqual(row['payload']['related_projects'], ['q'])

    def rewritten_by_the_clock(self, later):
        """A row rewritten after the rebuild started, its clock reading ``later`` then."""
        clock = self.journal_clock()

        def relate():
            clock.now = later
            self.relate(mid)

        with patch.object(note_journal, 'time', clock):
            mid = vs.store('Rewritten while the rebuild ran.', project='p')
            with self.before_the_guard(relate):
                note_journal.rebuild()
        [row] = note_journal.all_payloads()
        return row['payload']

    def test_a_row_rewritten_within_one_clock_tick_still_counts(self):
        self.assertEqual(self.rewritten_by_the_clock(later=1000.0)['related_projects'], ['q'])

    def test_a_row_rewritten_after_the_clock_moved_back_still_counts(self):
        self.assertEqual(self.rewritten_by_the_clock(later=900.0)['related_projects'], ['q'])

    def test_rebuild_leaves_out_a_note_excluded_after_the_first_read(self):
        kept = vs.store('Kept through the import.', project='p', source='keep/a.md')
        vs.store('Purged during the import.', project='p', source='gone/secret.md')
        with self.before_the_guard(lambda: policy.exclude('gone/secret.md', 'source', False, 'default')):
            note_journal.rebuild()
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def versions(self):
        with closing(note_journal._open(note_journal.notes_db_path())) as conn:
            return note_journal._versions(conn)

    def test_rebuild_writes_only_the_rows_that_differ(self):
        clock = self.journal_clock()
        with patch.object(note_journal, 'time', clock):
            same = vs.store('Unchanged by the import.', project='p')
            moved = vs.store('Related to another project by the import.', project='p')
            note_journal.upsert([{'_mid': 'f' * 16, 'content': 'Replaced by the snapshot.'}])
            client, coll = vs._ensure_collection()
            client.set_payload(coll, {'related_projects': ['q']}, points=[vs._point_uuid(moved)], wait=True)
            clock.now = 2000.0
            note_journal.rebuild()
        self.assertEqual(self.versions(), {same: 1000.0, moved: 2000.0})
        rows = {row['mid']: row['payload'] for row in note_journal.all_payloads()}
        self.assertEqual(rows[moved]['related_projects'], ['q'])

        with patch.object(config, 'embedding_identity', return_value='another-model'):
            note_journal.rebuild()
        self.assertEqual({row['embedding_identity'] for row in note_journal.all_payloads()}, {'another-model'})

    def test_restore_skips_a_purge_excluded_note_and_restores_its_neighbours(self):
        kept = vs.store('Eligible neighbour for restore.', project='p', type='decision',
                        source='keep/a.md')
        blocked = vs.store('Excluded after purge.', project='p', type='decision',
                           source='gone/secret.md')
        client, coll = vs._ensure_collection()
        client.delete(collection_name=coll, points_selector=qm.PointIdsList(
            points=[vs._point_uuid(kept), vs._point_uuid(blocked)]), wait=True)
        policy.exclude('gone/secret.md', 'source', False, 'default')
        preview = cli_restore.restore_notes()
        self.assertEqual(preview['mids'], [kept])
        self.assertEqual(preview['skipped_excluded'], 1)
        self.assertIn('1 skipped by purge exclusions', cli_restore._report_notes(preview))
        self.assertEqual(len(note_journal.all_payloads()), 2)
        with patch('imprint.queue_lock.acquire', return_value=3), \
                patch('imprint.queue_lock.release'):
            result = cli_restore.restore_notes(apply=True)
        self.assertEqual(result['skipped_excluded'], 1)
        self.assertEqual(result['restored'], 1)
        self.assertIn('1 skipped by purge exclusions', cli_restore._report_notes(result))
        present = {pl['_mid'] for pl in vs._scroll_all(['_mid'])}
        self.assertEqual(present, {kept})
        self.assertEqual([row['mid'] for row in note_journal.all_payloads()], [kept])

    def test_restore_names_set_aside_steps_when_the_collection_is_damaged(self):
        vs.store('Needs recovery guidance.', project='p')
        err = vs.CollectionUnavailableError('memories', config.get_data_dir() / 'collection')
        with patch.object(vs, '_scroll_all', side_effect=err):
            preview = cli_restore.restore_notes(apply=False)
        self.assertIn('qdrant_set_aside', preview['error'])
        self.assertIn('istaryo server stop', preview['error'])
        self.assertIn('restore --notes --apply', preview['error'])

    def test_restore_does_not_advise_set_aside_for_an_auth_error(self):
        vs.store('Auth failure is not index damage.', project='p')
        err = UnexpectedResponse(403, 'Forbidden', b'forbidden', Headers())
        with patch.object(vs, '_scroll_all', side_effect=err):
            preview = cli_restore.restore_notes(apply=False)
        self.assertNotIn('qdrant_set_aside', preview['error'])
        self.assertIn('IMPRINT_QDRANT_API_KEY', preview['error'])
        self.assertIn('data/qdrant.key', preview['error'])
        with patch('imprint.queue_lock.acquire', return_value=3), \
                patch('imprint.queue_lock.release'), \
                patch.object(vs, '_ensure_collection', side_effect=err):
            result = cli_restore.restore_notes(apply=True)
        self.assertEqual(result['error'], preview['error'])

    def test_restore_apply_reports_qdrant_startup_failure(self):
        vs.store('Qdrant may be unreachable on a cold start.', project='p')
        error = RuntimeError('Qdrant server not reachable and auto-spawn is disabled.')
        with patch('imprint.queue_lock.acquire', return_value=3), \
                patch('imprint.queue_lock.release'), \
                patch.object(vs, '_ensure_collection', side_effect=error):
            result = cli_restore.restore_notes(apply=True)
        self.assertEqual(result['error'], str(error))

    def test_restore_suggests_checking_logs_for_qdrant_server_errors(self):
        vs.store('Server errors can have many causes.', project='p')
        err = UnexpectedResponse(500, 'Internal Server Error', b'internal error', Headers())
        with patch.object(vs, '_scroll_all', side_effect=err):
            preview = cli_restore.restore_notes()
        self.assertIn('data/qdrant.log', preview['error'])
        self.assertNotIn('qdrant_set_aside', preview['error'])


if __name__ == '__main__':
    unittest.main()
