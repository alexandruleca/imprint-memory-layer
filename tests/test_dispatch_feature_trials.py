"""Advisory Feature conflicts use published heads, never a working tree."""
import os
from unittest.mock import patch

from imprint import config, tasks, tasks_tool
from imprint.dispatch import deploy, dispatched, feature_trials, folders, git
from imprint.tasks import store
from test_dispatch_deploy import DeployCase, _git, _out


class FeatureTrialTests(DeployCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}))
        _git(self.other, 'config', 'user.name', 'Device B')
        _git(self.other, 'config', 'user.email', 'b@example.test')
        self.folder = folders.resolve('shop')
        self.first = tasks.create('Shop launch', project='shop', kind='feature')['id']
        tasks.link(self.task, feature=self.first)
        self.second, self.peer, self.branch = self.publish('Other', 'other')

    def publish(self, title, content, filename='done.txt'):
        feature = tasks.create(title, project='shop', kind='feature')['id']
        branch = f'feature/{feature[2:]}-work'
        tasks.feature_branches.set_mode(feature, 'shop', 'branch')
        tasks.feature_branches.record(feature, 'shop', branch=branch, base='dev', landing='open')
        task = tasks.create(title + ' work', project='shop', feature=feature)['id']
        _git(self.other, 'checkout', '-qb', branch, 'dev')
        self.change(branch, content, filename)
        tasks.move(task, 'done')
        commit = self.remote(branch)
        deploy._note(task, 'default', 'landed', 'deployed', 'Deployed work.', reviewed=commit, landed=commit)
        return feature, task, branch

    def change(self, branch, content, filename='done.txt'):
        _git(self.other, 'checkout', '-q', branch)
        (self.other / filename).write_text(content, encoding='utf-8')
        _git(self.other, 'add', filename)
        _git(self.other, 'commit', '-qm', 'Task work')
        _git(self.other, 'push', '-q', 'origin', branch)

    def land(self):
        self.person_done()
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'deployed')
        return run['base']

    def test_land_warns_both_features_and_their_next_workers_without_blocking_them(self):
        self.land()
        for feature, peer in ((self.first, self.second), (self.second, self.first)):
            state = tasks.get(feature)
            self.assertEqual(state['status'], 'done')  # the Feature itself still awaits landing
            self.assertEqual(state.get('branch_warnings'), [
                {'project': 'shop', 'feature': peer, 'files': ['done.txt'], 'tasks': sorted([self.task, self.peer])}
            ])
            self.assertIn('done.txt', tasks_tool.detail(state))
            sibling = tasks.create('Follow-up', project='shop', feature=feature, status='ready',
                                   acceptance=['ok'])['id']
            self.assertIn(sibling, [s['id'] for s in tasks.frontier(feature)])
            self.assertEqual(dispatched.run(sibling)['outcome'], 'review')
            prompt = self.recorded()['prompt']
            for word in (peer, self.task, self.peer, 'done.txt'):
                self.assertIn(word, prompt)
        self.assertEqual(self.ids(), [])

    def test_refresh_before_the_prompt_drops_a_warning_cleared_during_preparation(self):
        self.land()
        sibling = tasks.create('Follow-up', project='shop', status='ready', feature=self.first,
                               acceptance=['ok'])['id']
        self.change(self.branch, 'done')
        _git(self.other, 'checkout', '-q', 'dev')
        self.move_base('new.txt', 'new base')
        self.assertTrue(tasks.get(sibling).get('branch_warnings'))
        self.assertEqual(dispatched.run(sibling)['outcome'], 'review')
        self.assertNotIn('branch_warnings', tasks.get(sibling))
        self.assertNotIn('Possible merge conflict', self.recorded()['prompt'])

    def test_trial_writes_no_refs_or_worktree_and_only_changed_pairs_are_retried(self):
        branch = self.land()
        _, _, another = self.publish('Third', 'clean', 'third.txt')
        (self.repo / 'private.txt').write_text('local only', encoding='utf-8')
        _git(self.repo, 'add', 'private.txt')
        (self.repo / 'private.txt').write_text('unstaged', encoding='utf-8')

        def snapshot():
            return (_out('--git-dir', str(self.bare), 'show-ref'), _out('-C', str(self.repo), 'show-ref'),
                    _out('-C', str(self.repo), 'worktree', 'list', '--porcelain'),
                    _out('-C', str(self.repo), 'status', '--porcelain'),
                    _out('-C', str(self.repo), 'diff'), _out('-C', str(self.repo), 'diff', '--cached'))

        with patch.object(feature_trials, '_merge', wraps=feature_trials._merge) as merge:
            before = snapshot()
            feature_trials.check(self.folder, 'default', 'origin', another)
            self.assertEqual(merge.call_count, 2)
            self.assertEqual(snapshot(), before)
            feature_trials.check(self.folder, 'default', 'origin', branch)
            feature_trials.check(self.folder, 'default', 'origin', another)
            self.assertEqual(merge.call_count, 2)
            self.change(self.branch, 'done')
            before = snapshot()
            feature_trials.check(self.folder, 'default', 'origin', self.branch)
            self.assertEqual(merge.call_count, 4)
            self.assertEqual(snapshot(), before)
        for feature in (self.first, self.second):
            self.assertFalse(tasks.get(feature).get('branch_warnings'))

    def test_warnings_sync_and_disappear_when_either_branch_leaves_the_queue(self):
        self.land()
        config.register_workspace('paired')
        tasks.sync_import(tasks.sync_export(list(tasks.sync_manifest())), workspace='paired')
        for feature in (self.first, self.second):
            self.assertTrue(tasks.get(feature, workspace='paired').get('branch_warnings'))
        # A previous release preserved the events without folding the new field.
        with store._writing('paired') as conn:
            conn.execute("UPDATE tasks SET state = json_remove(state, '$._trials')")
            conn.execute('PRAGMA user_version = 2')
        self.assertTrue(tasks.get(self.first, workspace='paired').get('branch_warnings'))
        tasks.feature_branches.record(self.first, 'shop', landing='landed')
        tasks.move(self.second, 'cancelled', workspace='paired')
        for workspace in ('default', 'paired'):
            for feature in (self.first, self.second):
                self.assertFalse(tasks.get(feature, workspace=workspace).get('branch_warnings'))

    def test_a_warning_is_specific_to_the_project_and_opt_out_clears_both_sides(self):
        branch = self.land()
        other = tasks.create('Same Feature, different project', project='docs', feature=self.first)['id']
        self.assertNotIn('branch_warnings', tasks.get(other))
        tasks.feature_branches.pause(self.first, 'shop')
        self.assertTrue(tasks.get(self.first).get('branch_warnings'))
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'}):
            self.assertNotIn('branch_warnings', tasks.get(self.second))
            with patch.object(feature_trials, '_tips') as read:
                feature_trials.check(self.folder, 'default', 'origin', branch)
                read.assert_not_called()
        tasks.feature_branches.opt_out(self.second, 'shop')
        for feature in (self.first, self.second):
            self.assertNotIn('branch_warnings', tasks.get(feature))

    def test_later_work_on_other_files_is_not_named_as_the_cause(self):
        self.change(self.branch, 'unrelated', 'a file.txt')
        task = tasks.create('Different file', project='shop', feature=self.second)['id']
        tasks.move(task, 'done')
        commit = self.remote(self.branch)
        deploy._note(task, 'default', 'second', 'deployed', 'Deployed work.', reviewed=commit, landed=commit)
        self.land()
        self.assertEqual(tasks.get(self.first)['branch_warnings'][0]['tasks'], sorted([self.task, self.peer]))

    def test_failed_probe_is_neither_a_clean_result_nor_a_failed_landing(self):
        with patch.object(feature_trials, '_merge', side_effect=git.GitError('trial unavailable')):
            branch = self.land()
        self.assertFalse(tasks.get(self.first).get('branch_warnings'))
        feature_trials.check(self.folder, 'default', 'origin', branch)
        self.assertTrue(tasks.get(self.first).get('branch_warnings'))
        self.change(self.branch, 'done')
        with patch.object(feature_trials, '_tips', side_effect=git.GitError('offline')):
            feature_trials.check(self.folder, 'default', 'origin', self.branch)
        self.assertTrue(tasks.get(self.first).get('branch_warnings'))
        feature_trials.check(self.folder, 'default', 'origin', self.branch)
        self.assertNotIn('branch_warnings', tasks.get(self.first))
