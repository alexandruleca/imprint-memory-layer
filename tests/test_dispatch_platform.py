"""A Dispatched session's prompt names the device and platform it runs on (ADR 0436), and the
Dispatcher takes a Task only where its session would run on the Task's platform (ADR 0437)."""

import json
from unittest.mock import patch

from imprint import platform_profile, tasks
from imprint.dispatch import dispatched, git, loop, store

from test_dispatch_loop import LoopCase

MAC = {'device': 'Dalaran', 'os': 'macos', 'os_version': '15.2', 'arch': 'arm64', 'apple_silicon': True,
       'wsl_distribution': '', 'session_os': 'macos', 'accelerator': 'MLX GPU (Apple Silicon)'}
WINDOWS = {'device': 'Northrend', 'os': 'windows', 'os_version': '11 (10.0.26100)', 'arch': 'x64',
           'apple_silicon': False, 'wsl_distribution': '', 'session_os': 'windows', 'accelerator': ''}


class PromptDeviceTests(LoopCase):
    def device_lines(self):
        prompt = json.loads(self.record.read_text())['prompt']
        return [line for line in prompt.splitlines() if line.startswith('- Device:')]

    def test_the_prompt_names_the_device_and_platform(self):
        with patch.object(platform_profile, 'current', return_value=dict(MAC)):
            dispatched.run(self.task)
        self.assertEqual(self.device_lines(), ['- Device: Dalaran, macOS 15.2, arm64 (Apple Silicon)'])

    def test_a_run_in_a_wsl_distribution_runs_the_session_in_linux(self):
        # The Dispatcher's worktree for a WSL project is a Linux path inside the distribution.
        with patch.object(platform_profile, 'current', return_value=dict(WINDOWS)):
            text = dispatched.prompt({'id': 'T-abc12', 'title': 'Fix it', 'project': 'shop'}, workspace='default',
                                     worktree={'cwd': '/home/alex/.imprint/worktrees/shop/T-abc12',
                                               'branch': 'task/abc12-fix', 'base': 'dev', 'base_commit': 'a' * 40},
                                     token='t', distro='Ubuntu')
        self.assertIn('- Device: Northrend, Windows 11 (10.0.26100), x64; this session runs in WSL (Ubuntu), Linux',
                      text.splitlines())

    def test_a_worktree_on_a_wsl_share_runs_the_session_in_linux(self):
        folder = '\\\\wsl.localhost\\Ubuntu\\home\\alex\\shop'
        with patch.object(platform_profile, 'current', return_value=dict(WINDOWS)), \
                patch.object(git, 'location', return_value=('Ubuntu', '/home/alex/shop')) as location:
            line = dispatched._device_line(folder)
        location.assert_called_once_with(folder)
        self.assertEqual(line, ['- Device: Northrend, Windows 11 (10.0.26100), x64; this session runs in WSL (Ubuntu), Linux'])
        with patch.object(platform_profile, 'current', return_value=dict(WINDOWS)):
            self.assertEqual(dispatched._device_line(''), ['- Device: Northrend, Windows 11 (10.0.26100), x64'])

    def test_a_device_that_cannot_be_read_leaves_the_line_out(self):
        with patch.object(platform_profile, 'current', side_effect=OSError('no data dir')):
            dispatched.run(self.task)
        self.assertEqual(self.device_lines(), [])
        self.assertIn('- Task: ', json.loads(self.record.read_text())['prompt'])


LINUX = {'device': 'bedrock', 'os': 'linux', 'os_version': 'Ubuntu 24.04.1 LTS', 'arch': 'x64',
         'apple_silicon': False, 'wsl_distribution': '', 'session_os': 'linux', 'accelerator': ''}
IN_WSL = {'ok': True, 'project': 'shop', 'path': '\\\\wsl.localhost\\Ubuntu\\home\\alex\\shop', 'distro': 'Ubuntu'}


def on(facts: dict):
    return patch.object(platform_profile, 'current', return_value=dict(facts))


class DispatcherPlatformTests(LoopCase):
    """The Dispatcher takes a Task only where its session would run on the
    platform the Task needs (ADR 0437)."""

    def ids(self, states):
        return [state['id'] for state in states]

    def test_work_skips_a_task_for_another_platform_and_starts_nothing(self):
        tasks.edit(self.task, platform='macos-arm64')
        store.switch('default', True)
        with on(WINDOWS):
            self.assertEqual(loop.candidates('default'), [])
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertFalse(self.record.exists())
        with on(MAC):
            self.assertEqual(self.ids(loop.candidates('default')), [self.task])

    def test_a_task_without_a_platform_is_taken_anywhere_without_looking_up_its_folder(self):
        with on(WINDOWS), patch.object(loop.folders, 'resolve') as resolve:
            self.assertEqual(self.ids(loop.candidates('default', choices=['claude-code'])), [self.task])
        resolve.assert_not_called()

    def test_a_project_folder_in_wsl_runs_its_sessions_in_linux(self):
        tasks.edit(self.task, platform='linux')
        windows = tasks.create('Fix the installer', project='shop', status='ready', acceptance=['ok'],
                               platform='windows-x64')['id']
        with on(WINDOWS), patch.object(loop.folders, 'resolve', return_value=dict(IN_WSL)) as resolve:
            self.assertEqual(self.ids(loop.candidates('default', choices=['claude-code'])), [self.task])
        resolve.assert_called_once_with('shop', 'default')  # once a list, not once a Task
        native = {**IN_WSL, 'path': 'C:\\code\\shop', 'distro': None}
        with on(WINDOWS), patch.object(loop.folders, 'resolve', return_value=native):
            self.assertEqual(self.ids(loop.candidates('default', choices=['claude-code'])), [windows])
        with on({**WINDOWS, 'arch': 'arm64'}), patch.object(loop.folders, 'resolve', return_value=dict(IN_WSL)):
            tasks.edit(self.task, platform='linux-x64')
            self.assertEqual(loop.candidates('default', choices=['claude-code']), [])

    def test_a_project_without_a_folder_is_matched_where_setup_would_clone_it(self):
        from imprint.dispatch import setup
        missing = {'ok': False, 'project': 'shop', 'missing': True, 'reason': 'No folder is known for shop'}
        store.switch('default', True)
        for place, fits, other in (('Ubuntu', 'linux', 'windows'), (None, 'windows', 'linux')):
            with self.subTest(place=place), on(WINDOWS), \
                    patch.object(loop.folders, 'resolve', return_value=dict(missing)), \
                    patch.object(setup.folders, 'resolve', return_value=dict(missing)), \
                    patch.object(setup, 'place', return_value=place) as where:
                tasks.edit(self.task, platform=fits)
                self.assertEqual(setup.wanted('default', {'work'}), ['shop'])
                tasks.edit(self.task, platform=other)
                self.assertEqual(setup.wanted('default', {'work'}), [])
            where.assert_called_with('default')

    def test_reviews_skip_a_task_for_another_platform(self):
        tasks.move(self.task, 'review', actor=tasks.USER)
        tasks.edit(self.task, platform='linux-x64')
        with on(MAC):
            self.assertEqual(loop.reviews('default'), [])
        with on(LINUX):
            self.assertEqual(self.ids(loop.reviews('default')), [self.task])

    def test_the_shepherd_skips_a_hand_back_for_another_platform(self):
        tasks.edit(self.task, platform='windows')
        with patch.object(loop.guards, 'awaits_shepherd', return_value=True):
            with on(LINUX):
                self.assertEqual(loop.handbacks('default', choices=['claude-code']), [])
            with on({**WINDOWS, 'arch': 'arm64'}):
                self.assertEqual(self.ids(loop.handbacks('default', choices=['claude-code'])), [self.task])

    def test_refinement_skips_a_task_for_another_platform(self):
        tasks.move(self.task, 'backlog', actor=tasks.USER)
        tasks.edit(self.task, acceptance=[], platform='macos', actor=tasks.USER)
        with on(LINUX):
            self.assertEqual(loop.refinements('default'), [])
        with on(MAC):
            self.assertEqual(self.ids(loop.refinements('default')), [self.task])

    def test_a_device_whose_platform_cannot_be_read_takes_no_task_that_needs_one(self):
        tasks.edit(self.task, platform='linux')
        plain = tasks.create('Fix the total', project='shop', status='ready', acceptance=['ok'])['id']
        with patch.object(platform_profile, 'current', side_effect=OSError('no data dir')):
            self.assertEqual(self.ids(loop.candidates('default', choices=['claude-code'])), [plain])
