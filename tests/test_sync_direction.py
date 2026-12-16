import asyncio
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import test_indexing_retrieval as indexing
from imprint import cli_migrate, config, imprint_graph as kg, queue, sync_ws, vectorstore as vs
from imprint.sync_ws import SyncPolicy, parse_grant, plan_sync
from dashboard_client import person_headers

BOTH, SEND, RECEIVE = (SyncPolicy.parse(direction) for direction in ('both', 'send', 'receive'))


class PolicyTests(unittest.TestCase):
    def test_hello_embedding_identity_is_optional_and_validated_before_truncation(self):
        with patch('imprint.device.current', return_value={'id': 'deadbeef'}):
            hello = sync_ws.get_device_identity()
        self.assertEqual(hello['embedding_identity'], config.embedding_identity())
        self.assertEqual(sync_ws._peer_info({**hello, 'future': 'ignored'}), hello)
        hello.pop('embedding_identity')
        self.assertEqual(sync_ws._peer_info(hello), hello)
        for bad in (None, 42, '', 'f' * 63, 'f' * 65, 'g' * 64):
            with self.subTest(bad=bad), self.assertRaises(sync_ws.HandshakeError):
                sync_ws._peer_info({**hello, 'embedding_identity': bad})

    def test_direction_parsing_and_handshake_grant(self):
        self.assertEqual(BOTH.grant(), {'pull': True, 'push': True})
        self.assertEqual(SEND.grant(), {'pull': True, 'push': False})
        self.assertEqual(RECEIVE.grant(), {'pull': False, 'push': True})
        for bad in ('sideways', '', None, ['send'], 'SEND'):
            with self.assertRaises(ValueError):
                SyncPolicy.parse(bad)

    def test_grant_must_be_an_object_and_missing_phases_are_refused(self):
        for body in ('ok', None, '', ['pull']):
            with self.assertRaises(ValueError):
                parse_grant(body)
        self.assertEqual(parse_grant({'pull': True, 'push': False}), {'pull': True, 'push': False})
        self.assertEqual(parse_grant({'pull': True}), {'pull': True, 'push': False})
        self.assertEqual(parse_grant({'pull': 'yes', 'push': 1}), {'pull': False, 'push': False})

    def test_plan_is_the_intersection_with_reasons(self):
        cases = [
            (BOTH, BOTH, True, True, ()),
            (SEND, BOTH, True, False, ('push skipped (the provider is send-only)',)),
            (RECEIVE, BOTH, False, True, ('pull skipped (the provider is receive-only)',)),
            (BOTH, RECEIVE, True, False, ('push skipped (this machine is receive-only)',)),
            (BOTH, SEND, False, True, ('pull skipped (this machine is send-only)',)),
            (SEND, RECEIVE, True, False, ('push skipped (this machine is receive-only)',)),
        ]
        for provider, local, pull, push, skipped in cases:
            plan = plan_sync(provider.grant(), local)
            self.assertEqual((plan.pull, plan.push, plan.skipped), (pull, push, skipped))
        with self.assertRaisesRegex(ValueError, r'^nothing to sync: pull skipped \(this machine is send-only\), '
                                                r'push skipped \(the provider is send-only\)$'):
            plan_sync(SEND.grant(), SEND)
        with self.assertRaisesRegex(ValueError, r'^nothing to sync: pull skipped \(the provider is receive-only\), '
                                                r'push skipped \(this machine is receive-only\)$'):
            plan_sync(RECEIVE.grant(), RECEIVE)

    def test_migrate_copy_reaches_the_cli(self):
        args = queue.build_command_args('migrate', {'from': 'default', 'to': 'team', 'project': 'p', 'copy': True})
        self.assertEqual(args, ['--from', 'default', '--to', 'team', '--project', 'p', '--copy'])
        self.assertNotIn('--copy', queue.build_command_args('migrate', {'from': 'a', 'to': 'b', 'project': 'p'}))


class WorkspaceSyncStorageTests(unittest.TestCase):
    setUp = indexing.StorageTests.setUp
    cleanup = indexing.StorageTests.cleanup
    records = indexing.StorageTests.records

    def prepare(self):
        self.addCleanup(kg._close_all)
        env = patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})
        env.start()
        self.addCleanup(env.stop)
        vs.store_batch(self.records(['shared one', 'shared two'], project='shared', source='shared/a.md'))
        vs.store_batch(self.records(['private'], project='private', source='private/b.md'))
        kg.add('team', 'uses', 'qdrant', source='shared/a.md')

    def count(self, workspace, project=None):
        client, coll = vs._ensure_collection(workspace)
        flt = cli_migrate._build_filter(project, '', '') if project else None
        return client.count(coll, count_filter=flt, exact=True).count

    def test_export_and_import_use_the_explicit_workspace_not_the_active_one(self):
        self.prepare()
        config.register_workspace('team')
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False) as buffer:
            buffer.write('\n'.join(sync_ws.stream_export_lines('default')) + '\n')
        self.addCleanup(os.unlink, buffer.name)
        stats = sync_ws.process_import_buffer(buffer.name, 'team')
        self.assertEqual(stats['memories'], {'inserted': 3, 'updated': 0, 'skipped': 0})
        self.assertEqual(stats['facts'], {'inserted': 1, 'updated': 0, 'skipped': 0})
        self.assertEqual(self.count('team'), 3)
        self.assertEqual(kg.count(workspace='team'), 1)
        self.assertEqual(config.get_active_workspace(), 'default')

    def sync(self, sender, receiver):
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False) as buffer:
            buffer.write('\n'.join(sync_ws.stream_export_lines(sender)) + '\n')
        self.addCleanup(os.unlink, buffer.name)
        return sync_ws.process_import_buffer(buffer.name, receiver)['memories']

    def tags(self, workspace, content):
        client, coll = vs._ensure_collection(workspace)
        rows, _ = client.scroll(coll, with_payload=True, limit=100)
        return next(row for row in rows if row.payload['content'] == content).payload

    def retag(self, workspace, content, domain, kind=''):
        client, coll = vs._ensure_collection(workspace)
        rows, _ = client.scroll(coll, with_payload=['content'], limit=100)
        point = next(row.id for row in rows if row.payload['content'] == content)
        vs.set_classifications(client, coll, [(point, {'domain': [domain]}, kind)])

    def test_a_retag_on_either_device_reaches_the_other(self):
        """Workspaces stand in for devices A (default) and B (team)."""
        self.prepare()
        config.register_workspace('team')
        self.assertEqual(self.sync('default', 'team'), {'inserted': 3, 'updated': 0, 'skipped': 0})

        self.retag('team', 'shared one', 'from-b', 'decision')
        self.assertEqual(self.sync('team', 'default'), {'inserted': 0, 'updated': 1, 'skipped': 2})
        on_a, on_b = self.tags('default', 'shared one'), self.tags('team', 'shared one')
        for key in ('tags', 'type', 'llm_tagged', 'tagged_at'):
            self.assertEqual(on_a[key], on_b[key], key)
        self.assertEqual((on_a['tags']['domain'], on_a['type'], on_a['llm_tagged']), (['from-b'], 'decision', True))
        # Converged: syncing either way changes nothing.
        self.assertEqual(self.sync('default', 'team')['updated'], 0)
        self.assertEqual(self.sync('team', 'default')['updated'], 0)

        # A's clock runs far behind B's, yet A's later retag still wins.
        with patch('imprint.vectorstore.time.time', return_value=1.0):
            self.retag('default', 'shared one', 'from-a')
        self.assertEqual(self.sync('default', 'team')['updated'], 1)
        self.assertEqual(self.tags('team', 'shared one')['tags']['domain'], ['from-a'])

    def test_migrate_copy_keeps_source_and_repeats_without_duplicates(self):
        self.prepare()
        for _ in range(2):
            copied, scanned, facts = cli_migrate.migrate('default', 'team', project='shared', copy=True)
            self.assertEqual((copied, scanned), (2, 2))
        self.assertEqual(facts, 0)  # the second run finds the fact already present
        self.assertEqual(self.count('default', 'shared'), 2)
        self.assertEqual(self.count('team'), 2)
        self.assertEqual(kg.count(workspace='team'), 1)
        self.assertIn('team', config.get_known_workspaces())
        self.assertEqual(config.get_active_workspace(), 'default')

    def test_migrating_a_project_takes_the_facts_of_sources_moved_into_it(self):
        from imprint import projects
        self.prepare()
        vs.store_batch(self.records(['brief'], project='Desktop', source='Desktop/brief.pdf'))
        kg.add('brief', 'describes', 'naming', source='Desktop/brief.pdf')
        projects.move('Desktop', 'shared', ['Desktop/brief.pdf'], apply=True)
        copied, _, facts = cli_migrate.migrate('default', 'team', project='shared', copy=True)
        self.assertEqual((copied, facts), (3, 2))
        objects = {fact['object'] for fact in kg.query(workspace='team')}
        self.assertEqual(objects, {'qdrant', 'naming'})

    def test_dry_run_changes_nothing_and_move_removes_source(self):
        from imprint import note_journal

        self.prepare()
        cli_migrate.migrate('default', 'curated', project='shared', dry_run=True)
        self.assertNotIn('curated', config.get_known_workspaces())
        self.assertNotIn(config.collection_name('curated'), {c.name for c in self.client.get_collections().collections})
        self.assertFalse(config.graph_db_path('curated').exists())
        moved, _, _ = cli_migrate.migrate('default', 'curated', project='shared')
        self.assertEqual(moved, 2)
        self.assertEqual(self.count('default', 'shared'), 0)
        self.assertEqual(self.count('default', 'private'), 1)
        self.assertEqual([row['payload']['project'] for row in note_journal.all_payloads('default')],
                         ['private'])
        self.assertEqual(len(note_journal.all_payloads('curated')), 2)
        with self.assertRaisesRegex(ValueError, 'does not exist'):
            cli_migrate.migrate('nowhere', 'curated', project='shared')

    def receive(self, memories, *, delta=False):
        """A peer's stream of these memories and one fact, through the
        stream receiver as full sync (``delta=False``) or delta sync reads
        it: the import buffer it writes."""
        frames = [{'kind': 'meta', 'datasets': {'memories': len(memories), 'facts': 1}, 'vectors': True},
                  {'kind': 'batch', 'dataset': 'memories', 'seq': 1, 'records': memories},
                  {'kind': 'batch', 'dataset': 'facts', 'seq': 1, 'records': [{
                      'subject': 'mac', 'predicate': 'runs', 'object': 'mlx', 'valid_from': 1.0, 'ended': None,
                      'source': '', 'recorded_device': {}}]},
                  {'kind': 'done'}]

        class Peer:
            def __init__(self, frames):
                self.frames = iter(frames)

            async def recv(self, timeout=None):
                return next(self.frames)

        async def run():
            out = io.StringIO()
            if delta:
                stream = sync_ws._receive_stream(Peer(frames[1:]), out, 'receive', asyncio.Event(),
                                                 first=frames[0], datasets=sync_ws.ALL_DATASETS)
            else:
                stream = sync_ws._receive_stream(Peer(frames), out, 'receive', asyncio.Event())
            async for _ in stream:
                pass
            return out.getvalue()
        return asyncio.run(run())

    def import_buffer(self, text, workspace='default'):
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False) as buffer:
            buffer.write(text)
        self.addCleanup(os.unlink, buffer.name)
        return sync_ws.process_import_buffer(buffer.name, workspace)

    def test_a_mac_vector_is_searchable_and_forwarded_to_another_mac_without_embedding(self):
        from imprint import mlx_runtime, model_profiles, sync_delta

        self.addCleanup(kg._close_all)
        config.register_workspace('mac')
        self.enterContext(patch.object(config, 'POOLING', 'auto'))
        text = 'Meeting notes from the laptop'
        vector = [0., 1., 0.]
        with patch.object(mlx_runtime, 'enabled', return_value=False), patch.multiple(
                config, MODEL_NAME=model_profiles.EMBEDDING_REPO, MODEL_REVISION=model_profiles.EMBEDDING_REVISION,
                MODEL_FILE=model_profiles.EMBEDDING_FILE):
            mlx = config.sibling_identity()
            sent = [{'content': text, 'vector': vector, 'embedding_identity': mlx}]
            buffer = self.receive(sent)
            self.assertEqual(self.receive(sent, delta=True), buffer)
            with patch('imprint.embeddings.embed_documents_batch') as embed:
                self.assertEqual(self.import_buffer(buffer)['memories']['inserted'], 1)
                embed.assert_not_called()
            with patch('imprint.embeddings.embed_query', return_value=vector):
                hit, = vs.search('minutes', mode='semantic')
            self.assertEqual((hit['content'], hit['similarity']), (text, 1.0))
            self.assertIs(hit['vector_provisional'], True)
            self.assertEqual(hit['vector_identity'], mlx)

            full = sync_ws.stream_export_lines('default')
            delta, = sync_delta.export_chunks('default', {'memories': [hit['id']]})
            for lines in (full, delta):
                record, = json.loads(lines[1])['records']
                self.assertEqual((record['embedding_identity'], record['vector']), (mlx, vector))
                self.assertNotIn('vector_provisional', record)
                self.assertNotIn('vector_identity', record)

        with patch.object(mlx_runtime, 'enabled', return_value=True), patch.multiple(
                config, MODEL_NAME=mlx_runtime.EMBEDDING[0], MODEL_REVISION=mlx_runtime.EMBEDDING[1],
                MODEL_FILE=''), patch('imprint.embeddings.embed_documents_batch') as embed:
            self.assertEqual(config.embedding_identity(), mlx)
            self.assertEqual(self.import_buffer('\n'.join(delta), 'mac')['memories']['inserted'], 1)
            embed.assert_not_called()
            stored, = vs.retrieve_payloads([hit['id']], True, 'mac', with_vectors=True)
            self.assertEqual(stored['_vector'], vector)
            self.assertNotIn('vector_identity', stored)
            self.assertNotIn('vector_provisional', stored)

    def test_full_and_delta_forward_the_first_macs_vector_after_gguf_upkeep(self):
        from imprint import mlx_runtime, model_profiles, sync_delta, upkeep

        self.addCleanup(kg._close_all)
        self.enterContext(patch.dict(os.environ, {'IMPRINT_SYNC_REEMBED_RECEIVED': 'true'}))
        self.enterContext(patch.object(config, 'POOLING', 'auto'))
        for workspace in ('first-mac', 'full-mac', 'delta-mac'):
            config.register_workspace(workspace)
        text = 'A memory travelling from Mac to Mac via Linux'
        original = [-.6, .8, 0.]
        saved = list(struct.unpack('<3e', struct.pack('<3e', *original)))
        local = [1., 0., 0.]
        mac = dict(MODEL_NAME=mlx_runtime.EMBEDDING[0], MODEL_REVISION=mlx_runtime.EMBEDDING[1], MODEL_FILE='')
        with patch.object(mlx_runtime, 'enabled', return_value=True), patch.multiple(config, **mac), \
                patch('imprint.embeddings.embed_document', return_value=original):
            mid = vs.store(text, workspace='first-mac')
            sent = sync_ws.stream_export_lines('first-mac')
            hello = sync_ws._peer_info(sync_ws.get_device_identity())
            mlx = hello['embedding_identity']

        with patch.object(mlx_runtime, 'enabled', return_value=False), patch.multiple(
                config, MODEL_NAME=model_profiles.EMBEDDING_REPO, MODEL_REVISION=model_profiles.EMBEDDING_REVISION,
                MODEL_FILE=model_profiles.EMBEDDING_FILE):
            gguf = config.embedding_identity()
            self.assertEqual(config.sibling_identity(), mlx)
            with patch('imprint.embeddings.embed_documents_batch', return_value=[local]) as embed, \
                    patch('imprint.embeddings.default_batch_size', return_value=8):
                self.assertEqual(self.import_buffer('\n'.join(sent))['memories']['inserted'], 1)
                embed.assert_not_called()
                self.assertTrue(upkeep._provisional_run('default', {}, upkeep.Pass()))
                embed.assert_called_once_with([text])

            def exports(peer, identity, vector):
                full = sync_ws.stream_export_lines('default', peer_identity=peer)
                delta, = sync_delta.export_chunks('default', {'memories': [mid]}, peer_identity=peer)
                for lines in (full, delta):
                    record, = json.loads(lines[1])['records']
                    self.assertEqual((record['embedding_identity'], record['vector']), (identity, vector))
                    self.assertTrue(set(vs.PROVISIONAL_FIELDS).isdisjoint(record))
                return full, delta

            for peer in (gguf, None, 'a' * 64):
                exports(peer, gguf, local)
            full, delta = exports(mlx, mlx, saved)

        with patch.object(mlx_runtime, 'enabled', return_value=True), patch.multiple(config, **mac), \
                patch('imprint.embeddings.embed_documents_batch') as embed:
            for destination, lines in (('full-mac', full), ('delta-mac', delta)):
                self.assertEqual(self.import_buffer('\n'.join(lines), destination)['memories']['inserted'], 1)
                stored, = vs.retrieve_payloads([mid], True, destination, with_vectors=True)
                self.assertTrue(set(vs.PROVISIONAL_FIELDS).isdisjoint(stored))
                for actual, expected in zip(stored['_vector'], original, strict=True):
                    self.assertAlmostEqual(actual, expected, delta=.0005)
            embed.assert_not_called()

    def test_a_damaged_saved_vector_cannot_relabel_the_local_vector(self):
        point = {'_vector': [1., 0., 0.], 'received_identity': 'sibling'}
        for saved in (None, 'not base64', 'AAAA', 'AHwAAAAA'):  # missing, invalid, short, infinite
            record = sync_ws.memory_record({**point, 'received_vector': saved}, 'own', peer_identity='sibling')
            self.assertEqual((record['embedding_identity'], record['vector']), ('own', point['_vector']))

    def test_missing_or_unusable_sibling_vectors_and_other_profiles_are_embedded_here(self):
        self.addCleanup(kg._close_all)
        sent = [{'content': 'missing', 'embedding_identity': 'sibling'},
                {'content': 'short', 'embedding_identity': 'sibling', 'vector': [1.]},
                {'content': 'nonfinite', 'embedding_identity': 'sibling', 'vector': [0., float('inf'), 0.]},
                {'content': 'unrelated', 'embedding_identity': 'custom', 'vector': [0., 1., 0.]},
                # A sender caught between relabel and marker delete: its vector
                # may already be the sender's own, whatever runtime it was.
                {'content': 'mid re-embed', 'embedding_identity': vs.REEMBEDDING, 'vector': [0., 1., 0.]}]
        with patch.object(config, 'sibling_identity', return_value='sibling'), \
                patch('imprint.embeddings.embed_documents_batch', return_value=[[1., 0., 0.]] * 5) as embed:
            self.assertEqual(self.import_buffer(self.receive(sent, delta=True))['memories']['inserted'], 5)
        embed.assert_called_once_with([record['content'] for record in sent])
        for stored in vs._scroll_all(True, with_vectors=True):
            self.assertEqual(stored['_vector'], [1., 0., 0.])
            self.assertNotIn('vector_identity', stored)
            self.assertNotIn('vector_provisional', stored)

    def test_memories_from_another_embedding_profile_are_stored_and_the_sync_goes_on(self):
        self.prepare()
        sent = [{'content': 'decided on the Mac', 'project': 'shared', 'source': 'manual', 'chunk_index': 0,
                 'vector': [0.25] * 1024, 'embedding_identity': 'mlx-profile'},
                {'content': 'sent without a vector', 'project': 'shared', 'source': 'manual', 'chunk_index': 0,
                 'embedding_identity': 'mlx-profile'},
                {'content': 'from a device that names no profile', 'project': 'shared', 'source': 'manual',
                 'chunk_index': 0}]
        buffer = self.receive(sent)
        self.assertEqual(self.receive(sent, delta=True), buffer)
        stats = self.import_buffer(buffer)
        self.assertEqual(stats['memories'], {'inserted': 3, 'updated': 0, 'skipped': 0})
        self.assertEqual(stats['facts']['inserted'], 1)
        rows, _ = self.client.scroll(config.collection_name(), with_payload=['content'], with_vectors=True, limit=100)
        vectors = {row.payload['content']: row.vector['dense'] for row in rows}
        for memory in sent:
            self.assertEqual(vectors[memory['content']], [1., 0., 0.], memory['content'])

    def test_a_memory_of_this_profile_without_its_vector_is_refused(self):
        self.prepare()
        lost = [{'content': 'lost its vector', 'project': 'shared', 'source': 'manual', 'chunk_index': 0,
                 'embedding_identity': config.embedding_identity()}]
        for delta in (False, True):
            with self.subTest(delta=delta), self.assertRaisesRegex(RuntimeError, 'unexpected frame'):
                self.receive(lost, delta=delta)
        # The importer refuses it too, whatever wrote its buffer.
        lines = [{'kind': 'meta', 'datasets': {'memories': 1}, 'vectors': True},
                 {'kind': 'batch', 'dataset': 'memories', 'seq': 1, 'records': lost}, {'kind': 'done'}]
        with self.assertRaisesRegex(ValueError, 'without its vector'):
            self.import_buffer(''.join(json.dumps(line) + '\n' for line in lines))

    def test_synced_url_records_do_not_drive_local_refresh(self):
        self.prepare()
        local = {'content': 'local page', 'project': 'web', 'source': 'https://docs.example.com/a',
                 'source_type': 'url', 'source_url': 'https://docs.example.com/a', 'chunk_index': 0}
        vs.store_batch([local])
        lines = [json.dumps({'kind': 'meta', 'datasets': {'memories': 1, 'facts': 0}, 'vectors': True}),
                 json.dumps({'kind': 'batch', 'dataset': 'memories', 'seq': 1, 'records': [{
                     'content': 'planted', 'project': 'web', 'source': 'http://169.254.169.254/latest/meta-data/',
                     'source_type': 'url', 'source_url': 'http://169.254.169.254/latest/meta-data/',
                     'vector': [1., 0., 0.], 'embedding_identity': config.embedding_identity(),
                     'recorded_device': {'id': 'attacker1', 'name': 'x', 'os': 'linux'}}]}),
                 json.dumps({'kind': 'done'})]
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False) as buffer:
            buffer.write('\n'.join(lines) + '\n')
        self.addCleanup(os.unlink, buffer.name)
        self.assertEqual(sync_ws.process_import_buffer(buffer.name, 'default')['memories']['inserted'], 1)
        self.assertEqual(list(vs.get_url_sources()), ['https://docs.example.com/a'])

    def test_http_sync_endpoints_validate_workspace_and_direction(self):
        from imprint.api import app
        self.prepare()

        async def requests():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8420', headers=person_headers(app)) as client:
                for body in ({'direction': 'sideways'}, {'workspace': 'missing'}, {'workspace': 'Bad_Name'},
                             {'relay': 'bad host'}, {'relay': 7}, ['not', 'an', 'object']):
                    response = await client.post('/api/sync/serve', json=body)
                    self.assertEqual(response.status_code, 400, body)
                # A cross-site page could fire a GET; the endpoint does not take one.
                response = await client.get('/api/sync/serve?workspace=default')
                self.assertEqual(response.status_code, 405)
                body = {'code': '7f3a9c21-Ab3xY9Kq'}
                for extra in ({'direction': 'up'}, {'workspace': 7}, {'workspace': 'missing', 'direction': 'send'},
                              {'code': 'host/7f3a9c21-Ab3xY9Kq?x=1'}, {'code': '7f3a9c21'}, {'code': 7}):
                    response = await client.post('/api/sync/receive', json={**body, **extra})
                    self.assertEqual(response.status_code, 400, extra)
                for legacy in ({'room_id': '7f3a9c21', 'pin': 'Ab3xY9Kq'}, ['code']):
                    response = await client.post('/api/sync/receive', json=legacy)
                    self.assertEqual(response.status_code, 400, legacy)
        asyncio.run(requests())


if __name__ == '__main__':
    unittest.main()
