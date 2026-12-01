"""Mend role: starts a mending that diagnoses a symptom (Mend 2 / ADR 0308)."""

import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from imprint import landing, tasks
from imprint.dispatch import dispatched, guards, loop, mending, status, store, symptoms

from test_dispatch_loop import LoopCase, _until
from test_dispatch_symptoms import BoardCase


class RoleTests(BoardCase):
    def test_mend_is_off_by_default_and_listed_among_roles(self):
        self.assertEqual(store.roles('default'), set())
        self.assertIn('mend', store.ROLES)
        store.set_roles('default', {'mend'})
        self.assertEqual(store.roles('default'), {'mend'})
        shown = status.status('default', projects=False)
        self.assertEqual(shown['roles'], ['mend'])

class DueTests(BoardCase):
    def setUp(self):
        super().setUp()
        store.set_roles('default', {'mend'})
        shop = str(self.root / 'code' / 'shop')
        self.folder = {'ok': True, 'project': 'shop', 'path': shop, 'distro': None,
                       'repository': shop, 'subfolder': '', 'branch': 'dev',
                       'commit': 'abc'}

    def _due_symptom(self, now=None):
        now = now or time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            return mending.due('default')

    def test_a_due_symptom_is_lined_up_when_mend_is_on(self):
        lined = self._due_symptom()
        self.assertEqual(len(lined), 1)
        self.assertEqual(lined[0]['role'], 'mend')
        self.assertEqual(lined[0]['symptom']['kind'], symptoms.PASS_OVER)
        self.assertEqual(lined[0]['id'], self.task)

    def test_nothing_is_due_while_mend_is_off(self):
        store.set_roles('default', set())
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=time.time() - 40 * 60)
        self.assertEqual(mending.due('default'), [])

    def test_one_mending_per_symptom_until_facts_change(self):
        lined = self._due_symptom()
        symptom = lined[0]['symptom']
        mending.remember_attempt(symptom, 'run1')
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            self.assertEqual(mending.due('default'), [])
        # Same facts with a new since (new symptom id): still not due.
        self.dispatcher._clear_pass_over(('default', self.task))
        later = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=later - 40 * 60)
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            self.assertEqual(mending.due('default'), [])
            same_id_gone = symptoms.compute('default', now=later)
        self.assertTrue(same_id_gone)
        self.assertNotEqual(same_id_gone[0]['id'], symptom['id'])
        # Facts change (different reason): due again.
        mending.forget_attempt(symptom)
        self.dispatcher._clear_pass_over(('default', self.task))
        self._seed_pass_over(self.task, 'a different reason', since=later - 40 * 60)
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            again = mending.due('default')
        self.assertEqual(len(again), 1)
        self.assertNotEqual(again[0]['symptom']['id'], symptom['id'])


class LiveHolderTests(BoardCase):
    def test_live_interactive_holder_is_detected(self):
        me = tasks.agent('conversation:interactive-1', client='claude-code')
        tasks.claim(self.task, actor=me, pid=os.getpid())
        state = tasks.get(self.task)
        holder = mending.live_holder(state)
        self.assertIsNotNone(holder)
        self.assertEqual(holder['session'], 'conversation:interactive-1')

    def test_dispatched_holder_is_not_interactive(self):
        me = tasks.agent('dispatch:abc123', client='claude-code')
        tasks.claim(self.task, actor=me, pid=os.getpid())
        self.assertIsNone(mending.live_holder(tasks.get(self.task)))


class RunTests(LoopCase):
    def setUp(self):
        super().setUp()
        store.set_roles('default', {'mend'})
        self.folder = {'ok': True, 'project': 'shop', 'path': str(self.repo), 'distro': None,
                       'repository': str(self.repo), 'subfolder': '', 'branch': 'main',
                       'commit': None}
        # Resolve uses the real test repo.
        tip = __import__('subprocess').check_output(
            ['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], text=True).strip()
        self.folder['commit'] = tip
        self.folder['branch'] = __import__('subprocess').check_output(
            ['git', '-C', str(self.repo), 'branch', '--show-current'], text=True).strip() or None

    def _symptom(self):
        now = time.time()
        self.dispatcher._remember_pass_over(
            'default', {'id': self.task, 'role': 'work', 'project': 'shop'},
            'waiting for T-other to reach dev')
        # Backdate the reason past the threshold.
        key = ('default', self.task)
        role, reason, _, check = self.dispatcher._pass_over_reasons[key]
        since = now - 40 * 60
        self.dispatcher._pass_over_reasons[key] = (role, reason, since, check)
        store.remember_pass_over('default', self.task, role, reason, since, check=check)
        found = symptoms.compute('default', now=now)
        self.assertTrue(found)
        return found[0]

    def test_a_mending_starts_first_diagnoses_and_writes_a_log(self):
        symptom = self._symptom()
        # Ready work would otherwise start first if Mend were later in the pass.
        ready = tasks.create('Ready work', project='shop', status='ready', acceptance=['ok'])['id']
        store.set_roles('default', {'mend', 'work'})
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = self.dispatcher.dispatch()
        self.assertIsNotNone(run)
        self.assertEqual(run['role'], 'mend')
        self.assertEqual(run['task'], self.task)
        self.settle()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'mended')
        seen = json.loads(self.record.read_text())
        self.assertIn('- Your role: mend', seen['prompt'])
        self.assertIn('Symptom: pass_over:', seen['prompt'])
        self.assertIn('waiting for T-other to reach dev', seen['prompt'])
        self.assertTrue(seen['cwd'].endswith('.refine') or 'mend' in seen['cwd'] or seen['cwd'].endswith(f'{self.task}.refine'))
        log = mending.list_log(workspace='default')
        self.assertTrue(log)
        self.assertIn('Blocker', log[0]['diagnosis'])
        self.assertEqual(tasks.get(ready)['status'], 'ready')  # Work waited; Mend went first
        # Once: not due again until facts change.
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            self.assertIsNone(self.dispatcher.mend())

    def test_mending_shares_concurrency_and_daily_limit(self):
        self._symptom()
        for n in range(10):
            store.add({'id': f'today{n}', 'workspace': 'default', 'task': self.task, 'title': 't',
                       'project': 'shop', 'client': 'claude-code', 'role': 'work',
                       'started_at': time.time(), 'ended_at': time.time(), 'outcome': 'review', 'pid': 4242})
        with redirect_stderr(io.StringIO()), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            self.assertIsNone(self.dispatcher.dispatch())

    def test_mend_daily_limit_holds_further_mendings(self):
        from imprint import config_schema
        config_schema.set_value('dispatch.mend.daily_limit', '1')
        self.addCleanup(lambda: config_schema.set_value('dispatch.mend.daily_limit', '6'))
        self._symptom()
        store.add({'id': 'mend0', 'workspace': 'default', 'task': self.task, 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'mend',
                   'started_at': time.time(), 'ended_at': time.time(), 'outcome': 'mended', 'pid': 1})
        self.assertIsNotNone(mending.held())
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            self.assertIsNone(self.dispatcher.mend())

    def test_live_holder_gets_a_comment_only_diagnosis(self):
        symptom = self._symptom()
        holder = tasks.agent('conversation:live-holder', client='claude-code')
        tasks.claim(self.task, actor=holder, pid=os.getpid())
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = dispatched.run(self.task, role='mend', symptom=symptom, folder=self.folder,
                                 live_holder=tasks.get(self.task)['holder'])
        self.assertEqual(run['outcome'], 'mended')
        seen = json.loads(self.record.read_text())
        self.assertIn('Live holder:', seen['prompt'])
        self.assertIn('No claim token', seen['prompt'])
        # Interactive holder still holds it.
        self.assertEqual(tasks.get(self.task)['holder']['session'], 'conversation:live-holder')
        comments = [e for e in tasks.history(self.task) if e['kind'] == 'comment']
        self.assertTrue(any('holder' in (e['data'].get('to') or []) for e in comments))

    def test_builtin_skill_has_a_mending_section(self):
        text = dispatched.instructions()
        self.assertIn('## Mending', text)
        self.assertIn('Never edit the repository', text)
        self.assertIn('MEND: diagnosis', text)

    def test_dispatch_lands_while_concurrency_is_full(self):
        store.set_roles('default', {'mend', 'land'})
        with patch.object(loop, 'running_runs', return_value=[{}] * max(1, guards.limit('dispatch.concurrency'))), \
             patch.object(self.dispatcher, 'mend') as mend, \
             patch.object(self.dispatcher, 'land', return_value=None) as land, \
             redirect_stderr(io.StringIO()):
            self.assertIsNone(self.dispatcher.dispatch())
        mend.assert_not_called()
        land.assert_called_once()

    def test_not_landed_done_task_is_diagnosed_without_a_claim(self):
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        tasks.claim(self.task, actor=agent)
        tasks.checkpoint(self.task, 'worked', branch='task/x-work', commit='a' * 40, actor=agent)
        tasks.move(self.task, 'review', actor=agent)
        tasks.move(self.task, 'done')
        since = time.time() - 3 * 3600
        answer = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=since)
        symptom = {
            'kind': symptoms.NOT_LANDED, 'id': f'symptom:not_landed:{self.task}:{since:.3f}',
            'facts': 'Done but not landed for 2+ hours: waiting for a merge.',
            'since': since, 'task': self.task, 'title': 'Add a done file',
            'workspace': 'default', 'project': 'shop',
        }
        with patch.object(landing, 'refresh', return_value={self.task: answer}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = dispatched.run(self.task, role='mend', symptom=symptom, folder=self.folder)
        self.assertEqual(run['outcome'], 'mended')
        self.assertTrue(mending._refs(store.get(run['id'])).get('skip_claim'))
        self.assertIsNone(tasks.get(self.task).get('holder'))
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertTrue(mending.already_mended(symptom))

    def test_stopped_mending_releases_its_claim(self):
        symptom = self._symptom()
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.assertTrue(_until(lambda: tasks.get(self.task).get('holder')))
            self.dispatcher.sessions[run['id']].stop('was stopped because the test ended')
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'stopped')
        self.assertIsNone(tasks.get(self.task).get('holder'))
        self.assertEqual(tasks.get(self.task)['status'], 'ready')

    def test_signed_out_client_is_failed_not_mended(self):
        symptom = self._symptom()
        with patch.dict(os.environ, {'FAKE_MODE': 'signed-out'}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'failed')
        log = mending.list_log(workspace='default')
        self.assertTrue(log)
        self.assertNotIn('Not logged in', log[0]['diagnosis'])

    def test_attempt_survives_claim_clearing_the_pass_over(self):
        # Work on so a mid-mending pass rechecks candidates and forgets the pass-over.
        store.set_roles('default', {'mend', 'work'})
        symptom = self._symptom()
        other = {
            'kind': symptoms.PASS_OVER, 'id': 'symptom:pass_over:work2:T-other:1',
            'facts': 'waiting elsewhere', 'since': time.time() - 40 * 60,
            'task': 'T-other', 'title': 'Other', 'workspace': 'work2', 'project': 'shop',
        }
        mending.remember_attempt(other, 'other-ws')
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder), \
             patch.object(self.dispatcher, '_start', return_value=loop._PASSED):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.assertEqual(run['role'], 'mend')
            # While the mending holds the Task, another pass forgets the pass-over.
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertEqual(loop.pass_overs('default'), [])
            self.dispatcher.sessions[run['id']].stop('was stopped because the test ended')
            self.settle()
        # After the mending, a status-like due() / dispatch must not prune the attempt.
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder), \
             patch.object(self.dispatcher, '_start', return_value=loop._PASSED):
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertTrue(mending.already_mended(symptom))
        self.assertTrue(mending.already_mended(other))  # other workspace untouched
        # Work would pass the Task over again with a new since; same facts must not remend.
        self.dispatcher._remember_pass_over(
            'default', {'id': self.task, 'role': 'work', 'project': 'shop'},
            'waiting for T-other to reach dev')
        key = ('default', self.task)
        role, reason, _, check = self.dispatcher._pass_over_reasons[key]
        since = time.time() - 40 * 60
        self.dispatcher._pass_over_reasons[key] = (role, reason, since, check)
        store.remember_pass_over('default', self.task, role, reason, since, check=check)
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            self.assertIsNone(self.dispatcher.mend())
        found = symptoms.compute('default')
        self.assertTrue(found)
        self.assertNotEqual(found[0]['id'], symptom['id'])
        self.assertTrue(mending.already_mended(found[0]))

    def test_failed_start_is_remembered_once(self):
        symptom = self._symptom()
        with patch.object(dispatched.worktrees, 'scratch',
                          side_effect=FileExistsError('leftover .refine is not a worktree')), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder), \
             redirect_stderr(io.StringIO()):
            first = self.dispatcher.dispatch()
            self.assertIsNone(first)
            self.assertTrue(mending.already_mended(symptom))
            failed = [r for r in store.recent(20) if r['role'] == 'mend']
            self.assertEqual(len(failed), 1)
            self.assertEqual(failed[0]['outcome'], 'failed')
            # Same facts: no second claim / failed run on the next pass.
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertEqual(len([r for r in store.recent(20) if r['role'] == 'mend']), 1)

    def test_due_skips_a_task_already_under_way(self):
        store.set_roles('default', {'mend'})
        self._symptom()
        store.add({'id': 'land1', 'workspace': 'default', 'task': self.task, 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'landing',
                   'started_at': time.time(), 'ended_at': None, 'outcome': None, 'pid': 99})
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            self.assertEqual(mending.due('default'), [])

    def test_expire_attempts_is_scoped_to_workspace(self):
        from contextlib import closing
        mine = {
            'kind': symptoms.PASS_OVER, 'id': 'a', 'facts': 'here', 'since': 1.0,
            'task': self.task, 'title': 't', 'workspace': 'default', 'project': 'shop',
        }
        theirs = {
            'kind': symptoms.PASS_OVER, 'id': 'b', 'facts': 'there', 'since': 1.0,
            'task': 'T-x', 'title': 't', 'workspace': 'work2', 'project': 'shop',
        }
        mending.remember_attempt(mine, 'r1')
        mending.remember_attempt(theirs, 'r2')
        # Age both past the max; expire only default.
        aged = time.time() - mending.ATTEMPT_MAX_AGE - 10
        with closing(store._connect()) as conn, conn:
            conn.execute('UPDATE mend_attempts SET at = ?', (aged,))
        self.assertEqual(mending.expire_attempts('default'), 1)
        self.assertFalse(mending.already_mended(mine))
        self.assertTrue(mending.already_mended(theirs))

    def test_mended_run_does_not_end_the_failure_streak(self):
        store.set_roles('default', {'work', 'mend'})
        now = time.time() + 1
        store.add({'id': 'f1', 'workspace': 'default', 'task': 'T-a', 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'work',
                   'started_at': now, 'ended_at': now + 1, 'outcome': 'failed', 'pid': 1})
        store.add({'id': 'f2', 'workspace': 'default', 'task': 'T-b', 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'work',
                   'started_at': now + 2, 'ended_at': now + 3, 'outcome': 'failed', 'pid': 2})
        self.assertEqual(guards.failures_in_a_row(), 2)
        store.add({'id': 'm1', 'workspace': 'default', 'task': self.task, 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'mend',
                   'started_at': now + 4, 'ended_at': now + 5, 'outcome': 'mended', 'pid': 3})
        self.assertEqual(guards.failures_in_a_row(), 2)
        store.add({'id': 'f3', 'workspace': 'default', 'task': 'T-c', 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'work',
                   'started_at': now + 6, 'ended_at': now + 7, 'outcome': 'failed', 'pid': 4})
        self.assertEqual(guards.failures_in_a_row(), 3)

    def _failed_runs(self, *tasks_failed):
        store.set_roles('default', {'mend'})
        time.sleep(0.05)  # the runs start after the switch-on
        now = time.time()
        for n, task in enumerate(tasks_failed):
            store.add({'id': f'f{n}', 'workspace': 'default', 'task': task, 'title': 't',
                       'project': 'shop', 'client': 'claude-code', 'role': 'work',
                       'started_at': now + 0.01 * n, 'ended_at': now + 0.01 * n + 0.005,
                       'outcome': 'failed', 'pid': 10 + n})

    def _failures(self):
        return [s for s in symptoms.compute('default') if s['kind'] == symptoms.FAILURES]

    def test_a_failure_streak_is_mended_once_end_to_end(self):
        self._failed_runs('T-a', 'T-b')
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.assertEqual((run['role'], run['task']), ('mend', ''))
            self.settle()
            self.assertEqual(store.get(run['id'])['outcome'], 'mended')
            # The mending's own run changed nothing about the streak: not due again.
            self.assertIsNone(self.dispatcher.dispatch())
        log = mending.list_log(workspace='default')
        self.assertEqual([entry['kind'] for entry in log], [symptoms.FAILURES])
        self.assertIn('Blocker already landed', log[0]['diagnosis'])  # from its MEND: line

    def test_mend_and_deploy_runs_leave_the_failures_facts_alone(self):
        self._failed_runs('T-a', 'T-b')
        before = self._failures()
        self.assertEqual(len(before), 1)
        self.assertIn('(latest: T-b)', before[0]['facts'])
        later = time.time() + 1
        for n, (role, outcome) in enumerate((('mend', 'mended'), ('mend', 'failed'), ('deploy', 'deployed'))):
            store.add({'id': f'other{n}', 'workspace': 'default', 'task': '', 'title': 'failures',
                       'project': 'shop', 'client': 'claude-code', 'role': role,
                       'started_at': later + 2 * n, 'ended_at': later + 2 * n + 1, 'outcome': outcome, 'pid': 90 + n})
            after = self._failures()
            self.assertEqual([(s['id'], s['facts']) for s in after], [(before[0]['id'], before[0]['facts'])])
            self.assertEqual(mending.attempt_key(after[0]), mending.attempt_key(before[0]))

    def test_only_the_mendings_own_sessions_give_its_diagnosis(self):
        run = store.add({'id': 'mx', 'workspace': 'default', 'task': self.task, 'title': 't',
                         'project': 'shop', 'client': 'claude-code', 'role': 'mend',
                         'session': dispatched.session_of('mx'), 'conversation': 'conv-mx',
                         'started_at': time.time() - 1, 'pid': 5,
                         'refs': json.dumps({'symptom': {'kind': 'pass_over'}, 'skip_claim': True})})
        holder = tasks.agent('conversation:live-holder', client='codex')
        tasks.comment(self.task, 'My own progress note', actor=holder)
        self.assertEqual(mending.diagnosis_from(store.get(run['id']), tasks.get(self.task)), '')
        ours = tasks.agent('conversation:conv-mx', client='claude-code')
        tasks.comment(self.task, 'The Blocker already landed.', to=['holder'], actor=ours)
        tasks.comment(self.task, 'Another note of the holder', actor=holder)
        self.assertEqual(mending.diagnosis_from(store.get(run['id']), tasks.get(self.task)),
                         'The Blocker already landed.')


class PromptTests(LoopCase):
    def test_prompt_carries_symptom_facts(self):
        symptom = {
            'kind': symptoms.PASS_OVER, 'id': 'symptom:pass_over:default:T-x:1',
            'facts': 'Passed over for the same reason for 30+ minutes: waiting',
            'since': time.time() - 3600, 'task': self.task, 'title': 'Demo',
            'workspace': 'default', 'project': 'shop',
        }
        worktree = {'cwd': '/tmp/x', 'base': 'dev', 'base_commit': 'abc', 'scratch': True,
                    'branch': None, 'fresh': False}
        text = dispatched.prompt(tasks.get(self.task), workspace='default', worktree=worktree,
                                 token='tok', role='mend', symptom=symptom)
        self.assertIn('- Your role: mend', text)
        self.assertIn('Symptom: pass_over:', text)
        self.assertIn('waiting', text)
        self.assertIn('## Mending', text)
