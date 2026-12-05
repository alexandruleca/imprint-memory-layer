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


if __name__ == '__main__':
    unittest.main()
