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

from dashboard_client import dashboard_client
from imprint import agent_activity as activity
from imprint import cli_rc, remote_control, remote_controllers, remote_crypto, tasks_tool, workspace_policy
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

    def test_start_without_the_dashboard_secret_says_where_to_start_one(self):
        # A normal install: the terminal does not hold the per-launch secret (ADR 0320).
        os.environ.pop('IMPRINT_DASHBOARD_SECRET')
        with patch.dict(sessions._sessions, clear=True), patch.object(sessions, '_ensure_idle_watcher'), \
                patch.object(sessions.Session, 'launch') as launch:
            _, err = self.cli('start', 'cursor', code=1)
        self.assertIn('New session on Live', err)
        launch.assert_not_called()
        self.assertEqual(dashboard_client(app).get('/api/agents/hosted').json()['sessions'], [])

    def test_start_refuses_claude_and_codex(self):
        for client in ('claude', 'codex'):
            _, err = self.cli('start', client, code=1)
            self.assertIn('Remote control 08', err)
        client = dashboard_client(app)
        self.assertEqual(client.get('/api/agents/hosted').json()['sessions'], [])


class CliRcControllersTests(unittest.TestCase):
    """``istaryo rc pair``, ``controllers`` and ``revoke`` (ADR 0510)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = {key: value for key, value in os.environ.items() if key != 'IMPRINT_DISPATCH_RUN'}
        self.enterContext(patch.dict(os.environ, {**env, 'IMPRINT_DATA_DIR': temp.name, 'IMPRINT_WORKSPACE': 'default'},
                                     clear=True))
        self.enterContext(patch.object(remote_controllers, 'viewer_origin', return_value='https://viewer.example'))
        self.enterContext(patch.object(remote_controllers, 'default_relay', return_value='wss://relay.example'))
        self.enterContext(patch.object(cli_rc, '_ui_state', return_value={'pid': 1, 'port': 8420}))
        self.enterContext(patch.object(cli_rc, '_interactive', return_value=True))
        self.browser = remote_crypto.public_raw(remote_crypto.new_private())

    def cli(self, *args, stdin='', code=0) -> tuple[str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(cli_rc.sys, 'stdin', io.StringIO(stdin)):
            self.assertEqual(cli_rc.main(list(args)), code, err.getvalue() or out.getvalue())
        return out.getvalue(), err.getvalue()

    def scanned(self, code='ABC123', name='Pixel 9'):
        """A browser scans the QR as soon as it is shown."""
        start = remote_controllers.start_pairing

        def started(*args, **kwargs):
            pairing = start(*args, **kwargs)
            self.pairing = pairing
            remote_controllers.arrive(pairing['id'], self.browser, code, name)
            return pairing
        return patch.object(remote_controllers, 'start_pairing', side_effect=started)

    def test_pair_shows_the_qr_and_takes_the_code_the_browser_shows(self):
        with self.scanned():
            out, err = self.cli('pair', stdin='ABC124\n\nabc123\n')
        self.assertIn('\u2580', out)  # the QR code, drawn with half blocks
        self.assertIn(self.pairing['url'], out)
        self.assertIn('wss://relay.example', out)
        self.assertIn('not the code', err)
        [controller] = remote_controllers.controllers()
        self.assertEqual((controller['name'], controller['permissions'], controller['workspaces']),
                         ('Pixel 9', ['see', 'write', 'approve', 'stop'], ['default']))
        self.assertIn(f"Paired {controller['id']}, Pixel 9", out)
        self.assertEqual(remote_controllers.pairing_state(self.pairing['id'])['state'], 'paired')
        self.assertEqual(remote_controllers.pairing_state(self.pairing['id'])['relay'], 'wss://relay.example')

    def test_pair_through_a_named_relay(self):
        with self.scanned():
            self.cli('pair', '--relay', 'wss://other.example', stdin='ABC123\nLaptop\n')
        [controller] = remote_controllers.controllers()
        self.assertEqual((controller['name'], controller['relay']), ('Laptop', 'wss://other.example'))

    def test_a_code_wrong_three_times_cancels_the_pairing(self):
        with self.scanned():
            _, err = self.cli('pair', stdin='AAAAAA\nPhone\nBBBBBB\nCCCCCC\n', code=1)
        self.assertIn('not the code', err)
        self.assertEqual(remote_controllers.controllers(), [])
        self.assertEqual(remote_controllers.pairing_state(self.pairing['id'])['state'], 'cancelled')

    def test_pair_is_the_persons_at_a_terminal_with_the_dashboard_running(self):
        with patch.object(cli_rc, '_interactive', return_value=False):
            self.assertIn('run it in a terminal', self.cli('pair', code=1)[1])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            self.assertIn('Dispatched', self.cli('pair', code=1)[1])
            self.assertIn('Dispatched', self.cli('revoke', 'c-abc234', code=1)[1])
        with patch.object(cli_rc, '_ui_state', side_effect=LookupError('The dashboard is not running')):
            self.assertIn('dashboard is not running', self.cli('pair', code=1)[1])
        self.assertFalse(remote_controllers.path().exists())
        self.assertIn('Usage', self.cli('pair', 'wss://relay.example', code=1)[1])

    def test_controllers_lists_them_and_revoke_ends_one(self):
        self.assertIn('No controllers', self.cli('controllers')[0])
        self.assertFalse(remote_controllers.path().exists())
        self.assertIn('No such controller', self.cli('revoke', 'c-abc234', code=1)[1])
        with self.scanned():
            self.cli('pair', stdin='ABC123\nPhone\n')
        [controller] = remote_controllers.controllers()
        listed = self.cli('controllers')[0]
        self.assertIn(f"{controller['id']}  Phone  active  see,write,approve,stop  default  no passkey", listed)
        self.assertIn('revoked', self.cli('revoke', controller['id'])[0])
        self.assertIsNone(remote_controllers.secret(controller['id']))
        self.assertIn(f"{controller['id']}  Phone  revoked", self.cli('controllers')[0])
