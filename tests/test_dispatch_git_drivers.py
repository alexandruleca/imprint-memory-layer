"""Imprint's own git runs no merge driver, filter or diff program that a
repository's own settings define, whatever a branch's .gitattributes picks;
the person's global settings still apply (ADR 0387)."""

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
        # Written into the repository's own settings, as a session could. git runs
        # each through sh, where a Windows path's backslashes are escapes: every
        # program is named by its path with forward slashes, which Git for Windows
        # runs too, so each check that it never runs means something there.
        for name in ('drv.sh', 'flt.sh', 'cnv.sh'):  # also where every checkout finds them
            script = self.root / name
            script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran}"\ncat "${{1:-/dev/stdin}}" 2>/dev/null\n')
            script.chmod(0o755)
        sh(self.repo, 'config', 'merge.picked.driver', f'{(self.root / "drv.sh").as_posix()} %A')
        sh(self.repo, 'config', 'filter.picked.smudge', (self.root / 'flt.sh').as_posix())
        sh(self.repo, 'config', 'filter.picked.clean', (self.root / 'flt.sh').as_posix())
        sh(self.repo, 'config', 'diff.picked.textconv', (self.root / 'cnv.sh').as_posix())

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
        (self.root / 'global').write_text(f'[filter "picked"]\n\tsmudge = {mine.as_posix()}\n')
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
        self.assertTrue(git_isolation.needs_drivers_off(('-c', 'core.hooksPath=/x', 'push', 'origin')))
        self.assertTrue(git_isolation.needs_drivers_off(('-c', 'a=b', 'merge', 'dev')))
        self.assertTrue(git_isolation.needs_drivers_off(('worktree', 'add', 'x')))
        self.assertFalse(git_isolation.needs_drivers_off(('hash-object', '--no-filters', '--', 'x')))
        self.assertTrue(git_isolation.needs_drivers_off(('hash-object', '--', 'x')))
        self.assertTrue(git_isolation.needs_drivers_off(('cat-file', '--filters', 'HEAD:f.txt')))

    def test_names_no_command_line_setting_could_carry_are_replaced_exactly(self):
        """A driver named with '=', a space or bytes that are not UTF-8, and
        one picked by merge.default with no .gitattributes at all."""
        script = self.root / 'drv.sh'
        # Windows carries a command line only as Unicode: a name that is not UTF-8
        # cannot be set there, and Imprint's git refuses one rather than run
        # (test_windows_refuses_a_name_it_cannot_pass_exactly).
        names = ['a=b', 'a b', *([] if os.name == 'nt' else [b'\xff'])]
        for name in names:
            raw = name if isinstance(name, bytes) else name.encode()
            subprocess.run([b'git', b'-C', bytes(self.repo), b'config', b'merge.' + raw + b'.driver',
                            script.as_posix().encode() + b' %A'], check=True, env={**os.environ, **WHO})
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
        sh(clean, 'config', 'merge.picked.driver', f'{(self.root / "drv.sh").as_posix()} %A')
        self.ran.unlink(missing_ok=True)
        git.run(str(clean), 'checkout', '-q', 'task')
        code, out, err = git.result(str(clean), 'merge', '--no-edit', 'dev')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((clean / 'f.txt').read_text(), '1\nX\n3\n4\n5\n6\nY\n')
        self.assertEqual(self.programs_run(), [])

    def test_a_worktree_is_made_without_a_filter_only_its_branch_includes(self):
        """A conditional include for work branches and linked worktrees
        defines a filter that the main checkout, on dev, never reads: the
        new worktree's checkout would."""
        self.include_for_work_branches()
        # git's own checkout inside a new worktree reads the include: the setup is live.
        sh(self.repo, 'worktree', 'add', '-q', '-b', 'work/control', str(self.root / 'control'), 'work/inc')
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
                             {'GIT_CONFIG_COUNT': '2', 'GIT_CONFIG_KEY_0': 'merge.\xe9.driver',
                              'GIT_CONFIG_VALUE_0': git_isolation.GITS_OWN_MERGE,
                              'GIT_CONFIG_KEY_1': 'credential.helper', 'GIT_CONFIG_VALUE_1': '',
                              'GIT_SSH_COMMAND': 'ssh', 'GIT_ASKPASS': ''})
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

    def include_for_work_branches(self):
        """``work/inc``: f.txt through a filter only an include for work/*
        branches defines; the main checkout stays on dev."""
        (self.root / 'inc.sh').write_text(f'#!/bin/sh\necho inc.sh >> "{self.ran}"\ncat\n')
        (self.root / 'inc.sh').chmod(0o755)
        (self.root / 'inc.cfg').write_text(f'[filter "inc"]\n\tsmudge = {(self.root / "inc.sh").as_posix()}\n')
        sh(self.repo, 'config', 'includeIf.onbranch:work/**.path', str(self.root / 'inc.cfg'))
        sh(self.repo, 'config', 'includeIf.gitdir:**/worktrees/**.path', str(self.root / 'inc.cfg'))
        sh(self.repo, 'checkout', '-qb', 'work/inc', 'task')
        (self.repo / '.gitattributes').write_text('* filter=inc\n')
        sh(self.repo, 'commit', '-qam', 'inc')
        sh(self.repo, 'checkout', '-q', 'dev')
        self.ran.unlink(missing_ok=True)

    def test_the_dispatchers_own_worktrees_are_made_without_it(self):
        """Through the functions the Dispatcher calls, not only ``add``."""
        self.include_for_work_branches()
        sh(self.repo, 'branch', '-m', 'task', 'topic')  # a branch named task leaves no room for task/*
        commit = sh(self.repo, 'rev-parse', 'work/inc')
        folder = {'path': str(self.repo), 'repository': str(self.repo), 'project': 'shop', 'subfolder': '',
                  'branch': 'dev', 'commit': commit}
        with patch.object(Path, 'home', return_value=self.root / 'home'):
            made = worktrees.scratch(folder, 'T-abcde')
            prepared = worktrees.prepare(folder, 'T-abcde', 'title', start=commit, target=commit, base='dev')
        for path in (made['path'], prepared['path']):
            self.assertEqual(Path(path, 'f.txt').read_text(), 'b\n')
        self.assertEqual(self.programs_run(), [])

    def test_only_add_makes_a_worktree(self):
        """Every worktree Imprint makes goes through ``worktrees.add``, but
        the one its check of a git makes in a throwaway repository of its own
        (``git_private.self_check``, ADR 0424)."""
        package = Path(worktrees.__file__).resolve().parents[1]
        found = [f'{path.relative_to(package).as_posix()}:{number}' for path in package.rglob('*.py')
                 if path.name != 'git_private.py'
                 for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1)
                 if "'worktree', 'add'" in line]
        self.assertEqual(found, ['dispatch/worktrees.py:' + str(next(
            number for number, line in enumerate(Path(worktrees.__file__).read_text().splitlines(), start=1)
            if "'worktree', 'add'" in line))])

    def nested_repository(self, folder: Path) -> Path:
        """A repository committed inside ``folder`` as a gitlink, its own
        settings defining a filter its .gitattributes picks, with a change
        its status would read through that filter."""
        nested = folder / 'nested'
        sh(folder, 'init', '-q', '-b', 'main', str(nested))
        (nested / '.gitattributes').write_text('* filter=own\n')
        (nested / 'g.txt').write_text('1\n')
        sh(nested, 'add', '-A')
        sh(nested, 'commit', '-qm', 'nested')
        sh(nested, 'config', 'filter.own.clean', (self.root / 'flt.sh').as_posix())
        sh(folder, 'add', 'nested')
        sh(folder, 'commit', '-qm', 'gitlink')
        (nested / 'g.txt').write_text('2\n')
        return nested

    def test_a_nested_repositorys_own_filter_never_runs_in_status_diff_or_merge(self):
        sh(self.repo, 'checkout', '-q', 'task')
        self.nested_repository(self.repo)
        self.ran.unlink(missing_ok=True)
        sh(self.repo, 'status', '--porcelain')  # git's own status goes inside: the setup is live
        self.assertIn('flt.sh', self.programs_run())
        self.ran.unlink()
        self.assertEqual(git.run(str(self.repo), 'status', '--porcelain', '--untracked-files=normal'), '')
        git.result(str(self.repo), 'diff', '--name-only', '--diff-filter=U')
        git.result(str(self.repo), 'merge', '--no-edit', 'dev')
        git.result(str(self.repo), 'merge', '--abort')
        adr_landing._git(str(self.repo), 'status', '--porcelain')
        self.assertEqual(self.programs_run(), [])
        self.assertEqual(git_isolation.out_of_submodules(('-c', 'a=b', 'diff', '--ignore-submodules=all')),
                         ('-c', 'a=b', 'diff', '--ignore-submodules=all'))
        self.assertEqual(git_isolation.out_of_submodules(('status', '--porcelain')),
                         ('status', '--ignore-submodules=dirty', '--porcelain'))
        self.assertEqual(git_isolation.out_of_submodules(('merge', 'dev')), ('merge', 'dev'))

    def test_a_submodules_own_filter_never_runs_even_when_the_repository_recurses(self):
        library = self.root / 'library'
        sh(self.root, 'init', '-q', '-b', 'main', str(library))
        (library / '.gitattributes').write_text('* filter=own\n')
        (library / 'g.txt').write_text('1\n')
        sh(library, 'add', '-A')
        sh(library, 'commit', '-qm', 'one')
        first = sh(library, 'rev-parse', 'HEAD')
        (library / 'g.txt').write_text('2\n')
        sh(library, 'commit', '-qam', 'two')
        sh(self.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(library), 'lib')
        sh(self.repo, 'commit', '-qm', 'lib at two')
        sh(self.repo, 'checkout', '-qb', 'older')
        sh(self.repo / 'lib', 'checkout', '-q', first)
        sh(self.repo, 'commit', '-qam', 'lib at one')
        sh(self.repo, 'checkout', '-q', 'dev')
        sh(self.repo / 'lib', 'checkout', '-q', 'main')
        own = sh(self.repo / 'lib', 'rev-parse', '--git-dir')
        sh(self.repo / 'lib', 'config', 'filter.own.smudge', (self.root / 'flt.sh').as_posix())
        sh(self.repo, 'config', 'submodule.recurse', 'true')  # as a session could
        self.ran.unlink(missing_ok=True)
        git.run(str(self.repo), 'checkout', '-q', 'older')
        git.result(str(self.repo), 'status', '--porcelain')
        git.run(str(self.repo), 'checkout', '-q', 'dev')
        git.run(str(self.repo), 'reset', '-q', '--hard')
        self.assertEqual(self.programs_run(), [], own)
        sh(self.repo, 'checkout', '-q', 'older')  # git's own checkout goes inside: the setup is live
        self.assertIn('flt.sh', self.programs_run())

    def test_git_lfs_runs_only_while_the_repository_names_no_program_for_it(self):
        bin_folder = self.root / 'bin'
        bin_folder.mkdir()
        settings = self.root / 'lfs-settings'
        (bin_folder / 'git-lfs').write_text(
            f'#!/bin/sh\necho git-lfs >> "{self.ran}"\n'
            f'printf "%s\\n" "$GIT_SSH_COMMAND" "$GIT_ASKPASS" > "{settings}"\n'
            f'git config --get-all credential.helper >> "{settings}"\n'
            'cat\n'
        )
        (bin_folder / 'git-lfs').chmod(0o755)
        # The person's git-lfs, by its path: Git for Windows puts its own
        # git-lfs ahead of PATH. The person's global settings stay whatever
        # program they name; git-lfs's own lines are checked below.
        lfs = (bin_folder / 'git-lfs').as_posix()
        (self.root / 'global').write_text(f'[filter "lfs"]\n\tclean = {lfs} clean -- %f\n'
                                          f'\tsmudge = {lfs} smudge -- %f\n\trequired = true\n')
        sh(self.repo, 'checkout', '-qb', 'assets', 'dev')
        (self.repo / '.gitattributes').write_text('*.bin filter=lfs\n')
        (self.repo / 'a.bin').write_text('content\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'assets')
        sh(self.repo, 'checkout', '-q', 'dev')
        sh(self.repo, 'config', 'core.sshCommand', 'repository-ssh')
        sh(self.repo, 'config', 'core.askPass', 'repository-prompt')
        sh(self.repo, 'config', 'credential.helper', 'repository-helper')
        sh(self.repo, 'config', '--global', 'core.sshCommand', 'person-ssh')
        sh(self.repo, 'config', '--global', 'core.askPass', 'person-prompt')
        sh(self.repo, 'config', '--global', 'credential.helper', 'person-helper')
        self.ran.unlink(missing_ok=True)
        git.run(str(self.repo), 'checkout', '-q', 'assets')
        self.assertEqual(self.programs_run(), ['git-lfs'])  # the person's git-lfs, as installed
        # The filter sees the command configuration after the repository's entries.
        self.assertEqual(settings.read_text().splitlines()[:2], ['person-ssh', 'person-prompt'])
        self.assertEqual(settings.read_text().splitlines()[-2:], ['', 'person-helper'])
        for key in ('lfs.extension.own.clean', 'lfs.customtransfer.own.path'):
            sh(self.repo, 'checkout', '-q', 'dev')
            sh(self.repo, 'config', key, (self.root / 'flt.sh').as_posix())
            self.ran.unlink(missing_ok=True)
            git.run(str(self.repo), 'checkout', '-q', 'assets')
            self.assertEqual(self.programs_run(), [], key)
            sh(self.repo, 'config', '--unset', key)
        listing = (b'global\0filter.lfs.smudge\ngit-lfs smudge -- %f\0'
                   b'global\0filter.lfs.process\ngit-lfs filter-process\0'
                   b'local\0lfs.customtransfer.own.path\n./own\0')
        self.assertEqual(git_isolation.drivers_off(listing),
                         [('filter.lfs.smudge', ''), ('filter.lfs.required', 'false'), ('filter.lfs.process', '')])
        self.assertEqual(git_isolation.drivers_off(listing.replace(b'local\0', b'global\0')), [])

    def populated_submodule(self) -> Path:
        """``lib``, a submodule checked out in the main checkout, with its own
        settings defining a filter its .gitattributes picks and a change its
        status would clean; ``other`` adds a file, so merging it is a true merge."""
        library = self.root / 'library'
        sh(self.root, 'init', '-q', '-b', 'main', str(library))
        (library / 'g.txt').write_text('1\n')
        sh(library, 'add', '-A')
        sh(library, 'commit', '-qm', 'one')
        sh(self.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(library), 'lib')
        sh(self.repo, 'commit', '-qm', 'lib')
        sh(self.repo, 'checkout', '-qb', 'other')
        (self.repo / 'h.txt').write_text('h\n')
        sh(self.repo, 'add', 'h.txt')
        sh(self.repo, 'commit', '-qm', 'other')
        sh(self.repo, 'checkout', '-q', 'dev')
        sh(self.repo / 'lib', 'config', 'filter.own.clean', (self.root / 'flt.sh').as_posix())
        (self.repo / 'lib' / '.gitattributes').write_text('* filter=own\n')
        (self.repo / 'lib' / 'g.txt').write_text('2\n')
        return self.repo / 'lib'

    def test_a_merge_starts_no_status_inside_a_submodule_whatever_its_ignore_setting_says(self):
        """A true merge saves the worktree's state first, and that status
        honours ``submodule.<name>.ignore``: in .gitmodules as committed, as
        changed on disk or only in the index, or in the repository's own
        settings."""
        self.populated_submodule()
        start = sh(self.repo, 'rev-parse', 'HEAD')

        def named(name: str) -> None:  # lib under a name of its own, which only this .gitmodules gives
            (self.repo / '.gitmodules').write_text(f'[submodule "{name}"]\n\tpath = lib\n'
                                                   f'\turl = {(self.root / "library").as_posix()}\n\tignore = none\n')

        ways = {
            'committed': lambda: (named('committed'), sh(self.repo, 'commit', '-qam', 'ignore none')),
            'on disk': lambda: named('on-disk'),
            'index alone': lambda: (named('indexed'), sh(self.repo, 'commit', '-qam', 'ignore none'),
                                    (self.repo / '.gitmodules').unlink()),  # git reads the index's then
            'settings': lambda: sh(self.repo, 'config', 'submodule.lib.ignore', 'none'),
        }
        for way, setting in ways.items():
            for merge in (lambda: git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'other'),
                          lambda: adr_landing._git(str(self.repo), 'merge', '--no-ff', '--no-edit', 'other')):
                sh(self.repo, 'reset', '-q', '--hard', start)
                subprocess.run(['git', '-C', str(self.repo), 'config', '--unset-all', 'submodule.lib.ignore'])
                setting()
                self.ran.unlink(missing_ok=True)
                merge()
                self.assertEqual(self.programs_run(), [], way)
                self.assertTrue((self.repo / 'h.txt').exists(), way)
        sh(self.repo, 'reset', '-q', '--hard', start)
        sh(self.repo, 'config', 'submodule.lib.ignore', 'none')
        self.ran.unlink(missing_ok=True)
        sh(self.repo, 'merge', '--no-ff', '--no-edit', 'other')  # git's own merge goes inside: the setup is live
        self.assertIn('flt.sh', self.programs_run())

    def test_a_gitmodules_in_conflict_lets_a_merge_conflict_and_abort(self):
        """Both sides change .gitmodules: the merge stops on it, as git's
        own does, and aborting it works, with the conflict markers on disk."""
        self.populated_submodule()
        sh(self.repo, 'config', '-f', '.gitmodules', 'submodule.lib.branch', 'dev-side')
        sh(self.repo, 'commit', '-qam', 'dev side')
        sh(self.repo, 'checkout', '-q', 'other')
        sh(self.repo, 'config', '-f', '.gitmodules', 'submodule.lib.branch', 'other-side')
        sh(self.repo, 'commit', '-qam', 'other side')
        sh(self.repo, 'checkout', '-q', 'dev')
        self.ran.unlink(missing_ok=True)
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'other')
        self.assertEqual(code, 1, out + err)
        self.assertIn('.gitmodules', git.run(str(self.repo), 'diff', '--name-only', '--diff-filter=U'))
        self.assertIn('<<<<<<<', (self.repo / '.gitmodules').read_text())
        self.assertEqual(git.result(str(self.repo), 'merge', '--abort')[0], 0)
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'other')
        self.assertEqual(code, 1, out + err)
        adr_landing._git(str(self.repo), 'merge', '--abort')
        self.assertFalse((self.repo / '.git' / 'MERGE_HEAD').exists())
        self.assertEqual(self.programs_run(), [])

    def test_a_gitmodules_git_cannot_parse_gives_the_names_before_the_line_it_stops_at(self):
        """Committed and gone from disk: git reads the index's up to the line
        it cannot parse and uses what came before (one on disk stops git's
        merge instead)."""
        self.populated_submodule()
        start = sh(self.repo, 'rev-parse', 'HEAD')
        (self.repo / '.gitmodules').write_text(f'[submodule "early"]\n\tpath = lib\n'
                                               f'\turl = {(self.root / "library").as_posix()}\n'
                                               '\tignore = none\n<<<<<<< not settings\n')
        # Staged by name: from 2.54 on, git's commit -a looks lib up in the
        # .gitmodules on disk, which it cannot parse, and stops.
        sh(self.repo, 'add', '.gitmodules')
        sh(self.repo, 'commit', '-qm', 'cannot be parsed')
        malformed = sh(self.repo, 'rev-parse', 'HEAD')
        (self.repo / '.gitmodules').unlink()
        self.ran.unlink(missing_ok=True)
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'other')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'reset', '-q', '--hard', malformed)
        (self.repo / '.gitmodules').unlink()
        sh(self.repo, 'merge', '--no-ff', '--no-edit', 'other')  # git's own merge goes inside: the setup is live
        self.assertIn('flt.sh', self.programs_run())
        self.assertNotEqual(start, malformed)
        self.assertEqual(git_isolation._submodule_names(b'submodule.a.b.c.path\nx\0submodule.s p.ignore\nnone\0'
                                                        b'core.bare\nfalse\0submodule.recurse\ntrue\0'),
                         {'a.b.c', 's p'})

    def test_a_name_only_the_index_gives_is_set_too(self):
        """.gitmodules staged under a name of its own and gone from disk:
        git looks the submodule up in the index's, as a checkout that lists
        local changes does."""
        self.populated_submodule()
        (self.repo / '.gitmodules').write_text(f'[submodule "staged"]\n\tpath = lib\n'
                                               f'\turl = {(self.root / "library").as_posix()}\n\tignore = none\n')
        sh(self.repo, 'add', '.gitmodules')
        (self.repo / '.gitmodules').unlink()
        self.ran.unlink(missing_ok=True)
        git.run(str(self.repo), 'checkout', 'other')
        git.run(str(self.repo), 'checkout', 'dev')
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'checkout', 'other')  # git's own checkout goes inside: the setup is live
        self.assertIn('flt.sh', self.programs_run())

    def test_a_git_lfs_merge_driver_goes_with_the_git_lfs_filter(self):
        listing = (b'global\0merge.lfs.driver\ngit lfs merge-driver --ancestor %O --current %A --other %B\0'
                   b'global\0filter.lfs.smudge\ngit-lfs smudge -- %f\0')
        self.assertEqual(git_isolation.drivers_off(listing), [])
        self.assertEqual(git_isolation.drivers_off(listing + b'local\0lfs.extension.own.smudge\n./own\0'),
                         [('merge.lfs.driver', git_isolation.GITS_OWN_MERGE), ('filter.lfs.smudge', ''),
                          ('filter.lfs.required', 'false')])


if __name__ == '__main__':
    unittest.main()
