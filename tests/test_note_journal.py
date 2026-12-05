"""Stored notes are journaled outside Qdrant (ADR 0396)."""
from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from qdrant_client import models as qm

import test_indexing_retrieval as indexing
from imprint import cli_restore, cli_scrub, config, note_journal, vectorstore as vs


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


if __name__ == '__main__':
    unittest.main()
