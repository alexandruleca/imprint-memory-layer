"""Feature publications grouped by repository and by landing (ADR 0453)."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from unittest.mock import patch

from imprint import cli_tasks, landing, tasks, tasks_tool, workspace_policy
from imprint.dispatch import base_ci, feature_work, git, guards, prs
from test_dispatch_feature_review import CombinedCase
from test_dispatch_run import _git


class FeatureLifecycleTests(CombinedCase):
    def queued(self):
        head = self.merged()
        self.assertEqual(self.review()['outcome'], 'passed')
        return head

    def child(self, project='shop', **kwargs):
        return tasks.create('More work', project=project, status='ready', feature=self.feature,
                            acceptance=['Works'], **kwargs)['id']

    def test_blocking_repository_lands_first_even_when_sorted_last(self):
        bare = self.root / 'api.git'
        repo = self.root / 'code' / 'api'
        _git(self.root, 'clone', '--bare', str(self.bare), str(bare))
        _git(self.root, 'clone', '-b', 'dev', str(bare), str(repo))
        _git(repo, 'config', 'user.name', 'Device A')
        _git(repo, 'config', 'user.email', 'a@example.test')
        workspace_policy.add_root(str(repo))
        workspace_policy.map_project('api', str(repo))
        first = self.task
        second = self.child('api', blockers=[first])
        before = self.remote('dev')
        self.queued()
        self.task = second
        self.person_done()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        proof = tasks.get(self.feature)['branches']['api']['verification']
        self.assertEqual(proof['head'], git.remote_tip(str(repo), 'origin', self.branch))
        tasks.feature_branches.verification(tasks.get(self.feature), 'api', 'queued',
                                            dict(proof, review='passed'), workspace='default')
        stages = {r['project']: r['stage'] for r in self.reports()}
        self.assertEqual(stages, {'api': 'dependency', 'shop': 'queued'})
        tasks.feature_branches.pause(self.feature, 'shop')
        self.assertFalse(any('position' in r for r in self.reports()))
        self.assertIsNone(self.dispatcher.land())
        tasks.feature_branches.resume(self.feature, 'shop')
        self.assertEqual(self.dispatcher.land()['project'], 'shop')
        self.assertEqual(self.entry()['landing'], 'landed')
        self.assertEqual(git.remote_tip(str(repo), 'origin', 'dev'), before)
        self.assertEqual(self.dispatcher.land()['project'], 'api')
        self.assertTrue(all(landing.of(tasks.get(task))['landed'] for task in (first, second)))

    def test_later_work_starts_on_new_dev_and_lands_without_the_old_tasks(self):
        old = self.task
        self.queued()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        first = self.remote('dev')
        latest = self.move_base('external.txt', 'new')
        self.task = self.child(blockers=[old])
        self.assertEqual(self.entry()['landing'], 'open')
        report, = self.reports()
        self.assertEqual((report['merged'], report['total']), (0, 1))
        self.assertTrue(landing.of(tasks.get(old))['landed'])
        with patch.dict(os.environ, {'FAKE_WRITE': '{"later.txt":"second"}'}):
            self.person_done()
        new = self.entry()['branch']
        self.assertNotEqual(new, self.branch)
        self.assertEqual(guards.branch_origin(self.task, 'default'), (new, latest))
        self.branch = new
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(list(self.entry()['verification']['members']), [self.task])
        self.assertEqual(tasks.get(old)['landing_commit']['commit'], first)
        self.assertTrue(landing.of(tasks.get(old))['landed'])
        self.assertEqual(self.remote('dev^1'), latest)

    def test_project_keeps_the_ordinary_per_task_path(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_PER_TASK_PR_PROJECTS': 'api, shop'}):
            self.assertFalse(tasks.feature_branches.lands_as_branch(self.feature, 'shop'))
            self.assertTrue(tasks.feature_branches.lands_as_branch(self.feature, 'other'))
            self.person_done()
        self.assertEqual(self.entry()['mode'], 'per-task')
        self.assertEqual(guards.branch_origin(self.task, 'default')[0], 'dev')
        self.assertFalse(git.remote_tip(str(self.repo), 'origin', self.branch))

    def test_cancel_keeps_the_remote_until_the_person_confirms_its_exact_name(self):
        base = self.remote('dev')
        head = self.queued()
        tasks.move(self.feature, 'cancelled')
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('dev'), base)
        answer = landing.of(tasks.get(self.task))
        self.assertFalse(answer['landed'])
        self.assertIn('cancelled', landing.shown(answer).lower())
        self.assertFalse(landing.waits(answer))
        self.assertIn(self.branch, tasks_tool.detail(tasks.get(self.feature)))
        command = ['branches', self.feature, 'delete', '--project', 'shop', '--confirm']
        retire = feature_work.retire

        def race(path, remote, name, tip):
            new = git.run(str(self.repo), 'commit-tree', f'{tip}^{{tree}}', '-p', tip, '-m', 'Late work')
            _git(self.repo, 'push', 'origin', f'{new}:refs/heads/{name}')
            retire(path, remote, name, tip)

        with redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            self.assertNotEqual(cli_tasks.main(command + ['dev']), 0)
            with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'role'}):
                self.assertNotEqual(cli_tasks.main(command + [self.branch]), 0)
            self.assertEqual(self.remote(self.branch), head)
            with patch.object(feature_work, 'retire', side_effect=race):
                self.assertNotEqual(cli_tasks.main(command + [self.branch]), 0)
            self.assertEqual(self.remote(self.branch + '^'), head)
            self.assertEqual(cli_tasks.main(command + [self.branch]), 0)
        self.assertFalse(git.remote_tip(str(self.repo), 'origin', self.branch))
        self.assertEqual(self.remote('dev'), base)

    def test_protected_push_reuses_draft_and_preserves_person_notes(self):
        head = self.queued()
        base = self.remote('dev')
        url = 'https://github.com/example/shop/pull/42'
        draft = dict(headRefOid=head, headRefName=self.branch, baseRefName='dev', state='OPEN',
                     number=42, isDraft=True, url=url, body='Keep this migration note.')
        self.enterContext(patch.object(prs, 'github_repo', return_value='example/shop'))
        self.enterContext(patch.object(prs, 'available', return_value=True))
        self.enterContext(patch.object(prs, 'find', return_value=draft))
        create = self.enterContext(patch.object(prs, 'create'))
        edit = self.enterContext(patch.object(prs, 'edit'))
        ready = self.enterContext(patch.object(prs, '_gh'))
        self.enterContext(patch.object(base_ci, 'permits', return_value=True))
        with patch.object(git, 'push_ref', return_value=(1, '', 'GH006: Protected branch')) as push:
            self.dispatcher.land()
            self.dispatcher.land()
            push.assert_called_once()
        create.assert_not_called()
        edit.assert_called_once()
        body = edit.call_args.kwargs['body']
        self.assertIn(draft['body'], body)
        self.assertIn(self.task, body)
        ready.assert_called_once_with('pr', 'ready', '42', '--repo', 'example/shop', optional=False)
        self.assertEqual(self.entry()['verification']['pull'], url)
        self.assertEqual(self.remote('dev'), base)

    def test_single_pull_names_the_tasks_and_requires_exact_merge_on_the_remote_base(self):
        head = self.queued()
        base = self.remote('dev')
        _git(self.repo, '--git-dir', str(self.bare), 'symbolic-ref', 'HEAD', 'refs/heads/dev')
        url = 'https://github.com/example/shop/pull/42'
        pull = dict(headRefOid=head, headRefName=self.branch, baseRefName='dev', state='OPEN',
                    number=42, isDraft=False, isCrossRepository=False, url=url)
        self.enterContext(patch.object(prs, 'github_repo', return_value='example/shop'))
        self.enterContext(patch.object(prs, 'available', return_value=True))
        self.enterContext(patch.object(prs, 'find', side_effect=lambda *a, **k: pull if create.called else None))
        create = self.enterContext(patch.object(prs, 'create', return_value=pull))
        self.dispatcher.land()
        create.assert_called_once()
        pull.update(body=create.call_args.kwargs['body'])
        self.assertIn(self.task, pull['body'])
        self.assertIn(tasks.get(self.task)['title'], pull['body'])
        self.assertIn(url, tasks_tool.detail(tasks.get(self.feature)))
        report, = self.reports()
        self.assertEqual(report['stage'], 'pull')
        self.assertNotIn('position', report)
        self.dispatcher.land()
        create.assert_called_once()
        self.assertEqual(self.remote('dev'), base)
        squash = git.run(str(self.repo), 'commit-tree', f'{head}^{{tree}}', '-p', base, '-m', 'Squash')
        pull.update(state='MERGED', mergeCommit={'oid': squash})
        self.dispatcher.land()
        self.assertNotEqual(self.entry()['landing'], 'landed')
        _git(self.repo, 'push', 'origin', f'{squash}:refs/heads/dev', f':refs/heads/{self.branch}')
        pull.update(headRefOid=base)
        self.dispatcher.land()
        self.assertNotEqual(self.entry()['landing'], 'landed')
        pull.update(headRefOid=head)
        self.dispatcher.land()
        self.assertEqual(self.entry()['landing'], 'landed')
        self.assertEqual(tasks.get(self.task)['landing_commit']['commit'], squash)
        self.assertTrue(landing.of(tasks.get(self.task))['landed'])
        create.assert_called_once()

    def dashboard(self):
        from dashboard_client import dashboard_client
        from imprint.api import app
        return dashboard_client(app)

    def reports(self):
        rows = self.dashboard().get('/api/tasks/features').json()['features']
        return next(e for e in rows if e['feature']['id'] == self.feature)['repositories']

    def test_the_dashboard_distinguishes_waiting_from_a_live_publication(self):
        def repo():
            return self.reports()[0]

        self.merged()
        self.assertEqual((repo()['merged'], repo()['total'], repo()['stage']), (1, 1, 'review'))
        self.assertEqual(self.review()['outcome'], 'passed')
        self.assertEqual((repo()['stage'], repo()['position']), ('queued', 1))
        push = git.push_ref
        seen = []

        def observe(*args, **kwargs):
            seen.append(repo()['stage'])
            return push(*args, **kwargs)

        with patch.object(git, 'push_ref', side_effect=observe):
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(seen, ['landing'])
        self.assertEqual(repo()['stage'], 'landed')

    def test_the_dashboard_deletes_only_the_exact_cancelled_branch(self):
        api = self.dashboard()
        head = self.queued()
        action = dict(action='delete', project='shop', workspace='default', confirm=self.branch)
        url = f'/api/tasks/{self.feature}/branch'
        self.assertEqual(api.post(url, json=action).status_code, 400)
        tasks.move(self.feature, 'cancelled')
        self.assertEqual(api.post(url, json=dict(action, confirm='dev')).status_code, 400)
        self.assertEqual(self.remote(self.branch), head)
        self.assertEqual(api.post(url, json=action).status_code, 200)
        self.assertFalse(git.remote_tip(str(self.repo), 'origin', self.branch))
        self.assertEqual(tasks.get(self.feature)['status'], 'cancelled')
