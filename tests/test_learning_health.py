"""Home says which clients' conversations keep failing to be learned, until they are learned."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import cli_conversations, cli_extract, cli_summarize, learning_health, session_learn

CLAUDE = r'\\wsl.localhost\Ubuntu\home\me\.claude\projects\-home-me-code\0b1c.jsonl'
CODEX = '/home/me/.codex/sessions/2026/12/16/rollout-2026-12-16T09-00-00-abc.jsonl'


class LearningHealthTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        environment = patch.dict(os.environ, {'IMPRINT_DATA_DIR': folder.name, 'IMPRINT_WORKSPACE': 'default'})
        environment.start()
        self.addCleanup(environment.stop)

    def learn(self, transcript, conversation=None, summary=None):
        """One run of the Stop hook's learner whose steps answer, or fail with the error given."""
        with patch.object(cli_conversations, 'index_transcript', side_effect=conversation, return_value=(1, 0)), \
                patch.object(cli_extract, 'extract', return_value=0), \
                patch.object(cli_summarize, 'summarize_transcript', side_effect=summary, return_value={}), patch('builtins.print'):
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
                'client': 'claude-code', 'name': 'Claude Code', 'step': 'conversation', 'conversations': 1, 'runs': 3,
                'since': 1_000.0, 'last': 1_120.0, 'error': 'RuntimeError: 401 (Unauthorized) Must provide an API key'}])
            self.learn(CLAUDE)
        self.assertEqual(learning_health.repeated(), [])

    def test_different_conversations_of_one_client_count_together_and_steps_apart(self):
        for name in ('a', 'b', 'c'):
            self.learn(CLAUDE.replace('0b1c', name), summary=OSError('no model'))
        self.learn(CODEX, conversation=OSError('changed'))
        self.assertEqual([(group['client'], group['step'], group['conversations'], group['runs']) for group in learning_health.repeated()],
                         [('claude-code', 'summary', 3, 3)])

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
            ('/home/me/.cursor/projects/code/agent-transcripts/a/a.jsonl', 'cursor'),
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
