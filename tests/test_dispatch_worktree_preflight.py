"""A Task branch already checked out elsewhere passes over a dispatch (ADR 0285)."""

import shutil
from pathlib import Path

from imprint import tasks
from imprint.cli_tasks import _dispatch_status_text
from imprint.dispatch import dispatched, folders, git, guards, status, store, worktrees

from test_dispatch_takeover import TakeoverCase
from test_dispatch_run import _git


class WorktreePreflightTests(TakeoverCase):
    def occupied(self, task, *, locked=False, path=None):
        path = path or self.root / 'other checkout'
        branch = worktrees.branch_name(task, tasks.get(task)['title'])
        _git(self.repo, 'worktree', 'add', '-b', branch, str(path))
        if locked:
            _git(self.repo, 'worktree', 'lock', '--reason', 'interactive agent', str(path))
        return path, branch

    def assert_passed_over(self, task, path, branch, *, role='work', locked=False):
        before = store.runs_of(task)
        claims = [event for event in tasks.history(task) if event['kind'] == 'claimed']
        for _ in range(2):
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual(store.runs_of(task), before)
        self.assertEqual([event for event in tasks.history(task) if event['kind'] == 'claimed'], claims)
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertEqual(store.roles('default'), {role})
        notices = [c for c in tasks.get(task)['comments'] if 'passed over this Task' in c['text']]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]['to'], ['user'])
        self.assertIn(path.as_posix(), notices[0]['text'])
        self.assertIn('locked: interactive agent' if locked else 'unlocked', notices[0]['text'])
        shown = status.status('default')
        [skipped] = shown['skipped']
        # Git reports the checkout's real path: /private/var/... for macOS's /var/... temp folders.
        self.assertEqual((skipped['id'], skipped['role'], skipped['branch'], Path(skipped['path']).resolve(),
                          skipped['locked'], skipped['lock_reason']),
                         (task, role, branch, path.resolve(), locked, 'interactive agent' if locked else None))
        self.assertEqual(shown['next'], [])
        self.assertIn(f"Passed over {task}: {skipped['reason']}", _dispatch_status_text(shown))

    def test_locked_worktree_is_passed_over_until_free(self):
        path, branch = self.occupied(self.task, locked=True)
        status.set_roles('default', {'work'})
        self.assert_passed_over(self.task, path, branch, locked=True)
        self.assertTrue(path.is_dir())
        self.assertIn('locked interactive agent', git.run(str(self.repo), 'worktree', 'list', '--porcelain'))
        _git(self.repo, 'worktree', 'unlock', str(path))
        _git(self.repo, 'worktree', 'remove', str(path))
        self.assertEqual(self.dispatcher.dispatch()['task'], self.task)
        self.settle()
        self.assertEqual(status.status('default')['skipped'], [])

    def test_clean_unlocked_worktree_is_passed_over_and_the_next_task_can_start(self):
        path, branch = self.occupied(self.task)
        status.set_roles('default', {'work'})
        self.assert_passed_over(self.task, path, branch)
        later = tasks.create('Next', project='shop', status='ready', acceptance=['ok'], priority='P3')
        self.assertEqual(self.dispatcher.dispatch()['task'], later['id'])
        self.settle()
        self.assertTrue(path.is_dir())
        self.assertEqual(store.runs_of(self.task), [])

    def test_only_the_conflicting_missing_entry_is_pruned(self):
        path, branch = self.occupied(self.task)
        unrelated = self.root / 'another missing checkout'
        _git(self.repo, 'worktree', 'add', '--detach', str(unrelated))
        for missing in (path, unrelated):
            shutil.rmtree(missing)
        status.set_roles('default', {'work'})
        self.assertEqual(status.status('default')['next'][0]['id'], self.task)
        self.assertIn(path.as_posix(), git.run(str(self.repo), 'worktree', 'list', '--porcelain'))
        run = self.dispatcher.dispatch()
        self.assertEqual((run['task'], run['branch']), (self.task, branch))
        self.settle()
        listing = git.run(str(self.repo), 'worktree', 'list', '--porcelain')
        self.assertNotIn(path.as_posix(), listing)
        self.assertIn(unrelated.as_posix(), listing)

    def test_prunable_entry_with_a_directory_is_left_alone(self):
        path, branch = self.occupied(self.task)
        (path / '.git').unlink()
        self.assertIn('prunable', git.run(str(self.repo), 'worktree', 'list', '--porcelain'))
        status.set_roles('default', {'work'})
        self.assert_passed_over(self.task, path, branch)
        self.assertTrue(path.is_dir())

    def test_dispatcher_reuses_its_own_worktree(self):
        folder = folders.resolve('shop', 'default')
        prepared = worktrees.prepare(folder, self.task, tasks.get(self.task)['title'])
        status.set_roles('default', {'work'})
        run = self.dispatcher.dispatch()
        self.assertEqual((run['worktree'], run['branch']), (prepared['path'], prepared['branch']))
        self.settle()

    def test_own_worktree_off_the_task_branch_does_not_hide_the_other_checkout(self):
        folder = folders.resolve('shop', 'default')
        own = worktrees.location(folder, self.task)
        _git(self.repo, 'worktree', 'add', '--detach', own)
        path, branch = self.occupied(self.task, locked=True)
        status.set_roles('default', {'work'})
        self.assert_passed_over(self.task, path, branch, locked=True)

    def test_review_passes_over_the_branch_checked_out_elsewhere(self):
        worked = dispatched.run(self.task)
        path = self.root / 'review checkout'
        _git(self.repo, 'worktree', 'move', worked['worktree'], str(path))
        status.set_roles('default', {'review'})
        self.assert_passed_over(self.task, path, worked['branch'], role='review')

    def test_stale_takeover_passes_over_the_branch_checked_out_elsewhere(self):
        tasks.move(self.task, 'backlog')
        stale = self.stale()
        path, branch = self.occupied(stale)
        status.set_roles('default', {'work'})
        self.assert_passed_over(stale, path, branch)
        self.assertTrue(tasks.get(stale)['stale'])
