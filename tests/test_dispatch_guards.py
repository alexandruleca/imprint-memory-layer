"""Guards against runaway dispatched work (ADR 0220, Dispatcher 10)."""

import io
import os
import time
import uuid
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from imprint import needs_you, tasks, tasks_tool
from imprint.tasks.actors import SYSTEM
from imprint.dispatch import dispatched, git, guards, loop, status, store, worktrees

from test_dispatch_loop import LoopCase


def _ended(task, outcome, *, started=None, workspace='default', pid=4242):
    """A finished run, as the Dispatcher records one: with the ``pid`` its
    client ran as, None for a run that never started a client."""
    now = started or time.time()
    # A random id: two runs made in a row can read the same time.time() where the clock is coarse (Windows).
    return store.add({'id': f'{outcome[:2]}{uuid.uuid4().hex[:12]}', 'workspace': workspace, 'task': task,
                      'title': 't', 'project': 'shop', 'client': 'claude-code', 'role': 'work', 'pid': pid,
                      'started_at': now, 'ended_at': now + 1, 'outcome': outcome, 'detail': outcome})


class DailyLimitTests(LoopCase):
    def test_the_eleventh_session_of_a_day_does_not_start_and_the_strip_says_why(self):
        status.switch('default', True)
        for _ in range(10):
            _ended('T-other', 'review')
        self.assertIsNone(self.dispatcher.dispatch())
        shown = status.status('default', projects=False)
        self.assertIn('10 Dispatched sessions started today', shown['held'])
        self.assertFalse(self.record.exists())

    def test_yesterdays_sessions_do_not_count(self):
        for _ in range(10):
            _ended('T-other', 'review', started=time.time() - 2 * 86400)
        self.assertIsNone(guards.held())

    def test_refused_runs_started_nothing_and_do_not_count(self):
        for _ in range(10):
            _ended('T-other', 'refused', pid=None)
        self.assertIsNone(guards.held())


class FailuresInARowTests(LoopCase):
    def test_three_failures_in_a_row_switch_it_off_with_one_comment_to_the_person(self):
        status.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            for title in ('Second', 'Third'):
                tasks.create(title, project='shop', status='ready', acceptance=['ok'])
            for _ in range(3):
                self.assertIsNotNone(self.dispatcher.dispatch())
                self.settle()

        self.assertFalse(store.switched_on('default'))
        notices = [c for c in tasks.user_inbox() if 'switched itself off' in c['text']]
        self.assertEqual(len(notices), 1)
        self.assertIsNone(self.dispatcher.dispatch())

    def test_a_success_or_a_new_switch_on_starts_the_count_again(self):
        status.switch('default', True)
        now = time.time()
        _ended('T-a', 'failed', started=now + 1)
        _ended('T-b', 'review', started=now + 2)
        _ended('T-c', 'failed', started=now + 3)
        self.assertEqual(guards.failures_in_a_row(), 1)
        with patch.object(store.time, 'time', return_value=now + 10):
            status.switch('default', True)  # already on: a role keeps when it was switched on (ADR 0237)
        self.assertEqual(guards.failures_in_a_row(), 1)
        with patch.object(store.time, 'time', return_value=now + 11):
            status.switch('default', False)
        with patch.object(store.time, 'time', return_value=now + 12):
            status.switch('default', True)
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_sessions_the_person_stopped_are_no_failures(self):
        status.switch('default', True)
        now = time.time()
        _ended('T-a', 'failed', started=now + 1)
        _ended('T-b', 'stopped', started=now + 2)
        _ended('T-c', 'failed', started=now + 3)
        self.assertEqual(guards.failures_in_a_row(), 2)

    def test_failed_starts_count_once_per_task_even_when_interleaved(self):
        status.switch('default', True)
        now = time.time()
        for offset, task in enumerate(('T-a', 'T-b', 'T-a', 'T-a'), start=1):
            _ended(task, 'failed', started=now + offset, pid=None)
        self.assertEqual(guards.failures_in_a_row(), 2)



class FailedStartTests(LoopCase):
    """A claimed Task whose session would not start (ADR 0228)."""

    def setUp(self):
        super().setUp()
        for n in range(4):
            tasks.create(f'More {n}', project='shop', status='ready', acceptance=['ok'])
        status.switch('default', True)
        broken = patch.object(dispatched, 'instructions', side_effect=RuntimeError('the skill is unreadable'))
        broken.start()
        self.addCleanup(broken.stop)

    def test_a_failed_start_ends_the_pass(self):
        with redirect_stderr(io.StringIO()):
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual([r['outcome'] for r in store.recent(10)], ['failed'])
        self.assertIn('could not start: the skill is unreadable', store.recent(1)[0]['detail'])

    def test_a_different_reason_starts_a_new_streak_for_the_task(self):
        errors = [RuntimeError(reason) for reason in ('reason A', 'reason B', 'reason B')]
        with patch.object(dispatched, 'instructions', side_effect=errors), redirect_stderr(io.StringIO()):
            self.dispatcher.dispatch()
            self.dispatcher.dispatch()
            self.assertNotIn('user', tasks.get(self.task)['assignees'])
            self.dispatcher.dispatch()
        self.assertIn('user', tasks.get(self.task)['assignees'])
        self.assertEqual(guards.failures_in_a_row(), 1)

    def test_failed_starts_on_three_tasks_switch_every_role_off(self):
        status.set_roles('default', {'work', 'review', 'refine', 'deploy', 'shepherd'})
        with redirect_stderr(io.StringIO()):
            for attempt in range(3):
                self.dispatcher.dispatch()
                if attempt < 2:
                    # Offer a different Task on the next pass.
                    tasks.move(store.recent(1)[0]['task'], 'backlog')
            self.dispatcher.dispatch()
        self.assertEqual(len({r['task'] for r in store.recent(10)}), 3)
        self.assertEqual(len(store.recent(10)), 3)
        self.assertEqual(store.roles('default'), set())
        self.assertFalse(any('user' in s['assignees'] for s in tasks.listing(workspace='default')))
        self.assertEqual(sum('switched itself off' in c['text'] for c in tasks.user_inbox()), 1)


class RepeatedPreparationFailureTests(LoopCase):
    def test_one_failed_preparation_parks_the_task_and_leaves_every_role_on(self):
        branch = worktrees.branch_name(self.task, tasks.get(self.task)['title'])
        failing = patch.object(worktrees, 'prepare',
                               side_effect=git.GitError(f'Could not prepare worktree for {branch}'))
        failing.start()
        self.addCleanup(failing.stop)
        roles = {'work', 'review', 'refine', 'deploy', 'shepherd'}
        status.set_roles('default', roles)
        with redirect_stderr(io.StringIO()):
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertNotIn('user', tasks.get(self.task)['assignees'])
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertIn('user', tasks.get(self.task)['assignees'])
            for _ in range(2):
                self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual(store.roles('default'), roles)
        runs = store.runs_of(self.task)
        self.assertEqual([(r['outcome'], r['pid']) for r in runs], [('failed', None)] * 2)
        self.assertEqual(guards.failures_in_a_row(), 1)
        notices = [c['text'] for c in tasks.user_inbox() if 'Two Dispatched starts' in c['text']]
        self.assertEqual(len(notices), 1)
        self.assertIn(branch, notices[0])
        self.assertIn('worktree', notices[0])
        self.assertTrue(any(row['kind'] == 'assigned' and row['task'] == self.task
                            for row in needs_you._task_rows('default')))

        for hand_back in (lambda: tasks.assign(self.task, remove=['user']),
                          lambda: tasks.ready_for_pickup(self.task)):
            hand_back()
            with redirect_stderr(io.StringIO()):
                self.assertIsNone(self.dispatcher.dispatch())
                self.assertNotIn('user', tasks.get(self.task)['assignees'])
                self.assertIsNone(self.dispatcher.dispatch())
            self.assertIn('user', tasks.get(self.task)['assignees'])
        tasks.ready_for_pickup(self.task)
        failing.stop()
        self.assertEqual(self.dispatcher.dispatch()['task'], self.task)
        self.settle()
        self.assertEqual(tasks.get(self.task)['status'], 'review')


class TaskFailingTwiceTests(LoopCase):
    def test_a_task_that_failed_twice_goes_to_the_person(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)
            self.assertNotIn('user', tasks.get(self.task)['assignees'])
            dispatched.run(self.task)

        state = tasks.get(self.task)
        self.assertIn('user', state['assignees'])
        self.assertTrue(any('leaves it to you' in c['text'] for c in tasks.user_inbox()))
        status.switch('default', True)
        self.assertNotIn(self.task, [s['id'] for s in loop.candidates('default')])

    def test_a_stopped_session_is_no_failure_of_its_task(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            for _ in range(2):
                run, proc = dispatched.start(self.task)
                session = dispatched.Session(run, proc)
                session.stop('was stopped by the person')
                self.assertEqual(session.step()['outcome'], 'stopped')
        self.assertNotIn('user', tasks.get(self.task)['assignees'])



class OutsideTheTaskTests(LoopCase):
    """Four review rounds, and failures outside the Task that do not count (ADR 0255)."""

    def test_four_returned_reviews_hand_the_task_over_by_default(self):
        dispatched.run(self.task)
        for n in range(2):
            _from_another_device(self.task, {'run': f'b-review-{n}', 'role': 'review', 'outcome': 'returned',
                                             'started': True})
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            dispatched.run(self.task, role='review')  # the third round: the Task stays with the agents
        self.assertNotIn('user', tasks.get(self.task)['assignees'])
        dispatched.run(self.task)
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            dispatched.run(self.task, role='review')  # the fourth
        self.assertIn('user', tasks.get(self.task)['assignees'])
        self.assertTrue(any('sent this Task back 4 times' in c['text'] for c in tasks.user_inbox()))

    def test_a_client_that_is_not_signed_in_counts_no_failure_and_is_checked_again(self):
        from imprint.dispatch import clients
        with patch.dict(os.environ, {'FAKE_MODE': 'signed-out'}):
            for _ in range(2):
                run = dispatched.run(self.task)
                self.assertEqual(run['outcome'], 'failed', run)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])
        note = [e for e in tasks.history(self.task) if e['kind'] == 'comment' and e['actor'] == 'system'][-1]
        self.assertIn('does not count toward handing the Task to you: Claude Code is not signed in', note['data']['text'])
        self.assertIn('`claude auth login`', note['data']['text'])
        self.assertIs(note['data']['dispatch']['counted'], False)
        # The client's check runs again, and it is unavailable while it says it is signed out.
        with patch.dict(os.environ, {'FAKE_SIGNED_OUT': '1'}):
            claude = next(c for c in clients.detected() if c['client'] == 'claude-code')
            self.assertFalse(claude['available'])
            self.assertEqual(claude['reason'], 'Claude Code is not signed in here: run `claude auth login`')
        claude = next(c for c in clients.detected(refresh=True) if c['client'] == 'claude-code')
        self.assertTrue(claude['available'], claude)

    def test_an_error_before_the_claim_was_taken_over_counts_no_failure(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'crash'}):
            for _ in range(2):
                self.assertEqual(dispatched.run(self.task)['outcome'], 'failed')
        self.assertNotIn('user', tasks.get(self.task)['assignees'])
        note = [e for e in tasks.history(self.task) if e['kind'] == 'comment' and e['actor'] == 'system'][-1]
        self.assertIn('it ended with an error before its session took the claim over', note['data']['text'])
        # A note from an earlier release, without the flag, still counts.
        _from_another_device(self.task, {'run': 'b-old', 'role': 'work', 'outcome': 'failed', 'started': True})
        _from_another_device(self.task, {'run': 'b-old-2', 'role': 'work', 'outcome': 'failed', 'started': True})
        guards.after_failure({'task': self.task, 'workspace': 'default'})
        self.assertIn('user', tasks.get(self.task)['assignees'])


def _from_another_device(task: str, tag: dict, *, actor: str = 'system') -> None:
    """A note at the end of a run on another paired device, arriving by sync."""
    created = next(e for e in tasks.history(task) if e['kind'] == 'created')
    now = time.time()
    tasks.sync_import([{'type': 'event', 'id': uuid.uuid4().hex, 'task': created['task'], 'kind': 'comment',
                        'hlc': f'{int(now * 1000):013d}.0000', 'device': 'device-b', 'actor': actor,
                        'session': None if actor == 'system' else 'conversation:b1', 'agent': None,
                        'client': None if actor == 'system' else 'codex', 'recorded_at': now,
                        'data': {'text': f"The Dispatched session (Codex) {tag['outcome']}.", 'to': [],
                                 'dispatch': tag}}])


class PairedDevicesCountTests(LoopCase):
    """The rounds and failures every paired device made count (ADR 0234)."""

    def test_a_review_another_device_returned_counts_toward_the_hand_over(self):
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '2'}))
        dispatched.run(self.task)
        _from_another_device(self.task, {'run': 'b-review', 'role': 'review', 'outcome': 'returned',
                                         'started': True})
        with patch.dict(os.environ, {'FAKE_REVIEW': 'return'}):
            dispatched.run(self.task, role='review')  # this device's first returned review: the second in all
        self.assertIn('user', tasks.get(self.task)['assignees'])
        self.assertTrue(any('sent this Task back 2 times' in c['text'] for c in tasks.user_inbox()))

    def test_a_failure_on_another_device_counts_toward_the_hand_over(self):
        _from_another_device(self.task, {'run': 'b-work', 'role': 'work', 'outcome': 'failed', 'started': True})
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)
        self.assertIn('user', tasks.get(self.task)['assignees'])
        self.assertTrue(any('failed on this Task 2 times' in c['text'] for c in tasks.user_inbox()))

    def test_what_does_not_count_on_another_device_does_not_count_here(self):
        _from_another_device(self.task, {'run': 'b-start', 'role': 'work', 'outcome': 'failed', 'started': False})
        _from_another_device(self.task, {'run': 'b-agent', 'role': 'work', 'outcome': 'failed', 'started': True},
                             actor='agent')  # only Imprint's own notes count
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])

    def test_imprints_notes_at_a_runs_end_carry_the_tag_every_device_counts(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            failed = dispatched.run(self.task)
        tags = [e['data']['dispatch'] for e in tasks.history(self.task)
                if e['kind'] == 'comment' and 'dispatch' in e['data']]
        self.assertEqual(tags, [{'run': failed['id'], 'role': 'work', 'outcome': 'failed', 'started': True}])

    def test_only_imprint_tags_a_note(self):
        tag = {'run': 'x1', 'role': 'work', 'outcome': 'failed', 'started': True}
        for actor in (tasks.USER, tasks.agent('conversation:a1', client='codex')):
            with self.subTest(actor=actor['kind']), self.assertRaises(PermissionError):
                tasks.comment(self.task, 'I failed, honest', actor=actor, dispatch=tag)
        with self.assertRaises(ValueError):
            tasks.comment(self.task, 'odd', actor=SYSTEM, dispatch={**tag, 'outcome': 'exploded'})


class OwnTasksTests(LoopCase):
    def dispatched_agent(self, task=None):
        """The agent a Dispatched session became after taking its claim over."""
        dispatched.run(task or self.task)
        record = self.recorded()
        return tasks.agent('conversation:' + record['argv'][record['argv'].index('--session-id') + 1],
                           client='claude-code')

    def test_the_board_knows_dispatched_sessions_by_the_token_takeover(self):
        agent = self.dispatched_agent()
        sessions = tasks.dispatched_sessions()
        self.assertIn(agent['session'], sessions)
        self.assertTrue(any(s.startswith('dispatch:') for s in sessions))

    def test_a_stale_takeover_without_the_token_is_another_agents(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)  # leaves the Task Ready again
        other = tasks.agent('conversation:interactive', client='codex')
        tasks.claim(self.task, actor=other)
        self.assertNotIn('conversation:interactive', tasks.dispatched_sessions())

    def test_a_dispatched_sessions_follow_up_of_the_persons_task_can_be_ready(self):
        agent = self.dispatched_agent()
        tasks_tool.create(title='Follow-up found', project='shop', status='Ready', acceptance=['ok'],
                          actor=agent, workspace='default')
        made = tasks.listing(text='Follow-up found')[0]
        self.assertEqual((made['status'], tasks.generation(made['id'])), ('ready', 1))  # ADR 0259
        status.switch('default', True)
        self.assertIn(made['id'], [s['id'] for s in loop.candidates('default')])

    def test_an_interactive_agents_new_task_can_be_ready(self):
        agent = tasks.agent('conversation:interactive', client='claude-code')
        tasks_tool.create(title='Planned', project='shop', status='Ready', acceptance=['ok'], actor=agent,
                          workspace='default')
        self.assertEqual(tasks.listing(text='Planned')[0]['status'], 'ready')

    def test_a_task_a_dispatched_session_moved_to_ready_is_a_follow_up_the_dispatcher_takes(self):
        agent = self.dispatched_agent()
        promoted = tasks.create('Found work', project='shop', acceptance=['ok'], actor=agent)['id']
        tasks.move(promoted, 'ready', actor=agent)
        status.switch('default', True)

        self.assertEqual(tasks.generation(promoted), 1)
        self.assertIn(promoted, [s['id'] for s in loop.candidates('default')])

    def test_a_task_a_review_sent_back_to_ready_is_taken_again(self):
        agent = self.dispatched_agent()  # the Task is in Review now
        reviewer = tasks.agent('conversation:reviewer', client='codex')
        tasks.move(self.task, 'ready', actor=reviewer)
        status.switch('default', True)
        self.assertIn(self.task, [s['id'] for s in loop.candidates('default')])
        self.assertIsNotNone(agent)

    def test_a_follow_ups_task_claimed_and_released_into_ready_waits_for_the_person(self):
        follow_up = tasks.create('Follow-up', project='shop', acceptance=['ok'], status='ready',
                                 actor=self.dispatched_agent())['id']
        agent = self.dispatched_agent(follow_up)  # a session on the follow-up, Generation 1
        made = tasks.create('Its own follow-up', project='shop', acceptance=['ok'], actor=agent)['id']  # Backlog
        tasks.claim(made, actor=agent)
        tasks.release(made, actor=agent)  # with criteria, a release puts it in Ready
        self.assertEqual(tasks.get(made)['status'], 'ready')
        status.switch('default', True)

        self.assertEqual(tasks.generation(made), 2)
        self.assertNotIn(made, [s['id'] for s in loop.candidates('default')])
        tasks.move(made, 'backlog', actor=tasks.USER)
        tasks.move(made, 'ready', actor=tasks.USER)  # the person decides
        self.assertIn(made, [s['id'] for s in loop.candidates('default')])

    def test_a_backlog_task_a_follow_ups_session_put_in_review_is_never_reviewed(self):
        follow_up = tasks.create('Follow-up', project='shop', acceptance=['ok'], status='ready',
                                 actor=self.dispatched_agent())['id']
        agent = self.dispatched_agent(follow_up)
        mine = tasks.create('Idea', project='shop', acceptance=['ok'], actor=tasks.USER)['id']  # Backlog
        tasks.move(mine, 'review', actor=agent)
        status.switch('default', True)

        self.assertNotIn(mine, [s['id'] for s in loop.reviews('default')])
        tasks.move(mine, 'ready', actor=tasks.USER)
        tasks.move(mine, 'review', actor=tasks.USER)
        self.assertIn(mine, [s['id'] for s in loop.reviews('default')])

    def test_a_claim_released_back_to_backlog_feeds_nothing(self):
        agent = self.dispatched_agent()
        mine = tasks.create('Groom me', project='shop', actor=tasks.USER)['id']
        tasks.claim(mine, actor=agent)
        tasks.edit(mine, acceptance=['it works'], actor=agent)
        tasks.release(mine, status='backlog', actor=SYSTEM)  # as the Dispatcher ends a refinement
        self.assertEqual(tasks.generation(mine), 0)
        interactive = tasks.agent('conversation:interactive', client='claude-code')
        tasks.move(mine, 'ready', actor=interactive)
        status.switch('default', True)
        self.assertIn(mine, [s['id'] for s in loop.candidates('default')])


if __name__ == '__main__':
    unittest.main()
