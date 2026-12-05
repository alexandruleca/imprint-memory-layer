"""The memory lifecycle evaluation's scoring, dataset checks, corpus and vector
cache (evals/memory). These run in PR CI; the measurement itself is a manual or
scheduled job because it needs the embedding model."""
import copy
import unittest
from unittest.mock import patch

import numpy as np

from evals.memory import corpus, dataset, metrics, vectors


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

    def test_collecting_records_texts_with_stable_stand_ins(self):
        from imprint import config, embeddings
        sink = set()
        with patch.object(config, 'EMBEDDING_DIM', 8), vectors.collecting(sink):
            first = embeddings._embed_raw(['a', 'b'])
            again = embeddings._embed_raw(['a'])
        self.assertEqual(sink, {'a', 'b'})
        np.testing.assert_allclose(first[0], again[0])
        np.testing.assert_allclose(np.linalg.norm(first, axis=1), [1.0, 1.0], atol=1e-5)


if __name__ == '__main__':
    unittest.main()
