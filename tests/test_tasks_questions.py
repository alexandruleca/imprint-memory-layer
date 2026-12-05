"""Questions to the person (ADR 0256): a Blocked mark with options, a
recommendation and a category; the person's answer; the recommendation
assumed once a decision's wait is over; and answers that come later."""
import time
from unittest.mock import patch

from imprint import tasks
from imprint.tasks import questions
from imprint.tasks.actors import SYSTEM
from tests.test_tasks import TasksTestCase

WORKER = tasks.agent('session-w', name='worker', client='claude-code')
OPTIONS = ['Keep the old format', 'Migrate on read']


class QuestionsTestCase(TasksTestCase):
    def ready(self, **fields):
        made = tasks.create('Change the export format', project='p', status='ready',
                            acceptance=['Exports open in the new reader'], workspace='default', **fields)
        tasks.claim(made['id'], actor=WORKER, workspace='default')
        return made['id']

    def ask(self, task, category='decision', recommendation='Migrate on read', options=OPTIONS):
        return tasks.block(task, 'Which format should old exports keep?', options=options,
                           recommendation=recommendation, category=category, actor=WORKER, workspace='default')


class AskingTests(QuestionsTestCase):
    def test_a_question_is_a_blocked_mark_with_options_a_recommendation_and_a_category(self):
        task = self.ready()
        state = self.ask(task)
        self.assertEqual(state['blocked']['reason'], 'Which format should old exports keep?')
        [asked] = state['questions']
        self.assertEqual(state['blocked']['question'], asked['id'])
        self.assertEqual((asked['options'], asked['recommendation'], asked['category'], asked['answer']),
                         (OPTIONS, 1, 'decision', None))
        self.assertEqual(asked['by']['name'], 'worker')
        self.assertEqual(tasks.pending_question(state)['id'], asked['id'])

    def test_the_recommendation_may_be_named_by_its_number(self):
        state = self.ask(self.ready(), recommendation='1')
        self.assertEqual(state['questions'][0]['recommendation'], 0)

    def test_a_question_is_refused_without_two_to_four_distinct_options_a_valid_recommendation_or_category(self):
        task = self.ready()
        for options, recommendation, category, message in (
                (['Only one'], 'Only one', 'decision', '2 to 4 options'),
                (['a', 'b', 'c', 'd', 'e'], 'a', 'decision', '2 to 4 options'),
                (['Same', 'same'], 'Same', 'decision', 'must differ'),
                (OPTIONS, 'Something else', 'decision', 'recommendation must be one of the options'),
                (OPTIONS, '3', 'decision', 'recommendation must be one of the options'),
                (OPTIONS, OPTIONS[0], 'urgent', 'category must be one of'),
                (OPTIONS, OPTIONS[0], '', 'category must be one of')):
            with self.subTest(options=options, recommendation=recommendation, category=category):
                with self.assertRaisesRegex(ValueError, message):
                    tasks.block(task, 'Which?', options=options, recommendation=recommendation, category=category,
                                actor=WORKER, workspace='default')
        self.assertIsNone(tasks.get(task, workspace='default')['blocked'])

    def test_a_plain_block_stays_as_it_was(self):
        state = tasks.block(self.ready(), 'Waiting for the API key', actor=WORKER, workspace='default')
        self.assertNotIn('question', state['blocked'])
        self.assertFalse(state.get('questions'))

    def test_a_blocked_question_keeps_its_task_from_being_taken(self):
        task = self.ready()
        self.ask(task)
        tasks.release(task, actor=WORKER, workspace='default')
        self.assertEqual(tasks.takeable(workspace='default', check_base=False), [])


class PersonOnlyTests(QuestionsTestCase):
    """What waits for the person stays theirs to clear (ADR 0343)."""
    OTHER = tasks.agent('session-o', name='other', client='codex')

    def test_an_agent_cannot_clear_a_question_that_waits_for_the_person(self):
        for category in ('security', 'data-loss', 'spending', 'access'):
            with self.subTest(category):
                task = self.ready()
                asked = self.ask(task, category=category)['questions'][0]
                for agent in (WORKER, self.OTHER):
                    for change in (lambda: tasks.unblock(task, actor=agent, workspace='default'),
                                   lambda: tasks.block(task, 'Not needed after all', actor=agent,
                                                       workspace='default'),
                                   lambda: self.ask(task, category='decision')):
                        with self.assertRaisesRegex(PermissionError, f"person's answer to a {category} Question"):
                            change()
                state = tasks.get(task, workspace='default')
                self.assertEqual(state['blocked']['question'], asked['id'])
                self.assertEqual(tasks.pending_question(state)['id'], asked['id'])
                tasks.release(task, actor=WORKER, workspace='default')
                self.assertNotIn(task, [t['id'] for t in tasks.takeable(workspace='default', check_base=False)])
                tasks.unblock(task, workspace='default')  # the person
                self.assertIsNone(tasks.get(task, workspace='default')['blocked'])

    def test_an_agent_still_settles_a_decision_and_lifts_a_plain_block(self):
        task = self.ready()
        self.ask(task)
        self.assertIsNone(tasks.unblock(task, actor=WORKER, workspace='default')['blocked'])
        tasks.block(task, 'Waiting for CI', actor=WORKER, workspace='default')
        self.assertIsNone(tasks.unblock(task, actor=WORKER, workspace='default')['blocked'])

    def test_an_answered_question_no_longer_holds_the_mark(self):
        task = self.ready()
        self.ask(task, category='security')
        tasks.answer(task, option=1, workspace='default')
        tasks.block(task, 'Waiting for CI', actor=WORKER, workspace='default')
        self.assertIsNone(tasks.unblock(task, actor=WORKER, workspace='default')['blocked'])

    def test_only_the_person_takes_user_off_a_task(self):
        task = tasks.create('Rotate the deploy key', project='p', status='ready', assignees=['user'],
                            acceptance=['The old key is revoked'], workspace='default')['id']
        with self.assertRaisesRegex(PermissionError, 'Only the person takes user off a Task'):
            tasks.assign(task, remove=['user'], actor=WORKER, workspace='default')
        with self.assertRaisesRegex(PermissionError, 'Only the person'):
            tasks.assign(task, add=['codex'], remove=['user'], actor=WORKER, workspace='default')
        self.assertEqual(tasks.get(task, workspace='default')['assignees'], ['user'])
        self.assertEqual(tasks.assign(task, add=['codex'], actor=WORKER, workspace='default')['assignees'],
                         ['user', 'codex'])
        self.assertEqual(tasks.assign(task, remove=['user'], workspace='default')['assignees'], ['codex'])


class AnsweringTests(QuestionsTestCase):
    def test_the_persons_answer_unblocks_the_task_and_reaches_its_next_holder_as_their_comment(self):
        task = self.ready()
        self.ask(task)
        tasks.release(task, actor=WORKER, workspace='default')
        done = tasks.answer(task, option=1, workspace='default')
        state = done['task']
        self.assertIsNone(state['blocked'])
        self.assertEqual(state['questions'][0]['answer']['text'], 'Keep the old format')
        self.assertEqual(state['questions'][0]['answer']['option'], 0)
        self.assertFalse(state['questions'][0]['answer']['assumed'])
        self.assertFalse(done['reopened'])
        self.assertIsNone(done['follow_up'])
        comment = [e for e in tasks.history(task, workspace='default') if e['kind'] == 'comment'][-1]
        self.assertEqual(comment['actor'], 'user')
        self.assertIn('Keep the old format', comment['data']['text'])
        self.assertEqual(comment['data']['to'], ['holder'])
        # The next holder hears it in its inbox.
        nxt = tasks.agent('session-n', name='next', client='codex')
        tasks.claim(task, actor=nxt, workspace='default')
        self.assertIn('Keep the old format', tasks.inbox('session-n', workspace='default')[-1]['text'])

    def test_the_person_may_answer_in_their_own_words_and_an_option_named_in_words_counts_as_it(self):
        task = self.ready()
        self.ask(task)
        own = tasks.answer(task, 'Neither: drop old exports', workspace='default')['task']
        self.assertEqual(own['questions'][0]['answer'], {**own['questions'][0]['answer'], 'option': None,
                                                         'text': 'Neither: drop old exports'})
        other = self.ready()
        self.ask(other)
        named = tasks.answer(other, 'migrate on read', workspace='default')['task']
        self.assertEqual((named['questions'][0]['answer']['option'], named['questions'][0]['answer']['text']),
                         (1, 'Migrate on read'))

    def test_only_the_person_answers_and_only_once(self):
        task = self.ready()
        self.ask(task)
        with self.assertRaisesRegex(PermissionError, 'Only the person'):
            tasks.answer(task, option=1, actor=WORKER, workspace='default')
        with self.assertRaisesRegex(ValueError, "one of the Question's options"):
            tasks.answer(task, option=3, workspace='default')
        with self.assertRaisesRegex(ValueError, 'own words'):
            tasks.answer(task, '  ', workspace='default')
        tasks.answer(task, option=2, workspace='default')
        with self.assertRaisesRegex(ValueError, 'no Question waiting'):
            tasks.answer(task, option=1, workspace='default')

    def test_a_task_without_a_question_has_nothing_to_answer(self):
        task = self.ready()
        tasks.block(task, 'Waiting', actor=WORKER, workspace='default')
        with self.assertRaisesRegex(ValueError, 'no Question'):
            tasks.answer(task, 'yes', workspace='default')


class WaitTests(QuestionsTestCase):
    def asked_long_ago(self, category, hours=13):
        task = self.ready()
        with patch.object(time, 'time', return_value=time.time() - hours * 3600):
            self.ask(task, category=category)
        tasks.release(task, actor=WORKER, workspace='default')
        return task

    def test_a_decision_is_assumed_as_recommended_once_its_wait_is_over(self):
        task = self.asked_long_ago('decision')
        self.assertEqual(tasks.assume_due('default', hours=12), [task])
        state = tasks.get(task, workspace='default')
        self.assertIsNone(state['blocked'])
        answer = state['questions'][0]['answer']
        self.assertEqual((answer['text'], answer['option'], answer['assumed'], answer['by']['kind']),
                         ('Migrate on read', 1, True, 'system'))
        self.assertEqual(tasks.assumption(state)['id'], state['questions'][0]['id'])
        comment = [e for e in tasks.history(task, workspace='default') if e['kind'] == 'comment'][-1]
        self.assertEqual(comment['actor'], 'system')
        self.assertIn('assumes its recommendation: Migrate on read', comment['data']['text'])
        # The Dispatcher can offer it again, and nothing is assumed twice.
        self.assertEqual([s['id'] for s in tasks.takeable(workspace='default', check_base=False)], [task])
        self.assertEqual(tasks.assume_due('default', hours=12), [])

    def test_a_decision_within_its_wait_is_not_assumed(self):
        task = self.asked_long_ago('decision', hours=11)
        self.assertEqual(tasks.assume_due('default', hours=12), [])
        self.assertIsNotNone(tasks.get(task, workspace='default')['blocked'])

    def test_no_other_category_ever_times_out(self):
        for category in ('security', 'data-loss', 'spending', 'access'):
            with self.subTest(category=category):
                task = self.asked_long_ago(category, hours=10_000)
                self.assertEqual(tasks.assume_due('default', hours=12), [])
                self.assertIsNotNone(tasks.get(task, workspace='default')['blocked'])

    def test_the_fold_refuses_an_assumption_of_another_category_whatever_a_device_sends(self):
        task = self.asked_long_ago('security')
        state = tasks.get(task, workspace='default')
        with tasks.store._writing('default') as conn:
            uid = tasks.store._uid(conn, task)
            tasks.store._append(conn, uid, 'answered', {'question': state['questions'][0]['id'], 'answer': 'x',
                                                        'option': 0, 'assumed': True}, tasks.actors._actor(tasks.actors.SYSTEM))
            tasks.store._project(conn, uid)
        state = tasks.get(task, workspace='default')
        self.assertIsNotNone(state['blocked'])
        self.assertIsNone(state['questions'][0]['answer'])

    def test_a_wait_of_zero_never_assumes(self):
        self.asked_long_ago('decision', hours=10_000)
        self.assertEqual(tasks.assume_due('default', hours=0), [])

    def test_the_wait_is_a_setting_of_twelve_hours_by_default(self):
        from imprint.config_schema import resolve
        self.assertEqual(resolve('dispatch.decision_wait_hours')[0], 12)
        with patch.dict('os.environ', {'IMPRINT_DISPATCH_DECISION_WAIT_HOURS': '2'}):
            self.assertEqual(questions.wait_hours(), 2)


class LateAnswerTests(QuestionsTestCase):
    def assumed_and_taken(self):
        task = self.ready()
        with patch.object(time, 'time', return_value=time.time() - 13 * 3600):
            self.ask(task)
        tasks.release(task, actor=WORKER, workspace='default')
        tasks.assume_due('default', hours=12)
        nxt = tasks.agent('session-n', name='next', client='codex')
        tasks.claim(task, actor=nxt, workspace='default')
        return task, nxt

    def test_a_differing_answer_sends_open_work_back_to_ready(self):
        task, nxt = self.assumed_and_taken()
        tasks.move(task, 'review', actor=nxt, workspace='default')
        done = tasks.answer(task, option=1, workspace='default')
        self.assertTrue(done['reopened'])
        self.assertEqual(done['task']['status'], 'ready')
        asked = done['task']['questions'][0]
        self.assertEqual((asked['answer']['text'], asked['assumption']['text']), ('Keep the old format', 'Migrate on read'))
        comment = [e for e in tasks.history(task, workspace='default') if e['kind'] == 'comment'][-1]
        self.assertIn('Imprint had assumed "Migrate on read"', comment['data']['text'])

    def test_a_differing_answer_while_in_progress_ends_the_claim_so_the_holder_cannot_submit(self):
        # Race: person answers after a session claimed the assumption but before
        # that holder moves to Review. A Ready move alone would keep the claim
        # (state._moved), letting the old run submit on the superseded assumption.
        task, nxt = self.assumed_and_taken()
        self.assertEqual(tasks.get(task, workspace='default')['status'], 'in_progress')
        done = tasks.answer(task, option=1, workspace='default')
        self.assertTrue(done['reopened'])
        self.assertEqual(done['task']['status'], 'ready')
        self.assertIsNone(done['task']['holder'])
        self.assertEqual([e['kind'] for e in tasks.history(task, workspace='default')][-2:],
                         ['released', 'moved'])
        with self.assertRaisesRegex(PermissionError, 'do not hold'):
            tasks.checkpoint(task, 'Finishing on the assumption', actor=nxt, workspace='default')
        # Free for re-offer: a new session can claim and apply the person's answer.
        other = tasks.agent('session-o', name='other', client='claude-code')
        claimed = tasks.claim(task, actor=other, workspace='default')
        self.assertEqual(claimed['task']['status'], 'in_progress')
        self.assertEqual(claimed['task']['holder']['session'], 'session-o')

    def test_a_differing_answer_ends_the_claim_on_a_task_the_person_moved_while_it_was_held(self):
        # The person moves the held Task to Ready or Backlog (state._moved keeps the
        # holder), then answers differently: the old run must not keep its claim.
        for status, reopened in (('ready', True), ('backlog', False)):
            with self.subTest(status=status):
                task, nxt = self.assumed_and_taken()
                tasks.move(task, status, workspace='default')
                self.assertEqual(tasks.get(task, workspace='default')['holder']['session'], 'session-n')
                done = tasks.answer(task, option=1, workspace='default')
                self.assertEqual(done['reopened'], reopened)
                self.assertEqual(done['task']['status'], status)
                self.assertIsNone(done['task']['holder'])
                self.assertEqual([e['kind'] for e in tasks.history(task, workspace='default')][-1], 'released')
                with self.assertRaisesRegex(PermissionError, 'do not hold'):
                    tasks.checkpoint(task, 'Finishing on the assumption', actor=nxt, workspace='default')

    def test_a_differing_answer_after_done_creates_a_ready_follow_up_linked_to_it(self):
        task, nxt = self.assumed_and_taken()
        tasks.move(task, 'review', actor=nxt, workspace='default')
        tasks.move(task, 'done', workspace='default')
        done = tasks.answer(task, option=1, workspace='default')
        self.assertFalse(done['reopened'])
        self.assertEqual(done['task']['status'], 'done')
        follow = tasks.get(done['follow_up'], workspace='default')
        self.assertEqual(follow['status'], 'ready')
        self.assertEqual(follow['title'], 'Change "Migrate on read" to "Keep the old format"')
        self.assertEqual(follow['blockers'], [task])
        self.assertTrue(follow['acceptance'])
        self.assertIn('assumption', follow['tags'])

    def test_an_answer_that_agrees_with_the_assumption_changes_nothing_else(self):
        task, nxt = self.assumed_and_taken()
        tasks.move(task, 'review', actor=nxt, workspace='default')
        done = tasks.answer(task, option=2, workspace='default')
        self.assertFalse(done['reopened'])
        self.assertIsNone(done['follow_up'])
        self.assertEqual(done['task']['status'], 'review')

    def test_a_claim_on_a_paired_device_whose_clock_runs_behind_still_acted_on_the_assumption(self):
        # Device A assumes; device B, its clock a minute slow, imports that and
        # claims. By wall clocks B's claim predates the assumption; by the Board's
        # order (HLC: B's clock moved past A's events on import) it follows it,
        # so the person's differing answer sends the work back.
        task = self.ready()
        with patch.object(time, 'time', return_value=time.time() - 13 * 3600):
            self.ask(task)
        tasks.release(task, actor=WORKER, workspace='default')
        self.assertEqual(tasks.assume_due('default', hours=12), [task])
        to_b = tasks.sync_export(list(tasks.sync_manifest('default')), 'default')
        with patch.object(tasks.actors, '_device', return_value='device-b'):
            tasks.sync_import(to_b, workspace='work')
            with patch.object(time, 'time', return_value=time.time() - 60):
                nxt = tasks.agent('session-n', name='next', client='codex')
                tasks.claim(task, actor=nxt, workspace='work')
                tasks.move(task, 'review', actor=nxt, workspace='work')
            to_a = tasks.sync_export(list(tasks.sync_manifest('work')), 'work')
        tasks.sync_import(to_a, workspace='default')
        events = tasks.history(task, workspace='default')
        assumed = next(e for e in events if e['kind'] == 'answered')
        claimed = [e for e in events if e['kind'] == 'claimed'][-1]
        self.assertLess(claimed['recorded_at'], assumed['recorded_at'])  # the skew the wall clocks show
        self.assertGreater(claimed['hlc'], assumed['hlc'])
        self.assertEqual(tasks.get(task, workspace='default')['status'], 'review')
        done = tasks.answer(task, option=1, workspace='default')
        self.assertTrue(done['reopened'])
        self.assertEqual(done['task']['status'], 'ready')
        self.assertIsNone(done['task']['holder'])

    def test_an_answer_before_any_session_acted_on_the_assumption_only_replaces_it(self):
        task = self.ready()
        with patch.object(time, 'time', return_value=time.time() - 13 * 3600):
            self.ask(task)
        tasks.release(task, actor=WORKER, workspace='default')
        tasks.assume_due('default', hours=12)
        done = tasks.answer(task, option=1, workspace='default')
        self.assertFalse(done['reopened'])
        self.assertIsNone(done['follow_up'])
        self.assertEqual(done['task']['status'], 'ready')
        self.assertIsNone(tasks.assumption(done['task']))


class SyncTests(QuestionsTestCase):
    def test_landing_answer_uses_event_order_even_when_the_deploying_clock_is_skewed(self):
        now = time.time()
        for landed_since_asked, skew in ((True, 0), (True, -60), (False, 0), (False, 60)):
            with self.subTest(landed_since_asked=landed_since_asked, skew=skew):
                task = self.ready()
                tasks.move(task, 'review', actor=WORKER, workspace='default')
                tasks.move(task, 'done', workspace='default')
                tasks.claim(task, actor=WORKER, landing=True, workspace='default')

                def deploy_on_peer():
                    to_peer = tasks.sync_export(list(tasks.sync_manifest('default')), 'default')
                    with patch.object(tasks.actors, '_device', return_value='device-b'):
                        tasks.sync_import(to_peer, workspace='work')
                        with patch.object(time, 'time', return_value=now + skew):
                            tasks.comment(task, 'Deployed.', actor=SYSTEM, workspace='work',
                                          dispatch={'run': 'test-deploy', 'role': 'deploy', 'outcome': 'deployed', 'started': False})
                        to_local = tasks.sync_export(list(tasks.sync_manifest('work')), 'work')
                    tasks.sync_import(to_local, workspace='default')

                if not landed_since_asked:
                    deploy_on_peer()
                with patch.object(time, 'time', return_value=now + (1 if not landed_since_asked else -1)):
                    asked = self.ask(task)['questions'][0]
                self.assertTrue(asked['landing'])
                tasks.release(task, actor=WORKER, workspace='default')
                self.assertIn(task, tasks.assume_due('default', hours=12, now=now + 13 * 3600))
                lander = tasks.agent('session-land', name='lander', client='codex')
                tasks.claim(task, actor=lander, landing=True, workspace='default')
                if landed_since_asked:
                    tasks.release(task, actor=lander, workspace='default')
                    deploy_on_peer()

                events = tasks.history(task, workspace='default')
                blocked = next(e for e in events if e['id'] == asked['id'])
                deployed = next(e for e in events if (e['data'].get('dispatch') or {}).get('outcome') == 'deployed')
                self.assertEqual(deployed['hlc'] > blocked['hlc'], landed_since_asked)
                self.assertEqual(deployed['recorded_at'] > blocked['recorded_at'],
                                 landed_since_asked if skew == 0 else not landed_since_asked)
                result = tasks.answer(task, option=1, workspace='default')
                self.assertEqual(bool(result['follow_up']), landed_since_asked)
                self.assertIsNone(result['task']['holder'])

    def test_a_question_and_its_answer_reach_a_paired_device_and_fold_the_same(self):
        task = self.ready()
        self.ask(task)
        tasks.answer(task, option=1, workspace='default')
        exported = tasks.sync_export(list(tasks.sync_manifest('default')), 'default')
        here = tasks.get(task, workspace='default')
        with patch.object(tasks.actors, '_device', return_value='device-b'):
            tasks.sync_import(exported, workspace='work')
            there = tasks.get(task, workspace='work')
        self.assertEqual(there['questions'], here['questions'])
        self.assertIsNone(there['blocked'])
