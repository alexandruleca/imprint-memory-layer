"""Which record datasets a sync session takes: a one-shot session (a share
code) memories and facts; a paired device the extras its handshake offered."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import sync_delta, sync_ws


def _buffer(lines: list[dict]) -> str:
    handle, path = tempfile.mkstemp(suffix='.jsonl')
    with os.fdopen(handle, 'w') as out:
        out.write('\n'.join(json.dumps(line) for line in lines) + '\n')
    return path


class DatasetTests(unittest.TestCase):
    def test_a_one_shot_stream_takes_memories_and_facts_only(self):
        ok = sync_ws._stream_line_ok
        self.assertTrue(ok({'kind': 'meta', 'vectors': True, 'datasets': {'memories': 3, 'facts': 2}}, False))
        # An older sender lists every dataset it knows, those it sends none of at 0.
        self.assertTrue(ok({'kind': 'meta', 'vectors': True, 'datasets': {'memories': 1, 'core': 0}}, False))
        for dataset in ('core', 'registry', 'tasks', 'placements', 'organize', 'backlog', 'recordings', 'artifacts', 'notes',
                        'reminders'):
            with self.subTest(dataset=dataset):
                self.assertFalse(ok({'kind': 'meta', 'vectors': True, 'datasets': {dataset: 1}}, False))
                self.assertFalse(ok({'kind': 'batch', 'dataset': dataset, 'records': [{}]}, True))
                self.assertTrue(ok({'kind': 'batch', 'dataset': dataset, 'records': [{}]}, True,
                                   sync_ws.ALL_DATASETS))

    def test_the_importer_stores_no_dataset_the_session_did_not_take(self):
        path = _buffer([{'kind': 'meta', 'vectors': True, 'datasets': {'core': 1, 'registry': 1, 'tasks': 1}},
                        {'kind': 'batch', 'dataset': 'core', 'records': [{'id': 'g'}]},
                        {'kind': 'batch', 'dataset': 'registry', 'records': [{'id': 's'}, {'id': 't'}]},
                        {'kind': 'batch', 'dataset': 'tasks', 'records': [{'id': 'e'}]},
                        {'kind': 'done'}])
        self.addCleanup(os.unlink, path)
        with patch('imprint.core_memories.import_records') as core, \
                patch('imprint.registry.import_records') as registry, \
                patch('imprint.tasks.sync_import') as board, \
                patch('imprint.source_snapshots.Importer'):
            stats = sync_ws.process_import_buffer(path, 'ws')
        for stored in (core, registry, board):
            stored.assert_not_called()
        self.assertEqual(stats['refused'], {'core': 1, 'registry': 2, 'tasks': 1})

    def test_a_paired_device_takes_the_extras_it_offers(self):
        with patch('imprint.recording_sync.enabled', return_value=False), \
                patch('imprint.artifacts.sync.enabled', return_value=False):
            taken = sync_delta.paired_datasets()
        self.assertEqual(taken, frozenset(('memories', 'facts', 'core', 'placements', 'organize', 'backlog',
                                           'registry', 'tasks', 'notes', 'reminders')))
        with patch('imprint.recording_sync.enabled', return_value=True):
            self.assertIn('recordings', sync_delta.paired_datasets())
        with patch('imprint.artifacts.sync.enabled', return_value=True):
            self.assertIn('artifacts', sync_delta.paired_datasets())


if __name__ == '__main__':
    unittest.main()
