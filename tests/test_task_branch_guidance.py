"""The branch shown to a manual worker must be the one Land will use."""
import os
import re
from unittest.mock import patch

from imprint import tasks, tasks_tool
from imprint.dispatch import feature_work, git, guards, status
from test_dispatch_remote import RemoteCase, _git, _refs, _remote_tip


class TaskBranchGuidanceTests(RemoteCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}))
        self.actor = tasks.agent('manual:worker', name='Finch', client='codex')
        self.feature = tasks.create('Shop launch', project='shop', kind='feature')['id']
        self.shared = f'feature/{self.feature[2:]}-shop-launch'
        self.work = f'task/{self.task[2:]}-checkout'
        _git(self.repo, 'config', 'user.name', 'Device A')
        _git(self.repo, 'config', 'user.email', 'a@example.test')

    def check_replies(self, branch):
        reply = tasks_tool.change('claim', self.task, actor=self.actor)
        for text in (reply, tasks_tool.change('claim', self.task, actor=self.actor),
                     tasks_tool.read('get', task=self.task), tasks_tool.read('handoff', task=self.task)):
            self.assertIn(f'Start from and land on {branch}.\n', text + '\n')
        return re.search(r'^Start from and land on (\S+)\.$', reply, re.MULTILINE).group(1)

    def test_reopened_work_uses_the_previous_publication_once(self):
        prior = '0123456789abcdef' * 2 + 'a' * 8
        entry = dict(reopened_from=prior)
        expected = f'{self.shared}-{prior[:12]}'
        self.assertEqual(feature_work.branch_name(self.feature, 'default', entry), expected)
        entry['branch'] = expected
        self.assertEqual(feature_work.branch_name(self.feature, 'default', entry), expected)

    def test_project_base_for_standalone_work(self):
        self.check_replies('dev')

    def test_opt_out_uses_the_project_base(self):
        tasks.link(self.task, feature=self.feature)
        tasks.feature_branches.set_mode(self.feature, 'shop', 'per-task')
        self.check_replies('dev')

    def test_manual_agent_uses_the_named_branch_and_the_handoff_keeps_the_work_separate(self):
        tasks.link(self.task, feature=self.feature)
        tasks.feature_branches.set_mode(self.feature, 'shop', 'branch')
        tasks.feature_branches.record(self.feature, 'shop', branch=self.shared, base='dev')
        _git(self.repo, 'switch', '-qc', self.shared)
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'Sibling landed here')
        _git(self.repo, 'push', '-q', 'origin', self.shared)
        _git(self.repo, 'switch', '-q', 'dev')
        _git(self.repo, 'branch', '-D', self.shared)
        before = _refs(self.bare, 'refs/heads/')
        base = self.check_replies(self.shared)
        self.assertEqual(_refs(self.bare, 'refs/heads/'), before)
        _git(self.repo, 'fetch', '-q', 'origin', base)
        _git(self.repo, 'switch', '-qc', self.work, f'origin/{base}')
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'Manual work')
        _git(self.repo, 'push', '-q', 'origin', self.work)
        start = git.run(str(self.repo), 'rev-parse', 'HEAD^')
        self.assertEqual(start, _remote_tip(self.bare, self.shared))
        self.assertNotEqual(start, _remote_tip(self.bare, 'dev'))
        tip = _remote_tip(self.bare, self.work)
        tasks_tool.change('checkpoint', self.task, text='Checked', actor=self.actor, branch=self.work, commit=tip)
        self.assertEqual(guards.branch_origin(self.task, 'default'), (self.shared, start))
        handoff = tasks_tool.read('handoff', task=self.task)
        self.assertIn(f'Start from and land on {self.shared}', handoff)
        self.assertIn(f'Work: {self.work} @ {tip}', handoff)

    def test_first_manual_worker_starts_the_missing_shared_branch_from_the_project(self):
        tasks.link(self.task, feature=self.feature)
        base = self.check_replies(self.shared)
        self.assertIn('Create it from dev', tasks_tool.read('get', task=self.task))
        self.assertFalse(_refs(self.bare, 'refs/heads/feature/'))
        _git(self.repo, 'push', '-q', 'origin', f'origin/dev:refs/heads/{base}')
        _git(self.repo, 'switch', '-qc', self.work, f'origin/{base}')
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'First work')
        _git(self.repo, 'push', '-q', 'origin', self.work)
        tip = _remote_tip(self.bare, self.work)
        tasks_tool.change('checkpoint', self.task, text='Checked', actor=self.actor, branch=self.work, commit=tip)
        self.assertEqual(tasks.get(self.task)['feature_branch']['branch'], base)
        self.assertEqual(guards.recorded_base(self.task, 'default'), base)
        self.assertNotIn('Create it from', tasks_tool.read('get', task=self.task))

        # Follow the manual merge instructions. Land should recognise that merge on
        # the shared ref without changing the project's base.
        dev = _remote_tip(self.bare, 'dev')
        _git(self.repo, 'switch', '-q', '--detach', f'origin/{base}')
        _git(self.repo, 'merge', '--no-ff', '-m', f'Merge {self.work} ({self.task})', self.work)
        _git(self.repo, 'push', '-q', 'origin', f'HEAD:refs/heads/{base}')
        merge = _remote_tip(self.bare, base)
        tasks_tool.change('checkpoint', self.task, text='Merged', actor=self.actor, branch=base, commit=merge)
        tasks.move(self.task, 'done', actor=tasks.USER)
        status.set_roles('default', {'land'})
        run = self.dispatcher.land()
        self.assertEqual((run['base'], run['outcome']), (base, 'deployed'))
        self.assertEqual(tasks.get(self.task)['landing_commit']['commit'], merge)
        self.assertEqual(_remote_tip(self.bare, 'dev'), dev)

    def test_the_project_remote_can_track_a_different_branch_name(self):
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev:integration')
        self.check_replies('integration')

    def test_a_missing_mapping_uses_the_project_source_and_never_guesses_main(self):
        with patch('imprint.dispatch.folders.resolve', return_value={'ok': False}):
            self.assertIn('Base branch unknown', tasks_tool.read('get', task=self.task))
            tasks.record_project_source('shop', 'https://github.com/example/shop.git', 'stable')
            self.check_replies('stable')

    def test_first_checkpoint_refuses_an_unpublished_branch(self):
        tasks.link(self.task, feature=self.feature)
        base = self.check_replies(self.shared)
        _git(self.repo, 'push', '-q', 'origin', f'origin/dev:refs/heads/{base}')
        _git(self.repo, 'switch', '-qc', self.work, f'origin/{base}')
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'Only here')
        with self.assertRaisesRegex(ValueError, 'Feature branch'):
            tasks_tool.change('checkpoint', self.task, text='Local', actor=self.actor, branch=self.work,
                              commit=git.run(str(self.repo), 'rev-parse', 'HEAD'))
        self.assertFalse(tasks.get(self.task).get('feature_branch'))
        self.assertIsNone(guards.recorded_base(self.task, 'default'))

    def test_a_task_made_on_dev_cannot_claim_a_siblings_feature_base(self):
        tasks.link(self.task, feature=self.feature)
        tasks.feature_branches.set_mode(self.feature, 'shop', 'branch')
        tasks.feature_branches.record(self.feature, 'shop', branch=self.shared, base='dev')
        _git(self.repo, 'switch', '-qc', self.shared)
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'Sibling')
        _git(self.repo, 'push', '-q', 'origin', self.shared)
        _git(self.repo, 'switch', '-qc', self.work, 'dev')
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'Wrong base')
        _git(self.repo, 'push', '-q', 'origin', self.work)
        tasks_tool.change('claim', self.task, actor=self.actor)
        with self.assertRaisesRegex(ValueError, 'Feature branch'):
            tasks_tool.change('checkpoint', self.task, text='Wrong', actor=self.actor,
                              branch=self.work, commit=_remote_tip(self.bare, self.work))
        self.assertIsNone(guards.recorded_base(self.task, 'default'))
