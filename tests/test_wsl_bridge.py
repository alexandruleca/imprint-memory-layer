import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from imprint import wsl_paths, wsl_bridge


class WSLPathTests(unittest.TestCase):
    def test_cli_only_translates_filesystem_operands(self):
        args = ['purge', '/absolute-source-key', '--source']
        self.assertEqual(wsl_bridge.cli_arguments(args, 'Ubuntu'), args)
        args = ['config', 'set', 'tagger.llm.model', '/a-model-name']
        self.assertEqual(wsl_bridge.cli_arguments(args, 'Ubuntu'), args)
        mapped = wsl_bridge.cli_arguments(['workspace', 'map', '/project-label', '/home/project'], 'Ubuntu')
        self.assertEqual(mapped[2], '/project-label')
        self.assertEqual(mapped[3], r'\\wsl.localhost\Ubuntu\home\project')

    def test_cli_runs_windows_imprint_or_names_what_it_runs(self):
        bridge = ['--data-dir', 'C:\\data', '--distribution', 'Ubuntu', '--cli', 'C:\\imprint.exe',
                  '--cwd', '/home/test/project', '--home', '/home/test', 'cli']
        with patch.dict(os.environ), patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdout', io.StringIO()), \
                patch.object(wsl_bridge.subprocess, 'call', return_value=3) as call:
            self.assertEqual(wsl_bridge.main(bridge + ['ingest', '/home/test/project']), 3)
            call.assert_called_once_with(['C:\\imprint.exe', 'ingest', r'\\wsl.localhost\Ubuntu\home\test\project'])
            call.reset_mock()
            # The WSL imprint command hands people this answer, not the bridge's usage.
            for refused in ([], ['--help'], ['update']):
                with patch.object(wsl_bridge.sys, 'stderr', io.StringIO()) as stderr:
                    self.assertEqual(wsl_bridge.main(bridge + refused), 2)
                self.assertIn('In WSL, istaryo runs: status, doctor, ingest', stderr.getvalue())
                self.assertNotIn('usage:', stderr.getvalue())
            call.assert_not_called()

    def test_claude_codes_session_id_becomes_the_servers_client_session(self):
        # ADR 0210: a WSL session served by Windows holds claims as its conversation.
        bridge = ['--data-dir', 'C:\\data', '--distribution', 'Ubuntu', '--cwd', '/home/test/project', '--home', '/home/test']
        for given, expected in (('5c1d2e3f-aaaa-bbbb-cccc-111122223333', '5c1d2e3f-aaaa-bbbb-cccc-111122223333'),
                                ('', None), ('not a session; rm -rf', None)):
            with self.subTest(given=given), patch.dict(os.environ, {}, clear=False), \
                    patch.object(wsl_bridge.os, 'chdir'), patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                    patch.object(wsl_bridge.sys, 'stdout', io.StringIO()):
                os.environ.pop('IMPRINT_CLIENT_SESSION', None)
                self.assertEqual(wsl_bridge.main(bridge + ['--client-session', given, 'probe']), 0)
                self.assertEqual(os.environ.get('IMPRINT_CLIENT_SESSION'), expected)

    def test_the_launchers_parent_is_the_client_its_hooks_look_for(self):
        # ADR 0464: Cursor's and Grok's hooks tell the server of this process their conversation.
        from imprint import client_session
        bridge = ['--data-dir', 'C:\\data', '--distribution', 'Ubuntu', '--cwd', '/home/test/project', '--home', '/home/test']
        for given, key in (('812', 'Ubuntu-812'), ('', None), ('12; rm', None)):
            with self.subTest(given=given), patch.dict(os.environ, {}, clear=False), \
                    patch.object(wsl_bridge.os, 'chdir'), patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                    patch.object(wsl_bridge.sys, 'stdout', io.StringIO()):
                os.environ.pop('IMPRINT_CLIENT_PARENT', None)
                self.assertEqual(wsl_bridge.main(bridge + ['--client-parent', given, 'probe']), 0)
                self.assertEqual(client_session.client_key(), key)

    def test_the_launchers_process_lets_the_hook_read_cursors_command_line(self):
        # ADR 0277: the distribution's /proc, read from Windows, from the launcher up.
        bridge = ['--data-dir', 'C:\\data', '--distribution', 'Ubuntu', '--cwd', '/home/test/project', '--home', '/home/test']
        for given, pid, proc in (('4242', '4242', r'\\wsl.localhost\Ubuntu\proc'), ('', None, None), ('12; rm', None, None)):
            with self.subTest(given=given), patch.dict(os.environ, {}, clear=False), \
                    patch.object(wsl_bridge.os, 'chdir'), patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                    patch.object(wsl_bridge.sys, 'stdout', io.StringIO()):
                os.environ.pop('IMPRINT_CLIENT_PID', None)
                os.environ.pop('IMPRINT_CLIENT_PROC', None)
                self.assertEqual(wsl_bridge.main(bridge + ['--client-pid', given, 'probe']), 0)
                self.assertEqual((os.environ.get('IMPRINT_CLIENT_PID'), os.environ.get('IMPRINT_CLIENT_PROC')), (pid, proc))

    def test_namespace_and_mount_paths_do_not_assume_automount_root(self):
        convert = wsl_paths.linux_to_windows
        self.assertEqual(convert('/home/test/project/../file.py', 'Ubuntu'),
                         r'\\wsl.localhost\Ubuntu\home\test\file.py')
        self.assertEqual(convert('/mnt/c/Users/test/a.txt', 'Ubuntu'),
                         r'\\wsl.localhost\Ubuntu\mnt\c\Users\test\a.txt')
        self.assertEqual(convert('https://example.com/a', 'Ubuntu'), 'https://example.com/a')
        self.assertEqual(convert('project/file.py', 'Ubuntu'), 'project/file.py')
        for distro in ('../Ubuntu', 'Ubuntu\\root', 'bad|name', ''):
            with self.assertRaises(ValueError):
                convert('/home/test', distro)

    def test_distribution_namespace_paths_name_their_distribution_and_linux_path(self):
        convert = wsl_paths.windows_to_linux
        self.assertEqual(convert(r'\\wsl.localhost\Ubuntu\home\me\..\project'), ('Ubuntu', '/home/project'))
        self.assertEqual(convert('\\\\WSL$\\Debian\\'), ('Debian', '/'))
        self.assertEqual(convert('//wsl.localhost/Ubuntu/home/me'), ('Ubuntu', '/home/me'))
        for other in (r'C:\Users\me', r'\\server\share\me', '/home/me', None):
            self.assertIsNone(convert(other))

    def test_translation_only_applies_in_windows_bridge_context(self):
        with patch.dict(os.environ, {'IMPRINT_WSL_DISTRO': 'Ubuntu'}), patch.object(wsl_paths.sys, 'platform', 'win32'):
            native = wsl_paths.native_path('/home/test/project/file.py')
            self.assertEqual(wsl_paths.client_path(native), '/home/test/project/file.py')
            self.assertEqual(wsl_paths.client_path(r'C:\Users\test\file.py'), r'C:\Users\test\file.py')
        with patch.object(wsl_paths.sys, 'platform', 'linux'):
            self.assertEqual(wsl_paths.native_path('/home/test'), '/home/test')

    def test_distribution_listing_decodes_wsl_output_and_skips_utility_distros(self):
        listing = 'Ubuntu\r\nrancher-desktop\r\nDocker-Desktop-Data\r\nDebian\r\nbad/name\r\n\r\n'
        expected = ['Ubuntu', 'Debian']
        self.assertEqual(wsl_paths.parse_distributions(listing.encode('utf-16-le')), expected)
        self.assertEqual(wsl_paths.parse_distributions(b'\xff\xfe' + listing.encode('utf-16-le')), expected)
        # WSL_UTF8=1 switches wsl.exe to UTF-8.
        self.assertEqual(wsl_paths.parse_distributions(listing.encode('utf-8')), expected)
        self.assertEqual(wsl_paths.parse_distributions(b''), [])
        with patch.object(wsl_paths.sys, 'platform', 'linux'), patch.object(wsl_paths.subprocess, 'run') as run:
            self.assertEqual(wsl_paths.distributions(), [])
            run.assert_not_called()

    def test_drive_mounts_use_real_windows_paths_and_round_trip_custom_mount_roots(self):
        mounts = 'C:\\134\t/windows\\040files/c\nD:\\134\t/mnt/d'
        self.assertEqual(wsl_paths.linux_to_windows('/windows files/c/Users/a/project', 'Ubuntu', mounts),
                         r'C:\Users\a\project')
        self.assertEqual(wsl_paths.linux_to_windows('/mnt/d/project', 'Ubuntu', mounts), r'D:\project')
        self.assertEqual(wsl_paths.linux_to_windows('/mnt/d-other/project', 'Ubuntu', mounts),
                         r'\\wsl.localhost\Ubuntu\mnt\d-other\project')
        with patch.dict(os.environ, {'IMPRINT_WSL_DISTRO': 'Ubuntu', 'IMPRINT_WSL_MOUNTS': mounts}), \
                patch.object(wsl_paths.sys, 'platform', 'win32'):
            self.assertEqual(wsl_paths.client_path(r'C:\Users\a\project'), '/windows files/c/Users/a/project')

    def test_hook_maps_metadata_but_preserves_message_content(self):
        from imprint import hook_entry
        payload = {'cwd': '/home/test/project', 'transcript_path': '/home/test/transcript.jsonl',
                   'content': '/home/test is mentioned as plain text'}
        def capture():
            actual = json.load(wsl_bridge.sys.stdin)
            self.assertEqual(actual['cwd'], r'\\wsl.localhost\Ubuntu\home\test\project')
            self.assertEqual(actual['transcript_path'], r'\\wsl.localhost\Ubuntu\home\test\transcript.jsonl')
            self.assertEqual(actual['content'], payload['content'])
            return 0
        with tempfile.TemporaryDirectory() as data, \
                patch.dict(os.environ), patch.object(wsl_bridge.os, 'chdir') as chdir, \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                patch.object(hook_entry, 'main', side_effect=capture):
            self.assertEqual(wsl_bridge.main(['--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/test/project', '--home', '/home/test', 'hook', 'post-search']), 0)
            chdir.assert_called_once_with(r'\\wsl.localhost\Ubuntu\home\test\project')

    def test_transcript_cwd_is_translated_before_the_ownership_check(self):
        from imprint import config, workspace_policy as policy
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(directory) / 'data'), 'IMPRINT_WORKSPACE': ''}):
            # Stored roots are canonical; temp paths are not on macOS
            # (/var -> /private/var) or Windows (8.3 short names).
            project = Path(directory).resolve() / 'project'
            project.mkdir()
            config.register_workspace('alpha')
            config.register_workspace('beta')
            transcript = Path(directory) / 'session.jsonl'
            transcript.write_text(json.dumps({'cwd': '/home/test/project'}))
            # Fixture maps the WSL path to a local native directory, then
            # exercises the real policy check. The bridge adds no root itself.
            with patch.object(policy, 'native_path', side_effect=lambda p: str(project) if p == '/home/test/project' else p):
                self.assertTrue(policy.transcript_allowed(str(transcript), 'alpha'))
                policy.add_root('/home/test/project', 'beta')
                self.assertFalse(policy.transcript_allowed(str(transcript), 'alpha'))
                self.assertTrue(policy.transcript_allowed(str(transcript), 'beta'))
            self.assertEqual(policy.roots('alpha'), [])

    def test_copilot_session_start_passes_through_the_bridge(self):
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ), \
                patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO('{"hook_event_name":"SessionStart","source":"startup"}')), \
                patch.object(wsl_bridge.sys, 'stdout', io.StringIO()) as output, \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']):
            result = wsl_bridge.main(['--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/project', '--home', '/home/test', 'hook', 'copilot-session-start'])
            self.assertEqual(result, 0)
            self.assertIn('additionalContext', json.loads(output.getvalue()))

    def test_opencodes_plugin_passes_through_the_bridge(self):
        # OpenCode's database is in the distribution, where the learner looks for it (ADR 0447).
        from imprint import hook_entry, opencode_sessions
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'XDG_DATA_HOME': 'C:/elsewhere'}, clear=False), \
                patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO('{"session_id":"ses_1","cwd":"/home/test/shop"}')), \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                patch.object(hook_entry, 'pin_session') as pinned, \
                patch.object(hook_entry, 'learn_later') as learner:
            os.environ.pop('IMPRINT_OPENCODE_DATA', None)
            self.assertEqual(wsl_bridge.main(['--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/test/shop', '--home', '/home/test', 'hook', 'opencode-idle']), 0)
            self.assertEqual(str(opencode_sessions.data_dir()).replace('/', '\\'),
                             r'\\wsl.localhost\Ubuntu\home\test\.local\share\opencode')
        self.assertEqual(pinned.call_args.args[0]['cwd'], r'\\wsl.localhost\Ubuntu\home\test\shop')
        learner.assert_called_once_with('ses_1', '--opencode')

    def test_opencodes_idle_learn_uses_the_registered_data_directory(self):
        # Probe records OpenCodeData under a custom XDG_DATA_HOME; idle learn
        # must open that store, not the default under the home (T-1eqna P2).
        from imprint import hook_entry, opencode_sessions
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'XDG_DATA_HOME': 'C:/elsewhere'}, clear=False), \
                patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO('{"session_id":"ses_2","cwd":"/home/test/shop"}')), \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                patch.object(hook_entry, 'pin_session'), \
                patch.object(hook_entry, 'learn_later'):
            self.assertEqual(wsl_bridge.main([
                '--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/test/shop', '--home', '/home/test',
                '--opencode-data', '/home/test/xdg/opencode',
                'hook', 'opencode-idle']), 0)
            self.assertEqual(os.environ['IMPRINT_OPENCODE_DATA'], '/home/test/xdg/opencode')
            self.assertEqual(str(opencode_sessions.data_dir()).replace('/', '\\'),
                             r'\\wsl.localhost\Ubuntu\home\test\xdg\opencode')

    def test_cursors_hooks_pass_through_the_bridge_with_their_workspace_roots(self):
        # Cursor names no cwd: its workspace roots are the paths to translate (ADR 0236).
        from imprint import hook_entry
        payload = {'hook_event_name': 'postToolUse', 'session_id': 'c1', 'cursor_version': '2026.11.22',
                   'workspace_roots': ['/home/test/shop', 'relative', '/home/test/with\\backslash'], 'tool_name': 'Read'}
        seen = []
        def capture():
            seen.append(json.load(wsl_bridge.sys.stdin))
            return 0
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ), \
                patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                patch.object(hook_entry, 'main', side_effect=capture):
            self.assertEqual(wsl_bridge.main(['--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/test/.cursor', '--home', '/home/test', 'hook', 'cursor-post-read']), 0)
        self.assertEqual(seen[0]['workspace_roots'], [r'\\wsl.localhost\Ubuntu\home\test\shop', 'relative'])
        self.assertEqual(hook_entry._cwd(seen[0]), r'\\wsl.localhost\Ubuntu\home\test\shop')

    def test_stop_checks_ownership_in_the_sessions_workspace(self):
        # The client's cwd, translated, decides the session's workspace (ADR
        # 0072): here a project file this device approved for beta.
        from imprint import config, workspace_policy as policy
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(directory) / 'data'), 'IMPRINT_WORKSPACE': ''}):
            project = Path(directory).resolve() / 'project'
            (project / '.git').mkdir(parents=True)
            (project / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
            config.register_workspace('beta')
            policy.use_workspace('beta', project)
            seen = []
            payload = {'cwd': '/home/test/project', 'transcript_path': '/home/test/t.jsonl'}
            translate = lambda value, *args: str(project) if value == '/home/test/project' else value
            with patch.object(wsl_bridge, 'linux_to_windows', side_effect=translate), \
                    patch.object(policy, 'native_path', side_effect=lambda value: value), \
                    patch.object(wsl_bridge.os, 'chdir'), \
                    patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                    patch.object(wsl_bridge.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                    patch.object(wsl_bridge.sys, 'stdout', io.StringIO()), \
                    patch.object(wsl_bridge.sys, 'stderr', io.StringIO()), \
                    patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                    patch.object(policy, 'transcript_allowed',
                                 side_effect=lambda path: seen.append(os.environ['IMPRINT_WORKSPACE']) or False):
                self.assertEqual(wsl_bridge.main(['--data-dir', str(Path(directory) / 'data'), '--distribution', 'Ubuntu',
                    '--cwd', '/home/test/project', '--home', '/home/test', 'hook', 'stop']), 0)
                self.assertEqual(os.environ['IMPRINT_WSL_HOME'], '/home/test')
            self.assertEqual(seen, ['beta'])

    def test_unapproved_stop_does_not_launch_any_transcript_consumer(self):
        from imprint import hook_entry, workspace_policy
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ), \
                patch.object(wsl_bridge.os, 'chdir'), \
                patch.object(wsl_bridge.sys, 'platform', 'win32'), \
                patch.object(wsl_bridge.sys, 'stdin', io.StringIO('{"transcript_path":"/private/session.jsonl"}')), \
                patch.object(wsl_bridge.sys, 'stdout', io.StringIO()), \
                patch.object(wsl_bridge.sys, 'stderr', io.StringIO()), \
                patch.object(wsl_bridge.sys, 'argv', ['wsl_bridge.py']), \
                patch.object(workspace_policy, 'transcript_allowed', return_value=False), \
                patch.object(hook_entry.subprocess, 'Popen') as consume:
            result = wsl_bridge.main(['--data-dir', data, '--distribution', 'Ubuntu',
                '--cwd', '/home/project', '--home', '/home/test', 'hook', 'stop'])
            self.assertEqual(result, 0)
            consume.assert_not_called()


if __name__ == '__main__':
    unittest.main()
