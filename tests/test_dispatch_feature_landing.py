"""A reviewed Task joins the shared branch before the Feature lands (ADR 0453)."""
from contextlib import redirect_stdout
from io import StringIO
import os
from unittest.mock import patch

from imprint import cli_tasks, landing, tasks, tasks_tool
from imprint.dispatch import deploy, dispatched, git, guards, pr_landing, store
from test_dispatch_deploy import DeployCase, _git


class FeatureLandingTests(DeployCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}))
        self.feature = tasks.create('Shop launch', project='shop', kind='feature')['id']
        self.branch = f'feature/{self.feature[2:]}-shop-launch'
        tasks.link(self.task, feature=self.feature)
        _git(self.other, 'config', 'user.name', 'Device B')
        _git(self.other, 'config', 'user.email', 'b@example.test')
        landing.reset()
        self.addCleanup(landing.reset)

    def test_passed_review_lands_on_feature_even_when_base_takes_pull_requests(self):
        work = self.passed()
        base = self.remote('dev')
        _git(self.repo, '--git-dir', str(self.bare), 'symbolic-ref', 'HEAD', 'refs/heads/dev')
        self.decline_pushes_to_dev()
        with patch.object(pr_landing, 'land') as opened:
            run = self.dispatcher.land()
            opened.assert_not_called()
        self.assertIsNotNone(run)
        self.assertEqual((run['base'], run['outcome']), (self.branch, 'deployed'))
        self.assertEqual(self.remote(self.branch), work['commit'])
        self.assertEqual(self.remote('dev'), base)
        self.assertEqual(self.ids(), [])

    def test_person_done_clears_only_siblings_until_the_feature_reaches_dev(self):
        sibling = tasks.create('Sibling', project='shop', status='ready', feature=self.feature,
                               blockers=[self.task], acceptance=['ok'])['id']
        other = tasks.create('Other', project='shop', kind='feature')['id']
        outside = tasks.create('Outside', project='shop', status='ready', feature=other,
                               blockers=[self.task], acceptance=['ok'])['id']
        solo = tasks.create('Standalone', project='shop', status='ready', blockers=[self.task],
                            acceptance=['ok'])['id']
        work = self.person_done()
        self.assertEqual(tasks.frontier(self.feature), [])
        self.assertIsNotNone(self.dispatcher.land())
        self.assertEqual([s['id'] for s in tasks.frontier(self.feature)], [sibling])
        self.assertEqual(deploy.unlanded(tasks.get(sibling), 'default'), [])
        for task in (outside, solo):
            self.assertEqual(guards.unlanded_blockers(tasks.get(task), 'default'), [self.task])
            self.assertEqual(deploy.unlanded(tasks.get(task), 'default'), [self.task])
        self.assertEqual(dispatched.run(sibling)['outcome'], 'review')
        self.assertEqual(guards.branch_origin(sibling, 'default'), (self.branch, work['commit']))
        _git(self.repo, 'push', 'origin', f'{work["commit"]}:refs/heads/dev')
        tasks.feature_branches.record(self.feature, 'shop', landing='landed')
        for task in (outside, solo):
            self.assertEqual(guards.unlanded_blockers(tasks.get(task), 'default'), [])
            self.assertEqual(deploy.unlanded(tasks.get(task), 'default'), [])

    def test_board_waits_for_the_feature_once_and_does_not_escalate_its_children(self):
        self.person_done()
        self.assertIsNotNone(self.dispatcher.land())
        first = self.task
        self.task = tasks.create('Sibling', project='shop', status='ready', feature=self.feature,
                                 acceptance=['ok'])['id']
        self.assertEqual(landing.unlanded_counts(), {})  # unfinished Feature
        with patch.dict(os.environ, {'FAKE_WRITE': '{"another":"sibling"}'}):
            self.person_done()
        self.assertIsNotNone(self.dispatcher.land())
        for task in (first, self.task):
            answer = landing.of(tasks.get(task))
            self.assertFalse(answer['landed'])
            self.assertIn('Feature branch', answer['label'])
            self.assertFalse(landing.waits(answer))
            state = landing.attach([tasks.get(task)])[0]
            self.assertIn('Feature branch', tasks_tool.detail(state))
            self.assertIn(self.branch, tasks_tool.read('get', task=task, workspace='default'))
        for command in (['show', first], ['list', '--status', 'done'], ['board']):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(cli_tasks.main(command), 0)
            self.assertIn('on the Feature branch', output.getvalue())
        self.assertEqual(landing.rows('default'), [])
        self.assertEqual(landing.unlanded_counts()['shop']['count'], 1)
        _git(self.repo, 'push', 'origin', f'{self.remote(self.branch)}:refs/heads/dev')
        tasks.feature_branches.record(self.feature, 'shop', landing='landed')
        self.assertTrue(landing.of(tasks.get(first))['landed'])
        self.assertEqual(landing.unlanded_counts(), {})

    def test_a_later_commit_on_the_task_branch_is_neither_merged_nor_deleted(self):
        work = self.person_done()
        _git(self.other, 'fetch', 'origin', work['branch'])
        _git(self.other, 'checkout', '-qb', 'late', 'FETCH_HEAD')
        _git(self.other, 'commit', '--allow-empty', '-qm', 'After review')
        _git(self.other, 'push', 'origin', f"HEAD:refs/heads/{work['branch']}")
        later = self.remote(work['branch'])
        self.assertNotEqual(later, work['commit'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote(self.branch), work['commit'])
        self.assertEqual(self.remote(work['branch']), later)

    def test_a_task_branch_another_device_removed_first_is_not_called_kept(self):
        """Both devices land the Task at once: the other one merged it and removed its branch."""
        work = self.passed()
        _git(self.other, 'fetch', 'origin')
        _git(self.other, 'push', 'origin', f"{work['commit']}:refs/heads/{self.branch}")
        _git(self.other, 'push', 'origin', '--delete', work['branch'])
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'deployed')
        self.assertIn('already in', run['detail'])
        self.assertNotIn('Kept', run['detail'])

    def test_a_different_feature_cannot_use_its_own_copy_of_the_blocker(self):
        reviewed = self.person_done()['commit']
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        other = tasks.create('Other', project='shop', kind='feature')['id']
        branch = f'feature/{other[2:]}-other'
        tasks.feature_branches.set_mode(other, 'shop', 'branch')
        tasks.feature_branches.record(other, 'shop', branch=branch, base='dev')
        _git(self.repo, 'push', 'origin', f'{reviewed}:refs/heads/{branch}')
        child = tasks.create('Another Task', project='shop', status='ready', feature=other,
                             blockers=[self.task], acceptance=['ok'])['id']
        self.assertEqual(tasks.frontier(other), [])
        self.assertEqual(deploy.unlanded(tasks.get(child), 'default', probe=True), [self.task])
        _git(self.repo, 'push', 'origin', f'{reviewed}:refs/heads/dev')
        self.assertEqual([s['id'] for s in tasks.frontier(other)], [child])

    def test_disabled_then_enabled_rechecks_the_hold_and_never_opens_a_task_pr(self):
        work = self.person_done()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'}):
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(self.ids(), [])
        self.assertEqual(self.ids(), [self.task])
        with patch.object(pr_landing, 'possible', return_value=True), patch.object(pr_landing, 'land') as opened:
            self.assertIsNone(deploy.deploy(tasks.get(self.task), 'default', pr_only=True))
            opened.assert_not_called()
        self.assertEqual(self.remote(self.branch), self.remote('dev'))
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote(self.branch), work['commit'])

    def test_conflict_returns_a_pushed_task_branch_to_review_before_merging(self):
        work = self.passed()
        base = self.remote('dev')
        _git(self.other, 'fetch', 'origin', self.branch)
        _git(self.other, 'checkout', '-qb', 'sibling', 'FETCH_HEAD')
        (self.other / 'done.txt').write_text('someone else\n')
        _git(self.other, 'add', 'done.txt')
        _git(self.other, 'commit', '-qm', 'Sibling')
        _git(self.other, 'push', 'origin', f'HEAD:refs/heads/{self.branch}')
        before = self.remote(self.branch)
        run = self.dispatcher.land()
        self.assertIsNotNone(run)
        self.assertEqual(run['role'], 'landing')
        self.settle()
        result = store.get(run['id'])
        handoff = tasks.handoff(self.task)
        self.assertEqual(handoff['task']['status'], 'review', result)
        self.assertEqual(handoff['branch'], work['branch'])
        self.assertEqual(self.remote(work['branch']), handoff['commit'])
        self.assertTrue(git.is_ancestor(str(self.repo), work['commit'], handoff['commit']))
        self.assertTrue(git.is_ancestor(str(self.repo), before, handoff['commit']))
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote(self.branch), before)
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote(self.branch), handoff['commit'])
        self.assertEqual(self.remote('dev'), base)
