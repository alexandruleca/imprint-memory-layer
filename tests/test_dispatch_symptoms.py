"""Dispatcher symptoms: appear and clear (ADR 0299).

These fixtures avoid a real git init so they run in sandboxes that refuse
writing Git's hooks directory (Cursor CLI's Seatbelt / Landlock).
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from imprint import agent_activity, landing, needs_you, tasks, workspace_policy
from imprint.dispatch import loop, mending, status, store, symptoms
from imprint.tasks.actors import SYSTEM


class BoardCase(unittest.TestCase):
    """A Board and Dispatcher store with no project git folder."""

    def setUp(self):
        symptoms.reset()
        self.addCleanup(symptoms.reset)
        landing.reset()
        self.addCleanup(landing.reset)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {
            'IMPRINT_DATA_DIR': str(self.root / 'data'),
            'IMPRINT_DISPATCH_MIN_FREE_PERCENT': '0',  # the temp-space gate (ADR 0325) reads the real disk
            'IMPRINT_WORKSPACE': 'default',
            'HOME': str(self.root / 'home'),
            'USERPROFILE': str(self.root / 'home'),
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        (self.root / 'home').mkdir()
        (self.root / 'code' / 'shop').mkdir(parents=True)
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        workspace_policy.map_project('shop', str(self.root / 'code' / 'shop'))
        self.task = tasks.create('Add a done file', project='shop', status='ready',
                                 acceptance=['done.txt exists'])['id']
        self.dispatcher = loop.Dispatcher()
        previous = loop._dispatcher
        loop._dispatcher = self.dispatcher
        self.addCleanup(lambda: setattr(loop, '_dispatcher', previous))

    def _seed_pass_over(self, task: str, reason: str, *, since: float, workspace: str = 'default',
                        check: str = loop.START_CHECK):
        self.dispatcher._pass_over_reasons[(workspace, task)] = ('work', reason, since, check)
        store.remember_pass_over(workspace, task, 'work', reason, since, check=check)

    def _mark_done(self, task: str | None = None) -> str:
        """Move ``task`` through Review to Done without a git worktree."""
        task = task or self.task
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        tasks.claim(task, actor=agent)
        tasks.checkpoint(task, 'worked', branch='task/x-work', commit='a' * 40, actor=agent)
        tasks.move(task, 'review', actor=agent)
        tasks.move(task, 'done')
        return task

    def _failed_runs(self, count: int):
        store.set_roles('default', {'work'})
        at = time.time() + 1  # after last_switched_on from set_roles
        for i in range(count):
            store.add({
                'id': f'fail{i}', 'workspace': 'default', 'task': self.task, 'title': 't',
                'project': 'shop', 'client': 'claude-code', 'role': 'work',
                'started_at': at + i, 'ended_at': at + i + 0.5, 'outcome': 'failed',
                'detail': 'boom', 'pid': 1000 + i,
            })


class PassOverTests(BoardCase):
    def test_a_review_pass_over_keeps_its_age_only_while_in_review(self):
        now = time.time()
        since = now - 2400
        for status in ('done', 'cancelled'):
            with self.subTest(status=status):
                task = tasks.create('Occupied', project='shop', status='ready', acceptance=['ok'])['id']
                agent = tasks.agent('conversation:worker', name='anvil', client='codex')
                tasks.claim(task, actor=agent)
                tasks.checkpoint(task, 'worked', branch='task/x-work', commit='a' * 40, actor=agent)
                tasks.move(task, 'review', actor=agent)
                store.remember_pass_over('default', task, 'review', 'branch already checked out', since)
                self.assertEqual([s['since'] for s in symptoms._pass_overs('default', now=now)], [since])
                tasks.move(task, status)
                self.assertEqual(symptoms._pass_overs('default', now=now + 1), [])

    def test_the_same_pass_over_reason_becomes_a_symptom_after_the_threshold(self):
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        found = symptoms.compute('default', now=now)
        self.assertEqual([s['kind'] for s in found], [symptoms.PASS_OVER])
        self.assertEqual(found[0]['task'], self.task)
        self.assertIn('waiting for T-other to reach dev', found[0]['facts'])

    def test_a_pass_over_under_the_threshold_is_not_a_symptom(self):
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 5 * 60)
        self.assertEqual(symptoms.compute('default', now=now), [])

    def test_clearing_the_pass_over_clears_the_symptom(self):
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        self.assertTrue(symptoms.compute('default', now=now))
        self.dispatcher._clear_pass_over(('default', self.task))
        self.assertEqual(symptoms.compute('default', now=now), [])

    def test_a_changed_reason_restarts_the_clock(self):
        now = time.time()
        self._seed_pass_over(self.task, 'first reason', since=now - 40 * 60)
        self.dispatcher._remember_pass_over('default', {'id': self.task, 'role': 'work'}, 'second reason')
        entry = self.dispatcher._pass_over_reasons[('default', self.task)]
        self.assertEqual(entry[1], 'second reason')
        self.assertGreater(entry[2], now - 5)
        self.assertEqual(symptoms.compute('default', now=now), [])

    def test_pass_over_shows_without_a_live_dispatcher(self):
        """CLI status runs outside the dashboard process (ADR 0299)."""
        now = time.time()
        store.remember_pass_over('default', self.task, 'work',
                                 'waiting for T-other to reach dev', now - 40 * 60)
        loop._dispatcher = None
        found = symptoms.compute('default', now=now)
        self.assertEqual([s['kind'] for s in found], [symptoms.PASS_OVER])
        self.assertEqual(found[0]['task'], self.task)

    def test_departed_pass_over_clears_while_held(self):
        """Symptoms clear even when the Dispatcher returns early for the daily limit."""
        store.set_roles('default', {'work'})
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        self.assertTrue(symptoms.compute('default', now=now))
        with patch.object(loop, 'candidates', return_value=[]), \
             patch.object(loop, 'reviews', return_value=[]), \
             patch.object(loop, 'handbacks', return_value=[]), \
             patch.object(loop, 'refinements', return_value=[]), \
             patch.object(loop.guards, 'held', return_value='daily limit'), \
             patch.object(loop, 'running_runs', return_value=[]), \
             patch.object(self.dispatcher, 'land', return_value=None):
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual(store.list_pass_overs('default'), [])
        self.assertEqual(symptoms.compute('default', now=now), [])


class HeldPassTests(BoardCase):
    """A held pass starts nothing, yet keeps what it records true (ADR 0299)."""

    def setUp(self):
        super().setUp()
        store.set_roles('default', {'work'})
        self.state = {**tasks.get(self.task), 'client': 'codex', 'role': 'work', 'stale': True}
        self.missing = f"{'a' * 12} {loop.guards.MISSING_WORK}"
        self.folder = {'ok': True, 'path': str(self.root / 'code' / 'shop'), 'project': 'shop'}

    def held_pass(self, *, takeover_ok: bool):
        with patch.object(loop, 'candidates', return_value=[self.state]), \
             patch.object(loop, 'reviews', return_value=[]), \
             patch.object(loop, 'handbacks', return_value=[]), \
             patch.object(loop, 'refinements', return_value=[]), \
             patch.object(loop.guards, 'held', return_value='daily limit'), \
             patch.object(loop, 'running_runs', return_value=[]), \
             patch.object(loop.folders, 'resolve', return_value=self.folder), \
             patch.object(loop.guards, 'takeover',
                          return_value=(takeover_ok, {'commit': 'a' * 40})) as takeover, \
             patch.object(loop.dispatched, 'start', side_effect=AssertionError('a held pass starts nothing')), \
             patch.object(self.dispatcher, 'land', return_value=None):
            self.assertIsNone(self.dispatcher.dispatch())
        return takeover

    def test_a_still_eligible_tasks_cleared_reason_clears_while_held(self):
        now = time.time()
        self._seed_pass_over(self.task, self.missing, since=now - 40 * 60, check=loop.GUARD_CHECK)
        self.assertTrue(symptoms.compute('default', now=now))
        takeover = self.held_pass(takeover_ok=True)  # the handoff's commit arrived meanwhile
        takeover.assert_called()
        self.assertEqual(store.list_pass_overs('default'), [])
        self.assertEqual(symptoms.compute('default', now=now), [])

    def test_a_reason_that_still_holds_keeps_its_clock_while_held(self):
        now = time.time()
        self._seed_pass_over(self.task, self.missing, since=now - 40 * 60, check=loop.GUARD_CHECK)
        self.held_pass(takeover_ok=False)
        [kept] = store.list_pass_overs('default')
        self.assertEqual((kept['reason'], kept['since']), (self.missing, now - 40 * 60))
        self.assertEqual([s['kind'] for s in symptoms.compute('default', now=now)], [symptoms.PASS_OVER])

    def test_a_reason_only_a_start_can_tell_is_kept_while_held(self):
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        takeover = self.held_pass(takeover_ok=True)
        takeover.assert_not_called()
        self.assertEqual([p['reason'] for p in store.list_pass_overs('default')],
                         ['waiting for T-other to reach dev'])


class SamePassTests(BoardCase):
    def test_a_task_an_assumed_question_frees_starts_in_the_same_pass(self):
        """assume_due runs before the pass lines up its Tasks, as before ADR 0299."""
        store.set_roles('default', {'work'})
        state = {**tasks.get(self.task), 'client': 'codex', 'role': 'work', 'stale': False}
        assumed = []
        run = {'id': 'run1', 'task': self.task, 'role': 'work'}
        with patch.object(loop, 'assume_due', side_effect=lambda *a, **k: assumed.append(True) or [self.task]), \
             patch.object(loop, 'candidates', side_effect=lambda ws: [state] if assumed else []), \
             patch.object(loop, 'reviews', return_value=[]), \
             patch.object(loop, 'handbacks', return_value=[]), \
             patch.object(loop, 'refinements', return_value=[]), \
             patch.object(loop.guards, 'held', return_value=None), \
             patch.object(loop, 'running_runs', return_value=[]), \
             patch.object(self.dispatcher, 'land', return_value=None), \
             patch.object(self.dispatcher, '_start', return_value=run) as start:
            self.assertEqual(self.dispatcher.dispatch(), run)
        start.assert_called_once_with(state, 'default')


class FailuresAndSwitchOffTests(BoardCase):
    def test_failures_in_a_row_become_a_symptom(self):
        self._failed_runs(2)
        found = [s for s in symptoms.compute('default') if s['kind'] == symptoms.FAILURES]
        self.assertEqual(len(found), 1)
        self.assertIn('2 Dispatched sessions failed', found[0]['facts'])

    def test_a_success_clears_the_failures_symptom(self):
        self._failed_runs(2)
        self.assertTrue([s for s in symptoms.compute('default') if s['kind'] == symptoms.FAILURES])
        now = time.time() + 10
        store.add({
            'id': 'ok1', 'workspace': 'default', 'task': self.task, 'title': 't',
            'project': 'shop', 'client': 'claude-code', 'role': 'work',
            'started_at': now, 'ended_at': now + 1, 'outcome': 'review', 'detail': 'ok', 'pid': 9,
        })
        self.assertEqual([s for s in symptoms.compute('default') if s['kind'] == symptoms.FAILURES], [])

    def switch_offs(self, workspace: str = 'default') -> list[dict]:
        return [s for s in symptoms.compute(workspace) if s['kind'] == symptoms.SWITCH_OFF]

    def test_a_failure_limit_switch_off_is_a_symptom_until_a_role_is_on_again(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            self._failed_runs(2)
            self.assertTrue(loop.guards.switch_off_after_failures(store.get('fail1')))
            self.assertEqual(store.roles('default'), set())
            [found] = self.switch_offs()
            self.assertIn('Switched itself off', found['facts'])
            self.assertIn('2 Dispatched sessions failed', found['facts'])
            store.set_roles('default', set())  # the person's own off does not end it
            self.assertEqual(len(self.switch_offs()), 1)
            store.set_roles('default', {'work'})
            self.assertEqual(self.switch_offs(), [])
            store.set_roles('default', set())  # off again by hand: not a switch-off
            self.assertEqual(self.switch_offs(), [])

    def test_a_manual_off_after_failures_is_not_a_switch_off(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            self._failed_runs(2)
            store.set_roles('default', set())
            self.assertEqual(self.switch_offs(), [])

    def test_a_workspace_never_switched_on_inherits_no_switch_off(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            self._failed_runs(2)
            loop.guards.switch_off_after_failures(store.get('fail1'))
            self.assertEqual(len(self.switch_offs()), 1)
            self.assertIsNone(store.switch_off('other'))  # never switched on, so never switched off


class NotLandedTests(BoardCase):
    def test_unknown_landing_does_not_count_as_a_symptom(self):
        self._mark_done()
        old = landing._answer(landed=False, reason=landing.UNKNOWN, unknown=True, since=time.time() - 3 * 3600)
        with patch.object(landing, 'refresh', return_value={self.task: old}):
            self.assertEqual([s for s in symptoms.compute('default', show_unknown_landing=True)
                              if s['kind'] == symptoms.NOT_LANDED], [])

    def test_unknown_landing_with_a_checkout_is_visible_only_in_the_strip(self):
        self._mark_done()
        answer = landing._answer(landed=False, reason=landing.UNKNOWN, unknown=True,
                                 since=time.time() - 3 * 3600, action=landing.STALE_COPY.format(base='origin/dev'))
        with patch.object(landing, 'refresh', return_value={self.task: {**answer, 'has_checkout': True}}):
            shown = [s for s in symptoms.compute('default', show_unknown_landing=True)
                     if s['kind'] == symptoms.NOT_LANDED]
            self.assertEqual((shown[0]['cause'], shown[0]['action']), ('unknown here', None))
            self.assertEqual([s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED], [])

    def test_waiting_for_a_person_to_merge_stays_visible_without_triggering_mend(self):
        self._mark_done()
        since = time.time() - 48 * 3600
        pr = {'label': 'Pull request', 'url': 'https://github.com/example/shop/pull/42'}
        for links in ([], [pr]):
            action = landing.ACTIONS[landing.WAITING_MERGE]
            if links:
                action += f" Pull request: {pr['url']}"
            answer = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=since,
                                     links=links, action=action)
            with self.subTest(links=links), patch.object(landing, 'refresh', return_value={self.task: answer}):
                self.assertEqual([s for s in symptoms.compute('default') if s.get('task') == self.task], [])
                waiting = landing.rows('default')
                self.assertEqual([(r['task'], r['links']) for r in waiting], [(self.task, links)])
                strip = status.status('default', projects=False)['symptoms']
                self.assertFalse(any(s['kind'] == symptoms.NOT_LANDED for s in strip))
                if links:
                    shown = [s for s in strip if s.get('task') == self.task]
                    self.assertEqual([s['kind'] for s in shown], [landing.WAITING_MERGE])
                    self.assertEqual(shown[0]['cause'], 'waiting for your merge')
                    self.assertEqual(shown[0]['action'], landing.ACTIONS[landing.WAITING_MERGE])
                    self.assertEqual(shown[0]['links'], links)

    def test_other_landing_waits_become_symptoms_at_the_configured_threshold(self):
        self._mark_done()
        now = time.time()
        for reason in (landing.CONFLICTS, landing.STACKED, landing.NOT_PUSHED, landing.WAITING_DEPLOY):
            answer = landing._answer(landed=False, reason=reason, since=now - 3 * 3600)
            with self.subTest(reason=reason), patch.object(landing, 'refresh', return_value={self.task: answer}), \
                    patch.dict(os.environ, {'IMPRINT_DISPATCH_MEND_NOT_LANDED_HOURS': '3'}):
                self.assertFalse(any(s['kind'] == symptoms.NOT_LANDED
                                     for s in symptoms.compute('default', now=now - 1)))
                found = [s for s in symptoms.compute('default', now=now) if s['kind'] == symptoms.NOT_LANDED]
                self.assertEqual([(s['task'], s['cause']) for s in found], [(self.task, landing.label(reason))])
                self.assertIn('not landed', found[0]['facts'])

    def test_landing_clears_the_not_landed_symptom(self):
        self._mark_done()
        since = time.time() - 3 * 3600
        waiting = landing._answer(landed=False, reason=landing.NOT_PUSHED, since=since)
        with patch.object(landing, 'refresh', return_value={self.task: waiting}):
            self.assertTrue([s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED])
        landed = landing._answer(landed=True, since=since)
        with patch.object(landing, 'refresh', return_value={self.task: landed}):
            self.assertEqual([s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED], [])


class DeployConflictTests(BoardCase):
    """Land's landing sessions that met conflicts (ADRs 0292, 0299); Land's
    own end-to-end case is in test_dispatch_deploy's ConflictTests."""

    def setUp(self):
        super().setUp()
        self._mark_done()
        waiting = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time())
        patcher = patch.object(landing, 'refresh', return_value={self.task: waiting})
        patcher.start()
        self.addCleanup(patcher.stop)

    def landing_run(self, run_id: str, at: float, conflicts: list[str], outcome: str = 'failed'):
        store.add({
            'id': run_id, 'workspace': 'default', 'task': self.task, 'title': 't',
            'project': 'shop', 'client': 'codex', 'role': store.LANDING_ROLE,
            'started_at': at, 'ended_at': at + 60, 'outcome': outcome, 'detail': 'd', 'pid': 7,
            'refs': json.dumps({'stacked': [], 'conflicts': conflicts}),
        })

    def conflicts(self, now: float) -> list[dict]:
        return [s for s in symptoms.compute('default', now=now) if s['kind'] == symptoms.DEPLOY_CONFLICTS]

    def test_two_landing_conflicts_in_the_window_are_a_symptom(self):
        now = time.time()
        self.landing_run('cfl0', now - 3600, ['a.py'])
        self.assertEqual(self.conflicts(now), [])
        self.landing_run('cfl1', now - 600, ['a.py', 'b.py'])
        [found] = self.conflicts(now)
        self.assertEqual(found['task'], self.task)
        self.assertIn('2 times', found['facts'])
        self.assertIn('a.py, b.py', found['facts'])

    def test_a_landing_without_conflicts_is_not_one(self):
        now = time.time()
        self.landing_run('stk0', now - 3600, [])
        self.landing_run('stk1', now - 600, [], outcome='prepared')
        self.assertEqual(self.conflicts(now), [])

    def test_a_paired_devices_landing_conflict_counts_once(self):
        now = time.time()
        self.landing_run('cfl0', now - 3600, ['a.py'])
        tasks.comment(self.task, 'The Dispatched landing session failed.', actor=SYSTEM,
                      dispatch={'run': 'cfl0', 'role': 'landing', 'outcome': 'failed', 'started': True,
                                'conflicts': ['a.py']})  # this device's own note: the same conflict
        self.assertEqual(self.conflicts(now + 1), [])
        tasks.comment(self.task, 'The Dispatched landing session failed.', actor=SYSTEM,
                      dispatch={'run': 'elsewhere', 'role': 'landing', 'outcome': 'failed', 'started': True,
                                'conflicts': ['c.py']})
        [found] = self.conflicts(time.time() + 1)
        self.assertIn('2 times', found['facts'])

    def test_conflicts_outside_the_window_clear(self):
        now = time.time()
        self.landing_run('old0', now - 30 * 3600, ['a.py'])
        self.landing_run('old1', now - 25 * 3600, ['a.py'])
        self.assertEqual(self.conflicts(now), [])

    def test_paired_conflicts_alone_are_a_symptom_until_landed(self):
        now = time.time()
        # Both recorded in one clock tick, as on a coarse clock: the later one is the most recent.
        with patch('imprint.tasks.store.time', SimpleNamespace(time=lambda: now)):
            for run, filename in [('peer0', 'a.py'), ('peer1', 'b.py')]:
                tasks.comment(self.task, 'The Dispatched landing session failed.', actor=SYSTEM,
                              dispatch={'run': run, 'role': store.LANDING_ROLE, 'outcome': 'failed',
                                        'started': True, 'conflicts': [filename]})
        [found] = self.conflicts(now)
        self.assertEqual(found['task'], self.task)
        self.assertIn('2 times', found['facts'])
        self.assertIn('b.py', found['facts'])
        with patch.object(landing, 'refresh', return_value={self.task: landing._answer(landed=True, since=now)}):
            self.assertEqual(self.conflicts(now), [])

    def test_a_landed_task_clears_the_symptom(self):
        now = time.time()
        self.landing_run('cfl0', now - 3600, ['a.py'])
        self.landing_run('cfl1', now - 600, ['a.py'])
        self.assertTrue(self.conflicts(now))
        with patch.object(landing, 'refresh', return_value={self.task: landing._answer(landed=True, since=now)}):
            self.assertEqual(self.conflicts(now), [])


class CiFailedTests(BoardCase):
    HEAD = 'a' * 40

    def test_a_failed_finished_ci_run_is_a_symptom(self):
        project = {'ok': True, 'path': '/tmp/repo', 'project': 'shop', 'branch': 'dev'}
        run = {
            'conclusion': 'failure', 'url': 'https://github.com/o/r/actions/runs/1', 'headSha': self.HEAD,
            'databaseId': 1, 'displayTitle': 'CI', 'workflowName': 'CI', 'workflowDatabaseId': 11,
            'updatedAt': '2026-12-01T04:00:00Z', 'event': 'push',
        }
        unrelated = {'conclusion': 'success', 'databaseId': 2, 'workflowName': 'Free runners for CI',
                     'workflowDatabaseId': 22, 'event': 'push'}
        runs = [
            {'conclusion': 'failure', 'databaseId': 4, 'workflowName': 'Release',
             'workflowDatabaseId': 44, 'event': 'workflow_dispatch'},
            {'conclusion': 'failure', 'databaseId': 3, 'workflowName': 'Nightly',
             'workflowDatabaseId': 33, 'event': 'schedule'},
            unrelated, run,
        ]

        def gh(*args, optional=True):
            if args[:2] != ('run', 'list'):
                return '[]'
            if '--event' in args:
                event = args[args.index('--event') + 1]
                return json.dumps([run for run in runs if run['event'] == event])
            return json.dumps(runs)

        with patch.object(symptoms.folders, 'open_projects', return_value=[project]), \
             patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, 'github_repo', return_value='o/r'), \
             patch('imprint.dispatch.guards.project_base', return_value='dev'), \
             patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
             patch('imprint.dispatch.git.run', return_value='git@github.com:o/r.git'), \
             patch.object(symptoms, '_ci_head', return_value=self.HEAD), \
             patch.object(symptoms.prs, '_gh', side_effect=gh):
            found = [s for s in symptoms.compute('default') if s['kind'] == symptoms.CI_FAILED]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['title'], 'CI')
        self.assertIn('failed', found[0]['facts'])

    def test_same_github_repository_aliases_use_one_authenticated_head_and_ci_query(self):
        projects = [{'ok': True, 'path': '/tmp/first', 'project': 'first'},
                    {'ok': True, 'path': '/tmp/second', 'project': 'second'}]
        failed = {'conclusion': 'failure', 'workflowDatabaseId': 11, 'headSha': self.HEAD}

        def git_call(path, *args):
            self.assertEqual(args, ('remote', 'get-url', 'origin'))
            return 'git@github.com:' + ('ORG/repo' if path.endswith('/first') else 'org/repo') + '.git'

        with patch.object(symptoms.folders, 'open_projects', return_value=projects), \
                patch.object(symptoms.prs, 'available', return_value=True), \
                patch.object(symptoms.pr_ci, 'check'), patch.object(symptoms.releases, 'check'), \
                patch('imprint.dispatch.guards.project_base', return_value='release/dev'), \
                patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
                patch('imprint.dispatch.git.run', side_effect=git_call), \
                patch.object(symptoms.prs, '_gh', side_effect=[self.HEAD, json.dumps([failed])]) as gh:
            [row] = symptoms._ci_failed('default', now=time.time())
        self.assertIn('org/repo:release/dev', row['id'])
        self.assertEqual(gh.call_count, 2)
        self.assertEqual(gh.call_args_list[0].args, ('api', 'repos/org/repo/branches/release%2Fdev',
                                                      '--jq', '.commit.sha'))
        self.assertTrue(all(call.kwargs['optional'] for call in gh.call_args_list))

    def test_a_green_ci_run_clears_the_symptom(self):
        project = {'ok': True, 'path': '/tmp/repo', 'project': 'shop', 'branch': 'dev'}
        with patch.object(symptoms.folders, 'open_projects', return_value=[project]), \
             patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, 'github_repo', return_value='o/r'), \
             patch('imprint.dispatch.guards.project_base', return_value='dev'), \
             patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
             patch('imprint.dispatch.git.run', return_value='git@github.com:o/r.git'), \
             patch.object(symptoms, '_ci_head', return_value=self.HEAD), \
             patch.object(symptoms, '_ci_answer', return_value={11: {'conclusion': 'success', 'databaseId': 2}}):
            self.assertEqual(
                [s for s in symptoms.compute('default') if s['kind'] == symptoms.CI_FAILED], [])

    def test_cancelled_and_skipped_runs_neither_create_nor_clear_a_ci_answer(self):
        failed = {'conclusion': 'failure', 'databaseId': 3, 'workflowDatabaseId': 11, 'headSha': self.HEAD}
        cancelled = {**failed, 'conclusion': 'cancelled', 'databaseId': 4}
        skipped = {**failed, 'conclusion': 'skipped', 'databaseId': 5}
        succeeded = {**failed, 'conclusion': 'success', 'databaseId': 6}
        with patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, '_gh') as gh:
            gh.return_value = json.dumps([skipped, cancelled])
            self.assertEqual(symptoms._ci_answer('o/r', 'dev', self.HEAD), {})
            gh.return_value = json.dumps([skipped, cancelled, failed])
            self.assertEqual(symptoms._ci_answer('o/r', 'dev', self.HEAD, refresh=True), {11: failed})
            gh.return_value = json.dumps([skipped, cancelled])
            self.assertEqual(symptoms._ci_answer('o/r', 'dev', self.HEAD, refresh=True), {11: failed})
            gh.return_value = json.dumps([succeeded, skipped, cancelled, failed])
            self.assertEqual(symptoms._ci_answer('o/r', 'dev', self.HEAD, refresh=True), {11: succeeded})



    def test_old_head_workflows_are_ignored_and_failure_conclusions_are_grouped(self):
        old = 'b' * 40
        runs = [{'workflowDatabaseId': 90, 'workflowName': 'Retired', 'headSha': old, 'conclusion': 'failure'}]
        for number, result in enumerate(('failure', 'timed_out', 'startup_failure', 'action_required'), 91):
            runs.append({'workflowDatabaseId': number, 'workflowName': result, 'headSha': self.HEAD,
                         'conclusion': result, 'databaseId': number})
        with patch.object(symptoms.prs, 'available', return_value=True), \
                patch.object(symptoms.prs, '_gh', return_value=json.dumps(runs)):
            answer = symptoms._ci_answer('o/r', 'dev', self.HEAD)
        self.assertEqual(len(answer), 4)
        findings = [('shop', 'o/r', 'dev', run) for run in answer.values()]
        with patch.object(symptoms, '_ci_runs', return_value=findings):
            [row] = symptoms._ci_failed('default', now=time.time())
        self.assertTrue(row['id'].endswith(self.HEAD))
        self.assertNotIn('Retired', row['facts'])
        with patch.object(symptoms, '_ci_runs', return_value=findings[:1]):
            [earlier] = symptoms._ci_failed('default', now=time.time())
        self.assertNotEqual(row['facts'], earlier['facts'])
        self.assertEqual(mending.attempt_key(row), mending.attempt_key(earlier))
        for result in ('failure', 'timed_out', 'startup_failure', 'action_required'):
            self.assertIn(result, row['facts'])


class CiInNeedsYouTests(BoardCase):
    def test_needs_you_shows_what_the_last_check_found_and_never_asks_gh(self):
        """Needs you answers in about a second (T-9chy8): no gh or git for CI there."""
        project = {'ok': True, 'path': '/tmp/repo', 'project': 'shop', 'branch': 'dev'}
        failed = {'conclusion': 'failure', 'headSha': 'a' * 40, 'databaseId': 3, 'workflowName': 'ci',
                  'updatedAt': '2026-12-01T04:00:00Z'}
        with patch.object(symptoms.prs, '_gh', side_effect=AssertionError('Needs you asked gh')), \
             patch.object(symptoms.folders, 'open_projects', side_effect=AssertionError('Needs you read projects')):
            self.assertEqual(symptoms.needs_you_rows('default'), [])  # nothing found yet: nothing asked
        with patch.object(symptoms.folders, 'open_projects', return_value=[project]), \
             patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, 'github_repo', return_value='o/r'), \
             patch('imprint.dispatch.guards.project_base', return_value='dev'), \
             patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
             patch('imprint.dispatch.git.run', return_value='git@github.com:o/r.git'), \
             patch.object(symptoms, '_ci_head', return_value='a' * 40), \
             patch.object(symptoms, '_ci_answer', return_value={11: failed}):
            self.assertTrue([s for s in symptoms.compute('default') if s['kind'] == symptoms.CI_FAILED])
        with patch.object(symptoms.prs, '_gh', side_effect=AssertionError('Needs you asked gh')), \
             patch.object(symptoms.folders, 'open_projects', side_effect=AssertionError('Needs you read projects')):
            rows = symptoms.needs_you_rows('default')
        self.assertEqual([r['symptom'] for r in rows], [symptoms.CI_FAILED])

    def test_the_strip_checks_ci_in_the_background_and_shows_the_last_answer(self):
        failed = ('shop', 'o/r', 'dev', {'conclusion': 'failure', 'headSha': 'a' * 40, 'databaseId': 4, 'workflowName': 'ci'})
        checked = threading.Event()

        def check(workspace):
            symptoms._ci_found[workspace] = (time.monotonic(), [failed])
            checked.set()
            return [failed]
        with patch.object(symptoms, '_check_ci', side_effect=check) as ask:
            self.assertEqual(symptoms.compute('default', ci=symptoms.SOON), [])  # nothing yet: not waited for
            self.assertTrue(checked.wait(5))
            self.assertEqual([s['kind'] for s in symptoms.compute('default', ci=symptoms.SOON)],
                             [symptoms.CI_FAILED])
            self.assertEqual(ask.call_count, 1)  # fresh for CI_TTL: no second check


class SurfacesTests(BoardCase):
    def setUp(self):
        super().setUp()
        patcher = patch('imprint.agents_live.live', return_value={'agents': []})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_status_and_needs_you_show_symptoms_with_mend_off(self):
        self.assertEqual(store.roles('default'), set())
        no_check = patch.object(symptoms, '_check_soon')  # the strip's background CI check
        no_check.start()
        self.addCleanup(no_check.stop)
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 40 * 60)
        with patch.object(status, 'folders') as folders_mod, \
             patch.object(status.loop, 'reviews', return_value=[]), \
             patch.object(status.loop, 'candidates', return_value=[]), \
             patch.object(status.loop, 'handbacks', return_value=[]), \
             patch.object(status.loop, 'refinements', return_value=[]), \
             patch.object(status, '_landings', return_value=([], [])), \
             patch.object(status.setup, 'status', return_value=[]), \
             patch.object(status.clients, 'listing', return_value=[]), \
             patch.object(status.folders, 'distributions', return_value=[]), \
             patch.object(status.landing, 'paused', return_value=[]):
            folders_mod.open_projects.return_value = []
            shown = status.status('default', projects=False)
        self.assertTrue(any(s['kind'] == symptoms.PASS_OVER for s in shown['symptoms']))
        rows = needs_you.rows('default')['rows']
        self.assertTrue(any(r['kind'] == 'symptom' for r in rows))

    def test_cli_status_shows_each_symptoms_age(self):
        from imprint import cli_tasks
        now = time.time()
        self._seed_pass_over(self.task, 'waiting for T-other to reach dev', since=now - 45 * 60)
        shown = {'workspace': 'default', 'roles': [], 'server': True, 'on': False, 'held': None,
                 'autonomy': 'ready', 'devices': [], 'clients': [], 'running': [], 'next': [],
                 'recent': [], 'symptoms': symptoms.compute('default', now=now)}
        text = cli_tasks._dispatch_status_text(shown)
        line = next(line for line in text.splitlines() if line.startswith(f'  {self.task}:'))
        self.assertIn('waiting for T-other to reach dev', line)
        self.assertIn('for 45 min, since ' + time.strftime('%H:%M', time.localtime(now - 45 * 60)), line)
        self.assertEqual(cli_tasks._age(30), 'under a minute')
        self.assertEqual(cli_tasks._age(3 * 3600 + 5 * 60), '3 h 5 min')
        self.assertEqual(cli_tasks._age(2 * 86400 + 3600), '2 d 1 h')
