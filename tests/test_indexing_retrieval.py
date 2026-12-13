import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient, models
from imprint import vectorstore as vs
from imprint import config
from imprint.source_state import allowed_source, fingerprint, unchanged, missing_sources
from imprint.retrieval import fuse, query_terms


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        self.addCleanup(self.data.cleanup)
        self.data_patch = patch.object(config, 'get_data_dir', return_value=Path(self.data.name))
        self.data_patch.start()
        self.addCleanup(self.data_patch.stop)

    def test_changes_with_preserved_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'app.py'
            path.write_text('first version')
            original = fingerprint(path)
            path.write_text('other version')
            os.utime(path, (original['source_mtime'], original['source_mtime']))
            self.assertFalse(unchanged(fingerprint(path), original))

    def test_pruning_stays_inside_requested_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            states = {'local': {'source_path': str(root / 'gone.py')},
                      'other': {'source_path': str(root.parent / 'elsewhere.py')}, 'legacy': {}}
            from imprint.device import current
            for state in states.values():
                state.update(source_device=current(), source_path_local=True)
            self.assertEqual(missing_sources(states, [directory]), ['local'])

    def test_pruning_normalizes_aliases_without_following_escapes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'root'
            root.mkdir()
            alias = Path(directory) / 'alias'
            outside = Path(directory) / 'outside'
            outside.mkdir()
            try:
                alias.symlink_to(root, target_is_directory=True)
                (root / 'escape').symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f'Directory symlinks unavailable: {error}')
            states = {'local': {'source_path': str(alias / 'gone.py')},
                      'escape': {'source_path': str(root / 'escape' / 'gone.py')}}
            from imprint.device import current
            for state in states.values():
                state.update(source_device=current(), source_path_local=True)
            self.assertEqual(missing_sources(states, [str(root)]), ['local'])
            self.assertEqual(missing_sources(states, [str(alias)]), ['local'])

    def test_secrets_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('.env', '.env.local', 'id_rsa', 'private.key'):
                self.assertFalse(allowed_source(root / name))
            self.assertFalse(allowed_source(root.parent / 'outside.py', root))

    def test_scan_follows_no_links_and_skips_secret_names(self):
        from imprint.cli_index import scan_dir
        with tempfile.TemporaryDirectory() as directory:
            root, outside = Path(directory) / 'root', Path(directory) / 'outside'
            (root / 'sub').mkdir(parents=True)
            outside.mkdir()
            (root / 'app.py').write_text('x = 1\n')
            (root / 'sub' / 'lib.py').write_text('y = 2\n')
            (outside / 'escaped.py').write_text('z = 3\n')
            for name in ('.env.local', 'id_rsa', 'server.key'):
                (root / name).write_text('secret\n')
            try:
                (root / 'alias.py').symlink_to(root / 'app.py')
                (root / 'subalias').symlink_to(root / 'sub', target_is_directory=True)
                (root / 'escape.py').symlink_to(outside / 'escaped.py')
                (root / 'out').symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f'Symlinks unavailable: {error}')
            self.assertEqual(sorted(scan_dir(str(root))), [('app.py', str(root / 'app.py')),
                                                           ('sub/lib.py', str(root / 'sub' / 'lib.py'))])

    @unittest.skipUnless(os.name == 'nt', 'junctions are a Windows directory link')
    def test_scan_follows_no_junctions(self):
        import _winapi
        from imprint.cli_index import scan_dir
        with tempfile.TemporaryDirectory() as directory:
            root, outside = Path(directory) / 'root', Path(directory) / 'outside'
            root.mkdir()
            outside.mkdir()
            (root / 'app.py').write_text('x = 1\n')
            (outside / 'escaped.py').write_text('z = 3\n')
            _winapi.CreateJunction(str(outside), str(root / 'out'))
            self.assertEqual(scan_dir(str(root)), [('app.py', str(root / 'app.py'))])

    def test_scan_resolves_no_path(self):
        # Over \\wsl.localhost every resolved path is a ~23 ms round trip.
        from imprint.cli_index import scan_dir
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'docs').mkdir()
            (root / 'docs' / 'guide.md').write_text('# Guide\n')
            (root / 'service').mkdir()
            (root / 'service' / 'main.py').write_text('x = 1\n')
            refuse = AssertionError('the scan resolved a path')
            with patch('os.path.realpath', side_effect=refuse), patch.object(Path, 'resolve', side_effect=refuse):
                files = scan_dir(str(root), exclude_paths=[str(root / 'service')])
            self.assertEqual(files, [('docs/guide.md', str(root / 'docs' / 'guide.md'))])

    def test_scan_never_lists_git_ignored_directories(self):
        from imprint.cli_index import scan_dir
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src').mkdir()
            (root / 'src' / 'app.py').write_text('x = 1\n')
            (root / 'var' / 'imports').mkdir(parents=True)
            (root / 'var' / 'imports' / 'dump.py').write_text('y = 2\n')
            listed = []
            real_scandir = os.scandir

            def scandir(path='.'):
                if Path(path).name == 'imports':
                    raise PermissionError(13, 'Permission denied', str(path))
                listed.append(Path(path).name)
                return real_scandir(path)

            with patch('imprint.cli_index._git_tracked_files', return_value={'src/app.py'}), \
                    patch('os.scandir', scandir):
                files = scan_dir(str(root))
            self.assertEqual(files, [('src/app.py', str(root / 'src' / 'app.py'))])
            self.assertNotIn('var', listed)

    def test_a_wsl_repository_is_listed_by_its_distributions_git(self):
        from imprint import cli_index
        listed = subprocess.CompletedProcess([], 0, b'src/app.py\0README.md\0', b'')
        with patch.object(cli_index.sys, 'platform', 'win32'), \
                patch('subprocess.CREATE_NO_WINDOW', 0x08000000, create=True), \
                patch.object(cli_index, '_in_git_repository', return_value=True), \
                patch('subprocess.run', return_value=listed) as run:
            files = cli_index._git_tracked_files(r'\\wsl.localhost\Ubuntu\home\me\project')
        self.assertEqual(files, {'src/app.py', 'README.md'})
        self.assertEqual(run.call_args.args[0], ['wsl.exe', '-d', 'Ubuntu', '--exec', 'env', 'LC_ALL=C',
                                                 'git', '-C', '/home/me/project',
                                                 'ls-files', '--cached', '--others', '--exclude-standard', '-z'])
        self.assertEqual(run.call_args.kwargs['env']['WSL_UTF8'], '1')

    def test_a_repository_git_cannot_list_stops_the_scan(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            nested = Path(directory) / 'src'
            nested.mkdir()
            with patch('subprocess.run') as run:
                self.assertIsNone(cli_index._git_tracked_files(str(nested)))
            run.assert_not_called()
            (Path(directory) / '.git').mkdir()
            (Path(directory) / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
            with patch('subprocess.run', side_effect=FileNotFoundError), \
                    self.assertRaisesRegex(OSError, 'git is not installed'):
                cli_index.scan_dir(str(nested))
            refused = subprocess.CompletedProcess([], 128, b'', b'fatal: detected dubious ownership')
            with patch('subprocess.run', return_value=refused), \
                    self.assertRaisesRegex(OSError, 'dubious ownership'):
                cli_index.scan_dir(str(nested))
            # A worktree whose link points nowhere is a broken repository, not a plain folder.
            broken = subprocess.CompletedProcess([], 128, b'', b"fatal: not a git repository: '/repo/.git/worktrees/gone'")
            with patch('subprocess.run', return_value=broken), \
                    self.assertRaisesRegex(OSError, 'worktrees/gone'):
                cli_index.scan_dir(str(nested))

    def test_a_folder_under_a_stray_git_directory_is_a_plain_folder(self):
        # An empty .git directory above the root (one appeared in /tmp, ADR
        # 0263) is no repository to git, which passes over it; nor to the scan.
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / '.git').mkdir()
            nested = Path(directory) / 'project'
            (nested / 'node_modules').mkdir(parents=True)
            (nested / 'node_modules' / 'lib.js').write_text('x = 1\n')
            (nested / 'app.py').write_text('x = 1\n')
            with patch('subprocess.run') as run:
                self.assertIsNone(cli_index._git_tracked_files(str(nested)))
                files = cli_index.scan_dir(str(nested))
            run.assert_not_called()
            self.assertEqual(files, [('app.py', str(nested / 'app.py'))])

    def test_a_folder_git_finds_no_repository_for_is_a_plain_folder(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            # HEAD alone, without objects or refs, is no git directory either.
            (Path(directory) / '.git').mkdir()
            (Path(directory) / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
            nested = Path(directory) / 'project'
            nested.mkdir()
            (nested / 'app.py').write_text('x = 1\n')
            for answer in (b'fatal: not a git repository (or any of the parent directories): .git\n',
                           b'fatal: not a git repository (or any parent up to mount point /)\n'
                           b'Stopping at filesystem boundary (GIT_DISCOVERY_ACROSS_FILESYSTEM not set).\n'):
                with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 128, b'', answer)) as run:
                    self.assertIsNone(cli_index._git_tracked_files(str(nested)))
                # Its answer untranslated, whatever the user's locale.
                self.assertEqual(run.call_args.kwargs['env']['LC_ALL'], 'C')
            if shutil.which('git'):
                with patch.dict(os.environ, {'LANGUAGE': 'de', 'LANG': 'de_DE.UTF-8'}):
                    self.assertIsNone(cli_index._git_tracked_files(str(nested)))
                self.assertEqual(cli_index.scan_dir(str(nested)), [('app.py', str(nested / 'app.py'))])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.data_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_directory.cleanup)
        self.client = QdrantClient(':memory:')
        self.patches = [patch.object(config, 'get_data_dir', return_value=Path(self.data_directory.name)),
                        patch.object(vs, '_get_client', return_value=self.client),
                        patch.object(vs, '_wal_log'), patch.object(config, 'EMBEDDING_DIM', 3),
                        patch('imprint.embeddings.embed_documents_batch', side_effect=lambda texts: [[1., 0., 0.] for _ in texts]),
                        patch('imprint.embeddings.embed_document', return_value=[1., 0., 0.]),
                        patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.]),
                        # Choosing a batch size loads the model (CPU or GPU).
                        patch('imprint.embeddings.default_batch_size', return_value=1),
                        patch('imprint.tagger.derive_zero_shot', return_value=[]),
                        patch.object(self.client, 'create_payload_index')]
        for item in self.patches:
            item.start()
        vs._collections_ready.clear()
        vs._id_caches.clear()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        vs._collections_ready.clear()
        vs._id_caches.clear()
        for item in reversed(self.patches):
            item.stop()
        self.client.close()

    def records(self, texts, project='project', source='project/app.py'):
        return [{'content': text, 'project': project, 'source': source, 'source_type': 'file',
                 'chunk_index': i} for i, text in enumerate(texts)]

    def contents(self, project='project'):
        client, coll = vs._ensure_collection()
        rows, _ = client.scroll(coll, scroll_filter=models.Filter(must=[models.FieldCondition(key='project', match=models.MatchValue(value=project))]), limit=100)
        return sorted(row.payload['content'] for row in rows)

    def test_hybrid_batches_vector_and_first_lexical_read(self):
        client, coll = vs._ensure_collection()
        client.upsert(coll, [models.PointStruct(
            id=1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
            payload={'content': 'needle', 'project': 'project'},
        )])
        with (
            patch.object(client, 'get_collection', wraps=client.get_collection) as metadata,
            patch.object(client, 'query_batch_points', wraps=client.query_batch_points) as batch,
            patch.object(client, 'query_points', wraps=client.query_points) as query,
            patch.object(client, 'scroll', wraps=client.scroll) as scroll,
            patch.object(client, 'count', wraps=client.count) as count,
        ):
            self.assertEqual(vs.search('needle', project='project')[0]['content'], 'needle')
        self.assertEqual((metadata.call_count, batch.call_count, query.call_count,
                          scroll.call_count, count.call_count), (1, 1, 0, 0, 0))
        self.assertEqual(len(batch.call_args.kwargs['requests']), 2)

    def test_lexical_candidates_are_not_crowded_out_by_common_terms(self):
        # A large corpus in miniature (ADR 0172): 30 memories hold the common
        # terms "2026" and "11", the candidate limit is 8, and the meeting
        # sorts last by point id and is semantically unrelated to the query.
        # An any-term scroll read only the first 8 points by id.
        from imprint import retrieval
        client, coll = vs._ensure_collection()
        points = [models.PointStruct(id=i, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]}, payload={
            'content': f'release notes 2026 11 rollout {i}', 'project': 'project', 'source': f'notes/{i}.md',
            '_mid': f'{i:016x}'}) for i in range(1, 31)]
        points += [models.PointStruct(id=99, vector={config.QDRANT_VECTOR_NAME: [0., 1., 0.]}, payload={
            'content': '# meeting 2026-11-11 09:58\nwe planned the launch', 'project': 'meetings',
            'source': 'recording/abc', '_mid': 'f' * 16}),
                   models.PointStruct(id=100, vector={config.QDRANT_VECTOR_NAME: [0., 1., 0.]}, payload={
            'content': 'nu știu ce ședință a fost', 'project': 'meetings', 'source': 'recording/def',
            '_mid': 'e' * 16})]
        client.upsert(coll, points)
        with patch.object(retrieval, 'CANDIDATE_LIMIT', 8):
            # Every term together finds the exact title.
            self.assertEqual(vs.search('Meeting 2026-11-11 09:58', limit=3)[0]['source'], 'recording/abc')
            # No point holds both terms: the rare one is read before the common
            # one, so its point is ranked at all (an any-term scroll never read it).
            self.assertIn('recording/def', [r['source'] for r in vs.search('rollout ședință', limit=20)])
        # The common term fills what the rare one leaves, up to the limit.
        found = vs._lexical_candidates(client, coll, [], ['rollout', 'launch'], 8)
        self.assertEqual([point.id for point in found], [99, 1, 2, 3, 4, 5, 6, 7])

    def test_full_content_identity_and_repeated_chunks(self):
        prefix = 'A' * 220
        records = self.records([prefix + 'one', prefix + 'two', prefix + 'two'])
        inserted, _ = vs.store_batch(records)
        self.assertEqual(inserted, 3)
        self.assertEqual(len(self.contents()), 3)
        self.assertNotIn('_mid', records[0])

    def test_forced_replacement_updates_vectors_for_identical_content(self):
        records = self.records(['unchanged source bytes'])
        vs.replace_source(records, 'project/app.py', 'project')
        with patch('imprint.embeddings.embed_documents_batch', return_value=[[0., 1., 0.]]) as encode:
            self.assertEqual(vs.replace_source(records, 'project/app.py', 'project'), (0, 1))
            encode.assert_not_called()
            self.assertEqual(vs.replace_source(records, 'project/app.py', 'project', force=True), (1, 0))
            encode.assert_called_once()
        rows, _ = self.client.scroll(config.collection_name(), with_vectors=True)
        self.assertEqual(rows[0].vector['dense'], [0., 1., 0.])

    def test_collection_rejects_equal_dimension_model_changes(self):
        vs.store_batch(self.records(['indexed with original profile']))
        vs._collections_ready.clear()
        with patch.object(config, 'embedding_identity', return_value='different-same-dimension-model'):
            with self.assertRaisesRegex(ValueError, 'profile mismatch'):
                vs.store_batch(self.records(['new content']))

    def test_a_collection_on_disk_that_qdrant_does_not_list_is_never_replaced(self):
        # Qdrant skips a collection it cannot load (a missing config.json, a
        # format another version wrote). Creating one of the same name then
        # replaces its directory, and memories stored with `store` have no
        # other copy (docs/evaluation/reliability.md).
        on_disk = Path(self.data_directory.name) / 'qdrant_storage' / 'collections' / config.collection_name()
        for written in ('0/wal/open-1', '0/segments/b9ec60cb/segment.json'):
            with self.subTest(written=written):
                (on_disk / written).parent.mkdir(parents=True, exist_ok=True)
                (on_disk / written).write_bytes(b'{}')
                with patch('imprint.qdrant_runner.DISABLE_SPAWN', False):
                    with self.assertRaises(vs.CollectionUnavailableError) as raised:
                        vs._ensure_collection()
                self.assertIn('qdrant.log', str(raised.exception))
                self.assertFalse(self.client.collection_exists(config.collection_name()))
                self.assertTrue((on_disk / written).is_file())
                shutil.rmtree(on_disk)

    def test_a_collection_whose_creation_was_cut_short_is_set_aside_and_created(self):
        # Qdrant logs a write in the shard's WAL before acknowledging it, and a
        # segment holding points has its segment.json. A creation stopped
        # before either (Qdrant died under a file-size limit) never held a
        # memory; refusing it would stop every later write.
        data = Path(self.data_directory.name)
        on_disk = data / 'qdrant_storage' / 'collections' / config.collection_name()
        payload = on_disk / '0' / 'segments' / 'b9ec60cb' / 'payload_storage'
        payload.mkdir(parents=True)
        (payload / 'tracker.dat').write_bytes(b'\0' * 64)
        with patch('imprint.qdrant_runner.DISABLE_SPAWN', False), self.assertLogs('imprint', 'WARNING') as logged:
            vs._ensure_collection()
        self.assertTrue(self.client.collection_exists(config.collection_name()))
        self.assertFalse(on_disk.exists())
        kept = list((data / 'qdrant_set_aside').glob(f'{config.collection_name()}-*/0/segments/b9ec60cb/payload_storage/tracker.dat'))
        self.assertEqual(len(kept), 1)
        self.assertIn('qdrant_set_aside', '\n'.join(logged.output))

    def test_a_remote_qdrant_creates_collections_whatever_the_local_folder_holds(self):
        on_disk = Path(self.data_directory.name) / 'qdrant_storage' / 'collections' / config.collection_name()
        on_disk.mkdir(parents=True)
        with patch('imprint.qdrant_runner.DISABLE_SPAWN', True):
            vs._ensure_collection()
        self.assertTrue(self.client.collection_exists(config.collection_name()))

    def test_legacy_nonempty_collection_requires_explicit_rebuild(self):
        self.client.create_collection(config.collection_name(), vectors_config={'dense': models.VectorParams(size=3, distance=models.Distance.COSINE)})
        self.client.upsert(config.collection_name(), [models.PointStruct(id=1, vector={'dense': [1., 0., 0.]})])
        with self.assertRaisesRegex(ValueError, 'unversioned'):
            vs._ensure_collection()

    def stored_vectors(self):
        rows, _ = self.client.scroll(config.collection_name(), with_payload=['_mid', 'content'], with_vectors=True)
        return {row.payload['content']: (row.payload['_mid'], row.vector['dense']) for row in rows}

    def test_a_vector_from_another_embedding_profile_is_embedded_here(self):
        # An Apple Silicon device on MLX and a llama.cpp device have different
        # embedding identities; their memories still reach each other (ADR 0420).
        same, foreign, legacy, absent = self.records(['same profile', 'mlx profile', 'no identity', 'no vector'])
        same.update(vector=[0., 0., 1.], embedding_identity=config.embedding_identity())
        foreign.update(vector=[0.5] * 768, embedding_identity='mlx-profile')
        legacy.update(vector=[0., 1., 0.])
        absent.update(embedding_identity='mlx-profile')
        with patch('imprint.embeddings.embed_documents_batch',
                   side_effect=lambda texts: [[1., 0., 0.] for _ in texts]) as encode:
            self.assertEqual(vs.store_batch_precomputed([same, foreign, legacy, absent]), (4, 0, 0))
        self.assertEqual(sorted(encode.call_args.args[0]), ['mlx profile', 'no identity', 'no vector'])
        stored = self.stored_vectors()
        self.assertEqual(stored['same profile'][1], [0., 0., 1.])
        for content in ('mlx profile', 'no identity', 'no vector'):
            self.assertEqual(stored[content][1], [1., 0., 0.])
        for record in (same, foreign, legacy, absent):
            self.assertEqual(stored[record['content']][0],
                             vs._make_id(record['content'], 'project', 'project/app.py', record['chunk_index']))

    def test_a_vector_from_this_profile_must_still_fit_it(self):
        record = {**self.records(['synced content'])[0], 'embedding_identity': config.embedding_identity()}
        for vector in ([1., 0.], [1., float('nan'), 0.], None, 'not a vector'):
            with self.subTest(vector=vector), patch('imprint.embeddings.embed_documents_batch') as encode:
                with self.assertRaisesRegex(ValueError, 'configured dimension'):
                    vs.store_batch_precomputed([{**record, 'vector': vector}])
                encode.assert_not_called()
        self.assertEqual(self.contents(), [])

    def test_a_memory_held_here_is_not_embedded_again_whatever_its_profile(self):
        mid = vs.store('A durable note', project='project', source='manual')
        before = self.stored_vectors()['A durable note']
        received = {**self.received(mid, tags={'domain': ['auth']}, type='decision', tagged_at=2000.0),
                    'vector': [0.5] * 768, 'embedding_identity': 'mlx-profile'}
        with patch('imprint.embeddings.embed_documents_batch') as encode:
            self.assertEqual(vs.store_batch_precomputed([received]), (0, 1, 0))
        encode.assert_not_called()
        self.assertEqual(self.stored_vectors()['A durable note'], before)
        self.assertEqual(self.classification(mid)['type'], 'decision')

    def test_sync_preserves_note_identity_and_rejects_unrelated_ids(self):
        mid = vs.store('A durable note', project='project', source='manual')
        record = {'content': 'A durable note', 'project': 'project', 'source': 'manual',
                  'chunk_index': 0, 'id': mid, 'vector': [1., 0., 0.],
                  'embedding_identity': config.embedding_identity()}
        self.assertEqual(vs.store_batch_precomputed([record]), (0, 0, 1))
        record['id'] = 'aaaaaaaaaaaaaaaa'
        with self.assertRaisesRegex(ValueError, 'logical ID'):
            vs.store_batch_precomputed([record])

    def received(self, mid, **classification):
        return {'content': 'A durable note', 'project': 'project', 'source': 'manual', 'chunk_index': 0,
                'id': mid, 'vector': [1., 0., 0.], 'embedding_identity': config.embedding_identity(),
                **classification}

    def classification(self, mid):
        point = self.client.retrieve(config.collection_name(), [vs._point_uuid(mid)], with_payload=True)[0]
        return {key: point.payload.get(key) for key in ('tags', 'type', 'llm_tagged', 'tagged_at')}

    def test_a_newer_received_classification_replaces_the_local_one(self):
        mid = vs.store('A durable note', project='project', source='manual')
        retagged = {'tags': {'domain': ['auth'], 'topics': ['token-refresh']}, 'type': 'decision',
                    'llm_tagged': True, 'tagged_at': 2000.0}
        self.assertEqual(vs.store_batch_precomputed([self.received(mid, **retagged)]), (0, 1, 0))
        self.assertEqual(self.classification(mid), {
            'tags': {'lang': '', 'layer': '', 'kind': '', 'domain': ['auth'], 'topics': ['token-refresh']},
            'type': 'decision', 'llm_tagged': True, 'tagged_at': 2000.0})

    def test_an_older_or_equal_received_classification_is_ignored(self):
        mid = vs.store('A durable note', project='project', source='manual')
        client, coll = vs._ensure_collection()
        with patch('imprint.vectorstore.time.time', return_value=2000.0):
            vs.set_classifications(client, coll, [(vs._point_uuid(mid), {'domain': ['local']}, 'pattern')])
        local = self.classification(mid)
        for stamp in (1999.0, local['tagged_at']):
            stale = {'tags': {'domain': ['stale']}, 'type': 'bug', 'tagged_at': stamp}
            self.assertEqual(vs.store_batch_precomputed([self.received(mid, **stale)]), (0, 0, 1))
        self.assertEqual(self.classification(mid), local)

    def test_a_local_retag_supersedes_the_stamp_it_replaces_whatever_the_clock(self):
        mid = vs.store('A durable note', project='project', source='manual')
        client, coll = vs._ensure_collection()
        point = vs._point_uuid(mid)
        vs.store_batch_precomputed([self.received(mid, tags={'domain': ['peer']}, tagged_at=5000.0)])
        with patch('imprint.vectorstore.time.time', return_value=100.0):  # this clock is far behind
            vs.set_classifications(client, coll, [(point, {'domain': ['local']}, '')])
        self.assertGreater(self.classification(mid)['tagged_at'], 5000.0)
        self.assertEqual(self.classification(mid)['tags']['domain'], ['local'])

    def test_force_refresh_bypasses_unchanged_file_hashes(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'app.py'
            path.write_text('unchanged implementation with useful source content')
            settings = lambda key: (False, 'env') if key.startswith(('tagger.', 'redact.')) else (2_000_000, 'default')
            with patch('sys.argv', ['index', directory, directory + ':fixture']), \
                 patch('imprint.config_schema.resolve', side_effect=settings), \
                 patch('imprint.chunker.chunk_file', side_effect=lambda text, *args, **kwargs: [(text, 0)]), \
                 patch('imprint.tagger.build_payload_tags', return_value={}), \
                 patch('imprint.embeddings.embed_documents_batch', return_value=[[1., 0., 0.]]) as encode, \
                 contextlib.redirect_stdout(io.StringIO()):
                cli_index.main()
                encode.reset_mock()
                cli_index.main(command='refresh')
                encode.assert_not_called()
                with patch('sys.argv', ['refresh', '--force', directory, directory + ':fixture']):
                    cli_index.main(command='refresh')
                encode.assert_called_once()

    def test_ingest_names_a_repository_git_cannot_list(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / '.git').mkdir()
            (Path(directory) / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
            (Path(directory) / 'app.py').write_text('x = 1\n')
            stderr = io.StringIO()
            with patch('sys.argv', ['index', directory, directory + ':fixture']), \
                 patch('subprocess.run', side_effect=FileNotFoundError), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr), \
                 self.assertRaises(SystemExit) as stopped:
                cli_index.main()
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn('Cannot scan:', stderr.getvalue())
            self.assertIn('git is not installed', stderr.getvalue())

    def test_replacement_preserves_old_source_on_embedding_failure(self):
        vs.replace_source(self.records(['old complete content']), 'project/app.py', 'project')
        with patch('imprint.embeddings.embed_documents_batch', side_effect=RuntimeError('embedding unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'embedding unavailable'):
                vs.replace_source(self.records(['new content']), 'project/app.py', 'project')
        self.assertEqual(self.contents(), ['old complete content'])

    def test_concurrent_replacements_of_one_source_leave_one_complete_version(self):
        # Two writers that both store before either prunes each deleted the
        # other's chunks: the source ended empty or a writer failed on its
        # own deleted points (docs/evaluation/reliability.md).
        import threading
        both_stored = threading.Barrier(2)
        store = vs._store_redacted

        def store_then_wait(*args, **kwargs):
            stored = store(*args, **kwargs)
            try:
                both_stored.wait(timeout=1)
            except threading.BrokenBarrierError:
                pass
            return stored

        versions = {name: [f'{name} chunk {i}' for i in range(3)] for name in ('first', 'second')}
        errors = []

        def replace(name):
            try:
                vs.replace_source(self.records(versions[name]), 'project/app.py', 'project')
            except Exception as error:
                errors.append(error)

        with patch.object(vs, '_store_redacted', side_effect=store_then_wait):
            writers = [threading.Thread(target=replace, args=(name,)) for name in versions]
            for writer in writers:
                writer.start()
            for writer in writers:
                writer.join()
        self.assertEqual(errors, [])
        self.assertIn(self.contents(), [sorted(chunks) for chunks in versions.values()])

    def test_refresh_fetches_again_a_url_an_interrupted_replacement_left_half_new(self):
        # A replacement interrupted after storing the new chunks and before
        # pruning the old ones leaves both. The refresh read the etag of
        # whichever chunk came first, so when the new one did, every HEAD
        # check matched and the old text stayed searchable (T-q2fcw).
        from imprint import cli_ingest_url, extractors, source_snapshots
        delete = self.client.delete

        def killed_before_pruning(*args, **kwargs):
            if isinstance(kwargs.get('points_selector'), models.FilterSelector):
                raise RuntimeError('killed before pruning')
            return delete(*args, **kwargs)

        def ingest(url, text, etag, interrupted=False):
            doc = extractors.ExtractedDoc(text=text, metadata={'etag': etag})
            with patch.object(cli_ingest_url.url_ext, 'fetch', return_value=[doc]) as fetch, \
                 patch.object(cli_ingest_url.url_ext, 'head_check', return_value={'etag': etag}), \
                 patch.object(self.client, 'delete', side_effect=killed_before_pruning if interrupted else delete):
                return cli_ingest_url.ingest_one(url, 'web', vs.get_url_sources())[1], fetch.called

        scroll = vs._scroll_all
        old, new = 'Old page about alpha.\n\n' * 40, 'New page about omega.\n\n' * 40
        for first in ('v1', 'v2'):
            with self.subTest(first_chunk=first):
                url = f'https://example.test/{first}'
                ingest(url, old, 'v1')
                with self.assertRaisesRegex(RuntimeError, 'killed'):
                    ingest(url, new, 'v2', interrupted=True)
                with patch.object(vs, '_scroll_all', side_effect=lambda *a, **k: sorted(
                        scroll(*a, **k), key=lambda row: row.get('etag') != first)):
                    self.assertEqual(ingest(url, new, 'v2'), ('stored', True))
                rows = [row for row in scroll(['source', 'content'], workspace=None) if row['source'] == url]
                self.assertTrue(rows)
                self.assertFalse([row for row in rows if 'alpha' in row['content']])
                report = source_snapshots.integrity(source_snapshots.get(url, 'web'))
                self.assertTrue(report['complete'], report)
                self.assertEqual(report.get('extra_chunks'), 0, report)
                self.assertEqual(ingest(url, new, 'v2'), ('skipped-unchanged', False))
        # Stopped after pruning, before publishing: the chunks agree, but not
        # with the snapshot, which still holds the old page.
        url = 'https://example.test/unpublished'
        ingest(url, old, 'v1')
        with patch.object(source_snapshots, 'publish', side_effect=RuntimeError('killed before publishing')), \
             self.assertRaisesRegex(RuntimeError, 'killed'):
            ingest(url, new, 'v2')
        self.assertEqual(vs.get_url_sources()[url]['etag'], '')
        self.assertEqual(ingest(url, new, 'v2'), ('stored', True))
        self.assertTrue(source_snapshots.integrity(source_snapshots.get(url, 'web'))['complete'])
        self.assertIn('omega', source_snapshots.get(url, 'web')['text'])

    def test_a_note_stored_under_a_urls_source_neither_refetches_the_page_nor_goes(self):
        # Only the URL's own chunks are compared with its snapshot: a memory
        # stored with the page's address as its source made an unchanged page
        # look half replaced, and the refetch's pruning deleted the memory.
        from imprint import cli_ingest_url, extractors
        url, text = 'https://example.test/noted', 'A page about kappa.\n\n' * 40

        def ingest():
            doc = extractors.ExtractedDoc(text=text, metadata={'etag': 'v1'})
            with patch.object(cli_ingest_url.url_ext, 'fetch', return_value=[doc]) as fetch, \
                 patch.object(cli_ingest_url.url_ext, 'head_check', return_value={'etag': 'v1'}):
                return cli_ingest_url.ingest_one(url, 'web', vs.get_url_sources())[1], fetch.called

        self.assertEqual(ingest(), ('stored', True))
        vs.store_batch([{'content': 'My note on this page.', 'project': 'web', 'source': url,
                         'source_type': 'content', 'chunk_index': 0}])

        self.assertEqual(vs.get_url_sources()[url]['etag'], 'v1')
        self.assertEqual(ingest(), ('skipped-unchanged', False))
        self.assertIn('My note on this page.', self.contents('web'))

    def test_replacement_prunes_old_chunks_without_cross_project_deletion(self):
        vs.store_batch(self.records(['old chunk', 'removed chunk']))
        vs.store_batch(self.records(['other project content'], project='other'))
        vs.replace_source(self.records(['new chunk']), 'project/app.py', 'project')
        self.assertEqual(self.contents(), ['new chunk'])
        self.assertEqual(self.contents('other'), ['other project content'])
        vs.replace_source(self.records(['new chunk']), 'project/app.py', 'project')
        self.assertEqual(self.contents(), ['new chunk'])

    def test_incomplete_embedding_batch_never_prunes(self):
        vs.store_batch(self.records(['old content']))
        with patch('imprint.embeddings.embed_documents_batch', return_value=[]):
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                vs.replace_source(self.records(['replacement']), 'project/app.py', 'project')
        self.assertEqual(self.contents(), ['old content'])

    def test_cross_process_deletion_cannot_make_cached_ids_skip_replacement(self):
        records = self.records(['restore this content'])
        vs.store_batch(records)
        vs._get_existing_ids()  # Simulate an MCP process holding an old cache.
        _, coll = vs._ensure_collection()
        self.client.delete(coll, models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key='project', match=models.MatchValue(value='project'))])))
        vs.replace_source(records, 'project/app.py', 'project')
        self.assertEqual(self.contents(), ['restore this content'])

    def test_storage_cleanup_failure_is_visible(self):
        with patch.object(self.client, 'delete', side_effect=RuntimeError('storage unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'storage unavailable'):
                vs.delete_by_source('project/app.py', project='project')

    def test_logical_memory_id_can_be_read(self):
        from imprint.cli_viz import get_memory
        mid = vs.store('A durable decision', project='project', type='decision')
        self.assertEqual(get_memory(mid)['content'], 'A durable decision')
        self.assertEqual(get_memory(vs._point_uuid(mid))['content'], 'A durable decision')

    def test_index_refresh_and_deletion_share_fingerprints(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'app.py'
            path.write_text('first implementation of the source')
            settings = lambda key: (False, 'env') if key.startswith(('tagger.', 'redact.')) else (2_000_000, 'default')
            with patch('sys.argv', ['index', directory, directory + ':fixture']), \
                 patch('imprint.config_schema.resolve', side_effect=settings), \
                 patch('imprint.chunker.chunk_file', side_effect=lambda text, *args, **kwargs: [(text, 0)]), \
                 patch('imprint.tagger.build_payload_tags', return_value={}), \
                 contextlib.redirect_stdout(io.StringIO()):
                cli_index.main()
                old_time = path.stat().st_mtime
                path.write_text('other implementation of the source')
                os.utime(path, (old_time, old_time))
                cli_index.main(command='refresh')
                self.assertEqual(self.contents('fixture'), ['other implementation of the source'])
                path.unlink()
                cli_index.main(command='refresh')
                self.assertEqual(self.contents('fixture'), [])
                path.write_text('source before clearing')
                cli_index.main(command='refresh')
                path.write_text('')
                cli_index.main(command='refresh')
                self.assertEqual(self.contents('fixture'), [])

    def test_single_file_handles_large_empty_and_invalid_text(self):
        from imprint import cli_index
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'single.py'
            settings = lambda key: (False, 'env') if key.startswith(('tagger.', 'redact.')) else (2_000_000, 'default')
            with patch('imprint.config_schema.resolve', side_effect=settings), \
                 patch('imprint.chunker.chunk_file', side_effect=lambda text, *args, **kwargs: [(text, 0)]), \
                 patch('imprint.tagger.build_payload_tags', return_value={}), \
                 contextlib.redirect_stdout(io.StringIO()):
                for newline in ('\n', '\r\n'):
                    with self.subTest(newline=repr(newline)):
                        content = ('large source content' + newline) * 3000
                        # Text-mode writes translate LF to CRLF on Windows.
                        # Ingestion now preserves the bytes actually written.
                        path.write_bytes(content.encode('utf-8'))
                        cli_index.ingest_single_file(str(path), 'fixture')
                        # A failed assertEqual on thousands of near-identical
                        # lines spends minutes constructing a difflib report.
                        self.assertTrue(self.contents('fixture') == [content],
                                        'Large source did not retain its exact line endings')
                        path.write_bytes(b'\xff invalid UTF-8')
                        with self.assertRaises(UnicodeDecodeError):
                            cli_index.ingest_single_file(str(path), 'fixture')
                        self.assertTrue(self.contents('fixture') == [content],
                                        'Invalid UTF-8 replaced the prior source')
                        path.write_bytes(b'')
                        cli_index.ingest_single_file(str(path), 'fixture')
                        self.assertEqual(self.contents('fixture'), [])


class RetrievalTests(unittest.TestCase):
    def test_identifier_found_by_lexical_path_is_not_lost(self):
        semantic = [{'id': 'semantic', 'content': 'general background information', 'similarity': .7}]
        lexical = [{'id': 'exact', 'content': 'def rotate_refresh_token(): pass', 'similarity': 0.}]
        results = fuse('rotate_refresh_token', semantic, lexical)
        self.assertEqual(results[0]['id'], 'exact')
        self.assertEqual(results[0]['match_type'], 'lexical')

    def test_a_verbatim_query_outranks_rows_merely_in_both_lists(self):
        both = [{'id': f'both{i}', 'content': 'meeting notes for 2026 and 11 more', 'similarity': .6} for i in range(10)]
        exact = {'id': 'exact', 'content': '# Meeting  2026-11-11 09:58\nlaunch plan', 'similarity': 0.}
        results = fuse('Meeting 2026-11-11 09:58', both, [*both, exact])
        self.assertEqual(results[0]['id'], 'exact')
        # One term has no separate phrase list: semantic and lexical decide.
        self.assertEqual(fuse('meeting', both, [*both, exact])[0]['id'], 'both0')

    def test_fusion_order_is_deterministic_and_deduplicated(self):
        rows = [{'id': 'b', 'content': 'retry connection'}, {'id': 'a', 'content': 'retry connection'}]
        result = fuse('retry', rows, list(reversed(rows)))
        self.assertEqual(len(result), 2)
        self.assertEqual(result, fuse('retry', rows, rows))
        self.assertEqual(query_terms('How should we use rotate_token?'), ['rotate_token'])
