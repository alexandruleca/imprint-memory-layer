"""What Needs you says of Mend, what Mend settled and the person's way to change it (ADR 0497 / T-t2tb5)."""

from __future__ import annotations

import os
import time
from unittest.mock import patch

from imprint import needs_you, tasks
from imprint.dispatch import mend_log, status, store, waiting
from imprint.tasks import settled, settlements
from imprint.tasks.actors import SYSTEM

from test_dispatch_waiting import AGENT, ELSEWHERE, HOUR, WaitingCase

WORKER = tasks.agent('conversation:worker', name='anvil', client='codex')
MENDING = {'why': 'ADR 12 settles it', 'run': 'run-1'}
DAY = 24 * HOUR


class SettledCase(WaitingCase):
    def ready(self, title='Add a login', **given):
        return self.task_of(title, status='ready', acceptance=['It works'], **given)

    def decided(self):
        """The newest decision, as the person's list shows it."""
        return settled.decisions('default')['entries'][0]

    def change(self, how, entry=None, **given):
        entry = entry or self.decided()
        return settled.change(entry['task'], entry['id'], how, workspace='default', **given)

    def work(self, task, status_=None):
        tasks.claim(task, actor=WORKER)
        tasks.checkpoint(task, 'worked', actor=WORKER)
        if status_:
            tasks.move(task, 'review', actor=WORKER)
        if status_ == 'done':
            tasks.move(task, 'done')
        return tasks.get(task)


class MarkTests(SettledCase):
    """Where Mend stands with each row of Needs you."""

    def marks(self, **given):
        rows = needs_you.task_rows('default')
        waiting.mark(rows, 'default', **given)
        return {row['kind']: row.get('mend') for row in rows}

    def counted(self):
        return needs_you.entries(needs_you.beyond(needs_you.rows('default')['rows'], []))

    def test_what_mend_looks_at_first_is_marked_and_does_not_count(self):
        self.ask()
        self.assertEqual(self.marks()['question'], {'state': 'looking', 'why': None})
        self.assertEqual(self.counted(), 0)
        self.assertEqual(len(needs_you.rows('default')['rows']), 1)  # the list still shows it

    def test_it_counts_after_a_day(self):
        self.ask()
        self.assertIsNone(self.marks(now=time.time() + DAY + 1)['question'])

    def test_it_counts_when_no_device_lets_mend_decide(self):
        self.ask()
        store.set_mend_decides('default', False)
        self.assertIsNone(self.marks()['question'])
        self.assertEqual(self.counted(), 1)

    def test_a_paired_device_that_decides_looks_at_it_too(self):
        self.ask()
        store.set_mend_decides('default', False)
        tasks.announce_dispatching(ELSEWHERE, 'bedrock', True, workspace='default', roles={'mend'}, decides=True)
        self.assertEqual(self.marks()['question']['state'], 'looking')
        tasks.announce_dispatching(ELSEWHERE, 'bedrock', True, workspace='default', roles={'work'}, decides=True)
        self.assertIsNone(self.marks()['question'])

    def test_the_switch_is_announced_to_paired_devices(self):
        for on in (True, False):
            status.set_mend_decides('default', on)
            self.assertEqual([d['decides'] for d in tasks.dispatching('default')], [on])

    def test_a_task_left_to_another_device_is_looked_at_only_there(self):
        self.ask()
        tasks.assign(self.task, add=['@another-device'])
        self.assertIsNone(self.marks()['question'])
        tasks.announce_dispatching(ELSEWHERE, 'another-device', True, workspace='default', roles={'mend'}, decides=True)
        self.assertEqual(self.marks()['question']['state'], 'looking')

    def test_what_mend_left_says_why_also_after_the_switch_is_off(self):
        self.ask()
        [symptom] = self.due()
        claims = waiting.reserve(symptom, duration=600)
        self.assertEqual(self.marks()['question']['state'], 'looking')  # a mending is under way
        waiting._finish(symptom['rows'], claims, 'default', 'mended', 'Only you know the budget.', left=True)
        expected = {'state': 'left', 'why': 'Only you know the budget.'}
        self.assertEqual(self.marks()['question'], expected)
        self.assertEqual(self.counted(), 1)
        store.set_mend_decides('default', False)
        self.assertEqual(self.marks()['question'], expected)

    def test_what_mend_looked_at_without_an_end_says_so(self):
        self.ask()
        self.take(self.due()[0], 'failed', 'ended without a diagnosis')
        self.assertEqual(self.marks()['question']['state'], 'looking')  # one more try
        self.take(self.due()[0], 'failed', 'ended without a diagnosis')
        self.assertIn('could not settle', self.marks()['question']['why'])

    def test_what_only_the_person_may_settle_says_so_at_once(self):
        self.ask(category='security')
        self.assertEqual(self.marks()['question'], {'state': 'yours', 'why': 'Only you answer a question about security.'})
        mine = self.task_of('Mine')
        tasks.assign(mine, add=['user'])
        self.assertEqual(self.marks()['assigned'], {'state': 'yours', 'why': 'You took this task yourself.'})

    def test_a_task_someone_works_on_carries_no_mark(self):
        task = self.ready()
        tasks.claim(task, actor=WORKER)
        tasks.comment(task, 'Which colour?', to=['user'], actor=WORKER)
        self.assertIsNone(self.marks()['comment'])


class ListTests(SettledCase):
    def test_every_decision_is_listed_with_its_reason_and_what_it_changed(self):
        self.ask()
        settlements.settle_question(self.task, 'Postgres', **MENDING)
        entry = self.decided()
        self.assertEqual((entry['task'], entry['decision'], entry['why'], entry['did'], entry['ways']),
                         (self.task, 'settle_question', 'ADR 12 settles it', '"Which store?" → Postgres', ['answer', 'take']))
        self.assertEqual(entry['question']['picked'], 1)
        other = self.ready(blockers=[self.task], actor=AGENT)
        settlements.correct_blockers(other, remove=[self.task], **MENDING)
        self.assertEqual(self.decided()['did'], f'Blockers: removed {self.task}')
        self.assertEqual(settled.decisions('default')['total'], 2)

    def test_what_mend_settled_is_not_in_needs_you(self):
        self.ask()
        settlements.settle_question(self.task, 'Postgres', **MENDING)
        self.assertEqual([row['kind'] for row in needs_you.rows('default')['rows']], [])

    def test_the_list_comes_a_page_at_a_time_newest_first(self):
        made = []
        for n in range(5):
            task = self.task_of(f'Task {n}')
            tasks.block(task, 'Waiting', actor=AGENT)
            settlements.clear_block(task, **MENDING)
            made.append(task)
        first = settled.decisions('default', limit=2)
        self.assertEqual(([e['task'] for e in first['entries']], first['next'], first['total']), (made[:2:-1], 2, 5))
        last = settled.decisions('default', offset=4, limit=2)
        self.assertEqual(([e['task'] for e in last['entries']], last['next']), (made[:1], None))

    def test_a_board_without_decisions_is_empty(self):
        self.assertEqual(settled.decisions('default')['entries'], [])


class ChangeTests(SettledCase):
    def test_another_answer_sends_begun_work_back(self):
        task = self.ready()
        self.ask(task)
        settlements.settle_question(task, 'SQLite', **MENDING)
        self.work(task)
        done = self.change('answer', option='Postgres')
        self.assertTrue(done['reopened'])
        self.assertEqual(tasks.get(task)['status'], 'ready')
        self.assertEqual(self.decided()['changed']['how'], 'answer')
        with self.assertRaises(ValueError):
            self.change('answer', option='SQLite')

    def test_another_answer_after_the_work_is_done_makes_a_task(self):
        task = self.ready()
        self.ask(task)
        settlements.settle_question(task, 'SQLite', **MENDING)
        self.work(task, 'done')
        self.assertEqual(self.decided()['ways'], ['answer'])
        made = tasks.get(self.change('answer', text='MySQL')['follow_up'])
        self.assertEqual((made['status'], made['blockers']), ('ready', [task]))
        self.assertIn('MySQL', made['description'])

    def test_the_same_answer_keeps_the_decision(self):
        self.ask()
        settlements.settle_question(self.task, 'SQLite', **MENDING)
        self.change('answer', option='SQLite')
        self.assertEqual(self.decided()['changed']['how'], 'kept')

    def test_a_handed_back_task_is_taken_and_its_session_ends(self):
        task = self.ready()
        tasks.assign(task, add=['user'], actor=AGENT)
        settlements.hand_back(task, '1. Go on', **MENDING)
        self.assertEqual(self.decided()['ways'], ['take'])
        tasks.claim(task, actor=WORKER)
        self.change('take')
        state = tasks.get(task)
        self.assertEqual((state['holder'], state['status'], state['assignees']), (None, 'ready', ['user']))
        with self.assertRaises(PermissionError):  # it stays theirs
            settlements.start_work(task, '1. Go on', **MENDING)

    def test_finished_work_mend_sent_on_waits_for_review_again(self):
        task = self.ready()
        self.work(task, 'review')
        settlements.start_work(task, '1. Go on', **MENDING)
        self.change('take')
        self.assertEqual(tasks.get(task)['status'], 'review')

    def test_begun_work_mend_sent_on_is_not_moved_back_to_review(self):
        task = self.ready()
        self.work(task, 'review')
        settlements.start_work(task, '1. Go on', **MENDING)
        tasks.claim(task, actor=WORKER)
        self.change('take')
        self.assertEqual(tasks.get(task)['status'], 'ready')

    def test_a_corrected_text_goes_back_with_what_was_appended(self):
        task = self.ready(description='Old')
        tasks.append(task, 'First note')
        settlements.correct_task(task, description='New', acceptance=['Better'], **MENDING)
        tasks.append(task, 'Later note')
        self.change('undo')
        state = tasks.get(task)
        self.assertEqual(state['acceptance'], ['It works'])
        self.assertEqual(state['description'].split(), 'Old First note Later note'.split())
        with self.assertRaises(PermissionError):  # Mend leaves it alone from here on
            settlements.correct_task(task, description='New again', **MENDING)

    def test_a_text_someone_changed_since_stands(self):
        task = self.ready(description='Old')
        settlements.correct_task(task, description='New', **MENDING)
        tasks.edit(task, description='Newer', actor=AGENT)
        entry = self.decided()
        self.assertEqual(entry['ways'], ['take'])
        self.assertIn('changed since', entry['kept'])
        with self.assertRaises(ValueError):
            self.change('undo')
        self.assertEqual(tasks.get(task)['description'], 'Newer')

    def test_blockers_go_back_and_the_persons_stay(self):
        one, two, task = self.ready('One'), self.ready('Two'), self.ready('Three')
        tasks.link(task, add_blockers=[one], actor=AGENT)
        settlements.correct_blockers(task, add=[two], remove=[one], **MENDING)
        mine = self.ready('Mine')
        tasks.link(task, add_blockers=[mine])
        self.change('undo')
        self.assertEqual(sorted(tasks.get(task)['blockers']), sorted([one, mine]))
        with self.assertRaises(PermissionError):
            settlements.correct_blockers(task, remove=[one], **MENDING)

    def test_a_blocked_mark_goes_back(self):
        tasks.block(self.task, 'The vendor answers', actor=AGENT)
        settlements.clear_block(self.task, **MENDING)
        self.change('undo')
        self.assertEqual(tasks.get(self.task)['blocked']['reason'], 'The vendor answers')

    def test_settled_comments_come_back_to_the_person_and_stay(self):
        tasks.comment(self.task, 'The build needs a newer compiler', to=['user'], actor=AGENT)
        [unread] = tasks.user_inbox(mark=False, workspace='default')
        settlements.settle_comments(self.task, [unread['id']], **MENDING)
        self.assertEqual(tasks.user_inbox(mark=False, workspace='default'), [])
        self.change('undo')
        [back] = tasks.user_inbox(mark=False, workspace='default')
        self.assertIn('forge (codex) wrote: The build needs a newer compiler', back['text'])
        rows = needs_you.task_rows('default')
        waiting.mark(rows, 'default')
        self.assertEqual(rows[0]['mend'], {'state': 'yours', 'why': 'You took this back from Mend.'})

    def test_done_work_gets_a_task_in_the_persons_words(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        settlements.clear_block(self.task, **MENDING)
        tasks.move(self.task, 'done')
        self.assertEqual(self.decided()['ways'], ['follow_up'])
        with self.assertRaises(ValueError):
            self.change('follow_up')
        made = tasks.get(self.change('follow_up', text='Wait for the vendor')['follow_up'])
        self.assertIn('Wait for the vendor', made['description'])
        self.assertEqual(self.decided()['changed']['follow_up'], made['id'])

    def test_a_cancelled_task_has_nothing_to_change(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        settlements.clear_block(self.task, **MENDING)
        tasks.move(self.task, 'cancelled')
        self.assertEqual(self.decided()['ways'], [])
        with self.assertRaises(ValueError):
            self.change('undo')

    def test_only_the_person_changes_a_decision_and_once(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        settlements.clear_block(self.task, **MENDING)
        for actor in (AGENT, SYSTEM):
            with self.subTest(actor['kind']), self.assertRaises(PermissionError):
                self.change('undo', actor=actor)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}), self.assertRaises(PermissionError):
            self.change('undo')
        entry = self.decided()
        self.change('undo', entry)
        with self.assertRaises(ValueError):
            self.change('undo', entry)

    def test_an_unknown_decision_or_way_is_refused(self):
        with self.assertRaises(LookupError):
            settled.change(self.task, '0' * 32, 'undo', workspace='default')
        with self.assertRaises(ValueError):
            settled.change(self.task, '0' * 32, 'erase', workspace='default')


class DigestTests(SettledCase):
    def test_the_days_digest_lists_the_decisions_before_everything_else(self):
        from imprint.dispatch import mending
        symptom = {'kind': 'waiting', 'id': 'w', 'task': self.task, 'project': 'shop'}
        mending.add_log(workspace='default', symptom=symptom, run_id='r', outcome='performed',
                        diagnosis=f'Performed clear_block on {self.task}: The vendor answered', detail='clear_block: done')
        for n in range(mend_log.DIGEST_LINES + 2):
            mending.add_log(workspace='default', symptom=symptom, diagnosis=f'Diagnosis {n}', run_id=f'm{n}', outcome='mended')
        [row] = mend_log.digests('default', now=time.time() + DAY)
        [made] = row['digest']['decisions']
        self.assertEqual((made['task'], made['decision'], made['why']), (self.task, 'clear_block', 'The vendor answered'))
        self.assertEqual(len(row['digest']['entries']), mend_log.DIGEST_LINES)
        self.assertNotIn('clear_block', [entry['decision'] for entry in row['digest']['entries']])
        self.assertEqual(row['digest']['more'], 2)
