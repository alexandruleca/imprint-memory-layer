"""Ready for pickup: the person hands a Task back to agents in one step (ADR 0266)."""

import io
import os
import time
from contextlib import redirect_stdout
from unittest.mock import patch

from imprint import cli_tasks, tasks
from imprint.dispatch import dispatched, guards
from imprint.tasks.actors import SYSTEM

from test_dispatch_guards import _from_another_device
from test_dispatch_loop import LoopCase
from test_needs_you import NeedsYouCase

ANVIL = tasks.agent('conversation:worker', name='anvil', client='codex')


class PickupTests(NeedsYouCase):
    def handed_to_the_person(self):
        """A Task as the Dispatcher leaves one to the person: assigned, blocked, with comments to them."""
        tasks.assign(self.task, add=['user'], actor=SYSTEM)
        tasks.block(self.task, 'Which tax table applies?', actor=ANVIL)
        tasks.comment(self.task, 'I stopped: which tax table?', to=['user'], actor=ANVIL)
        tasks.comment(self.task, 'Dispatched sessions failed twice', to=['user'], actor=SYSTEM)

    def test_it_clears_what_waits_for_the_person_and_makes_the_task_ready(self):
        self.handed_to_the_person()
        self.assertEqual({r['kind'] for r in self.rows()}, {'comment', 'assigned'})
        done = tasks.ready_for_pickup(self.task)
        state = done['task']
        self.assertEqual(done['read'], 2)
        self.assertEqual((state['status'], state['assignees'], state['blocked']), ('ready', [], None))
        self.assertEqual(self.rows(), [])
        self.assertEqual(tasks.user_inbox(mark=False), [])
        kinds = [(e['kind'], e['actor']) for e in tasks.history(self.task)][-3:]
        self.assertEqual(kinds, [('unblocked', 'user'), ('assigned', 'user'), ('moved', 'user')])
        self.assertIn(self.task, [t['id'] for t in tasks.listing(status='ready')])

    def test_a_task_in_review_stays_in_review_for_an_agent_to_review(self):
        dispatched.run(self.task)
        tasks.assign(self.task, add=['user'], actor=SYSTEM)
        state = tasks.ready_for_pickup(self.task)['task']
        self.assertEqual((state['status'], state['assignees']), ('review', []))

    def test_a_backlog_task_needs_criteria_and_moves_to_ready(self):
        loose = tasks.create('Loose', project='shop')['id']
        with self.assertRaisesRegex(ValueError, 'no acceptance criteria'):
            tasks.ready_for_pickup(loose)
        tasks.edit(loose, acceptance=['It is tight'])
        self.assertEqual(tasks.ready_for_pickup(loose)['task']['status'], 'ready')

    def test_a_stale_claim_is_released_and_a_live_one_refused(self):
        tasks.claim(self.task, actor=ANVIL)
        with self.assertRaisesRegex(ValueError, 'held by anvil'):
            tasks.ready_for_pickup(self.task)
        with patch('imprint.tasks.view._View.claim', lambda view, state: (False, bool(state.get('holder')))):  # Stale
            state = tasks.ready_for_pickup(self.task)['task']
        self.assertEqual((state['status'], state['holder']), ('ready', None))

    def test_ended_tasks_features_and_agents_are_refused(self):
        tasks.move(self.task, 'done')
        with self.assertRaisesRegex(ValueError, 'is Done'):
            tasks.ready_for_pickup(self.task)
        feature = tasks.create('Group', project='shop', kind='feature')['id']
        with self.assertRaisesRegex(ValueError, 'is a Feature'):
            tasks.ready_for_pickup(feature)
        other = tasks.create('Other', project='shop', acceptance=['ok'], status='ready')['id']
        with self.assertRaises(PermissionError):
            tasks.ready_for_pickup(other, actor=ANVIL)

    def test_it_is_the_persons_move_for_a_follow_up_of_a_follow_up(self):
        """Generation 2 waits until the person moves or edits it (ADRs 0227, 0259)."""
        from test_dispatch_generations import dispatched_on
        follow_up = tasks.create('Found while working', project='shop', acceptance=['ok'], status='ready',
                                 actor=dispatched_on(self.task))['id']
        made = tasks.create('Found by the follow-up', project='shop', acceptance=['ok'], status='ready',
                            actor=dispatched_on(follow_up))['id']
        self.assertIn(made, [r['task'] for r in self.rows('fed')])
        tasks.ready_for_pickup(made)
        self.assertNotIn(made, [r['task'] for r in self.rows('fed')])
        self.assertEqual(tasks.generation(made), 0)  # the person's own work now

    def test_the_dashboard_and_the_command_line_hand_it_back(self):
        self.handed_to_the_person()
        answer = self.api.post(f'/api/tasks/{self.task}/pickup').json()
        self.assertEqual((answer['task']['status'], answer['read']), ('ready', 2))
        again = self.api.post(f'/api/tasks/{self.task}/pickup').json()
        self.assertEqual((again['task']['status'], again['read']), ('ready', 0))  # again: nothing left to clear
        tasks.move(self.task, 'done')
        self.assertEqual(self.api.post(f'/api/tasks/{self.task}/pickup').status_code, 400)

        other = tasks.create('Other', project='shop', acceptance=['ok'], status='ready')['id']
        tasks.assign(other, add=['user'], actor=SYSTEM)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_tasks.main(['pickup', other]), 0)
        self.assertIn(f'{other} is ready for pickup.', out.getvalue())
        self.assertEqual(tasks.get(other)['assignees'], [])
        tasks.assign(other, add=['user'], actor=SYSTEM)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}), patch('sys.stderr', io.StringIO()) as err:
            code = cli_tasks.main(['pickup', other])
        self.assertNotEqual(code, 0)
        self.assertIn('refused inside a Dispatched session', err.getvalue())
        self.assertEqual(tasks.get(other)['assignees'], ['user'])


class CountsStartAgainTests(LoopCase):
    """What handed a Task to the person is settled once they hand it back (ADR 0266)."""

    def test_two_more_failures_hand_it_back_to_the_person(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)
            dispatched.run(self.task)
        self.assertIn('user', tasks.get(self.task)['assignees'])
        time.sleep(0.01)
        tasks.ready_for_pickup(self.task)
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            dispatched.run(self.task)  # one failure after the hand-back: the Task stays with the agents
            self.assertNotIn('user', tasks.get(self.task)['assignees'])
            dispatched.run(self.task)
        self.assertIn('user', tasks.get(self.task)['assignees'])
        self.assertTrue(any('failed on this Task 2 times' in c['text'] for c in tasks.user_inbox()))

    def test_unassigning_by_hand_starts_the_count_again_too(self):
        for n in range(2):
            _from_another_device(self.task, {'run': f'b-{n}', 'role': 'work', 'outcome': 'failed', 'started': True})
        guards.after_failure({'task': self.task, 'workspace': 'default'})
        self.assertIn('user', tasks.get(self.task)['assignees'])
        time.sleep(0.01)
        tasks.assign(self.task, remove=['user'])
        self.assertEqual(guards.run_ends(self.task, 'default'), {})
        _from_another_device(self.task, {'run': 'b-2', 'role': 'review', 'outcome': 'returned', 'started': True})
        self.assertEqual(list(guards.run_ends(self.task, 'default')), ['b-2'])

    def test_an_agent_or_imprint_unassigning_the_person_starts_nothing_again(self):
        for n in range(2):
            _from_another_device(self.task, {'run': f'b-{n}', 'role': 'work', 'outcome': 'failed', 'started': True})
        tasks.assign(self.task, add=['user'], actor=SYSTEM)
        tasks.assign(self.task, remove=['user'], actor=SYSTEM)
        self.assertEqual(len(guards.run_ends(self.task, 'default')), 2)
