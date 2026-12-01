"""New Task branches start from the project's main branch, never a Task's own (ADR 0268)."""

import time
from unittest.mock import patch

from imprint import tasks
from imprint.dispatch import dispatched, folders, git, guards, setup

from test_dispatch_run import DispatchCase, _git


class BaseCase(DispatchCase):
    def setUp(self):
        super().setUp()
        setup.reset()
        self.addCleanup(setup.reset)

    def checkout(self, *args):
        _git(self.repo, 'checkout', '-q', *args)

    def base(self):
        return guards.project_base(folders.resolve('shop', 'default'), 'default')


class ProjectBaseTests(BaseCase):
    def test_a_mainline_checked_out_is_the_base(self):
        self.assertEqual(self.base(), 'dev')
        self.checkout('-b', 'main')
        self.assertEqual(self.base(), 'main')

    def test_a_task_branch_checked_out_starts_new_work_from_a_mainline(self):
        self.checkout('-b', 'task/26akv-billing-self-service')
        self.assertEqual(self.base(), 'dev')  # the only mainline here

    def test_the_boards_recorded_base_comes_before_another_mainline(self):
        _git(self.repo, 'branch', 'main')
        self.checkout('-b', 'feature/search')
        self.assertEqual(self.base(), 'dev')  # dev comes before main among the mainlines
        tasks.record_project_source('shop', 'git@github.com:alex/shop.git', 'main')
        self.assertEqual(self.base(), 'main')  # what the Board records for the project

    def test_the_remotes_default_branch_comes_before_the_mainline_list(self):
        origin = self.root / 'origin.git'
        _git(self.root, 'clone', '-q', '--bare', str(self.repo), str(origin))
        _git(origin, 'symbolic-ref', 'HEAD', 'refs/heads/trunk')
        _git(origin, 'branch', 'trunk', 'dev')
        _git(self.repo, 'remote', 'add', 'origin', str(origin))
        _git(self.repo, 'fetch', '-q', 'origin')
        _git(self.repo, 'branch', 'trunk', 'origin/trunk')
        self.checkout('-b', 'task/x-something')
        self.assertEqual(self.base(), 'trunk')

    def test_only_a_task_branch_here_is_refused_and_a_detached_head_gives_its_commit(self):
        self.checkout('-b', 'task/x-something')
        _git(self.repo, 'branch', '-D', 'dev')
        with self.assertRaisesRegex(ValueError, "is on task/x-something, a Task's branch"):
            self.base()
        self.checkout('--detach')
        folder = folders.resolve('shop', 'default')
        self.assertEqual(self.base(), folder['commit'])

    def test_a_branch_of_the_persons_own_is_the_base_only_without_a_mainline(self):
        self.checkout('-b', 'feature/search')
        self.assertEqual(self.base(), 'dev')
        _git(self.repo, 'branch', '-D', 'dev')
        self.assertEqual(self.base(), 'feature/search')


class RecordedBaseTests(BaseCase):
    def test_a_task_branch_is_never_recorded_nor_taken_from_a_paired_device(self):
        self.assertFalse(tasks.record_project_source('shop', 'git@github.com:alex/shop.git', 'task/26akv-billing'))
        self.assertIsNone(tasks.project_source('shop'))
        # A paired device on an earlier release recorded one: it is ignored here.
        stats = tasks.sync_import([{'type': 'setting', 'key': 'project:shop', 'updated_at': time.time(),
                                    'value': '{"remote": "git@github.com:alex/shop.git", "base": "task/26akv-billing"}'}])
        self.assertEqual(stats['inserted'], 1)
        self.assertIsNone(tasks.project_source('shop'))

    def test_a_device_records_the_projects_mainline_not_the_task_branch_it_has_out(self):
        _git(self.repo, 'remote', 'add', 'origin', 'git@github.com:alex/shop.git')
        # The remote's default as a clone or fetch left it here, so nothing asks GitHub: main, not a branch here.
        _git(self.repo, 'update-ref', 'refs/remotes/origin/main', 'dev')
        _git(self.repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        self.checkout('-b', 'task/26akv-billing-self-service')
        asked, real = [], git.result

        def offline(path, *args, **options):
            if options.get('network') or 'ls-remote' in args:
                asked.append(args)
                return 128, '', 'fatal: this test reaches no network'
            return real(path, *args, **options)
        with patch.object(git, 'result', side_effect=offline):
            self.assertTrue(setup.record('default', 'shop', folders.resolve('shop', 'default')))
        self.assertEqual(asked, [])
        self.assertEqual(tasks.project_source('shop')['base'], 'dev')


class DispatchedBaseTests(BaseCase):
    def test_a_dispatched_task_starts_from_the_mainline_while_the_folder_is_on_a_task_branch(self):
        self.checkout('-b', 'task/26akv-billing-self-service')
        (self.repo / 'billing.txt').write_text('unmerged work\n')
        _git(self.repo, 'add', 'billing.txt')
        _git(self.repo, 'commit', '-q', '-m', 'billing')
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', run)
        first = next(e for e in tasks.history(self.task) if e['kind'] == 'checkpoint')
        self.assertIn('made from dev at', first['data']['text'])
        worktree = self.home / '.imprint' / 'worktrees' / 'shop' / self.task
        self.assertFalse((worktree / 'billing.txt').exists())  # the Task branch's work is not in it
        self.assertEqual(guards.recorded_base(self.task, 'default'), 'dev')

    def test_without_an_upstream_the_folders_commit_is_the_start_and_the_checkpoint_says_why(self):
        commit = git.run(str(self.repo), 'rev-parse', 'HEAD')
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', run)
        first = next(e for e in tasks.history(self.task) if e['kind'] == 'checkpoint')
        self.assertTrue(first['data']['text'].endswith(
            f"(start: the folder's commit, as dev tracks no remote), made from dev at {commit}."), first['data']['text'])
        self.assertEqual(guards.recorded_base(self.task, 'default'), 'dev')
        self.assertEqual(git.run(str(self.repo), 'rev-parse', 'HEAD'), commit)

    def test_a_detached_head_starts_from_its_commit_and_the_checkpoint_says_so(self):
        self.checkout('--detach')
        _git(self.repo, 'branch', '-D', 'dev')  # no mainline: the detached HEAD is the base (ADR 0268)
        commit = git.run(str(self.repo), 'rev-parse', 'HEAD')
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', run)
        first = next(e for e in tasks.history(self.task) if e['kind'] == 'checkpoint')
        self.assertTrue(first['data']['text'].endswith(
            f"(start: the folder's detached HEAD), made from {commit} at {commit}."), first['data']['text'])
