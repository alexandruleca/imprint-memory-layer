"""``istaryo rc``: list and set remote-control switches, and start a hosted session (ADR 0509)."""
import contextlib
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import uvicorn
from fastapi.testclient import TestClient

from dashboard_client import dashboard_client
from imprint import agent_activity as activity
from imprint import cli_rc, hosted_api, remote_control, tasks_tool, workspace_policy
from imprint.api import app
from imprint.hosted import sessions

ROUTE = '/api/agents/remote-control'


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class CliRcTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = str(self.root / 'project')
        Path(self.folder).mkdir()
        (self.root / 'workspace.json').write_text('{"active": "default", "known": ["default"]}', encoding='utf-8')
        for change in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.root), 'IMPRINT_WORKSPACE': 'default'}),
                       patch.object(activity, '_session_id', None), patch.object(activity, '_client', None)):
            change.start()
            self.addCleanup(change.stop)
        for key in ('IMPRINT_DISPATCH_RUN', 'CLAUDE_CODE_SESSION_ID', 'IMPRINT_CLIENT_SESSION',
                    'IMPRINT_HOSTED_SESSION', 'IMPRINT_REMOTE_SESSIONS', 'IMPRINT_REMOTE_DISPATCHED',
                    'IMPRINT_DASHBOARD_SECRET'):
            os.environ.pop(key, None)
        activity.close()
        self.addCleanup(activity.close)
        self.cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, self.cwd)

    def start_session(self, client='claude-code', folder=None):
        sid = activity.start_session(folder or self.folder, 'default')
        activity.name_client(client, '1')
        activity.set_board(tasks_tool.session())
        return sid

    def cli(self, *args, stdin='', code=0) -> tuple[str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(cli_rc.sys, 'stdin', io.StringIO(stdin)):
            self.assertEqual(cli_rc.main(list(args)), code, err.getvalue() or out.getvalue())
        return out.getvalue(), err.getvalue()

    def listed(self):
        client = dashboard_client(app)
        return client.get(ROUTE, params={'folder': self.folder}).json()['sessions']

    def test_lists_sessions_in_this_folder_with_switch_who_and_when(self):
        first = self.start_session()
        other = self.root / 'other'
        other.mkdir()
        self.start_session(folder=str(other))
        remote_control.set_for_person(self.folder, 'on')
        out, _ = self.cli()
        self.assertIn(first, out)
        self.assertIn('on', out)
        self.assertIn('person', out)
        [row] = self.listed()
        self.assertEqual(row['id'], first)
        self.assertTrue(row['on'])
        self.assertEqual(row['by'], 'person')
        self.assertGreater(row['at'], 0)

    def test_on_and_off_the_only_session_in_the_folder(self):
        sid = self.start_session()
        out, _ = self.cli('on')
        self.assertIn(sid, out)
        self.assertIn('on', out)
        [row] = self.listed()
        self.assertTrue(row['on'])
        self.assertEqual(row['by'], 'person')
        out, _ = self.cli('off')
        self.assertIn('off', out)
        [row] = self.listed()
        self.assertFalse(row['on'])
        self.assertIsNone(row['by'])

    def test_several_sessions_and_none_named_prints_them_and_changes_nothing(self):
        first = self.start_session()
        second = self.start_session('cursor')
        out, err = self.cli('on', code=1)
        self.assertIn(first, out + err)
        self.assertIn(second, out + err)
        switches = {row['id']: row['on'] for row in self.listed()}
        self.assertEqual(switches, {first: False, second: False})

    def test_unknown_prefix_prints_sessions_and_changes_nothing(self):
        sid = self.start_session()
        out, err = self.cli('on', 'missing', code=1)
        self.assertIn(sid, out + err)
        [row] = self.listed()
        self.assertFalse(row['on'])

    def test_unique_prefix_selects_one_session(self):
        first = self.start_session()
        second = self.start_session('cursor')
        self.cli('on', second[:8])
        switches = {row['id']: row['on'] for row in self.listed()}
        self.assertEqual(switches[second], True)
        self.assertEqual(switches[first], False)


class CliRcStartTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / 'data'
        self.folder = self.root / 'shop'
        self.data.mkdir()
        self.folder.mkdir()
        (self.data / 'workspace.json').write_text('{"active": "default", "known": ["default"]}', encoding='utf-8')
        self.secret = 'rc-test-secret'
        environ = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': 'default',
                                          'IMPRINT_DASHBOARD_SECRET': self.secret})
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        activity.close()
        self.addCleanup(activity.close)
        workspace_policy.map_project('shop', str(self.folder), 'default')
        self.addCleanup(lambda: sessions.stop_all('the test ended'))
        self.port = _free_port()
        self.secret_before = app.state.dashboard_secret
        app.state.dashboard_secret = self.secret
        self.addCleanup(setattr, app.state, 'dashboard_secret', self.secret_before)
        config = uvicorn.Config(app, host='127.0.0.1', port=self.port, log_level='error', proxy_headers=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not self.server.started:
            time.sleep(0.05)
        self.assertTrue(self.server.started, 'the test dashboard did not start')
        (self.data / 'imprint_ui.json').write_text(
            json.dumps({'pid': os.getpid(), 'port': self.port}), encoding='utf-8')
        self.cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, self.cwd)

    def _stop_server(self):
        self.server.should_exit = True
        self.thread.join(5)

    def cli(self, *args, stdin='Start here', code=0) -> tuple[str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(cli_rc.sys, 'stdin', io.StringIO(stdin)):
            self.assertEqual(cli_rc.main(list(args)), code, err.getvalue() or out.getvalue())
        return out.getvalue(), err.getvalue()

    def test_start_hosted_client_turns_the_switch_on(self):
        def launch(session):
            session.place = {'path': str(self.folder), 'cwd': str(self.folder)}
            session.proc = Mock(pid=os.getpid())
            session.state = 'ready'
            session._ledger(ended=False)

        with patch.dict(sessions._sessions, clear=True), patch.object(sessions, '_ensure_idle_watcher'), \
                patch.object(sessions.Session, 'launch', launch):
            out, _ = self.cli('start', 'cursor')
            self.assertIn('remote control on', out)
            client = dashboard_client(app)
            rows = client.get(ROUTE, params={'folder': str(self.folder)}).json()['sessions']
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]['on'])
            self.assertEqual(rows[0]['by'], 'person')
            hosted = client.get('/api/agents/hosted').json()['sessions']
            self.assertEqual(len(hosted), 1)
            self.assertEqual(hosted[0]['client'], 'cursor-hosted')
            sessions.stop_all('the test ended')

    def test_start_on_a_usual_install_leaves_new_session_for_the_person(self):
        # A usual install: the terminal does not hold the per-launch secret (ADR 0320),
        # so the dashboard shows New session filled in and the person starts it (ADR 0512).
        os.environ.pop('IMPRINT_DASHBOARD_SECRET')
        self.addCleanup(setattr, hosted_api, '_request', None)
        with patch.dict(sessions._sessions, clear=True), patch.object(sessions, '_ensure_idle_watcher'), \
                patch.object(sessions.Session, 'launch') as launch:
            out, _ = self.cli('start', 'grok', stdin='')
        self.assertIn('waiting on your dashboard', out)
        self.assertIn('press Start', out)
        launch.assert_not_called()
        client = dashboard_client(app)
        self.assertEqual(client.get('/api/agents/hosted').json()['sessions'], [])
        request = client.get('/api/agents/hosted/request').json()['request']
        self.assertEqual((request['client'], request['project'], request['remote_control']), ('grok', 'shop', True))
        self.assertNotIn('text', request)

    def test_a_start_request_starts_nothing_and_only_the_person_starts(self):
        self.addCleanup(setattr, hosted_api, '_request', None)
        plain = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        with patch.dict(sessions._sessions, clear=True), patch.object(sessions, '_ensure_idle_watcher'), \
                patch.object(sessions.Session, 'launch') as launch:
            asked = plain.post('/api/agents/hosted/request', json={'client': 'cursor', 'project': 'shop'})
            self.assertEqual(asked.status_code, 200, asked.text)
            self.assertTrue(asked.json()['request']['remote_control'])
            # Without the person's secret the start itself is refused, whatever was asked.
            refused = plain.post('/api/agents/hosted', json={'project': 'shop', 'text': 'go', 'client': 'cursor',
                                                             'remote_control': True})
            self.assertEqual(refused.status_code, 403)
            launch.assert_not_called()
        self.assertEqual(plain.get('/api/agents/hosted').json()['sessions'], [])
        # A request carries no first message, and names a client Istaryo hosts and a known project.
        for body in ({'client': 'cursor', 'project': 'shop', 'text': 'rm -rf ~'},
                     {'client': 'claude', 'project': 'shop'}, {'client': 'cursor', 'project': 'nowhere'},
                     {'client': 'cursor', 'project': 'shop', 'remote_control': 'yes'}):
            self.assertEqual(plain.post('/api/agents/hosted/request', json=body).status_code, 400, body)
        waiting = plain.get('/api/agents/hosted/request').json()['request']
        self.assertEqual(waiting['id'], asked.json()['request']['id'])
        # Another id leaves it; its own id ends it.
        plain.delete('/api/agents/hosted/request/other')
        self.assertIsNotNone(plain.get('/api/agents/hosted/request').json()['request'])
        plain.delete(f"/api/agents/hosted/request/{waiting['id']}")
        self.assertIsNone(plain.get('/api/agents/hosted/request').json()['request'])

    def test_a_start_request_waits_ten_minutes(self):
        self.addCleanup(setattr, hosted_api, '_request', None)
        plain = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        at = time.time()
        with patch.object(hosted_api.time, 'time', return_value=at):
            plain.post('/api/agents/hosted/request', json={'client': 'opencode', 'project': 'shop',
                                                           'remote_control': False})
        with patch.object(hosted_api.time, 'time', return_value=at + hosted_api.REQUEST_SECONDS - 1):
            self.assertFalse(plain.get('/api/agents/hosted/request').json()['request']['remote_control'])
        with patch.object(hosted_api.time, 'time', return_value=at + hosted_api.REQUEST_SECONDS):
            self.assertIsNone(plain.get('/api/agents/hosted/request').json()['request'])

    def test_start_refuses_claude_and_codex(self):
        for client in ('claude', 'codex'):
            _, err = self.cli('start', client, code=1)
            self.assertIn('Remote control 08', err)
        client = dashboard_client(app)
        self.assertEqual(client.get('/api/agents/hosted').json()['sessions'], [])
