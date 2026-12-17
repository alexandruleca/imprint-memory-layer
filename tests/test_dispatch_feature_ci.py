"""Only the full workflow on the Feature commit decides its CI verdict."""
import json
import unittest
from unittest.mock import patch

from imprint.dispatch import feature_ci, git, prs


class FeatureCITests(unittest.TestCase):
    branch = 'feature/abcd1-shop'
    sha = 'a' * 40
    url = 'https://github.com/example/shop.git'

    def test_workflow_chooses_the_event_that_actually_runs(self):
        workflow = 'on:\n  push:\n    branches: [main, dev]\n  pull_request:\n    branches: [dev]\n'
        self.assertEqual(feature_ci.event_for(workflow, self.branch, 'dev'), 'pull_request')
        self.assertEqual(feature_ci.event_for('on: [push, pull_request]', self.branch, 'dev'), 'push')
        self.assertEqual(feature_ci.event_for('on: {push: {branches: ["feature/**"]}}', self.branch, 'dev'), 'push')
        with self.assertRaises(ValueError):
            feature_ci.event_for('on: {push: {branches: [dev]}}', self.branch, 'dev')

    def check(self, passed=False):
        return feature_ci.check('.', 'origin', self.branch, 'dev', self.sha,
                                {'title': 'Shop', 'id': 'T-abcd1'}, passed=passed)

    def test_draft_opens_early_only_the_exact_success_counts_and_ready_waits_for_review(self):
        pr = dict(headRefOid=self.sha, headRefName=self.branch, baseRefName='dev', state='OPEN',
                  number=42, isDraft=True, url='https://github.com/example/shop/pull/42')
        run = dict(head_sha='b' * 40, head_branch=self.branch, event='pull_request', status='completed',
                   conclusion='success')
        self.enterContext(patch.object(git, 'run', side_effect=lambda _, cmd, *args: {
            'ls-tree': '.github/workflows/ci.yml', 'show': 'on: pull_request', 'remote': self.url}[cmd]))
        self.enterContext(patch.object(prs, 'available', return_value=True))
        self.enterContext(patch.object(prs, 'find', side_effect=[None, pr, pr, pr]))
        create = self.enterContext(patch.object(prs, 'create', return_value=pr))
        gh = self.enterContext(patch.object(prs, '_gh', side_effect=lambda *a, **k: json.dumps({'workflow_runs': [run]})))
        self.assertEqual(self.check()['ci'], 'pending')
        self.assertTrue(create.call_args.kwargs['draft'])
        self.assertEqual(create.call_args.kwargs['head'], self.branch)
        run.update(head_sha=self.sha)
        self.assertEqual(self.check()['ci'], 'green')
        self.assertFalse(any(call.args[:2] == ('pr', 'ready') for call in gh.call_args_list))
        run.update(conclusion='failure')
        self.assertEqual(self.check(True)['ci'], 'red')
        self.assertIn(('pr', 'ready', '42'), [call.args[:3] for call in gh.call_args_list])
        self.assertEqual(create.call_count, 1)
        pr.update(baseRefName='main')
        self.assertEqual(self.check(True)['ci'], 'unavailable')

    def test_an_unreadable_workflow_is_not_no_ci(self):
        with patch.object(git, 'run', side_effect=['.github/workflows/ci.yml', 'on: [']):
            result = self.check()
        self.assertEqual(result['ci'], 'unavailable')
        self.assertIn('workflow', result['detail'])

    def test_draft_flag_is_only_set_when_requested(self):
        with patch.object(prs, 'available', return_value=True), patch.object(prs, 'find', return_value=None), \
                patch.object(prs, '_gh', return_value='https://github.com/example/shop/pull/42') as gh:
            for draft in (True, False):
                prs.create(self.url, base='dev', head=self.branch, title='Shop', body='x', draft=draft)
                self.assertEqual('--draft' in gh.call_args.args, draft)
