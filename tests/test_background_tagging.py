"""The background LLM tagging backlog (ADR 0067): storing paths mark memories
instead of calling the LLM, and the backlog job tags them newest first, one
memory per write, stepping aside for queued jobs."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient

from imprint import config, queue, tag_backlog, vectorstore as vs

SECRET = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'


def classification(kind='decision', topic='queues'):
    """A stand-in LLM classification, as build_payload_tags(llm=True) returns it."""
    def classify(content, **kwargs):
        assert kwargs.get('llm') is True, 'the backlog classifies with the LLM'
        return {'lang': '', 'layer': '', 'kind': '', 'domain': ['infra'], 'topics': [topic], '_llm_type': kind}
    return classify


class BacklogCase(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.data = Path(data.name)
        self.client = QdrantClient(':memory:')
        self.llm = {'IMPRINT_LLM_TAGS': '1'}
        self.patches = [
            patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': '', **self.llm}),
            patch.object(vs, '_get_client', return_value=self.client),
            patch.object(config, 'EMBEDDING_DIM', 3),
            # Pin batch size so index_transcript's default_batch_size never loads
            # the embedding model (on_gpu → hf_hub_download) while embeds are stubbed.
            patch.object(config, 'BATCH_SIZE', 8),
            patch('imprint.embeddings.embed_documents_batch', side_effect=lambda texts: [[1., 0., 0.] for _ in texts]),
            patch('imprint.embeddings.embed_document', return_value=[1., 0., 0.]),
            patch('imprint.tagger.derive_zero_shot', return_value=[]),
            patch.object(self.client, 'create_payload_index'),
            patch.object(queue, '_notify_dispatcher'),
        ]
        for item in self.patches:
            item.start()
        vs._collections_ready.clear()
        vs._id_caches.clear()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        from imprint import imprint_graph
        imprint_graph._close_all()  # Windows cannot delete an open database
        vs._collections_ready.clear()
        vs._id_caches.clear()
        for item in reversed(self.patches):
            item.stop()
        self.client.close()

    def store(self, texts, pending=True, start=1000.0, source='project/notes.md'):
        """Store memories with increasing timestamps, the last one newest."""
        for i, text in enumerate(texts):
            with patch('imprint.vectorstore.time.time', return_value=start + i):
                vs.store_batch([{'content': text, 'project': 'project', 'source': f'{source}#{i}',
                                 'tags': {'domain': ['keyword']}, 'type': 'architecture', 'tag_pending': pending}])

    def payloads(self):
        _, coll = vs._ensure_collection()
        points, _ = self.client.scroll(coll, limit=100, with_payload=True)
        return {point.payload['content']: point.payload for point in points}


class BacklogTests(BacklogCase):
    def test_only_marked_memories_are_counted_and_tagged_newest_first(self):
        self.store(['old note', 'middle note', 'new note'])
        vs.store('A decision an agent stored', project='project', type='decision', source='manual')
        self.store(['stored with LLM tagging off'], pending=False, start=5000.0)
        self.assertEqual(tag_backlog.pending_count(), 3)
        order = []
        with patch('imprint.tagger.build_payload_tags', side_effect=lambda content, **kw: (
                order.append(content), classification()(content, **kw))[1]):
            tagged, stopped = tag_backlog.drain()
        self.assertEqual((tagged, stopped), (3, False))
        self.assertEqual(order, ['new note', 'middle note', 'old note'])
        payloads = self.payloads()
        for text in ('old note', 'middle note', 'new note'):
            self.assertEqual((payloads[text]['tag_pending'], payloads[text]['llm_tagged'], payloads[text]['type']),
                             (False, True, 'decision'))
            self.assertEqual(payloads[text]['tags']['topics'], ['queues'])
            self.assertGreater(payloads[text]['tagged_at'], 0)  # ADR 0051: sync carries it
        # The agent's decision and the memory stored with LLM tagging off keep their classification.
        self.assertEqual(payloads['A decision an agent stored']['type'], 'decision')
        self.assertNotIn('tagged_at', payloads['A decision an agent stored'])
        self.assertNotIn('tagged_at', payloads['stored with LLM tagging off'])
        self.assertEqual(tag_backlog.pending_count(), 0)

    def test_a_server_provider_classifies_the_configured_number_at_once_in_order(self):
        import threading
        import time as clock
        self.store([f'note {i}' for i in range(6)])
        lock, running, peak, written = threading.Lock(), [0], [0], []

        def slow(content, **kw):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            clock.sleep(.15)
            with lock:
                running[0] -= 1
            return classification(topic=content.replace(' ', '-'))(content, **kw)

        server = {'IMPRINT_LLM_TAGGER_PROVIDER': 'vllm', 'IMPRINT_LLM_TAGGER_CONCURRENCY': '3'}
        with patch.dict(os.environ, server), patch('imprint.tagger.build_payload_tags', side_effect=slow):
            tagged, _ = tag_backlog.drain(on_tagged=written.append)
        self.assertEqual(tagged, 6)
        self.assertEqual(peak[0], 3)
        self.assertEqual(written, [1, 2, 3, 4, 5, 6])
        payloads = self.payloads()
        self.assertEqual({payloads[f'note {i}']['tags']['topics'][0] for i in range(6)}, {f'note-{i}' for i in range(6)})

    def test_the_configured_number_applies_to_the_local_model_too(self):
        with patch.dict(os.environ, {'IMPRINT_LLM_TAGGER_PROVIDER': 'local', 'IMPRINT_LLM_TAGGER_CONCURRENCY': '8'}):
            self.assertEqual(tag_backlog.concurrency(), 8)
        with patch.dict(os.environ, {'IMPRINT_LLM_TAGGER_PROVIDER': 'ollama', 'IMPRINT_LLM_TAGGER_CONCURRENCY': '4'}):
            self.assertEqual(tag_backlog.concurrency(), 4)

    def test_the_local_model_classifies_the_configured_number_as_one_batch_in_order(self):
        # ADR 0165: one batch per group, results written in order, a failed
        # classification keeps the memory's keyword tags.
        self.store([f'note {i}' for i in range(7)])
        batches, written = [], []

        def many(items, workspace, slots):
            batches.append([item['content'] for item in items])
            return [ValueError('decode failed') if item['content'] == 'note 4' else
                    {'type': 'decision', 'domains': ['infra'], 'topics': [item['content'].replace(' ', '-')],
                     'lang': '', 'layer': '', 'kind': ''} for item in items]

        alone = []

        def one(content, **kwargs):
            alone.append(content)
            return {'type': 'decision', 'domains': ['infra'], 'topics': ['alone'], 'lang': '', 'layer': '', 'kind': ''}

        local = {'IMPRINT_LLM_TAGGER_PROVIDER': 'local', 'IMPRINT_LLM_TAGGER_CONCURRENCY': '3'}
        with patch.dict(os.environ, local), patch('imprint.tagger.derive_llm_classify_many', side_effect=many), \
                patch('imprint.tagger.derive_llm_classify', side_effect=one):
            tagged, _ = tag_backlog.drain(on_tagged=written.append)
        self.assertEqual(tagged, 7)
        # A page holds whole groups (15 with 3 slots); the last memory left is classified alone.
        self.assertEqual(batches, [['note 6', 'note 5', 'note 4'], ['note 3', 'note 2', 'note 1']])
        self.assertEqual(alone, ['note 0'])
        self.assertEqual(written, list(range(1, 8)))
        payloads = self.payloads()
        self.assertEqual(payloads['note 6']['tags']['topics'], ['note-6'])
        self.assertTrue(payloads['note 6']['llm_tagged'])
        self.assertFalse(payloads['note 4'].get('llm_tagged', False))
        self.assertEqual(payloads['note 4']['type'], 'architecture')
        self.assertFalse(any(p['tag_pending'] for p in payloads.values()))

    def test_memories_are_taken_in_random_order_while_a_paired_device_tags(self):
        # ADR 0167: devices that tag one backlog do not all start at its newest memory.
        self.store([f'note {i}' for i in range(12)])
        with patch.object(self.client, 'query_points', wraps=self.client.query_points) as sampled, \
                patch.object(tag_backlog, 'peers_tag', return_value=False), \
                patch('imprint.tagger.build_payload_tags', side_effect=classification()):
            tag_backlog.drain()
        sampled.assert_not_called()
        self.store([f'more {i}' for i in range(12)], start=2000.0)
        order = []
        with patch.object(self.client, 'query_points', wraps=self.client.query_points) as sampled, \
                patch.object(tag_backlog, 'peers_tag', return_value=True), \
                patch('imprint.tagger.build_payload_tags', side_effect=lambda c, **kw: (
                    order.append(c), classification()(c, **kw))[1]):
            tagged, _ = tag_backlog.drain()
        self.assertEqual(tagged, 12)
        self.assertTrue(sampled.called)
        self.assertEqual(set(order), {f'more {i}' for i in range(12)})
        self.assertNotEqual(order, [f'more {i}' for i in reversed(range(12))])  # 1 in 479,001,600 by chance

    def test_retag_repairs_memories_stored_as_an_empty_finding_and_skips_good_ones(self):
        from imprint import cli_retag
        self.store(['never tagged', 'tagged well', 'failed tagging'], pending=False)
        _, coll = vs._ensure_collection()
        points, _ = self.client.scroll(coll, limit=10, with_payload=True)
        ids = {p.payload['content']: p.id for p in points}
        self.client.set_payload(coll, {'llm_tagged': True, 'type': 'decision',
                                       'tags': {'domain': ['infra'], 'topics': ['queues']}}, points=[ids['tagged well']])
        self.client.set_payload(coll, {'llm_tagged': True, 'type': 'finding',
                                       'tags': {'domain': [], 'topics': []}}, points=[ids['failed tagging']])
        chosen, _ = self.client.scroll(coll, scroll_filter=cli_retag._build_scroll_filter(), limit=10, with_payload=True)
        self.assertEqual(sorted(p.payload['content'] for p in chosen), ['failed tagging', 'never tagged'])

    def test_a_stop_between_memories_leaves_the_rest_waiting_and_a_rerun_resumes(self):
        self.store(['one', 'two', 'three', 'four'])
        calls = []
        with patch('imprint.tagger.build_payload_tags', side_effect=lambda c, **kw: (calls.append(c),
                                                                                      classification()(c, **kw))[1]):
            tagged, stopped = tag_backlog.drain(should_stop=lambda: len(calls) == 2)
            self.assertEqual((tagged, stopped), (2, True))
            self.assertEqual(tag_backlog.pending_count(), 2)
            self.assertEqual(tag_backlog.drain(), (2, False))
        self.assertEqual(calls, ['four', 'three', 'two', 'one'])

    def test_a_crash_loses_at_most_the_memory_being_classified(self):
        self.store(['one', 'two', 'three'])

        def flaky(content, **kwargs):
            if content == 'two':
                raise RuntimeError('provider connection dropped')
            return classification()(content, **kwargs)

        with patch('imprint.tagger.build_payload_tags', side_effect=flaky), \
                self.assertRaisesRegex(RuntimeError, 'dropped'):
            tag_backlog.drain()
        payloads = self.payloads()
        self.assertEqual({text: payloads[text]['tag_pending'] for text in ('one', 'two', 'three')},
                         {'three': False, 'two': True, 'one': True})
        with patch('imprint.tagger.build_payload_tags', side_effect=classification()):
            self.assertEqual(tag_backlog.drain(), (2, False))

    def test_a_memory_deleted_while_it_was_classified_is_skipped(self):
        self.store(['kept', 'deleted'])

        def delete_first(content, **kwargs):
            if content == 'deleted':
                vs.delete_by_source('project/notes.md#1', project='project')
            return classification()(content, **kwargs)

        def set_existing(client, coll, updates, *, workspace=None):
            # The Qdrant server answers 404 for a point that is gone.
            if not client.retrieve(coll, ids=[updates[0][0]]):
                raise RuntimeError('Not found: No point with id')
            return set_classifications(client, coll, updates, workspace=workspace)

        set_classifications = vs.set_classifications
        with patch('imprint.tagger.build_payload_tags', side_effect=delete_first), \
                patch.object(vs, 'set_classifications', side_effect=set_existing):
            self.assertEqual(tag_backlog.drain(), (1, False))
        self.assertEqual(list(self.payloads()), ['kept'])

    def test_a_memory_without_a_timestamp_is_still_reached(self):
        self.store(['dated'])
        _, coll = vs._ensure_collection()
        point = next(iter(self.client.scroll(coll, limit=1)[0]))
        self.client.delete_payload(coll, keys=['timestamp'], points=[point.id])
        with patch('imprint.tagger.build_payload_tags', side_effect=classification()):
            self.assertEqual(tag_backlog.drain(), (1, False))

    def test_conversation_fields_survive_the_classification(self):
        vs.store_batch([{'content': 'how do we queue jobs', 'project': 'p', 'source': 'conversation/1',
                         'tags': {'lang': 'conversation', 'layer': 'session', 'kind': 'qa'}, 'tag_pending': True}])
        with patch('imprint.tagger.build_payload_tags', side_effect=classification()):
            tag_backlog.drain()
        tags = self.payloads()['how do we queue jobs']['tags']
        self.assertEqual((tags['lang'], tags['layer'], tags['kind']), ('conversation', 'session', 'qa'))

    def test_the_backlog_prompt_is_redacted_before_any_provider_sees_it(self):
        # A memory stored before redaction existed still holds its secret.
        self.store(['placeholder'])
        _, coll = vs._ensure_collection()
        point = next(iter(self.client.scroll(coll, limit=1)[0]))
        self.client.set_payload(coll, payload={'content': f'deploy key {SECRET}'}, points=[point.id])
        prompts = []
        from imprint import tagger
        with patch.object(tagger, '_get_llm_provider', return_value='local'), \
                patch.object(tagger, '_load_tagger_model', return_value=(object(), None)), \
                patch('imprint.local_llm.complete', side_effect=lambda llm, prompt, **kw: (
                    prompts.append(prompt), '{"type": "finding", "domains": [], "topics": []}')[1]), \
                patch('imprint.taxonomy.get_all_values', return_value=[]), patch('imprint.taxonomy.record_usage'):
            self.assertEqual(tag_backlog.drain(), (1, False))
        self.assertEqual(len(prompts), 1)
        self.assertNotIn(SECRET, prompts[0])
        self.assertIn('[REDACTED:github-token', prompts[0])

    def test_a_classification_received_from_a_peer_takes_the_memory_off_the_backlog(self):
        self.store(['shared note'])
        mid = self.payloads()['shared note']['_mid']
        received = {'id': mid, 'content': 'shared note', 'project': 'project', 'source': 'project/notes.md#0',
                    'chunk_index': 0, 'vector': [1., 0., 0.], 'embedding_identity': config.embedding_identity(),
                    'tags': {'domain': ['from-peer']}, 'type': 'pattern', 'llm_tagged': True, 'tagged_at': 9e9}
        self.assertEqual(vs.store_batch_precomputed([received])[1], 1)
        payload = self.payloads()['shared note']
        self.assertEqual((payload['tag_pending'], payload['type'], payload['tagged_at']), (False, 'pattern', 9e9))
        self.assertEqual(tag_backlog.pending_count(), 0)

    def test_the_marker_travels_with_a_memory_until_it_is_classified(self):
        # A paired device that tags takes it (ADR 0138); once classified, the tags travel instead.
        from imprint import sync_ws
        self.store(['local note'])
        lines = ''.join(sync_ws.stream_export_lines('default'))
        self.assertIn('local note', lines)
        self.assertIn('"tag_pending":true', lines)
        client, coll = vs._ensure_collection(None)
        rows, _ = client.scroll(coll, limit=10, with_payload=False)
        vs.set_classifications(client, coll, [(rows[0].id, {'topics': ['notes']}, 'finding')])
        self.assertNotIn('tag_pending', ''.join(sync_ws.stream_export_lines('default')))


class WorkerTests(BacklogCase):
    """The dispatcher's background job: python -m imprint.tag_backlog <job_id>."""

    def test_it_yields_to_a_queued_job_and_resumes_where_it_stopped(self):
        self.store(['one', 'two', 'three'])

        def queue_a_job_after_the_first(content, **kwargs):
            if content == 'three':
                queue.enqueue('status', {})
            return classification()(content, **kwargs)

        with patch('imprint.tagger.build_payload_tags', side_effect=queue_a_job_after_the_first), \
                patch('imprint.tagger.llm_unavailable', return_value=None):
            self.assertEqual(tag_backlog.run('a' * 32), tag_backlog.YIELDED)
            self.assertEqual(tag_backlog.pending_count(), 2)
            # Once that job has run, the next start tags the rest.
            with queue._db_lock, queue._connect() as conn:
                conn.execute("UPDATE jobs SET status='done'")
            self.assertEqual(tag_backlog.run('b' * 32), 0)
        self.assertEqual(tag_backlog.pending_count(), 0)

    def test_it_refuses_to_run_without_a_usable_tagger(self):
        self.store(['one'])
        with patch('imprint.tagger.llm_unavailable', return_value='llama-cpp-python not installed'), \
                patch('imprint.tagger.build_payload_tags') as classify:
            self.assertEqual(tag_backlog.run('a' * 32), 1)
        classify.assert_not_called()
        self.assertEqual(tag_backlog.pending_count(), 1)

    def test_it_does_nothing_while_llm_tagging_is_off(self):
        self.store(['one'])
        out = io.StringIO()
        with patch.dict(os.environ, {'IMPRINT_LLM_TAGS': '0', 'IMPRINT_BACKGROUND_START': '100'}), \
                patch('imprint.tag_backlog.time.monotonic', return_value=104.5), contextlib.redirect_stdout(out), \
                patch('imprint.tagger.build_payload_tags') as classify:
            self.assertEqual(tag_backlog.run('a' * 32), 0)
        classify.assert_not_called()
        self.assertIn('ready in 4.50 s', out.getvalue())
        self.assertIn('Tagged 0 memories', out.getvalue())

    def test_it_covers_every_workspace_the_active_one_first(self):
        config.register_workspace('other')
        self.store(['in default'])
        vs.store_batch([{'content': 'in other', 'project': 'p', 'source': 's', 'tag_pending': True}], workspace='other')
        order = []
        with patch('imprint.tagger.build_payload_tags', side_effect=lambda c, **kw: (
                order.append(c), classification()(c, **kw))[1]), \
                patch('imprint.tagger.llm_unavailable', return_value=None):
            self.assertEqual(tag_backlog.run('a' * 32), 0)
        self.assertEqual(order, ['in default', 'in other'])

    def test_it_holds_the_lock_as_a_preemptible_holder(self):
        from imprint import queue_lock
        seen = []
        self.store(['one'])
        with patch('imprint.tagger.build_payload_tags', side_effect=lambda c, **kw: (
                seen.append(queue_lock.read_holder()), classification()(c, **kw))[1]), \
                patch('imprint.tagger.llm_unavailable', return_value=None):
            tag_backlog.run('c' * 32)
        self.assertEqual((seen[0]['command'], seen[0]['job_id'], seen[0]['preemptible']), ('tag-backlog', 'c' * 32, True))
        descriptor = queue_lock.acquire('purge', '', preemptible=False)
        self.assertIsNotNone(descriptor, 'the job released the lock when it finished')
        queue_lock.release(descriptor)

    def test_retag_pending_drains_the_backlog_in_the_foreground(self):
        from imprint import cli_retag
        self.store(['one', 'two'])
        vs.store('An agent decision', project='project', type='decision', source='manual')
        with patch('imprint.tagger.build_payload_tags', side_effect=classification()):
            self.assertEqual(cli_retag.retag_pending(), 2)
        self.assertEqual(self.payloads()['An agent decision']['type'], 'decision')
        with patch.object(sys, 'argv', ['cli_retag', '--pending', '--all']), self.assertRaises(SystemExit):
            cli_retag.main()


class StoringPathTests(BacklogCase):
    """Learn, ingest, the Stop hook's import and inline content store without
    calling the LLM, and mark their memories while tagger.llm is on."""

    def no_llm(self):
        return patch('imprint.tagger.derive_llm_classify', side_effect=AssertionError('the LLM ran inline'))

    def test_partial_conversation_is_retried_then_marked_complete(self):
        import json
        from imprint import cli_conversations, conversation_source, source_memory
        transcript = self.data / 'retry.jsonl'
        transcript.write_text(json.dumps({'type': 'user', 'message': {'content': 'Keep all the evidence'}}) + '\n' +
            json.dumps({'type': 'assistant', 'message': {'content': 'Important evidence and rationale. ' * 150}}))
        original = vs._store_redacted
        calls = 0
        def fail_second_batch(records, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError('embedding interrupted')
            return original(records, *args, **kwargs)
        with self.no_llm(), patch.object(cli_conversations, 'identify', return_value=('conversation/retry', 'project')), \
                patch.object(cli_conversations, 'owned', return_value=True), \
                patch.object(cli_conversations.tagger, 'build_payload_tags', return_value={}), \
                patch.object(config, 'CHUNK_SIZE_PROSE', 240), \
                patch.object(config, 'CHUNK_OVERLAP', 0), \
                patch('imprint.workspace_policy.is_excluded', return_value=False):
            total = len(source_memory.records(conversation_source.prepare(str(transcript))))
            self.assertGreater(total, 8)
            with patch.object(vs, '_store_redacted', side_effect=fail_second_batch):
                with self.assertRaisesRegex(RuntimeError, 'embedding interrupted'):
                    cli_conversations.index_transcript(str(transcript), source_mtime=123)
            self.assertEqual(vs.get_source_mtimes()['conversation/retry'], 0)
            self.assertEqual(len(self.payloads()), 8)
            self.assertEqual(cli_conversations.index_transcript(str(transcript), source_mtime=123), (total - 8, 0))
            self.assertEqual(vs.get_source_mtimes()['conversation/retry'], 123)
            self.assertEqual(self.client.count(vs._ensure_collection()[1]).count, total)

    def test_a_transcript_read_differently_keeps_unchanged_chunks_and_drops_the_rest(self):
        import json
        from imprint import cli_conversations
        transcript = self.data / 'redo.jsonl'
        embedded = []
        def learn(last):
            transcript.write_text(json.dumps({'type': 'user', 'message': {'content': 'Keep this question unchanged.'}}) + '\n' +
                json.dumps({'type': 'assistant', 'message': {'content': 'Unchanged rationale. ' * 30 + last}}))
            return cli_conversations.index_transcript(str(transcript), source_mtime=123)
        with self.no_llm(), patch.object(cli_conversations, 'identify', return_value=('conversation/redo', 'project')), \
                patch.object(cli_conversations, 'owned', return_value=True), \
                patch.object(cli_conversations.tagger, 'build_payload_tags', return_value={}), \
                patch.object(config, 'CHUNK_SIZE_PROSE', 400), patch.object(config, 'CHUNK_OVERLAP', 0), \
                patch('imprint.workspace_policy.is_excluded', return_value=False), \
                patch('imprint.embeddings.embed_documents_batch',
                      side_effect=lambda texts: embedded.extend(texts) or [[1., 0., 0.] for _ in texts]):
            learn('Before the change.')
            before = self.payloads()
            kept = next(text for text in before if 'Before the change.' not in text)
            _, coll = vs._ensure_collection()
            points, _ = self.client.scroll(coll, limit=100)
            point = next(point for point in points if point.payload['content'] == kept)
            self.client.set_payload(coll, {'type': 'pattern', 'llm_tagged': True}, points=[point.id])
            embedded.clear()
            added, _ = learn('After the change.')
        payloads = self.payloads()
        self.assertEqual(added, len(set(payloads) - set(before)))
        self.assertEqual(set(embedded), set(payloads) - set(before))
        self.assertEqual((payloads[kept]['type'], payloads[kept]['llm_tagged']), ('pattern', True))
        self.assertFalse(any('Before the change.' in text for text in payloads))
        version = cli_conversations.LEARNER_VERSION
        self.assertEqual({p['learner_version'] for p in payloads.values()}, {version})
        self.assertEqual(vs.get_source_mtimes(learner_version=version)['conversation/redo'], 123)
        self.assertEqual(vs.get_source_mtimes(learner_version=version + 1)['conversation/redo'], 0)

    def test_a_learned_conversation_is_marked_not_classified(self):
        from imprint import cli_conversations
        transcript = self.data / 'session.jsonl'
        import json
        transcript.write_text(json.dumps({'type': 'user', 'message': {'content': 'How should tagging run?'}}) + '\n' +
            json.dumps({'type': 'assistant', 'message': {'content': 'We decided to tag in the background because it took hours.'}}))
        with self.no_llm(), patch.object(cli_conversations, 'identify', return_value=('conversation/s', 'project')), \
                patch.object(cli_conversations, 'owned', return_value=True), \
                patch('imprint.workspace_policy.is_excluded', return_value=False):
            stored, _ = cli_conversations.index_transcript(str(transcript), source_mtime=1.0)
            with patch.dict(os.environ, {'IMPRINT_LLM_TAGS': '0'}), \
                    patch.object(cli_conversations, 'identify', return_value=('conversation/t', 'project')):
                cli_conversations.index_transcript(str(transcript), source_mtime=1.0)
        self.assertGreater(stored, 0)
        _, coll = vs._ensure_collection()
        points, _ = self.client.scroll(coll, limit=100, with_payload=True)
        sources = {point.payload['source']: point.payload.get('tag_pending', False) for point in points}
        self.assertEqual(sources, {'conversation/s': True, 'conversation/t': False})

    def test_an_ingested_file_is_marked_not_classified(self):
        from imprint import cli_index
        project = self.data / 'project'
        project.mkdir()
        (project / 'notes.md').write_text('# Queue\n\nBackground tagging steps aside for other jobs.\n' * 5)
        chunks = [('# Queue\n\nBackground tagging steps aside.', 0), ('It resumes when the queue is idle.', 1)]
        with self.no_llm(), patch('imprint.workspace_policy.ensure_ingest_paths'), \
                patch('imprint.workspace_policy.is_excluded', return_value=False), \
                patch('imprint.workspace_policy.map_project'), \
                contextlib.redirect_stdout(io.StringIO()):  # its summary is not what this checks
            cli_index.ingest_single_file(str(project / 'notes.md'), 'project', 8)
        self.assertTrue(all(payload['tag_pending'] for payload in self.payloads().values()))
        self.assertEqual(tag_backlog.pending_count(), len(self.payloads()))

    def test_inline_content_is_marked_not_classified(self):
        from imprint.ingest_core import store_inline_content
        with self.no_llm():
            store_inline_content('Background tagging steps aside for every other job.', 'note-1', project='p')
        self.assertEqual(tag_backlog.pending_count(), 1)

    def test_the_stop_hooks_extraction_is_marked_not_classified(self):
        import json
        from imprint import cli_extract
        decision = ('We decided to run LLM tagging as a background job because it took most of the time a learn '
                    'took. The trade-off is that tags arrive later, which is fine because search works without them. '
                    'This is intentional and by design.')
        transcript = self.data / 'session.jsonl'
        transcript.write_text(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': decision}]}}))
        with self.no_llm(), patch.object(sys, 'argv', ['cli_extract', str(transcript), '--project', 'p']):
            cli_extract.main()
        payload = self.payloads()[decision]
        self.assertEqual((payload['tag_pending'], payload['source']), (True, 'auto-extract'))

    def test_learn_and_ingest_have_no_inline_tagging_phase(self):
        from imprint import cli_conversations, cli_index, cli_ingest_url
        for module in (cli_conversations, cli_index, cli_ingest_url):
            self.assertFalse(hasattr(module, '_llm_tag_recent'), module.__name__)
        source = Path(cli_conversations.__file__).read_text(encoding='utf-8')
        self.assertNotIn('llm=None', source)

    def test_a_storing_run_says_where_its_tagging_went(self):
        self.store(['one'])
        with patch('builtins.print') as printed:
            tag_backlog.report(1)
        self.assertIn('istaryo retag --pending', printed.call_args.args[0])
        with patch.dict(os.environ, {'IMPRINT_LLM_TAGS': '0'}), patch('builtins.print') as printed:
            tag_backlog.report(1)
        printed.assert_not_called()


if __name__ == '__main__':
    unittest.main()
