"""Mend role: starts a mending that diagnoses a symptom (Mend 2 / ADR 0311)."""

import io
import json
import os
import subprocess
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from imprint import config, landing, tasks
from imprint.dispatch import claimcheck, deploy, dispatched, guards, loop, mending, status, store, symptoms

from gone_process import gone_pid as _gone_pid
from test_dispatch_claims import _pair
from test_dispatch_loop import LoopCase, _until
from test_dispatch_run import _git
from test_dispatch_symptoms import BoardCase


ELSEWHERE = 'device-b-123456'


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

    def _made_elsewhere(self, **fields) -> str:
        """A Task made on a paired device, as sync brings it, passed over long enough to be a symptom."""
        with patch('imprint.tasks.actors._device', return_value=ELSEWHERE):
            task = tasks.create('Made on the other device', project='shop', status='ready',
                                acceptance=['ok'], **fields)['id']
        self._seed_pass_over(task, 'waiting for T-other to reach dev', since=time.time() - 40 * 60)
        return task

    def _lined(self) -> list[str]:
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            return [state['id'] for state in mending.due('default')]

    def test_two_unsynced_reservations_converge_without_claiming_the_task(self):
        from imprint import config
        from imprint.tasks import mend as board_mend
        from imprint.tasks.merge import import_events

        [row] = self._due_symptom()
        symptom = row['symptom']
        key = mending.board_key(symptom)
        original = config.tasks_db_path('default')
        paired = original.with_name('paired.sqlite3')
        history = tasks.history(self.task)
        with patch.object(config, 'tasks_db_path', return_value=paired), \
             patch('imprint.tasks.actors._device', return_value=ELSEWHERE):
            import_events(history, 'default')
            recorded_at = time.time() - 1
            with patch('imprint.tasks.store.time.time', return_value=recorded_at):
                first = board_mend.claim(self.task, key, 'default', duration=600)
        later = time.time() + 1
        with patch('imprint.tasks.store.time.time', return_value=later):
            second = board_mend.claim(self.task, key, 'default', duration=600)
        self.assertIsNotNone(second)
        import_events([first], 'default')
        self.assertFalse(board_mend.holds(self.task, key, 'default', second['id']))
        self.assertFalse(mending.available(symptom))
        with patch.object(config, 'tasks_db_path', return_value=paired):
            import_events([second], 'default')
            self.assertTrue(board_mend.holds(self.task, key, 'default', first['id']))
            board_mend.finish(self.task, key, 'default', first['id'], 'failed', 'paired diagnosis')
            result = tasks.history(self.task)[-1]
        import_events([result], 'default')
        self.assertTrue(mending.available(symptom))
        self.assertEqual(mending.failed_diagnoses(symptom), ['paired diagnosis'])
        self.assertIsNone(tasks.get(self.task)['holder'])

    def test_a_task_kept_to_its_own_device_is_left_alone(self):
        theirs = self._made_elsewhere()
        self.assertEqual(self._lined(), [theirs])
        # The device it was made on keeps to itself (ADR 0272): paired devices leave it alone.
        tasks.sync_import([{'type': 'setting', 'key': f'keep:{ELSEWHERE}', 'value': 'on',
                            'updated_at': time.time()}])
        self.assertEqual(self._lined(), [])

    def test_a_device_that_keeps_to_itself_mends_only_its_own_tasks(self):
        self._made_elsewhere()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=time.time() - 40 * 60)
        tasks.set_keep_to_device(True)
        self.assertEqual(self._lined(), [self.task])

    def test_a_task_assigned_to_another_device_is_left_to_it(self):
        self._made_elsewhere(assignees=['codex@otherbox'])
        self.assertEqual(self._lined(), [])

    def test_keep_arriving_before_the_start_starts_nothing(self):
        theirs = self._made_elsewhere()
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            lined = mending.due('default')
        self.assertEqual([state['id'] for state in lined], [theirs])
        # Sync brings the other device's Keep while the mending is lined up.
        tasks.sync_import([{'type': 'setting', 'key': f'keep:{ELSEWHERE}', 'value': 'on',
                            'updated_at': time.time()}])
        said = io.StringIO()
        with redirect_stderr(said):
            self.assertIs(self.dispatcher._start_mend(lined[0], 'default'), loop._PASSED)
        self.assertIn('Keep to this device', said.getvalue())  # refused for Keep, before a client is chosen
        self.assertIsNone(tasks.get(theirs).get('holder'))
        self.assertEqual([run for run in store.recent(10) if run['role'] == 'mend'], [])
        # Not remembered: should the Keep end, the same facts are mended then.
        self.assertFalse(mending.already_mended(lined[0]['symptom']))

    def test_a_task_symptom_reads_only_its_own_project(self):
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=time.time() - 40 * 60)
        other = {**self.folder, 'project': 'unrelated', 'path': str(self.root / 'code' / 'unrelated')}
        with patch.object(mending.folders, 'resolve', return_value={'ok': False, 'reason': 'no folder'}), \
             patch.object(mending.folders, 'open_projects', return_value=[other]), \
             patch.object(mending.clients, 'for_task', return_value='claude-code'), \
             patch.object(mending.clients, 'allowed', return_value=['claude-code']):
            self.assertEqual(mending.due('default'), [])
            symptom = symptoms.compute('default')[0]
            self.assertIsNone(mending.project_for(symptom, 'default', tasks.get(self.task)))
            # A device symptom has no project of its own: it reads the first open one.
            device = {'kind': symptoms.FAILURES, 'id': 'symptom:failures', 'task': None, 'project': None}
            self.assertEqual(mending.project_for(device, 'default'), other)

    def test_a_task_symptom_without_a_project_reads_its_tasks(self):
        symptom = {'kind': symptoms.PASS_OVER, 'id': 'x', 'task': self.task, 'project': None}
        with patch.object(mending.folders, 'resolve', return_value=self.folder) as resolve, \
             patch.object(mending.folders, 'open_projects', return_value=[]):
            self.assertEqual(mending.project_for(symptom, 'default', tasks.get(self.task)), self.folder)
        resolve.assert_called_once_with('shop', 'default')


class ReleaseTests(BoardCase):
    def _legacy_claimed_mending(self) -> dict:
        """A run whose refs still say it claimed: ``release_if_held`` must free only that claim."""
        run_id = 'mrel1'
        store.add({'id': run_id, 'workspace': 'default', 'task': self.task, 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'mend',
                   'session': dispatched.session_of(run_id), 'started_at': time.time(), 'pid': 5,
                   'refs': json.dumps({'symptom': {'kind': symptoms.PASS_OVER}, 'skip_claim': False})})
        tasks.claim(self.task, actor=tasks.agent(dispatched.session_of(run_id), client='claude-code'),
                    pid=os.getpid())
        return store.get(run_id)

    def test_release_if_held_frees_a_legacy_claimed_mending(self):
        run = self._legacy_claimed_mending()
        mending.release_if_held(run, tasks.get(self.task))
        self.assertIsNone(tasks.get(self.task).get('holder'))
        self.assertEqual(tasks.get(self.task)['status'], 'ready')

    def test_release_if_held_leaves_a_replacement_claim_alone(self):
        run = self._legacy_claimed_mending()
        seen = tasks.get(self.task)  # the mending's claim, as the run's end read it
        tasks.release(self.task)
        interactive = tasks.agent('conversation:interactive-2', client='codex')
        tasks.claim(self.task, actor=interactive, pid=os.getpid())
        # The claim arrives after the end's read too: only the release's own check protects it.
        with patch.object(dispatched, '_state_or_none', return_value=seen):
            mending.release_if_held(run, seen)
        mending.release_if_held(run, seen)  # and when the read already shows it
        state = tasks.get(self.task)
        self.assertEqual(state['holder']['session'], 'conversation:interactive-2')
        self.assertEqual(state['status'], 'in_progress')

    def test_release_if_held_is_a_noop_when_skip_claim(self):
        store.add({'id': 'mrel2', 'workspace': 'default', 'task': self.task, 'title': 't',
                   'project': 'shop', 'client': 'claude-code', 'role': 'mend',
                   'session': dispatched.session_of('mrel2'), 'started_at': time.time(), 'pid': 5,
                   'refs': json.dumps({'symptom': {'kind': symptoms.PASS_OVER}, 'skip_claim': True})})
        holder = tasks.agent('conversation:still-here', client='codex')
        tasks.claim(self.task, actor=holder, pid=os.getpid())
        mending.release_if_held(store.get('mrel2'), tasks.get(self.task))
        self.assertEqual(tasks.get(self.task)['holder']['session'], 'conversation:still-here')
        self.assertEqual(tasks.get(self.task)['status'], 'in_progress')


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

    def _review_pass_over(self):
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        tasks.claim(self.task, actor=agent)
        tasks.checkpoint(self.task, 'worked', branch='task/x-work', commit='a' * 40, actor=agent)
        tasks.move(self.task, 'review', actor=agent)
        store.remember_pass_over('default', self.task, 'review', 'branch already checked out', time.time() - 2400)
        return symptoms._pass_overs('default', now=time.time())[0]

    def test_a_review_closed_after_listing_cannot_reserve_a_mending(self):
        symptom = self._review_pass_over()
        tasks.move(self.task, 'done')
        with patch.object(mending.board_mend, 'claim', return_value=None) as reserve, \
                self.assertRaisesRegex(LookupError, 'pass-over'):
            dispatched.start(self.task, workspace='default', role='mend', client='claude-code',
                             symptom=symptom, folder=self.folder)
        reserve.assert_not_called()
        self.assertEqual(store.recent(5), [])

    def test_closure_received_during_confirmation_prevents_the_client_start(self):
        symptom = self._review_pass_over()

        def closed(*args, **kwargs):
            tasks.move(self.task, 'done')

        with patch.object(claimcheck, 'exchange', side_effect=closed), \
                self.assertRaisesRegex(dispatched.Cancelled, 'pass-over'):
            dispatched.start(self.task, workspace='default', role='mend', client='claude-code',
                             symptom=symptom, folder=self.folder)
        self.assertFalse(self.record.exists())

    def test_an_unconfirmed_review_mending_is_not_retried_after_closure(self):
        self._review_pass_over()
        _pair(seen=30)
        with patch.object(claimcheck, 'exchange', return_value='timed out confirming Board delivery') as exchange, \
                patch.object(mending.folders, 'resolve', return_value=self.folder), \
                patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
                patch.object(loop.folders, 'resolve', return_value=self.folder):
            self.assertIsNone(self.dispatcher.mend())
            self.assertEqual(exchange.call_count, 1)
            store.hold_claims('default', 0, '')
            tasks.move(self.task, 'done')
            self.assertIsNone(self.dispatcher.mend())
            self.assertEqual(exchange.call_count, 1)
            self.assertEqual(len(store.recent(5)), 1)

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
        self.assertTrue(mending._refs(run).get('skip_claim'))
        self.assertIsNone(tasks.get(self.task).get('holder'))  # comment-only: never claimed
        self.settle()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'mended')
        seen = json.loads(self.record.read_text())
        self.assertIn('- Your role: mend', seen['prompt'])
        self.assertIn('No claim token', seen['prompt'])
        self.assertIn('Do not claim or checkpoint', seen['prompt'])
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

    def test_a_mending_a_slow_device_keeps_from_starting_leaves_work_its_turn(self):
        """T-csza1: one mending went first on every pass, waited for a device
        whose sync was slow, and held the workspace: Work never tried a Task."""
        self._symptom()
        ready = tasks.create('Ready work', project='shop', status='ready', acceptance=['ok'])['id']
        store.set_roles('default', {'mend', 'work'})
        _pair(seen=30)
        tried, reason = [], 'timed out confirming Board delivery to bedrock'

        def never_confirmed(workspace, claimed_at, *, task, **_):
            tried.append(task)
            return reason
        with redirect_stderr(io.StringIO()), \
             patch.object(claimcheck, 'exchange', never_confirmed), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            for _ in range(3):
                self._symptom()  # still due: trying the Task forgets why it was passed over
                self.assertIsNone(self.dispatcher.dispatch())
                self.assertEqual(claimcheck.hold_reason('default'), reason)
                self.assertIsNone(self.dispatcher.dispatch())  # held: nothing is tried
                store.hold_claims('default', 0, reason)  # the hold ends
        self.assertEqual([run['role'] for run in reversed(store.recent(5))], ['mend', 'work', 'mend'])
        self.assertEqual(tried[0], self.task)
        self.assertIn(tried[1], (self.task, ready))
        self.assertEqual(len(tried), 3)

    def _tried(self, passes, *, slow, landed=None):
        """What each pass tries first while ``slow`` workspaces' claims never reach a paired device."""
        tried, reason = [], 'timed out confirming Board delivery to bedrock'

        def start(task, *, workspace=None, role='work', **_):
            tried.append((workspace, role))
            if workspace in slow:
                claimcheck.defer(workspace, reason)
                raise dispatched.ClaimUnconfirmed(reason)
            raise dispatched.Cancelled('started and ended at once')

        def deploys(state, workspace, *, start_landing=None, **_):
            return start_landing({'plan': 'a conflict to resolve'})
        with redirect_stderr(io.StringIO()), patch.object(dispatched, 'start', start), \
                patch.object(deploy, 'deploy', deploys), \
                patch.object(deploy, 'candidates', lambda workspace, **_: [tasks.get(landed)] if landed else []), \
                patch.object(mending.folders, 'resolve', return_value=self.folder), \
                patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
                patch.object(loop.folders, 'resolve', return_value=self.folder):
            for _ in range(passes):
                self._symptom()
                self.dispatcher.dispatch()
                store.hold_claims('default', 0, reason)  # the hold ends
        return tried

    def test_landings_and_mendings_a_slow_device_holds_both_leave_work_its_turn(self):
        tasks.create('Ready work', project='shop', status='ready', acceptance=['ok'])
        done = tasks.create('Reviewed', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.move(done, 'done')
        store.set_roles('default', {'mend', 'land', 'work'})
        _pair(seen=30)
        self.assertEqual([role for _, role in self._tried(6, slow={'default'}, landed=done)],
                         ['mend', 'landing', 'work'] * 2)

    def test_a_mending_gets_its_turn_back_although_another_workspace_has_steady_work(self):
        config.register_workspace('alpha')
        tasks.create('Elsewhere', project='shop', status='ready', acceptance=['ok'], workspace='alpha')
        store.set_roles('alpha', {'work'})
        _pair(seen=30)
        elsewhere = ('alpha', 'work')  # on every pass; the mending on every other one, whoever starts first
        self.assertEqual(self._tried(4, slow={'default'}), [('default', 'mend'), elsewhere, elsewhere] * 2)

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
        self.assertIn('Do **not** claim the Task', text)
        self.assertIn('do **not** checkpoint', text)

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
        answer = landing._answer(landed=False, reason=landing.WAITING_DEPLOY, since=since)
        symptom = {
            'kind': symptoms.NOT_LANDED, 'id': f'symptom:not_landed:{self.task}:{since:.3f}',
            'facts': 'Done but not landed for 2+ hours: waiting for Land.',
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

    def test_stopped_mending_never_claimed_the_task(self):
        self._symptom()
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = self.dispatcher.dispatch()
            self.assertIsNotNone(run)
            self.assertTrue(mending._refs(run).get('skip_claim'))
            self.assertIsNone(tasks.get(self.task).get('holder'))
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
            session = self.dispatcher.sessions[run['id']]
            dispatched.kill(run['pid'], session.proc, identity=run['pid_started'])
            session.proc.wait(timeout=10)
            with patch.object(mending, 'diagnosis_from', return_value='Diagnosed the pass-over'):
                dispatched.finish(run['id'], 0)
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

    def test_two_failed_starts_use_mend_budget_and_show_both_diagnoses_once(self):
        symptom = self._symptom()
        streak = guards.failures_in_a_row()
        with patch.object(dispatched.worktrees, 'scratch',
                          side_effect=[FileExistsError('first diagnosis'), OSError('second diagnosis')]), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             redirect_stderr(io.StringIO()):
            self.assertIsNone(self.dispatcher.mend())
            self.assertEqual(mending.started_today(), 1)
            self.assertTrue(mending.available(symptom))
            self.assertIsNone(self.dispatcher.mend())
            self.assertEqual(mending.started_today(), 2)
            self.assertFalse(mending.available(symptom))
            self.assertIsNone(self.dispatcher.mend())

        self.assertEqual(guards.failures_in_a_row(), streak)
        self.assertEqual([r['outcome'] for r in store.recent(20) if r['role'] == 'mend'],
                         ['failed', 'failed'])
        [row] = [row for row in symptoms.needs_you_rows('default') if row['task'] == self.task]
        self.assertIn('first diagnosis', row['reason'])
        self.assertIn('second diagnosis', row['reason'])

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

    def _failed_runs(self, *tasks_failed, roles=None):
        store.set_roles('default', roles or {'mend'})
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

    def test_mend_survives_the_switch_off_and_diagnoses_it_before_a_newer_symptom(self):
        self._failed_runs(self.task, self.task, roles={'mend', 'work', 'review', 'land', 'refine'})
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            self.assertTrue(guards.switch_off_after_failures(store.get('f1')))
            self.assertFalse(guards.switch_off_after_failures(store.get('f1')))
        self.assertEqual(store.roles('default'), {'mend'})
        off = next(item for item in symptoms.compute('default') if item['kind'] == symptoms.SWITCH_OFF)
        newer = {**off, 'kind': symptoms.FAILURES, 'id': 'newer', 'since': off['since'] + 10}
        with patch.object(symptoms, 'compute', return_value=[newer, off]), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            run = self.dispatcher.dispatch()
            self.assertEqual(mending.symptom_of(run)['kind'], symptoms.SWITCH_OFF)
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'mended')
        self.assertEqual(store.roles('default'), {'mend'})
        self.assertIsNotNone(store.switch_off('default'))

    def test_a_device_symptom_cannot_start_on_a_paired_device(self):
        self._failed_runs(self.task, self.task)
        [own] = self._failures()
        remote = {**own, 'device': ELSEWHERE}
        with patch.object(symptoms, 'compute', return_value=[remote, own]), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            self.assertEqual([row['symptom'] for row in mending.due('default')], [own])
            with self.assertRaisesRegex(LookupError, 'another device'):
                dispatched.start('', workspace='default', role='mend', symptom=remote, folder=self.folder)

    def test_a_failed_device_mending_at_the_failure_limit_keeps_watching(self):
        # The streak already meets the limit; the device mending (no Task) fails.
        self._failed_runs('T-a', 'T-b')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2', 'FAKE_MODE': 'signed-out'}), \
             patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]):
            run = self.dispatcher.dispatch()
            self.assertEqual((run['role'], run['task']), ('mend', ''))
            self.settle()  # watch() must not raise on the Task-less run
        self.assertEqual(store.get(run['id'])['outcome'], 'failed')
        self.assertEqual(store.roles('default'), {'mend'})  # a mending never trips the switch-off
        self.assertFalse([c for c in tasks.user_inbox() if 'switched itself off' in c['text']])

    def test_runs_outside_the_failure_row_never_switch_off(self):
        self._failed_runs('T-a', 'T-b', roles={'mend', 'work'})
        later = time.time() + 1
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            for n, (role, task) in enumerate((('mend', ''), ('mend', self.task), ('deploy', self.task))):
                store.add({'id': f'out{n}', 'workspace': 'default', 'task': task, 'title': 't',
                           'project': 'shop', 'client': 'claude-code', 'role': role,
                           'started_at': later + n, 'ended_at': later + n + 0.5, 'outcome': 'failed',
                           'pid': 80 + n})
                self.assertFalse(guards.switch_off_after_failures(store.get(f'out{n}')))
            self.assertEqual(store.roles('default'), {'mend', 'work'})
            store.add({'id': 'work', 'workspace': 'default', 'task': self.task, 'title': 't',
                       'project': 'shop', 'client': 'claude-code', 'role': 'work',
                       'started_at': later + 5, 'ended_at': later + 5.5, 'outcome': 'failed', 'pid': 89})
            self.assertTrue(guards.switch_off_after_failures(store.get('work')))  # a work run still does
            self.assertEqual(store.roles('default'), {'mend'})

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

    def test_a_mending_keeps_the_tasks_earlier_work_for_the_next_session(self):
        # Earlier work lives only as a commit + Handoff: no local branch for prepare to find.
        _git(self.repo, 'checkout', '-q', '-b', 'task/earlier-work')
        (self.repo / 'half.txt').write_text('first half\n')
        _git(self.repo, 'add', 'half.txt')
        _git(self.repo, 'commit', '-q', '-m', 'first half')
        commit = subprocess.check_output(
            ['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], text=True).strip()
        _git(self.repo, 'checkout', '-q', 'dev')
        branch = f'task/{self.task[2:].lower()}-earlier-work'
        _git(self.repo, 'branch', '-m', 'task/earlier-work', branch)
        worker = tasks.agent('conversation:earlier-worker', name='anvil', client='codex')
        tasks.claim(self.task, actor=worker, pid=os.getpid())
        tasks.checkpoint(self.task, 'Wrote the first half', branch=branch, commit=commit,
                         next_step='Write the second half', files=['half.txt'], actor=worker)
        tasks.release(self.task, actor=worker)
        _git(self.repo, 'branch', '-D', branch)  # commit stays reachable; the branch tip is gone
        before = tasks.handoff(self.task)
        self.assertEqual((before['branch'], before['commit']), (branch, commit))
        self._symptom()
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = self.dispatcher.dispatch()
            self.assertEqual(run['role'], 'mend')
            self.settle()
        after = tasks.handoff(self.task)
        self.assertEqual((after['branch'], after['commit']), (branch, commit))
        self.assertEqual(tasks.get(self.task)['status'], 'ready')
        store.set_roles('default', {'work'})
        with patch.object(loop.folders, 'resolve', return_value=self.folder):
            work = self.dispatcher.dispatch()
            self.assertIsNotNone(work)
            self.assertEqual(work['task'], self.task)
            self.settle()
        # No local tip: prepare may mint the title branch, but it must start at the Handoff commit.
        tip = subprocess.check_output(
            ['git', '-C', work['worktree'], 'rev-parse', 'HEAD'], text=True).strip()
        self.assertTrue(subprocess.run(
            ['git', '-C', work['worktree'], 'merge-base', '--is-ancestor', commit, tip]
        ).returncode == 0)
        self.assertTrue((Path(work['worktree']) / 'half.txt').exists())
        log = subprocess.run(['git', '-C', work['worktree'], 'log', '--format=%s', '-3'],
                             capture_output=True, text=True).stdout
        self.assertIn('first half', log)

    def test_a_mending_leaves_a_stale_claim_alone(self):
        holder = tasks.agent('conversation:gone-holder', name='wanderer', client='codex')
        tasks.claim(self.task, actor=holder)
        tasks.checkpoint(self.task, 'Half done', branch='task/x-half', commit='a' * 40,
                         next_step='Finish it', actor=holder)
        tasks.renew('conversation:gone-holder', pid=_gone_pid())
        state = tasks.get(self.task)
        self.assertTrue(state['stale'])
        self.assertEqual(state['status'], 'in_progress')
        self.assertEqual(state['previous_holder']['session'], 'conversation:gone-holder')
        symptom = self._symptom()
        with patch.object(mending.folders, 'resolve', return_value=self.folder), \
             patch.object(mending.folders, 'open_projects', return_value=[self.folder]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder):
            run = dispatched.run(self.task, role='mend', symptom=symptom, folder=self.folder)
        self.assertEqual(run['outcome'], 'mended')
        self.assertTrue(mending._refs(store.get(run['id'])).get('skip_claim'))
        after = tasks.get(self.task)
        self.assertTrue(after['stale'])
        self.assertEqual(after['status'], 'in_progress')
        self.assertEqual(after['previous_holder']['session'], 'conversation:gone-holder')
        handoff = tasks.handoff(self.task)
        self.assertEqual((handoff['branch'], handoff['commit']), ('task/x-half', 'a' * 40))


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
        self.assertIn('mend_repair', text)
        self.assertIn('## Mending', text)
