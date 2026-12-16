"""Home says which clients' conversations keep failing to be learned, until they are learned."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import cli_conversations, cli_extract, cli_summarize, config, config_schema, learning_health, privacy_filter, session_learn

CLAUDE = r'\\wsl.localhost\Ubuntu\home\me\.claude\projects\-home-me-code\0b1c.jsonl'
CURSOR = '/home/me/.cursor/projects/code/agent-transcripts/a/a.jsonl'
CODEX = '/home/me/.codex/sessions/2026/12/16/rollout-2026-12-16T09-00-00-abc.jsonl'


class LearningHealthTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        environment = patch.dict(os.environ, {'IMPRINT_DATA_DIR': folder.name, 'IMPRINT_WORKSPACE': 'default'})
        environment.start()
        self.addCleanup(environment.stop)

    def learn(self, transcript, conversation=None, summary=None, summarized=None):
        """One run of the Stop hook's learner whose steps answer, or fail with the error given."""
        with patch.object(cli_conversations, 'index_transcript', side_effect=conversation, return_value=(1, 0)), \
                patch.object(cli_extract, 'extract', return_value=0), \
                patch.object(cli_summarize, 'summarize_transcript', side_effect=summary,
                             return_value=summarized or {'status': 'ok'}), patch('builtins.print'):
            session_learn._learn(transcript)

    def test_failures_in_a_row_show_with_their_reason_and_start_until_a_run_succeeds(self):
        refused = RuntimeError('401 (Unauthorized)\nMust provide an API key')
        with patch.object(learning_health.time, 'time', side_effect=lambda: self.now):
            self.now = 1_000.0
            self.learn(CLAUDE, conversation=refused)
            self.now = 1_060.0
            self.learn(CLAUDE, conversation=refused)
            self.assertEqual(learning_health.repeated(), [])
            self.now = 1_120.0
            self.learn(CLAUDE, conversation=refused)
            self.assertEqual(learning_health.repeated(), [{
                'client': 'claude-code', 'name': 'Claude Code', 'step': 'conversation', 'workspace': 'default', 'conversations': 1, 'runs': 3,
                'since': 1_000.0, 'last': 1_120.0, 'error': 'RuntimeError: 401 (Unauthorized) Must provide an API key'}])
            self.learn(CLAUDE)
        self.assertEqual(learning_health.repeated(), [])

    def test_different_conversations_of_one_client_count_together_and_steps_apart(self):
        for name in ('a', 'b', 'c'):
            self.learn(CLAUDE.replace('0b1c', name), summary=OSError('no model'))
        self.learn(CODEX, conversation=OSError('changed'))
        self.assertEqual([(group['client'], group['step'], group['conversations'], group['runs']) for group in learning_health.repeated()],
                         [('claude-code', 'summary', 3, 3)])

    def test_summaries_that_work_again_end_the_notice_though_the_failed_conversations_are_over(self):
        for name in ('a', 'b', 'c'):
            self.learn(CLAUDE.replace('0b1c', name), summary=OSError('no model'))
        self.learn(CODEX)
        self.learn(CLAUDE.replace('0b1c', 'd'), summarized={'status': 'skipped', 'reason': 'too-short'})
        self.assertEqual(len(learning_health.repeated()), 1)
        self.learn(CLAUDE.replace('0b1c', 'd'))
        self.assertEqual(learning_health.repeated(), [])

    def test_another_conversation_learned_leaves_the_one_that_keeps_failing(self):
        for _ in range(3):
            self.learn(CLAUDE, conversation=OSError('changed'))
            self.learn(CLAUDE.replace('0b1c', 'd'))
        self.assertEqual([(group['step'], group['conversations'], group['runs']) for group in learning_health.repeated()],
                         [('conversation', 1, 3)])

    def test_a_summary_without_an_answer_to_keep_counts_as_failed(self):
        for _ in range(3):
            self.learn(CLAUDE, summarized={'status': 'failed', 'reason': 'no JSON'})
        self.assertEqual([(group['step'], group['error']) for group in learning_health.repeated()], [('summary', 'RuntimeError: no JSON')])

    def test_the_privacy_filter_that_cannot_run_is_named_and_stops_no_step(self):
        config_schema.write_config({'redact': {'privacy_filter': True}})
        with patch.object(privacy_filter, 'spans', side_effect=OSError('the model is missing')), \
                patch.object(cli_conversations, 'index_transcript', side_effect=RuntimeError('what the person wrote')), \
                patch.object(cli_extract, 'extract', return_value=0), \
                patch.object(cli_summarize, 'summarize_transcript', return_value={'status': 'ok'}) as summary, patch('builtins.print'):
            for _ in range(3):
                session_learn._learn(CLAUDE)
        self.assertEqual(summary.call_count, 3)
        [problem] = learning_health.repeated()
        self.assertIn('the model is missing', problem['error'])
        self.assertNotIn('what the person wrote', (self.data / 'learning.json').read_text(encoding='utf-8'))

    def test_an_opencode_session_that_cannot_be_exported_counts_until_it_is_learned(self):
        exported = str(self.data / 'opencode_sessions' / '0f' / 'ses_1.jsonl')
        with patch.object(session_learn.queue_lock, 'try_lock', return_value=1), patch.object(session_learn.queue_lock, 'unlock'), \
                patch.object(session_learn.queue_lock, 'acquire', return_value=1), patch.object(session_learn.queue_lock, 'release'), \
                patch.object(session_learn, 'SETTLE_SECONDS', 0):
            def broken():
                raise OSError('database is locked')
            for _ in range(3):
                session_learn.learn('opencode:ses_1', export=broken)
        self.assertEqual([(group['client'], group['error']) for group in learning_health.repeated()],
                         [('opencode', 'OSError: database is locked')])
        self.learn(exported)
        self.assertEqual(learning_health.repeated(), [])

    def test_one_conversation_is_known_by_every_spelling_of_its_path(self):
        for name in (CLAUDE, CLAUDE.replace('wsl.localhost', 'wsl$'), CLAUDE.replace('\\', '/')):
            learning_health.failed(name, 'conversation', OSError('changed'))
        self.assertEqual([(group['conversations'], group['runs']) for group in learning_health.repeated()], [(1, 3)])

    def test_a_conversation_belongs_to_the_workspace_it_was_tried_in(self):
        for workspace in ('default', 'studio', 'studio', 'studio'):
            with patch.dict(os.environ, {'IMPRINT_WORKSPACE': workspace}), \
                    patch.object(config, 'get_known_workspaces', return_value=['default', 'studio']):
                learning_health.failed(CLAUDE.replace('0b1c', workspace), 'conversation', OSError('changed'))
        self.assertEqual([(group['workspace'], group['runs']) for group in learning_health.repeated()], [('studio', 3)])

    def test_a_conversation_the_learn_command_fails_on_too_counts_once_more(self):
        root = self.data / 'profile'
        path = root / 'projects' / 'code' / '0b1c.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text('{}\n', encoding='utf-8')
        for _ in range(3):
            learning_health.failed(str(path), 'conversation', OSError('changed'))
        with patch.object(cli_conversations.vs, 'get_source_mtimes', return_value={}), \
                patch.object(cli_conversations, 'owned', return_value=True), \
                patch.object(cli_conversations, 'learn_auto_memory', return_value=0), \
                patch.object(cli_conversations, 'index_transcript', side_effect=OSError('still')), patch('builtins.print'):
            self.assertEqual(cli_conversations.learn([('claude-code', str(root))]), 1)
        self.assertEqual([(group['runs'], group['error']) for group in learning_health.repeated()], [(4, 'OSError: still')])

    def test_a_conversation_learned_by_the_learn_command_is_forgotten(self):
        root = self.data / 'profile'
        path = root / 'projects' / 'code' / '0b1c.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text('{}\n', encoding='utf-8')
        for _ in range(3):
            learning_health.failed(str(path), 'conversation', OSError('changed'))
        self.assertEqual(len(learning_health.repeated()), 1)
        with patch.object(cli_conversations.vs, 'get_source_mtimes', return_value={}), \
                patch.object(cli_conversations, 'owned', return_value=True), \
                patch.object(cli_conversations, 'learn_auto_memory', return_value=0), \
                patch.object(cli_conversations, 'index_transcript', return_value=(1, 0)), patch('builtins.print'):
            self.assertEqual(cli_conversations.learn([('claude-code', str(root))]), 0)
        self.assertEqual(learning_health.repeated(), [])

    def test_a_secret_in_the_reason_is_not_kept(self):
        secret = 'sk-ant-api03-' + 'Ab3dEf6hIj9kLm2nOp5q' * 4
        learning_health.failed(CLAUDE, 'conversation', RuntimeError(f'refused {secret}'))
        kept = (self.data / 'learning.json').read_text(encoding='utf-8')
        self.assertNotIn(secret, kept)
        self.assertIn('REDACTED', kept)

    def test_a_conversation_nobody_tried_for_a_week_is_dropped(self):
        for _ in range(3):
            learning_health.failed(CLAUDE, 'conversation', OSError('changed'))
        with patch.object(learning_health.time, 'time', return_value=learning_health.time.time() + learning_health.KEEP_SECONDS + 1):
            self.assertEqual(learning_health.repeated(), [])

    def test_a_record_that_cannot_be_written_leaves_the_other_steps_running(self):
        with patch.object(learning_health.os, 'replace', side_effect=PermissionError('in use')), \
                patch.object(learning_health.time, 'sleep'), patch.object(cli_summarize, 'summarize_transcript', return_value={}) as summary, \
                patch.object(cli_conversations, 'index_transcript', side_effect=OSError('changed')), \
                patch.object(cli_extract, 'extract', return_value=0), patch('builtins.print'):
            session_learn._learn(CLAUDE)
        summary.assert_called_once()

    def test_each_client_is_told_by_where_it_keeps_its_conversations(self):
        for transcript, client in [
            (CLAUDE, 'claude-code'), (CODEX, 'codex'),
            (CURSOR, 'cursor'), ('/home/me/.grok/agent-host/projects/code/agent-transcripts/a/a.jsonl', 'grok'),
            ('/home/me/.copilot/session-state/a/events.jsonl', 'copilot'), ('C:\\x\\sessions\\a\\a.messages.json', 'cline'),
            ('opencode:ses_1', 'opencode'), ('C:\\data\\opencode_sessions\\ses_1.jsonl', 'opencode'), ('/tmp/a.jsonl', '')]:
            self.assertEqual(learning_health.client_of(transcript), client, transcript)

    def test_the_queue_answer_carries_it(self):
        from fastapi.testclient import TestClient

        from imprint import api
        for _ in range(3):
            learning_health.failed(CODEX, 'conversation', OSError('changed'))
        with patch.object(api, '_background_state', return_value={'job': None}), \
                patch.object(api, '_active_from_any_source', return_value=None), \
                patch.object(api.job_queue, 'list_queue', return_value={'queued': [], 'recent': []}):
            answer = TestClient(api.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234)).get('/api/queue')
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual([(group['name'], group['runs'], group['error']) for group in json.loads(answer.text)['learning']],
                         [('Codex', 3, 'OSError: changed')])


if __name__ == '__main__':
    unittest.main()
