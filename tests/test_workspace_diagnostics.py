import concurrent.futures
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, queue, qdrant_runner, server, tagger
from imprint.doctor import report


class WorkspaceTests(unittest.TestCase):
    def test_queued_job_retains_workspace_after_switch(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory, 'IMPRINT_WORKSPACE': ''}), \
             patch.object(queue, '_notify_dispatcher'):
            config.switch_workspace('original')
            body = {'directory': directory}
            job = queue.enqueue('ingest', body, first_root=True)
            config.switch_workspace('other')
            self.assertEqual(queue.get_job(job)['body']['_workspace'], 'original')
            self.assertNotIn('_workspace', body)
            with patch.dict(os.environ, {'IMPRINT_WORKSPACE': 'original'}):
                self.assertEqual(config.collection_name(), 'memories_original')
            self.assertEqual(config.get_active_workspace(), 'other')
            with patch.dict(os.environ, {'IMPRINT_WORKSPACE': '../invalid'}):
                with self.assertRaises(ValueError):
                    config.get_active_workspace()

    def test_mcp_resolves_workspace_at_call_boundary(self):
        with patch.object(config, 'get_active_workspace', return_value='chosen'), \
             patch.object(config, 'get_known_workspaces', return_value=['chosen']), \
             patch.object(server.vs, 'search', return_value=[] ) as search, \
             patch.object(server, 'wake_up', return_value='context') as wake:
            server._woken_workspaces.discard('chosen')
            self.addCleanup(server._woken_workspaces.discard, 'chosen')
            server.search('a valid query', detail='full')
            server.search('another valid query', detail='full')
            self.assertEqual(search.call_args.kwargs['workspace'], 'chosen')
            wake.assert_called_once_with(workspace='chosen')

    def test_optional_llm_is_never_enabled_by_provider(self):
        with patch('imprint.config_schema.resolve', return_value=(False, 'default')), \
             patch.object(tagger, 'derive_llm_classify') as classify:
            tagger.build_payload_tags('retry connection', llm=False, zero_shot=False)
            tagger.build_payload_tags('retry connection', llm=None, zero_shot=False)
            classify.assert_not_called()


class DiagnosticsTests(unittest.TestCase):
    def test_doctor_is_read_only_and_does_not_spawn_storage(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'CODEX_HOME': directory}), \
             patch.object(qdrant_runner, 'is_running', return_value=False), \
             patch.object(qdrant_runner, 'ensure_running') as spawn:
            result = report(Path(directory))
            self.assertFalse(result['ok'])  # No dashboard in this fixture.
            self.assertEqual(list(Path(directory).iterdir()), [])
            spawn.assert_not_called()
            self.assertIn('not-running', [item['status'] for item in result['checks']])

    def test_doctor_names_unusable_settings_and_low_free_space(self):
        from imprint import doctor
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory}):
            (Path(directory) / 'config.json').write_text('{"chunker": {"hard_max": 0}}')
            name, ok, detail, action = doctor._config_check()
            self.assertEqual(name, 'config')
            self.assertFalse(ok)
            self.assertIn('chunker.hard_max', detail)
            self.assertIn('imprint config reset', action)
            (Path(directory) / 'config.json').write_text('{}')
            self.assertTrue(doctor._config_check()[1])
            usage = shutil.disk_usage(directory)
            with patch('shutil.disk_usage', return_value=usage._replace(free=doctor.LOW_FREE_BYTES - 1)):
                name, ok, detail, _ = doctor._free_space_check()
            self.assertEqual(name, 'disk')
            self.assertFalse(ok)
            self.assertIn(directory, detail)
            with patch('shutil.disk_usage', return_value=usage._replace(free=doctor.LOW_FREE_BYTES)):
                self.assertTrue(doctor._free_space_check()[1])

    def test_doctor_names_collections_qdrant_skipped_or_cannot_read(self):
        # Two of the corruptions in docs/evaluation/reliability.md: Qdrant skips a
        # collection without its config.json, and lists one with a truncated
        # payload file while every read of it fails.
        from types import SimpleNamespace
        from unittest.mock import Mock
        from imprint import doctor
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory}), \
             patch.object(qdrant_runner, 'DISABLE_SPAWN', False):
            collections = Path(directory) / 'qdrant_storage' / 'collections'
            for name in ('memories', 'memories_work', 'memories_old'):
                (collections / name).mkdir(parents=True)
            client = Mock()
            client.get_collections.return_value = SimpleNamespace(
                collections=[SimpleNamespace(name='memories'), SimpleNamespace(name='memories_work')])
            damaged = {'memories_work'}
            def scroll(collection_name, offset=None, **_):
                # Two pages each; the damage is in a later segment, so the first page reads.
                if offset is None:
                    return [object()] * 3, 'page-2'
                if collection_name in damaged:
                    raise RuntimeError('Unexpected Response: 500 (Internal Server Error)\nGridstore IO error')
                return [object()] * 2, None
            client.scroll.side_effect = scroll
            name, ok, detail, action = doctor._collections_check(client)
            self.assertEqual(name, 'qdrant:collections')
            self.assertFalse(ok)
            self.assertIn(f"Qdrant did not load memories_old (its files are at {collections / 'memories_old'})", detail)
            self.assertIn('memories_work cannot be read: Unexpected Response: 500 (Internal Server Error)', detail)
            self.assertNotIn('Gridstore', detail, 'one line per problem')
            self.assertIn('qdrant.log', action)
            for call in client.scroll.call_args_list:
                self.assertEqual(call.kwargs['with_payload'], ['_mid'], 'reads each payload, keeps the transfer small')
                self.assertFalse(call.kwargs['with_vectors'])
            shutil.rmtree(collections / 'memories_old')
            damaged.clear()
            name, ok, detail, _ = doctor._collections_check(client)
            self.assertTrue(ok)
            self.assertEqual(detail, '2 collections load, and all 10 points read')
            client.get_collections.return_value = SimpleNamespace(collections=[SimpleNamespace(name='memories')])
            shutil.rmtree(collections / 'memories_work')
            self.assertEqual(doctor._collections_check(client)[2], '1 collection loads, and all 5 points read')
            with patch.object(qdrant_runner, 'DISABLE_SPAWN', True):
                (collections / 'memories_old').mkdir()
                self.assertTrue(doctor._collections_check(client)[1], "a remote server's storage is not this folder")

    def test_concurrent_qdrant_start_spawns_once(self):
        ready = threading.Event()
        def spawn(_binary):
            time.sleep(.15)
            ready.set()
            return 123
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, 'get_data_dir', return_value=Path(directory)), \
             patch.object(qdrant_runner, 'is_running', side_effect=ready.is_set), \
             patch.object(qdrant_runner, 'DISABLE_SPAWN', False), \
             patch.object(qdrant_runner, '_find_or_download_binary', return_value=Path(directory) / 'qdrant'), \
             patch.object(qdrant_runner, '_spawn', side_effect=spawn) as start, \
             patch.object(qdrant_runner, '_wait_until_ready', return_value=True), \
             concurrent.futures.ThreadPoolExecutor(2) as workers:
            results = list(workers.map(lambda _: qdrant_runner.ensure_running(), range(2)))
            self.assertEqual(results[0], results[1])
            start.assert_called_once()

    def test_concurrent_first_use_never_reads_a_collection_mid_creation(self):
        from types import SimpleNamespace
        from qdrant_client.http.exceptions import UnexpectedResponse
        from imprint import vectorstore
        # As Qdrant does: a collection is listed, and a second create gets 409,
        # as soon as creation starts; reads fail until the create returns.
        state = {'listed': False, 'ready': False, 'creates': 0}
        def create_collection(**_):
            if state['listed']:
                raise UnexpectedResponse(409, 'Conflict', b'already exists', {})
            state['listed'] = True
            state['creates'] += 1
            time.sleep(.15)
            state['ready'] = True
        def get_collection(name):
            if not state['ready']:
                raise UnexpectedResponse(500, 'Internal Server Error', b'0 of 0 read operations failed', {})
            vectors = {config.QDRANT_VECTOR_NAME: SimpleNamespace(size=config.EMBEDDING_DIM)}
            return SimpleNamespace(config=SimpleNamespace(
                params=SimpleNamespace(vectors=vectors),
                metadata={'imprint_embedding_identity': config.embedding_identity()}))
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, 'get_data_dir', return_value=Path(directory)):
            collection = vectorstore._resolve_collection(None)
            client = SimpleNamespace(
                get_collections=lambda: SimpleNamespace(
                    collections=[SimpleNamespace(name=collection)] if state['listed'] else []),
                create_collection=create_collection,
                get_collection=get_collection,
                create_payload_index=lambda **_: None)
            with patch.object(vectorstore, '_get_client', return_value=client), \
                 patch.object(vectorstore, '_collections_ready', set()), \
                 concurrent.futures.ThreadPoolExecutor(2) as workers:
                results = list(workers.map(lambda _: vectorstore._ensure_collection(), range(2)))
        self.assertEqual(results, [(client, collection)] * 2)
        self.assertEqual(state['creates'], 1)
