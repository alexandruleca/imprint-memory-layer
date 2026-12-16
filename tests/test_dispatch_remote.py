"""Task branches travel through the base branch's remote (ADR 0238)."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, landing, tasks, workspace_policy
from imprint.dispatch import dispatched, folders, git, guards, loop

from test_dispatch_loop import LoopCase
from test_dispatch_run import DispatchCase, _git, end, landing_settled


def _refs(bare: Path, pattern: str) -> list[str]:
    out = subprocess.run(['git', '--git-dir', str(bare), 'for-each-ref', '--format=%(refname)', pattern],
                         capture_output=True, text=True, check=True).stdout
    return out.split()


class RemoteCase(LoopCase):
    def setUp(self):
        super().setUp()
        guards._fetched.clear()
        self.addCleanup(guards._fetched.clear)
        self.bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', '-b', 'dev', str(self.bare))
        _git(self.repo, 'remote', 'add', 'origin', str(self.bare))
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev')
        # Another device's copy of the project, cloned before any Task branch exists.
        self.other = self.root / 'code' / 'shop-elsewhere'
        _git(self.root, 'clone', '-q', '-b', 'dev', str(self.bare), str(self.other))

    def advance(self, file, contents):
        """Another device lands a commit on the remote's dev; this checkout's dev stays behind."""
        (self.other / file).write_text(contents)
        _git(self.other, 'add', file)
        _git(self.other, 'commit', '-qm', 'Move the remote base')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        return git.run(str(self.other), 'rev-parse', 'HEAD')

    def worked_here(self) -> dict:
        """A Dispatched worker here commits on the Task's branch and moves the Task to Review."""
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', run)
        return run


class PushTests(RemoteCase):
    def test_device_off_pushes_committed_work_and_releases_the_task(self):
        from imprint import config_schema
        from imprint.dispatch import store
        from test_dispatch_loop import _until
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch('imprint.registry_files.apply_quietly'):
            run = self.dispatcher.dispatch()
            self.assertTrue(_until(self.record.exists))
            tree = Path(run['worktree'])
            (tree / 'started.txt').write_text('first step')
            _git(tree, 'add', 'started.txt')
            _git(tree, 'commit', '-qm', 'First step')
            tip = git.run(str(tree), 'rev-parse', 'HEAD')
            config_schema.set_value('tasks.enabled', 'false')
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'stopped')
        self.assertIsNone(tasks.get(self.task)['holder'])
        self.assertEqual(git.run(str(self.bare), 'rev-parse', run['branch']), tip)

    def test_a_run_that_reaches_review_has_its_branch_pushed_by_imprint(self):
        run = self.worked_here()
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [f"refs/heads/{run['branch']}"])
        tip = subprocess.run(['git', '--git-dir', str(self.bare), 'rev-parse', run['branch']],
                             capture_output=True, text=True, check=True).stdout.strip()
        here = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', run['branch']],
                              capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(tip, here)
        self.assertEqual(tip, tasks.handoff(self.task)['commit'])
        self.assertIn('pushed', run['detail'])

    def test_a_run_that_commits_and_asks_a_question_has_its_branch_pushed(self):
        """However a run ends, commits other devices cannot see are pushed (ADR 0329)."""
        with patch.dict(os.environ, {'FAKE_MODE': 'commit-then-ask'}):
            run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'stopped', run)
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [f"refs/heads/{run['branch']}"])
        tip = subprocess.run(['git', '--git-dir', str(self.bare), 'rev-parse', run['branch']],
                             capture_output=True, text=True, check=True).stdout.strip()
        here = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', run['branch']],
                              capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(tip, here)
        self.assertIn('so other devices can see its commits', str(tasks.history(self.task)))

    def test_a_run_that_fails_after_committing_has_its_branch_pushed(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'commit-then-fail'}):
            run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'failed', run)
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [f"refs/heads/{run['branch']}"])

    def test_a_run_that_ends_without_commits_pushes_nothing(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'ask'}):
            run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'stopped', run)
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [])
        self.assertNotIn('so other devices can see its commits', str(tasks.history(self.task)))

    def test_a_base_without_an_upstream_pushes_nothing_and_says_nothing(self):
        _git(self.repo, 'branch', '--unset-upstream', 'dev')
        self.worked_here()
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [])
        self.assertFalse([c for c in tasks.user_inbox(mark=False) if 'push' in c['text']])

    def test_a_failed_push_leaves_a_comment_and_the_task_in_review(self):
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        self.worked_here()
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        said = [c['text'] for c in tasks.user_inbox(mark=False) if 'could not push' in c['text']]
        self.assertEqual(len(said), 1, said)
        self.assertIn('origin', said[0])


class ReviewThenMovedTests(RemoteCase):
    """A work run that reached Review still finishes as review and is pushed
    when the Task has left Review by the time the run ends (ADR 0296)."""

    def _after_review(self, then_status: str) -> dict:
        marker = Path(str(self.record) + '.reviewed')
        with patch.dict(os.environ, {'FAKE_MODE': 'commit-then-hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not marker.exists():
                self.assertIsNone(session.step())
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never moved the Task to Review')
            self.assertEqual(tasks.get(self.task)['status'], 'review')
            tasks.move(self.task, then_status, actor=tasks.USER)
            Path(str(self.record) + '.stop').write_text('1')
            try:
                end(proc.pid)
            except PermissionError:
                pass
            ended = None
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.1)
        self.assertIsNotNone(ended, 'the run never ended')
        return ended

    def test_review_then_done_is_finished_and_pushed(self):
        ended = self._after_review('done')
        self.assertEqual(ended['outcome'], 'review', ended)
        self.assertIn('moved the Task to Review', ended['detail'])
        self.assertIn('pushed', ended['detail'])
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [f"refs/heads/{ended['branch']}"])
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])

    def test_review_then_ready_is_finished_and_pushed(self):
        ended = self._after_review('ready')
        self.assertEqual(ended['outcome'], 'review', ended)
        self.assertIn('pushed', ended['detail'])
        self.assertEqual(tasks.get(self.task)['status'], 'ready')
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [f"refs/heads/{ended['branch']}"])
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_a_run_that_never_reached_review_is_still_failed(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            ended = dispatched.run(self.task)
        self.assertEqual(ended['outcome'], 'failed', ended)
        self.assertIn('without moving the Task to Review', ended['detail'])
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [])
        self.assertEqual(guards.failures_in_a_row(), 1)


def _remote_tip(bare: Path, branch: str) -> str | None:
    out = subprocess.run(['git', '--git-dir', str(bare), 'rev-parse', '--verify', '--quiet', f'refs/heads/{branch}'],
                         capture_output=True, text=True)
    return out.stdout.strip() or None


class EarlyPushTests(RemoteCase):
    """A work run's branch is pushed as soon as its session's move to Review
    is seen, not when the session exits (ADR 0339)."""

    def _until_reviewed(self, session, marker: Path, deadline: float) -> None:
        while time.monotonic() < deadline and not marker.exists():
            self.assertIsNone(session.step())
            time.sleep(0.05)
        self.assertTrue(marker.exists(), 'the session never moved the Task to Review')

    def _end(self, session, proc, deadline: float) -> dict:
        Path(str(self.record) + '.stop').write_text('1')  # commit-then-hang exits without a signal
        try:
            end(proc.pid)
        except PermissionError:
            pass  # sandbox may refuse kill; the stop file is enough
        ended = None
        while ended is None and time.monotonic() < deadline + 30:
            ended = session.step()
            time.sleep(0.1)
        self.assertIsNotNone(ended, 'the run never ended')
        return ended

    def test_the_branch_is_on_the_remote_while_the_session_still_runs(self):
        marker = Path(str(self.record) + '.reviewed')
        with patch.dict(os.environ, {'FAKE_MODE': 'commit-then-hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            deadline = time.monotonic() + 60
            self._until_reviewed(session, marker, deadline)
            commit = tasks.handoff(self.task)['commit']
            while time.monotonic() < deadline and _remote_tip(self.bare, run['branch']) != commit:
                self.assertIsNone(session.step())
                time.sleep(0.05)
            self.assertEqual(_remote_tip(self.bare, run['branch']), commit)
            self.assertTrue(session.running(), 'the push waited for the session to exit')
            ended = self._end(session, proc, deadline)
        self.assertEqual(ended['outcome'], 'review', ended)
        self.assertIn('pushed', ended['detail'])
        self.assertFalse([c for c in tasks.user_inbox(mark=False) if 'push' in c['text']])

    def test_a_failed_early_push_says_nothing_and_finish_still_tells_the_person(self):
        marker = Path(str(self.record) + '.reviewed')

        def refuse(*_args, **_kwargs):
            raise git.GitError('the remote refused it')

        with patch.dict(os.environ, {'FAKE_MODE': 'commit-then-hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1), \
                patch.object(dispatched.git, 'push_branch', side_effect=refuse) as push:
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            self.addCleanup(lambda: Path(str(self.record) + '.stop').write_text('1'))
            deadline = time.monotonic() + 60
            self._until_reviewed(session, marker, deadline)
            while time.monotonic() < deadline and not push.called:
                self.assertIsNone(session.step())
                time.sleep(0.05)
            session._await_early_push()
            self.assertEqual(push.call_count, 1, 'the early push was never tried')
            for _ in range(5):  # tried once a run, not on every step
                self.assertIsNone(session.step())
                time.sleep(0.15)
            self.assertEqual(push.call_count, 1)
            self.assertFalse([c for c in tasks.user_inbox(mark=False) if 'could not push' in c['text']])
            ended = self._end(session, proc, deadline)
        self.assertEqual(ended['outcome'], 'review', ended)
        self.assertEqual(push.call_count, 2)
        said = [c['text'] for c in tasks.user_inbox(mark=False) if 'could not push' in c['text']]
        self.assertEqual(len(said), 1, said)

    def test_a_review_run_is_not_pushed_early(self):
        session = dispatched.Session({**dispatched.store.get(self.worked_here()['id']), 'role': 'review'}, None)
        session.finished = True
        with patch.object(dispatched, '_push') as push:
            session._publish_review()
        push.assert_not_called()

    def test_a_slow_early_push_leaves_the_watcher_and_shutdown_free(self):
        """A stalled remote must not hold Dispatcher.watch's lock: another
        session's step and shutdown's acquire stay responsive (ADR 0339)."""
        release = threading.Event()
        started = threading.Event()
        self.addCleanup(release.set)

        def stall(run, *, quiet=False):
            started.set()
            release.wait(timeout=30)
            return True, 'pushed'

        run = self.worked_here()
        session = dispatched.Session({**run, 'ended_at': None}, None, minutes=60)
        session.finished = True
        other = dispatched.Session({**run, 'id': f"{run['id']}-other", 'ended_at': None}, None, minutes=60)
        with patch.object(dispatched, '_push', side_effect=stall), \
                patch.object(dispatched, 'moved_to_review_in_run', return_value=True), \
                patch.object(session, 'running', return_value=True), \
                patch.object(session, '_claim_ended', return_value=None), \
                patch.object(other, 'running', return_value=True), \
                patch.object(other, '_claim_ended', return_value=None), \
                patch.object(other, '_publish_review'):
            with self.dispatcher._lock:  # as Dispatcher.watch holds it around step
                before = time.monotonic()
                self.assertIsNone(session.step())
                self.assertLess(time.monotonic() - before, 1.0,
                                'step held the lock through a stalled early push')
            self.assertTrue(started.wait(1), 'the early push never started')
            with self.dispatcher._lock:
                before = time.monotonic()
                self.assertIsNone(other.step())
                self.assertLess(time.monotonic() - before, 1.0,
                                'another session waited on the stalled early push')
            before = time.monotonic()
            self.assertTrue(self.dispatcher._lock.acquire(timeout=1.0),
                            'shutdown could not take the watch lock during the early push')
            self.dispatcher._lock.release()
            self.assertLess(time.monotonic() - before, 1.0)
            release.set()
            session._await_early_push()
        self.assertTrue(session.published)
        self.assertEqual(session._early_push, None)


    def test_a_session_that_exits_during_a_slow_early_push_is_recorded_after_it_without_holding_the_watcher(self):
        """The run is recorded only after the early push ends, so finish's push
        never races it, and no step waits for it under the lock (ADR 0339)."""
        release, started, order = threading.Event(), threading.Event(), []
        self.addCleanup(release.set)

        def stall(run, *, quiet=False):
            started.set()
            release.wait(timeout=30)
            order.append('early push')
            return True, 'pushed'

        run = self.worked_here()
        session = dispatched.Session({**run, 'ended_at': None}, None, minutes=60)
        session.finished = True
        running = [True]
        with patch.object(dispatched, '_push', side_effect=stall), \
                patch.object(dispatched, 'moved_to_review_in_run', return_value=True), \
                patch.object(session, 'running', side_effect=lambda: running[0]), \
                patch.object(session, '_claim_ended', return_value=None), \
                patch.object(dispatched, 'end_leftovers'), \
                patch.object(dispatched, 'finish',
                             side_effect=lambda *a, **k: order.append('finish') or {'outcome': 'review'}) as finish:
            self.assertIsNone(session.step())  # starts the early push
            self.assertTrue(started.wait(1), 'the early push never started')
            running[0] = False  # the session exits while its push stalls
            with self.dispatcher._lock:
                before = time.monotonic()
                self.assertIsNone(session.step())
                self.assertLess(time.monotonic() - before, 1.0, 'step waited for the early push under the lock')
            finish.assert_not_called()
            release.set()
            deadline = time.monotonic() + 10
            ended = None
            while ended is None and time.monotonic() < deadline:
                ended = session.step()
                time.sleep(0.02)
        self.assertEqual(ended, {'outcome': 'review'})
        self.assertEqual(order, ['early push', 'finish'])

class FetchTests(RemoteCase):
    def elsewhere(self):
        """The project's folder is now the other device's copy, which lacks the work."""
        handoff = tasks.handoff(self.task)
        self.assertFalse(git.has_commit(str(self.other), handoff['commit']))
        # Each device has its own home; here both share one, so the first copy's worktree goes.
        _git(self.repo, 'worktree', 'remove', '--force', str(self.home / '.imprint' / 'worktrees' / 'shop' / self.task))
        workspace_policy.add_root(str(self.other))
        workspace_policy.map_project('shop', str(self.other))
        return handoff

    def test_a_review_elsewhere_fetches_the_branch_first_and_reviews_its_last_commit(self):
        self.worked_here()
        handoff = self.elsewhere()
        from imprint.dispatch import folders
        folder = folders.resolve('shop', 'default')
        self.assertTrue(guards.takeover(tasks.get(self.task), folder, 'default', doing='review this Task')[0])
        self.assertTrue(git.has_commit(str(self.other), handoff['commit']))

        tracked = subprocess.run(['git', '-C', str(self.other), 'rev-parse', f"refs/remotes/origin/{handoff['branch']}"],
                                 capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(tracked, handoff['commit'])

        review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'passed', review)
        # The reviewer's worktree was made at the work's last commit, fetched from the remote.
        prompt = __import__('json').loads(self.record.read_text())['prompt']
        self.assertIn(f"continuing at {handoff['commit']}", prompt)

    def test_without_an_upstream_elsewhere_the_task_is_left_and_the_comment_says_why(self):
        self.worked_here()
        self.elsewhere()
        _git(self.other, 'branch', '--unset-upstream', 'dev')
        from imprint.dispatch import folders
        folder = folders.resolve('shop', 'default')
        self.assertFalse(guards.takeover(tasks.get(self.task), folder, 'default', doing='review this Task')[0])
        [said] = [e['data']['text'] for e in tasks.history(self.task)
                  if e['kind'] == 'comment' and 'did not review this Task' in e['data'].get('text', '')]
        self.assertIn('no upstream', said)

    def test_a_branch_is_fetched_at_most_once_a_pass(self):
        self.worked_here()
        self.elsewhere()
        _git(self.other, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))  # every fetch fails
        from imprint.dispatch import folders
        folder = folders.resolve('shop', 'default')
        with patch.object(git, 'fetch_branch', wraps=git.fetch_branch) as fetched:
            for _ in range(3):
                guards.takeover(tasks.get(self.task), folder, 'default', doing='review this Task')
        self.assertEqual(fetched.call_count, 1)


class BaseRefreshTests(RemoteCase):
    def test_review_fetches_and_merges_the_original_base_even_after_the_checkout_switches(self):
        self.worked_here()
        first = tasks.handoff(self.task)['commit']
        target = self.advance('base.txt', 'from dev')
        _git(self.repo, 'checkout', '-qb', 'elsewhere')
        before = git.run(str(self.repo), 'rev-parse', 'HEAD')

        review = dispatched.run(self.task, role='review')

        self.assertEqual(review['outcome'], 'passed', review)
        where = review['worktree']
        merged = tasks.handoff(self.task)['commit']
        self.assertEqual(git.run(where, 'show', '-s', '--format=%P', merged).split(), [first, target])
        self.assertEqual(git.run(where, 'show', '-s', '--format=%an <%ae>', merged), 'Alex Example <alex@example.test>')
        self.assertIn(f'- Review against: {target}', self.recorded()['prompt'])
        self.assertEqual(git.run(str(self.bare), 'rev-parse', review['branch']), merged)
        self.assertEqual(git.run(str(self.repo), 'rev-parse', 'HEAD'), before)
        self.assertFalse((self.repo / 'base.txt').exists())

    def test_interrupted_runs_leave_a_fetchable_handoff(self):
        first = self.worked_here()
        for role in ('review', 'work'):
            with self.subTest(role=role):
                target = self.advance(f'{role}.txt', 'from dev')
                if role == 'work':
                    tasks.move(self.task, 'ready', actor=tasks.USER)
                with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
                    run = dispatched.run(self.task, role=role)
                self.assertEqual(run['outcome'], 'failed')
                handoff = tasks.handoff(self.task)
                self.assertEqual(handoff['commit'], git.run(str(self.bare), 'rev-parse', first['branch']))
                self.assertFalse(git.has_commit(str(self.other), handoff['commit']))
                git.fetch_branch(str(self.other), 'origin', handoff['branch'])
                self.assertTrue(git.is_ancestor(str(self.other), target, handoff['commit']))

    def test_failed_integration_push_keeps_the_previous_handoff(self):
        self.worked_here()
        first = tasks.handoff(self.task)
        self.advance('base.txt', 'from dev')
        with patch.object(git, 'push_branch', side_effect=git.GitError('remote rejected update')):
            with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
                run = dispatched.run(self.task, role='review')
        self.assertEqual(run['outcome'], 'failed')
        self.assertEqual(tasks.handoff(self.task)['commit'], first['commit'])
        self.assertIn('could not publish', self.recorded()['prompt'])

    def test_review_can_pass_when_the_remote_refuses_the_integration(self):
        self.worked_here()
        self.advance('base.txt', 'from dev')
        _git(self.bare, 'config', 'receive.hideRefs', 'refs/heads/task/')
        with patch.object(git, 'push_branch', wraps=git.push_branch) as push:
            run = dispatched.run(self.task, role='review')
        self.assertEqual(run['outcome'], 'passed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(push.call_count, 2)
        self.assertIn('Give your verdict on the work', self.recorded()['prompt'])
        self.assertEqual(tasks.handoff(self.task)['commit'], git.run(run['worktree'], 'rev-parse', 'HEAD'))

    def test_abbreviated_handoff_conflict_starts_and_can_be_resumed(self):
        _git(self.repo, 'branch', 'feature/x')
        worker = tasks.agent('conversation:interactive', client='codex')
        for file in ('one.txt', 'done.txt'):
            _git(self.repo, 'checkout', '-q', 'feature/x')
            (self.repo / file).write_text('interactive work')
            _git(self.repo, 'add', file)
            _git(self.repo, 'commit', '-qm', f'Work on {file}')
            tip = git.run(str(self.repo), 'rev-parse', 'HEAD')
            _git(self.repo, 'checkout', '-q', 'dev')
            tasks.claim(self.task, actor=worker)
            tasks.checkpoint(self.task, 'Interactive work', branch='feature/x', commit=tip[:7], actor=worker)
            tasks.move(self.task, 'review', actor=worker)
            if file == 'one.txt':
                self.advance('done.txt', 'from dev')
                with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
                    self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'returned')

        with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
            first = dispatched.run(self.task, role='review')
        self.assertEqual(first['outcome'], 'failed')
        self.assertEqual(git.run(first['worktree'], 'rev-parse', 'MERGE_HEAD'), tip)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'resolve'}):
            resumed = dispatched.run(self.task, role='review')
        self.assertIn(f'Handoff merge in progress: Istaryo started integrating checkpoint {tip}', self.recorded()['prompt'])
        self.assertEqual(resumed['outcome'], 'passed')

    def test_second_review_integrates_new_interactive_work(self):
        self.review_interactive_twice(elsewhere=False)

    def test_second_review_elsewhere_keeps_the_first_reviews_merge(self):
        self.review_interactive_twice(elsewhere=True)

    def review_interactive_twice(self, *, elsewhere):
        _git(self.repo, 'branch', 'feature/x')
        worker = tasks.agent('conversation:interactive', client='codex')
        for file in ('one.txt', 'two.txt'):
            _git(self.repo, 'checkout', '-q', 'feature/x')
            (self.repo / file).write_text(file)
            _git(self.repo, 'add', file)
            _git(self.repo, 'commit', '-qm', f'Work on {file}')
            tip = git.run(str(self.repo), 'rev-parse', 'HEAD')
            _git(self.repo, 'checkout', '-q', 'dev')
            tasks.claim(self.task, actor=worker)
            if elsewhere and file == 'two.txt':
                for step in range(10):
                    tasks.checkpoint(self.task, f'Interactive step {step}', branch='feature/x', commit=tip, actor=worker)
            tasks.checkpoint(self.task, 'Interactive work', branch='feature/x', commit=tip, actor=worker)
            tasks.move(self.task, 'review', actor=worker)
            if file == 'one.txt':
                target = self.advance('base.txt', 'from dev')
                with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
                    first = dispatched.run(self.task, role='review')
                self.assertEqual(first['outcome'], 'returned')
                merged = tasks.handoff(self.task)['commit']

        if elsewhere:
            _git(self.repo, 'push', '-q', 'origin', 'feature/x')
            _git(self.repo, 'worktree', 'remove', '--force', first['worktree'])
            workspace_policy.add_root(str(self.other))
            workspace_policy.map_project('shop', str(self.other))
            _git(self.other, 'config', 'user.name', 'Alex Example')
            _git(self.other, 'config', 'user.email', 'alex@example.test')

        review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'passed')
        head = tasks.handoff(self.task)['commit']
        self.assertEqual(git.run(str(self.bare), 'rev-parse', review['branch']), head)
        for commit in (merged, tip, target):
            self.assertTrue(git.is_ancestor(review['worktree'], commit, head))

    def _commit_interactive(self, worker, file):
        _git(self.repo, 'checkout', '-q', 'feature/x')
        (self.repo / file).write_text(file)
        _git(self.repo, 'add', file)
        _git(self.repo, 'commit', '-qm', f'Work on {file}')
        tip = git.run(str(self.repo), 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'push', '-q', 'origin', 'feature/x')
        tasks.claim(self.task, actor=worker)
        tasks.checkpoint(self.task, 'Interactive work', branch='feature/x', commit=tip, actor=worker)
        tasks.move(self.task, 'review', actor=worker)
        return tip

    def _use_project(self, path, previous_worktree=None):
        """Point the project mapping at ``path``, as another device's checkout."""
        _git(path, 'worktree', 'prune')
        if previous_worktree and os.path.exists(previous_worktree):
            for repo in (self.repo, self.other):
                git.result(str(repo), 'worktree', 'remove', '--force', previous_worktree)
            _git(self.repo, 'worktree', 'prune')
            _git(self.other, 'worktree', 'prune')
        workspace_policy.add_root(str(path))
        workspace_policy.map_project('shop', str(path))
        _git(path, 'config', 'user.name', 'Alex Example')
        _git(path, 'config', 'user.email', 'alex@example.test')

    def test_third_interactive_review_back_on_a_stale_local_task_branch(self):
        """A → B → A reviews: A's stale Task branch takes in B's published merge (T-ef2d4)."""
        _git(self.repo, 'branch', 'feature/x')
        worker = tasks.agent('conversation:interactive', client='codex')

        self._commit_interactive(worker, 'one.txt')
        self.advance('base.txt', 'from dev')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            first = dispatched.run(self.task, role='review')
        self.assertEqual(first['outcome'], 'returned')
        m1 = git.run(str(self.bare), 'rev-parse', first['branch'])

        self._commit_interactive(worker, 'two.txt')
        self._use_project(self.other, first['worktree'])
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            second = dispatched.run(self.task, role='review')
        self.assertEqual(second['outcome'], 'returned')
        m2 = git.run(str(self.bare), 'rev-parse', second['branch'])
        self.assertNotEqual(m1, m2)

        self._commit_interactive(worker, 'three.txt')
        self._use_project(self.repo, second['worktree'])
        self.assertEqual(git.run(str(self.repo), 'rev-parse', first['branch']), m1)

        third = dispatched.run(self.task, role='review')
        self.assertEqual(third['outcome'], 'passed', third)
        head = tasks.handoff(self.task)['commit']
        remote = git.run(str(self.bare), 'rev-parse', first['branch'])
        self.assertTrue(git.is_ancestor(third['worktree'], m2, head), 'third review dropped round 2 merge')
        self.assertEqual(remote, head)

    def test_review_elsewhere_starts_at_worker_commit_after_dispatcher_continuing_at(self):
        """Worker B after Dispatcher continuing-at A: review elsewhere starts at B (T-cyhks)."""
        first = self.worked_here()
        branch = first['branch']
        parent = tasks.handoff(self.task)['commit']
        where = Path(first['worktree'])
        (where / 'fix.txt').write_text('worker fix')
        _git(where, 'add', 'fix.txt')
        _git(where, 'commit', '-qm', 'Worker checkpoint B')
        child = git.run(str(where), 'rev-parse', 'HEAD')
        _git(where, 'push', '-q', 'origin', branch)
        holder = tasks.agent('conversation:worker', client='codex')
        tasks.claim(self.task, actor=holder)
        # Dispatcher "continuing at" parent, worker child, then another continuing-at
        # parent last — the Handoff tip that previously started the stale review (T-y91sm).
        tasks.checkpoint(self.task, f'Dispatched to Codex on this device: continuing at {parent}',
                         branch=branch, commit=parent, actor=holder)
        tasks.checkpoint(self.task, 'Worker finished', branch=branch, commit=child, actor=holder)
        tasks.checkpoint(self.task, f'Dispatched to Claude Code on this device: continuing at {parent}',
                         branch=branch, commit=parent, actor=holder)
        tasks.move(self.task, 'review', actor=holder)
        self.assertEqual(tasks.handoff(self.task)['commit'], parent)
        self.assertTrue(git.is_ancestor(str(where), parent, child))

        _git(self.repo, 'worktree', 'remove', '--force', str(where))
        # Leave this device's local Task branch at the parent, as the reviewing device did.
        _git(self.repo, 'branch', '-f', branch, parent)
        self._use_project(self.other)
        self.assertFalse(git.has_commit(str(self.other), child))

        review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'passed', review)
        self.assertIn(f'continuing at {child}', self.recorded()['prompt'])
        self.assertTrue(git.is_ancestor(review['worktree'], child, 'HEAD'))
        self.assertTrue(git.is_ancestor(review['worktree'], child, tasks.handoff(self.task)['commit']))

    def test_a_review_soon_after_another_fetches_a_commit_pushed_between(self):
        """The first review's refresh of the Task branch does not stop the next
        one from fetching its Handoff, pushed in the same minute (T-ef2d4)."""
        branch = self.worked_here()['branch']
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'returned')
        _git(self.other, 'fetch', '-q', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}')
        _git(self.other, 'checkout', '-q', '-B', branch, f'origin/{branch}')
        (self.other / 'more.txt').write_text('more')
        _git(self.other, 'add', 'more.txt')
        _git(self.other, 'commit', '-qm', 'More from elsewhere')
        _git(self.other, 'push', '-q', 'origin', branch)
        commit = git.run(str(self.other), 'rev-parse', 'HEAD')
        self.assertFalse(git.has_commit(str(self.repo), commit))
        holder = tasks.agent('conversation:elsewhere', client='codex')
        tasks.claim(self.task, actor=holder)
        tasks.checkpoint(self.task, 'More', branch=branch, commit=commit, actor=holder)
        tasks.move(self.task, 'review', actor=holder)

        review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'passed', review)
        self.assertTrue(git.is_ancestor(review['worktree'], commit, 'HEAD'))

    def test_review_never_merges_back_a_commit_amended_away(self):
        """A later checkpoint that diverges from an earlier one wins (T-ef2d4 review)."""
        first = self.worked_here()
        branch, where = first['branch'], Path(first['worktree'])
        holder = tasks.agent('conversation:worker', client='codex')
        tasks.move(self.task, 'ready', actor=tasks.USER)
        tasks.claim(self.task, actor=holder)
        (where / 'fix.txt').write_text('fix')
        (where / 'secret.txt').write_text('oops')
        _git(where, 'add', 'fix.txt', 'secret.txt')
        _git(where, 'commit', '-qm', 'Fix (with an accident)')
        accident = git.run(str(where), 'rev-parse', 'HEAD')
        tasks.checkpoint(self.task, 'Fixed', branch=branch, commit=accident, actor=holder)
        # The worker amends the accidental file away before any push; the old
        # commit stays an object on this device.
        _git(where, 'rm', '-q', '--cached', 'secret.txt')
        os.remove(where / 'secret.txt')
        _git(where, 'commit', '-q', '--amend', '-m', 'Fix')
        amended = git.run(str(where), 'rev-parse', 'HEAD')
        tasks.checkpoint(self.task, 'Fixed, amended', branch=branch, commit=amended, actor=holder)
        _git(where, 'push', '-q', 'origin', branch)
        tasks.move(self.task, 'review', actor=holder)
        self.assertEqual(tasks.handoff(self.task)['commit'], amended)
        workspace = dispatched._workspace(None)
        folder = folders.resolve('shop', workspace)
        self.assertEqual(dispatched._published_task_tip(self.task, folder, workspace), (branch, amended))

        review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'passed', review)
        self.assertEqual(git.run(review['worktree'], 'rev-parse', 'HEAD'), amended)
        self.assertFalse(git.is_ancestor(review['worktree'], accident, 'HEAD'), 'amended-away commit merged back')
        self.assertFalse((Path(review['worktree']) / 'secret.txt').exists())
        self.assertEqual(git.run(str(self.bare), 'rev-parse', branch), amended)

    def test_review_of_an_untracked_base_does_not_push_via_another_checkout(self):
        _git(self.repo, 'branch', '--unset-upstream', 'dev')
        self.worked_here()
        (self.repo / 'base.txt').write_text('new local base')
        _git(self.repo, 'add', 'base.txt')
        _git(self.repo, 'commit', '-qm', 'Advance dev locally')
        _git(self.repo, 'checkout', '-qb', 'elsewhere', '--track', 'origin/dev')

        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.assertEqual(_refs(self.bare, 'refs/heads/task/'), [])

    def test_conflict_is_left_in_progress_and_named_in_the_prompt(self):
        self.worked_here()
        first = tasks.handoff(self.task)['commit']
        target = self.advance('done.txt', 'also added in dev')
        tasks.move(self.task, 'ready', actor=tasks.USER)

        with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
            work = dispatched.run(self.task)

        where = work['worktree']
        self.assertEqual(git.run(where, 'rev-parse', 'HEAD'), first)
        self.assertEqual(git.run(where, 'rev-parse', 'MERGE_HEAD'), target)
        self.assertEqual(git.run(where, 'diff', '--name-only', '--diff-filter=U'), 'done.txt')
        self.assertIn(f'Base merge in progress: Istaryo started merging dev at {target}', self.recorded()['prompt'])

    def test_dirty_worktree_starts_with_the_base_merge_deferred(self):
        first = self.worked_here()
        where = Path(first['worktree'])
        for staged, file in ((False, 'README.md'), (True, 'notes.txt')):
            with self.subTest(staged=staged):
                tasks.move(self.task, 'ready', actor=tasks.USER)
                (where / file).write_text('Interrupted work')
                if staged:
                    _git(where, 'add', file)
                target = self.advance('README.md', file)
                with patch.dict(os.environ, {'FAKE_MODE': 'review'}):
                    run = dispatched.run(self.task)
                self.assertEqual(run['outcome'], 'review', run)
                self.assertEqual((where / file).read_text(), 'Interrupted work')
                self.assertFalse(git.is_ancestor(str(where), target, 'HEAD'))
                self.assertIn(f'Uncommitted work deferred merging dev at {target}', self.recorded()['prompt'])
                if not staged:
                    _git(where, 'restore', file)
                else:
                    self.assertEqual(git.run(str(where), 'diff', '--cached', '--name-only'), file)

    def test_dirty_worktree_preserves_a_newer_checkpoint_for_the_next_run(self):
        first = self.worked_here()
        where = Path(first['worktree'])
        tip = git.run(str(where), 'rev-parse', 'HEAD')
        next_commit = git.run(str(where), 'commit-tree', 'HEAD^{tree}', '-p', tip, '-m', 'Newer checkpoint')
        worker = tasks.agent('conversation:elsewhere', client='codex')
        tasks.move(self.task, 'ready', actor=tasks.USER)
        tasks.claim(self.task, actor=worker)
        tasks.checkpoint(self.task, 'Worked elsewhere', commit=next_commit, branch=first['branch'], actor=worker)
        tasks.release(self.task, status='ready', actor=worker)
        (where / 'notes.txt').write_text('Interrupted work')
        _git(where, 'add', 'notes.txt')

        with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
            run = dispatched.run(self.task)

        self.assertEqual(run['outcome'], 'failed', run)
        self.assertEqual(git.run(str(where), 'rev-parse', 'HEAD'), tip)
        self.assertEqual(git.run(str(where), 'diff', '--cached', '--name-only'), 'notes.txt')
        self.assertEqual(tasks.handoff(self.task)['commit'], next_commit)
        self.assertIn(f'The Task branch also advanced to {next_commit}', self.recorded()['prompt'])

    def test_failed_fetch_uses_and_names_the_cached_base(self):
        self.worked_here()
        cached = git.run(str(self.repo), 'rev-parse', 'origin/dev')
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        with self.assertLogs('imprint.dispatch.git', level='WARNING') as logged:
            run = dispatched.run(self.task, role='review')
        self.assertEqual(run['outcome'], 'passed', run)
        self.assertIn('fatal:', logged.output[0])
        self.assertIn('Base fetch failed: fatal:', self.recorded()['prompt'])
        self.assertIn(f'Using cached base {cached}', self.recorded()['prompt'])


class FreshBaseTests(RemoteCase):
    """A new Task branch starts from its base's remote tip, never the checkout's possibly stale commit (T-0cdkz)."""

    def first_checkpoint(self) -> str:
        return next(e for e in tasks.history(self.task) if e['kind'] == 'checkpoint')['data']['text']

    def checkout(self) -> tuple[str, str, str]:
        return (git.run(str(self.repo), 'rev-parse', 'HEAD'), git.run(str(self.repo), 'rev-parse', 'refs/heads/dev'),
                git.run(str(self.repo), 'status', '--porcelain', '--untracked-files=all'))

    def test_a_fresh_branch_starts_from_the_remote_tip_while_the_checkout_on_dev_lags(self):
        tip = self.advance('landed.txt', 'landed elsewhere')
        before = self.checkout()
        self.assertNotEqual(before[0], tip)  # the folder has dev checked out, behind origin/dev

        run = dispatched.run(self.task)

        self.assertEqual(run['outcome'], 'review', run)
        text = self.first_checkpoint()
        self.assertTrue(text.endswith(f"(start: dev's remote tip, fetched from origin), made from dev at {tip}."), text)
        self.assertIn(f"made from dev at {tip}", self.recorded()['prompt'])
        self.assertTrue(git.is_ancestor(run['worktree'], tip, 'HEAD'))
        self.assertTrue((Path(run['worktree']) / 'landed.txt').exists())
        self.assertEqual(guards.recorded_base(self.task, 'default'), 'dev')
        # The person's checkout is never moved, pulled or reset.
        self.assertEqual(self.checkout(), before)
        self.assertFalse((self.repo / 'landed.txt').exists())

    def test_a_failed_fetch_starts_from_the_folders_commit_and_says_why(self):
        self.advance('landed.txt', 'landed elsewhere')  # out of reach from here
        (self.repo / 'local.txt').write_text('committed here, not pushed\n')
        _git(self.repo, 'add', 'local.txt')
        _git(self.repo, 'commit', '-qm', 'Local work')
        cached = git.run(str(self.repo), 'rev-parse', 'origin/dev')
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        before = self.checkout()
        self.assertNotEqual(before[0], cached)

        with self.assertLogs('imprint.dispatch.git', level='WARNING'):
            run = dispatched.run(self.task)

        self.assertEqual(run['worktree'], str(self.home / '.imprint' / 'worktrees' / 'shop' / self.task))
        text = self.first_checkpoint()
        self.assertIn("(start: the folder's commit, as fetching dev from origin failed: fatal:", text)
        self.assertTrue(text.endswith(f'made from dev at {before[0]}.'), text)
        self.assertIn(f"Using the project folder's commit {before[0]}.", self.recorded()['prompt'])
        self.assertTrue(git.is_ancestor(run['worktree'], before[0], 'HEAD'))
        self.assertFalse((Path(run['worktree']) / 'landed.txt').exists())
        self.assertEqual(guards.recorded_base(self.task, 'default'), 'dev')
        self.assertEqual(self.checkout(), before)

    def test_a_task_branch_checked_out_starts_from_the_mainlines_remote_tip(self):
        tip = self.advance('landed.txt', 'landed elsewhere')
        _git(self.repo, 'checkout', '-qb', 'task/zz9zz-someone-elses-work')
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', run)
        self.assertTrue(self.first_checkpoint().endswith(
            f"(start: dev's remote tip, fetched from origin), made from dev at {tip}."))
        self.assertEqual(git.run(str(self.repo), 'branch', '--show-current'), 'task/zz9zz-someone-elses-work')


class LandingFixtureLifetimeTests(unittest.TestCase):
    def test_refresh_finishes_before_the_fixture_environment_is_restored(self):
        entered, release = threading.Event(), threading.Event()
        observed = []
        fixture = DispatchCase()

        def refresh(*args, **kwargs):
            entered.set()
            if release.wait(10):
                observed.append((config.get_data_dir(), fixture.repo.is_dir()))

        def settle():
            release.set()
            landing_settled()

        with tempfile.TemporaryDirectory() as outside, \
             patch.dict(os.environ, {'IMPRINT_DATA_DIR': outside}), \
             patch('test_dispatch_run.landing_settled', side_effect=settle), \
             patch.object(landing, '_refresh', side_effect=refresh):
            try:
                fixture.setUp()
                landing._refresh_later('default')
                self.assertTrue(entered.wait(10), 'the background refresh did not start')
                fixture.tearDown()
            finally:
                self.assertTrue(fixture.doCleanups())
            self.assertEqual(config.get_data_dir(), Path(outside))
        self.assertEqual(observed, [(fixture.root / 'data', True)])
        self.assertFalse(fixture.root.exists())


class BlockerBaseTests(RemoteCase):
    def setUp(self):
        super().setUp()
        self.blocker = tasks.create('Prerequisite', project='shop')['id']
        tasks.link(self.task, add_blockers=[self.blocker], actor=tasks.USER)
        tasks.set_autonomy('ready', workspace='default')

    def done(self, commit=None):
        worker = tasks.agent('conversation:blocker', client='codex')
        tasks.claim(self.blocker, actor=worker)
        tasks.checkpoint(self.blocker, 'Work complete', commit=commit, actor=worker)
        tasks.move(self.blocker, 'done', actor=tasks.USER)

    def takeable(self):
        return self.task in [s['id'] for s in tasks.takeable(projects={'shop'}, workspace='default')]

    def blocker_rows(self):
        from imprint import needs_you
        return [r for r in needs_you._task_rows('default') if r['kind'] == 'blocker']

    def test_open_blocker_prevents_a_run(self):
        self.assertFalse(self.takeable())
        with self.assertRaisesRegex(ValueError, 'Blockers to reach Done'):
            dispatched.run(self.task)

    def test_done_with_no_checkpoint_commit_is_takeable(self):
        self.done()
        self.assertTrue(self.takeable())
        self.assertEqual(self.blocker_rows(), [])
        self.assertEqual(dispatched.run(self.task)['outcome'], 'review')

    def test_done_blocker_from_another_project_is_takeable(self):
        tasks.link(self.task, remove_blockers=[self.blocker], actor=tasks.USER)
        self.blocker = tasks.create('Site prerequisite', project='site')['id']
        tasks.link(self.task, add_blockers=[self.blocker], actor=tasks.USER)
        self.assertFalse(self.takeable())
        self.done('a' * 40)
        self.assertTrue(self.takeable())
        self.assertEqual(self.blocker_rows(), [])
        self.assertEqual(dispatched.run(self.task)['outcome'], 'review')

    def unlanded_commit(self) -> str:
        """The Blocker Done with a commit that is not in the base."""
        _git(self.repo, 'checkout', '-qb', 'prerequisite')
        (self.repo / 'prerequisite.txt').write_text('work')
        _git(self.repo, 'add', 'prerequisite.txt')
        _git(self.repo, 'commit', '-qm', 'Finish prerequisite')
        commit = git.run(str(self.repo), 'rev-parse', 'HEAD')
        self.done(commit)
        return commit

    def git_calls(self, read):
        """``read()``'s answer and the git commands it ran on its own thread
        (a background refresh it starts asks git on another)."""
        calls, real, reading = [], git.result, threading.current_thread()

        def counted(path, *args, **options):
            if threading.current_thread() is reading:
                calls.append((args, options.get('network', False)))
            return real(path, *args, **options)
        with patch.object(git, 'result', side_effect=counted):
            return read(), calls

    def settle(self):
        """Wait for landing's background refresh."""
        end_by = time.time() + 10
        while landing._refreshing and time.time() < end_by:
            time.sleep(0.01)
        self.assertFalse(landing._refreshing)

    def cold(self):
        """Start with no answer kept in the process, as after a restart."""
        for cache in (git._defaults, guards._landing_cache, guards._blockers_landed, guards._ancestry,
                      landing._conflicting):
            cache.clear()
            self.addCleanup(cache.clear)
        landing.reset()
        self.addCleanup(landing.reset)
        self.addCleanup(self.settle)

    def test_needs_you_asks_git_once_per_commit_for_every_task_and_never_the_network(self):
        self.cold()
        commit = self.unlanded_commit()
        # The folder stays off its mainline: its base would come from the remote's default, which a read never asks for.
        second = tasks.create('Also waits', project='shop')['id']
        tasks.link(second, add_blockers=[self.blocker], actor=tasks.USER)
        rows, calls = self.git_calls(self.blocker_rows)
        self.assertEqual(sorted(r['task'] for r in rows), sorted([self.task, second]))
        self.assertEqual([c for c in calls if c[1] or 'ls-remote' in c[0]], [])
        # A cold read names the Blocker's commit in one git call, for landing's answer and the Blocker
        # check alike: the ancestry probe, which also says the commit is here (T-2s6s3, ADR 0303).
        naming = [args for args, _ in calls if any(commit in arg for arg in args)]
        self.assertEqual(naming, [('merge-base', '--is-ancestor', commit, git.run(str(self.repo), 'rev-parse',
                                                                                    'origin/dev'))])
        self.assertEqual(sum(1 for args, _ in calls if args[0] == 'rev-parse' and '--show-toplevel' in args), 1)
        self.settle()  # the background answers what the read left: whether it conflicts with the base
        self.assertEqual(landing.refresh('default')[self.blocker]['reason'], landing.WAITING_MERGE)
        # Both commits are here: the next read takes the answer it found until the base moves.
        again, calls = self.git_calls(self.blocker_rows)
        self.assertEqual(again, rows)
        self.assertEqual([args for args, _ in calls if any(commit in arg for arg in args)], [])
        # Landing's answer is cached; work_commit may still cat-file the checkpoint once.
        self.assertEqual([args[0] for args, _ in calls if args[0] in ('merge-base', 'log', 'merge-tree')], [])
        _git(self.other, 'fetch', '-q', str(self.repo), 'prerequisite')
        _git(self.other, 'push', '-q', 'origin', 'FETCH_HEAD:dev')
        _git(self.repo, 'fetch', '-q', 'origin')  # the base moves here, and the commit is in it
        # The rows take the Blocker's landing answer (ADR 0302): it stays until landing refreshes
        # it, which a read starts in the background once the answer is old; then the rows end.
        self.assertEqual(len(self.blocker_rows()), 2)
        landing._cache['default']['at'] = 0.0
        self.blocker_rows()
        end_by = time.time() + 10
        while landing._refreshing and time.time() < end_by:
            time.sleep(0.01)
        self.assertEqual(self.blocker_rows(), [])
        # Its work reached the base, and stays there: later reads ask git nothing about it,
        # even once the base moves on (T-9chy8, ADR 0302).
        tree = git.run(str(self.repo), 'rev-parse', 'origin/dev^{tree}')
        later_work = git.run(str(self.repo), 'commit-tree', tree, '-p', 'origin/dev', '-m', 'Later work')
        _git(self.repo, 'push', '-q', 'origin', f'{later_work}:refs/heads/dev')
        _git(self.repo, 'fetch', '-q', 'origin')
        later, calls = self.git_calls(self.blocker_rows)
        self.assertEqual(later, [])
        self.assertEqual([args[0] for args, _ in calls if args[0] in ('cat-file', 'merge-base', 'log', 'merge-tree')], [])

    def test_a_cold_read_names_the_commit_once_when_dev_tracks_a_differently_named_upstream(self):
        """Local dev tracks origin/integration, which holds the Blocker's work while origin/dev,
        where landing looks, does not: the Blocker check asks git about the commit at
        origin/integration, and landing's answer, which would ask at origin/dev, waits for the
        background (landing-blocker-review on T-2s6s3, ADR 0303)."""
        self.cold()
        commit = self.unlanded_commit()
        second = tasks.create('Also waits', project='shop')['id']
        tasks.link(second, add_blockers=[self.blocker], actor=tasks.USER)
        integrated = git.run(str(self.repo), 'commit-tree', f'{commit}^{{tree}}', '-p', commit, '-m', 'Integrate')
        _git(self.repo, 'push', '-q', 'origin', f'{integrated}:refs/heads/integration')
        _git(self.repo, 'branch', '-q', '--set-upstream-to=origin/integration', 'dev')
        integration, dev = (git.run(str(self.repo), 'rev-parse', ref) for ref in ('origin/integration', 'origin/dev'))
        self.assertNotEqual(integration, dev)
        rows, calls = self.git_calls(self.blocker_rows)
        self.assertEqual(rows, [])  # its work is in dev's upstream, as the Blocker check alone says
        self.assertEqual([c for c in calls if c[1] or 'ls-remote' in c[0]], [])
        naming = [args for args, _ in calls if any(commit in arg for arg in args)]
        self.assertEqual(naming, [('merge-base', '--is-ancestor', commit, integration)])
        self.settle()  # the background answers landing about origin/dev, where Deploy would push it
        answer = landing.refresh('default')[self.blocker]
        self.assertEqual((answer['landed'], answer.get('as_guard')), (False, False))
        self.assertEqual(guards.unlanded_blockers(tasks.get(self.task), 'default'), [])
        again, calls = self.git_calls(self.blocker_rows)
        self.assertEqual(again, [])
        self.assertEqual([args for args, _ in calls if any(commit in arg for arg in args)], [])

    def test_a_cold_read_names_a_commit_missing_here_once(self):
        """A Blocker's commit that is not here (pushed from another device, never fetched): the
        probe that finds it missing is not asked again by the Blocker check of the same read."""
        self.cold()
        commit = 'a' * 40
        self.done(commit)
        # A Task the Dispatcher made a branch for: its Blocker check asks git, not landing's answer.
        recorded = lambda task, workspace=None: 'dev' if task == self.task else None  # noqa: E731
        with patch.object(guards, 'recorded_base', side_effect=recorded):
            rows, calls = self.git_calls(self.blocker_rows)
        self.assertEqual([r['task'] for r in rows], [self.task])
        naming = [args for args, _ in calls if any(commit in arg for arg in args)]
        self.assertEqual(naming, [('merge-base', '--is-ancestor', commit, git.run(str(self.repo), 'rev-parse',
                                                                                    'origin/dev'))])

    def test_a_dismissed_blocker_row_asks_git_nothing_until_its_reason_starts_again(self):
        from imprint import needs_you
        self.unlanded_commit()
        _git(self.repo, 'checkout', '-q', 'dev')
        [row] = self.blocker_rows()
        self.assertTrue(needs_you.dismiss(row['id']))
        rows, calls = self.git_calls(self.blocker_rows)
        self.assertEqual((rows, calls), ([], []))
        tasks.move(self.task, 'backlog', actor=tasks.USER)  # its status changes: the reason starts again
        self.assertEqual([r['task'] for r in self.blocker_rows()], [self.task])

    def test_one_listing_gives_each_base_the_tip_base_tip_gives(self):
        path = str(self.repo)
        _git(self.repo, 'branch', 'local-only')
        _git(self.repo, 'branch', '--track', 'follows-dev', 'dev')  # tracks a local branch
        _git(self.repo, 'push', '-q', 'origin', 'dev:gone')
        _git(self.repo, 'branch', '--track', 'gone', 'origin/gone')
        _git(self.repo, 'update-ref', '-d', 'refs/remotes/origin/gone')  # its upstream is no longer here
        listing = git.branches(path)
        for base in ('dev', 'local-only', 'follows-dev'):
            self.assertEqual(git.listed_tip(listing, base), git.base_tip(path, base, refresh=False)[0])
        with self.assertRaises(git.GitError):
            git.base_tip(path, 'gone', refresh=False)
        with self.assertRaises(git.GitError):
            git.listed_tip(listing, 'gone')
        commit = git.run(path, 'rev-parse', 'HEAD')
        self.assertIsNone(git.listed_tip(listing, commit))  # a detached base's commit: base_tip answers it
        self.assertIsNone(git.listed_tip(listing, 'no-such-branch'))
        # The project's base from a folder off its mainline: the remote's default, read from the listing too.
        self.assertIsNone(git.default_branch(path, 'origin', network=False, listing=listing))
        _git(self.repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/dev')
        listing = git.branches(path)
        self.assertEqual(git.default_branch(path, 'origin', listing=listing), git.default_branch(path, 'origin'))
        self.assertEqual(git.default_branch(path, 'origin', listing=listing), 'dev')
        for checked in ('local-only', 'follows-dev', None):
            folder = {'path': path, 'branch': checked, 'project': None, 'commit': commit}
            self.assertEqual(guards.project_base(folder, 'default', network=False, listing=listing),
                             guards.project_base(folder, 'default', network=False))

    def test_a_read_uses_what_the_remote_last_said_its_default_is(self):
        git._defaults.clear()
        self.addCleanup(git._defaults.clear)
        path = str(self.repo)
        self.assertIsNone(git.default_branch(path, 'origin', network=False))
        self.assertEqual(git.default_branch(path, 'origin'), 'dev')  # asked of the remote
        _, calls = self.git_calls(lambda: self.assertEqual(git.default_branch(path, 'origin', network=False), 'dev'))
        self.assertEqual([args[0] for args, _ in calls], ['symbolic-ref'])

    def test_done_commit_waits_for_the_remote_base(self):
        _git(self.repo, 'checkout', '-qb', 'prerequisite')
        (self.repo / 'prerequisite.txt').write_text('work')
        _git(self.repo, 'add', 'prerequisite.txt')
        _git(self.repo, 'commit', '-qm', 'Finish prerequisite')
        commit = git.run(str(self.repo), 'rev-parse', 'HEAD')
        self.done(commit)
        _git(self.repo, 'checkout', '-q', 'dev')
        self.assertFalse(self.takeable())
        [row] = self.blocker_rows()
        self.assertIn(self.blocker, row['reason'])
        with self.assertRaisesRegex(ValueError, self.blocker):
            dispatched.run(self.task)

        # Land the commit from the other clone so this checkout's origin/dev stays behind.
        _git(self.other, 'fetch', '-q', str(self.repo), 'prerequisite')
        _git(self.other, 'push', '-q', 'origin', 'FETCH_HEAD:dev')
        self.assertFalse(self.takeable())
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review')
        self.assertTrue(git.is_ancestor(run['worktree'], commit, 'HEAD'))
        self.assertEqual(self.blocker_rows(), [])
        tasks.move(self.task, 'ready', actor=tasks.USER)
        self.assertTrue(self.takeable())


class PushWaitTests(RemoteCase):
    """A review here waits for a Task that entered Review minutes ago: the
    move arrives before the push of the device that did the work (ADR 0340)."""

    def setUp(self):
        super().setUp()
        _git(self.repo, 'branch', '--unset-upstream', 'dev')  # the worker's push has not happened yet
        self.run_here = self.worked_here()
        self.handoff = FetchTests.elsewhere(self)
        self.folder = folders.resolve('shop', 'default')

    def said(self) -> list[str]:
        return [e['data']['text'] for e in tasks.history(self.task)
                if e['kind'] == 'comment' and guards.MISSING_WORK in e['data'].get('text', '')]

    def review_check(self, state: dict | None = None) -> bool:
        state = state or tasks.get(self.task)
        return guards.takeover(state, self.folder, 'default', doing='review this Task', wait_for_push=True)[0]

    def test_a_recent_move_is_passed_over_quietly_and_reviewed_once_the_push_arrives(self):
        self.assertFalse(self.review_check())
        self.assertEqual(self.said(), [])
        _git(self.repo, 'push', '-q', 'origin', self.handoff['branch'])  # the worker's Dispatcher pushes
        guards._fetched.clear()  # the next pass fetches again
        self.assertTrue(self.review_check())
        self.assertTrue(git.has_commit(str(self.other), self.handoff['commit']))
        self.assertEqual(self.said(), [])

    def test_once_the_wait_is_over_the_missing_work_is_said_once(self):
        late = {**tasks.get(self.task), 'status_at': time.time() - guards.PUSH_WAIT - 1}
        self.assertFalse(self.review_check(late))
        guards._fetched.clear()
        self.assertFalse(self.review_check(late))
        [said] = self.said()
        self.assertIn('did not review this Task', said)

    def test_without_an_upstream_here_it_is_said_at_once(self):
        _git(self.other, 'branch', '--unset-upstream', 'dev')  # no push could ever reach this device
        self.assertFalse(self.review_check())
        [said] = self.said()
        self.assertIn('no upstream', said)

    def test_the_dispatchers_review_check_waits_and_a_stale_takeover_does_not(self):
        reason, _ = self.dispatcher._preflight({**tasks.get(self.task), 'role': 'review', 'client': 'codex'}, 'default')
        self.assertIn(guards.MISSING_WORK, reason)
        self.assertEqual(self.said(), [])
        self.assertFalse(guards.takeover(tasks.get(self.task), self.folder, 'default')[0])
        self.assertEqual(len(self.said()), 1)


class PushMayFollowTests(RemoteCase):
    def test_only_a_task_that_entered_review_recently(self):
        now = time.time()
        self.assertTrue(guards.push_may_follow({'status': 'review', 'status_at': now - 60}, now))
        self.assertFalse(guards.push_may_follow({'status': 'review', 'status_at': now - guards.PUSH_WAIT}, now))
        self.assertFalse(guards.push_may_follow({'status': 'in_progress', 'status_at': now}, now))
        self.assertFalse(guards.push_may_follow({'status': 'review'}, now))
