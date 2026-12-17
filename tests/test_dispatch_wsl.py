"""Dispatched sessions for projects in a WSL distribution (ADR 0222, Dispatcher 6).

These run on any system: what reaches ``wsl.exe`` is recorded instead of run.
The real path, a Windows runtime with a project in a distribution, is
checked by hand (see Dispatcher 6's checkpoint)."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch

from imprint import git_isolation, tasks, workspace_policy
from imprint.dispatch import clients, dispatched, folders, git, keeper, runners, store, worktrees, wsl

from test_dispatch_run import DispatchCase

DISTRO = 'Ubuntu-26.04'
FOLDER = {'project': 'shop', 'ok': True, 'path': f'\\\\wsl.localhost\\{DISTRO}\\home\\me\\code\\shop', 'source': 'mapping',
          'distro': DISTRO, 'repository': '/home/me/code/shop', 'subfolder': '', 'branch': 'dev', 'commit': 'a' * 40}


class WslCommandTests(DispatchCase):
    def test_the_client_runs_inside_the_distribution_as_its_own_process_group(self):
        argv = wsl.launch(DISTRO, '/home/me/.imprint/worktrees/shop/T-1', ['claude', '-p'], 'run1')
        self.assertEqual(argv[:9], ['wsl.exe', '-d', DISTRO, '--cd', '/home/me/.imprint/worktrees/shop/T-1', '--exec',
                                    'setsid', '--wait', 'sh'])
        self.assertEqual(argv[-4:], ['/tmp/imprint-dispatch-run1.pid', keeper.source(), 'claude', '-p'])

    def test_the_workspace_and_run_cross_into_the_distribution_and_back(self):
        env = wsl.launch_env({'IMPRINT_WORKSPACE': 'default', 'IMPRINT_DISPATCH_RUN': 'r', 'WSLENV': 'USERPROFILE/p'})
        self.assertEqual(env['WSLENV'], 'USERPROFILE/p:IMPRINT_WORKSPACE:IMPRINT_DISPATCH_RUN')

    def test_the_sessions_git_setting_crosses_into_the_distribution(self):
        env = wsl.launch_env({'IMPRINT_WORKSPACE': 'default', 'IMPRINT_DISPATCH_RUN': 'r', 'GIT_NO_REPLACE_OBJECTS': '1'})
        self.assertEqual(env['WSLENV'], 'IMPRINT_WORKSPACE:IMPRINT_DISPATCH_RUN:GIT_NO_REPLACE_OBJECTS')

    def test_a_runners_own_variables_cross_into_the_distribution_as_they_are(self):
        env = wsl.launch_env({'IMPRINT_WORKSPACE': 'default', 'IMPRINT_DISPATCH_RUN': 'r',
                              'CURSOR_CONFIG_DIR': '/mnt/c/data/dispatch/r.client'}, carry=('CURSOR_CONFIG_DIR',))
        self.assertEqual(env['WSLENV'], 'IMPRINT_WORKSPACE:IMPRINT_DISPATCH_RUN:CURSOR_CONFIG_DIR')

    def test_a_codex_in_a_distribution_is_asked_in_the_worktree_it_starts_in(self):
        """``wsl.exe`` starts the client with ``--cd`` its worktree; the probe
        and ``codex features list`` go there too, not to the folder Windows
        gives a call without one (ADR 0260)."""
        worktree = '/home/me/.imprint/worktrees/shop/T-1'
        seen = []

        def run(argv, **options):
            seen.append(argv)
            at = argv.index('--exec') + 1
            answer = '@probe\n/usr/bin/codex\n7f454c46\n@end\n' if argv[at] == 'sh' else \
                'network_proxy                experimental       false\n'
            return subprocess.CompletedProcess(argv, 0, answer.encode(), b'')
        with patch.object(wsl.subprocess, 'run', side_effect=run):
            self.assertEqual(clients.offers(runners.CODEX, '/usr/bin/codex', DISTRO, worktree), {'loopback': True})
            wsl.call(DISTRO, ['true'])
        self.assertEqual([argv[:6] for argv in seen[:2]], [['wsl.exe', '-d', DISTRO, '--cd', worktree, '--exec']] * 2)
        self.assertEqual([argv[6] for argv in seen[:2]], ['sh', '/usr/bin/codex'])
        self.assertEqual(seen[2], ['wsl.exe', '-d', DISTRO, '--exec', 'true'])  # a call without a folder, as before

    def test_local_git_reads_share_the_deadline_inside_wsl(self):
        with patch.object(git.sys, 'platform', 'win32'), patch.object(git, '_linked_worktree', return_value=None), \
                patch.object(git.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), \
                patch.object(git.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'', b'')) as ran, \
                patch.object(git, 'time') as clock:
            clock.monotonic.side_effect = [10.0, 10.5, 12.0, 13.0]
            with git.local_reads(3):
                git.run(FOLDER['path'], 'rev-parse', 'HEAD')
                git.branches(FOLDER['path'])
                with self.assertRaises(git.GitError):
                    git.run(FOLDER['path'], 'remote')

        self.assertEqual(len(ran.call_args_list), 2)
        for call, remaining in zip(ran.call_args_list, (2.5, 1.0)):
            expected = ['wsl.exe', '-d', DISTRO, '--exec', 'env',
                        'GIT_GRAFT_FILE=/dev/null/no-grafts', 'GIT_ALLOW_PROTOCOL=', 'GIT_NO_LAZY_FETCH=1',
                        'git', '--no-replace-objects', '-c', 'core.commitGraph=false', '-c', 'core.fsmonitor=false',
                        '-c', 'submodule.recurse=false', '-c', 'alias.remote-file=', '-c', 'alias.remote-ssh=',
                        '-c', 'alias.remote-http=', '-c', 'alias.remote-https=',
                        '-c', 'core.unsetenvvars=PERL5LIB', '-c', 'core.hooksPath=/dev/null',
                        *git_isolation.HOOK_EVENTS_OFF, '-C', FOLDER['repository']]
            self.assertEqual(call.args[0][:len(expected)], expected)
            self.assertEqual(call.kwargs['timeout'], remaining)

    def test_a_read_outside_local_reads_reaches_no_transport_inside_wsl(self):
        """A command that reads no settings first gets an empty
        GIT_ALLOW_PROTOCOL in the distribution too, where git may be one
        that ignores GIT_NO_LAZY_FETCH (ADR 0394)."""
        with patch.object(git.sys, 'platform', 'win32'), patch.object(git, '_linked_worktree', return_value=None), \
                patch.object(git.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), \
                patch.object(git.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'', b'')) as ran:
            for args in (('rev-parse', 'HEAD'), ('cat-file', '-e', 'HEAD'), ('merge-base', 'dev', 'task'),
                         ('rev-list', '-1', 'HEAD')):
                git.run(FOLDER['path'], *args)

        self.assertEqual(len(ran.call_args_list), 4)
        for done in ran.call_args_list:
            argv = done.args[0]
            self.assertEqual(argv[:5], ['wsl.exe', '-d', DISTRO, '--exec', 'env'])
            added = [arg for arg in argv[5:argv.index('git')] if arg.startswith('GIT_ALLOW_PROTOCOL=')]
            self.assertEqual(added, ['GIT_ALLOW_PROTOCOL='], argv)
            self.assertIn('GIT_NO_LAZY_FETCH=1', argv[5:argv.index('git')])

    def test_a_worktree_goes_under_the_distributions_home(self):
        with patch.object(wsl, 'home', return_value='/home/me'):
            self.assertEqual(worktrees.location(FOLDER, 'T-1'), '/home/me/.imprint/worktrees/shop/T-1')

    def test_stopping_signals_the_group_inside_the_distribution(self):
        with patch.object(wsl, 'run', return_value='') as ran:
            self.assertTrue(wsl.kill(DISTRO, 'run1', force=False))
        script = ran.call_args.args[1][-1]
        self.assertIn('/tmp/imprint-dispatch-run1.pid', script)
        self.assertIn('/bin/kill -s TERM -- "-$pgid"', script)  # procps: dash's builtin refuses "--"
        self.assertIn('else kill -TERM "-$pgid"', script)


class TimeLimitTests(unittest.TestCase):
    def test_a_command_that_does_not_answer_is_not_quoted(self):
        """It can be the whole sandbox script, and people read the reason on the Board."""
        late = subprocess.TimeoutExpired(['sh', '-c', 'a whole script'], 30)
        with patch('subprocess.run', side_effect=late):
            for ask in (lambda: wsl.call('Ubuntu', ['sh', '-c', 'a whole script']), lambda: clients._call(['sh', '-c', 'a whole script'])):
                with self.assertRaisesRegex(RuntimeError, r'^(wsl\.exe|sh) did not answer within \d+ seconds( in Ubuntu)?$'):
                    ask()


class WslMarkedTests(DispatchCase):
    @unittest.skipUnless(sys.platform.startswith('linux'), "runs the distribution's script with this system's sh and /proc")
    def test_stopping_inside_the_distribution_ends_what_carries_the_runs_marker(self):
        """Cursor CLI runs its shell commands in sessions of their own, which
        outlive the client's group; the run's marker finds them (ADR 0247)."""
        from test_dispatch_run import end
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], start_new_session=True,
                                 env={**os.environ, 'IMPRINT_DISPATCH_RUN': 'runmark1'})
        self.addCleanup(end, child.pid)
        unmarked = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], start_new_session=True,
                                    env={**os.environ, 'IMPRINT_DISPATCH_RUN': 'runmark10'})
        self.addCleanup(lambda: (unmarked.kill(), unmarked.wait()))

        def here(distro, argv, timeout=30):  # wsl.run, on this system
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            if done.returncode:
                raise RuntimeError(done.stderr or f'exit {done.returncode}')
            return done.stdout
        with patch.object(wsl, 'run', side_effect=here):
            self.assertTrue(wsl.group_alive(DISTRO, 'runmark1'))  # no pid file: found by its marker alone
            self.assertTrue(wsl.kill(DISTRO, 'runmark1', force=False))
            child.wait(timeout=10)
            self.assertFalse(wsl.group_alive(DISTRO, 'runmark1'))
            self.assertFalse(wsl.kill(DISTRO, 'runmark1', force=False))
        self.assertIsNone(unmarked.poll())  # another run's marker is not this one's


class WslClientTests(DispatchCase):
    def setUp(self):
        super().setUp()
        # The fake client's native path is no Linux path in a distribution.
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND': ''})
        env.start()
        self.addCleanup(env.stop)

    def test_a_client_is_found_on_the_login_shells_path_then_in_vscode_server(self):
        with patch.object(wsl, 'which', return_value=None), \
             patch.object(wsl, 'bundled', return_value=['/home/me/.vscode-server/extensions/x/claude']):
            self.assertEqual(clients.binary(runners.CLAUDE_CODE, DISTRO), '/home/me/.vscode-server/extensions/x/claude')
        with patch.object(wsl, 'which', return_value='/usr/local/bin/claude'):
            self.assertEqual(clients.binary(runners.CLAUDE_CODE, DISTRO), '/usr/local/bin/claude')

    def test_a_linux_path_setting_names_the_client_in_the_distribution(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND': '/opt/claude'}), \
             patch.object(wsl, 'is_program', return_value=True):
            self.assertEqual(clients.binary(runners.CLAUDE_CODE, DISTRO), '/opt/claude')

    def test_a_set_path_that_is_missing_there_says_so(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND': '/opt/claude'}), \
             patch.object(wsl, 'is_program', return_value=False):
            self.assertIsNone(clients.binary(runners.CLAUDE_CODE, DISTRO))
            found = clients.detect(runners.CLAUDE_CODE, DISTRO)
        self.assertEqual(found['reason'], f'dispatch.claude_code.command names /opt/claude, which is not a program in {DISTRO}')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND': r'C:\tools\claude.exe'}), \
             patch.object(wsl, 'which', return_value=None), patch.object(wsl, 'bundled', return_value=[]):
            found = clients.detect(runners.CLAUDE_CODE, DISTRO)
        self.assertIn('not installed: no claude on PATH or in VS Code, and dispatch.claude_code.command', found['reason'])
        self.assertIn('is no Linux path', found['reason'])

    @unittest.skipIf(sys.platform == 'win32', 'runs the check with a POSIX shell, as the distribution does')
    def test_a_set_path_is_checked_inside_the_distribution_following_its_links(self):
        """Cursor's installer puts a link to an absolute Linux path on PATH,
        which the \\\\wsl.localhost share cannot follow: the check runs there."""
        import tempfile
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        target = root / 'versions' / 'cursor-agent'
        target.parent.mkdir()
        target.write_text('#!/bin/sh\n')
        target.chmod(0o755)
        link = root / 'agent'
        link.symlink_to(target)  # absolute, as Cursor's installer makes it
        plain = root / 'notes.txt'
        plain.write_text('')

        def call(distro, argv, timeout=30, cwd=None):
            done = subprocess.run(argv, capture_output=True, text=True, check=False)
            return done.returncode, done.stdout, done.stderr
        with patch.object(wsl, 'call', side_effect=call):
            self.assertTrue(wsl.is_program(DISTRO, str(link)))
            self.assertFalse(wsl.is_program(DISTRO, str(plain)))  # not executable
            self.assertFalse(wsl.is_program(DISTRO, str(root / 'gone')))
            with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(link)}):
                self.assertEqual(clients.binary(runners.CURSOR, DISTRO), str(link))

    def test_imprint_is_connected_when_the_distributions_profile_starts_it(self):
        with patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(wsl, 'read', return_value='{"mcpServers": {"imprint": {}}}'):
            self.assertTrue(clients.connected(runners.CLAUDE_CODE, DISTRO))
        with patch.object(wsl, 'home', return_value='/home/me'), patch.object(wsl, 'read', return_value=None):
            self.assertFalse(clients.connected(runners.CODEX, DISTRO))

    def test_clients_are_detected_per_distribution(self):
        def fake_run(distro, argv, timeout=30):
            return '9.9.9' if argv[-1] == '--version' else '--permission-mode auto --session-id --output-format'
        with patch.object(wsl, 'which', side_effect=lambda d, n: f'/usr/bin/{n}' if n == 'claude' else None), \
             patch.object(wsl, 'bundled', return_value=[]), patch.object(wsl, 'run', side_effect=fake_run), \
             patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(wsl, 'read', return_value='{"mcpServers": {"imprint": {}}}'):
            found = {c['client']: c for c in clients.detected(refresh=True, where=DISTRO)}
        self.assertTrue(found['claude-code']['available'])
        self.assertEqual(found['claude-code']['where'], DISTRO)
        self.assertIn('not installed', found['codex']['reason'])

    def test_clients_without_a_safe_unattended_mode_are_listed_in_a_distribution_too(self):
        """Cline installed inside WSL shows for that distribution, never startable (ADR 0222)."""
        def fake_run(distro, argv, timeout=30):
            return '9.9.9' if argv[-1] == '--version' else ''
        with patch.object(wsl, 'which', return_value=None), patch.object(wsl, 'bundled', return_value=[]), \
             patch.object(wsl, 'run', side_effect=fake_run), \
             patch.object(wsl, 'find', side_effect=lambda d, n, folders=(): '/home/me/.bun/bin/cline'
                          if n == 'cline' else None) as looked:
            found = {c['client']: c for c in clients.detected(refresh=True, where=DISTRO)}
        self.assertEqual(found['cline']['where'], DISTRO)
        self.assertEqual(found['cline']['binary'], '/home/me/.bun/bin/cline')
        self.assertFalse(found['cline']['available'])
        self.assertIn('no safe unattended mode', found['cline']['reason'])
        self.assertNotIn('openclaw', found)  # not installed there: not listed
        for call_ in looked.call_args_list:  # OpenCode's lookup, then each of these clients'
            self.assertIn('.opencode/bin', call_.args[2])
        self.assertNotIn('cline', clients.allowed(where=DISTRO))

    @unittest.skipUnless(sys.platform.startswith('linux'), "runs the distribution's script with this system's sh")
    def test_a_command_is_found_on_the_login_path_then_in_the_folders_installers_use(self):
        home = self.root / 'linux-home'
        for folder, name in (('.opencode/bin', 'opencode'), ('.nvm/versions/node/v22.11.0/bin', 'cline'),
                             ('.npm-global/bin', 'notrun')):
            target = home / folder / name
            target.parent.mkdir(parents=True)
            target.write_text('#!/bin/sh\n')
            target.chmod(0o755 if name != 'notrun' else 0o644)
        on_path = self.root / 'path'
        on_path.mkdir()
        (on_path / 'openclaw').write_text('#!/bin/sh\n')
        (on_path / 'openclaw').chmod(0o755)

        def here(distro, argv, timeout=30):  # wsl.run, on this system, with the distribution's home
            env = {'HOME': str(home), 'PATH': f'{on_path}:/usr/bin:/bin'}
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
            if done.returncode:
                raise RuntimeError(done.stderr or f'exit {done.returncode}')
            return done.stdout
        with patch.object(wsl, 'run', side_effect=here):
            self.assertEqual(wsl.find(DISTRO, 'opencode', runners.USER_BINS), f'{home}/.opencode/bin/opencode')
            self.assertEqual(wsl.find(DISTRO, 'cline', runners.USER_BINS), f'{home}/.nvm/versions/node/v22.11.0/bin/cline')
            self.assertEqual(wsl.find(DISTRO, 'openclaw', runners.USER_BINS), f'{on_path}/openclaw')
            self.assertIsNone(wsl.find(DISTRO, 'notrun', runners.USER_BINS))  # not executable
            self.assertIsNone(wsl.find(DISTRO, 'opencode'))  # not on PATH, and no folders given

    @unittest.skipUnless(sys.platform.startswith('linux'), "runs the distribution's script with this system's sh")
    def test_a_windows_program_on_a_distributions_path_is_not_its_own(self):
        """WSL puts Windows' PATH behind its own, and npm's opencode there is a script that starts Windows' Node."""
        for found, chosen in (('/mnt/c/Users/me/AppData/Roaming/npm/opencode', '/home/me/.bun/bin/opencode'), ('/usr/bin/opencode', '/usr/bin/opencode')):
            def here(distro, argv, timeout=30, found=found):
                script = argv[2].replace('command -v opencode', f'echo {found}').replace('[ -f "$f" ] && [ -x "$f" ]', 'true')
                return subprocess.run(['sh', '-c', script], capture_output=True, text=True, check=True, env={'HOME': '/home/me', 'PATH': '/usr/bin:/bin'}).stdout
            with patch.object(wsl, 'run', side_effect=here):
                self.assertEqual(wsl.find(DISTRO, 'opencode', ('.bun/bin',)), chosen)
                self.assertEqual(wsl.find(DISTRO, 'opencode'), None if found.startswith('/mnt/') else chosen)

    def test_the_distributions_in_use_are_read_from_mappings_without_starting_any(self):
        with patch.object(workspace_policy, 'mapped_roots', return_value=[FOLDER['path'], 'C:\\code\\app']), \
             patch('imprint.wsl_paths.running_distributions', return_value=[DISTRO]):
            self.assertEqual(folders.distributions(), [DISTRO])
        with patch.object(workspace_policy, 'mapped_roots', return_value=[FOLDER['path']]), \
             patch('imprint.wsl_paths.running_distributions', return_value=[]):
            self.assertEqual(folders.distributions(), [])


def _removes_only(distro, argv, timeout=None, cwd=None):
    """``wsl.call`` that answers a run temp folder's removal (ADR 0324) and, as
    without ``wsl.exe``, fails anything else."""
    if argv[:2] == ['sh', '-c'] and 'rm -rf' in argv[2]:
        return 0, '', ''
    raise RuntimeError('wsl.exe is not here')


class WslStartTests(DispatchCase):
    def setUp(self):
        super().setUp()
        # The ref guard reads the main checkout with Imprint's git, which on
        # Windows would reach wsl.exe through the Popen these tests record.
        for item in (patch.object(dispatched.refguard, 'snapshot',
                                  return_value={'path': FOLDER['path'], 'refs': {}, 'head': '', 'grafts': ''}),
                     patch.object(dispatched.refguard, 'check', return_value=[])):
            item.start()
            self.addCleanup(item.stop)

    def test_a_task_in_a_distribution_starts_its_client_there_and_stops_it_there(self):
        worktree = {'path': '/home/me/.imprint/worktrees/shop/T-1', 'cwd': '/home/me/.imprint/worktrees/shop/T-1',
                    'branch': 'task/1-x', 'base': 'dev', 'base_commit': 'a' * 40, 'tip': 'a' * 40, 'fresh': True,
                    'git_dir': '/home/me/code/shop/.git', 'created': True}
        started, prompts = {}, []
        real_popen = subprocess.Popen

        def popen(argv, **options):
            if argv[0] != 'wsl.exe':
                return real_popen(argv, **options)  # taskkill, which stopping uses on Windows
            started.update(argv=argv, env=options['env'], cwd=options['cwd'])
            return real_popen([sys.executable, '-c', 'import sys, time; sys.stdin.read(); time.sleep(30)'],
                              **{**options, 'cwd': None})

        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(worktrees.git, 'run', return_value='') as git_run, \
             patch.object(worktrees, 'prepare', return_value=worktree), \
             patch.object(clients, 'allowed', return_value=['claude-code']), \
             patch.object(clients, 'detected', return_value=[
                 {'client': 'claude-code', 'available': True, 'binary': '/home/me/bin/claude'}]), \
             patch.object(clients, 'binary', return_value='/home/me/bin/claude'), \
             patch.object(wsl, 'linux_path', return_value='/mnt/c/data/dispatch/r.last'), \
             patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(dispatched.subprocess, 'Popen', side_effect=popen), \
             patch.object(wsl, 'kill', return_value=True) as killed, \
             patch.object(wsl, 'group_alive', side_effect=[True, False, False]), \
             patch.object(wsl, 'call', side_effect=_removes_only) as called, \
             patch.object(wsl, 'run', return_value='') as ran, \
             patch.object(dispatched, 'prompt', side_effect=lambda *a, real=dispatched.prompt, **k:
                          prompts.append((k, real(*a, **k))) or prompts[-1][1]):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            session.stop('was stopped by the person')
            ended = session.step()

        # The session runs in Linux inside the distribution, and its prompt says so (ADR 0436).
        (asked, text), = prompts
        self.assertEqual(asked['distro'], DISTRO)
        device, = [line for line in text.splitlines() if line.startswith('- Device: ')]
        self.assertIn(f'WSL ({DISTRO})', device)
        # One worktree listing at start; the run's end may also ask for the base's remote (ADR 0329).
        self.assertEqual([c for c in git_run.call_args_list if c.args[1:2] == ('worktree',)],
                         [call(FOLDER['path'], 'worktree', 'list', '--porcelain', '-z')])
        self.assertEqual(started['argv'][:7], ['wsl.exe', '-d', DISTRO, '--cd', worktree['cwd'], '--exec', 'setsid'])
        self.assertIn('/home/me/bin/claude', started['argv'])
        self.assertIn('--session-id', started['argv'])
        self.assertIsNone(started['cwd'])  # a Linux folder is not one Windows can start in
        self.assertIn('IMPRINT_WORKSPACE', started['env']['WSLENV'])
        self.assertEqual(store.get(run['id'])['distro'], DISTRO)
        self.assertEqual(killed.call_args_list[0].args[:2], (DISTRO, run['id']))
        self.assertEqual(ended['outcome'], 'stopped')
        self.assertIn(['rm', '-f', f"/tmp/imprint-dispatch-{run['id']}.pid"], [c.args[1] for c in ran.call_args_list])
        first = next(e for e in tasks.history(self.task) if e['kind'] == 'checkpoint')
        self.assertIn(f'on this device in {DISTRO}', first['data']['text'])
        # Its temp folder is made in the distribution's home, set there only, and removed there (ADR 0324).
        temp = f"/home/me/.imprint/tmp/{run['id']}"
        self.assertIn(['mkdir', '-p', '-m', '700', '--', temp], [c.args[1] for c in ran.call_args_list])
        binary = started['argv'].index('/home/me/bin/claude')
        self.assertEqual(started['argv'][binary - 4:binary],
                         ['env', f'TMPDIR={temp}', f'TMP={temp}', f'TEMP={temp}'])
        self.assertEqual(started['argv'][started['argv'].index('--add-dir') + 1], temp)
        self.assertNotEqual(started['env'].get('TMP'), temp)  # wsl.exe itself keeps this system's
        self.assertNotIn('TMPDIR', started['env'].get('WSLENV', ''))
        removed = [c.args[1] for c in called.call_args_list if c.args[1][:2] == ['sh', '-c'] and 'rm -rf' in c.args[1][2]]
        self.assertEqual([argv[-1] for argv in removed], [temp])

    def test_cursor_cli_in_a_distribution_reads_its_own_settings_through_the_windows_folder(self):
        """Cursor CLI's run settings are written beside the run's log on this
        runtime and reach the client in the distribution as a Linux path
        (ADR 0247), built from the person's settings in the distribution."""
        import json
        worktree = {'path': '/home/me/.imprint/worktrees/shop/T-1', 'cwd': '/home/me/.imprint/worktrees/shop/T-1',
                    'branch': 'task/1-x', 'base': 'dev', 'base_commit': 'a' * 40, 'tip': 'a' * 40, 'fresh': True,
                    'git_dir': '/home/me/code/shop/.git', 'created': True}
        person = {'approvalMode': 'unrestricted', 'permissions': {'allow': [], 'deny': ['Shell(rm)']}}
        started = {}
        real_popen = subprocess.Popen

        def popen(argv, **options):
            if argv[0] != 'wsl.exe':
                return real_popen(argv, **options)
            run_id = argv[argv.index('setsid') + 5].rsplit('-', 1)[-1][:-len('.pid')]  # the pid file's name
            written = dispatched.client_dir_path(run_id) / 'cli-config.json'
            started.update(argv=argv, env=options['env'], config=json.loads(written.read_text()))
            return real_popen([sys.executable, '-c', 'import sys, time; sys.stdin.read(); time.sleep(30)'],
                              **{**options, 'cwd': None})

        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(worktrees.git, 'run', return_value='') as git_run, \
             patch.object(worktrees, 'prepare', return_value=worktree), \
             patch.object(clients, 'detected', return_value=[
                 {'client': 'cursor', 'available': True, 'binary': '/home/me/.local/bin/agent'}]), \
             patch.object(clients, 'binary', return_value='/home/me/.local/bin/agent'), \
             patch.object(runners.CURSOR.__class__, 'problem', return_value=None), \
             patch.object(wsl, 'linux_path', return_value='/mnt/c/data/dispatch/r.last'), \
             patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(wsl, 'read', side_effect=lambda d, p: json.dumps(person)
                          if p == '/home/me/.cursor/cli-config.json' else None), \
             patch.object(dispatched.subprocess, 'Popen', side_effect=popen), \
             patch.object(wsl, 'kill', return_value=True), \
             patch.object(wsl, 'group_alive', side_effect=[True, False, False]), \
             patch.object(wsl, 'call', side_effect=_removes_only), \
             patch.object(wsl, 'run', return_value=''):
            run, proc = dispatched.start(self.task, client='cursor')
            session = dispatched.Session(run, proc)
            session.stop('was stopped by the person')
            session.step()

        # One worktree listing at start; the run's end may also ask for the base's remote (ADR 0329).
        self.assertEqual([c for c in git_run.call_args_list if c.args[1:2] == ('worktree',)],
                         [call(FOLDER['path'], 'worktree', 'list', '--porcelain', '-z')])
        temp = f"/home/me/.imprint/tmp/{run['id']}"
        self.assertEqual(started['argv'][-9:], ['/home/me/.local/bin/agent', '-p', '--output-format', 'stream-json',
                                                '--sandbox', 'enabled', '--trust', '--add-dir', temp])
        self.assertEqual(started['env']['CURSOR_CONFIG_DIR'], '/mnt/c/data/dispatch/r.client')
        self.assertIn('CURSOR_CONFIG_DIR', started['env']['WSLENV'].split(':'))
        self.assertEqual(started['config']['approvalMode'], 'allowlist')
        self.assertEqual(started['config']['permissions'], {'allow': ['Mcp(imprint:*)'], 'deny': ['Shell(rm)']})
        self.assertFalse(dispatched.client_dir_path(run['id']).exists())  # gone with the run



def _allowed_by_place(here, there):
    """clients.allowed answering ``here`` for this system and ``there`` for the distribution."""
    return lambda refresh=False, where=None: list(there if where == DISTRO else here)


class WslChoiceTests(DispatchCase):
    """Clients are chosen where the project lives (T-k1f96, ADR 0222)."""

    def test_a_wsl_projects_worker_is_one_of_the_distributions_clients(self):
        from imprint.dispatch import loop
        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(clients, 'allowed', side_effect=_allowed_by_place(['codex'], ['claude-code'])):
            [chosen] = loop.candidates('default')
        self.assertEqual(chosen['client'], 'claude-code')

    def test_a_device_whose_clients_are_only_in_wsl_dispatches_that_distributions_projects(self):
        from imprint.dispatch import loop
        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(clients, 'allowed', side_effect=_allowed_by_place([], ['claude-code'])):
            self.assertEqual([c['client'] for c in loop.candidates('default')], ['claude-code'])

    def test_a_wsl_projects_reviewer_is_one_of_the_distributions_clients(self):
        from imprint.dispatch import loop
        worker = tasks.agent('conversation:w', client='claude-code')
        tasks.claim(self.task, actor=worker)
        tasks.move(self.task, 'review', actor=worker)
        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(clients, 'allowed', side_effect=_allowed_by_place(['claude-code'], ['claude-code', 'codex'])):
            [review] = loop.reviews('default')
        self.assertEqual(review['client'], 'codex')

    def test_start_refuses_a_client_not_available_where_the_project_lives(self):
        with patch.object(folders, 'resolve', return_value=FOLDER), \
             patch.object(clients, 'detected', return_value=[
                 {'client': 'claude-code', 'available': False, 'reason': 'this version lacks --permission-mode'}]):
            with self.assertRaises(LookupError) as refused:
                dispatched.start(self.task, client='claude-code')
        self.assertIn(f'Claude Code is not available in {DISTRO}', str(refused.exception))
        self.assertIsNone(tasks.get(self.task)['holder'])  # nothing was claimed
        self.assertEqual(store.recent(5), [])


if __name__ == '__main__':
    import unittest
    unittest.main()
