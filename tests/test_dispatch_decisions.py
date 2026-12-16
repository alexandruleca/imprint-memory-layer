"""What Mend decides for the person: mend_decide, its switch and its boundary (ADR 0491 / T-pvt2w)."""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from imprint import cli_tasks, needs_you, server, tasks, tasks_tool
from imprint.dispatch import decisions, dispatched, guards, mending, status, store
from imprint.tasks import settled, settlements
from imprint.tasks.actors import SYSTEM

from gone_process import gone_pid
from test_dispatch_repairs import RepairCase

AGENT = tasks.agent('conversation:asker', name='forge', client='codex')
WHY = 'ADR 0012 settles it'


class DecisionCase(RepairCase):
    def setUp(self):
        super().setUp()
        store.set_roles('default', {'mend'})
        store.set_mend_decides('default', True)

    def decide(self, decision, task=None, **given):
        given.setdefault('reason', WHY)
        return decisions.request(decision, task=task or self.task, **given)

    def ask(self, category='decision', options=('SQLite', 'Postgres'), recommendation='SQLite', task=None, actor=AGENT):
        return tasks.block(task or self.task, 'Which store?', options=list(options), recommendation=recommendation,
                           category=category, actor=actor)

    def assertRefused(self, result, words):
        self.assertFalse(result['performed'], result)
        self.assertIn(words, result['reason'])

    def assertPerformed(self, result):
        self.assertTrue(result['performed'], result['reason'])

    def every(self, task=None):
        """Each decision with input that only the boundary could refuse."""
        return {
            'settle_question': {'option': '1'}, 'hand_back': {'instructions': '1. Go on'},
            'correct_task': {'description': 'Corrected'}, 'correct_blockers': {'add_blockers': [self.other()]},
            'clear_block': {}, 'release_follow_up': {}, 'settle_comments': {'comments': ['0' * 32]},
            'start_work': {'instructions': '1. Go on'},
        }

    def other(self):
        return tasks.create('Another Task', project='shop')['id']


class WhoMayDecideTests(DecisionCase):
    def test_every_decision_needs_a_running_mending(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': ''}):
            for decision, given in self.every().items():
                with self.subTest(decision), self.assertRaises(decisions.DecisionError):
                    self.decide(decision, **given)
        store.update(self.run_id, role='work')
        with self.assertRaises(decisions.DecisionError):
            self.decide('clear_block')
        store.update(self.run_id, role='mend', ended_at=time.time(), outcome='mended')
        with self.assertRaises(decisions.DecisionError):
            self.decide('clear_block')

    def test_an_unknown_decision_or_another_workspace_is_refused(self):
        with self.assertRaises(decisions.DecisionError):
            self.decide('move_to_done')
        self.assertRefused(self.decide('clear_block', workspace='elsewhere'), 'own workspace')

    def test_nothing_is_decided_until_the_person_switches_it_on(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        store.set_mend_decides('default', False)
        for decision, given in self.every().items():
            with self.subTest(decision):
                self.assertRefused(self.decide(decision, **given), 'has not let Mend decide')
        store.set_mend_decides('default', True)
        store.set_roles('default', {'work'})
        self.assertRefused(self.decide('clear_block'), 'has not let Mend decide')
        self.assertTrue(tasks.get(self.task)['blocked'])

    def test_the_switch_turned_off_during_the_request_still_stops_it(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        with patch.object(decisions, 'allowed', side_effect=[True, False]) as asked:
            self.assertRefused(self.decide('clear_block'), 'has not let Mend decide')
        self.assertEqual(asked.call_count, 2)
        self.assertTrue(tasks.get(self.task)['blocked'])

    def test_a_task_left_to_another_device_is_refused(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        tasks.assign(self.task, add=['@another-device'])
        self.assertRefused(self.decide('clear_block'), 'another device')


class SwitchTests(DecisionCase):
    def setUp(self):
        super().setUp()
        os.environ.pop('IMPRINT_DISPATCH_RUN')  # the person, not the mending

    def cli(self, *argv, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli_tasks.main(['dispatch', *argv]), code)
        return out.getvalue()

    def test_it_is_off_until_the_person_switches_it_on(self):
        with closing(store._connect()) as conn, conn:
            conn.execute('DELETE FROM mend_policy')
        self.assertFalse(status.switch_state('default')['mend_decides'])

    def test_the_command_switches_it_for_one_workspace(self):
        self.assertIn('off', self.cli('mend-decides', 'off'))
        self.assertFalse(store.mend_decides('default'))
        self.assertIn('on', self.cli('mend-decides', 'on'))
        self.assertTrue(status.switch_state('default')['mend_decides'])
        self.assertFalse(store.mend_decides('other'))

    def test_the_command_says_when_mend_itself_is_off(self):
        store.set_roles('default', {'work'})
        self.assertIn('The Mend role is off', self.cli('mend-decides', 'on'))

    def test_a_dispatched_session_cannot_switch_it(self):
        store.set_mend_decides('default', False)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': self.run_id}):
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.cli('mend-decides', 'on', code=1)
            self.assertIn('refused inside a Dispatched session', said.getvalue())
            for on in (True, False):
                with self.assertRaises(PermissionError):
                    status.set_mend_decides('default', on)
        self.assertFalse(store.mend_decides('default'))

    def test_switching_roles_leaves_it_as_the_person_set_it(self):
        store.set_roles('default', set())
        self.assertTrue(store.mend_decides('default'))


class BoundaryTests(DecisionCase):
    """What no decision may touch, whichever it is."""

    def unchanged(self, words, *, but=()):
        for decision, given in self.every().items():
            if decision in but:
                continue
            before = len(tasks.history(self.task))
            with self.subTest(decision):
                self.assertRefused(self.decide(decision, **given), words)
                self.assertEqual(len(tasks.history(self.task)), before)

    def test_a_question_that_always_waits_for_the_person(self):
        for category in ('security', 'data-loss', 'spending'):
            self.ask(category)
            with self.subTest(category):
                self.unchanged('only the person answers it')
                asked = tasks.pending_question(tasks.get(self.task))
                self.assertEqual(asked['category'], category)
            tasks.answer(self.task, 'SQLite')

    def test_the_same_question_is_refused_to_the_mending_s_own_board_tools(self):
        # The category is part of the asked event: no decision names one, and no agent may ask again over it.
        self.ask('security')
        with self.assertRaises(PermissionError):
            self.ask('decision')

    def test_a_task_the_person_took_themselves(self):
        tasks.assign(self.task, add=['user'])
        self.unchanged('to themselves')

    def test_a_task_the_person_took_after_an_agent_gave_it_to_them(self):
        tasks.assign(self.task, add=['user'], actor=AGENT)
        tasks.assign(self.task, add=['user'])
        self.unchanged('to themselves')

    def test_a_task_the_person_made_for_themselves(self):
        self.task = tasks.create('Mine', project='shop', assignees=['user'])['id']
        self.unchanged('to themselves')

    def test_a_task_a_live_session_holds(self):
        for session in ('conversation:live', 'dispatch:another-run'):
            tasks.claim(self.task, actor=tasks.agent(session, name='anvil', client='codex'), pid=os.getpid())
            with self.subTest(session):
                self.unchanged('who is working on it')
            tasks.release(self.task, actor=SYSTEM)

    def test_a_finished_task_and_a_feature(self):
        feature = tasks.create('A Feature', project='shop', kind='feature')['id']
        self.assertRefused(self.decide('correct_task', task=feature, description='New'), 'is a Feature')
        tasks.move(self.task, 'done')
        self.unchanged('nothing on it waits')

    def test_a_waiting_question_is_settled_before_anything_else(self):
        self.ask()
        self.unchanged('settle that first', but=('settle_question', 'settle_comments'))

    def test_a_third_settlement_for_the_same_reason_stays_with_the_person(self):
        for _ in range(settlements.LIMIT):
            tasks.block(self.task, 'Waiting', actor=AGENT)
            self.assertPerformed(self.decide('clear_block'))
        tasks.block(self.task, 'Waiting', actor=AGENT)
        self.assertRefused(self.decide('clear_block'), 'it stays with the person now')
        self.assertTrue(tasks.get(self.task)['blocked'])
        self.assertPerformed(self.decide('correct_task', description='Another reason has its own two'))

    def test_a_decision_needs_its_reason(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        self.assertRefused(self.decide('clear_block', reason=' '), 'reason')


class RecordTests(DecisionCase):
    def test_a_decision_is_mends_with_its_reason_and_what_it_replaced(self):
        tasks.block(self.task, 'Waiting for the mirror', actor=AGENT)
        self.assertPerformed(self.decide('clear_block', reason='The mirror is back'))
        decided = next(e for e in tasks.history(self.task) if e['kind'] == settlements.DECIDED)
        self.assertEqual((decided['actor'], decided['data']['by']), ('system', 'mend'))
        self.assertEqual(decided['data']['why'], 'The mirror is back')
        self.assertEqual(decided['data']['replaced'], {'blocked': 'Waiting for the mirror'})
        self.assertEqual(decided['data']['run'], self.run_id)
        said = tasks.get(self.task)['comments'][-1]
        self.assertEqual((said['by']['kind'], said['by']['name']), ('system', 'Mend'))
        self.assertIn('Why: The mirror is back', said['text'])
        self.assertNotIn('user', said['to'])
        self.assertIn('by Mend', tasks_tool.history_text(tasks.history(self.task)))
        self.assertFalse([e for e in tasks.history(self.task) if e['actor'] == 'user' and e['kind'] != 'created'])

    def test_a_secret_in_the_reason_is_redacted(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        secret = 'ghp_' + 'a1B2c3D4e5' * 4
        self.assertPerformed(self.decide('clear_block', reason=f'It said {secret}'))
        self.assertNotIn(secret, str(tasks.history(self.task)))

    def test_each_request_is_in_the_mend_log_and_refusals_in_the_diagnosis(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        self.decide('clear_block')
        self.decide('clear_block')
        logged = [(e['outcome'], e['detail'].split(':')[0]) for e in mending.list_log(workspace='default')]
        self.assertEqual(logged, [('refused', 'clear_block'), ('performed', 'clear_block')])
        with patch.object(mending, 'diagnosis_from', return_value='The diagnosis'):
            mending.finish_mending(store.get(self.run_id), tasks.get(self.task), 'mend-test', exit_code=0)
        self.assertIn('Refused repairs and decisions:\n- clear_block', tasks.get(self.task)['comments'][-1]['text'])

    def test_the_tool_says_what_happened(self):
        tasks.block(self.task, 'Waiting', actor=AGENT)
        self.assertEqual(server.mend_decide('clear_block', self.task, WHY), f'Performed clear_block: done on {self.task}')
        self.assertIn('Refused clear_block: ', server.mend_decide('clear_block', self.task, WHY))
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': ''}):
            self.assertIn('only for a running mending', server.mend_decide('clear_block', self.task, WHY))
        self.assertIn('mend_decide', {tool.name for tool in asyncio.run(server.mcp.list_tools())})


class SettleQuestionTests(DecisionCase):
    def test_a_decision_is_settled_as_an_assumption_the_next_session_hears_of(self):
        self.ask()
        self.assertPerformed(self.decide('settle_question', option='Postgres'))
        state = tasks.get(self.task)
        self.assertIsNone(state['blocked'])
        held = tasks.assumption(state)['answer']
        self.assertEqual((held['text'], held['assumed'], held['why'], held['by']['name']),
                         ('Postgres', True, WHY, 'Mend'))
        lines = '\n'.join(dispatched.assumption_lines(state))
        self.assertIn('Mend settled the Question', lines)
        self.assertIn(WHY, lines)
        self.assertNotIn('Comment to the user', lines)
        self.assertIn('Mend settled "Which store?" with "Postgres"', tasks_tool.detail(state))

    def test_the_person_still_sees_it_and_their_answer_wins(self):
        self.ask()
        self.decide('settle_question', option='Postgres')
        self.assertEqual(needs_you.rows('default')['rows'], [])  # in the list of decisions instead (ADR 0497)
        [entry] = settled.decisions('default')['entries']
        self.assertEqual((entry['did'], entry['why']), ('"Which store?" → Postgres', WHY))
        worker = tasks.agent('conversation:worker', name='bellows', client='codex')
        tasks.claim(self.task, actor=worker, pid=os.getpid())
        answered = tasks.answer(self.task, 'SQLite')
        self.assertTrue(answered['reopened'])
        question = answered['task']['questions'][-1]
        self.assertEqual((question['answer']['text'], question['answer']['assumed']), ('SQLite', False))
        self.assertRefused(self.decide('settle_question', option='Postgres'), 'no such Question')

    def test_an_access_option_that_needs_nothing_of_the_person(self):
        self.ask('access', ('Sign in to the Mac', 'Leave the Mac untested and say so'), 'Sign in to the Mac')
        self.assertRefused(self.decide('settle_question', option='1'), 'asks something of the person')
        self.assertPerformed(self.decide('settle_question', option='2'))
        self.assertEqual(tasks.assumption(tasks.get(self.task))['answer']['text'], 'Leave the Mac untested and say so')

    def test_access_options_that_ask_something_of_the_person(self):
        for option in ('You log in', 'Grant the runner access', 'Use the API key', 'Buy a licence', 'Approve the PR',
                       'The person plugs the phone in', 'Install Xcode', 'Paste the password'):
            with self.subTest(option):
                self.assertTrue(settlements._PERSONS_PART.search(option))
        for option in ('Skip the macOS check', 'Use the Linux runner instead', 'Land it without the benchmark'):
            with self.subTest(option):
                self.assertFalse(settlements._PERSONS_PART.search(option))

    def test_a_question_no_agent_asked_stays_with_the_person(self):
        for actor in (SYSTEM, None):
            self.ask('access', actor=actor)
            with self.subTest(actor):
                self.assertRefused(self.decide('settle_question', option='1'), 'No agent asked')
            tasks.answer(self.task, 'SQLite')

    def test_only_the_waiting_question_and_one_of_its_options(self):
        self.assertRefused(self.decide('settle_question', option='1'), 'no such Question')
        self.ask()
        self.assertRefused(self.decide('settle_question', option='MongoDB'), "one of the Question's options")
        self.assertRefused(self.decide('settle_question', option='1', question='another'), 'no such Question')

    def test_an_access_assumption_counts_only_from_mend(self):
        # Whatever a paired device sends (ADR 0256): the fold checks who assumed it.
        asked = tasks.pending_question(self.ask('access'))
        sent = {'question': asked['id'], 'answer': 'SQLite', 'option': 0, 'assumed': True}
        for actor, by in (('system', None), ('agent', 'mend')):
            events = [dict(e) for e in tasks.history(self.task)]
            events.append({**events[-1], 'id': 'x', 'kind': 'answered', 'actor': actor, 'session': 's',
                           'data': {**sent, **({'by': by} if by else {})}})
            from imprint.tasks.state import _fold
            with self.subTest(actor=actor, by=by):
                self.assertTrue(tasks.pending_question(_fold(events)))


class HandBackTests(DecisionCase):
    def give(self, actor=SYSTEM, **to):
        tasks.comment(self.task, 'Dispatched reviews sent this Task back', to=['user'], actor=SYSTEM)
        tasks.assign(self.task, add=['user'], actor=actor)

    def test_a_task_istaryo_or_an_agent_gave_the_person(self):
        for actor in (SYSTEM, AGENT):
            self.give(actor)
            with self.subTest(actor['kind']):
                self.assertPerformed(self.decide('hand_back', instructions='1. Rebase\n2. Run the tests'))
                state = tasks.get(self.task)
                self.assertNotIn('user', state['assignees'])
                self.assertEqual(state['status'], 'ready')
                self.assertIn('1. Rebase', state['comments'][-1]['text'])
                self.assertEqual(tasks.user_inbox(mark=False), [])

    def test_the_counts_start_again_and_the_shepherds_stay_its_own(self):
        self.give()
        self.decide('hand_back', instructions='1. Rebase')
        history = tasks.history(self.task)
        self.assertGreater(guards.handed_back_at(history), 0)
        self.assertEqual(guards.shepherd_handbacks(history), 0)

    def test_an_agents_comment_to_the_person_stays_unread(self):
        tasks.comment(self.task, 'Which colour do you like?', to=['user'], actor=AGENT)
        self.give()
        self.decide('hand_back', instructions='1. Rebase')
        self.assertEqual([c['text'] for c in tasks.user_inbox(mark=False)], ['Which colour do you like?'])

    def test_review_and_backlog_keep_their_place(self):
        for place in ('review', 'backlog'):
            tasks.move(self.task, place)
            self.give()
            with self.subTest(place):
                self.assertPerformed(self.decide('hand_back', instructions='1. Rebase'))
                self.assertEqual(tasks.get(self.task)['status'], place)

    def test_a_stale_claim_goes_with_it(self):
        tasks.claim(self.task, actor=AGENT, pid=gone_pid())
        self.give()
        self.assertPerformed(self.decide('hand_back', instructions='1. Rebase'))
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['holder'], state.get('stale')), ('ready', None, False))

    def test_what_it_needs(self):
        self.assertRefused(self.decide('hand_back', instructions='1. Rebase'), 'not assigned to the person')
        self.give()
        self.assertRefused(self.decide('hand_back', instructions='just go on'), 'numbered steps')
        self.assertIn('user', tasks.get(self.task)['assignees'])


class CorrectTests(DecisionCase):
    def test_the_description_and_criteria_with_what_they_replaced(self):
        tasks.edit(self.task, description='Old text')
        tasks.append(self.task, 'A later note', actor=AGENT)
        self.assertPerformed(self.decide('correct_task', description='New text', acceptance=['It works on Linux']))
        state = tasks.get(self.task)
        self.assertEqual((state['description'], state['acceptance']), ('New text', ['It works on Linux']))
        replaced = next(e for e in tasks.history(self.task) if e['kind'] == settlements.DECIDED)['data']['replaced']
        self.assertEqual(replaced, {'description': 'Old text', 'acceptance': ['done.txt exists'],
                                    'appended': ['A later note']})

    def test_the_persons_later_edit_stands(self):
        self.assertPerformed(self.decide('correct_task', description='Mend wrote this'))
        tasks.edit(self.task, description='The person wrote this')
        self.assertRefused(self.decide('correct_task', description='Mend again'), 'their text stands')
        self.assertEqual(tasks.get(self.task)['description'], 'The person wrote this')
        self.assertPerformed(self.decide('correct_task', acceptance=['Another field']))

    def test_what_it_needs(self):
        self.assertRefused(self.decide('correct_task'), 'Give the corrected')
        self.assertRefused(self.decide('correct_task', acceptance=['done.txt exists']), 'says that already')
        tasks.move(self.task, 'review')
        self.assertRefused(self.decide('correct_task', acceptance=['Less']), 'is in Review')

    def test_blockers_are_added_and_removed(self):
        wrong, right = self.other(), self.other()
        tasks.link(self.task, add_blockers=[wrong], actor=AGENT)
        self.assertPerformed(self.decide('correct_blockers', add_blockers=[right], remove_blockers=[wrong]))
        self.assertEqual(tasks.get(self.task)['blockers'], [right])
        self.assertIn(f'added {right} and removed {wrong}', tasks.get(self.task)['comments'][-1]['text'])

    def test_blockers_it_may_not_change(self):
        persons, other = self.other(), self.other()
        tasks.link(self.task, add_blockers=[persons])
        self.assertRefused(self.decide('correct_blockers', remove_blockers=[persons]), 'only they take it off')
        self.assertRefused(self.decide('correct_blockers', remove_blockers=[other]), 'is not a Blocker')
        self.assertRefused(self.decide('correct_blockers', add_blockers=[persons]), 'already blocks')
        self.assertRefused(self.decide('correct_blockers'), 'Name the Blockers')
        tasks.link(other, add_blockers=[self.task])
        self.assertRefused(self.decide('correct_blockers', add_blockers=[other]), 'cycle')
        self.assertEqual(tasks.get(self.task)['blockers'], [persons])

    def test_a_blocked_mark_the_person_set_stays(self):
        self.assertRefused(self.decide('clear_block'), 'no Blocked mark')
        tasks.block(self.task, 'Not before the holidays')
        self.assertRefused(self.decide('clear_block'), 'only they take the mark off')
        self.assertTrue(tasks.get(self.task)['blocked'])


class FollowUpTests(DecisionCase):
    def generation_two(self):
        """A Ready Task a Dispatched session made while it worked a follow-up of the person's Task."""
        for n, parent in ((1, self.task), (2, None)):
            parent = parent or made
            session = f'dispatch:run-{n}'
            worker = tasks.agent(session, name=f'worker{n}', client='codex')
            tasks.claim(parent, actor=worker, pid=os.getpid())
            made = tasks.create(f'Follow-up {n}', project='shop', status='ready', acceptance=['x'], actor=worker)['id']
            tasks.release(parent, actor=worker)
        return made

    def test_it_is_offered_and_its_own_follow_ups_wait_again(self):
        made = self.generation_two()
        self.assertEqual(tasks.generation(made), 2)
        self.assertPerformed(self.decide('release_follow_up', task=made))
        self.assertEqual(tasks.generation(made), 1)
        self.assertFalse(guards.waits_for_person(made, tasks.generations('default')))
        worker = tasks.agent('dispatch:run-3', name='worker3', client='codex')
        tasks.claim(made, actor=worker, pid=os.getpid())
        again = tasks.create('Follow-up 3', project='shop', status='ready', acceptance=['x'], actor=worker)['id']
        self.assertEqual(tasks.generation(again), 2)

    def test_a_task_that_does_not_wait_for_it(self):
        self.assertRefused(self.decide('release_follow_up'), 'it is Generation 0')


class SettleCommentsTests(DecisionCase):
    def say(self, text, actor=AGENT, to=('user',)):
        tasks.comment(self.task, text, to=list(to), actor=actor)
        return tasks.get(self.task)['comments'][-1]['id']

    def test_an_answer_reaches_who_asked(self):
        asked = self.say('Should it be blue?')
        self.assertPerformed(self.decide('settle_comments', comments=[asked[:8]], reply='Yes, ADR 0012 says blue'))
        said = tasks.get(self.task)['comments'][-1]
        self.assertEqual(said['to'], ['holder', 'forge'])
        self.assertIn('Yes, ADR 0012 says blue', said['text'])
        self.assertIn('Should it be blue?', said['text'])
        self.assertEqual(tasks.user_inbox(mark=False), [])

    def test_information_only_leaves_the_others_waiting(self):
        read, kept = self.say('The branch is pushed'), self.say('Should it be blue?')
        self.assertPerformed(self.decide('settle_comments', comments=[read]))
        self.assertEqual([c['id'] for c in tasks.user_inbox(mark=False)], [kept])
        self.assertIn('information only', tasks.get(self.task)['comments'][-1]['text'])

    def test_comments_it_may_not_settle(self):
        persons, holders = self.say('Hello', actor=None, to=('holder',)), self.say('For the holder', to=('holder',))
        for comment in (persons, holders, 'abc', '0' * 32):
            with self.subTest(comment):
                self.assertRefused(self.decide('settle_comments', comments=[comment]), 'No comment to the person')
        self.assertRefused(self.decide('settle_comments'), 'Name the comments')
        asked = self.say('Should it be blue?')
        tasks.mark_user_read([asked])
        self.assertRefused(self.decide('settle_comments', comments=[asked]), 'has read those already')


class PromptTests(DecisionCase):
    def test_the_prompt_says_whether_it_may_decide_and_what_waits(self):
        tasks.comment(self.task, 'Should it be blue?', to=['user'], actor=AGENT)
        asked = tasks.get(self.task)['comments'][-1]['id']
        lines = '\n'.join(dispatched.decision_lines(tasks.get(self.task), 'default'))
        self.assertIn('mend_decide', lines)
        self.assertIn(f'{asked[:8]}, forge (codex): Should it be blue?', lines)
        self.assertEqual(len(tasks.user_inbox(mark=False)), 1)
        store.set_mend_decides('default', False)
        self.assertIn('refuses mend_decide', '\n'.join(dispatched.decision_lines(tasks.get(self.task), 'default')))

    def test_the_skill_names_every_decision(self):
        text = dispatched.instructions()
        for decision in decisions.DECISIONS:
            self.assertIn(f'`{decision}`', text)


if __name__ == '__main__':
    unittest.main()
