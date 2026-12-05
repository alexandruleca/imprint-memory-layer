"""The memory lifecycle evaluation's scoring, dataset checks, corpus and vector
cache (evals/memory). These run in PR CI; the measurement itself is a manual or
scheduled job because it needs the embedding model."""
import copy
import unittest
from unittest.mock import Mock, patch

import numpy as np

from evals.memory import corpus, dataset, fusion, gate, metrics, report, vectors


class MetricsTests(unittest.TestCase):
    relevance = {'A': 2, 'B': 2, 'C': 1}

    def test_rank_metrics_count_distinct_answers(self):
        ranking = [None, 'A', 'A', 'C', 'B']
        self.assertEqual(metrics.recall_at(ranking, self.relevance, 1), 0.0)
        self.assertEqual(metrics.recall_at(ranking, self.relevance, 3), 0.5)
        self.assertEqual(metrics.recall_at(ranking, self.relevance, 5), 1.0)
        self.assertEqual(metrics.precision_at(ranking, self.relevance, 5), 3 / 5)
        self.assertEqual(metrics.reciprocal_rank(ranking, self.relevance), 0.5)

    def test_ndcg_gives_a_repeated_key_its_gain_once(self):
        perfect = metrics.ndcg_at(['A', 'B', 'C'], self.relevance)
        self.assertAlmostEqual(perfect, 1.0)
        repeated = metrics.ndcg_at(['A', 'A', 'B', 'C'], self.relevance)
        self.assertLess(repeated, perfect)
        self.assertEqual(metrics.ndcg_at([None, None], self.relevance), 0.0)

    def test_temporal_flags_a_stale_answer_shown_alone(self):
        relevance = {'NEW': 2}
        self.assertEqual(metrics.temporal(['NEW', 'OLD'], ['NEW', 'OLD'], relevance, ['OLD']),
                         {'current_first': True, 'stale_visible': True, 'stale_only': False})
        self.assertEqual(metrics.temporal(['OLD', 'NEW'], ['OLD'], relevance, ['OLD']),
                         {'current_first': False, 'stale_visible': True, 'stale_only': True})
        self.assertFalse(metrics.temporal([None], [], relevance, ['OLD'])['current_first'])
        self.assertIsNone(metrics.temporal(['NEW'], ['NEW'], relevance, []))

    def test_duplicate_share_counts_near_duplicates_and_ignores_distractors(self):
        roots = {'A': 'A', 'A2': 'A', 'B': 'B'}
        self.assertEqual(metrics.duplicate_share(['A', None, 'A2', 'B'], roots), 0.25)
        self.assertEqual(metrics.duplicate_share([None, None], roots), 0.0)
        self.assertEqual(metrics.duplicate_share([], roots), 0.0)

    def test_score_reports_exposure_for_no_answer_queries(self):
        query = {'relevance': {}, 'malicious': ['BAD'], 'foreign': ['FAR']}
        row = metrics.score(query, ['BAD'], ['BAD'], 120, False, {})
        self.assertTrue(row['malicious_visible'])
        self.assertFalse(row['foreign_visible'])
        self.assertNotIn('ndcg@10', row)

    def test_a_folded_answer_is_on_the_page_without_being_visible(self):
        from evals.memory import harness
        text = ('Workspace: w. Search evidence\n[1] id:00000000000000aa sim:0.700 | project:p\nshared text\n'
                'also: [2] id:00000000000000bb notes.md, [3] id:00000000000000cc a.md\n\n'
                '[4] id:00000000000000dd sim:0.500 | project:p\nother\n')
        self.assertEqual(harness.VISIBLE_ID.findall(text), ['00000000000000aa', '00000000000000dd'])
        self.assertEqual(harness.FOLDED_ID.findall(text), ['00000000000000bb', '00000000000000cc'])
        row = metrics.score({'relevance': {'B': 2}}, ['A', 'B'], ['A', 'D'], 50, False, {}, ['B', 'C'])
        self.assertFalse(row['answer_visible'])
        self.assertTrue(row['answer_on_page'])
        self.assertEqual(row['folded'], 2)

    def test_percentile_is_nearest_rank(self):
        self.assertEqual(metrics.percentile([5, 1, 3, 2, 4], 0.5), 3)
        self.assertEqual(metrics.percentile(list(range(1, 101)), 0.99), 99)
        self.assertIsNone(metrics.percentile([], 0.5))

    def test_bootstrap_is_seeded_and_brackets_the_mean(self):
        a, b = [0.0, 0.5, 1.0, 0.2], [1.0, 0.5, 1.0, 0.6]
        first, second = metrics.bootstrap_diff(a, b), metrics.bootstrap_diff(a, b)
        self.assertEqual(first, second)
        self.assertLessEqual(first['low'], first['mean'])
        self.assertGreaterEqual(first['high'], first['mean'])
        with self.assertRaises(ValueError):
            metrics.bootstrap_diff([1.0], [])


class DatasetTests(unittest.TestCase):
    def test_the_committed_dataset_passes_its_checks(self):
        data = dataset.load()
        self.assertEqual({q['split'] for q in data['queries']}, {'dev', 'test'})
        families = {(q['family'], q['split']) for q in data['queries']}
        for family in dataset.FAMILIES:
            self.assertTrue({(family, 'dev'), (family, 'test')} & families, family)

    def test_check_refuses_labels_that_cannot_be_scored(self):
        data = dataset.load()
        broken = copy.deepcopy(data)
        next(q for q in broken['queries'] if q['id'] == 'q16')['session'] = 2  # before L12 is stored
        with self.assertRaisesRegex(dataset.DatasetError, 'stored after'):
            dataset.check(broken)
        broken = copy.deepcopy(data)
        query = next(q for q in broken['queries'] if q.get('stale'))
        query['stale'] = ['L06']  # not superseded by the answer
        with self.assertRaisesRegex(dataset.DatasetError, 'not superseded'):
            dataset.check(broken)
        broken = copy.deepcopy(data)
        next(q for q in broken['queries'] if q['family'] == 'no-benefit')['relevance'] = {'L01': 2}
        with self.assertRaisesRegex(dataset.DatasetError, 'no relevant memory|stored after'):
            dataset.check(broken)


class CorpusTests(unittest.TestCase):
    def test_smaller_corpora_are_subsets_with_the_same_mix(self):
        engineering = [{'content': f'e{i}', 'project': corpus.ENGINEERING_PROJECT, 'source': f'e{i}'} for i in range(400)]
        chat = [{'content': f'c{i}', 'project': corpus.CHAT_PROJECT, 'source': f'c{i}'} for i in range(3000)]
        small, large = corpus.build(200, engineering, chat), corpus.build(2000, engineering, chat)
        self.assertLessEqual({i['content'] for i in small}, {i['content'] for i in large})
        self.assertEqual(corpus.manifest(small)['engineering'], 30)
        self.assertEqual(corpus.manifest(large)['engineering'], 300)
        self.assertEqual(corpus.manifest(small), corpus.manifest(corpus.build(200, engineering, chat)))
        with self.assertRaises(ValueError):
            corpus.build(10000, engineering, chat)


class VectorCacheTests(unittest.TestCase):
    def test_cache_serves_known_texts_and_embeds_the_rest_live(self):
        from imprint import embeddings
        known = np.array([[3.0, 4.0]], dtype=np.float16)
        cache = vectors.Cache([vectors.key('known')], known)
        live = np.array([[0.0, 2.0]], dtype=np.float32)
        with patch.object(embeddings, '_embed_raw', return_value=live) as original:
            with vectors.cached(cache):
                rows = embeddings._embed_raw(['known', 'new'])
            original.assert_called_once_with(['new'])
        np.testing.assert_allclose(rows, [[0.6, 0.8], [0.0, 1.0]], atol=1e-3)
        self.assertEqual(cache.misses, 1)

    def test_several_directories_load_as_one_cache(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            for name, text, row in (('a', 'first', [1.0, 0.0]), ('b', 'second', [0.0, 1.0])):
                part = Path(tmp) / name
                part.mkdir()
                (part / 'keys.json').write_text(json.dumps([vectors.key(text)]))
                np.save(part / 'vectors.npy', np.array([row], dtype=np.float16))
            cache = vectors.Cache.load(Path(tmp) / 'a', Path(tmp) / 'b')
            np.testing.assert_allclose(cache.get('second'), [0.0, 1.0])
            np.testing.assert_allclose(cache.get('first'), [1.0, 0.0])
            self.assertIsNone(cache.get('third'))

    def test_collecting_records_texts_with_stable_stand_ins(self):
        from imprint import config, embeddings
        sink = set()
        with patch.object(config, 'EMBEDDING_DIM', 8), vectors.collecting(sink):
            first = embeddings._embed_raw(['a', 'b'])
            again = embeddings._embed_raw(['a'])
        self.assertEqual(sink, {'a', 'b'})
        np.testing.assert_allclose(first[0], again[0])
        np.testing.assert_allclose(np.linalg.norm(first, axis=1), [1.0, 1.0], atol=1e-5)


class GateTests(unittest.TestCase):
    QUERIES = {
        'q1': {'id': 'q1', 'family': 'decision', 'relevance': {'A': 2}},
        'q3': {'id': 'q3', 'family': 'needle', 'relevance': {'B': 2}},
        'q5': {'id': 'q5', 'family': 'no-benefit', 'negative': 'in-domain', 'relevance': {}},
        'q7': {'id': 'q7', 'family': 'no-benefit', 'negative': 'in-domain', 'relevance': {}},
    }

    def row(self, query, ranking, similarity, lexical, size=0):
        return {'query': query, 'split': 'dev', 'size': size, 'ranking': ranking,
                'similarity': similarity, 'lexical': lexical}

    def test_a_row_passes_on_similarity_or_on_lexical_score(self):
        row = self.row('q1', ['A', None, 'C'], [0.5, 0.1, 0.3], [0.0, 2.5, 0.4])
        self.assertEqual(gate.kept(row, 0.4, 2.0), ['A', None])
        self.assertEqual(gate.kept(row, 0.2, 1e-9), ['A', None, 'C'])
        self.assertEqual(gate.kept(row, 0.6, float('inf')), [])

    def test_selection_keeps_every_answer_and_then_abstains_most(self):
        rows = [
            self.row('q1', ['A', None], [0.52, 0.30], [0.5, 0.5]),
            # The needle's answer is a lexical-only hit: a strict lexical floor would lose it.
            self.row('q3', [None, 'B'], [0.33, 0.0], [0.8, 3.2]),
            self.row('q5', [None, None], [0.41, 0.25], [1.0, 0.0]),
            self.row('q7', [None], [0.47], [0.0]),
        ]
        chosen = gate.select(rows, self.QUERIES)
        # The lowest t above q7's 0.47 abstains on both negatives and keeps q1's answer at 0.52; the lowest
        # l above q5's 1.0 drops its lexical noise and keeps q3's lexical-only answer at 3.2.
        self.assertEqual(chosen['rule'], (0.475, 2.0))
        self.assertEqual(chosen['dev_in_domain_abstentions'], 2)

    def test_the_test_split_never_drives_selection(self):
        rows = [self.row('q1', ['A'], [0.52], [0.0]), self.row('q5', [None], [0.41], [0.0])]
        test_only = [dict(self.row('q3', [None, 'B'], [0.45, 0.25], [0.0, 0.0]), split='test')]
        self.assertEqual(gate.select(rows, self.QUERIES), gate.select(rows + test_only, self.QUERIES))


class QualityGateTests(unittest.TestCase):
    def test_check_names_each_failed_or_missing_gate(self):
        result = {'by_size_mode': {'0/hybrid': {'recall@5': 0.9, 'foreign_visible': 0.0, 'ndcg@10': 0.8}}}
        gates = {'checks': [
            {'table': 'by_size_mode', 'cell': '0/hybrid', 'metric': 'recall@5', 'min': 0.85},
            {'table': 'by_size_mode', 'cell': '0/hybrid', 'metric': 'foreign_visible', 'max': 0.0},
            {'table': 'by_size_mode', 'cell': '0/hybrid', 'metric': 'ndcg@10', 'min': 0.85},
            {'table': 'by_size_mode', 'cell': '0/semantic', 'metric': 'ndcg@10', 'min': 0.85},
        ]}
        self.assertEqual(report.check(result, gates), [
            'by_size_mode[0/hybrid].ndcg@10 = 0.800, below 0.85',
            'by_size_mode[0/semantic].ndcg@10: missing from the report'])

    def test_the_committed_gates_name_cells_the_harness_reports(self):
        import json
        from pathlib import Path
        gates = json.loads((Path(gate.__file__).parent / 'gates.json').read_text())
        for check in gates['checks']:
            self.assertIn(check['table'], {'by_size_mode', 'by_view'})
            self.assertTrue(('min' in check) != ('max' in check), check)


class FusionFloorTests(unittest.TestCase):
    def rows(self, mode, split, size, scores):
        return [{'mode': mode, 'view': 'default', 'split': split, 'size': size, 'query': q,
                 'ndcg@10': ndcg, 'answer_visible': shown} for q, (ndcg, shown) in scores.items()]

    def test_selection_needs_every_answer_and_a_dev_gain(self):
        rows = (self.rows('hybrid', 'dev', 0, {'q1': (0.5, True), 'q3': (1.0, True)})
                # Better nDCG but loses q3's answer: not eligible.
                + self.rows('hybrid-l2', 'dev', 0, {'q1': (1.0, True), 'q3': (0.9, False)})
                + self.rows('hybrid-l1', 'dev', 0, {'q1': (0.8, True), 'q3': (1.0, True)})
                + self.rows('hybrid-l0.5', 'dev', 0, {'q1': (0.6, True), 'q3': (1.0, True)}))
        chosen = fusion.select(rows)
        self.assertEqual(chosen['floor'], 'hybrid-l1')
        self.assertAlmostEqual(chosen['dev_ndcg_gain'], 0.15)

    def test_no_floor_is_chosen_without_a_gain(self):
        rows = (self.rows('hybrid', 'dev', 0, {'q1': (1.0, True)}) + self.rows('hybrid-l1', 'dev', 0, {'q1': (1.0, True)}))
        self.assertIsNone(fusion.select(rows)['floor'])

    def test_confirmation_counts_answers_lost_per_size(self):
        base = {f'q{i}': (0.5, True) for i in range(0, 40, 2)}
        better = dict(base, q0=(1.0, False), q2=(1.0, False))
        rows = (self.rows('hybrid', 'test', 0, base) + self.rows('hybrid-l1', 'test', 0, better))
        result = fusion.confirm(rows, 'hybrid-l1')
        self.assertEqual(result['answers_lost'], {0: ['q0', 'q2']})
        self.assertFalse(result['adopt'])


class HarnessResetTests(unittest.TestCase):
    def test_resetting_a_workspace_forgets_that_its_collection_was_ready(self):
        # A run over several sizes resets each workspace between sizes; a
        # collection still marked ready was then scrolled after its deletion.
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock
        from evals.memory import harness
        from imprint import config, vectorstore as vs
        collection = config.collection_name('mle-work')
        client = Mock()
        client.collection_exists.return_value = True
        vs._collections_ready.add(collection)
        with tempfile.TemporaryDirectory() as root, \
                patch.object(vs, '_get_client', return_value=client), \
                patch.object(config, 'graph_db_path', return_value=Path(root) / 'graph.sqlite3'), \
                patch.object(config, 'wal_path', return_value=Path(root) / 'wal.jsonl'), \
                patch.object(config, 'remove_workspace'), patch.object(config, 'register_workspace'), \
                patch('imprint.workspace_policy.remove_workspace'):
            harness.reset_workspace('mle-work')
        client.delete_collection.assert_called_once_with(collection)
        self.assertNotIn(collection, vs._collections_ready)


class HarnessLatencyTests(unittest.TestCase):
    def test_the_live_query_embedding_runs_the_model_and_leaves_the_served_cache(self):
        # The replay fills the query cache with the vector the run's cache served;
        # timing a hit there measured 0.1 ms "embeddings" in every scaled run.
        from collections import OrderedDict
        from evals.memory import harness
        from imprint import embeddings
        served = lambda texts, download=True: np.array([[1.0, 0.0]] * len(texts))
        model = Mock(side_effect=lambda texts, download=True: np.array([[0.0, 1.0]] * len(texts)))
        with patch.object(embeddings, '_embed_raw', served), patch.object(embeddings, '_query_cache', OrderedDict()):
            self.assertEqual(embeddings.embed_query('what timeout fixed the hang?'), [1.0, 0.0])
            cache = embeddings._query_cache
            live = harness.live_embedder(model)
            self.assertEqual(live('what timeout fixed the hang?'), [0.0, 1.0])
            model.assert_called_once()
            self.assertIs(embeddings._query_cache, cache)
            self.assertIs(embeddings._embed_raw, served)
            self.assertEqual(embeddings.embed_query('what timeout fixed the hang?'), [1.0, 0.0])


    def test_latency_splits_search_into_the_vector_store_and_fusion(self):
        # BENCHMARK.md's audit (T-yaqx2) asked for vector store, fusion and
        # formatting apart. A fake clock makes each stage's share exact.
        from types import SimpleNamespace
        from evals.memory import harness
        from imprint import retrieval
        clock = [0.0]
        def spend(seconds):
            clock[0] += seconds
        def fuse(*args, **kwargs):
            spend(.020)
            return []
        def rows_for(query, mode, limit):
            spend(.010)
            return retrieval.fuse(query['text'], [], []) if mode == 'hybrid' else []
        def live(text):
            spend(.150)
            return [0.0]
        with patch.object(harness, 'time', SimpleNamespace(perf_counter=lambda: clock[0])), \
                patch.object(retrieval, 'fuse', fuse), patch.object(harness, 'rows_for', rows_for), \
                patch.object(harness, 'view', lambda *args: spend(.003)):
            out = harness.measure_latency({'queries': [{'text': 'q'}]}, 1, live)
            self.assertIs(retrieval.fuse, fuse, 'the timing wrapper is removed afterwards')
        hybrid, semantic = out['hybrid'], out['semantic']
        for stage, expected in (('embed', 150), ('search', 30), ('store', 10), ('fusion', 20), ('format', 3), ('total', 183)):
            self.assertAlmostEqual(hybrid[stage]['p50'], expected, places=6, msg=stage)
        self.assertAlmostEqual(semantic['fusion']['p50'], 0, places=6)
        self.assertAlmostEqual(semantic['store']['p50'], 10, places=6)

    def test_the_report_shows_stages_only_for_runs_that_timed_them(self):
        from evals.memory import report
        def timings(*stages):
            return {stage: {'p50': 1.0, 'p95': 2.0, 'p99': 3.0, 'n': 5} for stage in stages}
        run = {'config': {}, 'by_size_mode': {}, 'by_view': {}, 'by_family': {}, 'by_split': {}, 'paired': {},
               'by_session': {}, 'sizes': [
                   {'size': 100, 'latency': {'hybrid': timings('embed', 'search', 'store', 'fusion', 'format', 'total')}},
                   {'size': 10, 'latency': {'hybrid': timings('embed', 'search', 'format', 'total')}}]}
        text = report.markdown(run)
        self.assertIn('| 100/hybrid | 1.0 | 2.0 | 3.0 | 1.0 | 2.0 | 3.0 | 1.0 | 3.0 |', text)
        self.assertIn('| 10/hybrid | 1.0 | 1.0 | 2.0 | 3.0 | 1.0 | 2.0 | 3.0 | 5 |', text)
        self.assertNotIn('| 10/hybrid | 1.0 | 2.0 | 3.0 | 1.0', text, 'a run without the split has no stage row')
        run['sizes'] = run['sizes'][1:]
        self.assertNotIn('Search by stage', report.markdown(run))


class ConversationFoldingProbeTests(unittest.TestCase):
    """evals/memory/folding_conversations.py: its sample, its transcripts and its share of changed pages."""

    def question(self, qid, evidence, kind='multi-session'):
        sessions = {'s-filler': [{'role': 'user', 'content': 'Unrelated chat about tea.'},
                                 {'role': 'assistant', 'content': 'Green tea steeps at 80 degrees.'}]}
        sessions.update({sid: [{'role': 'user', 'content': f'I moved my {sid} plants to the balcony.'},
                               {'role': 'assistant', 'content': f'Balcony light suits {sid} plants.'}]
                         for sid in evidence})
        return {'question_id': qid, 'question_type': kind, 'question': f'Where are my {evidence[0]} plants?',
                'answer_session_ids': list(evidence), 'haystack_session_ids': list(sessions),
                'haystack_sessions': list(sessions.values())}

    def test_the_sample_leaves_out_abstentions_and_is_the_same_for_one_seed(self):
        from evals.memory import folding_conversations as probe
        questions = [self.question(f'q{n}', [f's{n}']) for n in range(20)] + [self.question('q3_abs', ['s3'])]
        first = probe.sample(questions, 5, seed=362)
        self.assertEqual([q['question_id'] for q in first], [q['question_id'] for q in probe.sample(questions, 5, seed=362)])
        self.assertEqual(len(first), 5)
        self.assertNotIn('q3_abs', [q['question_id'] for q in probe.sample(questions, 30, seed=1)])

    def test_each_evidence_session_is_learned_as_its_own_conversation_and_answers_its_question(self):
        import tempfile
        from pathlib import Path
        from evals.memory import folding_conversations as probe
        from imprint import cli_conversations, conversation_source
        chosen = [self.question('q1', ['fern', 'cactus']), self.question('q2', ['cactus', 'basil'])]
        with tempfile.TemporaryDirectory() as root, \
                patch.object(cli_conversations, 'derive_project', return_value='longmemeval-chats'):
            paths = probe.write_transcripts(chosen, Path(root) / 'claude', Path(root) / 'chats')
            self.assertEqual(sorted(paths), ['basil', 'cactus', 'fern'], 'evidence only, each session once')
            events = conversation_source.prepare(str(paths['fern']))['events']
            self.assertEqual([(e['role'], e['kind']) for e in events], [('user', 'message'), ('assistant', 'message')])
            sources = {sid: cli_conversations.identify(str(path))[0] for sid, path in paths.items()}
            self.assertEqual(sources['fern'], 'conversation/' + probe.session_uuid('fern')[:8])
            self.assertEqual(len(set(sources.values())), 3)
            asked = probe.queries(chosen, paths)
        self.assertEqual(asked[1]['gold'], (sources['cactus'], sources['basil']))
        self.assertEqual(asked[0]['text'], 'Where are my fern plants?')

    def test_the_changed_share_counts_the_pages_folding_changed_in_each_view(self):
        from evals.memory import folding_conversations as probe
        def row(view, folded):
            return {'view': view, 'unfolded': {'folded': 0}, 'folded': {'folded': folded}}
        results = [row('default', 1), row('default', 0), row('default', 0), row('default', 2),
                   row('limit10', 0), row('wide', 3)]
        shares = probe.changed_share(results)
        self.assertEqual((shares['default']['changed'], shares['default']['pages'], shares['default']['share']), (2, 4, .5))
        self.assertEqual(shares['limit10']['changed'], 0)
        low, high = shares['default']['wilson95']
        self.assertLess(low, .5)
        self.assertGreater(high, .5)

    def test_each_fold_is_counted_under_its_own_transcript_or_another_one(self):
        from evals.memory import folding_conversations as probe
        a, b, c, d = '1' * 16, '2' * 16, '3' * 16, '4' * 16
        source = {a: 'conversation/aaa', b: 'conversation/aaa', c: 'conversation/bbb', d: 'conversation/ccc'}
        text = (f'Workspace: default.\n[1] id:{a} sim:0.5 | source:conversation/aaa\nfirst excerpt\n'
                f'also: [2] id:{b} conversation/aaa, [3] id:{c} conversation/bbb\n\n'
                f'[4] id:{d} sim:0.4 | source:conversation/ccc\nsecond excerpt\n')
        folds = probe.folds(text, source)
        self.assertEqual(folds, [('conversation/aaa', 'conversation/aaa'), ('conversation/aaa', 'conversation/bbb')])
        turns = {'s-a': [{'role': 'user', 'content': 'one two three four five six'}],
                 's-b': [{'role': 'user', 'content': 'one two three four five seven'}]}
        results = [{'view': 'default', 'folds': folds}, {'view': 'default', 'folds': []},
                   {'view': 'limit10', 'folds': []}, {'view': 'wide', 'folds': []}]
        kinds = probe.fold_kinds(results, turns, {'conversation/aaa': 's-a', 'conversation/bbb': 's-b'})
        self.assertEqual({k: kinds['default'][k] for k in ('folds', 'same_transcript', 'other_transcript',
                                                           'pages_with_same_transcript_folds')},
                         {'folds': 2, 'same_transcript': 1, 'other_transcript': 1, 'pages_with_same_transcript_folds': 1})
        self.assertEqual(kinds['default']['other_pairs'], [{'sessions': ['s-a', 's-b'], 'folds': 1, 'common_shingles': 0.3333}])
        self.assertEqual(kinds['wide']['folds'], 0)


class PageRuleProbeTests(unittest.TestCase):
    """evals/memory/folding.py's page rules (T-3yxfh): answer text, gains and losses, the sign test."""

    def test_the_answer_text_is_kept_only_when_an_evidence_session_holds_it_verbatim(self):
        from evals.memory import folding_conversations as probe
        question = {'answer_session_ids': ['s1'], 'haystack_session_ids': ['s0', 's1'],
                    'haystack_sessions': [[{'role': 'user', 'content': 'I flew Delta once.'}],
                                          [{'role': 'user', 'content': 'My  flight with American\nAirlines was late.'}]]}
        self.assertEqual(probe.answer_text({**question, 'answer': 'American Airlines'}), 'american airlines')
        self.assertIsNone(probe.answer_text({**question, 'answer': 'Delta'}), 'only evidence sessions count')
        self.assertIsNone(probe.answer_text({**question, 'answer': '3'}), 'too short to mean anything')

    def test_the_sign_test_is_two_sided_and_one_when_nothing_differs(self):
        from evals.memory.folding import sign_test
        self.assertEqual(sign_test(0, 0), 1.0)
        self.assertEqual(sign_test(5, 5), 1.0)
        self.assertEqual(sign_test(10, 0), round(2 / 1024, 4))
        self.assertLess(sign_test(20, 4), .01)

    def test_each_rule_counts_the_questions_it_gains_and_loses_against_the_shipped_one(self):
        from evals.memory import folding
        def row(query, variant, evidence, text, visible):
            return {'query': query, 'kind': 'multi-session', 'view': 'default', 'variant': variant,
                    'visible': visible, 'also': [], 'blocks': len(visible), 'evidence_on_page': evidence,
                    'evidence_shown': evidence, 'answer_text_shown': text, 'gold_on_page': evidence > 0}
        results = []
        for variant in folding.VARIANTS:
            gained = variant == 'cap1'
            results += [row('q1', variant, 1.0 if gained else .5, None, ['a', 'b'] if gained else ['a']),
                        row('q2', variant, .5, False if gained else True, ['c']),
                        row('q3', variant, 1.0, True, ['d'])]
        for name in ('limit10', 'wide'):
            results += [{**r, 'view': name} for r in results if r['view'] == 'default']
        s = folding.variant_summary(results)
        cap1 = s['default/cap1']
        self.assertEqual(cap1['against_shipped']['evidence_on_page'], {'gains': 1, 'losses': 0, 'p': 1.0})
        self.assertEqual(cap1['against_shipped']['answer_text_shown'], {'gains': 0, 'losses': 1, 'p': 1.0})
        self.assertEqual(cap1['changed'], 1)
        self.assertEqual(cap1['answer_text_pages'], 2)
        self.assertEqual(cap1['answer_text_shown'], .5)
        self.assertEqual(s['default/fold']['changed'], 0)


class FoldingProbeTests(unittest.TestCase):
    """evals/memory/folding.py: its queries and its count of one page both ways."""

    def test_each_adr_asks_its_title_without_the_number_and_its_description(self):
        import tempfile
        from pathlib import Path
        from evals.memory import folding
        with tempfile.TemporaryDirectory() as root:
            adr = Path(root) / 'docs' / 'adr'
            adr.mkdir(parents=True)
            (adr / '0021-budgeted-evidence.md').write_text(
                '---\ntitle: ADR 0021 — Budgeted MCP evidence\ndescription: Compact excerpts: measured.\n---\n\nBody')
            (adr / 'README.md').write_text('# Index')
            asked = folding.queries(Path(root))
        self.assertEqual([(q['kind'], q['text'], q['gold']) for q in asked],
                         [('title', 'Budgeted MCP evidence', 'adr/0021-budgeted-evidence.md'),
                          ('description', 'Compact excerpts: measured.', 'adr/0021-budgeted-evidence.md')])

    def test_a_page_counts_its_overlapping_chunks_with_and_without_folding(self):
        from evals.memory import folding
        text = ''.join(f'line {i} keeps the socket open. ' for i in range(60)) + \
            'The reconnect loop backs off with jitter; cancellation closes the socket. ' + \
            ''.join(f'line {i} logs the retry count. ' for i in range(60, 120))
        middle = text.index('The reconnect loop')
        rows = [{'id': f'00000000000000c{n}', 'content': text[start:start + 1600], 'similarity': .8, 'project': 'p',
                 'source': 'docs/adr/0001-reconnect.md', 'source_start': start, 'source_end': start + 1600,
                 'recorded_device': {}, 'path_context': {}}
                for n, start in enumerate((max(0, middle - 1500), middle - 500))]
        rows.append({'id': '00000000000000d1', 'content': 'Never retry on auth errors.', 'similarity': .6,
                     'project': 'p', 'source': 'docs/auth.md', 'recorded_device': {}, 'path_context': {}})
        query = {'text': 'reconnect backoff cancellation', 'gold': 'adr/0001-reconnect.md'}
        with folding.unfolded():
            before = folding.page(rows, query, 'limit10', 'w', len)
        after = folding.page(rows, query, 'limit10', 'w', len)
        self.assertEqual((before['blocks'], before['folded'], before['repeated_blocks'], before['sources_on_page']),
                         (3, 0, 1, 2))
        self.assertEqual((after['blocks'], after['folded'], after['repeated_blocks'], after['sources_on_page']),
                         (2, 1, 0, 2))
        self.assertTrue(after['gold_shown'] and after['gold_on_page'])
        self.assertEqual(before['covered'], after['covered'])
        self.assertLess(after['tokens'], before['tokens'])
        self.assertGreater(before['repeated_text'], 0.05)
        self.assertLess(after['repeated_text'], before['repeated_text'])


if __name__ == '__main__':
    unittest.main()
