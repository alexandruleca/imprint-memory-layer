"""Serialized Feature publication against throwaway remote branches."""
import json
import os
from unittest.mock import patch

from imprint import config, config_schema, landing, needs_you, tasks
from imprint.dispatch import feature_ci, feature_queue, feature_review, folders, git, status, store
from test_dispatch_deploy import adr_index, adr_record
from test_dispatch_feature_review import CombinedCase
from test_dispatch_run import _git


class FeatureQueueTests(CombinedCase):
    def interrupted(self, *, pushed, verdict_synced):
        before = self.remote('dev')
        first = self.task
        second = tasks.create('Second', project='shop', status='ready', feature=self.feature,
                              acceptance=['Adds second.txt'])['id']
        self.merged()
        self.task = second
        with patch.dict(os.environ, {'FAKE_WRITE': '{"second.txt":"second"}'}):
            head = self.merged()
        self.task = min(first, second)  # Combined review claims the first eligible child in ID order.
        config.register_workspace('paired')
        if verdict_synced:
            self.assertEqual(self.review()['outcome'], 'passed')
        tasks.sync_import(tasks.sync_export(list(tasks.sync_manifest())), workspace='paired')
        if not verdict_synced:
            self.assertEqual(self.review()['outcome'], 'passed')

        # Stop just before the push or just after Git accepted it, before
        # the publishing device could record anything on the Board.
        stop = (feature_queue, '_record') if pushed else (git, 'push_ref')
        with patch.object(*stop, side_effect=SystemExit), self.assertRaises(SystemExit):
            self.dispatcher.land()
        published = self.remote('dev')
        self.assertEqual(published != before, pushed)
        self.assertEqual(self.entry()['landing'], 'queued')

        status.set_roles('default', set())
        status.set_roles('paired', {'land'})
        peer = dict(folders.resolve('shop'), path=str(self.other), git_dir=str(self.other / '.git'))
        with patch.object(folders, 'resolve', return_value=peer):
            self.dispatcher.land()
            self.assertIsNone(self.dispatcher.land())
        merge = self.remote('dev')
        if pushed:
            self.assertEqual(merge, published)
        self.assertEqual((self.remote('dev^1'), self.remote('dev^2')), (before, head))
        self.assertEqual(self.remote('dev^{tree}'), self.remote(head + '^{tree}'))
        for uid in (self.feature, first, second):
            self.assertEqual(tasks.get(uid, workspace='paired')['landing_commit']['commit'], merge)
        if not verdict_synced:
            entry = tasks.get(self.feature, workspace='paired')['branches']['shop']
            self.assertEqual(entry['verification']['review'], 'pending')
            self.assertEqual(self.remote(self.branch), head)

    def test_a_peer_can_finish_if_the_publisher_stops_before_the_push(self):
        self.interrupted(pushed=False, verdict_synced=True)

    def test_a_peer_recovers_a_push_before_the_landing_event(self):
        self.interrupted(pushed=True, verdict_synced=True)

    def test_a_peer_can_miss_both_the_review_and_the_landing_event(self):
        self.interrupted(pushed=True, verdict_synced=False)

    def test_a_pending_review_does_not_recognize_an_unrelated_merge_of_the_same_tree(self):
        head = self.merged()
        _git(self.other, 'fetch', '-q', 'origin', self.branch)
        _git(self.other, 'merge', '--no-ff', '-qm', 'Unrelated merge', head)
        _git(self.other, 'push', '-q', 'origin', 'dev')
        feature_review.refresh('default')
        self.assertNotEqual(self.entry()['landing'], 'landed')
        self.assertNotIn('landing_commit', tasks.get(self.feature))

    def test_a_matching_message_and_parents_do_not_authorize_a_different_tree(self):
        head = self.merged()
        _git(self.other, 'fetch', '-q', 'origin', self.branch)
        _git(self.other, 'merge', '--no-ff', '-s', 'ours', '-qm', f'Merge {self.branch} ({self.feature})', head)
        _git(self.other, 'push', '-q', 'origin', 'dev')
        feature_review.refresh('default')
        self.assertNotEqual(self.entry()['landing'], 'landed')
        self.assertNotIn('landing_commit', tasks.get(self.feature))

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
        branch = tasks.get(self.task)['last_checkpoint']['branch']
        self.assertFalse(git.remote_tip(str(self.repo), 'origin', branch))
        self.assertTrue(landing.of(tasks.get(self.task), workspace='default')['landed'])
        self.assertIsNone(self.dispatcher.land())

    def test_a_new_commit_after_publication_survives_cleanup(self):
        head = self.queued()
        cleanup = feature_queue._cleanup

        def advance(*args):
            _git(self.other, 'fetch', '-q', 'origin', self.branch)
            _git(self.other, 'switch', '-q', '--detach', head)
            _git(self.other, 'commit', '-q', '--allow-empty', '-m', 'More work')
            _git(self.other, 'push', '-q', 'origin', f'HEAD:refs/heads/{self.branch}')
            cleanup(*args)

        with patch.object(feature_queue, '_cleanup', side_effect=advance):
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('dev^2'), head)
        self.assertEqual(self.remote(self.branch + '^'), head)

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

    def test_the_reviewed_tree_already_has_the_final_adr_numbers(self):
        first = {1: ('first', 'First')}
        self.adr_base(first, [1])
        mine = {**first, 2: ('mine', 'Mine')}
        files = {'docs/adr/README.md': adr_index(mine, [1, 2]),
                 'docs/adr/0002-mine.md': adr_record(2, 'Mine')}
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps(files)}):
            self.queued()
        self.adr_base({**first, 2: ('theirs', 'Theirs')}, [1, 2])
        self.assertIsNone(self.dispatcher.land())
        head = self.remote(self.branch)
        names = git.run(str(self.bare), 'ls-tree', '--name-only', f'{head}:docs/adr').splitlines()
        self.assertEqual(names, ['0001-first.md', '0002-theirs.md', '0003-mine.md', 'README.md'])
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('dev^{tree}'), self.remote(f'{head}^{{tree}}'))

    def test_pausing_during_publication_wins_before_the_push(self):
        before = self.remote('dev')
        self.queued()
        build = feature_queue._build

        def pause(*args):
            commit = build(*args)
            tasks.feature_branches.pause(self.feature, 'shop')
            return commit

        with patch.object(feature_queue, '_build', side_effect=pause):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), before)
        self.assertTrue(self.entry()['paused'])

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

    def test_paired_devices_with_different_queue_heads_cannot_land_against_one_base(self):
        before = self.remote('dev')
        first, first_task, first_branch = self.feature, self.task, self.branch
        with patch.dict(os.environ, {'FAKE_WRITE': '{"first.txt":"first"}'}):
            first_head = self.queued()
        self.feature = tasks.create('Second', project='shop', kind='feature')['id']
        self.task = tasks.create('Other', project='shop', feature=self.feature, status='ready',
                                 acceptance=['Adds other.txt'])['id']
        tasks.dispatch_feature(self.feature, True)
        self.branch = f'feature/{self.feature[2:]}-second'
        with patch.dict(os.environ, {'FAKE_WRITE': '{"other.txt":"other"}'}):
            second_head = self.queued()
        config.register_workspace('paired')
        tasks.sync_import(tasks.sync_export(list(tasks.sync_manifest())), workspace='paired')
        tasks.feature_branches.pause(first, 'shop', workspace='paired')
        original = folders.resolve('shop')
        peer = dict(original, path=str(self.other), git_dir=str(self.other / '.git'))
        pushes = []
        push = git.push_ref

        def race(path, remote, source, destination, **kwargs):
            if destination == 'refs/heads/dev':
                pushes.append(path)
                if len(pushes) == 1:  # peer lands the other Feature just before this one's push
                    with patch.object(folders, 'resolve', return_value=peer):
                        status.set_roles('paired', {'land'})
                        feature_review.refresh('paired')
                        won = feature_queue.land('paired', pr_only=False, deferred=set(), start_landing=None)
                        self.assertEqual(won['task'], self.feature)
                        status.set_roles('paired', set())
            return push(path, remote, source, destination, **kwargs)

        with patch.object(git, 'push_ref', side_effect=race):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(pushes, [original['path'], str(self.other)])
        middle = self.remote('dev')
        self.assertEqual(self.remote('dev^1'), before)
        self.assertEqual(self.remote('dev^2'), second_head)
        self.assertFalse(git.is_ancestor(str(self.bare), first_head, middle))
        # This Board has not yet received the peer's landing events. Recover from Git.
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.entry()['landing'], 'landed')
        self.assertEqual(tasks.get(self.task)['landing_commit']['commit'], middle)
        self.feature, self.task, self.branch = first, first_task, first_branch
        self.assertEqual(self.entry()['landing'], 'review')
        latest = self.remote(first_branch)
        self.assertTrue(git.is_ancestor(str(self.repo), middle, latest))
        self.assertNotEqual(first_head, latest)
        with patch.object(feature_ci, 'check', return_value={'ci': 'pending'}) as ci:
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(ci.call_args.args[4], latest)
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.entry()['landing'], 'review')
        with patch.object(feature_ci, 'check', return_value={'ci': 'green'}):
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('dev^1'), middle)
        self.assertEqual(self.remote('dev^2'), latest)
        self.assertTrue(git.is_ancestor(str(self.repo), first_head, self.remote('dev')))
