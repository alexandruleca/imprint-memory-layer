"""detail="full": the first search's session context takes at most half of the budget, so its
results still show (T-32wn6)."""
import tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from qdrant_client import QdrantClient, models
from imprint import config, vectorstore as vs, server, imprint_graph as kg


class FullModeTests(unittest.TestCase):
    def test_the_first_full_search_shows_results_after_its_session_context(self):
        client = QdrantClient(':memory:')
        with tempfile.TemporaryDirectory() as d, patch.object(config, 'get_data_dir', return_value=Path(d)), \
             patch.object(vs, '_get_client', return_value=client), patch.object(vs, '_wal_log'), \
             patch.object(config, 'EMBEDDING_DIM', 3), patch.object(config, 'get_known_workspaces', return_value=['default']), \
             patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.]), patch.object(client, 'create_payload_index'), \
             patch.object(server, '_validate_ws', return_value=('default', None)), patch.dict(kg._conns, clear=True), \
             patch.object(server, '_woken_workspaces', set()):
            vs._collections_ready.clear()
            c, coll = vs._ensure_collection('default')
            now = time.time()
            pts = []
            for i in range(60):
                kind = ['decision', 'pattern', 'bug', 'architecture', 'finding'][i % 5]
                pts.append(models.PointStruct(id=i + 1, vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]}, payload={
                    '_mid': f'{i:016x}', 'type': kind, 'project': f'project-{i % 12}', 'source': f'conversation/{i:08x}',
                    'timestamp': now - i, 'tags': {'lang': 'python', 'layer': 'api', 'domain': ['db', 'auth']},
                    'content': f'{kind.title()} {i}: the reconnect loop uses exponential backoff with jitter and a cap of 30 seconds, '
                               'because the server drops idle sockets after a minute and storms followed restarts.'}))
            c.upsert(coll, pts)
            for i in range(10):
                kg.add(f'service-{i}', 'depends on', 'the durable SQLite queue and its advisory lock', workspace='default')
            text = server.search('reconnect backoff', detail='full')
            kg._close_all()
            vs._collections_ready.clear()
        self.assertLessEqual(len(text), 4000)
        context, results = text.split('\n\n---\n\n', 1)
        self.assertLessEqual(len(context), 2000)
        self.assertIn('session context cut to leave room for the results', context)
        self.assertGreaterEqual(results.count('] id:'), 1)


class FullModePagesTests(unittest.TestCase):
    def page(self, rows, offset=0, limit=3):
        with patch.object(server, '_validate_ws', return_value=('default', None)), \
                patch.object(server, 'search_rows', return_value=rows), \
                patch.object(server, '_woken_workspaces', {'default'}):
            return server.search('reconnect backoff', detail='full', offset=offset, limit=limit)

    def row(self, n, similarity=.7, **fields):
        return {'id': f'm{n}', 'content': f'Result {n}: reconnect with backoff.', 'similarity': similarity,
                'project': 'p', 'source': f's{n}.md', 'type': 'decision', 'match_type': 'hybrid', **fields}

    def test_a_later_page_is_numbered_from_its_offset(self):
        text = self.page([self.row(n) for n in (4, 5, 6)], offset=3)
        self.assertIn('[4] id:m4', text)
        self.assertIn('[6] id:m6', text)
        self.assertNotIn('[1] id:', text)

    def test_a_full_page_offers_the_next_even_when_the_threshold_took_rows_out(self):
        rows = [self.row(1), self.row(2, similarity=.01, lexical_score=0), self.row(3)]
        self.assertIn('offset=3', self.page(rows))
        self.assertNotIn('offset=', self.page([self.row(1), self.row(2)]))

    def test_an_exact_term_hit_is_not_shown_with_a_zero_similarity(self):
        # A lexical-only hit scores above retrieval.LEXICAL_RANK_MIN, which the relevance gate keeps.
        text = self.page([self.row(1, similarity=0.0, match_type='lexical', lexical_score=3.2)])
        self.assertIn('exact-term match', text)
        self.assertNotIn('semantic similarity: 0.000', text)


if __name__ == '__main__':
    unittest.main()
