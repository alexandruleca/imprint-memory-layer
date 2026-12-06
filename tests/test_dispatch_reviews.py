"""Dispatched reviews (ADR 0221, Dispatcher 7)."""

import io
import json
import os
import re
import subprocess
import time
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from imprint import config, tasks
from imprint.dispatch import dispatched, guards, loop, status, store

from test_dispatch_clients import ClientsCase
from test_dispatch_loop import LoopCase, _until
from test_dispatch_run import _git, end, gone


def _settle(dispatcher, case):
    case.assertTrue(__import__('test_dispatch_loop')._until(lambda: (dispatcher.watch(), not dispatcher.sessions)[1]))


class ReviewOrderTests(LoopCase):
    def test_a_task_in_review_is_reviewed_before_any_other_work(self):
        dispatched.run(self.task)  # worked: now in Review
        ready = tasks.create('Next', project='shop', status='ready', acceptance=['ok'], priority='P0')['id']
        status.switch('default', True)

        run = self.dispatcher.dispatch()
        self.assertEqual((run['task'], run['role']), (self.task, 'review'))
        self.settle()
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(tasks.get(ready)['status'], 'ready')

    def test_with_one_client_a_fresh_session_of_it_reviews(self):
        dispatched.run(self.task)
        status.switch('default', True)
        [review] = loop.reviews('default')
        self.assertEqual(review['client'], 'claude-code')

    def test_tasks_in_review_that_are_the_persons_or_held_are_left(self):
        dispatched.run(self.task)
        tasks.assign(self.task, add=['user'])
        self.assertEqual(loop.reviews('default'), [])

    def test_a_task_in_review_made_a_feature_is_not_reviewed(self):
        # T-e5zyz: a Feature is never reviewed, with Tasks or not yet (ADRs 0242, 0250).
        dispatched.run(self.task)  # worked: in Review, its claim ended
        tasks.edit(self.task, kind='feature')
        status.switch('default', True)
        self.assertEqual(loop.reviews('default'), [])
        self.assertIsNone(self.dispatcher.dispatch())


class ReviewOutcomeTests(LoopCase):
    def test_a_passing_review_moves_it_to_done_and_names_the_branch_for_the_person(self):
        worked = dispatched.run(self.task)
        review = dispatched.run(self.task, role='review')

        self.assertEqual(review['outcome'], 'passed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        prompt = json.loads(self.record.read_text())['prompt']
        self.assertIn('- Your role: review', prompt)
        self.assertRegex(prompt, r'- Review against: [0-9a-f]{40}')  # the base the worker's branch was made from
        # Addressed to the person, on a Task now Done: its comments no longer wait in the inbox (ADR 0265).
        notice = [c for c in tasks.get(self.task)['comments'] if 'ready to merge' in c['text']]
        self.assertEqual(len(notice), 1)
        self.assertEqual(notice[0]['to'], ['user'])
        self.assertIn(worked['branch'], notice[0]['text'])
        self.assertEqual(tasks.user_inbox(mark=False), [])

    def test_a_failing_review_sends_it_back_and_the_next_worker_continues_on_the_branch(self):
        worked = dispatched.run(self.task)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            review = dispatched.run(self.task, role='review')

        self.assertEqual(review['outcome'], 'returned')
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['holder']), ('ready', None))
        again = dispatched.run(self.task)
        self.assertEqual(again['branch'], worked['branch'])
        self.assertIn('done.txt is empty', json.loads(self.record.read_text())['prompt'] + ''.join(
            e['data'].get('text', '') for e in tasks.history(self.task) if e['kind'] == 'comment'))

    def test_two_failed_reviews_hand_the_task_to_the_person(self):
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '2'}))  # four by default (ADR 0255)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            for _ in range(2):
                dispatched.run(self.task)
                dispatched.run(self.task, role='review')
        state = tasks.get(self.task)
        self.assertIn('user', state['assignees'])
        self.assertTrue(any('sent this Task back 2 times' in c['text'] for c in tasks.user_inbox()))

    def test_a_reviewer_that_decides_nothing_fails_and_leaves_it_in_review(self):
        dispatched.run(self.task)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'nothing'}):
            review = dispatched.run(self.task, role='review')
        self.assertEqual(review['outcome'], 'failed')
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['holder']), ('review', None))

    def test_a_review_is_refused_for_a_task_not_in_review(self):
        with self.assertRaises(ValueError):
            dispatched.run(self.task, role='review')


class DecidedReviewThenMovedTests(LoopCase):
    """A review that decided during the run still finishes as returned or
    passed when the Task has moved on before the run is recorded (ADR 0304)."""

    def _after_decision(self, verdict: str, then) -> dict:
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': f'{verdict}-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not marker.exists():
                self.assertIsNone(session.step())
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            then()
            end(proc.pid)
            ended = None
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.1)
        self.assertIsNotNone(ended, 'the run never ended')
        return ended

    def test_returned_then_claimed_by_another_session_is_returned(self):
        # Matches Northrend: the reviewer's process has ended (claim Stale) so another
        # session can take it before finish records the run.
        other = tasks.agent('conversation:other', client='codex', name='other')
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not marker.exists():
                self.assertIsNone(session.step())
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            self.assertEqual(tasks.get(self.task)['status'], 'ready')
            end(proc.pid)
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            self.assertTrue(gone(proc.pid))
            tasks.claim(self.task, actor=other)
            ended = None
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.1)
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertEqual(ended['outcome'], 'returned', ended)
        self.assertIn('sent the Task back to Ready', ended['detail'])
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['holder']['session'], other['session'])
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in tasks.get(self.task)['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_passed_then_moved_by_the_person_is_passed(self):
        def person_moves():
            self.assertEqual(tasks.get(self.task)['status'], 'done')
            tasks.move(self.task, 'ready', actor=tasks.USER)

        ended = self._after_decision('pass', person_moves)
        self.assertEqual(ended['outcome'], 'passed', ended)
        self.assertIn('passed the review', ended['detail'])
        self.assertEqual(tasks.get(self.task)['status'], 'ready')
        self.assertTrue(any('ready to merge' in (c.get('text') or '')
                            for c in tasks.get(self.task)['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])

    def test_a_review_that_never_moved_the_task_is_still_failed(self):
        dispatched.run(self.task)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'nothing'}):
            ended = dispatched.run(self.task, role='review')
        self.assertEqual(ended['outcome'], 'failed', ended)
        self.assertIn('without deciding the review', ended['detail'])
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        self.assertEqual(guards.failures_in_a_row(), 1)

    def _undecided_review_after_claim_loss(self, status):
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'nothing-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            self.assertEqual(tasks.get(self.task)['status'], 'review')
            end(proc.pid)
            proc.wait(timeout=5)

        other = tasks.agent('conversation:other', client='codex', name='other')
        tasks.claim(self.task, actor=other)
        tasks.move(self.task, status, actor=other)
        # Record the exit before any periodic claim check.
        ended = dispatched.finish(run['id'], 0)
        self.assertEqual(ended['outcome'], 'lost', ended)
        self.assertIn('lost its claim to other', ended['detail'])
        state = tasks.get(self.task)
        self.assertEqual(state['status'], status)
        self.assertFalse(any('sent this Task back' in c['text'] or 'ready to merge' in c['text']
                             for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_an_undecided_review_is_lost_when_another_session_moves_to_ready(self):
        self._undecided_review_after_claim_loss('ready')

    def test_an_undecided_review_is_lost_when_another_session_moves_to_done(self):
        self._undecided_review_after_claim_loss('done')

    def test_a_periodic_claim_loss_after_a_pass_still_records_passed(self):
        # The watcher sees LOST while the hanger is still alive; finish must
        # prefer the run's own Done move over that lost= stop (ADR 0304).
        other = tasks.agent('conversation:other', client='codex', name='other')
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'pass-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            self.addCleanup(end, proc.pid)
            deadline = time.monotonic() + 60
            ended = None
            while time.monotonic() < deadline and not marker.exists() and ended is None:
                ended = session.step()
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            self.assertIsNone(ended, 'run ended before the replacement claim')
            self.assertEqual(tasks.get(self.task)['status'], 'done')
            tasks.move(self.task, 'ready', actor=tasks.USER)
            tasks.claim(self.task, actor=other)
            # step() sees LOST, stops the client and finishes in one call; lost=
            # must still yield passed (ADR 0304).
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.05)
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertIsNotNone(session.lost, 'watcher never saw the replacement claim')
        self.assertEqual(ended['outcome'], 'passed', ended)
        self.assertIn('passed the review', ended['detail'])
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['holder']['session'], other['session'])
        self.assertTrue(any('ready to merge' in (c.get('text') or '') for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_claim_during_the_return_note_is_left_alone(self):
        # Snapshot-then-release without expected_session used to drop a claim
        # taken while the returned note was written (ADR 0304).
        other = tasks.agent('conversation:other', client='codex', name='other')
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            end(proc.pid)
            proc.wait(timeout=5)
            self.assertTrue(gone(proc.pid))

        real_comment = tasks.comment
        claimed = {'done': False}

        def claim_during_return_note(*args, **kwargs):
            out = real_comment(*args, **kwargs)
            text = args[1] if len(args) > 1 else kwargs.get('text', '')
            if (not claimed['done'] and 'sent this Task back to Ready' in text
                    and kwargs.get('dispatch')):
                tasks.claim(self.task, actor=other)
                claimed['done'] = True
            return out

        with patch.object(tasks, 'comment', claim_during_return_note):
            ended = dispatched.finish(run['id'], 0)
        self.assertTrue(claimed['done'], 'the return note never ran')
        self.assertEqual(ended['outcome'], 'returned', ended)
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['holder']['session'], other['session'])
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_late_return_at_the_round_limit_leaves_an_active_holder(self):
        # The structured return still counts; the person hand-off must not
        # fire while another session already holds the Task (ADR 0304).
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '1'}))
        other = tasks.agent('conversation:other', client='codex', name='other')
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            end(proc.pid)
            proc.wait(timeout=5)
            self.assertTrue(gone(proc.pid))
            tasks.claim(self.task, actor=other)
            ended = dispatched.finish(run['id'], 0)
        self.assertEqual(ended['outcome'], 'returned', ended)
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['holder']['session'], other['session'])
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertFalse(any('sent this Task back 1 times' in (c.get('text') or '')
                             for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_periodic_claim_end_after_a_return_still_records_returned(self):
        # The watcher sees ENDED (person moved to Done) while the hanger is
        # still alive; finish must prefer the run's own Ready move (ADR 0304).
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            self.addCleanup(end, proc.pid)
            deadline = time.monotonic() + 60
            ended = None
            while time.monotonic() < deadline and not marker.exists() and ended is None:
                ended = session.step()
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            self.assertIsNone(ended, 'run ended before the person moved the Task')
            self.assertEqual(tasks.get(self.task)['status'], 'ready')
            tasks.move(self.task, 'done', actor=tasks.USER)
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.05)
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertTrue(session.stopped and session.reason and 'moved the Task to Done' in session.reason,
                        session.reason)
        self.assertEqual(ended['outcome'], 'returned', ended)
        self.assertIn('sent the Task back to Ready', ended['detail'])
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'done')
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_claim_during_round_limit_assign_is_left_alone(self):
        # Ready/no-holder must be checked in the same write as assign, or a
        # claim between the guard's read and the assignment still hands the
        # Task to the person (ADR 0304).
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '1'}))
        other = tasks.agent('conversation:other', client='codex', name='other')
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            end(proc.pid)
            proc.wait(timeout=5)
            self.assertTrue(gone(proc.pid))

        real_assign = tasks.assign
        claimed = {'done': False}

        def claim_before_assign(*args, **kwargs):
            if not claimed['done'] and kwargs.get('add') == ['user']:
                tasks.claim(self.task, actor=other)
                claimed['done'] = True
            return real_assign(*args, **kwargs)

        with patch.object(tasks, 'assign', claim_before_assign):
            ended = dispatched.finish(run['id'], 0)
        self.assertTrue(claimed['done'], 'the round-limit assign never ran')
        self.assertEqual(ended['outcome'], 'returned', ended)
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['holder']['session'], other['session'])
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertFalse(any('sent this Task back 1 times' in (c.get('text') or '')
                             for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_timeout_after_a_return_still_records_returned(self):
        # Reviewer returns and hangs; person moves to Done; the time limit
        # fires before the next claim check (stopped=False). finish must
        # prefer the run's own Ready move over that timeout (ADR 0304).
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 999):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc, minutes=60)
            self.addCleanup(end, proc.pid)
            deadline = time.monotonic() + 60
            ended = None
            while time.monotonic() < deadline and not marker.exists() and ended is None:
                ended = session.step()
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            self.assertIsNone(ended, 'run ended before the person moved the Task')
            self.assertEqual(tasks.get(self.task)['status'], 'ready')
            tasks.move(self.task, 'done', actor=tasks.USER)
            session.limit = 0  # next step hits the time limit before claim check
            while ended is None and time.monotonic() < deadline + 30:
                ended = session.step()
                time.sleep(0.05)
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertFalse(session.stopped)
        self.assertTrue(session.reason and 'limit' in session.reason, session.reason)
        self.assertEqual(ended['outcome'], 'returned', ended)
        self.assertIn('sent the Task back to Ready', ended['detail'])
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'done')
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_timeout_without_a_decision_is_still_failed(self):
        # Undecided reviews keep the timeout failure path (ADR 0304).
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'nothing-then-hang'}), \
                patch.object(dispatched, 'LOST_CHECK', 999):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc, minutes=60)
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            self.assertEqual(tasks.get(self.task)['status'], 'review')
            session.limit = 0
            ended = None
            deadline = time.monotonic() + 30
            while ended is None and time.monotonic() < deadline:
                ended = session.step()
                time.sleep(0.05)
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertEqual(ended['outcome'], 'failed', ended)
        self.assertIn('limit', ended['detail'])
        self.assertFalse(any('sent this Task back' in (c.get('text') or '')
                             for c in tasks.get(self.task)['comments']))
        self.assertEqual(guards.failures_in_a_row(), 1)

    def test_a_late_return_after_the_task_left_ready_does_not_assign_the_person(self):
        # At the round limit, return → person Done → person Ready before
        # finish: the structured return still counts, but Ready now comes
        # from the person's move, not the reviewer's, so the hand-off must
        # not fire (ADR 0304).
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '1'}))
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            end(proc.pid)
            proc.wait(timeout=5)
            self.assertTrue(gone(proc.pid))
        self.assertEqual(tasks.get(self.task)['status'], 'ready')
        tasks.move(self.task, 'done', actor=tasks.USER)
        tasks.move(self.task, 'ready', actor=tasks.USER)
        ended = dispatched.finish(run['id'], 0)
        self.assertEqual(ended['outcome'], 'returned', ended)
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'ready')
        self.assertIsNone(state.get('holder'))
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertFalse(any('sent this Task back 1 times' in (c.get('text') or '')
                             for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', state['assignees'])

    def test_a_repeated_ready_move_at_the_round_limit_still_assigns_the_person(self):
        # Review→Ready then Ready→Ready: status_at stays on the first placement,
        # so matching the latest Ready event wrongly skips the hand-off (ADR 0304).
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '1'}))
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-twice-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            self.addCleanup(end, proc.pid)
            self.assertTrue(_until(marker.exists))
            end(proc.pid)
            proc.wait(timeout=5)
            self.assertTrue(gone(proc.pid))
        ended = dispatched.finish(run['id'], 0)
        self.assertEqual(ended['outcome'], 'returned', ended)
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'ready')
        self.assertIsNone(state.get('holder'))
        self.assertIn('user', state['assignees'])
        self.assertTrue(any('sent this Task back to Ready' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertTrue(any('sent this Task back 1 times' in (c.get('text') or '')
                            for c in state['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_a_recorded_shutdown_preserves_a_return_after_the_claim_ended(self):
        def shutdown_after_move():
            tasks.move(self.task, 'done', actor=tasks.USER)
            self.dispatcher.begin_shutdown()

        ended = self._after_decision('return', shutdown_after_move)
        self.assertEqual(ended['outcome'], 'returned', ended)
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_a_shutdown_after_a_return_still_records_stopped(self):
        # Dispatcher.stop calls Session.stop without store stop_reason; that
        # explicit stop must stay stopped even when the reviewer already
        # returned and still holds the claim (ADR 0304).
        dispatched.run(self.task)
        marker = Path(str(self.record) + '.decided')
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return-then-hang'}):
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            self.addCleanup(end, proc.pid)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not marker.exists():
                self.assertIsNone(session.step())
                time.sleep(0.05)
            self.assertTrue(marker.exists(), 'the session never decided the review')
            self.assertEqual(tasks.get(self.task)['status'], 'ready')
            self.assertTrue(tasks.get(self.task).get('holder'))
            session.stop('was stopped because the dashboard server stopped')
            ended = session.step()
        self.assertIsNotNone(ended, 'the run never ended')
        self.assertEqual(ended['outcome'], 'stopped', ended)
        self.assertEqual(ended['detail'], 'was stopped because the dashboard server stopped')
        self.assertFalse(any('sent this Task back to Ready' in (c.get('text') or '')
                             for c in tasks.get(self.task)['comments']))
        self.assertEqual(guards.failures_in_a_row(), 0)


class ReviewBaseTests(LoopCase):
    """What a reviewer diffs against (T-parfe): exact commits, not just their shape."""

    def _commit(self, name, where=None):
        where = where or self.repo
        (Path(where) / name).write_text(name)
        _git(Path(where), 'add', name)
        _git(Path(where), 'commit', '-q', '-m', name)
        return subprocess.run(['git', '-C', str(where), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()

    def _review_against(self):
        prompt = json.loads(self.record.read_text())['prompt']
        return re.search(r'- Review against: (\S+)', prompt).group(1)

    def test_a_reviewer_of_dispatched_work_diffs_against_the_base_that_was_merged(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            dispatched.run(self.task)
        base = self._commit('later.txt')
        dispatched.run(self.task, role='review')
        self.assertEqual(self._review_against(), base)
        prompt = json.loads(self.record.read_text())['prompt']
        self.assertNotRegex(prompt, r'(?m)^- Work already in the base:')

    def test_a_reviewer_of_interactive_work_diffs_against_the_base_that_was_merged(self):
        _git(self.repo, 'checkout', '-q', '-b', 'feature/x')
        tip = self._commit('work.txt')
        _git(self.repo, 'checkout', '-q', 'dev')
        base = self._commit('later.txt')
        me = tasks.agent('conversation:interactive', client='codex')
        tasks.claim(self.task, actor=me)
        tasks.checkpoint(self.task, 'Done on feature/x', branch='feature/x', commit=tip, actor=me)
        tasks.move(self.task, 'review', actor=me)

        dispatched.run(self.task, role='review')
        self.assertEqual(self._review_against(), base)

    def test_a_continued_branch_is_checkpointed_after_merging_its_base(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            worked = dispatched.run(self.task)
        tip = self._commit('more.txt', where=worked['worktree'])
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            dispatched.run(self.task, role='review')
        base = self._commit('later.txt')
        dispatched.run(self.task)
        mine = [e for e in tasks.history(self.task) if e['kind'] == 'checkpoint' and e['session'].startswith('dispatch:')]
        merged = mine[-1]['data']['commit']
        parents = subprocess.check_output(['git', '-C', str(self.repo), 'show', '-s', '--format=%P', merged],
                                          text=True).split()
        self.assertEqual(parents, [tip, base])
        self.assertIn(f'continuing at {merged}', mine[-1]['data']['text'])


class LandedWorkReviewTests(LoopCase):
    """A review of a Task whose work its base already holds (T-z4vek): the
    prompt names the Task's own commits or the merge that landed them, not
    only a base whose three-dot diff is empty."""

    def _rev(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', *args], text=True).strip()

    def _landed_line(self):
        prompt = json.loads(self.record.read_text())['prompt']
        return next(line for line in prompt.splitlines() if line.startswith('- Work already in the base:'))

    def test_work_landed_by_a_merge_is_reviewed_through_that_merge(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            worked = dispatched.run(self.task)
        work = self._rev(worked['branch'])
        _git(self.repo, 'merge', '-q', '--no-ff', '-m', 'Merge the Task by hand', worked['branch'])
        merge, onto = self._rev('HEAD'), self._rev('HEAD^1')
        (self.repo / 'later.txt').write_text('later')
        _git(self.repo, 'add', 'later.txt')
        _git(self.repo, 'commit', '-q', '-m', 'later')

        with patch.dict(os.environ, {'FAKE_REVIEW': 'nothing'}):
            dispatched.run(self.task, role='review')
        line = self._landed_line()
        self.assertIn(f"holds this Task's work (its commit {work})", line)
        self.assertIn(f'`git diff {onto} {merge}`', line)
        self.assertIn(f'`git log {onto}..{merge}`', line)
        self.assertIn('decide as usual', line)

        # The next review starts from the integration the first one checkpointed, a merge
        # on the Task branch that the base does not hold, and still finds the landing merge.
        integrated = tasks.handoff(self.task)['commit']
        self.assertNotEqual(integrated, work)
        again = dispatched.run(self.task, role='review')
        self.assertIn(f'`git diff {onto} {merge}`', self._landed_line())
        self.assertEqual(tasks.get(self.task)['status'], 'done', again)

    def test_work_fast_forwarded_into_the_base_is_reviewed_as_its_own_commits(self):
        made = self._rev('HEAD')
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            worked = dispatched.run(self.task)
        work = self._rev(worked['branch'])
        _git(self.repo, 'merge', '-q', '--ff-only', worked['branch'])

        dispatched.run(self.task, role='review')
        line = self._landed_line()
        self.assertIn(f'`git log --first-parent {made}..{work}`', line)
        self.assertIn(f'`git diff {made} {work}`', line)

    def test_work_committed_on_the_base_by_an_interactive_session_is_named(self):
        (self.repo / 'done.txt').write_text('done')
        _git(self.repo, 'add', 'done.txt')
        _git(self.repo, 'commit', '-q', '-m', 'Add done.txt')
        work = self._rev('HEAD')
        me = tasks.agent('conversation:interactive', client='codex')
        tasks.claim(self.task, actor=me)
        tasks.checkpoint(self.task, 'Done on dev', branch='dev', commit=work, actor=me)
        tasks.move(self.task, 'review', actor=me)

        dispatched.run(self.task, role='review')
        self.assertIn(f'from `git show {work}` back', self._landed_line())

    def test_a_branch_with_no_commits_of_its_own_names_no_landed_work(self):
        made = self._rev('HEAD')
        at_base = {'tip': made, 'base_commit': made}
        self.assertIsNone(dispatched.landed_work(str(self.repo), at_base, checked=made, made=made))
        self.assertEqual(dispatched.landed_work(str(self.repo), at_base, checked=made, made=None), {'work': made})
        (self.repo / 'more.txt').write_text('more')
        _git(self.repo, 'add', 'more.txt')
        _git(self.repo, 'commit', '-q', '-m', 'more')
        ahead = {'tip': self._rev('HEAD'), 'base_commit': made}  # changes the base lacks: the diff is not empty
        self.assertIsNone(dispatched.landed_work(str(self.repo), ahead, checked=self._rev('HEAD'), made=made))


class CrossClientTests(ClientsCase):
    def test_codex_reviews_what_claude_code_did(self):
        dispatched.run(self.task, client='claude-code')
        status.switch('default', True)
        [review] = loop.reviews('default')
        self.assertEqual(review['client'], 'codex')
        run = dispatched.run(self.task, role='review')
        self.assertEqual((run['client'], run['outcome']), ('codex', 'passed'))

    def test_claude_code_reviews_what_codex_did(self):
        dispatched.run(self.task, client='codex')
        [review] = loop.reviews('default')
        self.assertEqual(review['client'], 'claude-code')


class CleanupTests(LoopCase):
    def test_deleted_workspace_runs_are_cleaned_and_logged_once(self):
        config.register_workspace('deleted')
        present = self.repo.parent / 'present worktree'
        unreachable = self.repo.parent / 'unreachable'
        _git(self.repo, 'worktree', 'add', '--detach', str(present))
        unreachable.mkdir()
        (unreachable / '.git').write_text('gitdir: missing\n')
        for label, path, role in (
            ('present', present, 'work'),
            ('gone', self.repo.parent / 'gone', 'refine'),
            ('unreachable', unreachable, 'work'),
        ):
            store.add({'id': label, 'workspace': 'deleted', 'task': 'T-deleted',
                       'project': 'shop', 'role': role, 'worktree': str(path), 'ended_at': 1})
        config.remove_workspace('deleted')
        worked = dispatched.run(self.task)
        tasks.move(self.task, 'cancelled')

        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(loop.cleanup(), 4)
        self.assertFalse(present.exists())
        self.assertTrue(unreachable.exists())
        self.assertFalse(Path(worked['worktree']).exists())
        for label in ('present', 'gone', 'unreachable'):
            self.assertIsNotNone(store.get(label)['cleaned'])
            self.assertEqual(log.getvalue().count(f'cleaned run {label} '), 1)

        with redirect_stderr(io.StringIO()) as log:
            self.assertEqual(loop.cleanup(), 0)
        self.assertEqual(log.getvalue(), '')

    def test_a_done_tasks_worktree_goes_and_its_branch_stays(self):
        worked = dispatched.run(self.task)
        dispatched.run(self.task, role='review')
        self.assertTrue(Path(worked['worktree']).exists())

        self.assertEqual(loop.cleanup(), 1)
        self.assertFalse(Path(worked['worktree']).exists())
        branches = subprocess.run(['git', '-C', str(self.repo), 'branch', '--list', worked['branch']],
                                  capture_output=True, text=True).stdout
        self.assertIn(worked['branch'], branches)
        self.assertEqual(loop.cleanup(), 0)  # once

    def test_an_open_tasks_worktree_stays(self):
        worked = dispatched.run(self.task)  # in Review, not ended
        self.assertEqual(loop.cleanup(), 0)
        self.assertTrue(Path(worked['worktree']).exists())

    def test_a_worktree_in_use_is_tried_again_later(self):
        worked = dispatched.run(self.task)
        tasks.move(self.task, 'cancelled')
        # Runs record their worktree path; cleanup calls remove_recorded, which
        # returns False while a process still holds the folder (common on Windows).
        with patch.object(loop.worktrees, 'remove_recorded', return_value=False):
            self.assertEqual(loop.cleanup(), 0)
            self.assertTrue(Path(worked['worktree']).exists())
        self.assertEqual(loop.cleanup(), 1)
        self.assertFalse(Path(worked['worktree']).exists())


if __name__ == '__main__':
    import unittest
    unittest.main()
