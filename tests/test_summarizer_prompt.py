"""Only conversation text reaches the enabled summarizer."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import cli_summarize


class SummarizerPromptTests(unittest.TestCase):
    def prompt(self, records, *, cline=False):
        settings = {'summarizer.enabled': True, 'summarizer.min_messages': 1, 'summarizer.max_input_tokens': 5000}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ('session.messages.json' if cline else 'session.jsonl')
            body = json.dumps({'messages': records}) if cline else '\n'.join(map(json.dumps, records))
            path.write_text(body, encoding='utf-8')
            with patch.object(cli_summarize.config_schema, 'resolve', side_effect=lambda key: (settings[key],)), \
                    patch.object(cli_summarize, '_call_summarizer_llm', return_value='{"facts": []}') as call:
                self.assertEqual(cli_summarize.summarize_transcript(path)['status'], 'ok')
            call.assert_called_once()
            return call.call_args.args[0].removeprefix(cli_summarize._SUMMARIZER_PROMPT)

    def test_codex_rollout_uses_message_payloads_once(self):
        records = [
            {'type': 'session_meta', 'payload': {'id': 'session'}},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
                                                 'content': [{'type': 'input_text', 'text': 'Why?'}]}},
            {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'Why?'}},
            {'type': 'response_item', 'payload': {'type': 'function_call_output', 'output': 'private'}},
            {'type': 'event_msg', 'payload': {'type': 'agent_message', 'message': 'Because.'}},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant',
                                                 'content': [{'type': 'output_text', 'text': 'Because.'}]}},
        ]
        self.assertEqual(self.prompt(records), 'USER:\nWhy?\n\nASSISTANT:\nBecause.')

    def test_older_codex_exports_still_supply_the_dialogue(self):
        records = [{'type': 'user_message', 'message': 'Why?'}, {'type': 'agent_reasoning', 'text': 'private'},
                   {'type': 'agent_message', 'message': 'Because.'}]
        self.assertEqual(self.prompt(records), 'USER:\nWhy?\n\nASSISTANT:\nBecause.')

    def test_other_clients(self):
        turns = [('user', 'Why?'), ('assistant', 'Because.')]
        clients = {
            'Claude Code': [{'type': 'user', 'isMeta': True, 'message': {'content': 'private'}}] +
                           [{'type': role, 'message': {'content': text}} for role, text in turns],
            'Cursor': [{'role': 'user', 'message': {'content': '<timestamp>1</timestamp><user_query>Why?</user_query>'}},
                       {'role': 'assistant', 'message': {'content': 'Because.'}}],
            'OpenCode': [{'type': 'opencode.message', 'role': role, 'content': text} for role, text in turns],
            'Copilot': [{'type': role + '.message', 'data': {'content': text}} for role, text in turns],
            'Cline': [{'role': 'user', 'content': '<user_input>Why?</user_input>'},
                      {'role': 'assistant', 'content': 'Because.'}],
        }
        for name, records in clients.items():
            with self.subTest(name=name):
                self.assertEqual(self.prompt(records, cline=name == 'Cline'), 'USER:\nWhy?\n\nASSISTANT:\nBecause.')
