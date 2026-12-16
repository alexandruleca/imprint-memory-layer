"""What waits for the person wakes Mend first, in batches (ADR 0494 / T-d79pw)."""

from __future__ import annotations

import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from imprint import config, config_schema, needs_you, tasks
from imprint.dispatch import claimcheck, decisions, guards, loop, mend_log, mending, store, waiting
from imprint.tasks import settlements
from imprint.tasks import mend as board_mend
from imprint.tasks.actors import SYSTEM

from test_dispatch_claims import _pair
from test_dispatch_loop import LoopCase
from test_dispatch_symptoms import BoardCase

AGENT = tasks.agent('conversation:asker', name='forge', client='codex')
HOUR = 3600.0
ELSEWHERE = 'device-b-123456'


class WaitingCase(BoardCase):
    """Mend and "Decides for you" on, and one quiet Task on the Board."""

    def setUp(self):
        super().setUp()
        waiting.reset()
        self.addCleanup(waiting.reset)
        store.set_roles('default', {'mend'})
        store.set_mend_decides('default', True)

    def task_of(self, title='Another Task', **given):
        return tasks.create(title, project=given.pop('project', 'shop'), **given)['id']

    def ask(self, task=None, text='Which store?', category='decision', actor=AGENT):
        return tasks.block(task or self.task, text, options=['SQLite', 'Postgres'], recommendation='SQLite',
                           category=category, actor=actor)

    def row(self, kind, task=None, *, reason='It waits', version='1', project='shop', since=None):
        """A row as ``needs_you`` words it, for kinds that take a repository to come about."""
        task = task or self.task
        return {'id': f'{kind}:{task}:{version}', 'kind': kind, 'task': task, 'title': 'A Task', 'reason': reason,
                'project': project, 'since': time.time() if since is None else since, 'workspace': 'default'}

    def rows(self, *rows):
        patcher = patch.object(needs_you, 'task_rows', return_value=list(rows))
        patcher.start()
        self.addCleanup(patcher.stop)

    def due(self, after=HOUR, **given):
        """What Mend is offered ``after`` so many seconds."""
        waiting.look('default')
        return waiting.due('default', now=time.time() + after, **given)

    def offered(self, after=HOUR):
        return [(row['kind'], row['task']) for symptom in self.due(after) for row in symptom['rows']]

    def take(self, symptom, outcome='mended', text='Looked at'):
        """A whole mending of ``symptom``, without its session."""
        claims = waiting.reserve(symptom, duration=600)
        waiting._finish(symptom['rows'], claims, 'default', outcome, text)
        return claims


class OfferedOnceTests(WaitingCase):
    def test_every_kind_of_row_is_offered_once_for_each_version_of_its_reason(self):
        for kind in waiting.ROWS:
            if kind == 'question':
                continue  # below, with a Question of its own
            with self.subTest(kind):
                task = self.task_of()
                with patch.object(needs_you, 'task_rows', return_value=[self.row(kind, task)]):
                    [symptom] = self.due()
                    self.assertEqual([row['kind'] for row in symptom['rows']], [kind])
                    self.take(symptom)
                    self.assertEqual(self.due(), [])
                with patch.object(needs_you, 'task_rows', return_value=[self.row(kind, task, version='2')]):
                    self.assertEqual(self.offered(), [(kind, task)])  # its reason started again

    def test_a_question_is_offered_once_and_a_new_one_again(self):
        self.ask()
        [symptom] = self.due()
        self.assertIn('Which store?', symptom['facts'])
        self.take(symptom)
        self.assertEqual(self.due(), [])
        tasks.unblock(self.task, actor=tasks.USER)
        self.ask(text='Which colour?')
        self.assertEqual(self.offered(), [('question', self.task)])

    def test_rows_of_a_real_board_are_found(self):
        asked, given, noted = self.task, self.task_of('Given'), self.task_of('Noted')
        self.ask(asked)
        tasks.assign(given, add=['user'], actor=AGENT)
        tasks.comment(noted, 'The build needs a newer compiler', to=['user'], actor=AGENT)
        reviewed = self.task_of('Reviewed', status='ready', acceptance=['ok'])
        worker = tasks.agent('conversation:worker', name='anvil', client='codex')
        tasks.claim(reviewed, actor=worker)
        tasks.checkpoint(reviewed, 'worked', branch='task/x', commit='a' * 40, actor=worker)
        tasks.move(reviewed, 'review', actor=worker)
        self.assertEqual(sorted(self.offered()), sorted([
            ('question', asked), ('assigned', given), ('comment', noted), ('review', reviewed)]))

    def test_a_failed_mending_is_tried_once_more_and_a_stopped_one_does_not_count(self):
        self.ask()
        self.take(self.due()[0], 'stopped', 'switched off')
        self.take(self.due()[0], 'failed', 'ended without a diagnosis')
        self.take(self.due()[0], 'failed', 'ended without a diagnosis')
        self.assertEqual(self.due(), [])

    def test_a_result_stands_for_good_not_only_for_a_week(self):
        self.ask()
        self.take(self.due()[0])
        with patch('imprint.tasks.mend.time.time', return_value=time.time() + 30 * 24 * HOUR):
            self.assertEqual(self.due(), [])

    def test_a_dismissed_row_is_not_offered(self):
        self.ask()
        [row] = [row for row in needs_you.task_rows('default') if row['kind'] == 'question']
        needs_you.dismiss(row['id'], 'default')
        self.assertEqual(self.due(), [])


class WaitTests(WaitingCase):
    def test_a_row_is_offered_after_the_wait_the_person_sets(self):
        self.ask()
        self.assertEqual(self.due(after=29 * 60), [])
        self.assertEqual(len(self.due(after=31 * 60)), 1)
        config_schema.set_value(waiting.SETTING, '5')
        self.assertEqual(len(self.due(after=6 * 60)), 1)

    def test_a_wait_of_zero_offers_nothing(self):
        self.ask()
        config_schema.set_value(waiting.SETTING, '0')
        with patch.object(waiting, '_look_soon') as soon:
            self.assertEqual(waiting.due('default', now=time.time() + HOUR), [])
        soon.assert_not_called()

    def test_nothing_is_read_or_offered_until_the_person_lets_mend_decide(self):
        self.ask()
        store.set_mend_decides('default', False)
        with patch.object(waiting, '_look_soon') as soon:
            self.assertEqual(waiting.due('default', now=time.time() + HOUR), [])
        soon.assert_not_called()
        [symptom] = (store.set_mend_decides('default', True), self.due())[1]
        store.set_mend_decides('default', False)
        self.assertIsNone(waiting.still(symptom))  # switched off since it was lined up


class BatchTests(WaitingCase):
    def test_one_batch_takes_ten_rows_those_that_hold_up_most_first(self):
        waits = [self.task_of(f'Waits {n}') for n in range(12)]
        for task in waits:
            self.ask(task)
        # 7 holds up two Tasks, one through the other; 4 holds up one.
        direct = self.task_of('Behind 7', blockers=[waits[7]])
        self.task_of('Behind that', blockers=[direct])
        self.task_of('Behind 4', blockers=[waits[4]])
        [symptom] = self.due()
        self.assertEqual(len(symptom['rows']), waiting.BATCH)
        self.assertEqual([(row['task'], row['holds_up']) for row in symptom['rows'][:3]],
                         [(waits[7], 2), (waits[4], 1), (symptom['rows'][2]['task'], 0)])
        self.assertEqual(symptom['title'], '10 things waiting for you in shop')
        self.take(symptom)
        [rest] = self.due()
        self.assertEqual(len(rest['rows']), 2)

    def test_a_finished_task_is_held_up_no_more(self):
        self.ask()
        behind = self.task_of('Behind', blockers=[self.task])
        tasks.move(behind, 'cancelled')
        self.assertEqual(self.due()[0]['rows'][0]['holds_up'], 0)

    def test_the_rows_of_one_task_stay_together(self):
        tasks_of = [self.task_of(f'T{n}') for n in range(6)]
        self.rows(*[self.row(kind, task) for kind in ('review', 'merge') for task in tasks_of[:4]],
                  *[self.row(kind, tasks_of[4]) for kind in ('review', 'merge', 'landing')], self.row('review', tasks_of[5]))
        [symptom] = self.due()
        taken = [row['task'] for row in symptom['rows']]
        self.assertLessEqual(len(taken), waiting.BATCH)
        for task in set(taken):
            self.assertEqual(taken.count(task), {tasks_of[4]: 3, tasks_of[5]: 1}.get(task, 2))

    def test_a_batch_holds_one_project(self):
        self.task_of('Behind', blockers=[self.task])
        self.rows(self.row('review', self.task_of(project='mill'), project='mill'), self.row('review'))
        self.assertEqual([symptom['project'] for symptom in self.due()], ['shop', 'mill'])  # shop holds up a Task
        for symptom in self.due():
            self.assertEqual({row['project'] for row in symptom['rows']}, {symptom['project']})

    def test_a_task_something_else_is_on_waits(self):
        self.ask()
        self.assertEqual(self.due(busy={self.task}), [])


class LeftToThePersonTests(WaitingCase):
    def test_prompts_and_workspace_approvals_never_wake_mend(self):
        for kind in ('answer', 'workspace', 'dispatcher', 'symptom'):
            self.assertNotIn(kind, waiting.ROWS)
        report = {'agents': [{'id': 'a1', 'state': 'needs_answer', 'client': 'claude-code', 'since': 1.0,
                              'task': {'id': self.task, 'title': 'A Task'}, 'prompts': [{'id': 'p1'}]}],
                  'prompts': []}
        request = {'id': 'w1', 'client': 'codex', 'workspace': 'default', 'folder': '/x', 'overlaps': [], 'asked_at': 1.0}
        with patch('imprint.agents_live.answer_report', return_value=report), \
                patch('imprint.workspace_policy.use_requests', return_value=[request]):
            shown = {row['kind'] for row in needs_you.rows('default')['rows']}
            self.assertLessEqual({'answer', 'workspace'}, shown)
            self.assertEqual(self.due(), [])

    def test_questions_only_the_person_answers_are_left(self):
        for category in ('security', 'data-loss', 'spending'):
            task = self.task_of(category)
            self.ask(task, category=category)
        self.assertEqual(self.due(), [])
        access = self.task_of('access')
        self.ask(access, category='access')
        self.assertEqual(self.offered(), [('question', access)])

    def test_an_answered_question_still_shown_is_left(self):
        asked = self.ask()
        settlements.settle_question(self.task, '1', why='ADR 12', run='r1', workspace='default')
        self.assertIn('question', [row['kind'] for row in needs_you.task_rows('default')])
        self.assertNotIn('question', [kind for kind, _ in self.offered()])
        self.assertTrue(asked)

    def test_a_task_the_person_took_or_someone_works_on_is_left(self):
        tasks.assign(self.task, add=['user'], actor=tasks.USER)
        held = self.task_of('Held', status='ready', acceptance=['ok'])
        tasks.claim(held, actor=AGENT)
        tasks.comment(held, 'Look at this', to=['user'], actor=AGENT)
        self.assertEqual(self.due(), [])

    def test_a_decision_mend_made_twice_is_not_offered_a_third_time(self):
        for _ in range(settlements.LIMIT):
            tasks.assign(self.task, add=['user'], actor=AGENT)
            self.assertEqual(self.offered(), [('assigned', self.task)])
            settlements.hand_back(self.task, '1. Go on', why='No need', run='r1', workspace='default')
        tasks.assign(self.task, add=['user'], actor=AGENT)
        self.assertNotIn('assigned', [kind for kind, _ in self.offered()])

    def test_a_task_left_to_another_device_is_left(self):
        self.ask()
        with patch.object(mending, 'left_elsewhere', return_value='left to bedrock'):
            self.assertEqual(self.due(), [])


class StillWaitingTests(WaitingCase):
    def test_what_ended_since_the_look_is_dropped_and_not_offered_again(self):
        other = self.task_of('Other')
        self.ask()
        self.ask(other)
        [symptom] = self.due()
        tasks.answer(self.task, 'Postgres')
        self.assertEqual([row['task'] for row in waiting.still(symptom)['rows']], [other])
        self.assertEqual([row['task'] for found in waiting.due('default', now=time.time() + HOUR)
                          for row in found['rows']], [other])
        tasks.answer(other, 'Postgres')
        self.assertIsNone(waiting.still(symptom))
        self.assertEqual(waiting.due('default', now=time.time() + HOUR), [])

    def test_each_reason_that_ended_is_noticed(self):
        noted, given = self.task_of('Noted'), self.task_of('Given')
        reviewed = self.task_of('Reviewed', acceptance=['ok'])
        tasks.comment(noted, 'Look', to=['user'], actor=AGENT)
        tasks.assign(given, add=['user'], actor=AGENT)
        real = needs_you.task_rows('default')
        self.rows(*real, self.row('review', reviewed))
        [symptom] = self.due()
        self.assertEqual(len(symptom['rows']), 3)
        self.assertEqual(len(waiting.still(symptom)['rows']), 3)
        tasks.mark_user_read([row['id'] for row in real if row['kind'] == 'comment'], workspace='default')
        tasks.assign(given, remove=['user'], actor=tasks.USER)
        time.sleep(0.002)
        tasks.move(reviewed, 'ready', actor=tasks.USER)
        self.assertIsNone(waiting.still(symptom))

    def test_an_old_look_is_followed_by_another_in_the_background(self):
        self.ask()
        self.assertEqual(waiting.due('default', now=time.time() + HOUR), [])  # nothing read yet: the pass does not wait
        for thread in list(waiting._looking.values()):
            thread.join(30)
        self.assertEqual(len(waiting.due('default', now=time.time() + HOUR)), 1)
        with patch.object(waiting, '_look_soon') as soon:
            waiting.due('default')
            soon.assert_not_called()
            with patch('imprint.dispatch.waiting.time.time', return_value=time.time() + waiting.REFRESH + 1):
                waiting.due('default')
            soon.assert_called_once()

    def test_a_look_that_fails_is_reported_and_offers_nothing(self):
        said = io.StringIO()
        with redirect_stderr(said), patch.object(needs_you, 'task_rows', side_effect=OSError('disk')):
            waiting._look_soon('default')
            for thread in list(waiting._looking.values()):
                thread.join(30)
        self.assertIn('could not read what waits', said.getvalue())
        self.assertEqual(waiting.due('default', now=time.time() + HOUR), [])


class TwoDeviceTests(WaitingCase):
    """This device and a paired one whose Board copy it exchanges events with."""

    def setUp(self):
        super().setUp()
        self.paired = config.tasks_db_path('default').with_name('paired.sqlite3')

    def there(self):
        """Work on the paired device's copy of the Board."""
        stack = patch.object(config, 'tasks_db_path', return_value=self.paired), \
            patch('imprint.tasks.actors._device', return_value=ELSEWHERE)
        return _Both(stack)

    def carry(self, *tasks_of):
        """This device's events on the given Tasks, received by the other."""
        from imprint.tasks.merge import import_events
        events = [event for task in tasks_of for event in tasks.history(task)]
        with self.there():
            import_events(events, 'default')

    def bring(self, *tasks_of):
        from imprint.tasks.merge import import_events
        with self.there():
            events = [event for task in tasks_of for event in tasks.history(task)]
        import_events(events, 'default')

    def test_two_devices_that_reserve_at_once_settle_each_row_once(self):
        other = self.task_of('Other')
        self.ask()
        self.ask(other)
        self.carry(self.task, other)
        [here] = self.due()
        with self.there(), patch('imprint.tasks.store.time.time', return_value=time.time() - 1):
            theirs = waiting.reserve({**here, 'rows': [row for row in here['rows'] if row['task'] == self.task]},
                                     duration=600)
        ours = waiting.reserve(here, duration=600)  # neither has heard of the other
        self.assertEqual((len(theirs), len(ours)), (1, 2))
        self.bring(self.task)
        self.carry(self.task, other)
        kept, claims = waiting.keep_held(here, ours)
        self.assertEqual([row['task'] for row in kept['rows']], [other])
        self.assertEqual(set(claims), {kept['rows'][0]['id']})
        with self.there():
            their_kept, _ = waiting.keep_held({**here, 'rows': [row for row in here['rows'] if row['task'] == self.task]},
                                              theirs)
        self.assertEqual([row['task'] for row in their_kept['rows']], [self.task])

    def test_a_task_with_one_row_lost_is_given_back_whole(self):
        self.ask()
        tasks.comment(self.task, 'Look at this', to=['user'], actor=AGENT)
        self.carry(self.task)
        [here] = self.due()
        self.assertEqual(len(here['rows']), 2)
        with self.there(), patch('imprint.tasks.store.time.time', return_value=time.time() - 1):
            waiting.reserve({**here, 'rows': here['rows'][:1]}, duration=600)
        ours = waiting.reserve(here, duration=600)
        self.bring(self.task)
        kept, claims = waiting.keep_held(here, ours)
        self.assertIsNone(kept)
        self.assertEqual(claims, {})
        # Its other row is free again, but not while the paired device looks at the Task.
        self.assertTrue(board_mend.available_in(tasks.history(self.task), waiting._key(here['rows'][1]), kept=None))
        self.assertEqual(self.due(), [])

    def test_what_the_other_device_looked_at_is_not_offered_here(self):
        self.ask()
        self.carry(self.task)
        [here] = self.due()
        with self.there():
            self.take(here)
        self.bring(self.task)
        self.assertEqual(self.due(), [])
        self.assertIsNone(waiting.still(here))


class _Both:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for one in self.patches:
            one.start()

    def __exit__(self, *_):
        for one in self.patches:
            one.stop()


class LeaveTests(WaitingCase):
    """``mend_decide`` in a mending of what waits."""

    def setUp(self):
        super().setUp()
        self.ask()
        self.other = self.task_of('Other')
        [symptom] = self.due()
        claims = waiting.reserve(symptom, duration=600)
        store.add({'id': 'batch-1', 'workspace': 'default', 'task': '', 'title': symptom['title'], 'project': 'shop',
                   'client': 'claude-code', 'role': 'mend', 'started_at': time.time(), 'pid': os.getpid(),
                   'refs': json.dumps({'symptom': symptom, 'mend_claims': claims, 'skip_claim': True})})
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'batch-1'})
        env.start()
        self.addCleanup(env.stop)

    def decide(self, decision, task, reason='ADR 12 settles it', **given):
        return decisions.request(decision, task=task, reason=reason, **given)

    def test_leaving_a_task_changes_nothing_on_it_and_says_why(self):
        before = tasks.get(self.task)
        result = self.decide('leave_with_person', self.task, 'Only you can say which store the customers use.')
        self.assertTrue(result['performed'], result['reason'])
        after = tasks.get(self.task)
        self.assertEqual({key: after[key] for key in ('status', 'blocked', 'assignees', 'comments')},
                         {key: before[key] for key in ('status', 'blocked', 'assignees', 'comments')})
        [ended] = [event for event in tasks.history(self.task) if event['kind'] == 'mend_finished']
        self.assertEqual((ended['data']['left'], ended['data']['text']),
                         (True, 'Only you can say which store the customers use.'))
        self.assertEqual(self.due(), [])
        self.assertIn('1 task left with you', mend_log.summary(
            mend_log._counts(mending.list_log(workspace='default')), []))

    def test_a_task_left_with_the_person_is_not_decided_after_all(self):
        self.decide('leave_with_person', self.task, 'Your call.')
        for decision, given in (('settle_question', {'option': '1'}), ('leave_with_person', {})):
            result = self.decide(decision, self.task, **given)
            self.assertFalse(result['performed'])
            self.assertIn('left it with the person already', result['reason'])
        self.assertTrue(tasks.get(self.task)['blocked'])

    def test_only_the_tasks_given_are_decided_or_left(self):
        tasks.block(self.other, 'Waiting', actor=AGENT)
        for decision in ('clear_block', 'leave_with_person'):
            result = self.decide(decision, self.other)
            self.assertFalse(result['performed'])
            self.assertIn('not among the Tasks', result['reason'])
        self.assertTrue(tasks.get(self.other)['blocked'])
        self.assertTrue(self.decide('settle_question', self.task, option='1')['performed'])

    def test_leaving_needs_a_reason_and_a_mending_of_what_waits(self):
        self.assertIn('what it needs', self.decide('leave_with_person', self.task, ' ')['reason'])
        store.update('batch-1', refs=json.dumps({'symptom': {'kind': 'pass_over', 'task': self.task}}))
        result = self.decide('leave_with_person', self.task)
        self.assertFalse(result['performed'])
        self.assertIn('put it in your diagnosis', result['reason'])


class MendingTests(LoopCase):
    """Whole mendings, with a stand-in for the client."""

    def setUp(self):
        super().setUp()
        waiting.reset()
        self.addCleanup(waiting.reset)
        store.set_roles('default', {'mend'})
        store.set_mend_decides('default', True)
        config_schema.set_value(waiting.SETTING, '1')
        self.other = tasks.create('Other', project='shop')['id']
        for task in (self.task, self.other):
            tasks.block(task, 'Which store?', options=['SQLite', 'Postgres'], recommendation='SQLite',
                        category='decision', actor=AGENT)
        self.look()

    def look(self):
        """The rows as they stand, as if they had waited an hour."""
        waiting.look('default')
        looked, rows = waiting._found['default']
        waiting._found['default'] = (looked, [{**row, 'since': row['since'] - HOUR} for row in rows])

    def test_one_session_settles_one_task_and_leaves_the_other(self):
        asked = [{'decision': 'settle_question', 'task': self.task, 'reason': 'ADR 12', 'option': '1'},
                 {'decision': 'leave_with_person', 'task': self.other, 'reason': 'Only you know the customers.'}]
        with patch.dict(os.environ, {'FAKE_MEND_DECIDE': json.dumps(asked)}):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual((ended['role'], ended['outcome'], ended['title']),
                         ('mend', 'mended', '2 things waiting for you in shop'))
        said = self.recorded()['prompt']
        self.assertIn('to look at what waits for the person on its Board', said)
        self.assertIn('## Mending', said)
        self.assertIn('### When things wait for the person', said)
        for task in (self.task, self.other):
            self.assertIn(f'  - {task} (', said)
        self.assertFalse(tasks.get(self.task)['blocked'])
        self.assertTrue(tasks.get(self.other)['blocked'])
        self.assertEqual([c for c in tasks.get(self.other)['comments'] if 'user' in (c.get('to') or [])], [])
        self.look()
        self.assertIsNone(self.dispatcher.dispatch())  # each was looked at: nothing more to start
        counts = mend_log._counts(mending.list_log(workspace='default'))
        self.assertEqual((counts['mendings'], counts['decided'], counts['left']), (1, 1, 1))

    def test_what_the_session_neither_settles_nor_leaves_is_not_offered_again(self):
        self.assertIsNotNone(self.dispatcher.dispatch())
        self.settle()
        self.assertTrue(tasks.get(self.task)['blocked'])
        self.look()
        self.assertIsNone(self.dispatcher.dispatch())

    def test_a_mending_switched_off_under_way_gives_its_rows_back(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(claimcheck, 'exchange', return_value='no answer'), \
                redirect_stderr(io.StringIO()):
            _pair(seen=30)
            self.assertIsNone(self.dispatcher.dispatch())
        [run] = store.recent(1)
        self.assertEqual(run['outcome'], 'stopped')
        store.hold_claims('default', 0, '')
        self.look()
        self.assertEqual(len(waiting.due('default')[0]['rows']), 2)

    def test_a_claim_that_waits_for_a_paired_device_holds_this_mending_too(self):
        _pair(seen=30)
        store.hold_claims('default', time.time() + 10, 'waiting for bedrock')
        self.assertIsNone(self.dispatcher.mend())
        self.assertEqual(store.recent(1), [])

    def test_rows_another_device_reserved_meanwhile_are_not_looked_at(self):
        def theirs(workspace, claimed_at, *, task, **_):
            # The exchange brings a reservation made there a moment before ours.
            for row in mending.symptom_of(store.recent(1)[0])['rows']:
                if row['task'] == self.task == task:
                    ours = [e for e in tasks.history(task) if e['kind'] == 'mend_claimed'][-1]
                    at = int(ours['hlc'].split('.')[0]) - 1
                    tasks.sync_import([{**ours, 'type': 'event', 'id': 'e' * 32, 'hlc': f'{at:013d}.0000',
                                        'device': 'device-b', 'recorded_at': at / 1000}])
        with patch.object(claimcheck, 'exchange', theirs):
            self.assertIsNotNone(self.dispatcher.dispatch())
            self.settle()
        said = self.recorded()['prompt']
        self.assertIn(f'  - {self.other} (', said)
        self.assertNotIn(self.task, said)

    def test_a_tasks_own_symptom_goes_first(self):
        symptom = {'kind': 'pass_over', 'id': 's1', 'task': self.task, 'title': 't', 'facts': 'x', 'reason': 'x',
                   'since': 1.0, 'workspace': 'default', 'project': 'shop', 'device': None}
        with patch.object(mending.symptoms, 'compute', return_value=[symptom]):
            lined = mending.due('default')
        self.assertEqual([entry['symptom']['kind'] for entry in lined], ['pass_over', waiting.KIND])
        self.assertEqual([row['task'] for row in lined[1]['symptom']['rows']], [self.other])


if __name__ == '__main__':
    unittest.main()
