"""Imprint's git in a linked worktree binds to that worktree's own git-dir."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import git_isolation
from imprint.dispatch import git

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
       'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def sh(folder, *args):
    return subprocess.run(
        ['git', '-C', str(folder), *args], check=True, capture_output=True, text=True,
        env={**os.environ, **WHO}).stdout.strip()


class LinkedWorktreeGitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo = root / 'repo'
        self.repo.mkdir()
        sh(self.repo, 'init', '-q', '-b', 'dev')
        sh(self.repo, 'commit', '--allow-empty', '-q', '-m', 'first')
        self.worktree = root / 'wt'
        sh(self.repo, 'worktree', 'add', '-q', '-b', 'task/abcde-work', str(self.worktree))
        posix = patch.object(git_isolation, 'windows_host', return_value=False)  # one set of settings on any host
        posix.start()
        self.addCleanup(posix.stop)
        self.isolated = list(git_isolation.prefix())  # Imprint's own git (ADR 0349 and the records amending it)
        self.other = root / 'other'
        self.other.mkdir()
        sh(self.other, 'init', '-q', '-b', 'dev')
        (self.other / 'secret.txt').write_text('from-other\n', encoding='utf-8')
        sh(self.other, 'add', 'secret.txt')
        sh(self.other, 'commit', '-q', '-m', 'other')

    def rewrite_git_file(self, text: str) -> None:
        """Replace the worktree's .git file, which Git for Windows marks
        hidden, and Windows opens no hidden file for overwriting."""
        (self.worktree / '.git').unlink()
        (self.worktree / '.git').write_text(text, encoding='utf-8')

    def test_a_linked_worktree_runs_with_its_own_git_dir_and_work_tree(self):
        admin = (self.worktree / '.git').read_text(encoding='utf-8').split(':', 1)[1].strip()
        argv, _ = git.command(str(self.worktree), 'rev-parse', '--show-toplevel')

        at = len(self.isolated)
        self.assertEqual(argv[:at], self.isolated)
        self.assertEqual(argv[at], f'--git-dir={admin}')
        self.assertEqual(argv[at + 1], f'--work-tree={self.worktree}')
        self.assertEqual(Path(git.run(str(self.worktree), 'rev-parse', '--show-toplevel')),
                         self.worktree.resolve())  # Git for Windows prints C:/…

    def test_a_main_checkout_still_uses_minus_c(self):
        argv, _ = git.command(str(self.repo), 'status')

        self.assertEqual(argv[:len(self.isolated) + 2], [*self.isolated, '-C', str(self.repo)])

    def test_a_link_that_names_another_repository_is_refused(self):
        foreign = Path(self.worktree).parent / 'foreign'
        sh(self.other, 'worktree', 'add', '-q', '-b', 'task/other-work', str(foreign))
        self.rewrite_git_file((foreign / '.git').read_text(encoding='utf-8'))

        with self.assertRaises(git.GitError) as raised:
            git.run(str(self.worktree), 'rev-parse', 'HEAD')
        self.assertIn('does not name this folder', str(raised.exception))

    def test_a_submodule_style_git_file_still_uses_minus_c(self):
        """A .git file that names a full git directory (no worktree gitdir record)
        keeps git -C, as submodules and separate git dirs do."""
        self.rewrite_git_file(f'gitdir: {self.other / ".git"}\n')

        argv, _ = git.command(str(self.worktree), 'rev-parse', 'HEAD')
        self.assertEqual(argv[:len(self.isolated) + 2], [*self.isolated, '-C', str(self.worktree)])
        self.assertEqual(Path(git.run(str(self.worktree), 'rev-parse', '--show-toplevel')),
                         self.worktree.resolve())  # Git for Windows prints C:/…

    def test_an_agent_worktree_without_a_gitdir_record_is_refused(self):
        """Under .imprint/worktrees (or .claude/worktrees), a .git file that is
        not a linked worktree is refused; the submodule-style -C fallback does not apply."""
        nest = tempfile.TemporaryDirectory()
        self.addCleanup(nest.cleanup)
        wt = Path(nest.name) / '.imprint' / 'worktrees' / 'proj' / 'T-abcde'
        wt.mkdir(parents=True)
        (wt / '.git').write_text(f'gitdir: {self.other / ".git"}\n', encoding='utf-8')

        with self.assertRaises(git.GitError) as raised:
            git.command(str(wt), 'rev-parse', 'HEAD')
        self.assertIn('does not name this folder', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
