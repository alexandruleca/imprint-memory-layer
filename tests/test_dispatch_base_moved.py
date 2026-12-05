"""A pull request that passed and fails once its base moved is a symptom: conflicts git cannot see (ADR 0328).

The #99/#89 shape, in real git: two Task branches each keep a bundle under its
5,000-byte budget on their own base, and together go over it. Land merges the
first; the second takes the base in, merges cleanly, and its check fails. The
check's outcome on each head is computed from that head's tree.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import tasks
from imprint.dispatch import dispatched, mending, pr_ci, prs, symptoms

from test_dispatch_pr_ci import REPO, PullRequestCase, check, pull

BUDGET = 5000


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=Alex Example', '-c', 'user.email=alex@example.test',
                           *args], capture_output=True, text=True, check=True).stdout.strip()


class BaseMovedCase(PullRequestCase):
    def setUp(self):
        super().setUp()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bare, self.work = root / 'shop.git', root / 'shop'
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'dev', str(self.bare)], check=True)
        subprocess.run(['git', 'clone', '-q', str(self.bare), str(self.work)], check=True, capture_output=True)
        self.write('bundle/core.js', 1000)
        git(self.work, 'add', '.')
        git(self.work, 'commit', '-q', '-m', 'Core bundle')
        git(self.work, 'push', '-q', 'origin', 'HEAD:dev')
        place = {'repo': REPO, 'folder': {'ok': True, 'path': str(self.work), 'project': 'shop'}, 'remote': 'origin'}
        repositories = patch.object(pr_ci, '_repositories', return_value=[place])
        repositories.start()
        self.addCleanup(repositories.stop)
        self.branch_a = f'task/{self.a[2:]}-loader-a'
        self.branch_b = f'task/{self.b[2:]}-loader-b'

    def write(self, name: str, size: int, text: str = 'x') -> None:
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text * size)

    def size(self, commit: str) -> int:
        listed = git(self.work, 'ls-tree', '-r', '-l', commit, 'bundle/')
        return sum(int(line.split()[3]) for line in listed.splitlines())

    def budget_check(self, commit: str, run: int) -> dict:
        """The bundle budget check as CI would run it on ``commit``."""
        return check('bundle size', run, conclusion='SUCCESS' if self.size(commit) <= BUDGET else 'FAILURE')

    def branch(self, name: str, task: str, file: str) -> str:
        git(self.work, 'checkout', '-q', '-B', name, 'origin/dev')
        self.write(file, 2500)
        git(self.work, 'add', '.')
        git(self.work, 'commit', '-q', '-m', f'Add {file} ({task})')
        git(self.work, 'push', '-q', 'origin', f'HEAD:{name}')
        return git(self.work, 'rev-parse', 'HEAD')

    def land_a(self) -> str:
        """Land merges Task A's branch into dev."""
        git(self.work, 'fetch', '-q', 'origin')
        git(self.work, 'checkout', '-q', '-B', 'dev', 'origin/dev')
        git(self.work, 'merge', '-q', '--no-ff', '-m', f'Merge {self.branch_a} ({self.a}): loader A', self.branch_a)
        git(self.work, 'push', '-q', 'origin', 'dev')
        return git(self.work, 'rev-parse', 'HEAD')

    def pr_b(self, head: str, run: int) -> dict:
        pr = pull(99, self.b, [self.budget_check(head, run)])
        pr.update(headRefName=self.branch_b, headRefOid=head)
        return pr

    def again(self) -> None:
        symptoms.reset()
        prs.reset()

    def shape(self) -> tuple[str, str]:
        """#99/#89: B green on its own base, A lands, B merges dev in and goes red. (green, red) heads of B."""
        tip_a = self.branch(self.branch_a, self.a, 'bundle/a.js')
        green = self.branch(self.branch_b, self.b, 'bundle/b.js')
        self.assertLessEqual(self.size(tip_a), BUDGET)  # each alone keeps the budget
        self.assertLessEqual(self.size(green), BUDGET)
        self.open = [self.pr_b(green, 601)]
        self.found()  # the check sees B green
        self.land_a()
        git(self.work, 'checkout', '-q', self.branch_b)
        git(self.work, 'merge', '-q', '--no-ff', '-m', 'Merge dev into loader B', 'dev')
        git(self.work, 'push', '-q', 'origin', f'HEAD:{self.branch_b}')
        red = git(self.work, 'rev-parse', 'HEAD')
        self.assertGreater(self.size(red), BUDGET)  # together they do not
        self.open = [self.pr_b(red, 602)]
        self.logs['602'] = 'size\tCheck bundle size\t2026-12-01T21:00:00Z FAIL: test_budget (test_bundle.Budget.test_budget)'
        self.again()
        return green, red


class BaseMovedBroke(BaseMovedCase):
    def test_a_pr_green_then_red_after_merging_newer_base_work_is_base_moved_broke(self):
        green, red = self.shape()
        [moved] = self.found(symptoms.BASE_MOVED_BROKE)
        self.assertEqual(moved['task'], self.b)
        self.assertEqual(moved['others'], [self.a])
        self.assertIn(f'passed its checks at {green[:12]} (run 601)', moved['facts'])
        self.assertIn(f'fails at {red[:12]} (run 602)', moved['facts'])
        self.assertIn(f"only took in dev's newer work (a merge of", moved['facts'])
        self.assertIn(self.a, moved['facts'])
        self.assertIn('test_bundle.Budget.test_budget', moved['facts'])
        self.assertEqual(self.found(symptoms.PR_CI_FAILED), [])  # told apart from a plain failure

    def test_a_rebase_onto_newer_base_work_is_one_too(self):
        self.branch(self.branch_a, self.a, 'bundle/a.js')
        green = self.branch(self.branch_b, self.b, 'bundle/b.js')
        self.open = [self.pr_b(green, 601)]
        self.found()
        self.land_a()
        git(self.work, 'checkout', '-q', self.branch_b)
        git(self.work, 'rebase', '-q', 'dev')
        git(self.work, 'push', '-q', '-f', 'origin', f'HEAD:{self.branch_b}')
        red = git(self.work, 'rev-parse', 'HEAD')
        self.open = [self.pr_b(red, 602)]
        self.again()
        [moved] = self.found(symptoms.BASE_MOVED_BROKE)
        self.assertIn('a rebase onto', moved['facts'])
        self.assertEqual(moved['others'], [self.a])

    def test_a_merge_that_changed_more_than_the_base_brought_stays_a_plain_failure(self):
        self.branch(self.branch_a, self.a, 'bundle/a.js')
        green = self.branch(self.branch_b, self.b, 'bundle/b.js')
        self.open = [self.pr_b(green, 601)]
        self.found()
        self.land_a()
        git(self.work, 'checkout', '-q', self.branch_b)
        git(self.work, 'merge', '-q', '--no-ff', '--no-commit', 'dev')
        self.write('bundle/extra.js', 10)
        git(self.work, 'add', '.')
        git(self.work, 'commit', '-q', '-m', 'Merge dev and add more')
        red = git(self.work, 'rev-parse', 'HEAD')
        self.open = [self.pr_b(red, 602)]
        self.again()
        self.assertEqual(self.found(symptoms.BASE_MOVED_BROKE), [])
        self.assertEqual(len(self.found(symptoms.PR_CI_FAILED)), 1)

    def test_a_failure_the_base_shows_too_is_not_put_down_to_the_move(self):
        self.shape()
        pr_ci.check('default')
        base = git(self.work, 'rev-parse', 'dev')  # a failed push run on the base's head, as _ci_answer keeps it
        runs = [('shop', REPO, 'dev', {'conclusion': 'failure', 'databaseId': 7, 'workflowDatabaseId': 11,
                                       'headSha': base})]
        with patch.object(symptoms, '_ci_runs', return_value=runs):
            rows = symptoms.compute('default', ci=symptoms.CACHED)
        self.assertEqual([r['kind'] for r in rows if r.get('pr') == 99], [symptoms.PR_CI_FAILED])
        [base_red] = [r for r in rows if r['kind'] == symptoms.CI_FAILED]
        self.assertIn(f'CI failed on dev at {base[:12]}', base_red['facts'])

    def test_a_failure_other_prs_show_too_stays_the_bases(self):
        self.shape()
        other = pull(98, self.c, [check('bundle size', 603)])
        self.open.append(other)
        self.logs['603'] = self.logs['602']
        self.assertEqual(self.found(symptoms.BASE_MOVED_BROKE), [])
        [flake] = self.found(symptoms.BASE_FLAKE)
        self.assertEqual(sorted(pr['number'] for pr in flake['prs']), [98, 99])

    def test_the_comparison_is_asked_of_git_once_per_pair_of_heads(self):
        self.shape()
        self.found()
        with patch.object(pr_ci, '_moved', side_effect=AssertionError('asked git again')):
            self.again()
            self.assertEqual(len(self.found(symptoms.BASE_MOVED_BROKE)), 1)


class TheMending(BaseMovedCase):
    def test_its_prompt_names_the_other_task_and_asks_for_a_conflict_in_meaning(self):
        self.shape()
        [moved] = self.found(symptoms.BASE_MOVED_BROKE)
        lines = '\n'.join(dispatched.pull_request_lines(moved))
        self.assertIn(f'The work it met: {self.a}', lines)
        self.assertIn('conflict in meaning, not text', lines)
        self.assertIn(f'name {self.a} in your diagnosis comment', lines)

    def test_its_diagnosis_comment_names_the_other_task_even_when_the_session_did_not(self):
        self.shape()
        [moved] = self.found(symptoms.BASE_MOVED_BROKE)
        run = {'id': 'run-moved', 'workspace': 'default', 'task': self.b, 'started_at': 0}
        state = tasks.get(self.b)
        mending._name_the_other_work(run, state, moved, 'The bundle is over its budget after the merge.')
        notes = [c['text'] for c in tasks.get(self.b)['comments']]
        self.assertTrue(any(self.a in text and 'met' in text for text in notes), notes)
        before = len(notes)
        mending._name_the_other_work(run, state, moved, f'{self.a} added a.js; together over budget.')
        self.assertEqual(len(tasks.get(self.b)['comments']), before)

    def test_one_mending_per_red_head(self):
        self.shape()
        [moved] = self.found(symptoms.BASE_MOVED_BROKE)
        self.assertTrue(mending.attempt_key(moved).startswith(f'base_moved_broke:{self.b}:symptom:base_moved_broke:'))


if __name__ == '__main__':
    unittest.main()
