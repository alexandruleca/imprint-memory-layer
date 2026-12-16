"""Feature branch Board state, setting, grandfathering and Land refusal (ADR 0445)."""

from __future__ import annotations

import io
import os
import tempfile
import time
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from imprint import cli_tasks, config, config_schema, tasks
from imprint.dispatch import deploy, guards
from imprint.tasks.actors import USER


class FeatureBranchesCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': '', 'IMPRINT_DISPATCH_FEATURE_BRANCHES': '',
                                                'IMPRINT_DISPATCH_RUN': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_DISPATCH_FEATURE_BRANCHES', None)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)  # patch.dict puts it back
        # Default off: clear any file value from a previous test process.
        try:
            config_schema.set_value('dispatch.feature_branches', False)
        except Exception:
            pass


class BoardStateTests(FeatureBranchesCase):
    def test_a_feature_carries_branch_state_per_repository(self):
        feature = tasks.create('Ship it', project='shop', kind='feature')['id']
        self.assertNotIn('branches', tasks.get(feature))
        tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship-it', base='dev',
                                      landing='open')
        tasks.feature_branches.set_mode(feature, 'shop', 'branch')
        state = tasks.get(feature)
        self.assertEqual(state['branches']['shop'], {
            'branch': 'feature/abc12-ship-it', 'base': 'dev', 'mode': 'branch', 'landing': 'open',
        })
        # A second repository of the same Feature keeps its own entry.
        tasks.feature_branches.record(feature, 'docs', branch='feature/abc12-ship-it', base='main',
                                      landing='queued')
        tasks.feature_branches.set_mode(feature, 'docs', 'branch')
        state = tasks.get(feature)
        self.assertEqual(state['branches']['shop']['base'], 'dev')
        self.assertEqual(state['branches']['docs']['base'], 'main')
        self.assertEqual(state['branches']['docs']['landing'], 'queued')

    def test_two_devices_changing_different_fields_merge_to_the_same_state(self):
        feature = tasks.create('Ship it', project='shop', kind='feature')['id']
        created = next(e for e in tasks.history(feature) if e['kind'] == 'created')
        uid = created['task']
        now = time.time()

        def event(hlc_ms: int, actor: str, fields: dict) -> dict:
            return {
                'type': 'event', 'id': uuid.uuid4().hex, 'task': uid, 'kind': 'edited',
                'hlc': f'{hlc_ms:013d}.0000', 'device': 'device-b' if actor == 'user' else 'device-c',
                'actor': actor, 'session': None if actor == 'user' else 'conversation:b1',
                'agent': None if actor == 'user' else 'quill', 'client': None if actor == 'user' else 'codex',
                'recorded_at': now, 'data': {'branches': {'shop': fields}},
            }

        # Device B (person) pauses; device C records the branch and landing. Both apply.
        tasks.sync_import([
            event(int(now * 1000), 'user', {'paused': True, 'mode': 'branch'}),
            event(int(now * 1000) + 1, 'agent', {
                'branch': 'feature/abc12-ship-it', 'base': 'dev', 'landing': 'review',
            }),
        ])
        entry = tasks.get(feature)['branches']['shop']
        self.assertEqual(entry, {
            'paused': True, 'mode': 'branch',
            'branch': 'feature/abc12-ship-it', 'base': 'dev', 'landing': 'review',
        })
        # An agent cannot pause or change mode through a synced edit.
        tasks.sync_import([event(int(now * 1000) + 2, 'agent', {'paused': False, 'mode': 'per-task'})])
        entry = tasks.get(feature)['branches']['shop']
        self.assertIs(entry['paused'], True)
        self.assertEqual(entry['mode'], 'branch')


class SettingAndGrandfatherTests(FeatureBranchesCase):
    def test_setting_is_off_by_default(self):
        self.assertFalse(tasks.feature_branches.enabled())
        feature = tasks.create('Old work', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                             feature=feature)['id']
        tasks.move(child, 'in_progress', actor=USER)
        # Off: inferred mode is per-task, so Land is not blocked.
        self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'per-task')
        self.assertFalse(tasks.feature_branches.blocks_task_landing(tasks.get(child)))

    def test_a_started_feature_keeps_per_task_when_the_setting_turns_on(self):
        feature = tasks.create('Already going', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                             feature=feature)['id']
        tasks.move(child, 'in_progress', actor=USER)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            self.assertTrue(tasks.feature_branches.enabled())
            self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'per-task')
            tasks.feature_branches.ensure_mode(feature, 'shop')
            self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'per-task')
            self.assertFalse(tasks.feature_branches.blocks_task_landing(tasks.get(child)))

    def test_a_feature_that_starts_afterwards_gets_a_branch(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            feature = tasks.create('Fresh', project='shop', kind='feature')['id']
            tasks.create('Part', project='shop', status='ready', acceptance=['ok'], feature=feature)
            self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'branch')
            tasks.feature_branches.ensure_mode(feature, 'shop')
            self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'branch')


class CliTests(FeatureBranchesCase):
    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), patch('sys.stderr', err):
            code = cli_tasks.main(['branches', *args])
        return code, out.getvalue() + err.getvalue()

    def test_the_person_opts_out_and_pauses_and_a_dispatched_session_is_refused(self):
        feature = tasks.create('Ship it', project='shop', kind='feature')['id']
        tasks.create('Part', project='shop', status='ready', acceptance=['ok'], feature=feature)
        code, text = self.cli(feature, 'opt-out')
        self.assertEqual(code, 0, text)
        self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'per-task')
        code, text = self.cli(feature, 'pause')
        self.assertEqual(code, 0, text)
        self.assertIs(tasks.get(feature)['branches']['shop']['paused'], True)
        code, text = self.cli(feature, 'resume')
        self.assertEqual(code, 0, text)
        self.assertIs(tasks.get(feature)['branches']['shop']['paused'], False)
        code, text = self.cli(feature, 'branch')
        self.assertEqual(code, 0, text)
        self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'branch')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            code, text = self.cli(feature, 'opt-out')
        self.assertEqual(code, 1)
        self.assertIn('refused inside a Dispatched session', text)
        self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'branch')

    def test_an_agent_cannot_opt_out_or_pause(self):
        feature = tasks.create('Ship it', project='shop', kind='feature')['id']
        agent = tasks.agent('conversation:a1', client='claude-code')
        with self.assertRaises(PermissionError):
            tasks.feature_branches.set_mode(feature, 'shop', 'per-task', actor=agent)
        with self.assertRaises(PermissionError):
            tasks.feature_branches.set_paused(feature, 'shop', True, actor=agent)


class LandRefusalTests(FeatureBranchesCase):
    def test_land_never_merges_a_branched_features_task_onto_the_project_base(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            feature = tasks.create('Ship it', project='shop', kind='feature')['id']
            child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                                 feature=feature)['id']
            tasks.feature_branches.set_mode(feature, 'shop', 'branch')
            tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship-it', base='dev')
            # Person Done with a checkpoint: Land would otherwise try the project base.
            agent = tasks.agent('conversation:w1', client='claude-code')
            tasks.claim(child, actor=agent)
            tasks.checkpoint(child, text='done', next_step='review', branch=f'task/{child[2:]}-part',
                             commit='a' * 40, actor=agent)
            tasks.move(child, 'done', actor=USER)
            state = tasks.get(child)
            self.assertTrue(tasks.feature_branches.blocks_task_landing(state))
            folder = {'ok': True, 'path': '/tmp/shop', 'project': 'shop', 'branch': 'dev'}
            with patch.object(deploy.folders, 'resolve', return_value=folder), \
                    patch.object(guards, 'recorded_base', return_value='dev'), \
                    patch.object(guards, 'project_base', return_value='dev'), \
                    patch.object(guards, 'remote_of', return_value='origin'), \
                    patch.object(deploy.git, 'fetch_branch'), \
                    patch.object(deploy.git, 'result', return_value=(0, '', '')):
                self.assertIsNone(deploy.deploy(state, 'default'))
            said = [e for e in tasks.history(child)
                    if e['kind'] == 'comment' and deploy.FEATURE_LANDS in e['data'].get('text', '')]
            self.assertEqual(len(said), 1)

    def test_a_feature_branch_recorded_as_base_never_lands_on_the_project_base(self):
        """Older-device story: recorded base is feature/… so Land never targets the project base."""
        feature = tasks.create('Ship it', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                             feature=feature)['id']
        agent = tasks.agent('conversation:w1', client='claude-code')
        tasks.claim(child, actor=agent)
        tasks.checkpoint(child, text='done', next_step='review', branch=f'task/{child[2:]}-part',
                         commit='b' * 40, actor=agent)
        tasks.move(child, 'done', actor=USER)
        state = tasks.get(child)
        folder = {'ok': True, 'path': '/tmp/shop', 'project': 'shop', 'branch': 'dev'}
        with patch.object(deploy.folders, 'resolve', return_value=folder), \
                patch.object(guards, 'recorded_base', return_value='feature/abc12-ship-it'), \
                patch.object(guards, 'project_base', return_value='dev') as project_base, \
                patch.object(guards, 'remote_of', return_value='origin'):
            self.assertIsNone(deploy.deploy(state, 'default'))
            project_base.assert_not_called()
        said = [e for e in tasks.history(child)
                if e['kind'] == 'comment' and deploy.FEATURE_LANDS in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        self.assertIsNone(deploy._target(state, 'default'))


class GuardsTests(FeatureBranchesCase):
    def test_a_feature_branch_is_never_a_project_base(self):
        self.assertTrue(guards.is_feature_branch('feature/abc12-ship-it'))
        self.assertFalse(tasks.work._project_base('feature/abc12-ship-it'))
        self.assertFalse(tasks.work._project_base('task/abc12-part'))
        self.assertEqual(tasks.work._project_base('dev'), 'dev')


if __name__ == '__main__':
    unittest.main()
