"""Imprint's own git runs no hook that settings define (git 2.54 and later:
``hook.<name>.command`` run on ``hook.<name>.event``), whichever scope
defines it, and none of a repository on this machine it pushes to (ADR 0397)."""

import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation
from imprint.dispatch import git

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def _git_version() -> tuple[int, int]:
    try:
        out = subprocess.run(['git', 'version'], capture_output=True, text=True, check=False).stdout
    except FileNotFoundError:
        return (0, 0)
    match = re.search(r'(\d+)\.(\d+)', out)
    return (int(match[1]), int(match[2])) if match else (0, 0)


VERSION = _git_version()
NO_CONFIG_HOOKS = 'git before 2.54 runs no hook its settings define (hook.<name>.command), so there is nothing to stop'
# The events a push fires in the repository it pushes to.
RECEIVE_EVENTS = ('pre-receive', 'update', 'post-receive', 'post-update', 'reference-transaction')
# The events git can fire on the paths Imprint's git takes.
EVENTS = ('post-checkout', 'reference-transaction', 'post-index-change', 'pre-commit', 'prepare-commit-msg',
          'commit-msg', 'post-commit', 'pre-merge-commit', 'post-merge', 'post-rewrite', 'pre-rebase', 'pre-push',
          'pre-auto-gc')


def sh(folder, *args, check=True):
    return subprocess.run(['git', '-C', str(folder), *args], check=check, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


def listing(*entries: tuple[str, str, str]) -> bytes:
    """``DRIVERS_QUERY``'s output for ``(scope, key, value)`` entries."""
    return b''.join(f'{scope}\0{key}\n{value}\0'.encode() for scope, key, value in entries)


class SwitchTests(unittest.TestCase):
    """What Imprint's git is given, whatever git runs the tests."""

    def test_every_hook_name_any_scope_defines_is_switched_off_by_name(self):
        found = listing(('local', 'hook.Repo-Lint.command', 'x'), ('local', 'hook.Repo-Lint.event', 'pre-commit'),
                        ('worktree', 'hook.tree.event', 'post-checkout'), ('global', 'hook.mine.command', 'y'),
                        ('system', 'hook.with.dots.command', 'z'), ('local', 'hook.jobs', '4'),
                        ('local', 'core.hookspath', '.husky'), ('command', 'hook.pre-commit.enabled', 'false'),
                        ('local', 'hook.switch-only.enabled', 'true'), ('local', 'hook..command', 'e'),
                        ('local', 'hook..event', 'pre-commit'))
        self.assertEqual(git_isolation.hooks_off(found), [
            ('hook..enabled', 'false'), ('hook.Repo-Lint.enabled', 'false'), ('hook.mine.enabled', 'false'),
            ('hook.tree.enabled', 'false'), ('hook.with.dots.enabled', 'false')])
        env = git_isolation.drivers_env(found, ('merge', 'task'))
        keys = {env[f'GIT_CONFIG_KEY_{index}']: env[f'GIT_CONFIG_VALUE_{index}']
                for index in range(int(env['GIT_CONFIG_COUNT']))}
        self.assertEqual(keys['hook.Repo-Lint.enabled'], 'false')
        self.assertEqual(keys['hook.mine.enabled'], 'false')

    def test_every_command_switches_off_every_hook_event(self):
        with tempfile.TemporaryDirectory() as data, patch.object(config, 'get_data_dir', return_value=Path(data)):
            for windows in (False, True):
                argv = git_isolation.prefix(windows=windows)
                for event in git_isolation.HOOK_EVENTS:
                    self.assertIn(f'hook.{event}.enabled=false', argv, (windows, event))
                self.assertIn('hook..enabled=false', argv, windows)  # the hook with an empty name
        receive = git_isolation.local_receive_pack('/dev/null', '/srv/x.git')
        for event in git_isolation.HOOK_EVENTS:
            self.assertIn(f'-c hook.{event}.enabled=false', receive)
        self.assertIn('-c hook..enabled=false', receive)

    def test_settings_that_name_a_hook_after_an_event_are_refused(self):
        for key in ('hook.pre-receive.command', 'hook.post-checkout.parallel', 'hook.reference-transaction.command'):
            for scope in ('local', 'worktree', 'global', 'system', 'command'):
                found = listing((scope, key, 'true'), ('local', 'hook.lint.command', 'x'))
                with self.assertRaisesRegex(git_isolation.HookNamedAfterEvent, re.escape(key)):
                    git_isolation.hooks_off(found)
                with self.assertRaises(git_isolation.SettingsRefused):
                    git_isolation.drivers_env(found, ('merge', 'task'))
                with self.assertRaises(git_isolation.SettingsRefused):
                    git_isolation.receive_hooks_off(found)
        # A switch or an event's own setting defines no hook, and git compares
        # names case for case (checked with Git for Windows 2.56).
        self.assertEqual(git_isolation.hooks_off(listing(
            ('command', 'hook.pre-receive.enabled', 'false'), ('local', 'hook.post-receive.jobs', '4'),
            ('local', 'hook.Pre-Receive.command', 'x'), ('local', 'hook.pre-receive-lint.command', 'x'))),
            [('hook.Pre-Receive.enabled', 'false'), ('hook.post-receive.enabled', 'false'),
             ('hook.pre-receive-lint.enabled', 'false')])
        # Before git runs the command: the helper and the landing script read
        # the settings (and, for a merge, what names submodules), then refuse.
        found = listing(('local', 'hook.pre-commit.command', 'true'))
        reads = {'config', 'cat-file', 'rev-parse'}
        for module, refused, error in ((git, lambda: git.result('/repo', 'merge', '--no-edit', 'task'), git.GitError),
                                       (adr_landing, lambda: adr_landing._git('/repo', 'merge', '--no-edit', 'task'),
                                        adr_landing.GitFailed)):
            with patch.object(module, 'command' if module is git else '_command',
                              side_effect=lambda path, *args, **_: (['git', *args], {})), \
                    patch.object(adr_landing, '_error', adr_landing.GitFailed), \
                    patch.object(module.subprocess, 'run',
                                 return_value=subprocess.CompletedProcess([], 0, found, b'')) as run:
                with self.assertRaisesRegex(error, 'named after a git event'):
                    refused()
                ran = {git_isolation.subcommand(call.args[0][1:]) for call in run.call_args_list}
                self.assertTrue(ran and ran <= reads, ran)

    def test_a_pushed_to_repositorys_hooks_are_switched_off_by_every_name_or_refused(self):
        found = listing(('local', 'hook..command', 'e'), ('local', 'hook.it\'s.command', 'x'),
                        ('global', 'hook.mine.command', 'y'))
        switches = git_isolation.receive_hooks_off(found)
        receive = git_isolation.local_receive_pack('/dev/null', '/srv/x.git', switches)
        for setting in ("hook..enabled=false", "'hook.it'\"'\"'s.enabled=false'", 'hook.mine.enabled=false'):
            self.assertIn(f'-c {setting}', receive)
        # -c splits a setting at its first '=', so such a name cannot be switched off by it.
        with self.assertRaisesRegex(git_isolation.UnpassableSetting, 'a=b'):
            git_isolation.receive_hooks_off(listing(('local', 'hook.a=b.command', 'x')))
        with patch.object(git_isolation, 'windows_host', return_value=True), \
                self.assertRaises(git_isolation.UnpassableSetting):
            git_isolation.receive_hooks_off(b'local\0hook.\xff.command\nx\0')

    def test_a_push_reaches_a_repository_on_this_machine_only_by_an_absolute_path(self):
        for url, path in (('/srv/x.git', '/srv/x.git'), ('file:///srv/x.git', '/srv/x.git'),
                          ('file:///srv/a%20b.git', '/srv/a b.git'), ('../x.git', None), ('x.git', None),
                          ('~/x.git', None), ('file://host/x.git', None), ('file:///srv/x%00y', None)):
            self.assertEqual(git_isolation.local_repository_path(url), path, url)
        for url, path in (('C:\\x\\y.git', 'C:\\x\\y.git'), ('C:/x/y.git', 'C:/x/y.git'),
                          ('file://C:/x/y.git', 'C:/x/y.git'), ('file:///C:/x/y.git', 'C:/x/y.git'),
                          ('C:x', None), ('g:org/repo.git', None), ('/c/x/y.git', None),
                          ('\\\\server\\share\\x', None), ('//server/share/x', None), ('x.git', None),
                          ('C:/a=/b.git', None), ('C:/a;b.git', None), ('C:/a:/b.git', None)):
            self.assertEqual(git_isolation.local_repository_path(url, windows=True), path, url)

    def test_a_push_goes_into_the_repository_whose_settings_imprint_read(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(config, 'get_data_dir', return_value=Path(temp)), \
                patch.dict(os.environ, WHO):
            root = Path(temp)
            repo = root / 'repo'
            sh(root, 'init', '-q', '-b', 'dev', str(repo))
            sh(repo, 'commit', '-q', '--allow-empty', '-m', 'a')
            # git derives the path it gives receive-pack from the URL by rules of
            # its own; Imprint names the repository it found and read itself.
            odd = root / 'a@[b]' / 'r.git'
            odd.parent.mkdir()
            sh(root, 'init', '-q', '--bare', str(odd))
            sh(repo, 'remote', 'add', 'odd', str(odd))
            code, out, err = git.result(str(repo), 'push', '-q', 'odd', 'dev', network=True)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(sh(odd, 'rev-parse', 'dev'), sh(repo, 'rev-parse', 'dev'))
            # Two push URLs for one repository, as a path and as a URL; then for two.
            one = root / 'one.git'
            sh(root, 'init', '-q', '--bare', str(one))
            sh(repo, 'remote', 'add', 'both', str(one))
            sh(repo, 'config', 'remote.both.pushurl', str(one))
            sh(repo, 'config', '--add', 'remote.both.pushurl', one.as_uri())
            code, out, err = git.result(str(repo), 'push', '-q', 'both', 'dev', network=True)
            self.assertEqual(code, 0, out + err)
            sh(repo, 'config', '--add', 'remote.both.pushurl', str(odd))
            with self.assertRaisesRegex(git.GitError, '2 repositories'):
                git.result(str(repo), 'push', '-q', 'both', 'dev:refs/heads/two', network=True)
            # A repository's git folder that holds another repository, which
            # receive-pack given that folder would take instead.
            nested = root / 'nested'
            sh(root, 'init', '-q', '--bare', str(nested / '.git'))
            sh(root, 'init', '-q', '--bare', str(nested / '.git' / '.git'))
            sh(repo, 'remote', 'add', 'nested', str(nested))
            with self.assertRaisesRegex(git.GitError, 'alone'):
                git.result(str(repo), 'push', '-q', 'nested', 'dev', network=True)
            # A path relative to wherever git runs.
            sh(repo, 'remote', 'add', 'relative', '../one.git')
            with self.assertRaisesRegex(git.GitError, 'absolute path'):
                git.result(str(repo), 'push', '-q', 'relative', 'dev:refs/heads/three', network=True)
            self.assertEqual(sh(nested / '.git', 'for-each-ref') + sh(nested / '.git' / '.git', 'for-each-ref'), '')
            self.assertEqual(sh(one, 'for-each-ref', '--format=%(refname)'), 'refs/heads/dev')

    def test_commands_that_write_a_ref_read_the_settings_first(self):
        for args in (('update-ref', 'refs/heads/x', 'HEAD'), ('symbolic-ref', 'HEAD', 'refs/heads/x'),
                     ('symbolic-ref', '-d', 'refs/x'), ('remote', 'rename', 'a', 'b'), ('remote', 'prune', 'a')):
            self.assertTrue(git_isolation.needs_drivers_off(args), args)
        for args in (('symbolic-ref', '-q', 'HEAD'), ('symbolic-ref', '--short', 'HEAD'),
                     ('remote', 'get-url', 'origin'), ('remote',), ('remote', '-v')):
            self.assertFalse(git_isolation.needs_drivers_off(args), args)

    def test_a_push_to_this_machine_switches_off_every_hook_name_the_target_defines(self):
        """git 2.54 has the switches by name alone; git before it ignores them."""
        with tempfile.TemporaryDirectory() as temp, patch.object(config, 'get_data_dir', return_value=Path(temp)), \
                patch.dict(os.environ, WHO):
            root = Path(temp)
            remote = root / 'remote.git'
            sh(root, 'init', '-q', '--bare', str(remote))
            sh(remote, 'config', 'hook.remote-hook.command', 'x')
            sh(remote, 'config', 'hook..command', 'x')
            sh(root, 'init', '-q', '-b', 'dev', str(root / 'repo'))
            sh(root / 'repo', 'commit', '-q', '--allow-empty', '-m', 'a')
            sh(root / 'repo', 'remote', 'add', 'origin', str(remote))
            args, env = git._push_route(str(root / 'repo'), ('push', 'origin', 'dev'), 5)
            self.assertEqual(env, {})
            receive = args[1].removeprefix('--receive-pack=')
            for setting in ('hook.remote-hook.enabled=false', 'hook..enabled=false'):
                self.assertIn(f'-c {setting}', receive)
            self.assertIn(f'receive-pack {shlex.quote(sh(remote, "rev-parse", "--absolute-git-dir"))};',
                          receive)
            code, out, err = git.result(str(root / 'repo'), 'push', 'origin', 'dev', network=True)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(sh(remote, 'rev-parse', 'dev'), sh(root / 'repo', 'rev-parse', 'dev'))
            # A name the receive-pack's command line cannot carry exactly, and a
            # hook named after an event: nothing is pushed.
            sh(remote, 'config', 'hook.a=b.command', 'x')
            with self.assertRaisesRegex(git.GitError, 'a=b'):
                git.result(str(root / 'repo'), 'push', 'origin', 'dev:refs/heads/other', network=True)
            sh(remote, 'config', '--remove-section', 'hook.a=b')
            sh(remote, 'config', 'hook.pre-receive.command', 'true')
            with self.assertRaisesRegex(git.GitError, 'named after a git event'):
                git.result(str(root / 'repo'), 'push', 'origin', 'dev:refs/heads/other', network=True)
            self.assertEqual(sh(remote, 'rev-parse', '--verify', '--quiet', 'other', check=False), '')

    def test_a_push_reads_the_target_settings_as_its_receive_pack_opens_them(self):
        """An include that applies only as receive-pack opens the target (its
        git folder's path as ``<folder>/.``, or a path relative to its current
        folder) adds hooks Imprint switches off, and refuses, as well."""
        with tempfile.TemporaryDirectory() as temp, patch.object(config, 'get_data_dir', return_value=Path(temp)), \
                patch.dict(os.environ, WHO):
            root = Path(temp)
            remote = root / 'remote.git'
            sh(root, 'init', '-q', '--bare', str(remote))
            (remote / 'opened.cfg').write_text('[hook "by-folder"]\n\tcommand = x\n')
            sh(remote, 'config', 'includeIf.gitdir:**/remote.git/.path', 'opened.cfg')
            names = ['by-folder']
            if sys.platform == 'linux':
                (remote / 'cwd.cfg').write_text('[hook "by-cwd"]\n\tcommand = x\n')
                sh(remote, 'config', '--add', 'include.path', '/proc/self/cwd/cwd.cfg')
                names.append('by-cwd')
            sh(root, 'init', '-q', '-b', 'dev', str(root / 'repo'))
            sh(root / 'repo', 'commit', '-q', '--allow-empty', '-m', 'a')
            sh(root / 'repo', 'remote', 'add', 'origin', str(remote))
            args, _ = git._push_route(str(root / 'repo'), ('push', 'origin', 'dev'), 5)
            receive = args[1].removeprefix('--receive-pack=')
            for name in names:
                self.assertIn(f'-c hook.{name}.enabled=false', receive)
            with (remote / 'opened.cfg').open('a') as settings:
                settings.write('[hook "pre-receive"]\n\tcommand = true\n')
            with self.assertRaisesRegex(git.GitError, 'named after a git event'):
                git.result(str(root / 'repo'), 'push', 'origin', 'dev', network=True)
            self.assertEqual(sh(remote, 'rev-parse', '--verify', '--quiet', 'dev', check=False), '')

@unittest.skipIf(VERSION < (2, 54), NO_CONFIG_HOOKS)
class ConfigHookTests(unittest.TestCase):
    """``repo`` clones the bare ``remote.git``; ``dev`` and ``task`` diverge
    in different files, so merging them is a true merge."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ran = self.root / 'ran'
        self.global_settings = self.root / 'global'
        self.global_settings.write_text('')
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.global_settings),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data'),
                        patch.object(adr_landing, '_command', adr_landing._plain),
                        patch.object(adr_landing, '_error', adr_landing.GitFailed)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.remote = self.root / 'remote.git'
        sh(self.root, 'init', '-q', '--bare', '-b', 'dev', str(self.remote))
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('a\n')
        sh(self.repo, 'add', 'f.txt')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'remote', 'add', 'origin', str(self.remote))
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        sh(self.repo, 'checkout', '-qb', 'task')
        (self.repo / 't.txt').write_text('t\n')
        sh(self.repo, 'add', 't.txt')
        sh(self.repo, 'commit', '-qm', 'task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'd.txt').write_text('d\n')
        sh(self.repo, 'add', 'd.txt')
        sh(self.repo, 'commit', '-qm', 'dev')

    def define(self, name: str, *where: str, mark: str = '', events=EVENTS) -> None:
        """A hook called ``name`` on each of ``events``, recording its run in
        ``ran`` as ``mark`` (its name by default), in the settings ``where``
        picks (``git config`` options)."""
        folder, *scope = where
        sh(folder, 'config', *scope, f'hook.{name}.command', f'echo {mark or name} >> "{self.ran.as_posix()}"')
        for event in events:
            sh(folder, 'config', *scope, '--add', f'hook.{name}.event', event)

    def hooks_run(self) -> set[str]:
        """The names of the hooks that ran since the last look (git passes a
        hook its arguments after the command, so each line starts with it)."""
        lines = self.ran.read_text().splitlines() if self.ran.exists() else []
        found = {line.split()[0] for line in lines if line.strip()}
        self.ran.unlink(missing_ok=True)
        return found

    def imprints_git(self, folder: Path) -> None:
        """Imprint's git on each path that can fire a hook: checkout, reset,
        add and commit, commit-tree and update-ref, cherry-pick, merge (the
        Dispatcher's and the landing script's), fetch, push and worktree add."""
        path = str(folder)
        for args in (('checkout', '-q', '-b', 'imprint'), ('checkout', '-q', 'dev'), ('reset', '-q', '--hard', 'HEAD')):
            git.run(path, *args)
        (folder / 'n.txt').write_text('n\n')
        git.run(path, 'add', 'n.txt')
        git.run(path, 'commit', '-qm', 'new')
        made = git.run(path, 'commit-tree', git.run(path, 'rev-parse', 'HEAD^{tree}'), '-p', 'HEAD', '-m', 'made')
        git.run(path, 'update-ref', 'refs/heads/made', made)
        git.run(path, 'checkout', '-q', '-b', 'picked', 'dev')
        git.run(path, 'cherry-pick', 'task')
        git.run(path, 'checkout', '-q', 'dev')
        git.run(path, 'merge', '--no-ff', '--no-edit', 'task')
        git.run(path, 'reset', '-q', '--hard', 'HEAD~1')
        adr_landing._git(path, 'merge', '--no-ff', '--no-edit', 'task')
        git.run(path, 'fetch', 'origin', network=True)
        git.run(path, 'push', 'origin', 'dev', 'picked', network=True)
        git.run(path, 'worktree', 'add', '-q', '--detach', str(self.root / f'added-{folder.name}'), 'dev')

    def test_a_hook_the_repositorys_settings_define_never_runs(self):
        self.define('repo-hook', self.repo)
        sh(self.repo, 'checkout', '-q', '-b', 'control')  # plain git runs it: the setting is live
        self.assertIn('repo-hook', self.hooks_run())
        sh(self.repo, 'checkout', '-q', 'dev')
        self.hooks_run()

        self.imprints_git(self.repo)

        self.assertEqual(self.hooks_run(), set())
        sh(self.repo, 'commit', '-q', '--allow-empty', '-m', 'control')  # and still live afterwards
        self.assertIn('repo-hook', self.hooks_run())

    def test_a_hook_a_worktrees_own_settings_define_never_runs(self):
        sh(self.repo, 'config', 'extensions.worktreeConfig', 'true')
        tree = self.root / 'tree'
        sh(self.repo, 'worktree', 'add', '-q', '-b', 'tree', str(tree), 'dev')
        self.define('tree-hook', tree, '--worktree')
        self.assertIn('worktree', sh(tree, 'config', '--show-scope', '--get', 'hook.tree-hook.command'))
        sh(tree, 'commit', '-q', '--allow-empty', '-m', 'control')  # plain git runs it
        self.assertIn('tree-hook', self.hooks_run())

        path = str(tree)
        git.run(path, 'checkout', '-q', '-b', 'imprint-tree')
        (tree / 'w.txt').write_text('w\n')
        git.run(path, 'add', 'w.txt')
        git.run(path, 'commit', '-qm', 'in the worktree')
        git.run(path, 'merge', '--no-ff', '--no-edit', 'task')
        git.run(path, 'push', 'origin', 'imprint-tree', network=True)

        self.assertEqual(self.hooks_run(), set())

    def test_the_persons_own_hooks_do_not_run_either(self):
        """As no hook folder of the person's runs for Imprint's git (ADR 0379),
        nor a hook a name both their settings and the repository's define."""
        self.define('persons-hook', self.repo, '--global')
        sh(self.repo, 'config', '--global', 'hook.shared.command', f'echo shared >> "{self.ran.as_posix()}"')
        sh(self.repo, 'config', 'hook.shared.event', 'post-checkout')
        sh(self.repo, 'config', '--add', 'hook.shared.event', 'reference-transaction')
        sh(self.repo, 'checkout', '-q', '-b', 'control')  # plain git runs both
        self.assertEqual(self.hooks_run(), {'persons-hook', 'shared'})
        sh(self.repo, 'checkout', '-q', 'dev')
        self.hooks_run()

        self.imprints_git(self.repo)

        self.assertEqual(self.hooks_run(), set())

    def some_commands(self, folder: Path, branch: str) -> None:
        """Imprint's git on a few paths that fire hooks, any number of times:
        checkout, commit, reset, update-ref and push."""
        path = str(folder)
        git.run(path, 'checkout', '-q', '-b', branch, 'dev')
        git.run(path, 'commit', '-q', '--allow-empty', '-m', branch)
        git.run(path, 'update-ref', f'refs/heads/{branch}-kept', 'HEAD')
        git.run(path, 'reset', '-q', '--hard', 'HEAD~1')
        git.run(path, 'push', 'origin', f'{branch}-kept', network=True)
        git.run(path, 'checkout', '-q', 'dev')

    def test_a_hook_with_an_empty_name_never_runs(self):
        self.define('', self.repo, mark='empty')
        self.assertIn('[hook ""]', (self.repo / '.git' / 'config').read_text())
        sh(self.repo, 'checkout', '-q', '-b', 'control')  # plain git runs it: the setting is live
        self.assertIn('empty', self.hooks_run())
        sh(self.repo, 'checkout', '-q', 'dev')
        self.hooks_run()

        self.imprints_git(self.repo)
        self.assertEqual(self.hooks_run(), set())
        # By its name alone, as git 2.54 has no switch by event.
        with patch.object(git_isolation, 'HOOK_EVENTS_OFF', ()):
            self.some_commands(self.repo, 'by-name')
        self.assertEqual(self.hooks_run(), set())

    def test_settings_that_name_a_hook_after_an_event_run_no_imprint_git_that_could_start_one(self):
        self.define('repo-hook', self.repo)
        sh(self.repo, 'config', 'hook.post-checkout.command', 'true')
        sh(self.repo, 'checkout', '-q', '-b', 'control')  # plain git runs the hook: the setting is live
        self.assertIn('repo-hook', self.hooks_run())
        sh(self.repo, 'checkout', '-q', 'dev')
        self.hooks_run()
        before = sh(self.repo, 'for-each-ref')
        path = str(self.repo)

        for args in (('checkout', '-q', '-b', 'imprint'), ('commit', '-q', '--allow-empty', '-m', 'x'),
                     ('merge', '--no-ff', '--no-edit', 'task'), ('update-ref', 'refs/heads/made', 'HEAD'),
                     ('reset', '-q', '--hard', 'HEAD~1'), ('push', 'origin', 'dev')):
            with self.assertRaisesRegex(git.GitError, 'named after a git event'):
                git.run(path, *args, network=args[0] == 'push')
        with self.assertRaisesRegex(adr_landing.GitFailed, 'named after a git event'):
            adr_landing._git(path, 'merge', '--no-ff', '--no-edit', 'task')

        self.assertEqual(self.hooks_run(), set())
        self.assertEqual(sh(self.repo, 'for-each-ref'), before)
        self.assertEqual(sh(self.remote, 'rev-parse', 'dev'), sh(self.repo, 'rev-parse', 'origin/dev'))
        # Reads, which start no hook, still run.
        self.assertEqual(git.run(path, 'rev-parse', 'dev'), sh(self.repo, 'rev-parse', 'dev'))

    def test_imprint_pushes_nothing_to_a_repository_whose_settings_name_a_hook_after_an_event(self):
        self.define('remote-hook', self.remote, events=RECEIVE_EVENTS)
        for event in RECEIVE_EVENTS:
            sh(self.remote, 'config', f'hook.{event}.command', 'true')
        sh(self.repo, 'push', '-q', 'origin', 'task:control')  # plain git's push runs it: the setting is live
        self.assertIn('remote-hook', self.hooks_run())

        with self.assertRaisesRegex(git.GitError, 'named after a git event'):
            git.result(str(self.repo), 'push', 'origin', 'dev', 'task', network=True)

        self.assertEqual(self.hooks_run(), set())
        self.assertEqual(sh(self.remote, 'rev-parse', '--verify', '--quiet', 'task', check=False), '')
        self.assertNotEqual(sh(self.remote, 'rev-parse', 'dev'), sh(self.repo, 'rev-parse', 'dev'))

    def test_no_hook_of_a_pushed_to_repository_runs_whatever_its_name(self):
        self.define('', self.remote, mark='empty', events=RECEIVE_EVENTS)
        self.define('named', self.remote, events=RECEIVE_EVENTS)
        sh(self.repo, 'push', '-q', 'origin', 'task:control')  # plain git's push runs both
        self.assertEqual(self.hooks_run(), {'empty', 'named'})

        code, out, err = git.result(str(self.repo), 'push', 'origin', 'dev', 'task', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.hooks_run(), set())
        # By their names alone, as git 2.54 has no switch by event.
        with patch.object(git_isolation, '_EVENTS_OFF', ()):
            code, out, err = git.result(str(self.repo), 'push', 'origin', 'task:by-name', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.hooks_run(), set())
        self.assertEqual(sh(self.remote, 'rev-parse', 'by-name'), sh(self.repo, 'rev-parse', 'task'))

    def test_no_hook_of_a_repository_on_this_machine_runs_when_imprint_pushes_to_it(self):
        events = RECEIVE_EVENTS
        sh(self.remote, 'config', 'hook.remote-hook.command', f'echo remote-hook >> "{self.ran.as_posix()}"')
        for event in events:
            sh(self.remote, 'config', '--add', 'hook.remote-hook.event', event)
        sh(self.repo, 'push', '-q', 'origin', 'task:control')  # plain git's push runs it
        self.assertIn('remote-hook', self.hooks_run())

        code, out, err = git.result(str(self.repo), 'push', 'origin', 'dev', 'task', network=True)

        self.assertEqual(code, 0, out + err)
        self.assertEqual(sh(self.remote, 'rev-parse', 'task'), sh(self.repo, 'rev-parse', 'task'))
        self.assertEqual(self.hooks_run(), set())


if __name__ == '__main__':
    unittest.main()
