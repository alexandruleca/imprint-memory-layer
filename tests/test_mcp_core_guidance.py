"""Core MCP profile texts never instruct agents to call hidden tools."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import read_api, server


CORE = {'search', 'recall', 'get_memory', 'read_source', 'store', 'tasks', 'task_edit',
        'device_context', 'skills', 'skill_edit', 'artifacts', 'artifact_edit', 'remote_control'}
HIDDEN = ('file_chunks', 'neighbors', 'graph_scope', 'ingest_content', 'use_workspace',
          'list_sources', 'file_summary', 'kg_query', 'kg_edit', 'status', 'purge_sources')


class CoreGuidanceTests(unittest.TestCase):
    def test_shipped_skill_only_names_core_tools_as_calls(self):
        text = (Path(__file__).resolve().parents[1] / 'imprint/builtin_skills/imprint/SKILL.md').read_text(encoding="utf-8")
        for name in HIDDEN:
            # Mentions of the full list as a configuration contrast are fine;
            # tool-call forms are not.
            self.assertNotIn(f'`{name}`', text, name)
            self.assertNotIn(f'{name}(', text, name)
        for name in ('search', 'get_memory', 'read_source', 'store', 'recall', 'skills'):
            self.assertIn(f'`{name}', text)

    def test_unknown_workspace_reply_names_the_cli_not_use_workspace(self):
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'IMPRINT_DATA_DIR': data}):
            _, error = read_api.validate_workspace('missing-space')
        self.assertIn('istaryo workspace use', error)
        self.assertNotIn('use_workspace', error)

    def test_core_detail_full_followups_name_get_memory_and_read_source(self):
        rows = [{'id': 'abc', 'content': 'Retry with backoff.', 'similarity': 0.9, 'lexical_score': 0,
                 'project': 'demo', 'source': 'src/a.py', 'type': 'pattern', 'tags': {'topics': ['retry']},
                 'match_type': 'semantic', 'source_hash': 'a' * 64, 'recorded_at': 1.0,
                 'recorded_device': {'name': 'here', 'id': 'd1'}, 'path_context': {}}]
        text = read_api.search_response('retry', workspace='default', detail='full',
                                        read_rows=lambda *a, **k: rows, graph_followups=False,
                                        full_context=lambda ws: None)
        self.assertIn('get_memory(memory_id="abc")', text)
        self.assertIn('read_source(source="src/a.py", project="demo")', text)
        self.assertNotIn('graph_scope', text)
        self.assertNotIn('neighbors', text)

    def test_core_tool_set_matches_the_server(self):
        self.assertEqual(server._CORE_TOOLS, CORE)
