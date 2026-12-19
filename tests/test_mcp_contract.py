import json
import os
import tempfile
import unittest
from unittest.mock import patch

from imprint import read_api, server
from fastmcp import Client


class MCPToolProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_connected_clients_get_the_new_board_tool_list(self):
        import asyncio
        from imprint import board_device, config_schema

        changed = asyncio.Event()

        async def message(notification):
            if getattr(notification, "method", None) == "notifications/tools/list_changed":
                changed.set()

        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {"IMPRINT_DATA_DIR": data}), \
                patch("imprint.registry_files.apply_quietly"):
            async with Client(server.mcp, message_handler=message, mode="legacy") as client:
                before = {tool.name for tool in await client.list_tools()}
                self.assertTrue(board_device.TOOLS <= before)
                for setting, expected in [("false", before - board_device.TOOLS), ("true", before)]:
                    changed.clear()
                    config_schema.set_value("tasks.enabled", setting)
                    await asyncio.wait_for(changed.wait(), 6)
                    self.assertEqual({tool.name for tool in await client.list_tools()}, expected)
                    if setting == "false":
                        with self.assertRaisesRegex(Exception, "Unknown tool|not found"):
                            await client.call_tool("tasks", {"action": "list"})

    async def test_stdio_lists_core_by_default_full_by_setting_and_full_when_dispatched(self):
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from fastmcp.client.transports import StdioTransport
        from imprint import config_schema

        core = {'search', 'recall', 'get_memory', 'read_source', 'store', 'tasks', 'task_edit',
                'device_context', 'skills', 'skill_edit', 'artifacts', 'artifact_edit', 'remote_control'}
        async with Client(server.mcp) as client:
            full = {tool.name for tool in await client.list_tools()}
        # On Windows the last server process can still hold its databases for a
        # moment after the client closes it; what it leaves is the temp folder's.
        with TemporaryDirectory(ignore_cleanup_errors=True) as data:
            cwd = Path(data) / 'project'
            (cwd / '.imprint').mkdir(parents=True)
            (cwd / '.imprint' / 'workspace.json').write_text(json.dumps({'workspace': 'team'}), encoding="utf-8")
            # The project's own settings are not the server's: either line would keep it from answering here.
            (cwd / '.env').write_text('FASTMCP_TRANSPORT=http\nFASTMCP_LOG_LEVEL=trace\n', encoding='utf-8')
            data = str(Path(data) / 'data')
            # The default is core (ADR 0393 amended by T-y91xj); full is the
            # person's choice, and a Dispatched session stays full.
            for profile in ('default', 'full', 'dispatched'):
                with self.subTest(profile=profile):
                    env = {'IMPRINT_DATA_DIR': data, 'IMPRINT_MCP_TOOLS': '', 'IMPRINT_WORKSPACE': '',
                           'IMPRINT_DISPATCH_RUN': 'test-run' if profile == 'dispatched' else ''}
                    with patch.dict('os.environ', env):
                        with patch.dict('os.environ', {'IMPRINT_DISPATCH_RUN': ''}):
                            if profile == 'default':
                                config_schema.reset_value('mcp.tools')
                            else:
                                config_schema.set_value('mcp.tools', 'full' if profile == 'full' else 'core')
                    transport = StdioTransport(sys.executable, ['-m', 'imprint'],
                                               env={**env, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])},
                                               cwd=str(cwd))
                    async with Client(transport) as client:
                        tools = await client.list_tools()
                        shown = {tool.name for tool in tools}
                        self.assertEqual(shown, full if profile in ('full', 'dispatched') else core)
                        switch = await client.call_tool('remote_control', {'action': 'on'}, raise_on_error=False)
                        if profile == 'dispatched':
                            self.assertTrue(switch.is_error)
                            self.assertIn('Dispatched run', switch.content[0].text)
                        else:
                            self.assertEqual([part.text for part in switch.content], ['Remote control is on.'])
                        # The CLI writes in another process, while this server
                        # keeps the same stdio connection and tool profile.
                        with patch.dict(os.environ, {**env, 'IMPRINT_DISPATCH_RUN': ''}), \
                                patch('imprint.registry_files.apply_quietly'):
                            config_schema.set_value('tasks.enabled', 'false')
                            self.assertEqual({t.name for t in await client.list_tools()}, shown - {'tasks', 'task_edit'})
                            config_schema.set_value('tasks.enabled', 'true')
                            self.assertEqual({t.name for t in await client.list_tools()}, shown)
                        if profile == 'default':
                            self.assertIn('istaryo config set mcp.tools full', client.instructions)
                            for name in ('file_chunks', 'neighbors', 'graph_scope', 'use_workspace', 'ingest_content'):
                                self.assertNotIn(name, client.instructions)
                            recall = next(tool for tool in tools if tool.name == 'recall')
                            plan = recall.input_schema['properties']['plan']
                            self.assertEqual(plan.get('description'),
                                             'Optional concurrent evidence reads (tool + args); omit for a default search')
                            self.assertNotIn('title', plan)
                            response = await client.call_tool('device_context', {})
                            self.assertIn('istaryo workspace use', str(response.content))
                            self.assertNotIn('then call use_workspace', str(response.content))
                            hidden = await client.call_tool('status', {}, raise_on_error=False)
                            self.assertTrue(hidden.is_error)
                            self.assertIn('Unknown tool', str(hidden.content))

    def test_tool_profile_rejects_an_unknown_setting(self):
        from imprint import config_schema

        with tempfile.TemporaryDirectory() as data, \
                patch.dict(os.environ, {'IMPRINT_DATA_DIR': data, 'IMPRINT_DISPATCH_RUN': ''}), \
                self.assertRaisesRegex(ValueError, 'core, full'):
            config_schema.set_value('mcp.tools', 'unknown')


class MCPContractTests(unittest.TestCase):
    def test_store_is_durable_and_preserves_explicit_tags(self):
        with patch.object(server.vs, 'store', return_value='abc123') as persist, \
             patch('imprint.tagger.build_payload_tags', return_value={'domain': ['infra']}) as classify:
            response = server.store('We use native runners because installers need native validation.', type='decision', tags='release,infra')
            self.assertEqual(response, 'Stored [abc123]')
            self.assertEqual(persist.call_args.kwargs['tags']['domain'], ['infra', 'release'])
            self.assertFalse(classify.call_args.kwargs['llm'])

    def test_store_failure_is_not_reported_as_queued_success(self):
        with patch.object(server.vs, 'store', side_effect=RuntimeError('storage offline')), \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            with self.assertRaisesRegex(RuntimeError, 'storage offline'):
                server.store('A decision that must not disappear')

    def test_blank_type_uses_local_classifier_and_preferences_are_supported(self):
        with patch.object(server.vs, 'store', return_value='id') as persist, \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            server.store('We decided to use native runners because they exercise installers.')
            self.assertEqual(persist.call_args.kwargs['type'], 'decision')
            server.store('I prefer clear error messages.', type='preference')
            self.assertEqual(persist.call_args.kwargs['type'], 'preference')

    def test_store_keeps_a_title_and_evidence_in_the_note(self):
        with patch.object(server.vs, 'store', return_value='id') as persist, \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            self.assertEqual(server.store('CI pins actions by SHA because tags move.', type='decision',
                                          title='Audit-gate CI pins', evidence='.github/workflows/ci.yml'), 'Stored [id]')
            self.assertEqual(persist.call_args.kwargs['content'],
                             'Audit-gate CI pins\n\nCI pins actions by SHA because tags move.\n\nEvidence: .github/workflows/ci.yml')

    def test_store_over_mcp_accepts_title_and_evidence(self):
        import asyncio

        async def call():
            async with Client(server.mcp) as client:
                return await client.call_tool('store', {'content': 'A decision.', 'title': 'Headline', 'evidence': 'a.py'})
        with patch.object(server.vs, 'store', return_value='id'), \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            self.assertIn('Stored [id]', str(asyncio.run(call()).content))

    def test_arguments_a_tool_does_not_take_are_ignored_and_named_instead_of_failing_the_call(self):
        # Cursor's agent added `importance`; an older server also met `title` this way.
        import asyncio

        async def call(name, arguments):
            async with Client(server.mcp) as client:
                return await client.call_tool(name, arguments)
        with patch.object(server.vs, 'store', return_value='id') as persist, \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            result = asyncio.run(call('store', {'title': 'PAG Datadog cohort monitors PR #64', 'type': 'finding',
                                                'project': 'SwagProductAnalyticsGateway', 'importance': 70,
                                                'content': 'Separate draft PR #64 adds Datadog monitors.'}))
        text = str(result.content)
        self.assertIn('Stored [id]', text)
        self.assertIn('Ignored arguments store does not take: importance.', text)
        self.assertTrue(persist.call_args.kwargs['content'].startswith('PAG Datadog cohort monitors PR #64'))
        # Text an agent puts beside the memory stays in it; tags may come as a list.
        with patch.object(server.vs, 'store', return_value='id') as persist, \
             patch('imprint.tagger.build_payload_tags', return_value={}):
            result = asyncio.run(call('store', {'title': 'st stubs', 'type': 'decision', 'project': 'service-devtool',
                                                'content': 'SBP is a shopware-adapter Double.', 'evidence': 'shopware.go',
                                                'reason': 'Adaptation guidance for the PAG rebase', 'importance': 70,
                                                'tags': ['st', 'nps', 'local-dev']}))
        text = str(result.content)
        self.assertIn('Kept in the note as text, since store does not take them: reason.', text)
        self.assertIn('Ignored arguments store does not take: importance.', text)
        self.assertEqual(persist.call_args.kwargs['content'],
                         'st stubs\n\nSBP is a shopware-adapter Double.\n\nReason: Adaptation guidance for the PAG rebase'
                         '\n\nEvidence: shopware.go')
        self.assertEqual(sorted(persist.call_args.kwargs['tags']['domain']), ['local-dev', 'nps', 'st'])
        # A validation alias still counts as an argument the tool takes.
        self.assertEqual(server._accepted_arguments(asyncio.run(server.mcp.get_tool('get_memory'))),
                         {'memory_id', 'id', 'start', 'max_chars', 'workspace'})

    def test_a_server_running_older_code_than_installed_says_so_once(self):
        import asyncio

        async def call():
            async with Client(server.mcp) as client:
                return str((await client.call_tool('store', {'content': 'A decision.'})).content)
        notice = [middleware for middleware in server.mcp.middleware if isinstance(middleware, server._StaleNotice)][0]
        self.addCleanup(setattr, notice, 'told', False)
        with patch.object(server.vs, 'store', return_value='id'), patch('imprint.tagger.build_payload_tags', return_value={}):
            self.assertNotIn('was updated', asyncio.run(call()))
            with patch.object(server, '_code_stamp', return_value=(1, 1)):
                self.assertIn('Istaryo was updated after this server started', asyncio.run(call()))
                self.assertNotIn('was updated', asyncio.run(call()), 'said once')

    def test_invalid_search_does_not_initialize_models(self):
        with patch.object(server.vs, 'search') as search:
            self.assertIn('Error', server.search('   '))
            self.assertIn('Error', server.search('x' * 4001))
            search.assert_not_called()

    def test_store_rejects_blank_content(self):
        with patch.object(server.vs, 'store') as persist:
            self.assertIn('Error', server.store('   '))
            persist.assert_not_called()

    def test_url_ingest_receives_captured_workspace(self):
        with patch.object(server, '_validate_ws', return_value=('chosen', None)), \
             patch.object(server.vs, 'get_url_sources', return_value={}), \
             patch('imprint.cli_ingest_url.ingest_one', return_value=(1, 'stored')) as ingest:
            server.ingest_url('https://example.com/doc', workspace='chosen')
            self.assertEqual(ingest.call_args.kwargs['workspace'], 'chosen')

    def test_file_chunks_are_bounded_with_continuation(self):
        chunks = [{'chunk_index': i, 'content': str(i) * 7000} for i in range(3)]
        with patch.object(server.vs, 'get_chunks_by_source', return_value=chunks) as read:
            response = server.file_chunks('project/large.py')
            self.assertLess(len(response), 12500)
            self.assertIn('start=1', response)
            self.assertEqual(read.call_args.kwargs['end'], 19)


class MemoryArgumentContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_cursor_id_call_and_canonical_call_read_the_same_bounded_record(self):
        # Exercise MCP validation itself: direct Python calls bypass aliases.
        memory_id = 'b93a69214464b791'
        with patch.object(read_api, 'validate_workspace', return_value=('chosen', None)) as workspace, \
                patch.dict(server._session, {'notice': ''}), \
                patch.object(read_api, 'memory_row', side_effect=lambda *a, **kw: {
                    'id': memory_id, 'content': 'detail ' * 1500}) as read:
            async with Client(server.mcp) as client:
                tools = {tool.name: tool for tool in await client.list_tools()}
                tool = tools['get_memory']
                self.assertEqual(tool.input_schema['required'], ['memory_id'])
                self.assertNotIn('id', tool.input_schema['properties'])
                self.assertTrue(tool.annotations.read_only_hint)
                args = {'workspace': 'chosen', 'start': 100, 'max_chars': 200}
                canonical = await client.call_tool('get_memory', {'memory_id': memory_id, **args})
                cursor = await client.call_tool('get_memory', {'id': memory_id, **args})
                self.assertEqual(canonical.content, cursor.content)
                record = json.loads(cursor.content[0].text)
                self.assertEqual((record['id'], record['start'], len(record['content']), record['next_start']),
                                 (memory_id, 100, 200, 300))
                self.assertEqual(read.call_count, 2)
                read.assert_called_with(memory_id, workspace='chosen')
                workspace.assert_called_with('chosen')

    async def test_missing_and_ambiguous_identifiers_fail_before_reading(self):
        with patch.object(read_api, 'memory_row') as read, patch.dict(server._session, {'notice': ''}):
            async with Client(server.mcp) as client:
                for args in ({}, {'memory_id': 'one', 'id': 'two'}):
                    with self.subTest(args=args):
                        result = await client.call_tool('get_memory', args, raise_on_error=False)
                        self.assertTrue(result.is_error)
            read.assert_not_called()
