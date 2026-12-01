"""Whether a Task's work is in a base without ancestry (ADR 0286)."""

import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from imprint.dispatch import guards, git


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _commit(cwd: Path, path: str, text: str, message: str) -> str:
    (cwd / path).parent.mkdir(parents=True, exist_ok=True)
    (cwd / path).write_text(text)
    _git(cwd, 'add', path)
    _git(cwd, 'commit', '-qm', message)
    return _git(cwd, 'rev-parse', 'HEAD')


class LandedCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        guards._landing_cache.clear()
        self.addCleanup(guards._landing_cache.clear)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        _git(self.repo, 'init', '-q', '-b', 'dev')
        _git(self.repo, 'config', 'user.name', 'Alex Example')
        _git(self.repo, 'config', 'user.email', 'alex@example.test')
        self.base = _commit(self.repo, 'README.md', 'start\n', 'start')
        self.task = {'id': 'T-abc12', 'created_at': time.time() - 60,
                     'last_checkpoint': {'branch': 'task/abc12-work'}}

    def path(self) -> str:
        return str(self.repo)

    def branch_work(self, *, name='task/abc12-work', file='feature.py', text='feature\n',
                    message='Work on T-abc12') -> str:
        _git(self.repo, 'checkout', '-qb', name)
        tip = _commit(self.repo, file, text, message)
        _git(self.repo, 'checkout', '-q', 'dev')
        return tip

    def test_squash_merge_with_later_change_to_same_lines_is_landed(self):
        work = self.branch_work(text='from work\n')
        # Squash onto dev: one commit naming the Task, tree matches work.
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '--squash', '-q', 'task/abc12-work')
        _git(self.repo, 'commit', '-qm', 'Task/abc12 work on feature (#1)')
        squash = _git(self.repo, 'rev-parse', 'HEAD')
        # Later change on the same lines on the base.
        _commit(self.repo, 'feature.py', 'from work\nand fixed\n', 'fix after squash')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertFalse(git.is_ancestor(self.path(), work, base))
        self.assertTrue(git.content_noop(self.path(), base, work))
        found = guards.landing(self.path(), self.task, work, base, branch='task/abc12-work')
        self.assertEqual(found[0], 'evidence')
        self.assertEqual(found[1], squash)

    def test_cherry_pick_is_landed(self):
        work = self.branch_work(text='picked\n', message='T-abc12: add feature')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'other.md', 'meanwhile\n', 'meanwhile on base')
        _git(self.repo, 'cherry-pick', work)
        # Message names the Task; the cherry-picked commit is a new hash.
        _git(self.repo, 'commit', '--amend', '-qm', 'T-abc12: add feature (cherry-picked)')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertFalse(git.is_ancestor(self.path(), work, base))
        found = guards.landing(self.path(), self.task, work, base, branch='task/abc12-work')
        self.assertEqual(found[0], 'evidence')
        self.assertTrue(guards.landed(self.path(), self.task, work, base, branch='task/abc12-work'))

    def test_rebase_merge_is_landed(self):
        work = self.branch_work(text='rebased\n')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'other.md', 'meanwhile\n', 'meanwhile on base')
        _git(self.repo, 'checkout', '-q', 'task/abc12-work')
        _git(self.repo, 'rebase', 'dev')
        rebased = _git(self.repo, 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', 'dev')
        # Rebase-merge style: merge commit whose message names the Task.
        _git(self.repo, 'merge', '-q', '--no-ff', '-m', 'Merge pull request #2 (T-abc12)', 'task/abc12-work')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        # Original work tip is not an ancestor after rebase; rebased tip is.
        self.assertFalse(git.is_ancestor(self.path(), work, base))
        self.assertTrue(git.is_ancestor(self.path(), rebased, base))
        found = guards.landing(self.path(), self.task, rebased, base, branch='task/abc12-work')
        self.assertEqual(found, ('ancestor', rebased))

    def test_evidence_with_only_part_of_the_work_merged_is_not_landed(self):
        _git(self.repo, 'checkout', '-qb', 'task/abc12-work')
        _commit(self.repo, 'a.py', 'A\n', 'T-abc12 part A')
        _commit(self.repo, 'b.py', 'B\n', 'T-abc12 part B')
        work = _git(self.repo, 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', 'dev')
        # Squash only the first file onto the base, still naming the Task.
        _git(self.repo, 'checkout', '-qb', 'partial', 'dev')
        (self.repo / 'a.py').write_text('A\n')
        _git(self.repo, 'add', 'a.py')
        _git(self.repo, 'commit', '-qm', 'Task/abc12 partial (#3)')
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '-q', '--ff-only', 'partial')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertTrue(git.commits_naming(self.path(), base, ['T-abc12', 'Task/abc12']))
        self.assertFalse(git.content_noop(self.path(), base, work))
        self.assertIsNone(guards.landing(self.path(), self.task, work, base, branch='task/abc12-work'))

    def test_never_merged_conflicting_branch_without_evidence_is_not_landed(self):
        work = self.branch_work(file='README.md', text='replaced\n', message='divergent edit')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'README.md', 'also replaced\n', 'base moved elsewhere')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertTrue(git.content_noop(self.path(), base, work))  # -Xours keeps base
        self.assertFalse(git.commits_naming(self.path(), base, guards._evidence_needles('T-abc12', 'task/abc12-work'),
                                            since=self.task['created_at']))
        self.assertIsNone(guards.landing(self.path(), self.task, work, base, branch='task/abc12-work'))

    def test_recorded_landing_commit_is_landed(self):
        work = self.branch_work()
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '--squash', '-q', 'task/abc12-work')
        _git(self.repo, 'commit', '-qm', 'landed by hand')
        landing = _git(self.repo, 'rev-parse', 'HEAD')
        # Checkpoint was updated to the landing commit on the base.
        self.assertEqual(guards.landing(self.path(), self.task, landing, landing), ('ancestor', landing))
        self.assertNotEqual(work, landing)

    def test_missing_local_commit_uses_remote_branch_tip(self):
        bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', '-b', 'dev', str(bare))
        _git(self.repo, 'remote', 'add', 'origin', str(bare))
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev')
        work = self.branch_work(text='on remote\n', message='T-abc12 remote tip')
        _git(self.repo, 'push', '-q', '-u', 'origin', 'task/abc12-work')
        # Squash onto remote dev and advance it.
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '--squash', '-q', 'task/abc12-work')
        _git(self.repo, 'commit', '-qm', 'Task/abc12 (#4)')
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        base = _git(self.repo, 'rev-parse', 'HEAD')
        # Checkpoint names a commit that is not in this repository; the branch tip is.
        missing = 'a' * 40
        self.assertFalse(git.has_commit(self.path(), missing))
        tip = guards.work_commit(self.path(), missing, 'task/abc12-work', remote='origin', fetch=False)
        self.assertEqual(tip, work)
        self.assertTrue(guards.landed(self.path(), self.task, tip, base, branch='task/abc12-work'))

    def test_a_negative_answer_against_a_ref_rechecks_when_the_tip_moves(self):
        """Caching None against a symbolic ref must not stick after a squash
        advances that ref's tip (Deploy passes refs/remotes/…; ADR 0286)."""
        work = self.branch_work()
        base_ref = 'refs/heads/dev'
        self.assertIsNone(guards.landing(self.path(), self.task, work, base_ref, branch='task/abc12-work'))
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '--squash', '-q', 'task/abc12-work')
        _git(self.repo, 'commit', '-qm', 'Task/abc12 squash')
        landing = _git(self.repo, 'rev-parse', 'HEAD')
        found = guards.landing(self.path(), self.task, work, base_ref, branch='task/abc12-work')
        self.assertEqual(found, ('evidence', landing))


if __name__ == '__main__':
    unittest.main()
