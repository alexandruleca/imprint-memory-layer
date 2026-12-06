"""Snapshot bundles (`imprint sync export|import`): the graph database travels
whole while its connections stay open in WAL mode, and an export leaves no
copy of the collection behind in Qdrant's snapshot folder."""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from imprint import cli_sync, config, imprint_graph as kg, note_journal, vectorstore


class FakeClient:
    """The collection calls an export and an import make."""

    def __init__(self, data: Path):
        self.data = data
        self.recovered = []
        self.deleted = []
        self.points = []

    def create_snapshot(self, collection_name, wait=True):
        path = self.data / 'qdrant_snapshots' / collection_name / 'x.snapshot'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'qdrant')
        return SimpleNamespace(name='x.snapshot')

    def delete_snapshot(self, collection_name, snapshot_name, wait=True):
        self.deleted.append(snapshot_name)
        (self.data / 'qdrant_snapshots' / collection_name / snapshot_name).unlink()

    def get_collection(self, coll):
        return SimpleNamespace(points_count=0)

    def recover_snapshot(self, **kw):
        self.recovered.append(kw)

    def set_payload(self, **kw):
        pass

    def scroll(self, **kw):
        return self.points, None

    def retrieve(self, *, ids, **kwargs):
        return [point for point in self.points if vectorstore._point_uuid(point.payload['_mid']) in ids]


def _graph(path: Path, subjects: list[str]) -> None:
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, '
                 'predicate TEXT NOT NULL, object TEXT NOT NULL, valid_from REAL NOT NULL, ended REAL, '
                 "source TEXT DEFAULT '')")
    conn.executemany('INSERT INTO facts (subject, predicate, object, valid_from) VALUES (?, ?, ?, 1)',
                     [(subject, 'is', 'w' * 500) for subject in subjects])
    conn.commit()
    conn.close()


class GraphBundleTests(unittest.TestCase):
    def setUp(self):
        kg._close_all()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.data = self.temp / 'data'
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': 'default'})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(kg._close_all)
        self.client = FakeClient(self.data)
        collection = patch.object(cli_sync.vectorstore, '_ensure_collection', return_value=(self.client, 'memories'))
        collection.start()
        self.addCleanup(collection.stop)
        for target in ('imprint.cli_scrub.scrub', 'imprint.cli_scrub.summary'):
            quiet = patch(target, return_value='')
            quiet.start()
            self.addCleanup(quiet.stop)

    def bundle(self, subjects: list[str]) -> Path:
        bundle = self.temp / 'bundle'
        bundle.mkdir()
        (bundle / 'qdrant.snapshot').write_bytes(b'q')
        _graph(bundle / 'imprint_graph.sqlite3', subjects)
        (bundle / 'manifest.json').write_text(json.dumps({'embedding_identity': config.embedding_identity()}))
        return bundle

    def stored(self) -> tuple[list[str], str]:
        """The subjects and integrity of the graph file, read once every
        connection has closed and SQLite has checkpointed its WAL."""
        kg._close_all()
        conn = sqlite3.connect(config.graph_db_path())
        try:
            return ([row[0] for row in conn.execute('SELECT subject FROM facts ORDER BY id')],
                    conn.execute('PRAGMA integrity_check').fetchone()[0])
        finally:
            conn.close()

    def test_import_rebuilds_the_journal_after_scrubbing(self):
        old = 'a' * 16
        new = 'b' * 16
        note_journal.upsert([{'_mid': old, 'content': 'Old note.'}], 'default')
        note_journal_input = {'_mid': new, 'content': 'Scrubbed note.'}

        def scrub(*args, **kwargs):
            self.client.points = [
                SimpleNamespace(payload=note_journal_input),
                SimpleNamespace(payload={'_mid': 'c' * 16, 'content': 'Source chunk.', 'source_format': 1}),
            ]

        with patch('imprint.cli_scrub.scrub', side_effect=scrub):
            cli_sync.import_snapshot(self.bundle(['note']), workspace='default')
        self.assertEqual([row['payload'] for row in note_journal.all_payloads('default')], [note_journal_input])

    def test_import_reconciles_notes_changed_after_the_scan(self):
        gone = {'_mid': 'a' * 16, 'content': 'Imported and then deleted.'}
        kept = {'_mid': 'b' * 16, 'content': 'Imported and retained.'}
        added = {'_mid': 'c' * 16, 'content': 'Stored during the scan.'}
        self.client.points = [SimpleNamespace(payload=row) for row in (gone, kept)]
        scroll = cli_sync.vectorstore._scroll_all

        changed = False

        def interleaved(*args, **kwargs):
            nonlocal changed
            yield from scroll(*args, **kwargs)
            if changed or args[0] is True:
                return
            changed = True
            self.client.points = [SimpleNamespace(payload=row) for row in (kept, added)]
            note_journal.forget([gone['_mid']], 'default')
            note_journal.upsert([added], 'default')

        with patch.object(cli_sync.vectorstore, '_scroll_all', side_effect=interleaved):
            cli_sync.import_snapshot(self.bundle(['note']), workspace='default')
        self.assertEqual(
            [row['payload'] for row in note_journal.all_payloads('default')], [kept, added])

    def test_an_export_holds_the_facts_still_in_the_wal(self):
        for i in range(20):
            kg.add(f'subject{i}', 'uses', f'object{i}')
        self.assertGreater(os.path.getsize(f'{config.graph_db_path()}-wal'), 0)
        bundle = cli_sync.export_snapshot(output_dir=self.data / 'exports')
        conn = sqlite3.connect(bundle / 'imprint_graph.sqlite3')
        try:
            self.assertEqual(conn.execute('SELECT count(*) FROM facts').fetchone()[0], 20)
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        finally:
            conn.close()

    @unittest.skipIf(os.name == 'nt' or os.geteuid() == 0, 'POSIX folder permissions as a user')
    def test_a_bundle_imports_from_a_read_only_folder_and_is_left_as_it_was(self):
        for i in range(5):
            kg.add(f'subject{i}', 'uses', f'object{i}')
        bundle = cli_sync.export_snapshot(output_dir=self.data / 'exports')
        self.assertEqual((bundle / 'imprint_graph.sqlite3').read_bytes()[18:20], b'\x01\x01')  # not WAL
        before = sorted(item.name for item in bundle.iterdir())
        bundle.chmod(0o555)
        self.addCleanup(bundle.chmod, 0o755)
        kg.add('local', 'uses', 'it')
        cli_sync.import_snapshot(bundle)
        self.assertEqual(self.stored(), ([f'subject{i}' for i in range(5)], 'ok'))
        self.assertEqual(sorted(item.name for item in bundle.iterdir()), before)

    def test_an_export_leaves_no_snapshot_in_qdrants_folder(self):
        kg.add('a', 'uses', 'b')
        bundle = cli_sync.export_snapshot(output_dir=self.data / 'exports')
        self.assertEqual(self.client.deleted, ['x.snapshot'])
        self.assertEqual(list((self.data / 'qdrant_snapshots').rglob('*.snapshot')), [])
        self.assertEqual((bundle / 'qdrant.snapshot').read_bytes(), b'qdrant')

    def test_an_import_over_an_open_database_holds_exactly_the_bundles_facts(self):
        for i in range(200):
            kg.add(f'local{i}', 'uses', 'x' * 200)  # this process's connection, its writes in the WAL
        cli_sync.import_snapshot(self.bundle(['bundle0', 'bundle1', 'bundle2']))
        self.assertEqual(sorted(f['subject'] for f in kg.query(limit=1000)), ['bundle0', 'bundle1', 'bundle2'])
        self.assertEqual(self.stored(), (['bundle0', 'bundle1', 'bundle2'], 'ok'))

    def test_an_import_with_a_few_pages_in_the_wal_leaves_a_sound_database(self):
        for i in range(300):
            kg.add(f'local{i}', 'uses', 'y' * 300)
        kg._close_all()
        kg.add('one-more', 'uses', 'z')  # the next write: a few pages in the WAL
        subjects = [f'bundle{i}' for i in range(500)]
        cli_sync.import_snapshot(self.bundle(subjects))
        self.assertEqual(self.stored(), (subjects, 'ok'))
        # A fact added after the import lands in the restored database, with
        # the column this release keeps on every fact.
        kg.add('after', 'uses', 'it')
        self.assertEqual(self.stored()[0][-1], 'after')

    def test_a_damaged_graph_is_refused_before_the_collection_is_replaced(self):
        kg.add('kept', 'uses', 'it')
        bundle = self.bundle(['bundle0'])
        (bundle / 'imprint_graph.sqlite3').write_bytes(b'not a database' * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            cli_sync.import_snapshot(bundle)
        self.assertEqual(self.client.recovered, [])
        self.assertEqual(self.stored(), (['kept'], 'ok'))

    def test_a_database_without_facts_is_refused(self):
        bundle = self.bundle(['bundle0'])
        conn = sqlite3.connect(bundle / 'imprint_graph.sqlite3')
        conn.execute('DROP TABLE facts')
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(ValueError, 'no facts table'):
            cli_sync.import_snapshot(bundle)
        self.assertEqual(self.client.recovered, [])


if __name__ == '__main__':
    unittest.main()
