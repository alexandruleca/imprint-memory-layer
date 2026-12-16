"""A Task's platform (ADR 0438): the one field a Task's work needs, matched
against where an agent's session runs by ``next``, and the platform each
device publishes on the Board."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, cli_tasks, config, platform_profile, tasks, tasks_tool
from imprint.tasks import platforms, state, validation

import test_tasks_tool

WINDOWS = {'device': 'Northrend', 'os': 'windows', 'os_version': '11 (10.0.26100)', 'arch': 'x64',
           'apple_silicon': False, 'wsl_distribution': '', 'session_os': 'windows', 'accelerator': ''}
WSL = {**WINDOWS, 'wsl_distribution': 'Ubuntu', 'session_os': 'linux'}
LINUX = {'device': 'bedrock', 'os': 'linux', 'os_version': 'Ubuntu 24.04.1 LTS', 'arch': 'x64',
         'apple_silicon': False, 'wsl_distribution': '', 'session_os': 'linux', 'accelerator': ''}
MAC = {'device': 'Dalaran', 'os': 'macos', 'os_version': '15.2', 'arch': 'arm64', 'apple_silicon': True,
       'wsl_distribution': '', 'session_os': 'macos', 'accelerator': 'MLX GPU (Apple Silicon)'}
INTEL_MAC = {**MAC, 'arch': 'x64', 'apple_silicon': False}


def on(facts: dict):
    """This device and session as ``facts`` say."""
    return patch.object(platform_profile, 'current', return_value=dict(facts))


class BoardCase(unittest.TestCase):
    """A data directory of its own, one device, and two workspaces."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(agent_activity.close)  # Windows removes no file that is open
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)  # patch.dict puts it back
        config.register_workspace('work')

    def publish(self, device: str, record: dict, workspace: str = 'default') -> dict:
        """A paired device's platform, as sync brings it."""
        return tasks.sync_import([{'type': 'setting', 'key': f'platform:{device}', 'value': json.dumps(record),
                                   'updated_at': 1.0}], workspace=workspace)


class ValueTests(unittest.TestCase):
    def test_every_os_alone_or_with_an_architecture_is_accepted_and_stored_in_lower_case(self):
        self.assertEqual(tasks.PLATFORMS, ('windows', 'linux', 'macos', 'windows-x64', 'windows-arm64', 'linux-x64',
                                           'linux-arm64', 'macos-x64', 'macos-arm64'))
        for value in tasks.PLATFORMS:
            with self.subTest(value):
                self.assertEqual(validation._platform(value), value)
                self.assertEqual(validation._platform(f'  {value.upper()} '), value)

    def test_apple_silicon_and_architecture_aliases_are_stored_normalized(self):
        for given, stored in (('apple-silicon', 'macos-arm64'), ('Apple-Silicon', 'macos-arm64'),
                              ('linux-x86_64', 'linux-x64'), ('windows-AMD64', 'windows-x64'),
                              ('linux-aarch64', 'linux-arm64'), ('macos-arm64', 'macos-arm64')):
            with self.subTest(given):
                self.assertEqual(validation._platform(given), stored)

    def test_none_or_empty_is_any_platform(self):
        for value in (None, '', '   '):
            with self.subTest(value):
                self.assertIsNone(validation._platform(value))

    def test_anything_else_is_refused_with_the_accepted_values(self):
        for value in ('mac', 'darwin', 'osx', 'win', 'linux-', 'linux-arm', 'windows-x86', 'macos-arm64-pro',
                      'freebsd', 'linux,macos', 'gpu', 3, ['linux'], True):
            with self.subTest(value), self.assertRaises(ValueError) as refused:
                validation._platform(value)
            self.assertIn('windows, linux, macos, windows-x64', str(refused.exception))
            self.assertIn('apple-silicon', str(refused.exception))

    def test_an_os_matches_every_architecture_of_it_and_an_architecture_only_its_own(self):
        cases = [('windows', ('windows', 'x64'), True), ('windows', ('windows', 'arm64'), True),
                 ('windows-arm64', ('windows', 'arm64'), True), ('windows-arm64', ('windows', 'x64'), False),
                 ('windows', ('linux', 'x64'), False), ('linux-x64', ('linux', 'x64'), True),
                 ('macos-arm64', ('macos', 'x64'), False), (None, ('macos', 'x64'), True), ('', ('linux', 'arm64'), True),
                 ('linux-riscv64', ('linux', 'riscv64'), False), ('linux', None, False)]
        for need, where, expected in cases:
            with self.subTest(need=need, where=where):
                self.assertIs(tasks.platform_matches(need, where), expected)

    def test_the_board_names_apple_silicon(self):
        self.assertEqual(tasks.platform_label('macos-arm64'), 'macos-arm64 (Apple Silicon)')
        self.assertEqual(tasks.platform_label('macos'), 'macos')
        self.assertEqual(tasks.platform_label('linux\nUser: yes'), 'linux User: yes')


class FieldTests(BoardCase):
    def test_a_task_is_created_with_its_platform_and_without_one_records_none(self):
        made = tasks.create('Build the Mac app', project='shop', platform='Apple-Silicon')
        self.assertEqual(made['platform'], 'macos-arm64')
        self.assertEqual(tasks.get(made['id'])['platform'], 'macos-arm64')
        self.assertEqual(tasks.history(made['id'])[0]['data']['platform'], 'macos-arm64')
        plain = tasks.create('Fix the total', project='shop')
        self.assertIsNone(plain['platform'])
        # A Task's events stay as earlier releases wrote them.
        self.assertNotIn('platform', tasks.history(plain['id'])[0]['data'])

    def test_a_refused_platform_makes_no_task(self):
        with self.assertRaisesRegex(ValueError, 'platform must be one of'):
            tasks.create('Build the Mac app', project='shop', platform='mac')
        self.assertEqual(tasks.listing(), [])

    def test_an_edit_sets_changes_and_clears_it(self):
        made = tasks.create('Fix the installer', project='shop')['id']
        self.assertEqual(tasks.edit(made, platform='windows')['platform'], 'windows')
        self.assertEqual(tasks.edit(made, platform='windows-arm64')['platform'], 'windows-arm64')
        self.assertIsNone(tasks.edit(made, platform='')['platform'])
        tasks.edit(made, platform='linux')
        self.assertIsNone(tasks.edit(made, platform=None)['platform'])
        with self.assertRaisesRegex(ValueError, 'platform must be one of'):
            tasks.edit(made, platform='beos')
        self.assertIsNone(tasks.get(made)['platform'])

    def test_a_projection_an_earlier_release_stored_reads_as_any_platform(self):
        made = tasks.create('Fix the total', project='shop')['id']
        from imprint.tasks.store import _writing
        with _writing(None) as conn:
            conn.execute("UPDATE tasks SET state = json_remove(state, '$.platform')")
        self.assertIsNone(tasks.get(made)['platform'])
        self.assertIsNone(tasks.listing()[0]['platform'])

    def test_a_store_an_earlier_release_folded_is_projected_again_once_on_upgrade(self):
        # An earlier release keeps a peer's events whole but folds 'platform'
        # away; this release's first open projects such Tasks again.
        mac = tasks.create('Build the Mac app', project='shop', status='ready', acceptance=['ok'],
                           platform='macos-arm64')['id']
        from imprint.tasks import store
        with store._writing(None) as conn:
            conn.execute("UPDATE tasks SET state = json_remove(state, '$.platform')")
            conn.execute('PRAGMA user_version = 0')
        self.assertEqual(tasks.get(mac)['platform'], 'macos-arm64')
        self.assertIsNone(tasks.next_task(project='shop', platform=('linux', 'x64')))
        with store._reading(None) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.FOLD_VERSION)
            # Once: a projection that loses the field later is not folded again.
            conn.execute("UPDATE tasks SET state = json_remove(state, '$.platform')")
        with patch.object(store, '_project', wraps=store._project) as project:
            self.assertIsNone(tasks.get(mac)['platform'])
        project.assert_not_called()

    def test_keys_a_release_does_not_know_are_left_out_as_earlier_releases_leave_out_platform(self):
        # state.py reads a created event's known keys alone and applies an edit's known fields alone,
        # so an earlier release folds 'platform' away as this one folds a newer release's 'gpu'.
        created = {'kind': 'created', 'task': 'u1', 'id': 'e1', 'hlc': '1', 'recorded_at': 1.0, 'actor': 'user',
                   'session': None, 'agent': None, 'client': None, 'device': 'device-b',
                   'data': {'id': 'T-aaaaa', 'title': 'T', 'project': 'shop', 'gpu': 'cuda'}}
        edited = {**created, 'kind': 'edited', 'id': 'e2', 'hlc': '2', 'recorded_at': 2.0,
                  'data': {'gpu': 'cuda', 'title': 'Renamed'}}
        folded = state._fold([created, edited])
        self.assertNotIn('gpu', folded)
        self.assertEqual(folded['title'], 'Renamed')
        self.assertIn('platform', state._EDITABLE)

    def test_the_get_view_and_board_lines_show_it_only_when_set(self):
        mac = tasks.create('Build the Mac app', project='shop', platform='macos-arm64')
        plain = tasks.create('Fix the total', project='shop')
        self.assertIn('Platform: macos-arm64 (Apple Silicon)', tasks_tool.detail(mac))
        self.assertNotIn('Platform:', tasks_tool.detail(plain))
        self.assertIn('[platform: macos-arm64 (Apple Silicon)]', tasks_tool.line(mac))
        self.assertNotIn('platform', tasks_tool.line(plain))
        self.assertIn('[platform: macos-arm64 (Apple Silicon)]',
                      tasks_tool.read('list', project='shop'))
        self.assertIn('[platform: macos-arm64 (Apple Silicon)]', tasks_tool.read('board'))


class NextTests(BoardCase):
    def setUp(self):
        super().setUp()
        self.mac = tasks.create('Build the Mac app', project='shop', status='ready', acceptance=['ok'],
                                platform='macos-arm64', priority='P0')['id']

    def offered(self, facts: dict) -> str | None:
        with on(facts):
            found = tasks.next_task(project='shop', platform=platform_profile.task_platform())
        return found and found['id']

    def test_a_macos_arm64_task_is_offered_on_apple_silicon_alone(self):
        for facts in (WINDOWS, WSL, LINUX, INTEL_MAC):
            with self.subTest(facts['session_os'] + facts['arch'] + facts['wsl_distribution']):
                self.assertIsNone(self.offered(facts))
        self.assertEqual(self.offered(MAC), self.mac)

    def test_a_linux_task_is_offered_to_a_wsl_session_and_a_windows_one_only_natively(self):
        linux = tasks.create('Fix the systemd unit', project='shop', status='ready', acceptance=['ok'],
                             platform='linux')['id']
        self.assertEqual(self.offered(WSL), linux)
        self.assertEqual(self.offered(LINUX), linux)
        self.assertIsNone(self.offered(WINDOWS))
        tasks.edit(linux, platform='windows')
        self.assertEqual(self.offered(WINDOWS), linux)
        self.assertIsNone(self.offered(WSL))

    def test_a_task_without_a_platform_is_offered_everywhere(self):
        plain = tasks.create('Fix the total', project='shop', status='ready', acceptance=['ok'])['id']
        for facts in (WINDOWS, WSL, LINUX, INTEL_MAC):
            with self.subTest(facts['device']):
                self.assertEqual(self.offered(facts), plain)
        self.assertEqual(self.offered(MAC), self.mac)  # P0 first
        self.assertEqual([s['id'] for s in tasks.takeable(projects={'shop'})], [self.mac, plain])  # no platform: no filter

    def test_the_next_action_asks_the_sessions_platform(self):
        with on(WSL):
            text = tasks_tool.read('next', session_project='shop', client='claude-code')
        self.assertIn('Nothing on the Board for you', text)
        self.assertIn("Tasks that need a platform other than this session's (linux-x64) are left out.", text)
        with on(MAC):
            text = tasks_tool.read('next', session_project='shop', client='claude-code')
        self.assertIn(f'Take {self.mac} next', text)

    def test_a_features_frontier_keeps_to_the_platform_when_an_agent_asks(self):
        feature = tasks.create('Desktop app', project='shop', kind='feature')['id']
        mac = tasks.create('Sign the Mac build', project='shop', status='ready', acceptance=['ok'],
                           feature=feature, platform='macos')['id']
        any_one = tasks.create('Write the release notes', project='shop', status='ready', acceptance=['ok'],
                               feature=feature)['id']
        self.assertEqual([s['id'] for s in tasks.frontier(feature)], [mac, any_one])
        self.assertEqual([s['id'] for s in tasks.frontier(feature, platform=('windows', 'x64'))], [any_one])
        with on(WINDOWS):
            text = tasks_tool.read('next', feature=feature, session_project='shop')
        self.assertIn(any_one, text)
        self.assertNotIn(mac, text)


class DevicePlatformTests(BoardCase):
    def test_a_paired_devices_platform_is_kept_and_listed(self):
        self.assertEqual(self.publish('d13f406e', {'os': 'windows', 'arch': 'x64', 'name': 'Northrend', 'wsl': True}),
                         {'inserted': 1, 'updated': 0, 'skipped': 0})
        self.publish('a1b2c3d4', {'os': 'macos', 'arch': 'arm64', 'name': 'Dalaran', 'gpu': 'later'})
        self.assertEqual([(d['device'], d['name'], d['os'], d['arch'], d['wsl']) for d in tasks.device_platforms()],
                         [('a1b2c3d4', 'Dalaran', 'macos', 'arm64', False),
                          ('d13f406e', 'Northrend', 'windows', 'x64', True)])

    def test_malformed_platform_settings_are_refused(self):
        good = {'os': 'linux', 'arch': 'x64', 'name': 'bedrock'}
        bad = [('platform:short', json.dumps(good)), ('platform:a1b2c3d4/x', json.dumps(good)),
               ('platform:a1b2c3d4', 'linux'), ('platform:a1b2c3d4', json.dumps(['linux', 'x64'])),
               ('platform:a1b2c3d4', json.dumps({**good, 'os': 'beos'})),
               ('platform:a1b2c3d4', json.dumps({**good, 'arch': 'x86'})),
               ('platform:a1b2c3d4', json.dumps({**good, 'arch': None})),
               ('platform:a1b2c3d4', json.dumps({k: v for k, v in good.items() if k != 'name'})),
               ('platform:a1b2c3d4', json.dumps({**good, 'name': ''})),
               ('platform:a1b2c3d4', json.dumps({**good, 'name': 'x' * 65})),
               ('platform:a1b2c3d4', json.dumps({**good, 'name': 'bed\nrock'})),
               ('platform:a1b2c3d4', json.dumps({**good, 'wsl': True})),  # only Windows has WSL
               ('platform:a1b2c3d4', json.dumps({**good, 'wsl': 'yes'})),
               ('platform:a1b2c3d4', json.dumps({**good, 'note': 'x' * 600})),
               ('platform:a1b2c3d4', {'os': 'linux', 'arch': 'x64', 'name': 'bedrock'})]
        for key, value in bad:
            with self.subTest(key=key, value=value):
                stats = tasks.sync_import([{'type': 'setting', 'key': key, 'value': value, 'updated_at': 1.0}])
                self.assertEqual(stats['skipped'], 1)
        self.assertEqual(tasks.device_platforms(), [])

    def test_a_device_publishes_its_platform_once_until_it_changes(self):
        record = {'os': 'windows', 'arch': 'x64', 'name': 'Northrend', 'wsl': True}
        self.assertTrue(tasks.announce_platform('default', record))
        self.assertFalse(tasks.announce_platform('default', record))
        self.assertTrue(tasks.announce_platform('default', {**record, 'name': 'Icecrown'}))
        [mine] = tasks.device_platforms()
        self.assertEqual((mine['device'], mine['name'], mine['wsl']), ('device-a', 'Icecrown', True))
        records = tasks.sync_export(['s:platform:device-a'])
        self.assertEqual(json.loads(records[0]['value']),
                         {'arch': 'x64', 'name': 'Icecrown', 'os': 'windows', 'wsl': True})

    def test_a_windows_device_with_a_wsl_distribution_says_so(self):
        with on(WINDOWS), patch('imprint.wsl_paths.distributions', return_value=['Ubuntu']):
            self.assertEqual(platforms.this_device(), {'os': 'windows', 'arch': 'x64', 'name': 'Northrend', 'wsl': True})
        with on(WINDOWS), patch('imprint.wsl_paths.distributions', return_value=[]):
            self.assertEqual(platforms.this_device(), {'os': 'windows', 'arch': 'x64', 'name': 'Northrend'})
        with on(MAC), patch('imprint.wsl_paths.distributions') as asked:
            self.assertEqual(platforms.this_device(), {'os': 'macos', 'arch': 'arm64', 'name': 'Dalaran'})
        asked.assert_not_called()
        with on({**LINUX, 'arch': 'riscv64'}):
            self.assertIsNone(platforms.this_device())

    def test_the_dashboard_publishes_on_every_board_this_device_holds_and_makes_none(self):
        with on(LINUX):
            self.assertEqual(tasks.announce_platform_everywhere(), 0)  # no Board yet: none is made
            self.assertFalse(config.tasks_db_path('default').exists())
            tasks.create('Fix the total', project='shop')
            self.assertEqual(tasks.announce_platform_everywhere(), 1)
            self.assertEqual(tasks.announce_platform_everywhere(), 0)  # unchanged
        self.assertEqual([d['name'] for d in tasks.device_platforms()], ['bedrock'])
        self.assertFalse(config.tasks_db_path('work').exists())


class NoDeviceNoteTests(BoardCase):
    def text(self, task: str) -> str:
        return tasks_tool.read('get', task=task)

    def test_a_platform_no_device_runs_says_so_until_one_publishes_it(self):
        made = tasks.create('Build the Mac app', project='shop', platform='macos-arm64')['id']
        with on(WINDOWS):
            self.assertIn('No paired device runs macos-arm64 yet.', self.text(made))
        self.publish('d13f406e', {'os': 'macos', 'arch': 'x64', 'name': 'Old Mac'})
        with on(WINDOWS):
            self.assertIn('No paired device runs macos-arm64 yet.', self.text(made))
        self.publish('a1b2c3d4', {'os': 'macos', 'arch': 'arm64', 'name': 'Dalaran'})
        with on(WINDOWS):
            text = self.text(made)
        self.assertIn('Platform: macos-arm64 (Apple Silicon)', text)
        self.assertNotIn('No paired device', text)

    def test_this_device_and_session_count(self):
        made = tasks.create('Build the Mac app', project='shop', platform='macos')['id']
        with on(MAC):
            self.assertNotIn('No paired device', self.text(made))
        linux = tasks.create('Fix the systemd unit', project='shop', platform='linux')['id']
        with on(WSL):
            self.assertNotIn('No paired device', self.text(linux))
        with on(WINDOWS):
            self.assertIn('No paired device runs linux yet.', self.text(linux))

    def test_a_windows_device_with_wsl_counts_as_linux_too(self):
        linux = tasks.create('Fix the systemd unit', project='shop', platform='linux-x64')['id']
        arm = tasks.create('Fix the Pi image', project='shop', platform='linux-arm64')['id']
        self.publish('d13f406e', {'os': 'windows', 'arch': 'x64', 'name': 'Northrend', 'wsl': True})
        with on(MAC):
            self.assertNotIn('No paired device', self.text(linux))
            self.assertIn('No paired device runs linux-arm64 yet.', self.text(arm))

    def test_a_task_without_a_platform_has_no_note(self):
        made = tasks.create('Fix the total', project='shop')['id']
        with on(WINDOWS):
            self.assertNotIn('No paired device', self.text(made))


class ToolTests(unittest.TestCase):
    """task_edit and tasks through Imprint's MCP server, set up as in test_tasks_tool."""

    setUp = test_tasks_tool.TasksToolTests.setUp
    call = test_tasks_tool.TasksToolTests.call

    def test_an_agent_creates_and_edits_a_tasks_platform(self):
        with on(WINDOWS):
            tools, [(failed, made)] = self.call(('task_edit', {
                'action': 'create', 'title': 'Build the Mac app', 'platform': 'apple-silicon'}))
        self.assertFalse(failed, made)
        self.assertIn('platform', tools['task_edit'].inputSchema['properties'])
        self.assertIn('Platform: macos-arm64 (Apple Silicon)', made)
        self.assertIn('No paired device runs macos-arm64 yet.', made)
        task = tasks.listing(workspace='default')[0]['id']
        with on(WINDOWS):
            _, [(failed, cleared), (_, got), (refused, why)] = self.call(
                ('task_edit', {'action': 'edit', 'task': task, 'platform': ''}),
                ('tasks', {'action': 'get', 'task': task}),
                ('task_edit', {'action': 'edit', 'task': task, 'platform': 'mac'}))
        self.assertFalse(failed, cleared)
        self.assertNotIn('Platform:', got)
        self.assertIsNone(tasks.get(task, workspace='default')['platform'])
        self.assertTrue(refused)
        self.assertIn('platform must be one of', why)


class CliTests(BoardCase):
    def run_cli(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli_tasks.main(list(argv))
        return code, out.getvalue()

    def test_the_person_sets_and_clears_a_platform_from_the_terminal(self):
        with on(MAC):
            code, text = self.run_cli('create', 'Build the Mac app', '--project', 'shop', '--platform', 'Apple-Silicon')
        self.assertEqual(code, 0, text)
        self.assertIn('Platform: macos-arm64 (Apple Silicon)', text)
        made = tasks.listing()[0]['id']
        self.assertEqual(self.run_cli('edit', made, '--platform', 'linux-aarch64')[0], 0)
        self.assertEqual(tasks.get(made)['platform'], 'linux-arm64')
        with on(MAC):
            code, text = self.run_cli('show', made)
        self.assertIn('No paired device runs linux-arm64 yet.', text)
        code, text = self.run_cli('edit', made, '--platform', '', '--json')
        self.assertEqual(code, 0, text)
        self.assertIsNone(json.loads(text)['platform'])
        self.assertEqual(self.run_cli('edit', made, '--platform', 'gpu')[0], 1)


class ApiTests(BoardCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        from dashboard_client import dashboard_client
        self.api = dashboard_client(app)

    def test_the_dashboard_creates_edits_clears_and_reads_a_platform(self):
        response = self.api.post('/api/tasks', json={'title': 'Build the Mac app', 'project': 'shop',
                                                     'platform': 'apple-silicon'})
        self.assertEqual(response.status_code, 200, response.text)
        made = response.json()['task']
        self.assertEqual(made['platform'], 'macos-arm64')
        plain = self.api.post('/api/tasks', json={'title': 'Fix the total', 'project': 'shop'}).json()['task']
        self.assertIsNone(plain['platform'])
        board = self.api.get('/api/tasks/board').json()
        self.assertEqual({t['id']: t['platform'] for t in board['columns']['backlog']},
                         {made['id']: 'macos-arm64', plain['id']: None})
        edited = self.api.post(f"/api/tasks/{made['id']}/edit", json={'platform': 'windows-arm64'})
        self.assertEqual(edited.json()['task']['platform'], 'windows-arm64')
        self.assertEqual(self.api.get(f"/api/tasks/{made['id']}").json()['task']['platform'], 'windows-arm64')
        cleared = self.api.post(f"/api/tasks/{made['id']}/edit", json={'platform': None})
        self.assertIsNone(cleared.json()['task']['platform'])
        refused = self.api.post(f"/api/tasks/{made['id']}/edit", json={'platform': 'beos'})
        self.assertEqual(refused.status_code, 400)
        self.assertIn('platform must be one of', refused.json()['error'])
        refused = self.api.post('/api/tasks', json={'title': 'Nope', 'project': 'shop', 'platform': 7})
        self.assertEqual(refused.status_code, 400)


if __name__ == '__main__':
    unittest.main()
