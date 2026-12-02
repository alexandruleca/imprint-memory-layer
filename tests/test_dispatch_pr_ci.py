"""Failing checks on Task pull requests are symptoms, and the same failure on several is one on the base (ADR 0327).

``gh`` is a stub at ``github._run`` behind the real GitHub gate: it answers the
repository's open pull requests from ``self.open``, each run's failed log from
``self.logs``, ``run view --json`` and ``run rerun``, and counts every call.
"""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, tasks
from imprint.dispatch import dispatched, github, mending, pr_ci, prs, store, symptoms

REPO = 'alex/shop'
NOW = time.time()


def stamp(seconds_ago: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(NOW - seconds_ago))


def check(name: str, run: int, *, conclusion: str = 'FAILURE', ago: float = 600) -> dict:
    return {'__typename': 'CheckRun', 'name': name, 'workflowName': 'CI', 'status': 'COMPLETED',
            'conclusion': conclusion, 'completedAt': stamp(ago),
            'detailsUrl': f'https://github.com/{REPO}/actions/runs/{run}/job/{run}1'}


def pull(number: int, task: str, checks: list[dict], *, base: str = 'dev') -> dict:
    return {'number': number, 'url': f'https://github.com/{REPO}/pull/{number}', 'state': 'OPEN', 'isDraft': False,
            'isCrossRepository': False, 'reviewDecision': '', 'baseRefName': base,
            'headRefName': f'task/{task[2:]}-work', 'headRefOid': f'{number:040x}', 'statusCheckRollup': checks,
            'mergeCommit': None, 'body': ''}


def playwright_log(test: str, job: str = 'frontend (firefox)') -> str:
    return '\n'.join([
        f'{job}\tRun Playwright\t2026-12-01T21:00:00.0000000Z Running 120 tests using 2 workers',
        f'{job}\tRun Playwright\t2026-12-01T21:03:00.0000000Z   1) [firefox] › tests/{test}:12:5 › signs in ─────',
        f'{job}\tRun Playwright\t2026-12-01T21:03:01.0000000Z     Error: expect(locator).toBeVisible() failed',
        f'{job}\tRun Playwright\t2026-12-01T21:04:00.0000000Z   1 failed',
    ])


class PullRequestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(temp.name) / 'data'), 'IMPRINT_WORKSPACE': 'default'})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        # Some of these tests reach code that opens agent_activity's database in this data folder;
        # close it before the folder goes, or Windows refuses to delete the open file.
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        for forget in (prs.reset, symptoms.reset, github._said_held.clear):
            forget()
            self.addCleanup(forget)
        self.open: list[dict] = []
        self.logs: dict[str, str] = {}
        self.asked: list[tuple] = []
        self.reran: list[str] = []
        for stub in (patch.object(github, '_run', side_effect=self.gh),
                     patch.object(prs, 'available', return_value=True),
                     patch.object(pr_ci, '_repositories', return_value=[{'repo': REPO, 'folder': None,
                                                                         'remote': 'origin'}])):
            stub.start()
            self.addCleanup(stub.stop)
        quiet = contextlib.redirect_stderr(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.a = tasks.create('Consent banner copy', project='shop', status='ready', acceptance=['ok'])['id']
        self.b = tasks.create('Cookie table sort', project='shop', status='ready', acceptance=['ok'])['id']
        self.c = tasks.create('Loader size', project='shop', status='ready', acceptance=['ok'])['id']

    def gh(self, args, body, timeout):
        args = tuple(args)
        self.asked.append(args)
        if args == ('api', 'rate_limit'):
            raise github.GitHubError('gh: not asked here')
        if args[:2] == ('pr', 'list'):
            return json.dumps(self.open)
        if args[:2] == ('run', 'view') and '--log-failed' in args:
            found = self.logs.get(args[2], '')
            if isinstance(found, Exception):
                raise found
            return found
        if args[:2] == ('run', 'view'):
            return json.dumps({'databaseId': int(args[2]), 'status': 'completed', 'conclusion': 'failure',
                               'url': f'https://github.com/{REPO}/actions/runs/{args[2]}', 'name': 'CI'})
        if args[:2] == ('run', 'rerun'):
            self.reran.append(args[2])
            return ''
        raise AssertionError(args)

    def calls(self, *prefix) -> list[tuple]:
        return [a for a in self.asked if a[:len(prefix)] == prefix]

    def found(self, kind: str | None = None) -> list[dict]:
        rows = symptoms.compute('default', ci=symptoms.ASK)
        return [row for row in rows if kind is None or row['kind'] == kind]


class Logs(unittest.TestCase):
    def test_the_log_names_failing_tests_of_each_runner_and_the_failed_steps(self):
        text = '\n'.join([
            'python\tRun tests\t2026-12-01T21:00:00Z FAIL: test_budget (test_loader.LoaderTests.test_budget)',
            'python\tRun tests\t2026-12-01T21:00:00Z ERROR: test_x (test_y.Z)',
            'pytest\tRun pytest\t2026-12-01T21:00:00Z FAILED tests/test_api.py::test_login - assert 1 == 2',
            'go\tgo test\t2026-12-01T21:00:00Z     --- FAIL: TestQueueLock (0.01s)',
            playwright_log('auth.spec.ts'),
            'ui\tBuild\t2026-12-01T21:00:00Z   ✘  7 [chromium] › tests/board.spec.ts:694:1 › the strip (4.2s)',
        ])
        found = pr_ci.parse_log(text)
        self.assertEqual(found['tests'], ['test_loader.LoaderTests.test_budget', 'test_y.Z.test_x',
                                          'tests/test_api.py::test_login', 'TestQueueLock',
                                          '[firefox] tests/auth.spec.ts › signs in',
                                          '[chromium] tests/board.spec.ts › the strip'])
        self.assertIn('Run Playwright', found['steps'])
        self.assertEqual(found['jobs'][:2], ['python', 'pytest'])

    def test_a_head_names_its_task_and_lands_pull_request_too(self):
        self.assertEqual(pr_ci.task_of('task/ab3cd-some-work'), 'T-ab3cd')
        self.assertEqual(pr_ci.task_of('land/T-ab3cd-some-work'), 'T-ab3cd')
        self.assertIsNone(pr_ci.task_of('feature/other'))

    def test_a_cancelled_or_passing_check_is_no_failure(self):
        pr = pull(1, 'T-aaaaa', [check('a', 1, conclusion='CANCELLED'), check('b', 2, conclusion='SUCCESS'),
                                 check('c', 3, conclusion='TIMED_OUT')])
        self.assertEqual([c['check'] for c in pr_ci.failed_checks(pr)], ['c'])


class PrCiFailed(PullRequestCase):
    def test_a_failed_check_on_a_task_prs_head_is_a_symptom_naming_pr_head_checks_and_tests(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501), check('python', 502, conclusion='SUCCESS')])]
        self.logs['501'] = playwright_log('auth.spec.ts')
        [row] = self.found(symptoms.PR_CI_FAILED)
        self.assertEqual(row['task'], self.a)
        self.assertIn('Pull request #94', row['facts'])
        self.assertIn(f"head {self.open[0]['headRefOid'][:12]}", row['facts'])
        self.assertIn('frontend (firefox)', row['facts'])
        self.assertIn('run 501', row['facts'])
        self.assertIn('Failing tests: [firefox] tests/auth.spec.ts › signs in', row['facts'])
        self.assertEqual(row['links'][0]['url'], f'https://github.com/{REPO}/pull/94')

    def test_a_branch_of_no_task_on_the_board_is_not_a_symptom(self):
        self.open = [pull(5, 'T-zzzzz', [check('python', 9)])]
        self.assertEqual(self.found(symptoms.PR_CI_FAILED), [])

    def test_building_them_costs_the_batched_list_and_one_log_read_per_failed_run(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501), check('frontend (chromium)', 501)]),
                     pull(99, self.b, [check('python', 502)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': 'python\tRun\tFAIL: test_a (m.C.test_a)'})
        self.found()
        self.assertEqual(len(self.calls('pr', 'list')), 1)
        self.assertEqual(sorted(a[2] for a in self.calls('run', 'view')), ['501', '502'])
        self.assertEqual(len(self.asked) - len(self.calls('api')), 3)
        # Later checks: the list once per TTL, each run's log never again.
        symptoms.reset()
        prs.reset()
        self.found()
        self.assertEqual(len(self.calls('pr', 'list')), 2)
        self.assertEqual(len(self.calls('run', 'view')), 2)

    def test_with_the_base_ci_symptom_off_only_pull_requests_are_asked(self):
        from imprint import config_schema
        config_schema.set_value('dispatch.mend.ci_failed', 'false')
        self.open = [pull(94, self.a, [check('python', 501)])]
        with patch.object(symptoms.folders, 'open_projects', side_effect=AssertionError('base CI asked')):
            self.assertEqual(len(self.found(symptoms.PR_CI_FAILED)), 1)
        self.assertEqual(self.calls('run', 'list'), [])

    def test_needs_you_reads_what_the_last_check_found_without_asking(self):
        self.open = [pull(94, self.a, [check('python', 501)])]
        self.found()
        before = len(self.asked)
        rows = [r for r in symptoms.needs_you_rows('default') if r['symptom'] == symptoms.PR_CI_FAILED]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(self.asked), before)

    def test_one_mending_per_head_however_the_facts_grow(self):
        self.open = [pull(94, self.a, [check('python', 501)])]
        first = self.found(symptoms.PR_CI_FAILED)[0]
        self.logs['501'] = 'python\tRun\tFAIL: test_a (m.C.test_a)'
        with contextlib.closing(store._connect()) as conn, conn:
            conn.execute('DELETE FROM pr_run_failures')
        symptoms.reset()
        prs.reset()
        later = self.found(symptoms.PR_CI_FAILED)[0]
        self.assertNotEqual(first['facts'], later['facts'])
        self.assertEqual(mending.attempt_key(first), mending.attempt_key(later))


class BaseFlake(PullRequestCase):
    def test_two_prs_failing_the_same_check_on_the_same_test_are_one_symptom_on_the_base(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)]),
                     pull(89, self.c, [check('python', 503)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts'),
                          '503': 'python\tRun\tFAIL: test_budget (test_loader.L.test_budget)'})
        [flake] = self.found(symptoms.BASE_FLAKE)
        self.assertEqual(sorted(pr['number'] for pr in flake['prs']), [94, 99])
        self.assertIn('2 pull requests into dev', flake['facts'])
        self.assertIn('#94', flake['facts'])
        self.assertIn('#99', flake['facts'])
        self.assertIsNone(flake['task'])
        # The pull requests' own symptoms wait under it; another failure stays its own.
        self.assertEqual([row['pr'] for row in self.found(symptoms.PR_CI_FAILED)], [89])

    def test_different_tests_or_failures_over_a_day_apart_stay_apart(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502, ago=30 * 3600)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts')})
        self.assertEqual(self.found(symptoms.BASE_FLAKE), [])
        self.assertEqual(len(self.found(symptoms.PR_CI_FAILED)), 2)

    def test_the_window_is_between_the_failures_not_from_now(self):
        """A slow fix: the failures are over a day old, but close together, and stay one base failure."""
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501, ago=30 * 3600)]),
                     pull(99, self.b, [check('frontend (firefox)', 502, ago=30 * 3600 - 600)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts')})
        self.assertEqual(len(self.found(symptoms.BASE_FLAKE)), 1)
        self.assertEqual(self.found(symptoms.PR_CI_FAILED), [])

    def test_a_newcomer_sharing_only_some_failures_joins_the_same_base_failure(self):
        both = '\n'.join([playwright_log('auth.spec.ts'), playwright_log('cookies.spec.ts')])
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({'501': both, '502': both, '503': playwright_log('cookies.spec.ts')})
        [first] = self.found(symptoms.BASE_FLAKE)
        self.open.append(pull(92, self.c, [check('frontend (firefox)', 503)]))
        symptoms.reset()
        prs.reset()
        [later] = self.found(symptoms.BASE_FLAKE)
        self.assertEqual(later['id'], first['id'])
        self.assertEqual(sorted(pr['number'] for pr in later['prs']), [92, 94, 99])

    def test_each_failed_check_gets_the_tests_of_its_own_job(self):
        matrix = '\n'.join(['py (3.11)\tRun\tFAIL: test_a (m.C.test_a)', 'py (3.12)\tRun\tFAIL: test_b (m.C.test_b)'])
        self.open = [pull(94, self.a, [check('py (3.11)', 501), check('py (3.12)', 501)]),
                     pull(99, self.b, [check('py (3.11)', 502)])]
        self.logs.update({'501': matrix, '502': 'py (3.11)\tRun\tFAIL: test_b (m.C.test_b)'})
        self.assertEqual(self.found(symptoms.BASE_FLAKE), [])  # #94's 3.11 failed test_a, not test_b
        self.assertEqual(len(self.found(symptoms.PR_CI_FAILED)), 2)

    def test_a_log_that_could_not_be_read_for_a_passing_reason_is_read_again(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': github.GitHubError('gh: HTTP 502: Bad Gateway')})
        self.assertEqual(self.found(symptoms.BASE_FLAKE), [])
        self.logs['502'] = playwright_log('auth.spec.ts')
        symptoms.reset()
        prs.reset()
        pr_ci._failed_reads.clear()
        self.assertEqual(len(self.found(symptoms.BASE_FLAKE)), 1)

    def test_its_retry_is_told_the_task_already_filed(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts')})
        flake = self.found(symptoms.BASE_FLAKE)[0]
        fix = tasks.create('Fix the flake', project='shop', status='backlog',
                           description=f"{pr_ci.MARKER} {flake['id']}")['id']
        run = store.add({'id': 'run-1', 'workspace': 'default', 'task': None, 'title': 'base_flake', 'project': 'shop',
                         'client': 'claude-code', 'role': 'mend', 'session': None, 'started_at': time.time() - 5})
        pr_ci.record_filed(run, flake)
        lines = '\n'.join(dispatched.pull_request_lines(flake))
        self.assertIn(f'already filed {fix}: do not file another', lines)

    def test_its_identity_holds_as_more_prs_fail_the_same_way(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({str(r): playwright_log('auth.spec.ts') for r in (501, 502, 503)})
        first = self.found(symptoms.BASE_FLAKE)[0]
        self.open.append(pull(92, self.c, [check('frontend (firefox)', 503)]))
        symptoms.reset()
        prs.reset()
        later = self.found(symptoms.BASE_FLAKE)[0]
        self.assertEqual(len(later['prs']), 3)
        self.assertEqual(first['id'], later['id'])
        self.assertEqual(mending.attempt_key(first), mending.attempt_key(later))

    def test_its_mending_is_told_to_file_one_task_with_the_symptoms_marker(self):
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts')})
        flake = self.found(symptoms.BASE_FLAKE)[0]
        lines = '\n'.join(dispatched.pull_request_lines(flake))
        self.assertIn(f"Mend symptom: {flake['id']}", lines)
        self.assertIn('file one Task', lines)
        self.assertIn('#94', lines)


class AfterTheFix(PullRequestCase):
    def flake(self) -> dict:
        self.open = [pull(94, self.a, [check('frontend (firefox)', 501)]),
                     pull(99, self.b, [check('frontend (firefox)', 502)])]
        self.logs.update({'501': playwright_log('auth.spec.ts'), '502': playwright_log('auth.spec.ts')})
        return self.found(symptoms.BASE_FLAKE)[0]

    def mended(self, flake: dict, *, files: int = 1) -> tuple[dict, list[str]]:
        """A finished mending run of ``flake`` that filed ``files`` Tasks naming it."""
        run = store.add({'id': 'run-flake', 'workspace': 'default', 'task': None, 'title': 'base_flake',
                         'project': 'shop', 'client': 'claude-code', 'role': 'mend', 'session': None,
                         'started_at': time.time() - 5, 'refs': json.dumps({'symptom': flake})})
        filed = [tasks.create(f'Fix the Firefox sign-in flake ({n})', project='shop', status='backlog',
                              description=f"The sign-in test flakes on dev.\n\n{pr_ci.MARKER} {flake['id']}")['id']
                 for n in range(files)]
        return run, filed

    def test_the_mending_files_at_most_one_task_and_its_landing_reruns_each_waiting_run_once(self):
        flake = self.flake()
        run, filed = self.mended(flake, files=2)
        self.assertEqual(pr_ci.record_filed(run, flake), filed[0])
        self.assertEqual(pr_ci.after_fixes('default', landed={}), [])  # not landed yet
        self.assertEqual(self.reran, [])
        [done] = pr_ci.after_fixes('default', landed={filed[0]: {'landed': True}})
        self.assertEqual(sorted(self.reran), ['501', '502'])
        self.assertIn('reran run 501', ' '.join(done['lines']))
        # Once each: a later pass does nothing more.
        self.assertEqual(pr_ci.after_fixes('default', landed={filed[0]: {'landed': True}}), [])
        self.assertEqual(sorted(self.reran), ['501', '502'])
        logged = mending.list_log(workspace='default')
        self.assertTrue(any(f'{filed[0]} landed for this base failure' in entry['diagnosis'] for entry in logged))

    def test_a_pr_whose_head_cannot_hold_the_fix_is_named_on_its_task(self):
        flake = self.flake()
        run, [fix] = self.mended(flake)
        pr_ci.record_filed(run, flake)
        pr_ci.after_fixes('default', landed={fix: {'landed': True}})
        notes = [c['text'] for c in tasks.get(self.a)['comments']]
        self.assertTrue(any(f'{fix} fixed the failure' in text and '1. If its rerun fails again' in text
                            for text in notes), notes)

    def test_a_pr_whose_head_moved_since_gets_no_rerun(self):
        flake = self.flake()
        run, [fix] = self.mended(flake)
        pr_ci.record_filed(run, flake)
        self.open[0]['headRefOid'] = 'f' * 40
        prs.reset()
        [done] = pr_ci.after_fixes('default', landed={fix: {'landed': True}})
        self.assertEqual(self.reran, ['502'])
        self.assertIn('head moved', ' '.join(done['lines']))

    def test_a_run_mend_already_reran_is_not_rerun_again(self):
        flake = self.flake()
        run, [fix] = self.mended(flake)
        pr_ci.record_filed(run, flake)
        from imprint.dispatch import repairs
        self.assertTrue(repairs.rerun('501', REPO, targets=[self.a], workspace='default', reserved_by='earlier')[0])
        pr_ci.after_fixes('default', landed={fix: {'landed': True}})
        self.assertEqual(self.reran, ['501', '502'])

    def test_a_rerun_that_raises_leaves_that_pr_alone_and_finishes_the_rest_once(self):
        flake = self.flake()
        run, [fix] = self.mended(flake)
        pr_ci.record_filed(run, flake)
        from imprint.dispatch import repairs
        real = repairs.rerun

        def deleted_task(gh_run, repo, **kw):
            if gh_run == '501':
                raise LookupError(f'No task {self.a}')
            return real(gh_run, repo, **kw)
        with patch.object(repairs, 'rerun', side_effect=deleted_task):
            [done] = pr_ci.after_fixes('default', landed={fix: {'landed': True}})
            self.assertEqual(pr_ci.after_fixes('default', landed={fix: {'landed': True}}), [])
        self.assertEqual(self.reran, ['502'])
        self.assertIn('left alone', ' '.join(done['lines']))
        named = [c for c in tasks.get(self.b)['comments'] if 'fixed the failure' in c['text']]
        self.assertEqual(len(named), 1)

    def test_a_pr_that_failed_the_same_way_after_the_mending_waits_for_the_fix_too(self):
        flake = self.flake()
        run, [fix] = self.mended(flake)
        pr_ci.record_filed(run, flake)
        self.open.append(pull(92, self.c, [check('frontend (firefox)', 503)]))
        self.logs['503'] = playwright_log('auth.spec.ts')
        symptoms.reset()
        prs.reset()
        self.found()
        pr_ci.after_fixes('default', landed={fix: {'landed': True}})
        self.assertEqual(sorted(self.reran), ['501', '502', '503'])
        self.assertTrue(any('fixed the failure' in c['text'] for c in tasks.get(self.c)['comments']))

    def test_only_a_base_flake_records_a_filed_task(self):
        self.open = [pull(94, self.a, [check('python', 501)])]
        row = self.found(symptoms.PR_CI_FAILED)[0]
        run = {'id': 'r', 'workspace': 'default', 'started_at': time.time() - 5}
        self.assertIsNone(pr_ci.record_filed(run, row))


if __name__ == '__main__':
    unittest.main()
