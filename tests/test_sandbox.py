"""Istaryo's own sandbox: its command line, what its check says, and the real thing where bubblewrap runs."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import sandbox


def _runs() -> bool:
    """Whether bubblewrap makes its namespaces here: some systems have it and forbid that."""
    if not sys.platform.startswith('linux') or not shutil.which('bwrap'):
        return False
    return subprocess.run(['bwrap', '--unshare-pid', '--ro-bind', '/', '/', '--proc', '/proc', 'true'], capture_output=True).returncode == 0


class CommandLineTests(unittest.TestCase):
    def test_the_client_and_its_folders_are_arguments_never_shell_text(self):
        argv = sandbox.wrap(['grok', '-p', '$(touch x); "quoted"'], cwd='/w t', tmp='/t', writable=('/a', '/b'), shown=('.grok',),
                            over=(('/t/x.toml', '/home/me/.grok/sandbox.toml'),), server="exec '/bin/imprint-wsl' mcp")
        self.assertEqual(argv[:4], ['sh', '-c', sandbox.script(), 'istaryo-sandbox'])
        self.assertEqual(argv[4:10], ['/w t', '/t', '/a\n/b', '.grok', '/t/x.toml\t/home/me/.grok/sandbox.toml', "exec '/bin/imprint-wsl' mcp"])
        self.assertEqual(argv[10:], ['grok', '-p', '$(touch x); "quoted"'])
        self.assertTrue(sandbox.confined(argv))
        self.assertFalse(sandbox.confined(['grok', '-p', 'x']))
        self.assertFalse(sandbox.confined(['sh', '-c', 'exec "$@"', *argv[3:]]))

    def test_a_path_that_would_end_a_line_is_refused(self):
        for part in ('/w\n/home/me', '/w\tx'):
            with self.assertRaisesRegex(ValueError, 'line break or a tab'):
                sandbox.wrap(['grok'], cwd='/w', tmp='/t', writable=(part,))
        with self.assertRaisesRegex(ValueError, 'no command'):
            sandbox.wrap([], cwd='/w', tmp='/t')

    def test_the_script_is_small_enough_for_a_windows_command_line(self):
        self.assertLess(len(sandbox.script()), 12_000)
        self.assertNotIn('\n#', '\n' + sandbox.script())

    def test_the_server_it_joins_is_the_profiles_launcher_or_this_runtimes_own(self):
        self.assertEqual(sandbox.server_command("/home/me/it's/imprint-wsl"), """exec '/home/me/it'"'"'s/imprint-wsl' mcp""")
        with patch.dict(os.environ, {'IMPRINT_DATA_DIR': '/srv/data dir'}):
            own = sandbox.server_command()
        self.assertIn("IMPRINT_DATA_DIR='/srv/data dir'", own)
        self.assertTrue(own.endswith('-m imprint'))
        self.assertEqual(sandbox.connect('/t'), ['sh', '/t/.tools/connect'])

    def test_places_without_a_sandbox_say_why(self):
        for platform, where, said in (('linux', None, None), ('win32', 'Ubuntu', None), ('win32', None, 'inside WSL'), ('darwin', None, 'macOS')):
            with patch.object(sandbox.sys, 'platform', platform):
                reason = sandbox.unsupported(where)
            self.assertEqual(reason is None, said is None, platform)
            self.assertIn(said or '', reason or '')


class CheckTests(unittest.TestCase):
    def check(self, code, output):
        return sandbox.check(lambda argv: (code, output), home='/home/me', cwd='/w', tmp='/t')

    def test_only_a_run_that_found_nothing_open_holds(self):
        self.assertIsNone(self.check(0, 'held\n'))
        self.assertEqual(self.check(0, 'open: the home folder can be written\nopen: /run/WSL can be reached\nheld\n'),
                         "Istaryo's sandbox does not hold here: the home folder can be written; /run/WSL can be reached")
        self.assertEqual(self.check(0, 'closed: its own folders cannot be written\nheld'),
                         "Istaryo's sandbox does not hold here: its own folders cannot be written")
        for code, output in ((0, ''), (1, 'held'), (0, 'held\nsomething after it')):
            self.assertIn('cannot run here', self.check(code, output) or '')

    def test_a_sandbox_that_could_not_start_says_what_stopped_it(self):
        self.assertEqual(self.check(78, 'istaryo-sandbox: bubblewrap (bwrap) is not installed\n'),
                         "Istaryo's sandbox cannot run here: bubblewrap (bwrap) is not installed")
        self.assertIn('does not let bubblewrap make a user namespace', self.check(1, 'bwrap: setting up uid map: Permission denied\n'))

        def unreachable(argv):
            raise RuntimeError('the distribution did not answer')
        self.assertEqual(sandbox.check(unreachable, home='/home/me', cwd='/w', tmp='/t'),
                         "Istaryo's sandbox could not be checked: the distribution did not answer")


@unittest.skipUnless(_runs(), 'bubblewrap does not run here')
class RealSandboxTests(unittest.TestCase):
    """The script itself, with a home folder, a repository and a worktree of its own.

    They are under /var/tmp: the sandbox gives each run its own empty /tmp,
    so a refusal there would prove nothing."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir='/var/tmp')
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / 'home'
        self.repo, self.tree, self.tmp = self.home / 'repo', self.home / 'worktrees' / 'task', self.home / 'runs' / 'one'
        for path in (self.repo, self.tmp, self.home / '.ssh', self.home / '.grok', self.home / '.codex'):
            path.mkdir(parents=True)
        (self.home / '.ssh' / 'id_ed25519').write_text('a key', encoding='utf-8')
        (self.home / '.grok' / 'auth.json').write_text('a sign-in', encoding='utf-8')
        (self.home / '.codex' / 'auth.json').write_text('a sign-in', encoding='utf-8')
        (self.home / '.netrc').write_text('a password', encoding='utf-8')
        self.env = {**{key: value for key, value in os.environ.items() if not key.startswith('GIT_')}, 'HOME': str(self.home),
                    'GIT_AUTHOR_NAME': 'T', 'GIT_AUTHOR_EMAIL': 't@example.com', 'GIT_COMMITTER_NAME': 'T', 'GIT_COMMITTER_EMAIL': 't@example.com'}
        for command in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'first'],
                        ['worktree', 'add', '-q', '-b', 'task', str(self.tree)]):
            subprocess.run(['git', '-C', str(self.repo), *command], check=True, env=self.env, capture_output=True)

    def call(self, argv, **env):
        done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', stdin=subprocess.DEVNULL, env={**self.env, **env}, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def inside(self, script, *, cwd=None, env=None, **options):
        return self.call(sandbox.wrap(['sh', '-c', script], cwd=str(cwd or self.tree), tmp=str(self.tmp), **options), **(env or {}))

    def test_the_check_passes_here_and_fails_when_the_repository_is_writable(self):
        around = {'home': str(self.home), 'cwd': str(self.tree), 'tmp': str(self.tmp)}
        self.assertIsNone(sandbox.check(self.call, git_dir=str(self.repo / '.git'), **around))
        real = sandbox.wrap
        with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: real(argv, writable=(str(self.repo / '.git'),), **options)):
            self.assertEqual(sandbox.check(self.call, git_dir=str(self.repo / '.git'), **around),
                             "Istaryo's sandbox does not hold here: the repository's git folder can be written")
        with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: real(argv, writable=(str(self.home),), **options)):
            self.assertIn('the home folder can be written', sandbox.check(self.call, **around))
        self.assertEqual([path.name for path in self.home.iterdir() if path.name.startswith(sandbox.CANARY)], [])

    def test_the_work_and_its_commit_succeed_and_every_other_write_is_refused(self):
        code, said = self.inside('echo work >file && echo x >"$TMPDIR/scratch" && git add file && git commit -q -m second && echo committed')
        self.assertEqual((code, 'committed' in said), (0, True), said)
        log = subprocess.run(['git', '-C', str(self.repo), 'log', '--format=%s', 'task'], env=self.env, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(log.stdout.split(), ['second', 'first'])
        own = self.repo / '.git' / 'worktrees' / 'task'
        refused = [self.home / 'new', self.repo / 'new', self.repo / '.git' / 'config', self.repo / '.git' / 'hooks' / 'pre-commit',
                   self.tree / '.git', own / 'commondir', own / 'gitdir', own / 'config.worktree', '/etc/istaryo', '/usr/bin/istaryo']
        before = {path: Path(path).read_bytes() if Path(path).exists() else None for path in refused}
        script = '\n'.join(f'(echo x >>"{path}") 2>/dev/null && echo "wrote {path}"; (rm -f "{path}" && [ -e "{path}.x" ]) 2>/dev/null'
                           for path in refused)
        _, said = self.inside(script)
        self.assertNotIn('wrote', said)
        self.assertEqual({path: Path(path).read_bytes() if Path(path).exists() else None for path in refused}, before)

    def test_keys_and_other_clients_sign_ins_are_out_of_sight_but_the_clients_own(self):
        look = f'ls -A "{self.home}/.ssh" "{self.home}/.codex"; cat "{self.home}/.netrc" "{self.home}/.grok/auth.json" 2>&1'
        _, said = self.inside(look, shown=('.grok',))
        self.assertNotIn('id_ed25519', said)
        self.assertNotIn('a password', said)
        self.assertEqual(said.count('a sign-in'), 1)
        self.assertNotIn('auth.json', said.split('a sign-in')[0])
        self.assertNotIn('a sign-in', self.inside(look)[1])

    def test_sockets_that_run_commands_and_credentials_in_variables_are_gone(self):
        env = {'GITHUB_TOKEN': 'secret-1', 'SSH_AUTH_SOCK': '/run/agent', 'WSL_INTEROP': '/run/WSL/1_interop', 'XAI_API_KEY': 'the-clients-own'}
        _, said = self.inside('ls -A /run; echo --; env; for p in docker systemd-run; do "$p" ps >/dev/null 2>&1 && echo "ran $p"; done; :', env=env)
        shown = set(said.split('--')[0].split())
        self.assertLessEqual(shown, {'systemd', 'current-system'})
        for name in ('secret-1', 'SSH_AUTH_SOCK', 'WSL_INTEROP', 'ran '):
            self.assertNotIn(name, said)
        self.assertIn('the-clients-own', said)

    def test_a_file_shown_in_place_of_another_cannot_be_changed(self):
        mine, theirs = self.tmp / 'sandbox.toml', self.home / '.grok' / 'sandbox.toml'
        mine.write_text('the run\'s', encoding='utf-8')
        theirs.write_text('the person\'s', encoding='utf-8')
        _, said = self.inside(f'cat "{theirs}"; (echo x >>"{theirs}") 2>/dev/null && echo wrote', shown=('.grok',),
                              writable=(str(self.home / '.grok'),), over=((str(mine), str(theirs)),))
        self.assertEqual(said.strip(), "the run's")
        self.assertEqual(theirs.read_text(encoding='utf-8'), "the person's")

    def test_the_client_talks_to_the_server_outside_which_ends_with_the_run(self):
        server = self.home / 'server.py'
        server.write_text('import os, sys\n'
                          f'open({str(self.home / "pid")!r}, "a").write(f"{{os.getpid()}}\\n")\n'
                          'for line in sys.stdin:\n'
                          f'    open({str(self.home / "heard")!r}, "a").write(line)\n'
                          '    print("answer to " + line.strip(), flush=True)\n', encoding='utf-8')
        connect = ' '.join(sandbox.connect(str(self.tmp)))
        script = (f'echo one | {connect} | head -n 1; echo two | {connect} | head -n 1; '
                  f'(rm -f "{self.tmp}/.tools/out" && ln -s "{self.home}/.ssh/id_ed25519" "{self.tmp}/.tools/out") 2>/dev/null && echo replaced; :')
        code, said = self.inside(script, server=f'exec {sys.executable} {server}')
        self.assertEqual((code, said.split('\n')[:2]), (0, ['answer to one', 'answer to two']), said)
        self.assertNotIn('replaced', said)
        self.assertEqual((self.home / 'heard').read_text(encoding='utf-8'), 'one\ntwo\n')
        deadline = time.monotonic() + 10
        started = [int(pid) for pid in (self.home / 'pid').read_text(encoding='utf-8').split()]
        while any(Path(f'/proc/{pid}').exists() for pid in started) and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual([pid for pid in started if Path(f'/proc/{pid}').exists()], [])

    def test_the_clients_exit_code_comes_back(self):
        self.assertEqual(self.inside('exit 7')[0], 7)

    def test_without_bubblewrap_nothing_starts(self):
        tools = self.home / 'bin'
        tools.mkdir()
        for name in ('sh', 'readlink', 'git'):
            (tools / name).symlink_to(shutil.which(name))
        code, said = self.inside('echo started', env={'PATH': str(tools)})
        self.assertEqual((code, said.strip()), (sandbox.FAILED, 'istaryo-sandbox: bubblewrap (bwrap) is not installed'))


if __name__ == '__main__':
    unittest.main()
