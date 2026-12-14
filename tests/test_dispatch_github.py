"""The GitHub gate every gh call Imprint makes goes through (ADR 0326).

A stub stands in for the ``gh`` process at ``github._run``: it answers
``gh api rate_limit`` from ``self.budget`` and everything else from
``self.answer``, and counts what it was asked. The clock is ``self.now``.
"""

import ast
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import cli_tasks, config_schema
from imprint.dispatch import github, prs, symptoms

ROOT = Path(__file__).resolve().parent.parent
HOUR = 3600.0
# gh's own commands: a shell line 'gh <one of these> …' runs gh; 'gh is missing' is a sentence.
GH_COMMANDS = {'api', 'auth', 'browse', 'cache', 'codespace', 'extension', 'gist', 'issue', 'label', 'pr',
               'release', 'repo', 'run', 'search', 'secret', 'status', 'variable', 'workflow'}


def runs_gh(tree: ast.AST) -> list[int]:
    """Lines of ``tree`` that would run gh: a list or tuple whose first item is
    'gh', or a shell line 'gh <command> …' given to a call."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts and isinstance(node.elts[0], ast.Constant) \
                and node.elts[0].value == 'gh':
            found.append(node.lineno)
        if isinstance(node, ast.Call):
            for arg in node.args:
                words = arg.value.split() if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else []
                if words[:1] == ['gh'] and len(words) > 1 and words[1] in GH_COMMANDS:
                    found.append(node.lineno)
    return found


def rate_limit(core: int, graphql: int, *, reset: float, limit: int = 5000) -> str:
    part = lambda left: {'limit': limit, 'used': limit - left, 'remaining': left, 'reset': int(reset)}  # noqa: E731
    return json.dumps({'resources': {'core': part(core), 'graphql': part(graphql)}})


def open_pr(number: int, head: str, **fields) -> dict:
    return {'number': number, 'url': f'https://github.com/alex/shop/pull/{number}', 'state': 'OPEN',
            'isDraft': False, 'isCrossRepository': False, 'reviewDecision': '', 'baseRefName': 'dev',
            'headRefName': head, 'headRefOid': f'{number:040d}', 'statusCheckRollup': [], 'mergeCommit': None,
            'body': '', **fields}


class GateCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(temp.name) / 'data')})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        os.environ.pop('IMPRINT_WORKSPACE', None)
        github._said_held.clear()
        self.addCleanup(github._said_held.clear)
        prs.reset()
        self.addCleanup(prs.reset)
        self.now = 1_800_000_000.0
        self.reset_at = self.now + 1800
        self.budget = rate_limit(4000, 4000, reset=self.reset_at)
        self.asked: list[tuple] = []
        self.answer = lambda args: '[]'
        for stub in (patch.object(github, '_run', side_effect=self.run_gh),
                     patch.object(github, '_clock', side_effect=lambda: self.now),
                     patch.object(prs, 'available', return_value=True)):
            stub.start()
            self.addCleanup(stub.stop)
        self.reported = io.StringIO()
        quiet = contextlib.redirect_stderr(self.reported)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def run_gh(self, args, body, timeout):
        self.asked.append(tuple(args))
        if tuple(args) == ('api', 'rate_limit'):
            if isinstance(self.budget, Exception):
                raise self.budget
            return self.budget
        found = self.answer(args)
        if isinstance(found, Exception):
            raise found
        return found

    def calls(self, *prefix) -> list[tuple]:
        return [args for args in self.asked if args[:len(prefix)] == prefix and args != ('api', 'rate_limit')]

    def budget_reads(self) -> int:
        return sum(1 for args in self.asked if args == ('api', 'rate_limit'))


class EveryCallGoesThroughTheGate(unittest.TestCase):
    def test_no_module_under_imprint_runs_gh_but_the_gate(self):
        """A list or tuple that starts with 'gh', or a shell line that starts with
        'gh <command>' given to a call, anywhere under imprint/ but the gate."""
        found = []
        for path in sorted((ROOT / 'imprint').rglob('*.py')):
            if path.name == 'github.py' and path.parent.name == 'dispatch':
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            found += [f'{path.relative_to(ROOT)}:{line}' for line in runs_gh(tree)]
        self.assertEqual(found, [], 'gh runs outside imprint/dispatch/github.py: route it through github.gh')

    def test_the_lint_finds_a_bare_call(self):
        """The check above would see the shapes it is for."""
        for source in ("subprocess.run(['gh', 'pr', 'list'])", "subprocess.run(('gh', 'run', 'list'))",
                       "os.system('gh api user')", "command = ['gh', *args]"):
            self.assertTrue(runs_gh(ast.parse(source)), source)
        for source in ("raise GitHubError('gh is not available')", "shutil.which('gh')"):
            self.assertFalse(runs_gh(ast.parse(source)), source)

    def test_each_command_spends_the_budget_github_answers_it_from(self):
        self.assertEqual(github.resource(('pr', 'list', '--repo', 'a/b')), github.GRAPHQL)
        self.assertEqual(github.resource(('release', 'list', '--repo', 'a/b')), github.GRAPHQL)
        self.assertEqual(github.resource(('run', 'list', '--repo', 'a/b')), github.CORE)
        self.assertEqual(github.resource(('run', 'rerun', '12')), github.CORE)
        self.assertEqual(github.resource(('workflow', 'run', 'release.yml')), github.CORE)
        self.assertEqual(github.resource(('api', 'graphql', '-f', 'query=…')), github.GRAPHQL)
        self.assertEqual(github.resource(('api', 'rate_limit')), github.FREE)


class TheFloor(GateCase):
    def test_optional_polling_waits_below_the_floor_and_resumes_after_the_reset(self):
        self.budget = rate_limit(4000, 900, reset=self.reset_at)  # GraphQL 18% left, under the 20% floor
        with self.assertRaises(github.Deferred) as held:
            github.gh('pr', 'list', '--repo', 'alex/shop', optional=True)
        self.assertIn('under the floor of 20%', str(held.exception))
        self.assertEqual(self.calls('pr'), [])
        github.gh('run', 'list', '--repo', 'alex/shop', optional=True)  # REST has 80% left
        self.assertEqual(len(self.calls('run')), 1)

        self.now = self.reset_at + 1  # the hour turned over
        self.budget = rate_limit(5000, 5000, reset=self.reset_at + HOUR)
        github.gh('pr', 'list', '--repo', 'alex/shop', optional=True)
        self.assertEqual(len(self.calls('pr')), 1)

    def test_calls_the_person_asked_for_and_merges_go_through_below_the_floor(self):
        self.budget = rate_limit(100, 100, reset=self.reset_at)
        github.gh('pr', 'list', '--repo', 'alex/shop', optional=False)
        github.gh('run', 'rerun', '12', optional=False)
        self.assertEqual(len(self.calls('pr')) + len(self.calls('run')), 2)

    def test_the_budget_is_read_at_most_once_a_minute(self):
        for _ in range(5):
            github.gh('run', 'list', optional=True)
        self.assertEqual(self.budget_reads(), 1)
        self.now += 61
        github.gh('run', 'list', optional=True)
        self.assertEqual(self.budget_reads(), 2)

    def test_a_budget_that_cannot_be_read_holds_nothing_and_is_not_asked_on_every_call(self):
        self.budget = github.GitHubError('gh: not logged in')
        for _ in range(3):
            github.gh('pr', 'list', optional=True)
        self.assertEqual(len(self.calls('pr')), 3)
        self.assertEqual(self.budget_reads(), 1)

    def test_a_failed_reading_after_the_reset_is_not_asked_again_on_every_call(self):
        github.gh('pr', 'list', optional=True)  # a good reading
        self.now = self.reset_at + 5
        self.budget = github.GitHubError('gh: could not connect')
        for _ in range(4):
            github.gh('pr', 'list', optional=True)
        self.assertEqual(self.budget_reads(), 2)
        self.assertEqual(len(self.calls('pr')), 5)  # an unknown budget holds nothing

    def test_the_floor_is_the_persons_setting_and_0_never_holds(self):
        self.budget = rate_limit(4000, 300, reset=self.reset_at)
        config_schema.set_value('dispatch.github.floor', '0')
        github.gh('pr', 'list', optional=True)
        self.assertEqual(len(self.calls('pr')), 1)
        with self.assertRaises(ValueError):
            config_schema.set_value('dispatch.github.floor', '95')

    def test_the_status_says_once_that_polling_waits(self):
        self.budget = rate_limit(4000, 400, reset=self.reset_at)
        for _ in range(3):
            with self.assertRaises(github.Deferred):
                github.gh('pr', 'list', optional=True)
        found = github.summary()
        self.assertEqual(len(found['notes']), 1, found)
        self.assertIn('Optional GitHub polling waits until', found['notes'][0])
        self.assertEqual(found['deferred'], 3)
        self.assertEqual(found['calls'], 0)
        self.assertEqual(self.reported.getvalue().count('under the floor'), 1)


class GitHubsStop(GateCase):
    def test_a_secondary_limit_stops_that_kind_of_call_until_the_time_given(self):
        self.answer = lambda args: github.GitHubError(
            'gh: HTTP 403: You have exceeded a secondary rate limit. Retry-After: 300')
        with self.assertRaises(github.GitHubError):
            github.gh('pr', 'list', optional=True)
        self.answer = lambda args: '[]'
        for optional in (True, False):  # GitHub's stop holds even a merge in progress
            with self.assertRaises(github.Deferred):
                github.gh('pr', 'edit', '3', optional=optional)
        github.gh('run', 'list', optional=True)  # REST was not stopped
        self.assertEqual(len(self.calls('pr')), 1)
        [stop] = github.summary()['stops']
        self.assertEqual((stop['kind'], stop['until']), ('graphql', self.now + 300))

        self.now += 301
        github.gh('pr', 'list', optional=True)
        self.assertEqual(len(self.calls('pr')), 2)
        self.assertEqual(github.summary()['stops'], [])

    def test_a_spent_budget_stops_until_githubs_reset(self):
        self.answer = lambda args: github.GitHubError('gh: HTTP 403: API rate limit exceeded for user ID 1.')
        self.budget = rate_limit(0, 4000, reset=self.reset_at)
        with self.assertRaises(github.GitHubError):
            github.gh('run', 'list', optional=False)
        [stop] = github.summary()['stops']
        self.assertEqual((stop['kind'], stop['until'], stop['reason']), ('core', self.reset_at, 'REST budget spent'))

    def test_without_a_time_given_the_wait_doubles_while_github_keeps_refusing(self):
        self.answer = lambda args: github.GitHubError('gh: HTTP 429: Too Many Requests')
        waits = []
        for _ in range(3):
            with self.assertRaises(github.GitHubError):
                github.gh('run', 'view', '12', optional=False)
            waits.append(github.summary()['stops'][0]['until'] - self.now)
            self.now = github.summary()['stops'][0]['until'] + 1
        self.assertEqual(waits, [60.0, 120.0, 240.0])

    def test_the_stop_is_said_once_in_the_status_and_once_in_the_log(self):
        self.answer = lambda args: github.GitHubError('gh: GraphQL: secondary rate limit')
        with self.assertRaises(github.GitHubError):
            github.gh('pr', 'list', optional=True)
        for _ in range(4):
            with self.assertRaises(github.Deferred):
                github.gh('pr', 'list', optional=True)
        notes = github.summary()['notes']
        self.assertEqual(len(notes), 1, notes)
        self.assertIn('no GraphQL calls until', notes[0])
        self.assertEqual(self.reported.getvalue().count('GitHub refused a GraphQL call'), 1)

    def test_the_reading_after_a_refusal_keeps_the_refused_calls_timeout(self):
        timeouts = []
        run = self.run_gh

        def timed(args, body, timeout):
            timeouts.append((tuple(args), timeout))
            return run(args, body, timeout)
        self.answer = lambda args: github.GitHubError('gh: HTTP 429: Too Many Requests')
        with patch.object(github, '_run', side_effect=timed), self.assertRaises(github.GitHubError):
            github.gh('run', 'rerun', '12', timeout=5, optional=False)  # inside the Board's write lock
        self.assertEqual(timeouts, [(('run', 'rerun', '12'), 5), (('api', 'rate_limit'), 5)])

    def test_a_busy_store_never_fails_the_call_itself(self):
        import sqlite3
        self.answer = lambda args: 'out'
        with patch.object(github, '_record', side_effect=sqlite3.OperationalError('database is locked')), \
                patch.object(github, '_stop', side_effect=sqlite3.OperationalError('database is locked')):
            self.assertEqual(github.gh('run', 'list', optional=True), 'out')
        self.assertIn('could not use its record', self.reported.getvalue())

    def test_an_ordinary_failure_stops_nothing(self):
        self.answer = lambda args: github.GitHubError('gh: HTTP 502: Bad Gateway')
        with self.assertRaises(github.GitHubError) as failed:
            github.gh('pr', 'list', optional=True)
        self.assertNotIsInstance(failed.exception, github.Deferred)
        self.assertEqual(github.summary()['stops'], [])


class Batching(GateCase):
    URL = 'https://github.com/alex/shop.git'

    def setUp(self):
        super().setUp()
        self.open = [open_pr(n, f'task/{n:05d}-work') for n in range(1, 6)]

        def answer(args):
            option = lambda name: args[args.index(name) + 1]  # noqa: E731
            if args[:2] == ('pr', 'list') and '--head' not in args:
                self.assertEqual(option('--state'), 'open')
                return json.dumps(self.open)
            if args[:2] == ('pr', 'list'):
                return '[]'
            raise AssertionError(args)
        self.answer = answer

    def test_n_open_task_prs_of_one_repository_cost_one_call_per_ttl(self):
        for pr in self.open:
            found = prs.pull_request(self.URL, pr['headRefName'])
            self.assertEqual(found['number'], pr['number'])
        self.assertEqual(len(self.calls('pr', 'list')), 1)
        for pr in self.open:  # again within the TTL: nothing more
            prs.pull_request(self.URL, pr['headRefName'])
        self.assertEqual(len(self.calls('pr', 'list')), 1)
        with patch.object(prs.time, 'monotonic', return_value=prs.time.monotonic() + prs.TTL + 1):
            for pr in self.open:
                prs.pull_request(self.URL, pr['headRefName'])
        self.assertEqual(len(self.calls('pr', 'list')), 2)

    def test_a_branch_with_no_open_pull_request_is_asked_about_alone(self):
        self.assertIsNone(prs.pull_request(self.URL, 'task/99999-merged-long-ago'))
        heads = [args[args.index('--head') + 1] for args in self.calls('pr', 'list') if '--head' in args]
        self.assertEqual(heads, ['task/99999-merged-long-ago'])

    def test_a_refresh_before_a_merge_asks_about_its_branch_alone(self):
        prs.pull_request(self.URL, 'task/00001-work')
        prs.pull_request(self.URL, 'task/00001-work', refresh=True, optional=False)
        self.assertEqual([('--head' in args) for args in self.calls('pr', 'list')], [False, True])

    def test_a_list_that_fails_falls_back_to_asking_about_each_branch(self):
        answer = self.answer

        def failing(args):
            if args[:2] == ('pr', 'list') and '--head' not in args:
                return github.GitHubError('gh: GraphQL: timeout')
            return answer(args)
        self.answer = failing
        prs.pull_request(self.URL, 'task/00001-work')
        prs.pull_request(self.URL, 'task/00002-work')
        listed = [('--head' in args) for args in self.calls('pr', 'list')]
        self.assertEqual(listed, [False, True, True])  # the list once, then each branch alone

    def test_land_never_settles_a_held_lookup_as_no_pull_request(self):
        from imprint.dispatch import deploy
        deploy.reset()
        self.addCleanup(deploy.reset)
        state = {'id': 'T-00001', 'project': 'shop'}
        self.budget = rate_limit(4000, 10, reset=self.reset_at)
        with patch.object(deploy, '_branch_of', return_value='task/00001-work'), \
                patch.object(deploy, '_task_stamp', return_value=1.0), \
                patch.object(deploy, '_remote_url', return_value=self.URL):
            self.assertIsNone(deploy._pull_request(state, 'default', history=[]))
            self.assertNotIn('T-00001', deploy._settled_prs)
            self.now = self.reset_at + 1
            self.budget = rate_limit(5000, 5000, reset=self.reset_at + HOUR)
            with patch.object(prs, 'TTL', 0.0):
                self.assertEqual(deploy._pull_request(state, 'default', history=[])['number'], 1)

    def test_polling_below_the_floor_reads_as_unanswered(self):
        self.budget = rate_limit(4000, 10, reset=self.reset_at)
        self.assertIsNone(prs.pull_request(self.URL, 'task/00001-work'))
        self.assertTrue(prs.unanswered(self.URL, 'task/00001-work'))
        self.assertEqual(self.calls('pr'), [])


class Shown(GateCase):
    def test_the_status_shows_calls_in_the_last_hour_and_the_budget_with_its_reset(self):
        for _ in range(3):
            github.gh('run', 'list', optional=True)
        github.gh('pr', 'list', optional=False)
        self.now += 2 * HOUR  # those age out of the hour
        github.gh('run', 'list', optional=True)
        found = github.summary()
        self.assertEqual(found['calls'], 1)
        self.budget = rate_limit(4321, 4000, reset=self.now + 600)
        self.now += 61
        github.gh('pr', 'list', optional=True)
        found = github.summary()
        self.assertEqual((found['calls'], found['by_kind']), (2, {'core': 1, 'graphql': 1}))
        self.assertEqual(found['budget']['core']['remaining'], 4321)
        self.assertEqual(found['budget']['core']['reset'], self.now + 539)
        text = github.summary_text(found)
        self.assertIn('GitHub: 2 gh calls from this device in the last hour', text)
        self.assertIn('REST 4,321 of 5,000 until', text)

    def test_the_cli_status_prints_it(self):
        github.gh('run', 'list', optional=True)
        status = {'workspace': 'default', 'roles': [], 'server': True, 'on': False, 'autonomy': 'ready',
                  'held': None, 'devices': [], 'clients': [], 'running': [], 'next': [], 'recent': [],
                  'github': github.summary()}
        self.assertIn('GitHub: 1 gh call from this device in the last hour', cli_tasks._dispatch_status_text(status))

    def test_a_deferred_ci_check_keeps_the_last_answer_and_says_nothing_of_its_own(self):
        symptoms.reset()
        self.addCleanup(symptoms.reset)
        run = {'conclusion': 'failure', 'url': 'https://github.com/alex/shop/actions/runs/7',
               'databaseId': 7, 'workflowDatabaseId': 11, 'headSha': 'a' * 40}
        self.answer = lambda args: json.dumps([run])
        self.assertEqual(symptoms._ci_answer('alex/shop', 'dev', 'a' * 40), {11: run})
        self.budget = rate_limit(10, 4000, reset=self.reset_at)
        self.now += 61
        self.assertEqual(symptoms._ci_answer('alex/shop', 'dev', 'a' * 40, refresh=True), {11: run})
        self.assertNotIn('mend could not read CI', self.reported.getvalue())
        self.assertEqual(len(self.calls('run', 'list')), 1)


if __name__ == '__main__':
    unittest.main()
