import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from imprint import read_api, server
from imprint.mcp_output import compact_search, excerpt, expand_hint


class ResultHeaderTests(unittest.TestCase):
    """What a result's header tells an agent (audit A3, A5, A12)."""

    def header(self, **fields):
        row = {'id': 'm1', 'content': 'the store moved from Redis to SQLite', 'similarity': .71, 'project': 'p',
               'source': 'notes.md', 'type': 'decision', 'recorded_device': {'id': 'd1', 'name': 'laptop'},
               'path_context': {}, **fields}
        return compact_search([row], 'redis', 'team', 0, 5, 4000, .2).splitlines()[1]

    def test_a_result_says_when_it_was_recorded(self):
        self.assertIn('recorded 2025-03-01', self.header(recorded_at=1740830400.0, timestamp=1764000000.0))
        self.assertIn('recorded 2025-11-24', self.header(timestamp=1764000000.0))
        for unknown in ({}, {'timestamp': 0}, {'timestamp': float('nan')}, {'timestamp': True}, {'recorded_at': 1e20}):
            self.assertNotIn('recorded 1', self.header(**unknown), unknown)

    def test_an_exact_term_hit_shows_its_match_not_a_zero_similarity(self):
        lexical = self.header(similarity=0.0, match_type='lexical', lexical_score=.6)
        self.assertIn('id:m1 match:lexical', lexical)
        self.assertNotIn('sim:0.000', lexical)
        self.assertIn('id:m1 sim:0.710 match:hybrid', self.header(match_type='hybrid'))
        self.assertIn('id:m1 sim:0.710 |', self.header())

    def test_paths_that_help_no_one_here_are_left_to_get_memory(self):
        far = {'original_source_path': '/home/someone/.claude/projects/x/' + 'a' * 120 + '.jsonl',
               'path_status': 'outside-workspace-roots'}
        self.assertNotIn('original path', self.header(source='conversation/f8cc820b', path_context=far))
        self.assertNotIn('original path', self.header(path_context=far))
        self.assertNotIn('original path', self.header(path_context={**far, 'path_status': 'foreign-unmapped'}))
        kept = self.header(path_context={**far, 'path_status': 'local-file-missing'})
        self.assertIn('original path (reference)', kept)
        self.assertIn('path status: local-file-missing', kept)


class OneBlockPerResultTests(unittest.TestCase):
    """Every result on a page has a block of its own, in rank order, repeated
    text included; the continuation skips none (ADR 0021; folding, ADR 0362,
    was removed by T-3yxfh)."""

    def row(self, rid, content, source, similarity=.8):
        return {'id': rid, 'content': content, 'similarity': similarity, 'project': 'p', 'source': source,
                'type': 'finding', 'recorded_device': {'id': 'd1', 'name': 'laptop'}, 'path_context': {}}

    def test_an_identical_excerpt_of_another_memory_keeps_its_block(self):
        same = 'The Dispatcher claims a Task, works in a worktree and never pushes or merges itself. ' * 4
        rows = [self.row('a', same, 'conversation/f8cc820b'),
                self.row('b', 'Unrelated note about the dispatcher dashboard layout.', 'notes.md'),
                self.row('c', same, 'conversation/f8cc820b')]
        text = compact_search(rows, 'dispatcher worktree', 'team', 0, 5, 4000, .2)
        for number, rid in enumerate('abc', 1):
            self.assertRegex(text, rf'(?m)^\[{number}\] id:{rid} ')
        self.assertNotIn('also:', text)

    def test_paging_through_repeated_text_skips_nothing(self):
        same = 'background ' * 40 + 'reconnect retry and cancellation ' * 20
        rows = [self.row(f'm{i}', same, f'source-{i}.py') for i in range(4)] + \
               [self.row(f'n{i}', f'distinct note {i} about reconnect ' + 'filler words ' * 80, f'n{i}.md')
                for i in range(6)]
        order = [row['id'] for row in rows]
        for budget in (1200, 2000, 4000, 12000):
            text = compact_search(rows, 'reconnect cancellation', 'team', 0, 10, budget, .2)
            self.assertLessEqual(len(text), budget)
            shown = [rid for rid in order if f'id:{rid} ' in text]
            self.assertEqual(shown, order[:len(shown)])
            self.assertEqual(len(re.findall(r'(?m)^\[\d+\] id:', text)), len(shown), 'one block per result')
            if len(shown) < len(order):
                self.assertIn(f'offset={len(shown)}', text)


class RelevanceGateTests(unittest.TestCase):
    """Which ranked results reach the agent (ADR 0364)."""

    def setUp(self):
        from imprint import config, model_profiles

        # The shipped GGUF checkpoint on every host; the MLX one is checked from a fresh import below.
        self.enterContext(patch('imprint.mlx_runtime.enabled', return_value=False))
        self.enterContext(patch.multiple(config, MODEL_NAME=model_profiles.EMBEDDING_REPO,
                                        MODEL_REVISION=model_profiles.EMBEDDING_REVISION,
                                        MODEL_FILE=model_profiles.EMBEDDING_FILE))

    rows = [{'id': 'similar', 'content': 'Retry the reconnect with backoff.', 'similarity': .62, 'lexical_score': 0},
            {'id': 'weak', 'content': 'A note on the reconnect screen.', 'similarity': .45, 'lexical_score': 1.2},
            {'id': 'exact', 'content': 'RECONNECT_MAX_TRIES is 5.', 'similarity': .31, 'lexical_score': 3.4}]

    def test_a_result_passes_on_similarity_or_on_a_strong_lexical_match(self):
        from imprint.retrieval import relevant
        self.assertEqual([r['id'] for r in self.rows if relevant(r, .475, 2.0)], ['similar', 'exact'])
        self.assertEqual([r['id'] for r in self.rows if relevant(r, .2, 0.0)], ['similar', 'weak', 'exact'])
        self.assertFalse(relevant({'similarity': .1, 'lexical_score': 0}, .2, 0.0))  # 0 keeps overlap, not nothing

    def test_compact_search_skips_what_the_rule_drops_and_pages_past_it(self):
        text = compact_search(self.rows, 'reconnect', 'team', 0, 3, 4000, .475, 2.0)
        self.assertIn('id:similar ', text)
        self.assertIn('id:exact ', text)
        self.assertNotIn('id:weak ', text)
        self.assertIn('id:weak ', compact_search(self.rows, 'reconnect', 'team', 0, 3, 4000, .2))

    def test_an_unrelated_memory_sharing_one_word_is_not_shown_as_evidence(self):
        # Audit T-32wn6 (A2, T-k89kq): cosine 0 and only "release" in common with a
        # nine-term question was printed as result [1].
        from imprint import retrieval
        query = 'how should cache invalidation work for the release notes endpoint'
        unrelated = {'id': '0000000000000001', 'content': 'We deployed the release on Tuesday after lunch.',
                     'similarity': 0.0, 'project': 'app', 'source': 'notes.md'}
        rows = retrieval.fuse(query, [], [unrelated])
        self.assertGreater(rows[0]['lexical_score'], 0)
        text = compact_search(rows, query, 'team', 0, 5, 4000, *read_api.relevance_cut_off())
        self.assertNotIn('id:0000000000000001', text)
        self.assertIn('No relevant matches', text)

    def test_a_full_page_the_rule_empties_says_nothing_matched_and_offers_no_next(self):
        # Five weak results fill the page's limit; before, it printed only
        # "More results may exist: offset=5" and the agent paged through more of them.
        rows = [{'id': f'{i:016x}', 'content': 'Lunch notes.', 'similarity': .3 - .01 * i, 'lexical_score': .4}
                for i in range(5)]
        text = compact_search(rows, 'what is the capital of australia', 'team', 0, 5, 4000, .475, 2.0)
        self.assertIn('No relevant matches', text)
        self.assertNotIn('offset=', text)

    def test_full_search_applies_the_same_rule(self):
        with patch.object(server, '_validate_ws', return_value=('team', None)), \
             patch.object(server, 'search_rows', return_value=[dict(r, project='app', source=f"{r['id']}.md", source_hash='')
                                                               for r in self.rows]), \
             patch.object(server, 'RELEVANCE_THRESHOLD', .475), patch.object(server, 'RELEVANCE_LEXICAL_MIN', 2.0), \
             patch.object(server, 'wake_up', return_value=''), patch.object(server, '_woken_workspaces', {'team'}):
            text = server.search('reconnect', detail='full')
        self.assertIn('similar', text)
        self.assertNotIn('id:weak', text)
        self.assertNotIn('reconnect screen', text)

    def test_only_the_shipped_embedding_gets_the_measured_cut_off(self):
        from imprint import config
        self.assertTrue(config.shipped_embedding())
        # Computed now: the module's constants hold whatever model was configured when it was
        # first imported, which in a test run can be one a fixture patched in.
        self.assertEqual(read_api.relevance_cut_off(), (.475, 2.0))
        with patch.object(config, 'EMBEDDING_DIM', 3):
            self.assertEqual(read_api.relevance_cut_off(), (.2, 0.0))
        for key, value in [('MODEL_NAME', 'someone/other-embedding'), ('MODEL_REVISION', 'main'),
                           ('MODEL_FILE', 'other.gguf'), ('EMBEDDING_DIM', 512),
                           ('POOLING', 'mean'), ('QUERY_INSTRUCTION', 'another task')]:
            with patch.object(config, key, value):
                self.assertFalse(config.shipped_embedding(), key)

    def test_apple_silicon_gets_the_measured_cut_off_for_the_shipped_mlx_checkpoint(self):
        # Import config from scratch with MLX on, so its platform switch to the MLX checkpoint runs (T-nd7ys).
        script = """
import json, sys
from unittest.mock import patch
with patch('imprint.mlx_runtime.enabled', return_value=sys.argv[1] == 'mlx'):
    from imprint import config, mlx_runtime, read_api
    print(json.dumps([config.MODEL_NAME, config.MODEL_REVISION, config.shipped_embedding(),
                      read_api.relevance_cut_off(), list(mlx_runtime.EMBEDDING)]))
"""
        with tempfile.TemporaryDirectory() as data:
            env = {k: v for k, v in os.environ.items() if not k.startswith('IMPRINT_')}
            env['IMPRINT_DATA_DIR'] = data

            def imported(runtime, **settings):
                return json.loads(subprocess.check_output(
                    [sys.executable, '-c', script, runtime], env={**env, **settings}))

            name, revision, shipped, cut_off, checkpoint = imported('mlx')
            self.assertEqual([name, revision], checkpoint)
            self.assertTrue(shipped)
            self.assertEqual(cut_off, [.475, 2.0])
            self.assertEqual(imported('gguf')[2:4], [True, [.475, 2.0]])
            for settings in [{'IMPRINT_MODEL_NAME': 'mlx-community/other-embedding'},
                             {'IMPRINT_MODEL_NAME': checkpoint[0], 'IMPRINT_MODEL_REVISION': 'main'},
                             {'IMPRINT_EMBEDDING_DIM': '512'}, {'IMPRINT_QUERY_INSTRUCTION': 'Find this'}]:
                with self.subTest(**settings):
                    self.assertEqual(imported('mlx', **settings)[2:4], [False, [.2, 0.0]])


class CompactEvidenceTests(unittest.TestCase):
    def test_expansion_hint_names_the_actual_mcp_argument(self):
        self.assertIn('get_memory(memory_id="b93a69214464b791")',
                      expand_hint('b93a69214464b791', 0, 100, 1000))

    def rows(self):
        return [{'id': f'memory-{i}', 'content': ('background ' * 300) + 'reconnect retry and cancellation ' * 20,
                 'similarity': .8, 'project': 'project', 'source': f'source-{i}.py', 'type': 'finding',
                 'source_hash': 'a' * 64, 'recorded_device': {'id': 'other-device', 'name': 'workstation'},
                 'path_context': {'original_source_path': '/foreign/project/code.py', 'path_status': 'unmapped'}}
                for i in range(10)]

    def test_excerpt_finds_late_query_evidence_and_preserves_original_text(self):
        content = 'unrelated background. ' * 300 + 'retry reconnect cancellation, then retry.'
        text, start, truncated = excerpt(content, 'reconnect cancellation retry', 200)
        self.assertIn('reconnect cancellation', text)
        self.assertGreater(start, 0)
        self.assertTrue(truncated)
        self.assertEqual(content[start:start + len(text)], text)

    def test_compact_budget_preserves_ids_provenance_and_continuation(self):
        rows = self.rows()
        for budget in (1200, 2000, 4000, 12000):
            text = compact_search(rows, 'reconnect cancellation', 'team', 0, 10, budget, .2)
            self.assertLessEqual(len(text), budget)
            self.assertIn('id:memory-0', text)
            self.assertIn('recorded on: workstation', text)
            self.assertIn('path status: unmapped', text)
            emitted = sum('id:memory-' + str(i) + ' ' in text for i in range(10))
            self.assertGreater(emitted, 0)
            self.assertIn(f'offset={emitted}', text)
            self.assertNotIn('graph_scope', text)

    def test_default_search_does_not_load_unrelated_session_context(self):
        with patch.object(server, '_validate_ws', return_value=('team', None)), \
             patch.object(server.vs, 'search', return_value=self.rows()[:5]) as search, \
             patch.object(server, 'wake_up') as wake:
            text = server.search('reconnect cancellation')
            wake.assert_not_called()
            self.assertEqual(search.call_args.kwargs['limit'], 5)
            self.assertLessEqual(len(text), 4000)
            self.assertIn('get_memory', text)

    def test_selected_memory_supports_lossless_content_pagination(self):
        content = 'x' * 12000 + 'end'
        with patch.object(server, '_validate_ws', return_value=('team', None)), \
             patch('imprint.cli_viz.get_memory', return_value={'id': 'id', 'content': content}):
            first = json.loads(server.get_memory('id'))
            self.assertEqual(len(first['content']), 4000)
            self.assertEqual(first['next_start'], 4000)
            rebuilt = ''
            start = 0
            while True:
                row = json.loads(server.get_memory('id', start=start))
                rebuilt += row['content']
                if row['next_start'] is None:
                    break
                start = row['next_start']
            self.assertEqual(rebuilt, content)


if __name__ == '__main__':
    unittest.main()
