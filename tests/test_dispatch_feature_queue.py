"""Serialized Feature publication against throwaway remote branches."""
from unittest.mock import patch

import os

from imprint import config_schema, landing, needs_you, tasks
from imprint.dispatch import feature_ci, git, store
from test_dispatch_feature_review import CombinedCase
from test_dispatch_run import _git


class FeatureQueueTests(CombinedCase):
    def queued(self):
        head = self.merged()
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.entry()['landing'], 'queued')
        return head

    def test_one_merge_marks_every_task_and_removes_only_the_published_refs(self):
        before = self.remote('dev')
        head = self.queued()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        merge = self.remote('dev')
        self.assertEqual(git.run(str(self.repo), 'rev-list', '--parents', '-1', merge).split(),
                         [merge, before, head])
        self.assertEqual(self.entry()['landing'], 'landed')
        for uid in (self.task, self.feature):
            self.assertEqual(tasks.get(uid)['landing_commit']['commit'], merge)
        self.assertFalse(git.remote_tip(str(self.repo), 'origin', self.branch))
        self.assertTrue(landing.of(tasks.get(self.task), workspace='default')['landed'])
        self.assertIsNone(self.dispatcher.land())

    def test_a_paused_branch_tracks_dev_and_needs_a_fresh_verdict_after_resume(self):
        head = self.queued()
        tasks.feature_branches.pause(self.feature, 'shop')
        latest = self.move_base('other.txt', 'new')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), latest)
        fresh = self.remote(self.branch)
        self.assertNotEqual(head, fresh)
        self.assertTrue(git.is_ancestor(str(self.repo), latest, fresh))
        tasks.feature_branches.resume(self.feature, 'shop')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_only_a_listed_default_can_receive_a_feature(self):
        before = self.remote('dev')
        self.queued()
        _git(self.repo, '--git-dir', str(self.bare), 'symbolic-ref', 'HEAD', 'refs/heads/dev')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), before)
        config_schema.set_value('dispatch.deploy_branches', 'dev')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_a_new_push_while_building_the_merge_cannot_be_overwritten(self):
        self.queued()
        push = git.push_ref

        def race(path, remote, source, destination, **kwargs):
            if destination == 'refs/heads/dev':
                self.assertNotIn('expected', kwargs)
                self.advance = self.move_base('from-peer.txt', 'from a paired device')
            return push(path, remote, source, destination, **kwargs)

        with patch.object(git, 'push_ref', side_effect=race):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), self.advance)
        self.assertNotEqual(self.entry()['landing'], 'landed')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.entry()['landing'], 'review')

    def test_conflict_repairs_the_feature_then_returns_for_combined_review(self):
        old = self.queued()
        latest = self.move_base('done.txt', 'The base changed this too')
        run = self.dispatcher.land()
        self.assertIsNotNone(run)
        self.assertEqual(run['role'], 'landing')
        self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'prepared', store.get(run['id'])['detail'])
        resolved = self.remote(self.branch)
        self.assertEqual(self.remote('dev'), latest)
        self.assertTrue(all(git.is_ancestor(str(self.repo), parent, resolved) for parent in (latest, old)))
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.entry()['landing'], 'review')
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_failed_checks_get_a_single_fix_commit_then_fresh_ci_and_review(self):
        head = self.queued()
        before = self.remote('dev')
        with patch.object(feature_ci, 'check', return_value={'ci': 'red', 'detail': 'failed run 17'}), \
                patch.dict(os.environ, {'FAKE_MODE': 'fix-ci'}):
            run = self.dispatcher.land()
            self.assertIsNotNone(run)
            self.settle()
        self.assertIn('failed run 17', self.recorded()['prompt'])
        self.assertEqual(store.get(run['id'])['outcome'], 'prepared', store.get(run['id'])['detail'])
        self.assertEqual(self.remote(self.branch + '^'), head)
        self.assertEqual(self.remote('dev'), before)
        with patch.object(feature_ci, 'check', return_value={'ci': 'green'}) as checks:
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(checks.call_args.args[4], self.remote(self.branch))
        self.assertEqual(self.entry()['landing'], 'review')

    def test_after_two_failed_sessions_the_person_gets_the_reason(self):
        self.queued()
        latest = self.move_base('done.txt', 'conflict')
        with patch.dict(os.environ, {'FAKE_MODE': 'landing-extra-commit'}):
            for _ in range(2):
                run = self.dispatcher.land()
                self.assertIsNotNone(run)
                self.settle()
                self.assertEqual(store.get(run['id'])['outcome'], 'failed')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), latest)
        held, = tasks.listing(feature=self.feature, assignee='user')
        self.assertIn('parents', held['description'])
        self.assertIn(held['id'], [row['task'] for row in needs_you._task_rows('default')])
