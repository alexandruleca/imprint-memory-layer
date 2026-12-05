"""Imprint's own git runs no hook that settings define (git 2.54 and later:
``hook.<name>.command`` run on ``hook.<name>.event``), whichever scope
defines it, and none of a repository on this machine it pushes to (ADR 0396)."""

import os
import re
import subprocess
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
NO_EVENT_SWITCH = 'git before 2.55 has no switch by event (hook.<event>.enabled) for a pushed-to repository'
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
                        ('local', 'hook.switch-only.enabled', 'true'))
        self.assertEqual(git_isolation.hooks_off(found), [
            ('hook.Repo-Lint.enabled', 'false'), ('hook.mine.enabled', 'false'), ('hook.tree.enabled', 'false'),
            ('hook.with.dots.enabled', 'false')])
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
        receive = git_isolation.local_receive_pack('/dev/null')
        for event in git_isolation.HOOK_EVENTS:
            self.assertIn(f'-c hook.{event}.enabled=false', receive)

    def test_commands_that_write_a_ref_read_the_settings_first(self):
        for args in (('update-ref', 'refs/heads/x', 'HEAD'), ('symbolic-ref', 'HEAD', 'refs/heads/x'),
                     ('symbolic-ref', '-d', 'refs/x'), ('remote', 'rename', 'a', 'b'), ('remote', 'prune', 'a')):
            self.assertTrue(git_isolation.needs_drivers_off(args), args)
        for args in (('symbolic-ref', '-q', 'HEAD'), ('symbolic-ref', '--short', 'HEAD'),
                     ('remote', 'get-url', 'origin'), ('remote',), ('remote', '-v')):
            self.assertFalse(git_isolation.needs_drivers_off(args), args)

    def test_only_git_2_54_cannot_switch_off_a_pushed_to_repositorys_hooks(self):
        for version, switchable in (('git version 2.53.0', True), ('git version 2.54.0', False),
                                    ('git version 2.54.1.windows.1', False), ('git version 2.55.0', True),
                                    ('git version 2.56.0.windows.4', True), ('', True)):
            self.assertEqual(git_isolation.receive_hooks_switchable(version), switchable, version)

    def test_a_push_to_this_machine_with_git_2_54_is_refused(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(config, 'get_data_dir', return_value=Path(temp)), \
                patch.dict(os.environ, WHO):
            root = Path(temp)
            sh(root, 'init', '-q', '--bare', str(root / 'remote.git'))
            sh(root, 'init', '-q', '-b', 'dev', str(root / 'repo'))
            sh(root / 'repo', 'commit', '-q', '--allow-empty', '-m', 'a')
            sh(root / 'repo', 'remote', 'add', 'origin', str(root / 'remote.git'))
            with patch.object(git, '_version', return_value='git version 2.54.1\n'), \
                    self.assertRaisesRegex(git.GitError, 'git 2.54 cannot switch off'):
                git.run(str(root / 'repo'), 'push', 'origin', 'dev', network=True)
            self.assertEqual(sh(root / 'remote.git', 'for-each-ref'), '')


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

    def define(self, name: str, *where: str) -> None:
        """A hook called ``name`` on each of ``EVENTS``, recording its run in
        ``ran``, in the settings ``where`` picks (``git config`` options)."""
        folder, *scope = where
        sh(folder, 'config', *scope, f'hook.{name}.command', f'echo {name} >> "{self.ran.as_posix()}"')
        for event in EVENTS:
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

    @unittest.skipIf(VERSION < (2, 55), NO_EVENT_SWITCH)
    def test_no_hook_of_a_repository_on_this_machine_runs_when_imprint_pushes_to_it(self):
        events = ('pre-receive', 'update', 'post-receive', 'post-update', 'reference-transaction')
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
