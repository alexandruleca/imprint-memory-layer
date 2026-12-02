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
        self.assertEqual(found, ('evidence', base))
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


class OwnChangesCase(LandedCase):
    """Judged by the Task's own changes since its branch was made (ADR 0306)."""

    def squash(self, branch: str, message: str, *, rename: dict | None = None) -> str:
        """Squash ``branch`` onto dev as one commit, files moved as ``rename`` says."""
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '--squash', '-q', branch)
        for old, new in (rename or {}).items():
            _git(self.repo, 'mv', old, new)
        _git(self.repo, 'commit', '-qm', message)
        return _git(self.repo, 'rev-parse', 'HEAD')

    def test_a_stacked_task_squashed_without_its_parent_is_landed_by_its_own_changes(self):
        _git(self.repo, 'checkout', '-qb', 'task/par01-parent')
        parent = _commit(self.repo, 'parent.py', 'parent\n', 'feat: the parent Task (T-par01)')
        _git(self.repo, 'checkout', '-qb', 'task/abc12-work')
        work = _commit(self.repo, 'child.py', 'child\n', 'feat: the stacked Task (T-abc12)')
        _git(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'child.py').write_text('child\n')
        _git(self.repo, 'add', 'child.py')
        _git(self.repo, 'commit', '-qm', 'feat: the stacked Task (T-abc12) (#7)')
        squash = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertFalse(git.content_noop(self.path(), squash, work))  # the full merge base brings the parent too
        self.assertIsNone(guards.landing(self.path(), self.task, work, squash, branch='task/abc12-work'))
        guards._landing_cache.clear()
        self.assertEqual(guards.landing(self.path(), self.task, work, squash, branch='task/abc12-work', made=parent),
                         ('evidence', squash))

    def test_a_rebased_task_whose_lines_changed_later_is_landed_by_patch_id(self):
        work = self.branch_work(file='README.md', text='start\nfrom the Task\n',
                                message='fix(shop): keep the cart when the session ends')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'other.md', 'meanwhile\n', 'docs: something else meanwhile')
        _git(self.repo, 'cherry-pick', work)
        rebased = _git(self.repo, 'rev-parse', 'HEAD')
        _commit(self.repo, 'README.md', 'start\nfrom the Task, reworded\n', 'docs: reword the cart line')
        tip = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'),
                         ('rebased', rebased))

    def test_conflict_resolved_rebase_is_verified_at_the_landing_commit(self):
        subject = 'fix(shop): preserve the cart across sign-in'
        work = self.branch_work(file='README.md', text='keep cart\n', message=subject)
        _commit(self.repo, 'README.md', 'new sign-in flow\n', 'feat: change the sign-in flow')
        picked = subprocess.run(['git', '-C', self.path(), 'cherry-pick', work], capture_output=True)
        self.assertEqual(picked.returncode, 1)
        rebased = _commit(self.repo, 'README.md', 'keep cart\n', subject)
        self.assertTrue(_git(self.repo, 'cherry', rebased, work).startswith('+ '))
        tip = _commit(self.repo, 'README.md', 'retain basket\n', 'refactor: rename cart')
        self.assertEqual(guards.landing(self.path(), self.task, work, tip), ('rebased', rebased))

    def test_reverted_patch_equivalent_commit_is_not_landed(self):
        work = self.branch_work(message='feat(shop): save the cart')
        _commit(self.repo, 'other.md', 'meanwhile\n', 'docs: meanwhile')
        _git(self.repo, 'cherry-pick', work)
        _git(self.repo, 'revert', '--no-edit', 'HEAD')
        self.assertIsNone(guards.landing(self.path(), self.task, work, _git(self.repo, 'rev-parse', 'HEAD')))

    def test_mainline_messages_do_not_crowd_out_task_evidence(self):
        work = self.branch_work(file='a.py', text='def helper():\n    return 1\n', message='feat: add a helper')
        squash = self.squash('task/abc12-work', 'feat: add a helper (T-abc12)')
        (self.repo / 'a.py').unlink()
        (self.repo / 'b.py').write_text('def helper():\n    return 1\n\ndef other():\n    return 2\n')
        _git(self.repo, 'add', '-A')
        _git(self.repo, 'commit', '-qm', 'refactor: move helpers')
        for index in range(guards.EVIDENCE_KEPT):
            _commit(self.repo, 'merge.txt', str(index), 'Merge base dev')
        tip = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(guards.landing(self.path(), self.task, work, tip, branch='dev'),
                         ('evidence', squash))

    def test_divergent_commits_sharing_a_subject_are_not_rebased(self):
        """Same subject alone is not evidence: the patches must match (ADR 0319)."""
        work = self.branch_work(file='feature.py', text='task version\n',
                                message='feat: add the shopping cart feature')
        _git(self.repo, 'checkout', '-q', 'dev')
        tip = _commit(self.repo, 'other.py', 'unrelated version\n',
                      'feat: add the shopping cart feature')
        self.assertTrue(subprocess.run(
            ['git', '-C', self.path(), 'cherry', tip, work],
            capture_output=True, text=True, check=True).stdout.startswith('+ '))
        self.assertIsNone(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'))

    def test_conflicting_commits_sharing_a_subject_are_not_rebased(self):
        subject = 'fix(shop): preserve the cart across sign-in'
        work = self.branch_work(file='README.md', text='keep cart\n', message=subject)
        tip = _commit(self.repo, 'README.md', 'discard cart\n', subject)
        self.assertIsNone(guards.landing(self.path(), self.task, work, tip))

    def test_a_short_subject_proves_no_rebase(self):
        work = self.branch_work(file='README.md', text='start\nmine\n', message='wip')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'README.md', 'start\ntheirs\n', 'wip')
        tip = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertIsNone(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'))

    def test_squashed_work_whose_code_later_moved_is_landed_at_the_naming_commit(self):
        work = self.branch_work(file='a.py', text='def helper():\n    return 1\n', message='feat: add a helper')
        squash = self.squash('task/abc12-work', 'feat: add a helper (T-abc12) (#9)')
        (self.repo / 'a.py').unlink()
        (self.repo / 'b.py').write_text('def helper():\n    return 1\n\n\ndef other():\n    return 2\n')
        _git(self.repo, 'add', '-A')
        _git(self.repo, 'commit', '-qm', 'refactor: gather the helpers in b.py')
        tip = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'),
                         ('evidence', squash))

    def test_squashed_work_reverted_later_is_not_landed(self):
        work = self.branch_work(file='a.py', text='feature\n', message='feat: add a feature')
        squash = self.squash('task/abc12-work', 'feat: add a feature (T-abc12) (#10)')
        _git(self.repo, 'revert', '--no-edit', squash)
        _git(self.repo, 'commit', '--amend', '-qm', 'revert(shop): leave the feature out of this batch (T-abc12)')
        tip = _git(self.repo, 'rev-parse', 'HEAD')
        self.assertIsNone(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'))
        # Landed again after the revert: the newer naming commit counts.
        again = self.squash('task/abc12-work', 'feat: add the feature again (T-abc12) (#11)')
        self.assertEqual(guards.landing(self.path(), self.task, work, again, branch='task/abc12-work'),
                         ('evidence', again))

    def test_a_file_renamed_as_it_landed_counts_as_there(self):
        _git(self.repo, 'checkout', '-qb', 'task/abc12-work')
        _commit(self.repo, 'sql/0025_move.sql', 'ALTER TABLE a ADD b;\n', 'feat: move it')
        work = _commit(self.repo, 'move.go', 'package move\n', 'feat: the code that moves it')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'sql/0025_other.sql', 'CREATE TABLE c;\n', 'feat: another migration took 0025')
        squash = self.squash('task/abc12-work', 'feat: move it (T-abc12) (#12)',
                             rename={'sql/0025_move.sql': 'sql/0026_move.sql'})
        self.assertEqual(guards.landing(self.path(), self.task, work, squash, branch='task/abc12-work'),
                         ('evidence', squash))

    def test_an_added_file_found_elsewhere_proves_nothing_without_a_naming_commit(self):
        work = self.branch_work(file='copy.txt', text='start\n', message='feat: copy the readme')
        self.assertIsNone(guards.landing(self.path(), self.task, work, self.base, branch='task/abc12-work'))

    def test_the_same_changes_made_on_the_base_are_landed(self):
        work = self.branch_work(text='same\n', message='feat: one thing')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'other.md', 'meanwhile\n', 'docs: meanwhile')
        tip = _commit(self.repo, 'feature.py', 'same\n', 'feat: the same thing, written again')
        self.assertEqual(guards.landing(self.path(), self.task, work, tip, branch='task/abc12-work'),
                         ('content', tip))

    def test_a_board_read_asks_only_about_ancestry(self):
        work = self.branch_work(text='same\n', message='feat: one thing')
        with self.assertRaises(guards.Deferred):
            guards.landing(self.path(), self.task, work, self.base, branch='task/abc12-work', once=True)


if __name__ == '__main__':
    unittest.main()
