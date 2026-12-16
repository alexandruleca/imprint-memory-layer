"""The person's "Mend this Task", the Mend log and its daily digest (Mend 5 / ADRs 0314, 0315)."""

import asyncio
import datetime
import io
import json
import os
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from unittest.mock import patch

from imprint import cli_tasks, config_schema, needs_you, tasks, tasks_tool
from imprint.device import current
from imprint.dispatch import loop, mend_ask, mend_log, mending, store, symptoms

from test_dispatch_api import DispatchApiCase
from test_dispatch_loop import LoopCase, _until
from test_dispatch_symptoms import BoardCase


def _run(run_id: str, *, task: str | None, role: str = 'mend', started: float | None = None,
         conversation: str | None = None, ended: bool = True) -> dict:
    at = time.time() if started is None else started
    store.add({'id': run_id, 'workspace': 'default', 'task': task or '', 'title': 't', 'project': 'shop',
               'client': 'claude-code', 'role': role, 'started_at': at, 'ended_at': at + 60 if ended else None,
               'outcome': 'mended' if ended else None, 'pid': 4242, 'conversation': conversation})
    return store.get(run_id)


def _log(at: float, *, outcome: str = 'mended', task: str | None = None, run_id: str | None = None,
         diagnosis: str = 'The Blocker already landed.', kind: str = symptoms.PASS_OVER,
         detail: str | None = None) -> dict:
    """A Mend log entry written at ``at``."""
    entry = mending.add_log(workspace='default', symptom={'kind': kind, 'id': None, 'task': task, 'project': 'shop',
                                                          'workspace': 'default'},
                            diagnosis=diagnosis, run_id=run_id, outcome=outcome, detail=detail or outcome)
    with closing(store._connect()) as conn, conn:
        conn.execute('UPDATE mend_log SET at = ? WHERE id = ?', (at, entry['id']))
    return {**entry, 'at': at}


def _noon(days_ago: int) -> float:
    day = datetime.date.today() - datetime.timedelta(days=days_ago)
    return datetime.datetime.combine(day, datetime.time(12)).timestamp()


class AskTests(BoardCase):
    """What the person's request carries, and what it refuses, without a client."""

    def test_a_task_without_a_symptom_can_be_mended_with_mend_off(self):
        self.assertEqual(store.roles('default'), set())
        state, symptom = mend_ask.ask(self.task, 'default')
        self.assertEqual(state['id'], self.task)
        self.assertEqual(symptom['kind'], mend_ask.ASKED)
        self.assertEqual(symptom['task'], self.task)
        self.assertEqual(symptom['workspace'], 'default')
        self.assertIn('The person asked for a mending', symptom['facts'])
        self.assertIn('it shows no symptom now', symptom['facts'])
        self.assertEqual(symptom['covers'], [])

    def test_the_tasks_symptoms_are_named_and_count_as_mended_once_it_starts(self):
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=time.time() - 40 * 60)
        _, symptom = mend_ask.ask(self.task, 'default')
        self.assertIn('pass_over: ', symptom['facts'])
        self.assertIn('waiting for T-other to reach dev', symptom['facts'])
        [covered] = symptom['covers']
        self.assertFalse(mending.already_mended(covered))
        mend_ask.cover(symptom, 'run-asked')
        self.assertTrue(mending.already_mended(covered))
        # With Mend on, the symptom the person's mending answered is not mended twice.
        store.set_roles('default', {'mend'})
        shop = str(self.root / 'code' / 'shop')
        folder = {'ok': True, 'project': 'shop', 'path': shop, 'distro': None, 'repository': shop,
                  'subfolder': '', 'branch': 'dev', 'commit': 'abc'}
        with patch.object(mending.folders, 'resolve', return_value=folder), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            self.assertEqual(mending.due('default'), [])

    def test_a_dispatched_session_cannot_ask(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run1'}), \
             self.assertRaisesRegex(PermissionError, 'refused inside a Dispatched session'):
            mend_ask.ask(self.task, 'default')

    def test_features_cancelled_and_unknown_tasks_are_refused(self):
        feature = tasks.create('Checkout', project='shop', kind='feature')['id']
        with self.assertRaisesRegex(ValueError, 'is a Feature'):
            mend_ask.ask(feature, 'default')
        tasks.move(self.task, 'cancelled')
        with self.assertRaisesRegex(ValueError, 'is Cancelled'):
            mend_ask.ask(self.task, 'default')
        with self.assertRaises(LookupError):
            mend_ask.ask('T-zzzzz', 'default')

    def test_the_limits_refuse_with_their_reason(self):
        config_schema.set_value('dispatch.mend.daily_limit', '0')
        self.addCleanup(lambda: config_schema.set_value('dispatch.mend.daily_limit', '6'))
        with self.assertRaisesRegex(PermissionError, 'Not started: dispatch.mend.daily_limit is 0'):
            mend_ask.ask(self.task, 'default')
        config_schema.set_value('dispatch.mend.daily_limit', '6')
        _run('running1', task=self.task, ended=False)
        with self.assertRaisesRegex(PermissionError, 'a mending is already running'):
            mend_ask.ask(self.task, 'default')

    def test_no_mcp_tool_starts_a_mending(self):
        from imprint import server
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        # Both ask from inside a running mending (ADRs 0313, 0491); they start none.
        self.assertEqual(sorted(name for name in tools if 'mend' in name.lower()), ['mend_decide', 'mend_repair'])
        from imprint.dispatch import repairs
        with self.assertRaisesRegex(repairs.RepairError, 'only for a running mending'):
            repairs.request('comment_instructions', task=self.task, instructions='1. Look.')
        self.assertEqual(store.recent(5), [])
        for name in ('tasks', 'task_edit'):
            actions = tools[name].parameters['properties']['action']['enum']
            self.assertFalse([action for action in actions if 'mend' in action.lower()], name)
        with self.assertRaisesRegex(ValueError, "Unknown action 'mend'"):
            tasks_tool.change('mend', self.task, actor=tasks.agent('conversation:c1', client='claude-code'))


class AskedRunTests(LoopCase):
    """The person's mending runs as a mending: read-only, comment-only, logged."""

    def test_the_cli_mends_a_task_without_a_symptom_and_says_its_diagnosis(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli_tasks.main(['mend', self.task])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(f'Mending {self.task} with claude-code', out.getvalue())
        self.assertIn(f'{self.task} mended: The Blocker already landed', out.getvalue())
        [run] = store.runs_of(self.task)
        self.assertEqual((run['role'], run['outcome']), ('mend', 'mended'))
        self.assertEqual(mending.symptom_of(run)['kind'], mend_ask.ASKED)
        prompt = json.loads(self.record.read_text())['prompt']
        self.assertIn('- Your role: mend', prompt)
        self.assertIn('- Asked by the person:', prompt)
        self.assertIn('No claim token', prompt)
        self.assertIsNone(tasks.get(self.task).get('holder'))  # comment-only
        [entry] = mending.list_log(workspace='default')
        self.assertEqual((entry['kind'], entry['task'], entry['run_id']), (mend_ask.ASKED, self.task, run['id']))

    def test_the_person_can_ask_again_and_the_symptoms_it_named_count_as_mended(self):
        self.dispatcher._remember_pass_over('default', {'id': self.task, 'role': 'work', 'project': 'shop'},
                                            'waiting for T-other to reach dev')
        key = ('default', self.task)
        role, reason, _, check = self.dispatcher._pass_over_reasons[key]
        since = time.time() - 40 * 60
        self.dispatcher._pass_over_reasons[key] = (role, reason, since, check)
        store.remember_pass_over('default', self.task, role, reason, since, check=check)
        [found] = symptoms.compute('default')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            first = mend_ask.run(self.task, 'default')
            self.assertEqual(first['outcome'], 'mended')
            # The pass-over the person's mending named is not mended again on this device.
            self.assertTrue(mending.already_mended(found))
            self.assertIn('pass_over: ', mending.symptom_of(first)['facts'])
            # Each request is its own attempt: the same Task with the same facts can be asked again.
            second = mend_ask.run(self.task, 'default')
        self.assertEqual(second['outcome'], 'mended')
        self.assertNotEqual(mending.attempt_key(mending.symptom_of(first)), mending.attempt_key(mending.symptom_of(second)))
        self.assertEqual([e['run'] for e in mend_log.page('default')['entries']], [second['id'], first['id']])

    def test_a_stopped_mending_covers_nothing(self):
        self.dispatcher._remember_pass_over(
            'default', {'id': self.task, 'role': 'work', 'project': 'shop'}, 'waiting for T-other to reach dev')
        key = ('default', self.task)
        role, reason, _, check = self.dispatcher._pass_over_reasons[key]
        self.dispatcher._pass_over_reasons[key] = (role, reason, time.time() - 40 * 60, check)
        store.remember_pass_over('default', self.task, role, reason, time.time() - 40 * 60, check=check)
        [found] = symptoms.compute('default')
        previous = loop._dispatcher
        loop._dispatcher = self.dispatcher
        self.addCleanup(lambda: setattr(loop, '_dispatcher', previous))
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), redirect_stderr(io.StringIO()):
            run = loop.mend_now(self.task, 'default')
            self.dispatcher.sessions[run['id']].stop('was stopped by the person')
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'stopped')
        self.assertFalse(mending.already_mended(found))

    def test_the_cli_refuses_inside_a_dispatched_session(self):
        err = io.StringIO()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run1'}), redirect_stderr(err), \
             redirect_stdout(io.StringIO()):
            code = cli_tasks.main(['mend', self.task])
        self.assertEqual(code, 1)
        self.assertIn('refused inside a Dispatched session', err.getvalue())
        self.assertEqual(store.runs_of(self.task), [])
        self.assertFalse(self.record.exists())

    def test_the_dispatcher_watches_the_persons_mending_and_records_what_it_filed(self):
        previous = loop._dispatcher
        loop._dispatcher = self.dispatcher
        self.addCleanup(lambda: setattr(loop, '_dispatcher', previous))
        with patch.dict(os.environ, {'FAKE_MEND_FILE': 'Blockers that squash-landed stay linked'}), \
             redirect_stderr(io.StringIO()):
            run = loop.mend_now(self.task, 'default')
            self.assertIn(run['id'], self.dispatcher.sessions)
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'mended')
        [filed] = [s for s in tasks.listing() if s['title'] == 'Blockers that squash-landed stay linked']
        self.assertEqual(filed['status'], 'backlog')
        self.assertEqual(mend_log.filed_by([run['id']]), {run['id']: [filed['id']]})
        [entry] = mend_log.page('default')['entries']
        self.assertEqual(entry['filed'], [{'id': filed['id'], 'title': filed['title'], 'status': 'backlog'}])
        self.assertEqual(entry['title'], 'Add a done file')

    def test_mend_now_needs_the_servers_dispatcher(self):
        previous = loop._dispatcher
        loop._dispatcher = None
        self.addCleanup(lambda: setattr(loop, '_dispatcher', previous))
        with self.assertRaisesRegex(RuntimeError, 'not running'):
            loop.mend_now(self.task, 'default')


class AskedApiTests(DispatchApiCase):
    def setUp(self):
        super().setUp()
        self.dispatcher = loop.Dispatcher(interval=0, poll=0.05)
        self.addCleanup(self.dispatcher.stop, 'was stopped because the test ended')
        previous = loop._dispatcher
        loop._dispatcher = self.dispatcher
        self.addCleanup(lambda: setattr(loop, '_dispatcher', previous))

    def test_mend_this_task_starts_a_mending_on_this_device(self):
        with redirect_stderr(io.StringIO()):
            response = self.api.post(f'/api/tasks/{self.task}/mend', json={})
            self.assertEqual(response.status_code, 200, response.text)
            run = response.json()['run']
            self.assertEqual((run['task'], run['role'], run['client']), (self.task, 'mend', 'claude-code'))
            self.assertTrue(_until(lambda: (self.dispatcher.watch(), not self.dispatcher.sessions)[1]))
        self.assertEqual(store.get(run['id'])['outcome'], 'mended')
        page = self.api.get('/api/tasks/mend-log').json()
        self.assertEqual([e['run'] for e in page['entries']], [run['id']])

    def test_a_refused_request_says_why(self):
        _run('running1', task=self.task, ended=False)
        response = self.api.post(f'/api/tasks/{self.task}/mend', json={})
        self.assertEqual(response.status_code, 403)
        self.assertIn('a mending is already running', response.json()['error'])
        self.assertEqual(self.api.post('/api/tasks/T-zzzzz/mend', json={}).status_code, 404)


class LogTests(BoardCase):
    def test_the_log_is_newest_first_a_page_at_a_time(self):
        start = time.time() - 3600
        for n in range(25):
            _log(start + n, task=self.task, diagnosis=f'diagnosis {n}')
        first = mend_log.page('default', limit=20)
        self.assertEqual((first['total'], first['next'], len(first['entries'])), (25, 20, 20))
        self.assertEqual(first['entries'][0]['diagnosis'], 'diagnosis 24')
        self.assertEqual(first['entries'][0]['title'], 'Add a done file')
        second = mend_log.page('default', offset=first['next'], limit=20)
        self.assertEqual([e['diagnosis'] for e in second['entries']], [f'diagnosis {n}' for n in range(4, -1, -1)])
        self.assertIsNone(second['next'])
        self.assertEqual(mend_log.page('other')['entries'], [])

    def test_repairs_and_refusals_are_entries_with_their_outcome(self):
        _log(time.time() - 30, outcome='performed', task=self.task, diagnosis='Removed the landed Blocker T-other')
        _log(time.time() - 20, outcome='refused', task=self.task, diagnosis='T-other has not landed')
        outcomes = [e['outcome'] for e in mend_log.page('default')['entries']]
        self.assertEqual(outcomes, ['refused', 'performed'])

    def test_an_entry_names_the_decision_it_is_about_and_a_repair_names_none(self):
        _log(time.time() - 40, outcome='performed', task=self.task, detail='release_claim: released')
        _log(time.time() - 30, outcome='performed', task=self.task, detail='hand_back: handed back to Ready')
        _log(time.time() - 20, outcome='refused', task=self.task, detail='settle_question: it waits for the person')
        _log(time.time() - 10, task=self.task, detail='hand_back: a diagnosis quoting a decision')
        decisions = [e['decision'] for e in mend_log.page('default')['entries']]
        self.assertEqual(decisions, [None, 'settle_question', 'hand_back', None])

    def test_only_a_mending_records_what_it_filed(self):
        _run('work1', task=self.task, role='work')
        self.assertFalse(mend_log.note_filed('work1', self.task, 'default'))
        self.assertFalse(mend_log.note_filed('gone1', self.task, 'default'))
        _run('mend1', task=self.task)
        self.assertTrue(mend_log.note_filed('mend1', self.task, 'default'))
        self.assertEqual(mend_log.filed_by(['mend1', 'work1']), {'mend1': [self.task]})

    def test_a_mendings_imprint_server_records_the_tasks_it_creates(self):
        _run('mend1', task=self.task, ended=False)
        agent = tasks.agent('conversation:mender', client='codex')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'mend1'}):
            tasks_tool.create(title='A systemic cause', project='shop', actor=agent, workspace='default')
        made = next(s['id'] for s in tasks.listing() if s['title'] == 'A systemic cause')
        self.assertEqual(mend_log.filed_by(['mend1']), {'mend1': [made]})
        # Any other session's Task is nobody's filing.
        tasks_tool.create(title='Unrelated', project='shop', actor=agent, workspace='default')
        self.assertEqual(mend_log.filed_by(['mend1']), {'mend1': [made]})

    def test_tasks_the_mendings_own_session_made_since_it_started_are_collected(self):
        run = _run('mend1', task=None, started=time.time() - 5, conversation='mender-conv')
        mine = tasks.create('Filed by the mending', project='shop',
                            actor=tasks.agent('conversation:mender-conv', client='claude-code'))['id']
        tasks.create('Filed by another agent', project='shop',
                     actor=tasks.agent('conversation:someone-else', client='claude-code'))
        tasks.create('Filed by the person', project='shop')
        self.assertEqual(mend_log.collect_filed(run), [mine])
        self.assertEqual(mend_log.filed_by(['mend1']), {'mend1': [mine]})


class DigestTests(BoardCase):
    def _seed_yesterday(self):
        _run('mend1', task=self.task, started=_noon(1) - 600)
        _run('mend2', task=self.task, started=_noon(1) - 300)
        filed = tasks.create('Blocker links outlive squash merges', project='shop')['id']
        mend_log.note_filed('mend1', filed, 'default')
        _log(_noon(1) - 500, run_id='mend1', task=self.task)
        _log(_noon(1) - 200, run_id='mend2', task=self.task, outcome='failed', diagnosis='ended without a diagnosis')
        _log(_noon(1) - 100, outcome='performed', task=self.task, diagnosis='Removed the landed Blocker')
        _log(_noon(1), outcome='refused', task=self.task, diagnosis='The claim holder is still alive')
        return filed

    def test_one_digest_lists_an_ended_days_mendings_repairs_and_filed_tasks(self):
        filed = self._seed_yesterday()
        _log(time.time() - 60, task=self.task)  # today's: in tomorrow's digest
        _log(_noon(mend_log.DIGEST_DAYS + 1), task=self.task)  # too old for a digest: the log keeps it
        [row] = mend_log.digests('default')
        day = datetime.date.today() - datetime.timedelta(days=1)
        self.assertEqual(row['kind'], 'digest')
        self.assertEqual(row['id'], f"mend-digest:{current()['id']}:{day.isoformat()}")
        self.assertIsNone(row['task'])
        self.assertTrue(row['title'].startswith('Mend digest for '))
        self.assertEqual(row['reason'], '2 mendings (1 diagnosed, 1 without a diagnosis); 1 repair performed; '
                                        f'1 repair refused. Filed {filed}.')
        digest = row['digest']
        self.assertEqual(digest['day'], day.isoformat())
        self.assertEqual(digest['counts'], {'mendings': 2, 'diagnosed': 1, 'undiagnosed': 1, 'performed': 1,
                                            'refused': 1, 'decided': 0, 'left': 0, 'decisions_refused': 0})
        self.assertEqual([e['outcome'] for e in digest['entries']], ['refused', 'performed', 'failed', 'mended'])
        self.assertEqual(digest['filed'], [{'id': filed, 'title': 'Blocker links outlive squash merges',
                                            'status': 'backlog'}])
        self.assertNotIn('links', row)  # the list opens the Mend log in place, not in a new tab

    def test_a_digest_counts_decisions_apart_from_repairs(self):
        _log(_noon(1) - 90, outcome='performed', task=self.task, detail='remove_blocker: removed')
        _log(_noon(1) - 60, outcome='performed', task=self.task, detail='hand_back: handed back to Ready')
        _log(_noon(1) - 30, outcome='performed', task=self.task, detail='settle_comments: settled 2')
        _log(_noon(1), outcome='refused', task=self.task, detail='settle_question: it waits for the person')
        [row] = mend_log.digests('default')
        self.assertEqual(row['reason'], '1 repair performed; 2 decisions made for you; 1 decision refused. Nothing filed.')

    def test_a_digest_a_day_newest_first_and_a_quiet_day_has_none(self):
        _log(_noon(1), task=self.task)
        _log(_noon(3), task=self.task)
        days = [row['digest']['day'] for row in mend_log.digests('default')]
        today = datetime.date.today()
        self.assertEqual(days, [(today - datetime.timedelta(days=n)).isoformat() for n in (1, 3)])
        self.assertEqual(mend_log.digests('other'), [])

    def test_a_long_day_shows_its_first_lines_and_counts_the_rest(self):
        for n in range(mend_log.DIGEST_LINES + 3):
            _log(_noon(1) + n, task=self.task, diagnosis='x' * 500)
        [row] = mend_log.digests('default')
        self.assertEqual(len(row['digest']['entries']), mend_log.DIGEST_LINES)
        self.assertEqual(row['digest']['more'], 3)
        self.assertLessEqual(len(row['digest']['entries'][0]['diagnosis']), mend_log.LINE_CHARS)
        self.assertEqual(row['reason'], f'{mend_log.DIGEST_LINES + 3} mendings ({mend_log.DIGEST_LINES + 3} diagnosed). '
                                        'Nothing filed.')


class DigestNeedsYouTests(DispatchApiCase):
    def setUp(self):
        super().setUp()
        patcher = patch('imprint.agents_live.answer_report', return_value={'agents': []})
        patcher.start()
        self.addCleanup(patcher.stop)

    def digests(self):
        return [r for r in self.api.get('/api/tasks/needs-you').json()['rows'] if r['kind'] == 'digest']

    def test_the_digest_waits_in_needs_you_until_it_is_read(self):
        _log(_noon(1), task=self.task)
        _log(_noon(2), task=self.task)
        first, second = self.digests()
        self.assertEqual(first['workspace'], 'default')
        read = self.api.post('/api/tasks/needs-you/dismiss', json={'id': first['id'], 'workspace': 'default'}).json()
        self.assertEqual(read, {'dismissed': True})
        self.assertEqual([r['id'] for r in self.digests()], [second['id']])
        self.assertEqual(len(needs_you.rows('default')['rows']), 1)
        # A later entry of a day already read does not bring its digest back.
        _log(_noon(1) + 60, task=self.task)
        self.assertEqual([r['id'] for r in self.digests()], [second['id']])

    def test_an_unreadable_log_leaves_the_rest_of_the_list(self):
        with patch.object(mend_log, 'digests', side_effect=OSError('disk I/O error')), \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(mend_log.needs_you_rows('default'), [])
        self.assertIn('could not read the Mend log', err.getvalue())


if __name__ == '__main__':
    unittest.main()
