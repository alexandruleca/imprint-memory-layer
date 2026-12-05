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
from imprint.dispatch import git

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
        listing = ('local\tmerge.picked.driver ./drv.sh %A\n'
                   'local\tfilter.lfs.smudge git-lfs smudge -- %f\n'
                   'local\tfilter.lfs.process git-lfs filter-process\n'
                   'local\tfilter.lfs.clean ./not-git-lfs\n'
                   'global\tfilter.mine.smudge ./mine\n'
                   'command\tdiff.ours.textconv ./ours\n'
                   'worktree\tdiff.picked.textconv ./cnv.sh\n')
        self.assertEqual(git_isolation.drivers_off(listing),
                         ('-c', 'merge.picked.driver=', '-c', 'filter.lfs.clean=', '-c', 'filter.lfs.required=false',
                          '-c', 'diff.picked.textconv='))
        self.assertFalse(git_isolation.needs_drivers_off(('rev-parse', 'HEAD')))
        self.assertFalse(git_isolation.needs_drivers_off(('-c', 'core.hooksPath=/x', 'push', 'origin')))
        self.assertTrue(git_isolation.needs_drivers_off(('-c', 'a=b', 'merge', 'dev')))
        self.assertTrue(git_isolation.needs_drivers_off(('worktree', 'add', 'x')))
        self.assertFalse(git_isolation.needs_drivers_off(('hash-object', '--no-filters', '--', 'x')))
        self.assertTrue(git_isolation.needs_drivers_off(('hash-object', '--', 'x')))


if __name__ == '__main__':
    unittest.main()
