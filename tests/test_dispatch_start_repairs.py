"""A start repairs what would stop it: a worktree on an abandoned Task branch, and a
recorded base branch that is gone (T-26g3w, from T-35t0p and T-mefdy)."""

import subprocess
from pathlib import Path
from unittest.mock import patch

from imprint import needs_you, tasks, workspace_policy
from imprint.dispatch import git, guards, status, store

from test_dispatch_loop import LoopCase
from test_dispatch_run import _git


class RepairCase(LoopCase):
    """The project ``shop`` with a remote, and one Task worked on two devices."""

    def setUp(self):
        super().setUp()
        tasks.move(self.task, 'backlog')
        self.origin = self.root / 'origin.git'
        _git(self.root, 'clone', '-q', '--bare', str(self.repo), str(self.origin))
        _git(self.repo, 'remote', 'add', 'origin', str(self.origin))
        _git(self.repo, 'fetch', '-q', 'origin')
        _git(self.repo, 'branch', '-q', '--set-upstream-to=origin/dev', 'dev')
        self.other = self.root / 'elsewhere'  # the paired device's clone
        _git(self.root, 'clone', '-q', str(self.origin), str(self.other))
        _git(self.other, 'config', 'user.name', 'Alex Example')
        _git(self.other, 'config', 'user.email', 'alex@example.test')
        self.work = tasks.create('Admin account page', project='shop', status='ready', acceptance=['it shows'],
                                 priority='P0')['id']
        self.prefix = f'task/{self.work[2:].lower()}-'
        self.worktree = self.home / '.imprint' / 'worktrees' / 'shop' / self.work
        guards._fetched.clear()
        self.addCleanup(guards._fetched.clear)

    def out(self, where, *args):
        return subprocess.run(['git', '-C', str(where), *args], capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, where, name, branch=None, start='origin/dev', push=True):
        """Commit ``name`` in ``where``, on a new ``branch`` from ``start`` when given; its hash."""
        if branch:
            _git(where, 'checkout', '-q', '-b', branch, start)
        (Path(where) / name).write_text(f'{name}\n')
        _git(where, 'add', name)
        _git(where, 'commit', '-q', '-m', f'add {name}')
        if push:
            _git(where, 'push', '-q', 'origin', 'HEAD')
        return self.out(where, 'rev-parse', 'HEAD')

    def checkpointed(self, text, branch, commit, session='conversation:elsewhere'):
        """A checkpoint another session made, its claim released."""
        agent = tasks.agent(session, name='wanderer', client='codex')
        tasks.claim(self.work, actor=agent)
        tasks.checkpoint(self.work, text, branch=branch, commit=commit, next_step='Write the page', actor=agent)
        tasks.release(self.work, actor=agent)

    def dispatched(self):
        status.switch('default', True)
        run = self.dispatcher.dispatch()
        self.settle()
        return store.get(run['id']) if run else None

    def assert_not_the_persons(self):
        self.assertNotIn('user', tasks.get(self.work)['assignees'])


class AbandonedWorktreeTests(RepairCase):
    """T-35t0p: the work went on elsewhere on another branch, while this device's
    worktree still stood on the first one."""

    def setUp(self):
        super().setUp()
        self.old, self.new = f'{self.prefix}admin-view-of-one-account', f'{self.prefix}admin-account-page'
        self.worktree.parent.mkdir(parents=True)
        _git(self.repo, 'worktree', 'add', '-q', '-b', self.old, str(self.worktree), 'origin/dev')
        _git(self.worktree, 'config', 'user.name', 'Alex Example')
        self.abandoned = self.commit(self.worktree, 'first-try.txt')
        file = self.worktree / workspace_policy.PROJECT_FILE  # Istaryo's own, never committed
        file.parent.mkdir()
        file.write_text('{"workspace": "default"}')
        self.tip = self.commit(self.other, 'page.txt', branch=self.new)
        self.checkpointed('The page shows the account', self.new, self.tip)

    def assert_left_alone(self, run):
        self.assertEqual(run['branch'], self.old)
        self.assertEqual(self.out(self.worktree, 'branch', '--show-current'), self.old)

    def test_the_session_starts_on_the_handoffs_branch_at_its_commit(self):
        (self.worktree / 'kept.log').write_text('ignored by the repository')
        exclude = self.repo / '.git' / 'info' / 'exclude'
        exclude.write_text('*.log\n')
        run = self.dispatched()
        self.assertEqual(run['branch'], self.new, run)
        self.assertEqual(run['outcome'], 'review')
        self.assertEqual(Path(self.recorded()['cwd']).resolve(), self.worktree.resolve())
        self.assertIn(f'on branch {self.new}', self.recorded()['prompt'])
        self.assertEqual(self.out(self.worktree, 'rev-parse', 'HEAD'), self.tip)
        self.assertTrue((self.worktree / 'page.txt').exists())
        self.assertFalse((self.worktree / 'first-try.txt').exists())
        self.assertTrue((self.worktree / 'kept.log').exists())  # moved in place, not made again
        self.assertEqual(self.out(self.repo, 'rev-parse', self.old), self.abandoned)  # the branch stays
        self.assert_not_the_persons()

    def test_a_branch_the_remote_already_has_here_is_taken_in_and_continued(self):
        _git(self.repo, 'fetch', '-q', 'origin')
        _git(self.repo, 'branch', '-q', self.new, 'origin/dev')  # here, behind the Handoff
        run = self.dispatched()
        self.assertEqual(run['branch'], self.new, run)
        self.assertEqual(self.out(self.worktree, 'rev-parse', 'HEAD'), self.tip)

    def test_edits_keep_the_worktree_as_it_is(self):
        (self.worktree / 'first-try.txt').write_text('changed\n')
        self.assert_left_alone(self.dispatched())
        self.assertEqual((self.worktree / 'first-try.txt').read_text(), 'changed\n')

    def test_a_file_never_added_keeps_the_worktree_as_it_is(self):
        (self.worktree / 'notes.txt').write_text('not committed\n')
        self.assert_left_alone(self.dispatched())
        self.assertTrue((self.worktree / 'notes.txt').exists())

    def test_a_workspace_file_the_branch_itself_tracks_is_not_written_over(self):
        path = Path(workspace_policy.PROJECT_FILE)
        (self.other / path).parent.mkdir()
        self.tip = self.commit(self.other, str(path))
        self.checkpointed('Committed the workspace', self.new, self.tip, session='conversation:again')
        self.assert_left_alone(self.dispatched())
        self.assertEqual((self.worktree / path).read_text(), '{"workspace": "default"}')

    def test_a_commit_the_remote_lacks_keeps_the_worktree_as_it_is(self):
        (self.worktree / workspace_policy.PROJECT_FILE).unlink()  # clean: only the commit speaks for it
        kept = self.commit(self.worktree, 'second-try.txt', push=False)
        run = self.dispatched()
        self.assert_left_alone(run)
        self.assertTrue(git.is_ancestor(str(self.worktree), kept, 'HEAD'))

    def test_a_branch_checked_out_elsewhere_keeps_the_worktree_as_it_is(self):
        _git(self.repo, 'fetch', '-q', 'origin')
        _git(self.repo, 'worktree', 'add', '-q', '-b', self.new, str(self.root / 'persons'), f'origin/{self.new}')
        self.assert_left_alone(self.dispatched())

    def test_without_a_worktree_the_handoffs_branch_comes_before_an_abandoned_one(self):
        _git(self.repo, 'worktree', 'remove', '--force', str(self.worktree))
        run = self.dispatched()
        self.assertEqual(run['branch'], self.new, run)
        self.assertEqual(self.out(self.worktree, 'rev-parse', 'HEAD'), self.tip)

    def test_a_review_starts_on_the_handoffs_branch_too(self):
        tasks.move(self.work, 'review')
        run = self.dispatched()
        self.assertEqual((run['role'], run['branch']), ('review', self.new), run)


class GoneBaseTests(RepairCase):
    """T-mefdy: the Task began on another Task's branch, which was squash-merged and deleted."""

    def setUp(self):
        super().setUp()
        self.parent, self.branch = 'task/26akv-billing-self-service', f'{self.prefix}strict-site-csp'
        self.parent_tip = self.commit(self.other, 'billing.txt', branch=self.parent)
        self.tip = self.commit(self.other, 'csp.txt', branch=self.branch, start=self.parent)
        first = tasks.agent('dispatch:elsewhere', client='codex')
        tasks.claim(self.work, actor=first)
        tasks.checkpoint(self.work, f'Dispatched to Codex on this device: worktree /w on {self.branch}, made from '
                         f'{self.parent} at {self.parent_tip}.', branch=self.branch, commit=self.parent_tip, actor=first)
        tasks.release(self.work, actor=first)
        self.checkpointed('The policy is strict', self.branch, self.tip)
        self.assertEqual(guards.recorded_base(self.work, 'default'), self.parent)

    def squash_and_delete(self):
        _git(self.other, 'checkout', '-q', '-B', 'dev', 'origin/dev')
        _git(self.other, 'merge', '-q', '--squash', self.parent)
        _git(self.other, 'commit', '-q', '-m', 'billing (#12)')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        _git(self.other, 'push', '-q', 'origin', '--delete', self.parent)
        return self.out(self.other, 'rev-parse', 'HEAD')

    def test_the_session_starts_from_the_projects_base_instead(self):
        merged = self.squash_and_delete()
        run = self.dispatched()
        self.assertEqual((run['outcome'], run['branch'], run['base']), ('review', self.branch, 'dev'), run)
        for commit in (self.tip, merged):  # the Handoff's work, and the base it goes into
            self.assertTrue(git.is_ancestor(str(self.worktree), commit, 'HEAD'))
        self.assertEqual(guards.branch_base(self.work, 'default'), ('dev', merged, None))
        self.assertIn(f'- Base: dev at {merged}', self.recorded()['prompt'])
        self.assertIn('Its next step: Write the page', self.recorded()['prompt'])
        said = [e['data']['text'] for e in tasks.history(self.work)
                if e['kind'] == 'comment' and self.parent in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        self.assertIn('is neither here nor on the remote any more', said[0])
        self.assert_not_the_persons()

    def test_a_later_start_asks_nothing_of_a_tip_amended_since(self):
        self.squash_and_delete()
        self.dispatched()
        _git(self.worktree, 'reset', '-q', '--hard', self.parent_tip)
        amended = self.commit(self.worktree, 'csp-again.txt', push=False)
        _git(self.worktree, 'push', '-q', '--force', 'origin', self.branch)
        tasks.move(self.work, 'ready')
        self.checkpointed('Rewrote the policy', self.branch, amended, session='conversation:again')
        run = self.dispatched()
        self.assertEqual(run['outcome'], 'review', run)

    def blocked(self, commit):
        """The Task waits for another one, Done, whose last checkpoint names ``commit``."""
        prerequisite = tasks.create('Admin accounts', project='shop', status='ready', acceptance=['they exist'])['id']
        agent = tasks.agent('conversation:accounts', name='mason', client='codex')
        tasks.claim(prerequisite, actor=agent)
        tasks.checkpoint(prerequisite, 'Landed', commit=commit, actor=agent)
        tasks.release(prerequisite, actor=agent)
        tasks.move(prerequisite, 'done')
        tasks.link(self.work, add_blockers=[prerequisite])
        return prerequisite

    def waits_for(self):
        """What the Blocker check and Needs you say the Task waits for, by this copy's refs."""
        _git(self.repo, 'fetch', '-q', '--prune', 'origin')
        rows = [r['reason'] for r in needs_you._task_rows('default') if r['kind'] == 'blocker' and r['task'] == self.work]
        return guards.unlanded_blockers(tasks.get(self.work), 'default'), rows

    def test_a_blocker_on_the_projects_base_holds_nothing_up_once_the_recorded_base_is_gone(self):
        self.blocked(self.squash_and_delete())
        self.assertEqual(self.waits_for(), ([], []))
        tip = self.out(self.repo, 'rev-parse', 'origin/dev')
        self.assertEqual(guards.blocker_tips(tasks.get(self.work), 'default', {}), (str(self.repo.resolve()), {tip}))

    def test_a_blocker_that_is_on_no_base_still_holds_the_task_up(self):
        self.squash_and_delete()
        elsewhere = self.commit(self.other, 'accounts.txt', branch='task/9zzzz-accounts')
        prerequisite = self.blocked(elsewhere)
        missing, rows = self.waits_for()
        self.assertEqual((missing, len(rows)), ([prerequisite], 1))

    def test_a_base_branch_only_the_remote_has_is_fetched(self):
        run = self.dispatched()
        self.assertEqual((run['outcome'], run['base']), ('review', self.parent), run)
        self.assertEqual(guards.recorded_base(self.work, 'default'), self.parent)

    def test_a_remote_that_does_not_answer_decides_nothing(self):
        self.squash_and_delete()
        self.origin.rename(self.root / 'unreachable.git')
        with patch.object(guards, 'fetch_work', return_value=None):
            run = self.dispatched()
        self.assertIsNone(run)
        self.assertEqual(guards.recorded_base(self.work, 'default'), self.parent)
        self.assertEqual(tasks.get(self.work)['status'], 'ready')
        self.assertFalse([r for r in store.runs_of(self.work) if r['outcome'] == 'failed'])  # not counted against it
        self.assert_not_the_persons()

    def test_a_branch_of_the_persons_own_is_never_replaced(self):
        with patch.object(tasks.work, 'checkpoint_base', return_value=('release-2', self.parent_tip, None)):
            self.assertIsNone(self.dispatched())
        self.assertFalse(any('Repointed' in (e['data'].get('text') or '') for e in tasks.history(self.work)))
        self.assertEqual(tasks.get(self.work)['status'], 'ready')
