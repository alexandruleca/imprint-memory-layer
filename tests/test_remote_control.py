"""One device-local switch per agent session (ADR 0509)."""

import asyncio
import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.types import Implementation

from dashboard_client import dashboard_client
from imprint import agent_activity as activity
from imprint import agents_live, client_session, config_schema, notices, remote_control, server, tasks_tool

ROUTE = '/api/agents/remote-control'


class RemoteControlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = str(Path(temp.name) / 'project')
        Path(self.folder).mkdir()
        for change in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': temp.name, 'IMPRINT_WORKSPACE': 'default'}),
                       patch.object(activity, '_session_id', None), patch.object(activity, '_client', None),
                       patch.object(client_session, 'client_key', return_value='4242')):
            change.start()
            self.addCleanup(change.stop)
        for key in ('IMPRINT_DISPATCH_RUN', 'CLAUDE_CODE_SESSION_ID', 'IMPRINT_CLIENT_SESSION',
                    'IMPRINT_HOSTED_SESSION', 'IMPRINT_REMOTE_SESSIONS', 'IMPRINT_REMOTE_DISPATCHED'):
            os.environ.pop(key, None)
        activity.close()
        self.addCleanup(activity.close)
        client_session.forget()
        self.addCleanup(client_session.forget)

    def start(self, client='claude-code', folder=None):
        sid = activity.start_session(folder or self.folder, 'default')
        activity.name_client(client, '1')
        activity.set_board(tasks_tool.session())
        return sid

    def hosted(self, sid='hosted1'):
        activity.upsert_hosted(sid, client='cursor-hosted', pid=os.getpid(), directory=self.folder,
                               workspace='default', model=None, started_at=time.time(), run_id=f'hosted-{sid}')
        return sid

    def switches(self):
        return {s['id']: s for s in remote_control.sessions(self.folder)}

    def test_mcp_identifies_the_call_in_each_client_and_returns_only_the_state(self):
        async def exercise(name):
            client_session.forget()
            os.environ['CLAUDE_CODE_SESSION_ID'] = 'claude-one' if name == 'claude-code' else ''
            client_session.announce()
            mine = self.start(name)
            conversation = 'claude-one' if name == 'claude-code' else f'{name}-one'
            meta = {'threadId': conversation} if name == 'codex' else (
                {client_session.OPENCODE_KEY: conversation} if name == 'opencode' else {})
            async with Client(server.mcp, client_info=Implementation(name=name, version='1')) as client:
                spec = next(t for t in await client.list_tools() if t.name == 'remote_control')
                self.assertEqual(set(spec.input_schema['properties']), {'action'})
                for action, expected in [('status', False), ('on', True), ('status', True), ('off', False), ('status', False)]:
                    if name in ('cursor', 'grok'):
                        (notices.folder() / f'client-4242.{conversation}').write_text('remote_control', encoding="utf-8")
                    result = await client.call_tool('remote_control', {'action': action}, meta=meta)
                    text = 'Remote control is on.' if expected else 'Remote control is off.'
                    self.assertEqual([part.text for part in result.content], [text])
                    self.assertEqual(result.structured_content, {'result': text})
                    switches = self.switches()
                    self.assertEqual(set(switches), {mine, other})
                    self.assertEqual(switches[mine]['on'], expected)
                    self.assertEqual(switches[mine]['by'], 'agent' if expected else None)
                    self.assertFalse(switches[other]['on'])
                    self.assertEqual(activity.get_session(mine)['board_session'], f'conversation:{conversation}')
                rejected = await client.call_tool('remote_control', {'action': 'on', 'id': other}, raise_on_error=False)
                self.assertTrue(rejected.is_error)
                self.assertFalse(any(s['on'] for s in self.switches().values()))
            activity.end_session()

        other = self.start()
        with patch.dict(server._session, notice='https://private.example'), \
                patch.object(tasks_tool, 'notices', return_value='https://private.example') as notice:
            for name in ('claude-code', 'codex', 'cursor', 'grok', 'opencode'):
                with self.subTest(name=name):
                    asyncio.run(exercise(name))
            notice.assert_not_called()
            self.assertEqual(server._session['notice'], 'https://private.example')

    def test_two_conversations_on_one_server_never_share_a_switch(self):
        owner = self.start('opencode')

        def ask(conversation, action):
            tasks_tool.call_begins('opencode', {client_session.OPENCODE_KEY: conversation}, 'remote_control')
            try:
                return server.remote_control(action)
            finally:
                client_session.ended()

        self.assertEqual(ask('ses_first', 'on'), 'Remote control is on.')
        self.assertEqual(ask('ses_second', 'status'), 'Remote control is off.')
        self.assertEqual(ask('ses_first', 'status'), 'Remote control is on.')
        cards = [{'id': owner, 'board_session': 'conversation:ses_second'},
                 {'id': f'{owner}~ses_first', 'board_session': 'conversation:ses_first'}]
        remote_control.attach(cards, {})
        second, first = (card['remote_control'] for card in cards)
        self.assertNotEqual(first['id'], second['id'])
        self.assertTrue(first['on'])
        self.assertFalse(second['on'])
        remote_control.set_for_person(self.folder, 'on', second['id'])
        ask('ses_first', 'off')
        self.assertEqual(ask('ses_second', 'status'), 'Remote control is on.')
        self.assertEqual(self.switches()[second['id']]['by'], 'person')
        # A session no longer served by this process has no switch to resume.
        with patch.object(client_session, 'KEEP_SECONDS', -1):
            self.assertEqual(client_session.served(), ['ses_second'])
        self.assertNotIn(first['id'], self.switches())
        activity.end_session()
        self.assertFalse(self.switches())

    def test_opencode_must_name_the_caller_instead_of_changing_the_previous_one(self):
        async def exercise():
            async with Client(server.mcp, client_info=Implementation(name='opencode', version='1')) as client:
                await client.call_tool('remote_control', {'action': 'on'}, meta={client_session.OPENCODE_KEY: 'ses_first'})
                missing = await client.call_tool('remote_control', {'action': 'off'}, raise_on_error=False)
                self.assertTrue(missing.is_error)

        sid = self.start('opencode')
        asyncio.run(exercise())
        self.assertTrue(self.switches()[sid]['on'])

    def test_live_tracks_opencode_before_the_first_call_and_expires_a_quiet_conversation(self):
        from imprint import live_stores
        self.addCleanup(live_stores.forget)
        self.start('opencode')
        now = time.time() + 10
        source = Mock(asked=time.monotonic(), refresh=Mock(return_value=None),
                      path_of=Mock(return_value=str(Path(self.folder) / 'export')))
        source.sessions = [{'directory': self.folder, 'id': name, 'created': int((now - i) * 1000)}
                           for i, name in enumerate(('ses_first', 'ses_second'))]
        with patch.object(live_stores, '_place', return_value=Path(self.folder)), \
                patch.object(live_stores, '_sources', return_value=[source]):
            agents = agents_live.live(now, tokens=False)['agents']
            self.assertEqual(len(agents), 2)
            self.assertEqual(len({a['remote_control']['id'] for a in agents}), 2)
            extra = next(a['remote_control'] for a in agents if '~' in a['id'])
            remote_control.set_for_person(self.folder, 'on', extra['id'])
            client_session.begin('opencode', {client_session.OPENCODE_KEY: 'ses_second'}, 'remote_control')
            self.assertEqual(server.remote_control('status'), 'Remote control is on.')
            # Only the first conversation is still active.
            source.sessions[0]['busy'] = int(now * 1000)
            [remaining] = agents_live.live(now + live_stores.QUIET + 1, tokens=False)['agents']
            self.assertFalse(remaining['remote_control']['on'])
            self.assertNotIn(extra['id'], self.switches())

    def test_grok_new_keeps_one_switch_for_the_window(self):
        from imprint import cli_rc
        sid = self.start('grok')
        with activity.connection() as conn, conn:
            remote_control.identify(conn, sid, 'grok-first')
        turned = remote_control.set_for_person(self.folder, 'on')
        # /new: Live sees the same card go on with a second conversation,
        # before that conversation's first tool call (ADR 0478).
        agents = [{'id': sid, 'board_session': 'conversation:grok-second'}]
        remote_control.attach(agents, {sid: 'grok-second'})
        shown = agents[0]['remote_control']
        self.assertEqual(shown, {'id': turned['id'], 'on': True, 'by': 'person', 'at': turned['at']})
        [row] = remote_control.sessions(self.folder)
        self.assertEqual((row['id'], row['on']), (turned['id'], True))
        # The window's own calls in the new conversation find the same switch,
        # and the first conversation going quiet does not end it.
        with activity.connection() as conn, conn:
            remote_control.identify(conn, sid, 'grok-second')
        activity.end_conversation('grok-first')
        self.assertEqual(list(self.switches()), [turned['id']])
        # `istaryo rc off` with no id picks the window's one switch.
        out = io.StringIO()
        with patch.object(cli_rc.os, 'getcwd', return_value=self.folder), contextlib.redirect_stdout(out):
            self.assertEqual(cli_rc.main(['off']), 0)
        self.assertIn(' off', out.getvalue())
        self.assertFalse(self.switches()[turned['id']]['on'])

    def test_defaults_apply_only_at_start_and_dispatched_has_its_own_opt_in(self):
        from imprint.config_help import HELP
        for key in ('remote.sessions', 'remote.dispatched'):
            self.assertEqual(config_schema.resolve(key), ('off', 'default'))
            self.assertTrue(HELP[key]['example'])
            with self.assertRaises(ValueError):
                config_schema.set_value(key, 'yes')
        for mode in ('off', 'hosted', 'all'):
            config_schema.set_value('remote.sessions', mode)
            terminal, hosted = self.start(), self.hosted(mode)
            for dispatched in ('off', 'on'):
                config_schema.set_value('remote.dispatched', dispatched)
                with patch.dict(os.environ, IMPRINT_DISPATCH_RUN='run'):
                    run = self.start()
                    for action in ('status', 'on', 'off'):
                        with self.assertRaisesRegex(ToolError, 'Dispatched run'):
                            server.remote_control(action)
                rows = self.switches()
                for sid, on in [(terminal, mode == 'all'), (hosted, mode != 'off'), (run, dispatched == 'on')]:
                    self.assertEqual(rows[sid]['on'], on)
                    self.assertEqual(rows[sid]['by'], 'setting' if on else None)
                    self.assertEqual(rows[sid]['at'] is not None, on)
            remote_control.set_for_person(self.folder, 'off', hosted)
            self.hosted(mode)
            self.assertFalse(self.switches()[hosted]['on'])
        self.assertFalse(self.switches()['off']['on'])

    def test_hosted_bridge_uses_the_host_and_reopen_starts_fresh(self):
        sid = self.hosted()
        with patch.dict(os.environ, IMPRINT_HOSTED_SESSION=f'hosted-{sid}'):
            self.start('cursor')
            server.remote_control('on')
            self.assertEqual(list(self.switches()), [sid])
            self.assertEqual(self.switches()[sid]['by'], 'agent')
            card = {'id': sid, 'hosted': True, 'board_session': 'conversation:bridge'}
            remote_control.attach([card], {})
            self.assertEqual(card['remote_control']['by'], 'agent')
            activity.end_session()
        self.assertTrue(self.switches()[sid]['on'])
        activity.end_hosted(sid)
        self.assertFalse(self.switches())
        self.hosted()
        self.assertFalse(self.switches()[sid]['on'])

    def test_a_late_call_from_an_old_bridge_cannot_reach_a_reopened_session(self):
        sid = self.hosted()
        with patch.dict(os.environ, IMPRINT_HOSTED_SESSION=f'hosted-{sid}'):
            self.start('cursor')
            activity.end_hosted(sid)
            self.hosted()
            activity.record_call('search', time.time(), 1, ok=True)
            with self.assertRaises(ToolError):
                server.remote_control('on')
            self.assertFalse(self.switches()[sid]['on'])

    def test_explicit_hosted_start_is_on_from_the_first_record_only(self):
        from imprint.api import app
        from imprint.hosted import sessions

        def launch(session):
            session.place = {'path': self.folder, 'cwd': self.folder}
            session.proc = Mock(pid=os.getpid())
            session.state = 'ready'
            session._ledger(ended=False)

        with patch.dict(sessions._sessions, clear=True), patch.object(sessions, '_ensure_idle_watcher'), \
                patch.object(sessions.Session, 'launch', launch):
            client = dashboard_client(app)
            body = {'project': 'example', 'text': 'Start here', 'remote_control': True}
            response = client.post('/api/agents/hosted', json=body)
            self.assertEqual(response.status_code, 200, response.text)
            sid = response.json()['session']['id']
            [card] = agents_live.live(tokens=False)['agents']
            self.assertEqual(card['remote_control']['by'], 'person')
            self.assertEqual(card['remote_control']['id'], sid)
            remote_control.set_for_person(self.folder, 'off', sid)
            sessions.get(sid)._ledger(ended=False)
            self.assertFalse(self.switches()[sid]['on'])

    def test_upgrading_leaves_existing_sessions_off_and_preserves_history(self):
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'same-conversation'
        old = self.start()
        activity.end_session()
        sid = self.start()
        # A pre-switch activity database, with one active row and one in History.
        with activity.connection() as conn:
            conn.executescript('DROP TRIGGER end_remote_control; DROP TABLE agent_remote_control;')
        activity.close()
        config_schema.set_value('remote.sessions', 'all')
        self.assertEqual(list(self.switches()), [sid])
        self.assertEqual(server.remote_control('status'), 'Remote control is off.')
        self.assertIsNotNone(activity.get_session(old)['ended_at'])
        new = self.start()
        self.assertTrue(self.switches()[new]['on'])

    def test_end_process_death_and_retention_remove_switches(self):
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'resumed'
        for how in ('ended', 'dead', 'pruned'):
            old = self.start()
            self.assertFalse(self.switches()[old]['on'])
            server.remote_control('on')
            if how == 'ended':
                activity.end_session()
                with self.assertRaises(ToolError):
                    server.remote_control('status')
            elif how == 'dead':
                activity._write('UPDATE agent_sessions SET pid = -1 WHERE id = ?', (old,))
                self.assertNotIn(old, self.switches())
                activity.connected_sessions()
            else:
                activity._write('UPDATE agent_sessions SET last_seen = 0 WHERE id = ?', (old,))
                self.start()
            with activity.connection() as conn:
                self.assertIsNone(conn.execute('SELECT 1 FROM agent_remote_control WHERE session_id = ?', (old,)).fetchone())
            with self.assertRaises(remote_control.SelectionError):
                remote_control.set_for_person(self.folder, 'on', old)

    def test_switch_is_local_even_when_the_session_is_shared(self):
        from imprint import live_link, sync_delta, sync_ws, vectorstore
        sid = self.start()
        with patch.object(vectorstore, '_scroll_all', return_value=[]), \
                patch.object(vectorstore, '_ensure_collection', return_value=(Mock(), 'empty')) as collection:
            collection.return_value[0].get_collection.return_value.points_count = 0
            before = sync_delta.manifest('default'), sync_ws.stream_export_lines('default')
            server.remote_control('on')
            after = sync_delta.manifest('default'), sync_ws.stream_export_lines('default')
        self.assertEqual(before, after)
        self.assertNotIn(sid, json.dumps(after))
        report = agents_live.live(tokens=False)
        [agent] = report['agents']
        self.assertEqual(agent['remote_control']['by'], 'agent')
        shared = live_link.shared(report, frozenset({'default'}))
        self.assertEqual(shared['agents'][0]['id'], sid)
        self.assertNotIn('remote_control', shared['agents'][0])
        self.assertTrue(agent['remote_control']['on'])

    def test_folder_api_auth_selection_and_live(self):
        from imprint.api import app
        client = dashboard_client(app)
        first = self.start()
        self.start(folder=str(Path(self.folder) / 'other'))
        body = {'folder': self.folder, 'action': 'on'}
        denied = client.post(ROUTE, json=body, headers={'X-Imprint-Dashboard': 'wrong'})
        self.assertEqual(denied.status_code, 403)
        [row] = client.get(ROUTE, params={'folder': self.folder}, headers={'X-Imprint-Dashboard': ''}).json()['sessions']
        self.assertEqual(row['id'], first)
        self.assertFalse(row['on'])
        changed = client.post(ROUTE, json=body).json()['session']
        self.assertEqual(changed['by'], 'person')
        self.assertGreater(changed['at'], 0)
        self.assertEqual(client.post(ROUTE, json=body).json()['session'], changed)
        second = self.start('cursor')
        refused = client.post(ROUTE, json=body)
        self.assertEqual(refused.status_code, 409)
        self.assertEqual({s['id'] for s in refused.json()['sessions']}, {first, second})
        self.assertFalse(self.switches()[second]['on'])
        self.assertEqual(client.post(ROUTE, json={**body, 'id': 'missing'}).status_code, 409)
        self.assertEqual(client.post(ROUTE, json={**body, 'action': 'status'}).status_code, 400)
        self.assertEqual(client.post(ROUTE, json={**body, 'id': '', 'action': 'off'}).status_code, 400)
        self.assertEqual(client.post(ROUTE, json={**body, 'id': second[:12]}).json()['session']['id'], second)
        off = client.post(ROUTE, json={**body, 'action': 'off', 'id': first}).json()['session']
        self.assertEqual((off['on'], off['by'], off['at']), (False, None, None))
        report = client.get('/api/agents/live').json()
        switches = {a['id']: a['remote_control'] for a in report['agents']}
        self.assertFalse(switches[first]['on'])
        self.assertEqual(switches[second]['by'], 'person')

    def test_ambiguous_prefix_and_exact_id(self):
        self.hosted('abc')
        self.hosted('abcd')
        with self.assertRaises(remote_control.SelectionError) as caught:
            remote_control.set_for_person(self.folder, 'on', 'ab')
        self.assertEqual(len(caught.exception.sessions), 2)
        self.assertEqual(remote_control.set_for_person(self.folder, 'on', 'abc')['id'], 'abc')
        self.assertFalse(self.switches()['abcd']['on'])

    def test_connects_skill_apply_installs_the_builtin_for_each_client(self):
        from imprint import cli_skills, registry, registry_files
        clients = [{'name': name, 'connected': True, 'skills': [str(Path(self.folder) / name)]}
                   for name in ('claude-code', 'codex', 'cursor', 'grok', 'opencode', 'copilot')]
        with patch.object(registry_files, '_clients', return_value=clients), patch.object(cli_skills, '_utf8_output'):
            for _ in range(2):
                self.assertEqual(cli_skills.main(['apply', '--quiet', '--if-needed']), 0)
        self.assertEqual(registry.find('istaryo-rc')['origin'], 'builtin')
        for client in clients:
            skill = Path(client['skills'][0]) / 'istaryo-rc' / 'SKILL.md'
            text = skill.read_text(encoding="utf-8")
            for action in ('on', 'off', 'status'):
                self.assertIn(f'remote_control(action="{action}")', text)
