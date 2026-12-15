"""A Dispatched session's prompt names the device and platform it runs on (ADR 0436)."""

import json
from unittest.mock import patch

from imprint import platform_profile
from imprint.dispatch import dispatched, git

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
