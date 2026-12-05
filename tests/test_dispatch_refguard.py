"""The refs a Dispatched run must leave alone, recorded and compared (refguard)."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from imprint.dispatch import git, refguard

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def sh(folder, *args):
    return subprocess.run(['git', '-C', str(folder), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class RefGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'repo'
        self.repo.mkdir()
        sh(self.repo, 'init', '-q', '-b', 'dev')
        sh(self.repo, 'commit', '--allow-empty', '-q', '-m', 'first')
        sh(self.repo, 'branch', 'feature')
        sh(self.repo, 'tag', 'v1')
        self.worktree = Path(temp.name) / 'wt'
        sh(self.repo, 'worktree', 'add', '-q', '-b', 'task/abcde-work', str(self.worktree))
        sh(self.repo, 'branch', 'land/abcde-session-1')

    def test_the_snapshot_holds_branches_tags_and_head_but_not_task_or_land_branches(self):
        seen = refguard.snapshot(str(self.repo))

        self.assertEqual(sorted(seen['refs']), ['refs/heads/dev', 'refs/heads/feature', 'refs/tags/v1'])
        self.assertEqual(seen['head'], 'refs/heads/dev')
        self.assertEqual(seen['path'], str(self.repo))

    def test_work_on_task_branches_changes_nothing_it_watches(self):
        before = refguard.snapshot(str(self.repo))
        sh(self.worktree, 'commit', '--allow-empty', '-q', '-m', 'the run works')
        sh(self.repo, 'branch', 'task/fghij-another')
        sh(self.repo, 'branch', '-D', 'land/abcde-session-1')

        self.assertEqual(refguard.check(json.dumps(before)), [])

    def test_every_other_change_is_named(self):
        before = refguard.snapshot(str(self.repo))
        old = sh(self.repo, 'rev-parse', 'dev')
        sh(self.worktree, 'commit', '--allow-empty', '-q', '-m', 'the run works')
        sh(self.worktree, 'update-ref', 'refs/heads/dev', 'HEAD')
        sh(self.worktree, 'branch', '-D', 'feature')
        sh(self.worktree, 'tag', 'v2')
        new = sh(self.repo, 'rev-parse', 'dev')

        self.assertEqual(refguard.check(json.dumps(before)), [
            f'refs/heads/dev moved from {old[:12]} to {new[:12]}',
            f'refs/heads/feature was deleted; it was at {old[:12]}',
            f'refs/tags/v2 was created at {new[:12]}',
        ])

    def test_a_replace_ref_is_named(self):
        before = refguard.snapshot(str(self.repo))
        old = sh(self.repo, 'rev-parse', 'dev')
        sh(self.worktree, 'commit', '--allow-empty', '-q', '-m', 'the run works')
        new = sh(self.worktree, 'rev-parse', 'HEAD')
        sh(self.worktree, 'replace', old, new)

        self.assertEqual(refguard.check(json.dumps(before)), [f'refs/replace/{old} was created at {new[:12]}'])

    def test_the_main_checkouts_head_is_watched_named_or_detached(self):
        before = refguard.snapshot(str(self.repo))
        old = sh(self.repo, 'rev-parse', 'dev')
        sh(self.repo, 'checkout', '-q', '--detach')

        self.assertEqual(refguard.check(json.dumps(before)),
                         [f"the main checkout's HEAD changed from refs/heads/dev to commit {old[:12]}"])

    def test_no_snapshot_means_nothing_to_compare(self):
        self.assertEqual(refguard.check(None), [])
        self.assertEqual(refguard.check(''), [])

    def test_a_repository_git_cannot_read_raises(self):
        before = json.dumps({'path': str(self.repo / 'gone'), 'refs': {}, 'head': ''})
        with self.assertRaises(git.GitError):
            refguard.check(before)

    def test_the_note_lists_each_change_and_where_to_look(self):
        text = refguard.notice(['refs/heads/dev moved from a to b'], '/code/shop')

        self.assertIn('\n~~~\nrefs/heads/dev moved from a to b\n~~~\n', text)
        self.assertIn('Imprint did not make these changes', text)
        self.assertIn('\n~~~\n/code/shop\n~~~', text)

    def test_the_note_addresses_no_one_and_fits_one_comment_however_many_refs_moved(self):
        from imprint.tasks.comments import _mentions
        from imprint.tasks.validation import TEXT_CHARS
        moved = ['refs/heads/' + 'b' * 5000 + ' was created at 0123456789ab']
        moved += [f'refs/tags/x-@{"a" * 70}{n} was created at 0123456789ab' for n in range(400)]
        text = refguard.notice(moved, '/code/@shop')

        self.assertEqual(_mentions(text), [])
        self.assertLess(len(text), TEXT_CHARS)
        self.assertIn('\n~~~\nrefs/heads/' + 'b' * (refguard.LINE_CHARS - 12) + '…\n', text)
        self.assertIn(moved[1], text)
        self.assertIn(moved[refguard.LISTED - 1], text)
        self.assertNotIn(moved[refguard.LISTED], text)
        self.assertIn(f'\nand {len(moved) - refguard.LISTED} more\n', text)

    def test_a_changed_head_is_listed_however_many_refs_moved(self):
        moved = [f'refs/tags/v{n:03d} was created at 0123456789ab' for n in range(60)]
        moved.append("the main checkout's HEAD changed from refs/heads/main to refs/heads/other")
        text = refguard.notice(moved, '/code/shop')

        self.assertIn("\n~~~\nthe main checkout's HEAD changed from refs/heads/main to refs/heads/other\n", text)
        self.assertIn('\nand 11 more\n', text)


if __name__ == '__main__':
    unittest.main()
