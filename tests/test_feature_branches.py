"""Feature branch Board state, setting, grandfathering and Land refusal (ADR 0453)."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, cli_tasks, config, tasks
from imprint.dispatch import deploy, guards
from imprint.tasks import state as projection, store
from imprint.tasks.actors import SYSTEM, USER
from test_dispatch_features import FeatureSwitchCase


class FeatureBranchesCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(agent_activity.close)  # Windows removes no file that is open
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': '', 'IMPRINT_DISPATCH_FEATURE_BRANCHES': '',
                                                'IMPRINT_DISPATCH_RUN': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_DISPATCH_FEATURE_BRANCHES', None)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)  # patch.dict puts it back


def exported(workspace='default'):
    return tasks.sync_export(list(tasks.sync_manifest(workspace)), workspace)


class FirstStartTests(FeatureSwitchCase):
    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_work_persists_mode_before_claim_and_waits_for_a_compatible_base(self):
        tasks.move(self.task, 'backlog')
        tasks.dispatch_feature(self.feature, True)
        self.dispatcher.dispatch()
        self.settle()
        self.assertEqual(tasks.get(self.feature)['branches']['shop']['mode'], 'branch')
        self.assertFalse(self.record.exists())
        self.assertIsNone(guards.recorded_base(self.first, 'default'))
        self.assertIsNone(tasks.get(self.first)['holder'])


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
        config.register_workspace('peer')
        tasks.sync_import(exported(), 'peer')
        tasks.feature_branches.pause(feature, 'shop')
        tasks.feature_branches.set_mode(feature, 'shop', 'branch')
        actor = tasks.agent('conversation:b1', name='quill', client='codex', device='device-b')
        tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship-it', base='dev',
                                      landing='review', actor=actor, workspace='peer')
        left, right = exported(), exported('peer')
        tasks.sync_import(right)
        tasks.sync_import(left, 'peer')
        entry = tasks.get(feature)['branches']['shop']
        self.assertEqual(entry, tasks.get(feature, 'peer')['branches']['shop'])
        self.assertEqual(entry, {
            'paused': True, 'mode': 'branch',
            'branch': 'feature/abc12-ship-it', 'base': 'dev', 'landing': 'review',
        })
        # A synced edit from an agent cannot change the person's fields.
        last = tasks.history(feature)[-1]
        tasks.sync_import([{**last, 'type': 'event', 'id': uuid.uuid4().hex, 'actor': 'agent',
                            'hlc': f"{int(last['hlc'].split('.')[0]) + 1:013d}.0000", 'session': 'conversation:b1',
                            'data': {'branches': {'shop': {'paused': False, 'mode': 'per-task'}}}}])
        self.assertEqual(tasks.get(feature)['branches']['shop'], entry)


    def test_first_open_refolds_events_a_peer_ignored(self):
        feature = tasks.create('Upgrade', project='shop', kind='feature')['id']
        tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship', base='dev')
        tasks.feature_branches.pause(feature, 'shop')
        tasks.feature_branches.opt_out(feature, 'shop')
        expected = tasks.get(feature)['branches']
        with store._writing(None) as conn:
            conn.execute("UPDATE tasks SET state = json_remove(state, '$.branches')")
            conn.execute('PRAGMA user_version = 1')
        self.assertEqual(tasks.get(feature)['branches'], expected)
        with patch.object(store, '_project', wraps=store._project) as project:
            self.assertEqual(tasks.get(feature)['branches'], expected)
            project.assert_not_called()

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_explicit_choice_beats_a_disconnected_devices_default_in_both_stores(self):
        config.register_workspace('peer')
        feature = tasks.create('Team', project='shop', kind='feature')['id']
        tasks.sync_import(exported(), 'peer')
        tasks.feature_branches.opt_out(feature, 'shop')
        with patch.object(tasks.actors, '_device', return_value='device-b'):
            tasks.feature_branches.ensure_mode(feature, 'shop', workspace='peer')
            tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship', workspace='peer')
        edits = [e for e in tasks.history(feature, 'peer') if e['kind'] == 'edited']
        self.assertEqual(edits[0]['actor'], 'system')
        self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop', workspace='peer'), 'branch')
        left, right = exported(), exported('peer')
        tasks.sync_import(right)
        tasks.sync_import(left, 'peer')
        for workspace in ('default', 'peer'):
            self.assertEqual(tasks.feature_branches.repo_entry(feature, 'shop', workspace=workspace),
                             {'mode': 'per-task', 'branch': 'feature/abc12-ship'})


class SettingAndGrandfatherTests(FeatureBranchesCase):
    def test_a_fresh_feature_uses_a_branch_by_default(self):
        self.assertTrue(tasks.feature_branches.enabled())
        feature = tasks.create('Fresh', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', feature=feature)['id']
        tasks.move(child, 'in_progress', actor=USER)
        self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'branch')
        self.assertFalse(tasks.get(feature)['dispatch'])

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'})
    def test_explicit_off_keeps_per_task_landing(self):
        self.assertFalse(tasks.feature_branches.enabled())
        feature = tasks.create('Old work', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                             feature=feature)['id']
        tasks.move(child, 'in_progress', actor=USER)
        # Off: inferred mode is per-task, so Land is not blocked.
        self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'per-task')
        self.assertFalse(tasks.feature_branches.blocks_task_landing(tasks.get(child)))

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'})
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

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'})
    def test_a_manual_start_still_counts_after_a_move_back_to_ready(self):
        feature = tasks.create('Launch', project='shop', kind='feature')['id']
        child = tasks.create('First', project='shop', feature=feature, acceptance=['ok'])['id']
        tasks.move(child, 'in_progress')
        tasks.move(child, 'ready')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'per-task')
            with self.assertRaisesRegex(ValueError, 'already has started'):
                tasks.feature_branches.set_mode(feature, 'shop', 'branch')
            tasks.claim(child, actor=tasks.agent('conversation:one'))
            self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'per-task')

    def test_a_feature_that_starts_afterwards_gets_a_branch(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            feature = tasks.create('Fresh', project='shop', kind='feature')['id']
            tasks.create('Part', project='shop', status='ready', acceptance=['ok'], feature=feature)
            self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'branch')
            tasks.feature_branches.ensure_mode(feature, 'shop')
            self.assertEqual(tasks.get(feature)['branches']['shop']['mode'], 'branch')


    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_first_claim_sets_the_default_once_even_when_one_repository_opts_out(self):
        feature = tasks.create('Launch', project='shop', kind='feature')['id']
        first = tasks.create('First', project='shop', feature=feature)['id']
        tasks.create('Also', project='api', feature=feature)
        tasks.feature_branches.opt_out(feature, 'shop')
        tasks.claim(first, actor=tasks.agent('conversation:one'))
        self.assertEqual(tasks.get(feature)['branches'], {'shop': {'mode': 'per-task'}, 'api': {'mode': 'branch'}})
        later = tasks.create('Later', project='docs', feature=feature)['id']
        self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'docs'), 'branch')
        tasks.move(later, 'in_progress')
        self.assertEqual(tasks.get(feature)['branches']['docs']['mode'], 'branch')

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_manual_start_keeps_the_same_default_after_a_claim(self):
        feature = tasks.create('Launch', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', feature=feature)['id']
        tasks.move(child, 'in_progress')
        tasks.claim(child, actor=tasks.agent('conversation:one'))
        self.assertEqual(tasks.feature_branches.inferred_mode(feature, 'shop'), 'branch')
        self.assertEqual(len([e for e in tasks.history(feature) if 'branch_default' in e['data']]), 1)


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
        for action in ('opt-out', 'branch', 'pause', 'resume'):
            with self.subTest(action=action), patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
                code, text = self.cli(feature, action)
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
    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_link_and_project_edits_cannot_bring_a_dev_checkpoint_into_a_branched_feature(self):
        feature = tasks.create('Launch', project='shop', kind='feature')['id']
        tasks.feature_branches.set_mode(feature, 'shop', 'branch')
        tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-launch', base='dev')
        tasks.feature_branches.opt_out(feature, 'docs')
        child = tasks.create('Already worked', project='shop')['id']
        agent = tasks.agent('dispatch:worker')
        tasks.claim(child, actor=agent)
        tasks.checkpoint(child, text='Start, made from dev at aaaaaaa.', branch='task/x-part',
                         commit='b' * 40, actor=agent)
        tasks.checkpoint(child, text='Ready for review', actor=agent)
        tasks.move(child, 'review', actor=agent)
        with self.assertRaisesRegex(ValueError, 'Feature branch'):
            tasks.link(child, feature=feature)
        self.assertIsNone(tasks.get(child)['feature'])
        tasks.edit(child, project='docs')
        tasks.link(child, feature=feature)
        with self.assertRaisesRegex(ValueError, 'Feature branch'):
            tasks.edit(child, project='shop')
        self.assertEqual(tasks.get(child)['project'], 'docs')
        self.assertEqual(guards.recorded_base(child, 'default'), 'dev')
        # A Task with no git work can still join the Feature.
        fresh = tasks.create('Fresh', project='shop')['id']
        self.assertEqual(tasks.link(fresh, feature=feature)['feature'], feature)

    def test_land_never_merges_a_branched_features_task_onto_the_project_base(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            feature = tasks.create('Ship it', project='shop', kind='feature')['id']
            child = tasks.create('Part', project='shop', status='ready', acceptance=['ok'],
                                 feature=feature)['id']
            tasks.feature_branches.set_mode(feature, 'shop', 'branch')
            tasks.feature_branches.record(feature, 'shop', branch='feature/abc12-ship-it', base='dev')
            # Person Done with a checkpoint: Land would otherwise try the project base.
            agent = tasks.agent('dispatch:w1', client='claude-code')
            tasks.claim(child, actor=agent)
            tasks.checkpoint(child, text='Start, made from feature/abc12-ship-it at bbbbbbb.', next_step='review', branch=f'task/{child[2:]}-part',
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

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'})
    def test_opt_out_releases_a_project_base_hold_without_touching_the_child(self):
        feature = tasks.create('Ship', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', feature=feature)['id']
        agent = tasks.agent('dispatch:worker')
        tasks.claim(child, actor=agent)
        tasks.checkpoint(child, text='Start, made from dev at aaaaaaa.', branch='task/x-part',
                         commit='b' * 40, actor=agent)
        tasks.move(child, 'done', actor=USER)
        with self.assertRaisesRegex(ValueError, 'already has started'):
            tasks.feature_branches.set_mode(feature, 'shop', 'branch')
        # A previous release allowed an opt-in even with a dev checkpoint.
        event = tasks.history(feature)[0]
        tasks.sync_import([{**event, 'type': 'event', 'id': uuid.uuid4().hex, 'kind': 'edited',
                            'hlc': tasks.history(child)[-1]['hlc'],
                            'data': {'branches': {'shop': {'mode': 'branch'}}}}])
        tasks.comment(child, deploy.FEATURE_LANDS, actor=SYSTEM)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}):
            self.assertEqual(deploy.candidates('default', probe=True), [])
            tasks.feature_branches.opt_out(feature, 'shop')
            self.assertEqual([row['id'] for row in deploy.candidates('default', probe=True)], [child])

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'})
    def test_an_older_peer_uses_the_synced_base_without_reading_branch_fields(self):
        config.register_workspace('peer')
        feature = tasks.create('Ship', project='shop', kind='feature')['id']
        child = tasks.create('Part', project='shop', feature=feature)['id']
        agent = tasks.agent('dispatch:worker')
        tasks.claim(child, actor=agent)
        ref = 'feature/abc12-ship-it'
        tasks.feature_branches.record(feature, 'shop', branch=ref, base='dev')
        for base in ('dev', 'feature/abc12-other'):
            with self.assertRaisesRegex(ValueError, 'Feature branch'):
                tasks.checkpoint(child, text=f'Start, made from {base} at aaaaaaa.', branch='task/x-part',
                                 commit='b' * 40, actor=agent)
        self.assertIsNone(guards.recorded_base(child, 'default'))
        tasks.checkpoint(child, text=f'Start, made from {ref} at aaaaaaa.', branch='task/x-part',
                         commit='b' * 40, actor=agent)
        with self.assertRaisesRegex(ValueError, 'Feature branch'):
            tasks.system_checkpoint(child, 'Repointed the Task base to dev at ' + 'c' * 40 + '.',
                                    branch='task/x-part', commit='b' * 40)
        tasks.move(child, 'done', actor=USER)

        def old_edit(state, event):
            known = {k: v for k, v in event['data'].items() if k in projection._EDITABLE}
            return projection._edited(state, {**event, 'data': known})

        with patch.dict(projection._APPLY, {'edited': old_edit}):
            tasks.sync_import(exported(), 'peer')
        self.assertNotIn('branches', tasks.get(feature, 'peer'))
        # The old Land target rule predates both blocks_task_landing and is_feature_branch.
        target = guards.recorded_base(child, 'peer') or 'dev'
        self.assertEqual(target, ref)
        self.assertFalse(guards.is_task_branch(target))
        self.assertIsNone(deploy._target(tasks.get(child), 'default'))


class GuardsTests(FeatureBranchesCase):
    def test_a_feature_branch_is_never_a_project_base(self):
        self.assertTrue(guards.is_feature_branch('feature/abc12-ship-it'))
        self.assertFalse(tasks.work._project_base('feature/abc12-ship-it'))
        self.assertFalse(tasks.work._project_base('task/abc12-part'))
        self.assertEqual(tasks.work._project_base('dev'), 'dev')
        self.assertFalse(guards.is_feature_branch('feature/search'))
        self.assertEqual(tasks.work._project_base('feature/search'), 'feature/search')
        tasks.record_project_source('shop', 'https://example.org/shop.git', 'feature/search')
        self.assertEqual(tasks.project_source('shop')['base'], 'feature/search')


if __name__ == '__main__':
    unittest.main()
