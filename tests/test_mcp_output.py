import json
import unittest
from unittest.mock import patch

from imprint import server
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


class FoldedEvidenceTests(unittest.TestCase):
    """A page shows each stretch of text once (audit A4)."""

    def row(self, rid, content, source='src/net/reconnect.py', similarity=.8, **fields):
        return {'id': rid, 'content': content, 'similarity': similarity, 'project': 'p', 'source': source,
                'type': 'finding', 'recorded_device': {'id': 'd1', 'name': 'laptop'}, 'path_context': {}, **fields}

    def test_overlapping_chunks_of_one_source_take_one_block(self):
        # Chunks overlap by a stretch that holds the query's terms: each
        # excerpt centres on it, so the page showed it four times.
        text = ''.join(f'line {i} keeps the socket open. ' for i in range(60)) + \
            'The reconnect loop backs off with jitter; cancellation closes the socket. ' + \
            ''.join(f'line {i} logs the retry count. ' for i in range(60, 120))
        middle = text.index('The reconnect loop')
        rows = [self.row(f'c{n}', text[start:start + 1600], source_start=start, source_end=start + 1600,
                         chunk_index=n)
                for n, start in enumerate((max(0, middle - 1500), middle - 1000, middle - 500, middle - 100))]
        rows.append(self.row('d1', 'Reconnect policy decision: never retry on auth errors.', source='decisions/auth.md'))
        text = compact_search(rows, 'reconnect backoff cancellation', 'team', 0, 10, 4000, .2)
        self.assertEqual(text.count('The reconnect loop backs off'), 1, text)
        self.assertRegex(text, r'also: \[2\] id:c1 src/net/reconnect.py, \[3\] id:c2 src/net/reconnect.py, '
                               r'\[4\] id:c3 src/net/reconnect.py')
        self.assertIn('[5] id:d1', text)
        self.assertNotIn('More results', text)

    def test_an_identical_excerpt_of_another_memory_is_folded(self):
        same = 'The Dispatcher claims a Task, works in a worktree and never pushes or merges itself. ' * 4
        rows = [self.row('a', same, source='conversation/f8cc820b'),
                self.row('b', 'Unrelated note about the dashboard layout and its tabs.', source='notes.md'),
                self.row('c', same, source='conversation/f8cc820b')]
        text = compact_search(rows, 'dispatcher worktree', 'team', 0, 5, 4000, .2)
        self.assertEqual(text.count('never pushes or merges itself. The'), 3, text)  # one block, its 4 repeats
        self.assertIn('also: [3] id:c conversation/f8cc820b', text)
        self.assertIn('[2] id:b', text)

    def test_text_that_only_shares_a_little_is_shown(self):
        rows = [self.row('a', 'Retry the reconnect with backoff, then close the socket on cancellation.'),
                self.row('b', 'Retry the reconnect with backoff; log every attempt to the audit table with its '
                              'device, its time and the error the server returned.', source='other.py')]
        text = compact_search(rows, 'reconnect backoff', 'team', 0, 5, 4000, .2)
        self.assertIn('[1] id:a', text)
        self.assertIn('[2] id:b', text)
        self.assertNotIn('also:', text)

    def test_a_folded_row_counts_toward_the_continuation(self):
        same = 'background ' * 40 + 'reconnect retry and cancellation ' * 20
        rows = [self.row(f'm{i}', same, source=f'source-{i}.py') for i in range(4)] + \
               [self.row(f'n{i}', f'distinct note {i} about reconnect ' + 'filler words ' * 80, source=f'n{i}.md')
                for i in range(6)]
        order = [f'm{i}' for i in range(4)] + [f'n{i}' for i in range(6)]
        for budget in (1200, 2000, 4000, 12000):
            text = compact_search(rows, 'reconnect cancellation', 'team', 0, 10, budget, .2)
            self.assertLessEqual(len(text), budget)
            mentioned = [rid for rid in order if f'id:{rid} ' in text]
            self.assertEqual(mentioned, order[:len(mentioned)])
            self.assertIn(f'offset={len(mentioned)}', text)
            if budget >= 2000:
                self.assertIn('also: [2] id:m1 source-1.py, [3] id:m2 source-2.py, [4] id:m3 source-3.py', text)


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
