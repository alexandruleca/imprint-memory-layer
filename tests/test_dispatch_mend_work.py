"""Mend sends a Task that needs work to a Work session (ADR 0496 / T-26g3w)."""

import json
import os
import time
import unittest
from unittest.mock import patch

from imprint import tasks, tasks_tool
from imprint.dispatch import decisions, guards, mend_work, store, waiting
from imprint.tasks import settlements
from imprint.tasks.actors import SYSTEM

from test_dispatch_loop import LoopCase

AGENT = tasks.agent('conversation:asker', name='forge', client='codex')
DO = '1. Write done.txt\n2. Run the checks'
WHY = 'The last session stopped before it wrote the file'


class WorkCase(LoopCase):
    """Mend and "Decides for you" on, Work off, and one finished mending of this device's."""

    def setUp(self):
        super().setUp()
        waiting.reset()
        self.addCleanup(waiting.reset)
        store.set_roles('default', {'mend'})
        store.set_mend_decides('default', True)
        self.mending('mend-1')

    def mending(self, run, **fields):
        store.add({'id': run, 'workspace': 'default', 'task': self.task, 'title': 'pass_over', 'project': 'shop',
                   'client': 'claude-code', 'role': 'mend', 'started_at': time.time(), 'pid': os.getpid(),
                   'refs': json.dumps({'symptom': {'kind': 'pass_over', 'id': run, 'task': self.task,
                                                   'workspace': 'default', 'project': 'shop'}})})
        if fields.pop('ended', True):
            store.update(run, ended_at=time.time(), outcome='mended')

    def decide(self, instructions=DO, task=None, **given):
        """``start_work`` as a running mending asks for it."""
        run = f'mend-{time.time_ns()}'
        self.mending(run, ended=False)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': run}):
            result = decisions.request('start_work', task=task or self.task, reason=WHY, instructions=instructions, **given)
        store.update(run, ended_at=time.time(), outcome='mended')
        return result

    def order(self, run='mend-1', **given):
        return settlements.start_work(self.task, DO, why=WHY, run=run, **given)

    def give(self, actor=SYSTEM):
        """The person has the Task, as after two failed sessions."""
        tasks.assign(self.task, add=['user'], actor=actor)
        tasks.comment(self.task, 'Dispatched sessions failed on this Task 2 times', to=['user'], actor=SYSTEM)

    def work(self, mode='review'):
        """One pass that may start Work, and its session to the end."""
        with patch.dict(os.environ, {'FAKE_MODE': mode}), patch.object(self.dispatcher, 'mend', return_value=None):
            run = self.dispatcher.dispatch()
            self.settle()
        return store.get(run['id']) if run else None

    def state(self):
        return tasks.get(self.task)

    def assertRefused(self, result, words):
        self.assertFalse(result['performed'], result)
        self.assertIn(words, result['reason'])


class SentToWorkTests(WorkCase):
    def test_what_waits_for_the_person_goes_from_mend_to_review_while_work_is_off(self):
        self.give()
        waiting.look('default')
        asked = [{'decision': 'start_work', 'task': self.task, 'reason': WHY, 'instructions': DO}]
        with patch.object(waiting, '_minutes', return_value=1), patch.dict(waiting._found), \
                patch.dict(os.environ, {'FAKE_MEND_DECIDE': json.dumps(asked)}):
            at, rows = waiting._found['default']
            waiting._found['default'] = (at, [{**row, 'since': row['since'] - 120} for row in rows])
            mended = self.dispatcher.dispatch()
            self.settle()
        self.assertEqual((mended['role'], store.get(mended['id'])['outcome']), ('mend', 'mended'))
        self.assertEqual((self.state()['status'], self.state()['assignees']), ('ready', []))
        run = self.work()
        self.assertEqual((run['role'], run['task'], run['outcome']), ('work', self.task, 'review'), run)
        self.assertEqual(self.state()['status'], 'review')
        prompt = self.recorded()['prompt']
        self.assertIn('Mend looked into this Task and sent it to you', prompt)
        self.assertIn(DO, prompt)
        self.assertIn(WHY, prompt)
        self.assertEqual(store.roles('default'), {'mend'})

    def test_work_that_is_on_takes_it_with_the_findings_too(self):
        store.set_roles('default', {'work'})
        self.order(run='a-mending-elsewhere')
        self.assertEqual(self.work()['outcome'], 'review')
        self.assertIn(DO, self.recorded()['prompt'])
        self.assertEqual(settlements.work_order(tasks.history(self.task)).sessions, 1)

    def test_no_other_task_is_taken_while_work_is_off(self):
        self.assertIsNone(self.work())
        self.order()
        other = tasks.create('Another', project='shop', status='ready', acceptance=['ok'], priority='P0')['id']
        self.assertEqual(self.work()['task'], self.task)
        self.assertIsNone(self.work())
        self.assertEqual(tasks.get(other)['status'], 'ready')

    def test_an_order_of_another_devices_mending_waits_for_that_device(self):
        self.order(run='a-mending-elsewhere')
        self.assertIsNone(self.work())

    def test_a_task_without_an_order_has_no_findings_in_its_prompt(self):
        store.set_roles('default', {'work'})
        self.work()
        self.assertNotIn('Mend looked into', self.recorded()['prompt'])


class LimitTests(WorkCase):
    def test_after_two_sessions_the_task_waits_for_the_person(self):
        self.order()
        for expected in (1, 2):
            with patch.object(guards, 'after_failure'):  # its own count hands over at two failures as well
                self.assertEqual(self.work('stop')['outcome'], 'failed')
            self.assertEqual(settlements.work_order(tasks.history(self.task)).sessions, expected)
        self.assertIsNone(self.work())
        self.assertIn('user', self.state()['assignees'])
        said = self.state()['comments'][-1]
        self.assertIn('Mend sent this Task to a Work session 2 times', said['text'])
        self.assertIn('user', said['to'])
        self.assertIsNone(self.work())  # said once
        self.assertEqual(self.state()['comments'][-1]['id'], said['id'])
        self.assertRefused(self.decide(), '2 Work sessions already')

    def test_work_that_is_on_starts_no_third_session_either(self):
        self.order()
        for run in ('one', 'two'):
            settlements.work_started(self.task, 'x', run=run)
        store.set_roles('default', {'work', 'mend'})
        self.assertIsNone(self.work())
        self.assertIn('user', self.state()['assignees'])

    def test_a_review_that_sends_it_back_leaves_one_more_session(self):
        self.order()
        self.work()
        tasks.move(self.task, 'ready', actor=SYSTEM)
        self.assertEqual(self.work()['outcome'], 'review')
        self.assertEqual(self.state()['status'], 'review')
        tasks.move(self.task, 'ready', actor=SYSTEM)
        self.assertIsNone(self.work())
        self.assertIn('user', self.state()['assignees'])

    def test_every_limit_of_work_holds(self):
        self.order()
        with self.subTest('daily limit'), patch.object(guards, 'held', return_value='the daily limit is reached'):
            self.assertIsNone(self.work())
        with self.subTest('concurrency'), patch.object(guards, 'limit', side_effect=lambda key: 0):
            self.assertIsNone(self.work())
        with self.subTest('autonomy'):
            tasks.set_autonomy('stale')
            self.assertIsNone(self.work())
            tasks.set_autonomy('ready')
        with self.subTest('a Blocker'):
            blocker = tasks.create('First', project='shop')['id']
            tasks.link(self.task, add_blockers=[blocker], actor=AGENT)
            self.assertIsNone(self.work())
            tasks.link(self.task, remove_blockers=[blocker], actor=AGENT)
        with self.subTest('another device'):
            tasks.assign(self.task, add=['@another-device'], actor=AGENT)
            self.assertIsNone(self.work())
            tasks.assign(self.task, remove=['@another-device'], actor=AGENT)
        self.assertIsNotNone(self.work())

    def test_failures_in_a_row_stop_it_and_the_person_hears_once(self):
        self.order()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '1'}):
            self.assertEqual(self.work('stop')['outcome'], 'failed')
            self.assertIsNone(self.work())
            told = [c for c in self.state()['comments'] if 'Mend starts no more Work sessions' in c['text']]
            self.assertEqual(len(told), 1)
            self.assertIn('user', told[0]['to'])
            store.set_roles('default', set())
            store.set_roles('default', {'mend'})
            self.assertIsNotNone(self.work())

    def test_it_needs_mend_and_its_decisions_to_stay_on(self):
        self.order()
        store.set_mend_decides('default', False)
        self.assertIsNone(self.work())
        self.assertIn('no longer', self.dispatcher._called_off('default', 'work', ordered=self.task))
        store.set_mend_decides('default', True)
        self.assertIsNone(self.dispatcher._called_off('default', 'work', ordered=self.task))
        self.assertIn('switched off', self.dispatcher._called_off('default', 'work'))


class OrderEndsTests(WorkCase):
    def ordered(self):
        return settlements.work_order(tasks.history(self.task))

    def test_the_persons_own_change_ends_it(self):
        for name, change in {'a move': lambda: tasks.move(self.task, 'backlog'),
                             'an assignment': lambda: tasks.assign(self.task, add=['claude-code']),
                             'a block': lambda: tasks.block(self.task, 'Hold this')}.items():
            self.task = tasks.create(name, project='shop', status='ready', acceptance=['ok'])['id']
            with self.subTest(name):
                self.order()
                self.assertIsNotNone(self.ordered())
                change()
                self.assertIsNone(self.ordered())
                self.assertIsNone(self.work())

    def test_finished_work_ends_it(self):
        self.order()
        tasks.move(self.task, 'done', actor=SYSTEM)
        tasks.move(self.task, 'ready', actor=SYSTEM)
        self.assertIsNone(self.ordered())

    def test_handing_the_task_back_replaces_it(self):
        self.order()
        self.give()
        settlements.hand_back(self.task, '1. Review it', why=WHY, run='mend-1')
        self.assertIsNone(self.ordered())

    def test_a_paired_devices_claim_to_be_mend_is_no_order(self):
        event = {'id': 'x', 'kind': settlements.DECIDED, 'actor': 'agent', 'session': 's',
                 'data': {'decision': 'start_work', 'instructions': DO, 'why': WHY, 'run': 'mend-1', 'by': 'mend'}}
        self.assertIsNone(settlements.work_order([event]))


class DecisionTests(WorkCase):
    def test_it_takes_the_person_off_and_says_so(self):
        self.give()
        self.assertTrue(self.decide()['performed'])
        state = self.state()
        self.assertEqual((state['status'], state['assignees']), ('ready', []))
        self.assertIn('Mend sent this Task to a Work session', state['comments'][-1]['text'])
        self.assertFalse(tasks.user_inbox(mark=False))

    def test_work_in_review_goes_back_to_ready_and_a_stale_claim_ends(self):
        tasks.move(self.task, 'review', actor=SYSTEM)
        self.assertTrue(self.decide()['performed'])
        self.assertEqual(self.state()['status'], 'ready')

    def test_what_no_session_would_take_is_refused_with_the_reason(self):
        self.assertRefused(self.decide(instructions='Just do it'), 'numbered steps')
        tasks.set_autonomy('stale')
        self.assertRefused(self.decide(), 'autonomy')
        tasks.set_autonomy('ready')
        feature = tasks.create('A Feature', project='shop', kind='feature')['id']
        tasks.link(self.task, feature=feature)
        self.assertRefused(self.decide(), 'has not let the Dispatcher work')
        tasks.link(self.task, feature='')
        blocker = tasks.create('First', project='shop')['id']
        tasks.link(self.task, add_blockers=[blocker])
        self.assertRefused(self.decide(), f'waits for {blocker}')
        tasks.link(self.task, remove_blockers=[blocker])
        tasks.block(self.task, 'Waiting for the mirror', actor=AGENT)
        self.assertRefused(self.decide(), 'clear_block first')
        tasks.unblock(self.task)
        with patch.object(tasks, 'generations', return_value={self.task: 2}):
            self.assertRefused(self.decide(), 'release_follow_up')
        tasks.move(self.task, 'backlog')
        self.assertRefused(self.decide(), 'Backlog')
        elsewhere = tasks.create('Elsewhere', project='no-folder', status='ready', acceptance=['ok'])['id']
        self.assertRefused(self.decide(task=elsewhere), 'no-folder')
        self.assertIsNone(settlements.work_order(tasks.history(self.task)))

    def test_what_the_person_took_stays_theirs(self):
        tasks.assign(self.task, add=['user'])
        self.assertRefused(self.decide(), 'to themselves')


class NeverDoneTests(WorkCase):
    """Neither the mending nor the session it sends moves a Task to Done."""

    def test_a_mending_moves_no_task(self):
        tasks.move(self.task, 'review', actor=SYSTEM)
        self.mending('running', ended=False)
        me = tasks.agent('conversation:mending', name='smith', client='claude-code')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'running'}):
            for action, given in (('move', {'status': 'Done'}), ('move', {'status': 'Ready'}), ('cancel', {})):
                with self.subTest(action), self.assertRaisesRegex(PermissionError, 'A mending moves no Task'):
                    tasks_tool.change(action, self.task, actor=me, **given)
        self.assertEqual(self.state()['status'], 'review')

    def test_the_session_it_sends_is_a_worker_whose_task_another_session_finishes(self):
        self.order()
        run = self.work()
        worker = tasks.agent(self.state()['worked_by'], client='claude-code')
        with self.assertRaisesRegex(PermissionError, 'does not mark it Done'):
            tasks.move(self.task, 'done', actor=worker)
        self.assertEqual((run['role'], self.state()['status']), ('work', 'review'))


if __name__ == '__main__':
    unittest.main()
