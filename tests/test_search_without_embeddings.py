"""Search without its embedding model (ADRs 0356, 0357 and 0358): hybrid search answers from
the lexical channel with a note, read tools never download the GGUF, and a
verified GGUF is not hashed again by every process."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from qdrant_client import QdrantClient, models

from imprint import config, downloads, embeddings, model_profiles as profiles, server, vectorstore as vs

BLOCKED = OSError('[WinError 4551] An Application Control policy has blocked this file: llama.dll '
                  'api_key=sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789\n'
                  'Traceback (most recent call last):\n  File "llama_cpp.py", line 1')


@patch("imprint.mlx_runtime.enabled", new=lambda: False)
class SearchWithoutEmbeddingsTests(unittest.TestCase):
    """A store of four memories; the query's terms are in two of them."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.client = QdrantClient(':memory:')
        self.addCleanup(self.client.close)
        for item in [patch.object(config, 'get_data_dir', return_value=self.data),
                     patch.object(vs, '_get_client', return_value=self.client),
                     patch.object(vs, '_wal_log'), patch.object(config, 'EMBEDDING_DIM', 3),
                     patch.object(self.client, 'create_payload_index'),
                     patch.object(server, '_validate_ws', return_value=('default', None)),
                     patch.dict(os.environ, {'IMPRINT_RECALL_LLM': '0'})]:
            item.start()
            self.addCleanup(item.stop)
        vs._collections_ready.clear()
        self.addCleanup(vs._collections_ready.clear)
        client, coll = vs._ensure_collection('default')
        contents = ['def rotate_refresh_token(): renew the session before it expires',
                    'unrelated notes about the build pipeline',
                    'rotate_refresh_token is called by the auth middleware',
                    'meeting minutes for the launch']
        client.upsert(coll, [models.PointStruct(id=i + 1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]}, payload={
            '_mid': f'{i:016x}', 'content': text, 'project': 'p', 'source': f's{i}.py', 'type': 'decision',
            'tags': {}}) for i, text in enumerate(contents)])
        self.matching = {f'{0:016x}', f'{2:016x}'}

    def failing(self, error=BLOCKED):
        return patch('imprint.embeddings.embed_query', side_effect=error)

    def test_hybrid_search_ranks_the_lexical_channel_and_says_the_semantic_one_is_out(self):
        notes = []
        with self.failing():
            rows = vs.search('rotate_refresh_token', workspace='default', notes=notes)
        self.assertEqual({row['id'] for row in rows}, self.matching)
        self.assertEqual({row['match_type'] for row in rows}, {'lexical'})
        self.assertEqual(len(notes), 1)
        note = notes[0]
        self.assertTrue(note.startswith('Semantic channel unavailable: [WinError 4551]'), note)
        self.assertIn('exact-term matches only', note)
        # One line: no stack trace, and no credential the error carried.
        self.assertNotIn('\n', note)
        self.assertNotIn('Traceback', note)
        self.assertNotIn('sk-proj-AbCdEf', note)
        self.assertIn('[REDACTED:', note)

    def test_no_result_is_labelled_semantic_or_hybrid_without_a_query_vector(self):
        # Rows the lexical channel found below ADR 0363's floor have no rank in any
        # list; they were labelled semantic, with similarity 0, as if meaning had
        # matched them (T-0c71w).
        from imprint.cli_viz import search_nodes
        for query in ('auth session', 'rotate_refresh_token launch'):
            with self.subTest(query=query):
                notes = []
                with self.failing():
                    rows = vs.search(query, workspace='default', notes=notes)
                    dashboard = search_nodes(query, workspace='default')
                for found in (rows, dashboard['nodes']):
                    self.assertTrue(found)
                    self.assertEqual({row['match_type'] for row in found}, {'lexical'})
                self.assertEqual(len(notes), 1)
                self.assertEqual(len(dashboard['notes']), 1)
        with self.failing():
            rows = vs.search('rotate_refresh_token launch', workspace='default', notes=[])
        ranked = {row['id'] for row in rows if row['retrieval_score'] > 0}
        self.assertEqual(ranked, self.matching)  # the identifier's hits keep their lexical rank

    def test_the_note_shows_once_when_no_result_qualifies(self):
        # The shipped model's cut (ADR 0364), which hides both lexical rows: a Mac
        # configures the MLX checkpoint and computes a looser one at import.
        with self.failing(), patch.object(server, 'RELEVANCE_THRESHOLD', .475), \
                patch.object(server, 'RELEVANCE_LEXICAL_MIN', 2.0):
            text = server.search('auth session')
        self.assertEqual(text.count('Semantic channel unavailable'), 1)
        self.assertNotIn('id:', text)

    def test_a_credential_crossing_the_notes_length_limit_is_redacted_whole(self):
        key = 'sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789'
        error = RuntimeError('x' * 170 + ' token=' + key)  # the key starts at 177 and crosses 200
        notes = []
        with self.failing(error):
            vs.search('rotate_refresh_token', workspace='default', notes=notes)
        note = notes[0]
        self.assertIn('[REDACTED:', note)
        self.assertFalse(any(key[start:start + 6] in note for start in range(len(key) - 5)), note)

    def test_semantic_search_still_fails(self):
        with self.failing(), self.assertRaises(OSError):
            vs.search('rotate_refresh_token', workspace='default', mode='semantic', notes=[])

    def test_the_search_tool_shows_the_note_with_the_lexical_results(self):
        with self.failing():
            compact = server.search('rotate_refresh_token')
            with patch.object(server, '_woken_workspaces', {'default'}):
                full = server.search('rotate_refresh_token', detail='full')
        for text in (compact, full):
            self.assertIn('Semantic channel unavailable: [WinError 4551]', text)
            for mid in self.matching:
                self.assertIn(f'id:{mid}', text)
        self.assertEqual(compact.splitlines()[1].split(':')[0], 'Semantic channel unavailable')

    def test_recall_and_the_dashboard_carry_the_note(self):
        with self.failing():
            searched = server.recall('rotate_refresh_token')
            planned = server.recall('rotate_refresh_token', plan=[
                {'tool': 'search', 'args': {'query': 'rotate_refresh_token'}},
                {'tool': 'search', 'args': {'query': 'refresh token rotation'}}])
            from imprint.cli_viz import search_nodes
            dashboard = search_nodes('rotate_refresh_token', workspace='default')
        self.assertIn('Semantic channel unavailable', searched)
        self.assertIn(f'id:{0:016x}', searched)
        self.assertEqual(planned.count('Semantic channel unavailable'), 1)  # once for both search steps
        self.assertIn(f'{0:016x}', planned)
        self.assertEqual(len(dashboard['notes']), 1)
        self.assertEqual({row['id'] for row in dashboard['nodes']}, self.matching)

    def missing_model(self):
        """No GGUF on this device, no model loaded, and a download that must not run."""
        download = MagicMock(side_effect=AssertionError('a read tool downloaded the model'))
        for item in [patch.object(embeddings, '_model', None), patch.object(embeddings, 'hf_hub_download', download),
                     patch.object(config, 'MODEL_FILE', 'model.gguf'), patch.dict(embeddings._query_cache, clear=True)]:
            item.start()
            self.addCleanup(item.stop)
        return download

    def test_a_missing_gguf_is_an_error_in_read_tools_and_never_a_download(self):
        download = self.missing_model()
        with self.assertRaisesRegex(embeddings.ModelNotDownloaded, 'model.gguf is not downloaded'):
            embeddings.embed_query('rotate_refresh_token')
        with self.assertRaises(embeddings.ModelNotDownloaded):
            vs.search('rotate_refresh_token', workspace='default', mode='semantic')
        self.assertEqual(server.search('rotate_refresh_token', mode='semantic'),
                         'Error: The embedding model model.gguf is not downloaded on this device, and search does '
                         'not download it; storing a memory, `istaryo ingest` or `istaryo learn` does.')
        text = server.search('rotate_refresh_token')
        self.assertIn('Semantic channel unavailable: The embedding model model.gguf is not downloaded', text)
        self.assertIn(f'id:{0:016x}', text)
        self.assertIn('model.gguf is not downloaded', server.recall('rotate_refresh_token'))
        semantic = self.dashboard_search('semantic')
        self.assertEqual(semantic.status_code, 503)
        self.assertIn('model.gguf is not downloaded', semantic.json()['detail'])
        hybrid = self.dashboard_search('hybrid')
        self.assertEqual(hybrid.status_code, 200)
        self.assertEqual({row['id'] for row in hybrid.json()['nodes']}, self.matching)
        self.assertIn('model.gguf is not downloaded', hybrid.json()['notes'][0])
        download.assert_not_called()

    def dashboard_search(self, mode):
        import asyncio
        import httpx
        from imprint.api import app

        async def send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420') as client:
                return await client.get('/api/search', params={'q': 'rotate_refresh_token', 'mode': mode,
                                                               'workspace': 'default'})
        return asyncio.run(send())

    def test_writers_still_download_a_missing_gguf(self):
        download = self.missing_model()
        download.side_effect = RuntimeError('downloading')
        with self.assertRaisesRegex(RuntimeError, 'downloading'):
            embeddings.embed_document('a memory to store')
        self.assertEqual(download.call_args.args[:2], (config.MODEL_NAME, 'model.gguf'))

    def test_a_reader_loads_a_gguf_that_is_here_without_the_hub(self):
        download = self.missing_model()
        key = hashlib.sha256(f'{config.MODEL_NAME}@{config.MODEL_REVISION}'.encode()).hexdigest()[:16]
        path = self.data / 'models' / 'embeddings' / key / 'model.gguf'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'GGUF')
        model = MagicMock()
        model.tokenize.side_effect = lambda text, add_bos=True: [0, 1] if add_bos else [1]
        with patch.object(embeddings, '_pooling', return_value=0), \
                patch('imprint.llama_runtime.load', return_value=(model, False)) as load:
            self.assertIs(embeddings._load(download=False), model)
        self.assertEqual(load.call_args.args[0], str(path))
        download.assert_not_called()


class VerifiedOnceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.path = self.folder / 'model.gguf'
        self.path.write_bytes(b'GGUF weights')
        self.digest = hashlib.sha256(b'GGUF weights').hexdigest()
        self.verify_archive = downloads.verify_archive
        hashing = patch.object(downloads, 'verify_archive', wraps=self.verify_archive)
        self.hashed = hashing.start()
        self.addCleanup(hashing.stop)

    def record(self) -> Path:
        return self.folder / 'model.gguf.verified.json'

    def test_an_unchanged_verified_file_is_not_hashed_again(self):
        downloads.verify_once(self.path, self.digest)
        downloads.verify_once(self.path, self.digest)
        self.assertEqual(self.hashed.call_count, 1)
        stat = os.stat(self.path)
        self.assertEqual(json.loads(self.record().read_text()), {
            'path': os.path.abspath(self.path), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
            'inode': stat.st_ino, 'sha256': self.digest})
        # Written by a rename into place: nothing else is left in the folder.
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['model.gguf', 'model.gguf.verified.json'])

    def test_a_changed_file_is_hashed_again_and_fails(self):
        cases = {
            'content, same size, later mtime': lambda: (self.path.write_bytes(b'GGUF weighTs'),
                                                        os.utime(self.path, ns=(0, self.mtime + 10 ** 9))),
            'content, same size and mtime, replaced': self.replace_keeping_mtime,
            'size': lambda: self.path.write_bytes(b'GGUF weights, longer'),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.path.write_bytes(b'GGUF weights')
                downloads.verify_once(self.path, self.digest)
                self.mtime = os.stat(self.path).st_mtime_ns
                self.hashed.reset_mock()
                change()
                with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
                    downloads.verify_once(self.path, self.digest)
                self.assertEqual(self.hashed.call_count, 1)

    def replace_keeping_mtime(self):
        other = self.folder / 'other.gguf'
        other.write_bytes(b'GGUF weighTs')
        os.utime(other, ns=(0, self.mtime))
        os.replace(other, self.path)

    def test_a_missing_garbled_or_different_record_verifies_again(self):
        downloads.verify_once(self.path, self.digest)
        good = self.record().read_text()
        for name, text in {'garbled': good[:-5], 'not an object': '[]', 'other digest':
                           good.replace(self.digest, 'f' * 64), 'other path': good.replace('model.gguf', 'x.gguf')}.items():
            with self.subTest(name):
                self.record().write_text(text)
                self.hashed.reset_mock()
                downloads.verify_once(self.path, self.digest)
                self.assertEqual(self.hashed.call_count, 1)
                self.assertEqual(self.record().read_text(), good)
        self.record().unlink()
        self.hashed.reset_mock()
        downloads.verify_once(self.path, self.digest)
        self.assertEqual(self.hashed.call_count, 1)

    def test_a_failed_check_records_nothing(self):
        with self.assertRaises(ValueError):
            downloads.verify_once(self.path, 'f' * 64)
        self.assertFalse(self.record().exists())

    def test_a_file_that_changes_while_it_is_hashed_records_nothing(self):
        def hash_then_touch(path, expected):
            self.verify_archive(path, expected)
            os.utime(path, ns=(0, os.stat(path).st_mtime_ns + 10 ** 9))
        self.hashed.side_effect = hash_then_touch
        downloads.verify_once(self.path, self.digest)
        self.assertFalse(self.record().exists())

    def test_a_record_that_cannot_be_written_leaves_nothing_behind(self):
        with patch('os.replace', side_effect=PermissionError('in use')):
            downloads.verify_once(self.path, self.digest)
        self.assertEqual([p.name for p in self.folder.iterdir()], ['model.gguf'])

    @patch("imprint.mlx_runtime.enabled", new=lambda: False)
    def test_each_process_loading_the_default_gguf_hashes_it_once(self):
        key = hashlib.sha256(f'{profiles.EMBEDDING_REPO}@{profiles.EMBEDDING_REVISION}'.encode()).hexdigest()[:16]
        path = self.folder / 'models' / 'embeddings' / key / profiles.EMBEDDING_FILE
        path.parent.mkdir(parents=True)
        path.write_bytes(b'GGUF weights')
        model = MagicMock()
        model.tokenize.side_effect = lambda text, add_bos=True: [0, 1] if add_bos else [1]
        with patch.object(config, 'get_data_dir', return_value=self.folder), \
                patch.object(config, 'MODEL_NAME', profiles.EMBEDDING_REPO), \
                patch.object(config, 'MODEL_REVISION', profiles.EMBEDDING_REVISION), \
                patch.object(config, 'MODEL_FILE', profiles.EMBEDDING_FILE), \
                patch.object(profiles, 'EMBEDDING_SHA256', self.digest), \
                patch.object(embeddings, '_pooling', return_value=0), \
                patch('imprint.llama_runtime.load', return_value=(model, False)) as load:
            for _ in range(3):  # three processes, each loading the model once
                with patch.object(embeddings, '_model', None):
                    embeddings._load(download=False)
        self.assertEqual(load.call_count, 3)
        self.assertEqual(self.hashed.call_count, 1)
        self.assertEqual(self.hashed.call_args.args, (path, self.digest))


if __name__ == '__main__':
    unittest.main()
