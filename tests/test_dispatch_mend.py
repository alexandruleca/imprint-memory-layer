"""Mend role: starts a mending that diagnoses a symptom (Mend 2 / ADR 0299)."""

import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from imprint import tasks
from imprint.dispatch import dispatched, loop, mending, status, store, symptoms

from test_dispatch_loop import LoopCase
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
        # Facts change (new since / id): due again.
        mending.forget_attempt(symptom['id'])
        self.dispatcher._clear_pass_over(('default', self.task))
        later = time.time()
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
