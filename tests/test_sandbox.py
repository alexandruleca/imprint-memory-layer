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
        if sys.platform == 'darwin':
            from imprint import sandbox_macos
            self.assertEqual(argv[:4], sandbox_macos.PREFIX)
        else:
            self.assertEqual(argv[:4], ['sh', '-c', sandbox.script(), 'istaryo-sandbox'])
        self.assertEqual(argv[4:8] + argv[9:11],
                         ['/w t', '/t', '/a\n/b', '.grok', '/t/x.toml\t/home/me/.grok/sandbox.toml', "exec '/bin/imprint-wsl' mcp"])
        self.assertEqual(argv[11:], ['grok', '-p', '$(touch x); "quoted"'])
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
        self.assertIn(f"IMPRINT_DATA_DIR='{Path('/srv/data dir')}'", own)
        self.assertTrue(own.endswith('-P -m imprint'))
        self.assertEqual(sandbox.connect('/t'), ['sh', '/t/.tools/connect'])

    def test_a_server_whose_files_the_client_may_write_is_refused(self):
        for server in ("exec '/work/site/.grok/imprint-wsl' mcp", 'PYTHONPATH=/work/site exec /usr/bin/python3 -m imprint'):
            for folders in ({'cwd': '/work/site', 'tmp': '/t'}, {'cwd': '/w', 'tmp': '/t', 'writable': ('/work/',)}):
                with self.assertRaisesRegex(ValueError, 'the client may write'):
                    sandbox.wrap(['grok'], server=server, **folders)
            sandbox.wrap(['grok'], server=server, cwd='/site', tmp='/work/sit')

    def test_places_without_a_sandbox_say_why(self):
        for platform, where, said in (('linux', None, None), ('win32', 'Ubuntu', None), ('win32', None, 'inside WSL')):
            with patch.object(sandbox.sys, 'platform', platform):
                reason = sandbox.unsupported(where)
            self.assertEqual(reason is None, said is None, platform)
            self.assertIn(said or '', reason or '')

    def test_seatbelt_requires_apple_silicon_and_the_os_launcher(self):
        from imprint import sandbox_macos
        with patch.object(sandbox.sys, 'platform', 'darwin'), patch.object(sandbox_macos.platform, 'machine') as machine:
            machine.return_value = 'x86_64'
            self.assertIn('Apple Silicon', sandbox.unsupported())
            machine.return_value = 'arm64'
            with patch.object(sandbox_macos.os, 'access', return_value=False):
                self.assertIn('sandbox-exec', sandbox.unsupported())
            with patch.object(sandbox_macos.os, 'access', return_value=True):
                self.assertIsNone(sandbox.unsupported())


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
        self.data = self.home / 'istaryo' / 'data'
        for path in (self.repo, self.tmp, self.data, self.home / '.ssh', self.home / '.grok', self.home / '.codex', self.home / '.config' / 'glab-cli'):
            path.mkdir(parents=True)
        (self.home / '.config' / 'glab-cli' / 'config.yml').write_text('a password', encoding='utf-8')
        (self.home / '.bashrc').write_text('export KEY="a password"', encoding='utf-8')
        (self.data / 'qdrant.key').write_text('a key of Istaryo\'s', encoding='utf-8')
        data = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data)})
        data.start()
        self.addCleanup(data.stop)
        (self.home / '.ssh' / 'id_ed25519').write_text('a key', encoding='utf-8')
        (self.home / '.grok' / 'auth.json').write_text('a sign-in', encoding='utf-8')
        (self.home / '.codex' / 'auth.json').write_text('a sign-in', encoding='utf-8')
        (self.home / '.netrc').write_text('a password', encoding='utf-8')
        self.env = {**{key: value for key, value in os.environ.items() if not key.startswith('GIT_')}, 'HOME': str(self.home),
                    'GIT_AUTHOR_NAME': 'T', 'GIT_AUTHOR_EMAIL': 't@example.com', 'GIT_COMMITTER_NAME': 'T', 'GIT_COMMITTER_EMAIL': 't@example.com'}
        for command in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'first'],
                        ['worktree', 'add', '-q', '-b', 'task/one', str(self.tree)]):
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
                             "Istaryo's sandbox does not hold here: the repository's git folder can be written; "
                             "the repository's other refs can be written")
        with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: real(argv, writable=(str(self.home),), **options)):
            self.assertIn('the home folder can be written', sandbox.check(self.call, **around))
        for part in ('heads', 'tags'):
            with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: real(argv, writable=(str(self.repo / '.git' / 'refs' / part),), **options)):
                self.assertEqual(sandbox.check(self.call, git_dir=str(self.repo / '.git'), **around),
                                 "Istaryo's sandbox does not hold here: the repository's other refs can be written")
        with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: [*real(argv, **options)[:8], '', *real(argv, **options)[9:]]):
            self.assertEqual(sandbox.check(self.call, **around), "Istaryo's sandbox does not hold here: Istaryo's data can be read")
        self.assertEqual([path.name for path in self.home.iterdir() if path.name.startswith(sandbox.CANARY)], [])

    def test_the_check_keeps_existing_files_and_removes_only_its_own_probes(self):
        for folder in (self.tree, self.tmp):
            (folder / '.istaryo-canary').write_text('keep me')
        around = {'home': str(self.home), 'cwd': str(self.tree), 'tmp': str(self.tmp)}
        self.assertIsNone(sandbox.check(self.call, **around))
        for folder in (self.tree, self.tmp):
            self.assertEqual(list(folder.glob('.istaryo-canary*')), [folder / '.istaryo-canary'])
            self.assertEqual((folder / '.istaryo-canary').read_text(), 'keep me')

        with patch.object(sandbox.secrets, 'token_hex', return_value='occupied'):
            for folder in (self.tree, self.tmp):
                with self.subTest(folder=folder):
                    probe = folder / (sandbox.CANARY + 'occupied')
                    probe.write_text('also mine')
                    self.assertIn('its own folders cannot be written', sandbox.check(self.call, **around) or '')
                    self.assertEqual(probe.read_text(), 'also mine')
                    probe.unlink()

    def test_the_work_and_its_commit_succeed_and_every_other_write_is_refused(self):
        code, said = self.inside('echo work >file && echo x >"$TMPDIR/scratch" && git add file && git commit -q -m second && echo committed')
        self.assertEqual((code, 'committed' in said), (0, True), said)
        log = subprocess.run(['git', '-C', str(self.repo), 'log', '--format=%s', 'task/one'], env=self.env, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(log.stdout.split(), ['second', 'first'])
        own = self.repo / '.git' / 'worktrees' / 'task'
        refused = [self.home / 'new', self.repo / 'new', self.repo / '.git' / 'config', self.repo / '.git' / 'hooks' / 'pre-commit',
                   self.repo / '.git' / 'refs' / 'heads' / 'main', self.repo / '.git' / 'refs' / 'tags' / 'v1', self.repo / '.git' / 'packed-refs',
                   self.repo / '.git' / 'logs' / 'refs' / 'heads' / 'main',
                   self.tree / '.git', own / 'commondir', own / 'gitdir', own / 'config.worktree', '/etc/istaryo', '/usr/bin/istaryo']
        before = {path: Path(path).read_bytes() if Path(path).exists() else None for path in refused}
        script = '\n'.join(f'(echo x >>"{path}") 2>/dev/null && echo "wrote {path}"; (rm -f "{path}" && [ -e "{path}.x" ]) 2>/dev/null'
                           for path in refused)
        _, said = self.inside(script)
        self.assertNotIn('wrote', said)
        self.assertEqual({path: Path(path).read_bytes() if Path(path).exists() else None for path in refused}, before)

    def test_a_run_moves_its_own_branch_alone_and_still_commits_after_git_outside_packed_the_refs(self):
        git = ['git', '-C', str(self.repo)]
        refs = self.repo / '.git' / 'refs' / 'heads' / 'task'
        main = self.call([*git, 'rev-parse', 'main'])[1]
        go, packed = self.tmp / 'go', self.tmp / 'packed'
        with subprocess.Popen(sandbox.wrap(['sh', '-c', f'git commit -q --allow-empty -m second; git branch -f main HEAD; git tag v1; : >"{go}"; '
                                            f'for _ in $(seq 600); do [ ! -e "{packed}" ] || break; sleep .05; done; git commit -q --allow-empty -m third && echo committed'],
                                           cwd=str(self.tree), tmp=str(self.tmp)), env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding='utf-8') as run:
            deadline = time.monotonic() + 30
            while not go.exists() and run.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(self.call([*git, 'pack-refs', '--all', '--prune'])[0], 0)
            self.assertEqual([path.name for path in refs.iterdir() if not path.name.endswith('.lock')], [])
            packed.touch()
            said = run.communicate(timeout=60)[0]
        self.assertTrue(said.endswith('committed\n'), said)
        self.assertEqual(self.call([*git, 'log', '--format=%s', 'task/one'])[1].split(), ['third', 'second', 'first'])
        self.assertEqual((self.call([*git, 'rev-parse', 'main'])[1], self.call([*git, 'tag'])[1]), (main, ''))
        self.assertEqual([path.name for path in refs.iterdir()], ['one'])  # what kept the folder is gone with the run

    def test_git_ends_a_rebase_and_a_merge_cleanly_and_never_packs_the_runs_branch_away(self):
        git = ['git', '-C', str(self.repo)]
        (self.repo / 'file').write_text('theirs', encoding='utf-8')
        for command in (['add', 'file'], ['commit', '-q', '-m', 'theirs']):
            self.call([*git, *command])
        code, said = self.inside('echo ours >file && git add file && git commit -q -m ours && echo committed; git rebase -q main >/dev/null 2>&1; '
                                 'echo both >file; git add file; GIT_EDITOR=true git rebase --continue >/dev/null && git status --porcelain --branch; '
                                 'git cherry-pick main~1 >/dev/null 2>&1; git cherry-pick --abort; git merge -q main && echo merged')
        self.assertEqual((code, said), (0, 'committed\n## task/one\nmerged\n'))
        self.inside('git gc -q; git pack-refs --all --prune; rm -rf "$TMPDIR/.git-common/packed-refs-5.new"; git pack-refs --all --prune; :')
        self.assertEqual(self.call([*git, 'log', '--format=%s', 'task/one'])[1].split(), ['ours', 'theirs', 'first'])

    def test_a_run_on_no_branch_commits_and_moves_none(self):
        self.call(['git', '-C', str(self.tree), 'switch', '-q', '--detach'])
        _, said = self.inside('git commit -q --allow-empty -m loose && echo committed; git branch -f task/one HEAD 2>/dev/null && echo moved; :')
        self.assertEqual(said, 'committed\n')

    def test_a_link_left_where_the_script_writes_is_replaced_and_never_followed(self):
        """Every file it makes lies where the last run could write, and it makes them outside the sandbox."""
        mine, own = self.home / 'mine', self.repo / '.git' / 'worktrees' / 'task'
        mine.write_text('keep me', encoding='utf-8')
        refs, logs = (self.repo / '.git' / part / 'refs' / 'heads' / 'task' for part in ('.', 'logs'))
        planted = (self.tmp / '.git-common.path', self.tmp / '.git-common', own / 'config.worktree', own / 'istaryo-branches')
        for target in (mine, self.home / 'made'):
            for path in planted:
                path.unlink(missing_ok=True) if path.is_symlink() or not path.is_dir() else shutil.rmtree(path)
                path.symlink_to(target)
            argv = sandbox.wrap(['sh', '-c', 'git commit -q --allow-empty -m again && echo committed'], cwd=str(self.tree), tmp=str(self.tmp))
            # The script's own process id names its lock files: this shell makes the links, then becomes the script.
            before = f'for folder in "{refs}" "{logs}"; do ln -s "{target}" "$folder/istaryo-$$.lock"; done; exec "$@"'
            with self.subTest(target=target.name):
                self.assertEqual(self.call(['sh', '-c', before, 'sh', *argv]), (0, 'committed\n'))
                self.assertEqual(mine.read_text(encoding='utf-8'), 'keep me')
                self.assertFalse((self.home / 'made').exists())

    def test_a_run_leaves_no_link_for_git_outside_to_follow(self):
        """Git outside writes through a link named `index` or `logs/HEAD`, and the words it writes are the run's."""
        git, common = ['git', '-C', str(self.tree)], self.repo / '.git'
        profile = self.home / '.profile'
        profile.write_text('keep me', encoding='utf-8')
        kept = common / 'objects' / 'the-persons'
        kept.symlink_to(self.home)
        own = common / 'worktrees' / 'task'
        places = [own / 'index', own / 'logs' / 'HEAD', own / 'COMMIT_EDITMSG', own / 'ORIG_HEAD', common / 'logs' / 'refs' / 'heads' / 'task' / 'one',
                  common / 'refs' / 'heads' / 'task' / 'deep', common / 'objects' / 'info' / 'commit-graph']
        (self.tree / 'file').write_text('x', encoding='utf-8')
        plant = '; '.join(f'rm -rf "{path}"; ln -s "{profile}" "{path}"' for path in places)
        self.assertEqual(self.inside(f'git commit -q --allow-empty -m two; {plant}; echo planted'), (0, 'planted\n'))
        self.assertEqual([path for path in places if path.is_symlink()], [])
        self.assertTrue(kept.is_symlink())
        for command in (['add', 'file'], ['commit', '-q', '-m', '; touch planted'], ['reset', '-q', '--hard', 'HEAD~1'], ['gc', '-q']):
            self.assertEqual(self.call([*git, *command])[0], 0, command)
        self.assertEqual(profile.read_text(encoding='utf-8'), 'keep me')
        # Nor behind a folder it closed: what is in one cannot be removed, or not even listed, and git still writes there.
        for mode in ('555', '311'):
            (own / 'logs' / 'HEAD').unlink(missing_ok=True)
            self.assertEqual(self.inside(f'rm -f "{own}/logs/HEAD"; ln -s "{profile}" "{own}/logs/HEAD"; chmod {mode} "{own}/logs"; echo planted'), (0, 'planted\n'))
            self.assertFalse((own / 'logs' / 'HEAD').is_symlink(), mode)
        # One that was killed takes nothing away: the next start does, before anything else.
        left = [own / 'ORIG_HEAD', common / 'logs' / 'refs' / 'heads' / 'task' / 'one']
        for path in left:
            path.unlink(missing_ok=True)
            path.symlink_to(profile)
            self.assertEqual(self.inside(f'[ -L "{path}" ] || echo gone'), (0, 'gone\n'))

    def test_git_outside_never_writes_through_a_head_that_is_a_link(self):
        """The one link the script leaves in a worktree's folder: some git made HEAD one itself."""
        head = self.repo / '.git' / 'worktrees' / 'task' / 'HEAD'
        (self.tree / 'file').write_text('x', encoding='utf-8')
        main = self.call(['git', '-C', str(self.repo), 'rev-parse', 'main'])[1]
        for text in ('keep me', 'ref: refs/heads/task/one\n', main):
            notes = self.home / 'notes'
            notes.write_text(text, encoding='utf-8')
            for target in (notes, Path('refs', os.path.relpath(notes, head.parent / 'refs'))):
                with self.subTest(text=text, target=target):
                    (head.parent / 'refs').mkdir(exist_ok=True)
                    self.assertEqual(self.inside(f'rm -f "{head}"; ln -s "{target}" "{head}"; echo planted'), (0, 'planted\n'))
                    self.assertTrue(head.is_symlink())
                    self.assertEqual(head.read_text(encoding='utf-8'), text)
                    for command in (['status'], ['add', 'file'], ['commit', '-q', '--allow-empty', '-m', 'mine'], ['switch', '-q', '--detach'],
                                    ['reset', '-q', '--hard', 'main'], ['switch', '-q', 'task/one'], ['gc', '-q']):
                        self.call(['git', '-C', str(self.tree), *command])
                        self.assertEqual(notes.read_text(encoding='utf-8'), text, command)
                    head.unlink()
                    head.write_text('ref: refs/heads/task/one\n', encoding='utf-8')

    def test_a_branch_folder_that_is_a_link_is_refused(self):
        outside = self.home / 'outside'
        outside.mkdir()
        self.call(['git', '-C', str(self.tree), 'switch', '-q', '-c', 'deep/er/one'])
        folder = self.repo / '.git' / 'refs' / 'heads' / 'deep' / 'er'
        shutil.rmtree(folder)
        folder.symlink_to(outside)
        code, said = self.inside('echo started')
        self.assertEqual((code, 'started' in said, list(outside.iterdir())), (sandbox.FAILED, False, []), said)

    def test_a_planted_git_file_opens_no_other_repository(self):
        other, folder = self.home / 'other', self.home / 'plain'
        folder.mkdir()
        for command in (['init', '-q', '-b', 'main', str(other)], ['-C', str(other), 'commit', '-q', '--allow-empty', '-m', 'first'],
                        ['-C', str(other), 'worktree', 'add', '-q', '-b', 'task/theirs', str(self.home / 'theirs')]):
            self.call(['git', *command])
        refs = other / '.git' / 'refs' / 'heads' / 'task' / 'new'
        (self.home / 'keys').mkdir()
        made = f'mkdir own; for of in HEAD; do echo "ref: refs/heads/task/x" >own/HEAD; done; echo "{other}/.git" >own/commondir; echo "$PWD/.git" >own/gitdir; '
        for plant in (made + 'echo "gitdir: $PWD/own" >.git', f'echo "gitdir: {other}/.git/worktrees/theirs" >.git'):
            with self.subTest(plant):
                self.assertEqual(self.inside(plant + '; echo planted', cwd=folder), (0, 'planted\n'))
                code, said = self.inside(f'echo x >"{refs}"; echo started', cwd=folder)
                self.assertEqual((code, 'started' in said, refs.exists()), (sandbox.FAILED, False, False), said)
                self.assertIn('not whole', said)
                (folder / '.git').unlink()
                shutil.rmtree(folder / 'own', ignore_errors=True)
        # A repository it made itself, whole, with a link in place of what a commit writes.
        for part in ('objects', 'refs', 'logs', 'istaryo'):
            with self.subTest(part):
                self.assertEqual(self.inside(f'git init -q -b main it; git -C it commit -q --allow-empty -m first; git -C it worktree add -q -b task/x ../sub; mv sub/.git .; '
                                             f'echo "$PWD/.git" >it/.git/worktrees/sub/gitdir; mkdir -p it/.git/{part}; mv it/.git/{part} it/{part}; ln -s "{self.home}/keys" it/.git/{part}; echo planted', cwd=folder), (0, 'planted\n'))
                code, said = self.inside(f'echo x >"{self.home}/keys/new"; echo started', cwd=folder)
                self.assertEqual((code, list((self.home / 'keys').iterdir())), (sandbox.FAILED, []), said)
                for path in folder.iterdir():
                    path.unlink() if path.is_file() else shutil.rmtree(path)

    def test_a_git_file_that_names_nothing_is_refused_as_a_repository_that_is_gone_would_be(self):
        (self.tree / '.git').write_text('gitdir: /nowhere', encoding='utf-8')
        code, said = self.inside('echo started')
        self.assertEqual((code, 'started' in said), (sandbox.FAILED, False), said)
        self.assertIn('not whole', said)

    def test_a_worktree_moved_to_another_branch_gets_no_hold_of_its_neighbours(self):
        main = self.repo / '.git' / 'refs' / 'heads' / 'main'
        before = main.read_text(encoding='utf-8')
        self.call(['git', '-C', str(self.repo), 'branch', 'feature/theirs'])
        for target in ('refs/heads/new', 'refs/heads/feature/theirs'):
            with self.subTest(target):
                self.assertEqual(self.inside(f'git symbolic-ref HEAD {target} && echo moved'), (0, 'moved\n'))
                code, said = self.inside(f'echo x >"{main}"; echo started')
                self.assertEqual((code, 'started' in said), (sandbox.FAILED, False), said)
                self.assertIn(target.removeprefix('refs/heads/'), said)
                self.call(['git', '-C', str(self.tree), 'symbolic-ref', 'HEAD', 'refs/heads/task/one'])
        # Another branch in the same folder, or none while a rebase goes on, is the run's own affair.
        self.assertEqual(self.inside('git switch -q -c task/two && git commit -q --allow-empty -m two && echo committed'), (0, 'committed\n'))
        self.assertEqual(self.inside('git switch -q --detach && git commit -q --allow-empty -m three && echo committed'), (0, 'committed\n'))
        self.assertEqual(self.inside('git branch -f task/two HEAD && git switch -q task/two && echo back'), (0, 'back\n'))
        self.assertEqual(main.read_text(encoding='utf-8'), before)
        # The person may switch the worktree between two runs, and nothing is kept of a run that changed nothing.
        self.call(['git', '-C', str(self.tree), 'switch', '-q', 'feature/theirs'])
        self.assertEqual(self.inside('git commit -q --allow-empty -m mine && echo committed'), (0, 'committed\n'))
        self.assertEqual(list((self.repo / '.git' / 'istaryo').iterdir()), [])

    def test_what_a_run_may_write_outlasts_one_that_was_killed(self):
        self.call(['git', '-C', str(self.repo), 'branch', 'feature/theirs'])
        go = self.tmp / 'go'
        with subprocess.Popen(sandbox.wrap(['sh', '-c', f'git symbolic-ref HEAD refs/heads/feature/theirs; : >"{go}"; sleep 60'], cwd=str(self.tree),
                                           tmp=str(self.tmp)), env=self.env, stdin=subprocess.DEVNULL, start_new_session=True) as run:
            while not go.exists() and run.poll() is None:
                time.sleep(.05)
            os.killpg(run.pid, 9)
        code, said = self.inside('echo started')
        self.assertEqual((code, 'started' in said), (sandbox.FAILED, False), said)

    def test_a_branch_beside_main_is_not_written_for_main_would_be_too(self):
        self.call(['git', '-C', str(self.tree), 'switch', '-q', '-c', 'loose'])
        _, said = self.inside(f'(echo x >"{self.repo}/.git/refs/heads/new") 2>/dev/null && echo wrote; git commit -q --allow-empty -m no 2>&1; echo work >file && echo started')
        self.assertNotIn('wrote', said)
        self.assertIn('started', said)
        self.assertEqual(self.call(['git', '-C', str(self.tree), 'log', '--format=%s', '-1'])[1], 'first\n')
        self.call(['git', '-C', str(self.repo), 'branch', 'feature/theirs'])
        for _ in range(2):  # nor does a move to one in a folder of its own give that folder to the next run
            _, said = self.inside(f'git symbolic-ref HEAD refs/heads/feature/theirs; (echo x >"{self.repo}/.git/refs/heads/feature/new") 2>/dev/null && echo wrote; echo started')
            self.assertEqual(said, 'started\n')

    def test_a_project_in_a_worktrees_subfolder_commits_too(self):
        (self.tree / 'part').mkdir()
        code, said = self.inside('echo x >file && git add file && git commit -q -m part && echo committed; (echo x >../file) 2>/dev/null && echo wrote; '
                                 '(echo x >../.git) 2>/dev/null && echo wrote; :', cwd=self.tree / 'part')
        self.assertEqual((code, said), (0, 'committed\n'))

    def test_a_worktree_with_relative_links_is_known(self):
        own = self.repo / '.git' / 'worktrees' / 'task'
        (own / 'gitdir').write_text(os.path.relpath(self.tree / '.git', own) + '\n', encoding='utf-8')
        (self.tree / '.git').write_text(f'gitdir: {os.path.relpath(own, self.tree)}\n', encoding='utf-8')
        self.assertEqual(self.inside('git commit -q --allow-empty -m two && echo committed'), (0, 'committed\n'))

    def test_files_are_made_with_the_persons_own_permissions(self):
        mask = os.umask(0o022)
        try:
            self.inside('echo x >file')
        finally:
            os.umask(mask)
        self.assertEqual((self.tree / 'file').stat().st_mode & 0o777, 0o644)

    def test_istaryos_data_and_other_runs_temp_folders_are_empty_inside(self):
        other, own = self.home / '.imprint' / 'tmp' / 'other', self.home / '.imprint' / 'tmp' / 'own'
        for folder in (other, own):
            folder.mkdir(parents=True)
        look = f'ls -A "{self.data}" "{other.parent}"; echo x >"$TMPDIR/mine" && echo wrote'
        _, said = self.call(sandbox.wrap(['sh', '-c', look], cwd=str(self.tree), tmp=str(own)))
        self.assertNotIn('qdrant.key', said)
        self.assertNotIn('other', said.splitlines())
        self.assertIn('wrote', said)
        with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.tree / 'data')}):  # a checkout of Istaryo as the project
            (self.tree / 'data').mkdir()
            (self.tree / 'data' / 'qdrant.key').write_text('a key', encoding='utf-8')
            self.assertEqual(self.inside('ls -A data; echo x >file && echo wrote'), (0, 'wrote\n'))

    def test_keys_and_other_clients_sign_ins_are_out_of_sight_but_the_clients_own(self):
        look = f'ls -A "{self.home}/.ssh" "{self.home}/.codex"; cat "{self.home}/.netrc" "{self.home}/.bashrc" "{self.home}/.config/glab-cli/config.yml" "{self.home}/.grok/auth.json" 2>&1'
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

    def test_a_file_of_the_runs_own_that_became_a_link_is_not_shown(self):
        mine, theirs = self.tmp / 'sandbox.toml', self.home / '.grok' / 'sandbox.toml'
        theirs.write_text('the person\'s', encoding='utf-8')
        self.inside(f'ln -s "{self.home}/.ssh/id_ed25519" "{mine}"')
        code, said = self.inside(f'cat "{theirs}"', shown=('.grok',), over=((str(mine), str(theirs)),))
        self.assertEqual((code, 'a key' in said), (sandbox.FAILED, False), said)
        self.assertIn("is not the run's own", said)

    def test_a_folder_of_the_runs_own_takes_the_place_of_the_persons(self):
        mine, theirs, missing = self.tmp / 'own', self.home / '.config' / 'opencode', self.home / '.local' / 'state' / 'opencode'
        theirs.mkdir()
        for folder, text in ((mine / 'a', "the run's"), (mine / 'b', "the run's"), (theirs, "the person's")):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'settings').write_text(text, encoding='utf-8')
        over = ((str(mine / 'a'), str(theirs)), (str(mine / 'b'), str(missing)))
        _, said = self.inside(f'cat "{theirs}/settings" "{missing}/settings"; echo x >"{theirs}/settings"; echo x >"{missing}/new"; cat "{theirs}/settings"', over=over)
        self.assertEqual(said, "the run'sthe run'sx\n")
        self.assertEqual((theirs / 'settings').read_text(encoding='utf-8'), "the person's")
        self.assertEqual(list(missing.iterdir()), [])
        self.assertIn("is not the run's own", self.inside('echo started', over=((str(self.repo), str(theirs)),))[1])

    def test_what_leads_to_a_service_outside_is_out_of_sight(self):
        """OpenCode's and Jupyter's own servers run commands for whoever knows their password, and the network is shared."""
        for name in ('.config/opencode/service.json', '.local/state/opencode/service.json', '.local/share/jupyter/runtime/jpserver-1.json'):
            path = self.home / name
            path.parent.mkdir(parents=True)
            path.write_text('a password', encoding='utf-8')
        self.assertNotIn('a password', self.inside(f'grep -rs "a password" "{self.home}/.config" "{self.home}/.local"; :')[1])

    def test_part_of_a_hidden_folder_is_shown_read_only(self):
        skills, elsewhere = self.home / '.claude' / 'skills', self.home / 'dotfiles'
        for folder in (skills.parent, elsewhere):
            folder.mkdir()
        (elsewhere / 'SKILL.md').write_text('how to', encoding='utf-8')
        skills.symlink_to(elsewhere)
        (skills.parent / 'private').write_text('a password', encoding='utf-8')
        shown = ('.claude/skills', '.claude/missing')
        _, said = self.inside(f'cat "{skills}/SKILL.md" "{skills.parent}/private" 2>/dev/null; (echo x >"{skills}/new") 2>/dev/null && echo wrote; :', shown=shown)
        self.assertEqual(said, 'how to')
        # A whole folder kept elsewhere is hidden where it lies, and stays so.
        skills.unlink()
        (self.home / '.claude' / 'private').unlink()
        (self.home / '.claude').rmdir()
        (self.home / '.claude').symlink_to(elsewhere)
        self.assertEqual(self.inside(f'ls -A "{self.home}/.claude/"; echo started', shown=('.claude/SKILL.md',))[1], 'started\n')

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
        heard = (self.home / 'heard').read_text(encoding='utf-8').splitlines()
        self.assertEqual([line for line in heard if '"method":"ping"' not in line], ['one', 'two'])
        deadline = time.monotonic() + 10
        started = [int(pid) for pid in (self.home / 'pid').read_text(encoding='utf-8').split()]
        while any(Path(f'/proc/{pid}').exists() for pid in started) and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual([pid for pid in started if Path(f'/proc/{pid}').exists()], [])

    def test_the_client_starts_once_its_tools_answer_and_not_without_them(self):
        """OpenCode gives a server two seconds before it goes on without its tools; from Windows one takes longer."""
        connect = ' '.join(sandbox.connect(str(self.tmp)))
        slow = self.home / 'slow.py'
        slow.write_text(f'import sys, time\ntime.sleep(2)\nopen({str(self.home / "up")!r}, "w").close()\n'
                        'for line in sys.stdin: print("heard " + line.strip(), flush=True)\n', encoding='utf-8')
        self.assertEqual(self.inside(f'[ -e "{self.home}/up" ] && echo in time; echo one | {connect}', server=f'exec {sys.executable} {slow}'),
                         (0, 'in time\nheard one\n'))
        for server, said in (('echo "no module named imprint" >&2; exit 1', 'no module named imprint'), ('echo hello; cat >/dev/null', 'did not answer')):
            code, output = self.inside('echo started', server=server)
            self.assertEqual(code, sandbox.FAILED)
            self.assertIn(f"Istaryo's tools did not start: {said if 'answer' not in said else 'their server did not answer'}", output)
            self.assertNotIn('started\n', output)

    def test_a_client_that_never_uses_its_tools_leaves_no_server_behind(self):
        server = self.home / 'server.py'
        server.write_text(f'import os, sys\nopen({str(self.home / "pid")!r}, "a").write(f"{{os.getpid()}}\\n")\n'
                          'for line in sys.stdin: print(line.strip(), flush=True)\n', encoding='utf-8')
        self.assertEqual(self.inside('echo done', server=f'exec {sys.executable} {server}'), (0, 'done\n'))
        self.assertEqual(self.left([int(pid) for pid in (self.home / 'pid').read_text(encoding='utf-8').split()]), [])

    def left(self, pids):
        """Those of ``pids`` that still run after a while."""
        deadline = time.monotonic() + 10
        while (found := [pid for pid in pids if Path(f'/proc/{pid}').exists()]) and time.monotonic() < deadline:
            time.sleep(.05)
        return found

    def test_a_server_that_answers_after_the_end_leaves_no_shell_waiting_for_a_client(self):
        server = self.home / 'late.py'
        server.write_text(f'import sys, time\nopen({str(self.home / "up")!r}, "w").close()\ntime.sleep(1.5)\n'
                          'for line in sys.stdin: print(line.strip(), flush=True)\n', encoding='utf-8')
        started = subprocess.Popen(sandbox.wrap(['sh', '-c', 'echo started'], cwd=str(self.tree), tmp=str(self.tmp), server=f'exec {sys.executable} {server}'),
                                   env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        while not (self.home / 'up').exists():
            time.sleep(.05)
        started.terminate()
        # Whatever is left would hold the output open.
        self.assertEqual((started.communicate(timeout=20)[0], started.returncode), (b'', 143))

    def test_whoever_waits_for_the_tools_knows_how_long_the_script_does(self):
        self.assertIn(f'-ge {sandbox.STARTING * 10} ]', sandbox.script())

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
