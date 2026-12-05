"""Imprint's own git runs no merge driver, filter or diff program that a
repository's own settings define, whatever a branch's .gitattributes picks;
the person's global settings still apply (ADR 0383)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation
from imprint.dispatch import git, worktrees

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def sh(folder, *args):
    return subprocess.run(['git', '-C', str(folder), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class DriverTests(unittest.TestCase):
    """``dev`` and ``task`` both change ``f.txt``; ``task`` also adds a
    .gitattributes that picks a merge driver, a filter and a diff program the
    repository's settings define, and the scripts they would run."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ran = self.root / 'ran'
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data'),
                        patch.object(git_isolation, 'windows_host', return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / 'global').write_text('')
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('a\n')
        sh(self.repo, 'add', 'f.txt')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'checkout', '-qb', 'task')
        (self.repo / 'f.txt').write_text('b\n')
        (self.repo / '.gitattributes').write_text('* merge=picked filter=picked diff=picked\n')
        for name in ('drv.sh', 'flt.sh', 'cnv.sh'):
            script = self.repo / name
            script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran}"\ncat "${{1:-/dev/stdin}}" 2>/dev/null\n')
            script.chmod(0o755)
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('c\n')
        sh(self.repo, 'commit', '-qam', 'dev moves on')
        # Written into the repository's own settings, as a session could.
        for name in ('drv.sh', 'flt.sh', 'cnv.sh'):  # also where every checkout finds them
            script = self.root / name
            script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran}"\ncat "${{1:-/dev/stdin}}" 2>/dev/null\n')
            script.chmod(0o755)
        sh(self.repo, 'config', 'merge.picked.driver', f'{self.root / "drv.sh"} %A')
        sh(self.repo, 'config', 'filter.picked.smudge', str(self.root / 'flt.sh'))
        sh(self.repo, 'config', 'filter.picked.clean', str(self.root / 'flt.sh'))
        sh(self.repo, 'config', 'diff.picked.textconv', str(self.root / 'cnv.sh'))

    def programs_run(self) -> list[str]:
        return self.ran.read_text().split() if self.ran.exists() else []

    def test_checking_out_and_merging_a_branch_runs_none_of_the_repositorys_programs(self):
        git.run(str(self.repo), 'checkout', '-q', 'task')
        code, out, err = git.result(str(self.repo), 'merge', '--no-edit', 'dev')
        self.assertNotEqual(code, 0, out + err)  # an ordinary conflict, decided by git's own merge
        self.assertIn('CONFLICT', out + err)
        git.result(str(self.repo), 'diff', 'dev', 'task')
        git.result(str(self.repo), 'status', '--porcelain')
        self.assertEqual(self.programs_run(), [])

    def test_a_worktree_of_the_branch_is_made_without_its_filter(self):
        git.run(str(self.repo), 'worktree', 'add', '-q', str(self.root / 'wt'), 'task')
        self.assertEqual((self.root / 'wt' / 'f.txt').read_text(), 'b\n')
        self.assertEqual(self.programs_run(), [])

    def test_the_landing_script_merges_without_them(self):
        adr_landing._git(str(self.repo), 'checkout', '-q', 'task')
        adr_landing._git(str(self.repo), 'merge', '--no-edit', 'dev', ok=(0, 1))
        self.assertEqual(self.programs_run(), [])

    def test_the_persons_own_global_filter_still_runs(self):
        mine = self.root / 'mine.sh'  # the person's own program, outside the repository
        mine.write_text(f'#!/bin/sh\necho mine.sh >> "{self.ran}"\ncat\n')
        mine.chmod(0o755)
        (self.root / 'global').write_text(f'[filter "picked"]\n\tsmudge = {mine}\n')
        sh(self.repo, 'config', '--unset', 'filter.picked.smudge')
        sh(self.repo, 'config', '--unset', 'filter.picked.clean')
        git.run(str(self.repo), 'checkout', '-q', 'task')
        self.assertIn('mine.sh', self.programs_run())

    def test_settings_that_name_no_program_and_read_commands_are_left_alone(self):
        listing = (b'local\0merge.picked.driver\n./drv.sh %A\0'
                   b'local\0filter.lfs.smudge\ngit-lfs smudge -- %f\0'
                   b'local\0filter.lfs.process\ngit-lfs filter-process\0'
                   b'local\0filter.lfs.clean\n./not-git-lfs\0'
                   b'global\0filter.mine.smudge\n./mine\0'
                   b'command\0diff.ours.textconv\n./ours\0'
                   b'worktree\0diff.picked.textconv\n./cnv.sh\0')
        self.assertEqual(git_isolation.drivers_off(listing),
                         [('merge.picked.driver', git_isolation.GITS_OWN_MERGE), ('filter.lfs.clean', ''),
                          ('filter.lfs.required', 'false'), ('diff.picked.textconv', '')])
        self.assertFalse(git_isolation.needs_drivers_off(('rev-parse', 'HEAD')))
        self.assertFalse(git_isolation.needs_drivers_off(('-c', 'core.hooksPath=/x', 'push', 'origin')))
        self.assertTrue(git_isolation.needs_drivers_off(('-c', 'a=b', 'merge', 'dev')))
        self.assertTrue(git_isolation.needs_drivers_off(('worktree', 'add', 'x')))
        self.assertFalse(git_isolation.needs_drivers_off(('hash-object', '--no-filters', '--', 'x')))
        self.assertTrue(git_isolation.needs_drivers_off(('hash-object', '--', 'x')))
        self.assertTrue(git_isolation.needs_drivers_off(('cat-file', '--filters', 'HEAD:f.txt')))

    def test_names_no_command_line_setting_could_carry_are_replaced_exactly(self):
        """A driver named with '=', a space or bytes that are not UTF-8, and
        one picked by merge.default with no .gitattributes at all."""
        script = self.root / 'drv.sh'
        names = ['a=b', 'a b', b'\xff']
        for name in names:
            raw = name if isinstance(name, bytes) else name.encode()
            subprocess.run([b'git', b'-C', bytes(self.repo), b'config', b'merge.' + raw + b'.driver',
                            str(script).encode() + b' %A'], check=True, env={**os.environ, **WHO})
        for name in names:
            raw = name if isinstance(name, bytes) else name.encode()
            for branch in ('dev', 'task'):
                sh(self.repo, 'checkout', '-q', branch)
                (self.repo / '.gitattributes').write_bytes(b'* merge=' + raw + b'\n')
                sh(self.repo, 'add', '.gitattributes')
                sh(self.repo, 'commit', '-qm', 'pick')
            self.ran.unlink(missing_ok=True)  # the setup's own plain git ran the filter
            git.run(str(self.repo), 'checkout', '-q', 'task')
            git.result(str(self.repo), 'merge', '--no-edit', 'dev')
            git.result(str(self.repo), 'merge', '--abort')
            self.assertEqual(self.programs_run(), [], name)
        sh(self.repo, 'config', 'merge.default', 'a b')
        for branch in ('dev', 'task'):
            sh(self.repo, 'checkout', '-q', branch)
            sh(self.repo, 'rm', '-q', '.gitattributes')
            sh(self.repo, 'commit', '-qm', 'no attributes')
        self.ran.unlink(missing_ok=True)
        git.result(str(self.repo), 'merge', '--no-edit', 'dev')
        self.assertEqual(self.programs_run(), [])

    def test_a_replaced_merge_driver_merges_as_git_does(self):
        """Changes to different lines of a file a local driver would merge
        still merge cleanly, as git's own merge does."""
        clean = self.root / 'clean'
        sh(self.root, 'init', '-q', '-b', 'dev', str(clean))
        (clean / 'f.txt').write_text('1\n2\n3\n4\n5\n6\n7\n')
        (clean / '.gitattributes').write_text('* merge=picked\n')
        sh(clean, 'add', '-A')
        sh(clean, 'commit', '-qm', 'base')
        sh(clean, 'checkout', '-qb', 'task')
        (clean / 'f.txt').write_text('1\nX\n3\n4\n5\n6\n7\n')
        sh(clean, 'commit', '-qam', 'task')
        sh(clean, 'checkout', '-q', 'dev')
        (clean / 'f.txt').write_text('1\n2\n3\n4\n5\n6\nY\n')
        sh(clean, 'commit', '-qam', 'dev')
        sh(clean, 'config', 'merge.picked.driver', f'{self.root / "drv.sh"} %A')
        self.ran.unlink(missing_ok=True)
        git.run(str(clean), 'checkout', '-q', 'task')
        code, out, err = git.result(str(clean), 'merge', '--no-edit', 'dev')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((clean / 'f.txt').read_text(), '1\nX\n3\n4\n5\n6\nY\n')
        self.assertEqual(self.programs_run(), [])

    def test_a_worktree_is_made_without_a_filter_only_its_branch_includes(self):
        """A conditional include for work branches defines a filter that the
        main checkout, on dev, never reads: the new worktree's checkout,
        on its work branch, would."""
        (self.root / 'inc.sh').write_text(f'#!/bin/sh\necho inc.sh >> "{self.ran}"\ncat\n')
        (self.root / 'inc.sh').chmod(0o755)
        (self.root / 'inc.cfg').write_text(f'[filter "inc"]\n\tsmudge = {self.root / "inc.sh"}\n')
        sh(self.repo, 'config', 'includeIf.onbranch:work/**.path', str(self.root / 'inc.cfg'))
        sh(self.repo, 'checkout', '-qb', 'work/inc', 'task')
        (self.repo / '.gitattributes').write_text('* filter=inc\n')
        sh(self.repo, 'commit', '-qam', 'inc')
        sh(self.repo, 'checkout', '-q', 'dev')
        self.ran.unlink(missing_ok=True)
        # git's own checkout inside a new worktree reads the include: the setup is live.
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'work/control', str(self.root / 'control'), 'work/inc')
        self.assertIn('inc.sh', self.programs_run())
        self.ran.unlink()
        folder = {'path': str(self.repo)}
        worktrees.add(folder, str(self.root / 'new'), 'work/inc', '-b', 'work/new')
        worktrees.add(folder, str(self.root / 'existing'), 'work/inc')
        worktrees.add(folder, str(self.root / 'detached'), 'work/inc', '--detach')
        for made in ('new', 'existing', 'detached'):
            self.assertEqual((self.root / made / 'f.txt').read_text(), 'b\n', made)
            self.assertEqual(sh(self.root / made, 'status', '--porcelain'), '', made)
        self.assertEqual(self.programs_run(), [])
        self.assertEqual(sh(self.root / 'new', 'branch', '--show-current'), 'work/new')

    def test_a_worktree_whose_checkout_fails_is_removed(self):
        folder = {'path': str(self.repo)}
        failed = git.GitError('no')
        with patch.object(git, 'run', side_effect=[None, failed]), patch.object(git, 'result') as removed:
            with self.assertRaises(git.GitError):
                worktrees.add(folder, str(self.root / 'wt'), 'task', '-b', 'task/x')
        removed.assert_called_once_with(str(self.repo), 'worktree', 'remove', '--force', str(self.root / 'wt'))

    def test_a_binary_file_a_local_driver_would_merge_is_an_ordinary_conflict(self):
        git.run(str(self.repo), 'checkout', '-q', 'task')
        (self.repo / 'f.txt').write_bytes(b'b\0task\n')
        sh(self.repo, 'commit', '-qam', 'binary on task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_bytes(b'c\0dev\n')
        (self.repo / '.gitattributes').write_text('* merge=picked\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'binary on dev')
        sh(self.repo, 'checkout', '-q', 'task')
        self.ran.unlink(missing_ok=True)
        code, out, err = git.result(str(self.repo), 'merge', '--no-edit', 'dev')
        self.assertEqual(code, 1, out + err)
        self.assertIn('CONFLICT', out + err)
        self.assertIn('f.txt', git.run(str(self.repo), 'diff', '--name-only', '--diff-filter=U'))
        self.assertEqual((self.repo / 'f.txt').read_bytes(), b'b\0task\n')  # ours, as git's own merge keeps
        self.assertEqual(self.programs_run(), [])

    def test_ours_wins_keeps_ours_in_a_file_a_local_driver_would_merge(self):
        sh(self.repo, 'checkout', '-q', 'task')
        self.ran.unlink(missing_ok=True)
        tree = git.merged_tree(str(self.repo), 'task', 'dev', ours_wins=True)
        self.assertIsNotNone(tree)
        self.assertEqual(sh(self.repo, 'cat-file', 'blob', f'{tree}:f.txt'), 'b')
        self.assertIsNone(git.merged_tree(str(self.repo), 'task', 'dev'))
        code, out, err = git.result(str(self.repo), 'merge', '--no-edit', '-Xtheirs', 'dev')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.repo / 'f.txt').read_text(), 'c\n')
        self.assertEqual(self.programs_run(), [])

    def test_settings_the_environment_already_passes_still_apply(self):
        git.run(str(self.repo), 'checkout', '-q', 'task')
        with patch.dict(os.environ, {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'merge.conflictStyle',
                                     'GIT_CONFIG_VALUE_0': 'diff3'}):
            code, out, err = git.result(str(self.repo), 'merge', '--no-edit', 'dev')
        self.assertEqual(code, 1, out + err)
        self.assertIn('|||||||', (self.repo / 'f.txt').read_text())
        self.assertEqual(self.programs_run(), [])

    def test_windows_refuses_a_name_it_cannot_pass_exactly(self):
        listing = b'local\0merge.\xff.driver\n./drv.sh %A\0'
        self.assertEqual(git_isolation.drivers_env(listing, ('merge', 'dev'))['GIT_CONFIG_KEY_0'],
                         'merge.\udcff.driver')
        with patch.object(git_isolation, 'windows_host', return_value=True):
            with self.assertRaises(git_isolation.UnpassableSetting):
                git_isolation.drivers_env(listing, ('merge', 'dev'))
            self.assertEqual(git_isolation.drivers_env(b'local\0merge.\xc3\xa9.driver\n./d\0', ('merge',)),
                             {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'merge.\xe9.driver',
                              'GIT_CONFIG_VALUE_0': git_isolation.GITS_OWN_MERGE})
        with patch.object(git_isolation, 'windows_host', return_value=True), \
                patch.object(git, 'command', return_value=(['true'], {})), \
                patch.object(git.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, listing, b'')):
            with self.assertRaises(git.GitError):
                git._drivers_off('C:/repo', ('merge', 'dev'), 5)
        with patch.object(git_isolation, 'windows_host', return_value=True), \
                patch.object(adr_landing, '_command', return_value=(['true'], {})), \
                patch.object(adr_landing.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, listing, b'')):
            with self.assertRaises(adr_landing._error):
                adr_landing._git('C:/repo', 'merge', 'dev')

    def test_the_merge_side_and_numbering_for_a_git_that_sees_only_its_own(self):
        self.assertEqual(git_isolation.favor(('merge', '-Xours', 'dev')), 'ours')
        self.assertEqual(git_isolation.favor(('merge', '-X', 'theirs', 'dev')), 'theirs')
        self.assertEqual(git_isolation.favor(('merge', '--strategy-option=ours')), 'ours')
        self.assertEqual(git_isolation.favor(('merge', '--strategy-option', 'theirs')), 'theirs')
        self.assertIsNone(git_isolation.favor(('merge', '-Xpatience', 'dev')))
        self.assertEqual(git_isolation.drivers_off(b'local\0merge.p.driver\n./d\0', 'ours'),
                         [('merge.p.driver', 'git merge-file --ours --marker-size=%L %A %O %B || exit 1')])
        env = {'GIT_GRAFT_FILE': '/dev/null', 'GIT_CONFIG_COUNT': '3', 'GIT_CONFIG_KEY_2': 'merge.p.driver',
               'GIT_CONFIG_VALUE_2': 'x'}
        self.assertEqual(git_isolation.renumbered(env),
                         {'GIT_GRAFT_FILE': '/dev/null', 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'merge.p.driver',
                          'GIT_CONFIG_VALUE_0': 'x'})
        self.assertEqual(git_isolation.renumbered({'A': '1'}), {'A': '1'})
        with patch.object(git, 'location', return_value=('Ubuntu', '/home/x/repo')), \
                patch.object(git, '_linked_worktree', return_value=None):
            argv, _ = git.command('//wsl$/Ubuntu/home/x/repo', 'merge', env=env)
        self.assertIn('GIT_CONFIG_COUNT=1', argv)
        self.assertIn('GIT_CONFIG_KEY_0=merge.p.driver', argv)
        self.assertNotIn('GIT_CONFIG_COUNT=3', argv)


if __name__ == '__main__':
    unittest.main()
