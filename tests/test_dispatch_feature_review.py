"""One read-only review and full CI on the same Feature commit."""
import json
import os
from unittest.mock import patch

from imprint import needs_you, tasks, tasks_tool
from imprint.dispatch import feature_ci, feature_review, guards, loop, status, store
from test_dispatch_deploy import DeployCase, _git


class CombinedCase(DeployCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'true'}))
        self.feature = tasks.create('Shop launch', project='shop', kind='feature')['id']
        tasks.link(self.task, feature=self.feature)
        tasks.dispatch_feature(self.feature, True)
        self.branch = f'feature/{self.feature[2:]}-shop-launch'
        _git(self.other, 'config', 'user.name', 'Device B')
        _git(self.other, 'config', 'user.email', 'b@example.test')
        status.set_roles('default', {'review', 'land'}, review_branches=True)

    def entry(self):
        return tasks.get(self.feature)['branches']['shop']

    def merged(self):
        self.person_done()
        self.assertEqual(loop.reviews('default'), [])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        return self.remote(self.branch)

    def review(self, findings=None):
        state, = loop.reviews('default', choices=['claude-code'])
        self.assertEqual(state['id'], self.task)
        head = self.remote(self.branch)
        verdict = json.dumps({'head': head, 'findings': findings or []})
        with patch.dict(os.environ, {'FAKE_MODE': 'combined', 'FAKE_VERDICT': verdict}):
            run = self.dispatcher._start(state, 'default')
            self.assertIsInstance(run, dict)
            self.settle()
        return store.get(run['id'])


class CombinedReviewTests(CombinedCase):
    def test_one_review_of_the_latest_base_without_ci_then_a_new_commit_needs_its_own(self):
        head = self.merged()
        self.assertEqual(self.entry()['landing'], 'review')
        self.assertEqual(self.entry()['verification']['ci'], 'none')
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertIn(head, self.recorded()['prompt'])
        self.assertEqual(self.entry()['landing'], 'queued')
        self.assertFalse(loop.reviews('default'))
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertFalse(tasks.get(self.task)['holder'])
        self.assertFalse(tasks.get(self.task)['stale'])
        self.assertIn('No CI ran', tasks_tool.detail(tasks.get(self.feature)))
        latest = self.move_base('base.txt', 'Update dev')
        feature_review.refresh('default')
        self.assertNotEqual(head, self.remote(self.branch))
        self.assertEqual(self.entry()['verification']['base'], latest)
        self.assertEqual(self.entry()['landing'], 'review')
        self.assertEqual(self.review()['outcome'], 'passed')

    def test_findings_create_one_ready_child_each_and_do_not_reopen_the_anchor(self):
        self.merged()
        issues = [{'file': 'shop.py', 'reason': 'Checkout calls the old API.'},
                  {'file': 'price.py', 'reason': 'Tax is counted twice.'}]
        self.assertEqual(self.review(issues)['outcome'], 'returned')
        children = tasks.listing(feature=self.feature, status='ready')
        self.assertEqual(len(children), 2)
        for finding in issues:
            self.assertTrue(any(all(value in t['description'] for value in finding.values()) for t in children))
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(self.entry()['landing'], 'returned')
        self.assertFalse(loop.reviews('default'))

    def test_return_limit_tells_the_person_without_generating_another_round(self):
        self.merged()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_REVIEW_ROUNDS': '1'}):
            self.assertEqual(self.review([{'file': 'tax.py', 'reason': 'Wrong total'}])['outcome'], 'returned')
        self.assertEqual(self.entry()['verification']['review'], 'needs_user')
        self.assertFalse(tasks.listing(feature=self.feature, status='ready'))
        held, = tasks.listing(feature=self.feature, status='backlog', assignee='user')
        self.assertIn('Wrong total', held['description'])
        self.assertIn(held['id'], [row['task'] for row in needs_you._task_rows('default')])
        feature_review.refresh('default')
        self.assertFalse(loop.reviews('default'))

    def test_one_client_per_feature_and_ci_gate_survives_review(self):
        with patch.object(feature_ci, 'check', return_value={'ci': 'pending', 'detail': 'Waiting for CI'}):
            self.merged()
        with patch.object(guards, 'worker_client', return_value='claude-code'):
            state, = loop.reviews('default', choices=['claude-code', 'codex'])
            self.assertEqual(state['client'], 'codex')
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.entry()['landing'], 'review')
        self.assertFalse(loop.reviews('default'))
        with patch.object(feature_ci, 'check', return_value={'ci': 'green', 'detail': 'Full CI passed'}):
            feature_review.refresh('default')
        self.assertEqual(self.entry()['landing'], 'queued')
        with patch.object(feature_ci, 'check', return_value={'ci': 'unavailable', 'detail': 'Missing gh'}):
            feature_review.refresh('default')
        self.assertEqual(self.entry()['landing'], 'review')
        self.assertIn('Missing gh', tasks_tool.detail(tasks.get(self.feature)))

    def test_an_extra_task_can_trigger_the_draft_but_defers_review_until_it_finishes(self):
        sibling = tasks.create('More work', project='shop', status='ready', feature=self.feature,
                               acceptance=['The launch works'])['id']
        with patch.object(feature_ci, 'check', return_value={'ci': 'pending'}) as probe:
            self.merged()
        probe.assert_called_once()
        self.assertEqual(self.entry()['landing'], 'open')
        self.assertFalse(loop.reviews('default'))
        tasks.move(sibling, 'cancelled')
        feature_review.refresh('default')
        self.assertEqual(len(loop.reviews('default', choices=['codex'])), 1)
        tasks.dispatch_feature(self.feature, False)
        self.assertFalse(loop.reviews('default'))

    def test_stale_review_and_invalid_findings_never_pass(self):
        head = self.merged()
        state, = loop.reviews('default', choices=['claude-code'])
        self.move_base('new.txt', 'new')
        with self.assertRaisesRegex(ValueError, 'changed'):
            feature_review.current(state['combined'], feature_review.folders.resolve('shop', 'default'), 'default')
        for verdict in ({'head': 'old', 'findings': []}, {'head': head}, {'head': head, 'findings': [{}]}):
            with self.assertRaises(ValueError):
                feature_review._findings(json.dumps(verdict), head)

    def test_a_verdict_is_read_with_its_reasons_around_it(self):
        """OpenCode fenced its verdict and explained it below (T-xm481's trial)."""
        bare = json.dumps({'head': 'abc', 'findings': []})
        finding = {'file': 'shop.py', 'reason': 'The total ignores {"tip": 10}'}
        found = json.dumps({'head': 'abc', 'findings': [finding]}, indent=2)
        for text in (bare, f'```json\n{bare}\n```\n\nAll 40 tests pass.', f'All 40 tests pass.\n\n{bare}',
                     f'```\n{bare}\n```', f'```json\n{bare}', f'{bare}\n\nThe same again:\n\n{bare}'):
            with self.subTest(text=text):
                self.assertEqual(feature_review._findings(text, 'abc'), [])
        for text in (found, f'Found one.\n```json\n{found}\n```\nThe rest is fine.'):
            with self.subTest(text=text):
                self.assertEqual(feature_review._findings(text, 'abc'), [(finding['file'], finding['reason'])])

    def test_only_one_clear_verdict_counts(self):
        bare = json.dumps({'head': 'abc', 'findings': []})
        found = json.dumps({'head': 'abc', 'findings': [{'file': 'shop.py', 'reason': 'Wrong total'}]})
        for text in ('', 'The tests did not start, so there is no verdict.',
                     f'I cannot return {bare} because the tests did not start.',  # quoted, not given
                     f'I cannot return\n{bare} because the tests did not start.',
                     f'{bare}\n\n{found}',  # contradicts itself
                     '{"findings": []}', bare.replace('abc', 'old'), '[' + bare + ']'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                feature_review._findings(text, 'abc')

    def test_a_review_overtaken_by_the_base_is_stopped_and_counts_as_no_failure(self):
        """Another Feature landing meanwhile is normal, and says nothing about this client or Task."""
        self.merged()
        read = feature_review._findings

        def overtaken(text, head):
            self.move_base('new.txt', 'new')
            return read(text, head)

        with patch.object(feature_review, '_findings', overtaken):
            run = self.review()
        self.assertEqual(run['outcome'], 'stopped', run['detail'])
        self.assertIn('changed during the review', run['detail'])
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertFalse(tasks.get(self.task)['holder'])
        feature_review.refresh('default')
        self.assertEqual(self.review()['outcome'], 'passed')

    def test_a_review_overtaken_by_a_new_task_is_stopped(self):
        self.merged()
        read = feature_review._findings

        def overtaken(text, head):
            tasks.create('More work', project='shop', status='ready', feature=self.feature, acceptance=['One more'])
            return read(text, head)

        with patch.object(feature_review, '_findings', overtaken):
            run = self.review()
        self.assertEqual(run['outcome'], 'stopped', run['detail'])
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_a_review_without_a_verdict_still_counts_as_a_failure(self):
        self.merged()
        state, = loop.reviews('default', choices=['claude-code'])
        with patch.dict(os.environ, {'FAKE_MODE': 'combined', 'FAKE_VERDICT': 'no verdict'}):
            run = self.dispatcher._start(state, 'default')
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'failed')
        self.assertEqual(guards.failures_in_a_row(), 1)

    def test_normal_pass_reviews_the_published_tip_once_and_drops_the_old_pass_after_a_push(self):
        head = self.merged()
        before = tasks.handoff(self.task)['commit']
        verdict = json.dumps({'head': head, 'findings': []})
        with patch.dict(os.environ, {'FAKE_MODE': 'combined', 'FAKE_VERDICT': verdict}):
            run = self.dispatcher.dispatch()
            self.assertEqual(run['role'], 'review')
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'passed')
        self.assertEqual(tasks.handoff(self.task)['commit'], before)
        self.assertFalse(loop.reviews('default'))
        _git(self.other, 'fetch', 'origin', self.branch)
        _git(self.other, 'checkout', '--detach', 'FETCH_HEAD')
        _git(self.other, 'commit', '--allow-empty', '-m', 'Another change')
        _git(self.other, 'push', 'origin', f'HEAD:{self.branch}')
        feature_review.refresh('default')
        proof = self.entry()['verification']
        self.assertNotEqual(proof['head'], head)
        self.assertEqual(proof['head'], self.remote(self.branch))
        self.assertEqual(proof['review'], 'pending')
        self.assertEqual(self.entry()['landing'], 'review')

    def test_a_review_needs_the_whole_group_and_ignores_a_stale_response(self):
        head = self.merged()
        before = tasks.get(self.feature)
        tasks.create('More work', project='shop', status='ready', feature=self.feature, acceptance=['One more'])
        with self.assertRaisesRegex(ValueError, 'changed'):
            tasks.feature_branches.verification(before, 'shop', 'queued', dict(self.entry()['verification'],
                                                head=head, review='passed'), workspace='default')
        self.assertFalse(loop.reviews('default'))
        self.assertEqual(self.entry()['verification']['review'], 'pending')
