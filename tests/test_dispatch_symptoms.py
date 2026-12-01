"""Dispatcher symptoms: appear and clear (ADR 0297).

These fixtures avoid a real git init so they run in sandboxes that refuse
writing Git's hooks directory (Cursor CLI's Seatbelt / Landlock).
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, landing, needs_you, tasks, workspace_policy
from imprint.dispatch import loop, status, store, symptoms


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

    def _seed_pass_over(self, task: str, reason: str, *, since: float, workspace: str = 'default'):
        self.dispatcher._pass_over_reasons[(workspace, task)] = ('work', reason, since)
        store.remember_pass_over(workspace, task, 'work', reason, since)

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
        """CLI status runs outside the dashboard process (ADR 0297)."""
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

    def test_a_failure_limit_switch_off_is_a_symptom(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FAILURE_LIMIT': '2'}):
            self._failed_runs(2)
            store.set_roles('default', set())
            found = [s for s in symptoms.compute('default') if s['kind'] == symptoms.SWITCH_OFF]
            self.assertEqual(len(found), 1)
            self.assertIn('Switched itself off', found[0]['facts'])
            store.set_roles('default', {'work'})
            self.assertEqual([s for s in symptoms.compute('default') if s['kind'] == symptoms.SWITCH_OFF], [])


class NotLandedTests(BoardCase):
    def test_done_not_landed_past_the_threshold_is_a_symptom(self):
        self._mark_done()
        since = time.time() - 3 * 3600
        answer = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=since)
        with patch.object(landing, 'refresh', return_value={self.task: answer}):
            found = [s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['task'], self.task)
        self.assertIn('not landed', found[0]['facts'])

    def test_landing_clears_the_not_landed_symptom(self):
        self._mark_done()
        since = time.time() - 3 * 3600
        waiting = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=since)
        with patch.object(landing, 'refresh', return_value={self.task: waiting}):
            self.assertTrue([s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED])
        landed = landing._answer(landed=True, since=since)
        with patch.object(landing, 'refresh', return_value={self.task: landed}):
            self.assertEqual([s for s in symptoms.compute('default') if s['kind'] == symptoms.NOT_LANDED], [])


class DeployConflictTests(BoardCase):
    def test_two_deploy_conflicts_in_the_window_are_a_symptom(self):
        now = time.time()
        for i, at in enumerate((now - 3600, now - 600)):
            store.add({
                'id': f'cfl{i}', 'workspace': 'default', 'task': self.task, 'title': 't',
                'project': 'shop', 'client': 'imprint', 'role': 'land',
                'started_at': at - 1, 'ended_at': at, 'outcome': 'conflict',
                'detail': 'conflicts', 'pid': None,
            })
        found = [s for s in symptoms.compute('default', now=now) if s['kind'] == symptoms.DEPLOY_CONFLICTS]
        self.assertEqual(len(found), 1)
        self.assertIn('deploy conflicts', found[0]['facts'])

    def test_conflicts_outside_the_window_clear(self):
        now = time.time()
        for i, at in enumerate((now - 30 * 3600, now - 25 * 3600)):
            store.add({
                'id': f'old{i}', 'workspace': 'default', 'task': self.task, 'title': 't',
                'project': 'shop', 'client': 'imprint', 'role': 'land',
                'started_at': at - 1, 'ended_at': at, 'outcome': 'conflict',
                'detail': 'conflicts', 'pid': None,
            })
        self.assertEqual(
            [s for s in symptoms.compute('default', now=now) if s['kind'] == symptoms.DEPLOY_CONFLICTS], [])


class CiFailedTests(BoardCase):
    def test_a_failed_finished_ci_run_is_a_symptom(self):
        project = {'ok': True, 'path': '/tmp/repo', 'project': 'shop', 'branch': 'dev'}
        run = {
            'conclusion': 'failure', 'url': 'https://github.com/o/r/actions/runs/1',
            'databaseId': 1, 'displayTitle': 'CI', 'workflowName': 'ci',
            'updatedAt': '2026-12-01T04:00:00Z',
        }
        with patch.object(symptoms.folders, 'open_projects', return_value=[project]), \
             patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, 'github_repo', return_value='o/r'), \
             patch('imprint.dispatch.guards.project_base', return_value='dev'), \
             patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
             patch('imprint.dispatch.git.run', return_value='git@github.com:o/r.git'), \
             patch.object(symptoms, '_ci_answer', return_value=run):
            found = [s for s in symptoms.compute('default') if s['kind'] == symptoms.CI_FAILED]
        self.assertEqual(len(found), 1)
        self.assertIn('failed', found[0]['facts'])

    def test_a_green_ci_run_clears_the_symptom(self):
        project = {'ok': True, 'path': '/tmp/repo', 'project': 'shop', 'branch': 'dev'}
        with patch.object(symptoms.folders, 'open_projects', return_value=[project]), \
             patch.object(symptoms.prs, 'available', return_value=True), \
             patch.object(symptoms.prs, 'github_repo', return_value='o/r'), \
             patch('imprint.dispatch.guards.project_base', return_value='dev'), \
             patch('imprint.dispatch.guards.remote_of', return_value='origin'), \
             patch('imprint.dispatch.git.run', return_value='git@github.com:o/r.git'), \
             patch.object(symptoms, '_ci_answer', return_value={'conclusion': 'success', 'databaseId': 2}):
            self.assertEqual(
                [s for s in symptoms.compute('default') if s['kind'] == symptoms.CI_FAILED], [])


class SurfacesTests(BoardCase):
    def setUp(self):
        super().setUp()
        patcher = patch('imprint.agents_live.live', return_value={'agents': []})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_status_and_needs_you_show_symptoms_with_mend_off(self):
        self.assertEqual(store.roles('default'), set())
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
