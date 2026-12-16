"""Feature branches are remote shared history, never a local checkout (ADR 0453)."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
import time
from unittest.mock import patch

from imprint import tasks, workspace_policy
from imprint.dispatch import dispatched, folders, git, guards, setup
from test_dispatch_remote import RemoteCase, _git, _refs, _remote_tip


class FeatureWorkTests(RemoteCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}))
        self.feature = tasks.create('Shop launch', project='shop', kind='feature')['id']
        self.branch = f'feature/{self.feature[2:]}-shop-launch'
        tasks.link(self.task, feature=self.feature)
        self.second = tasks.create('More work', project='shop', feature=self.feature,
                                   status='ready', acceptance=['ok'])['id']
        _git(self.other, 'config', 'user.name', 'Device B')
        _git(self.other, 'config', 'user.email', 'b@example.test')

    def test_first_start_uses_remote_not_checkout_and_siblings_see_landed_work(self):
        old = git.run(str(self.repo), 'rev-parse', 'HEAD')
        tip = self.advance('remote', 'new')
        first = self.worked_here()
        self.assertEqual(guards.branch_origin(self.task, 'default'), (self.branch, tip))
        self.assertEqual(_remote_tip(self.bare, self.branch), tip)
        self.assertEqual(tasks.feature_branches.repo_entry(self.feature, 'shop'),
                         {'branch': self.branch, 'base': 'dev', 'mode': 'branch', 'landing': 'open'})
        worked = _remote_tip(self.bare, first['branch'])
        self.assertTrue(worked)
        _git(self.repo, 'push', 'origin', f'{worked}:refs/heads/{self.branch}')
        tasks.edit(self.feature, title='Renamed')
        second = dispatched.run(self.second)
        self.assertEqual(second['outcome'], 'review', second)
        self.assertEqual(guards.branch_origin(self.second, 'default'), (self.branch, worked))
        self.assertEqual(_remote_tip(self.bare, 'dev'), tip)
        self.assertEqual(git.run(str(self.repo), 'rev-parse', 'HEAD'), old)
        standalone = tasks.create('Solo', project='shop', status='ready', acceptance=['ok'])['id']
        self.assertEqual(dispatched.run(standalone)['base'], 'dev')
        self.assertEqual(guards.branch_origin(standalone, 'default'), ('dev', tip))

    def test_two_devices_create_one_remote_branch_even_when_the_title_changes(self):
        from imprint.dispatch import feature_work
        folder = folders.resolve('shop', 'default')
        other = dict(folder, path=str(self.other), git_dir=str(self.other / '.git'))
        tasks.feature_branches.ensure_mode(self.feature, 'shop')
        tasks.edit(self.feature, title='Renamed')
        both = threading.Barrier(2, timeout=60)
        publish = git.push_ref

        def race(path, remote, source, destination, **kwargs):
            self.assertFalse(kwargs)
            both.wait()
            return publish(path, remote, source, destination)

        with patch.object(git, 'push_ref', side_effect=race), ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(feature_work.prepare, where, tasks.get(task), 'default', None)
                       for where, task in ((folder, self.task), (other, self.second))]
            for result in results:
                self.assertEqual(result.result(), (self.branch, _remote_tip(self.bare, 'dev')))
        self.assertEqual(_refs(self.bare, 'refs/heads/feature/'), ['refs/heads/' + self.branch])
        self.assertEqual(tasks.feature_branches.repo_entry(self.feature, 'shop')['branch'], self.branch)

    def test_refresh_creates_a_two_parent_merge_even_when_a_fast_forward_would_work(self):
        self.worked_here()
        old = _remote_tip(self.bare, self.branch)
        new = self.advance('remote', 'new')
        run = dispatched.run(self.second)
        self.assertEqual(run['outcome'], 'review', run)
        merged = _remote_tip(self.bare, self.branch)
        self.assertEqual(git.run(str(self.bare), 'show', '-s', '--format=%P', merged), f'{old} {new}')
        self.assertEqual(guards.branch_origin(self.second, 'default'), (self.branch, merged))

    def test_conflict_leaves_both_branches_alone_and_starts_the_run(self):
        self.worked_here()
        _git(self.repo, 'checkout', '-qb', 'simulate-landing')
        (self.repo / 'README.md').write_text('Feature')
        _git(self.repo, 'commit', '-qam', 'Feature work')
        _git(self.repo, 'push', 'origin', f'HEAD:refs/heads/{self.branch}')
        _git(self.repo, 'checkout', '-q', 'dev')
        old = _remote_tip(self.bare, self.branch)
        new = self.advance('README.md', 'Project')
        run = dispatched.run(self.second)
        self.assertEqual(run['outcome'], 'review', run)
        self.assertEqual(guards.branch_origin(self.second, 'default'), (self.branch, old))
        self.assertEqual(_remote_tip(self.bare, self.branch), old)
        self.assertEqual(_remote_tip(self.bare, 'dev'), new)
        comments = [e['data']['text'] for e in tasks.history(self.feature) if e['kind'] == 'comment']
        self.assertTrue(any(self.branch in c and 'README.md' in c and 'conflict' in c for c in comments), comments)

    def elsewhere(self):
        run = self.worked_here()
        _git(self.repo, 'worktree', 'remove', '--force', run['worktree'])
        workspace_policy.add_root(str(self.other))
        workspace_policy.map_project('shop', str(self.other))
        return run

    def test_review_and_takeover_fetch_both_branches_before_work(self):
        run = self.elsewhere()
        folder = folders.resolve('shop', 'default')
        with patch.object(git, 'fetch_branch', wraps=git.fetch_branch) as fetch:
            self.assertTrue(guards.takeover(tasks.get(self.task), folder, 'default')[0])
            self.assertTrue({run['branch'], self.branch} <= {call.args[2] for call in fetch.call_args_list})
            fetch.reset_mock()
            review = dispatched.run(self.task, role='review')
            self.assertEqual(review['outcome'], 'passed', review)
            self.assertTrue({run['branch'], self.branch} <= {call.args[2] for call in fetch.call_args_list})
            self.assertEqual(review['base'], self.branch)

    def test_missing_feature_ref_is_not_recreated_from_dev_on_takeover(self):
        self.elsewhere()
        _git(self.repo, 'push', 'origin', '--delete', self.branch)
        ok, handoff = guards.takeover(tasks.get(self.task), folders.resolve('shop', 'default'), 'default')
        self.assertFalse(ok)
        self.assertIn("couldn't find remote ref", handoff['fetch_error'])
        self.assertIsNone(_remote_tip(self.bare, self.branch))

    def test_missing_task_ref_gives_gits_reason_even_with_the_commit_here(self):
        run = self.worked_here()
        _git(self.repo, 'push', 'origin', '--delete', run['branch'])
        with self.assertRaisesRegex(git.GitError, "couldn't find remote ref.*" + run['branch']):
            dispatched.start(self.task, role='review')
        self.assertIsNone(tasks.get(self.task)['holder'])

    def test_shared_branch_cannot_replace_the_project_source_or_be_cloned_as_the_base(self):
        remote = 'git@github.com:alex/shop.git'
        self.assertTrue(tasks.record_project_source('shop', remote, 'dev'))
        self.assertFalse(tasks.record_project_source('shop', remote, self.branch))
        source = {'remote': remote, 'base': self.branch}
        tasks.sync_import([{'type': 'setting', 'key': 'project:shop', 'updated_at': time.time() + 1,
                            'value': json.dumps(source)}])
        self.assertEqual(tasks.project_source('shop')['base'], 'dev')
        with self.assertRaisesRegex(RuntimeError, 'cannot be cloned'):
            setup.clone('shop', source, None)
        _git(self.repo, 'checkout', '-qb', self.branch)
        folder = folders.resolve('shop', 'default')
        self.assertEqual(guards.project_base(folder, 'default'), 'dev')
        _git(self.repo, 'branch', '-D', 'dev')
        with self.assertRaisesRegex(ValueError, "a Feature's branch"):
            guards.project_base(folder, 'default')

    def test_a_sibling_wins_the_first_push_so_refresh_merges_again_without_force(self):
        self.worked_here()
        new = self.advance('remote', 'new')
        _git(self.repo, 'checkout', '-qb', 'sibling')
        (self.repo / 'earlier').write_text('Feature work')
        _git(self.repo, 'add', 'earlier')
        _git(self.repo, 'commit', '-qm', 'Sibling')
        sibling = git.run(str(self.repo), 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', 'dev')
        publish = git.push_ref
        pushed = []

        def race(path, remote, source, destination, **kwargs):
            if destination != f'refs/heads/{self.branch}':
                return publish(path, remote, source, destination, **kwargs)
            self.assertFalse(kwargs)
            if not pushed:
                _git(self.repo, 'push', 'origin', f'{sibling}:refs/heads/{self.branch}')
            pushed.append(source)
            return publish(path, remote, source, destination)

        with patch.object(git, 'push_ref', side_effect=race):
            run = dispatched.run(self.second)
        self.assertEqual(run['outcome'], 'review', run)
        self.assertEqual(len(pushed), 2)
        merged = _remote_tip(self.bare, self.branch)
        self.assertEqual(git.run(str(self.bare), 'show', '-s', '--format=%P', merged), f'{sibling} {new}')
        self.assertEqual(guards.branch_origin(self.second, 'default'), (self.branch, merged))
