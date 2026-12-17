"""Land gates Git pushes on the exact remote head's workflow verdict."""

import json
import threading
import time
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from imprint import needs_you, tasks
from imprint.dispatch import base_ci, deploy, dispatched, guards, loop, prs, status, store

from test_dispatch_deploy import DeployCase
from test_dispatch_loop import _until
from test_dispatch_run import _git
from test_dispatch_shepherd import PR

REPO = 'example/shop'
URL = f'https://github.com/{REPO}.git'
RUN = f'https://github.com/{REPO}/actions/runs/12'
NO_RUNS = json.dumps({'total_count': 0, 'workflow_runs': []})


def ci_question(args) -> dict | None:
    """What a ``gh`` call asks about a workflow's runs, or None for another call."""
    url = urlsplit(args[1]) if args[:1] == ('api',) else None
    if url is None or '/actions/workflows/' not in url.path or not url.path.endswith('/runs'):
        return None
    return {'workflow': url.path.split('/')[-2], **dict(parse_qsl(url.query))}


class BaseCITests(DeployCase):
    def setUp(self):
        super().setUp()
        workflow = self.other / base_ci.WORKFLOW
        workflow.parent.mkdir(parents=True)
        self.initial = self.move_base(base_ci.WORKFLOW, 'name: CI\non: push\n')
        _git(self.repo, 'pull', '-q', '--ff-only')
        # Git uses a disposable repo. Only the CI client's view of its URL is GitHub.
        self.mock_patch(prs, 'github_repo', return_value=REPO)
        self.mock_patch(prs, 'available', return_value=True)
        self.answers = {}
        self.gh = self.mock_patch(prs, '_gh', side_effect=self.answer)
        self.clock = self.mock_patch(base_ci, 'time', wraps=time)
        self.clock.time.return_value = time.time()
        self.clock.monotonic.return_value = 100
        base_ci._last_probe.clear()
        self.addCleanup(base_ci._last_probe.clear)
        self.addCleanup(lambda: self.assertTrue(_until(lambda: not base_ci._checking, timeout=5)))

    def mock_patch(self, obj, name, **kwargs):
        patcher = patch.object(obj, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def answer(self, *args, optional=True):
        asked = ci_question(args)
        if asked is None:
            return '[]'  # unrelated PR lookup or generic Mend symptom
        self.assertEqual((asked['workflow'], asked['event']), ('ci.yml', 'push'))
        head, branch = asked['head_sha'], asked['branch']
        answer = self.answers.get((branch, head), self.answers.get(head))
        if isinstance(answer, Exception):
            raise answer
        if not answer:
            return NO_RUNS
        run = dict(head_sha=head, head_branch=branch, event='push', status='completed',
                   conclusion='success', html_url=RUN)
        return json.dumps({'total_count': 1, 'workflow_runs': [{**run, **answer}]})

    def ci_calls(self):
        return [call for call in self.gh.call_args_list if ci_question(call.args)]

    def tick(self):
        result = self.dispatcher.land()
        self.assertTrue(_until(lambda: not base_ci._checking, timeout=5))
        return result

    def advance(self, seconds=base_ci.PROBE_EVERY):
        self.clock.time.return_value += seconds
        self.clock.monotonic.return_value += seconds

    def ci_rows(self):
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            return [row for row in needs_you.rows('default')['rows']
                    if row['id'].startswith('symptom:land_ci:')]

    def another_task(self):
        task = tasks.create('Add another file', project='shop', status='ready', acceptance=['other file'])['id']
        actor = tasks.agent('conversation:another-worker', name='smith', client='codex')
        tasks.claim(task, actor=actor)
        branch = f'task/{task[2:]}-another-file'.lower()
        _git(self.other, 'checkout', '-q', '-b', branch, self.initial)
        (self.other / 'other.txt').write_text('second task')
        _git(self.other, 'add', 'other.txt')
        _git(self.other, 'commit', '-qm', 'Add other file')
        _git(self.other, 'push', '-q', 'origin', branch)
        tasks.checkpoint(task, 'worked', branch=branch, commit=self.remote(branch), actor=actor)
        tasks.move(task, 'review', actor=actor)
        tasks.move(task, 'done', actor=tasks.USER)
        _git(self.other, 'checkout', '-q', 'dev')
        return task

    def test_the_question_uses_no_option_an_older_gh_refuses(self):
        # Ubuntu 24.04's gh (2.45) has no `run list --all`: Land waited there for a verdict it could never read.
        branch, head = 'feature/aqym8-trial', 'a' * 40
        self.answers[branch, head] = {'conclusion': 'success'}
        self.assertEqual(base_ci._verdict(REPO, branch, head), ('green', ''))
        [call] = self.ci_calls()
        self.assertEqual(call.args, ('api', f'repos/{REPO}/actions/workflows/ci.yml/runs?'
                                            f'branch=feature%2Faqym8-trial&event=push&head_sha={head}&per_page=1'))

    def test_exact_merge_head_blocks_the_second_task_and_reports_red(self):
        first = self.person_done()
        second = self.another_task()
        moved = self.move_base('outside.txt', 'change outside Land')
        self.answers[moved] = {'conclusion': 'success'}
        self.assertIsNone(self.tick())
        self.assertEqual(len(self.ci_calls()), 1)
        self.assertEqual(self.tick()['task'], self.task)
        pushed = self.remote('dev')
        self.assertNotEqual(pushed, first['commit'])
        self.assertTrue(self.in_remote_dev(first['commit']))

        for answer in ({'head_sha': first['commit']}, {'event': 'pull_request'},
                       {'conclusion': 'cancelled'}, {'status': 'in_progress'}):
            self.answers[pushed] = answer
            self.advance()
            self.assertIsNone(self.tick())
            self.assertEqual(self.remote('dev'), pushed)
        self.answers[pushed] = {'conclusion': 'failure'}
        self.advance()
        self.assertIsNone(self.tick())
        [row] = self.ci_rows()
        self.assertIn(pushed, row['reason'])
        self.assertIn(self.task, row['reason'])
        self.assertEqual(row['links'][0]['url'], RUN)
        self.assertIsNone(row['task'])  # visible independently of the Done Task

        self.advance(4 * 60 * 60)
        base_ci._last_probe.clear()  # a restarted dispatcher forgets probe cadence only
        self.dispatcher = loop.Dispatcher(interval=0)
        self.answers[pushed] = prs.GitHubError('temporarily unavailable')
        self.assertIsNone(self.tick())
        self.assertEqual([r['id'] for r in self.ci_rows()], [row['id']])
        tasks.comment(second, 'Try again', actor=tasks.USER)
        self.assertIsNone(self.tick())
        self.assertEqual(self.remote('dev'), pushed)

        self.answers[pushed] = {'conclusion': 'success'}
        self.advance()
        run = self.tick() or self.tick()  # background poll observes the successful rerun
        self.assertEqual(self.ci_rows(), [])
        self.assertEqual(run['task'], second)

    def test_approved_pr_holds_for_an_initial_red_base_and_follows_external_head(self):
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})
        with patch.dict('os.environ', {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(self.task)['outcome'], 'review')
        work = tasks.handoff(self.task)
        self.mock_patch(prs, 'pull_request', return_value={
            **PR, 'headRefName': work['branch'], 'headRefOid': work['commit'],
        })
        self.answers[self.initial] = {'conclusion': 'failure'}
        self.assertIsNone(self.tick())
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        moved = self.move_base('external.txt', 'new head')
        self.answers[moved] = {'conclusion': 'cancelled'}
        self.advance()
        self.assertIsNone(self.tick())
        self.assertEqual(self.remote('dev'), moved)
        self.assertEqual(len(self.ci_rows()), 1)
        self.answers[moved] = {'conclusion': 'success'}
        self.advance()
        run = self.tick() or self.tick()
        self.assertEqual(run['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')

    def test_unknown_timeout_survives_restart_and_reports_once(self):
        self.person_done()
        self.assertIsNone(self.tick())
        since = store.base_ci(REPO, 'dev')['since']
        self.advance(59 * 60)
        base_ci._last_probe.clear()
        self.dispatcher = loop.Dispatcher(interval=0)
        self.assertIsNone(self.tick())
        self.assertEqual(store.base_ci(REPO, 'dev')['since'], since)
        self.advance(60)
        with patch.object(deploy, '_merge_and_push', return_value=None), patch.object(base_ci, '_report') as report:
            self.assertIsNone(self.tick())
            self.assertIsNone(self.tick())
        self.assertEqual(report.call_count, 1)
        self.assertIn('timed out', base_ci.status_notes('default')[0])
        self.assertEqual(self.tick()['outcome'], 'deployed')

    def test_competing_push_requires_a_new_verdict(self):
        self.person_done()
        self.answers[self.initial] = {'conclusion': 'success'}
        self.assertIsNone(self.tick())
        original = deploy._merge_and_push

        def race(*args):
            self.move_base('race.txt', 'competing push')
            return original(*args)

        with patch.object(deploy, '_merge_and_push', side_effect=race):
            self.assertIsNone(self.tick())
        moved = self.remote('dev')
        self.assertNotEqual(moved, self.initial)
        self.assertIsNone(self.tick())
        self.assertEqual(self.remote('dev'), moved)
        self.answers[moved] = {'conclusion': 'success'}
        self.advance()
        self.assertIsNone(self.tick())
        self.assertEqual(self.tick()['outcome'], 'deployed')

    def test_ci_failure_after_the_only_task_lands_still_appears_and_recovers(self):
        self.person_done()
        self.answers[self.initial] = {'conclusion': 'success'}
        self.assertIsNone(self.tick())
        self.assertEqual(self.tick()['outcome'], 'deployed')
        pushed = self.remote('dev')
        self.assertEqual(deploy.candidates('default'), [])

        self.answers[pushed] = {'conclusion': 'failure'}
        self.assertIsNone(self.tick())
        [row] = self.ci_rows()
        self.assertIn(self.task, row['reason'])
        self.answers[pushed] = {'conclusion': 'success'}
        self.advance()
        self.assertIsNone(self.tick())
        self.assertEqual(self.ci_rows(), [])

    def test_missing_gh_preserves_landing_and_reports_once(self):
        self.person_done()
        self.another_task()
        with patch.object(prs, 'available', return_value=False), patch.object(base_ci, '_report') as report:
            self.assertEqual(self.tick()['outcome'], 'deployed')
            self.assertEqual(self.tick()['outcome'], 'deployed')
        self.assertEqual(report.call_count, 1)
        self.assertEqual(self.ci_calls(), [])

    def test_slow_probe_is_deduplicated_and_leaves_an_unrelated_base_free(self):
        self.person_done()
        second = self.another_task()
        _git(self.repo, 'push', '-q', 'origin', 'dev:main')
        self.answers['main', self.initial] = {'conclusion': 'success'}
        entered, release = threading.Event(), threading.Event()
        probe_expired = threading.Event()
        landing_thread = threading.current_thread()

        def answer(*args, optional=True):
            if (ci_question(args) or {}).get('branch') == 'dev':
                self.assertIsNot(threading.current_thread(), landing_thread,
                                 'Land ran the CI probe inline')
                entered.set()
                # The foreground performs several real Git operations on Windows.
                # This deadline is only a watchdog for a stuck landing pass.
                if not release.wait(60):
                    probe_expired.set()
                return NO_RUNS
            return self.answer(*args)

        self.gh.side_effect = answer
        try:
            self.assertIsNone(self.dispatcher.land())
            self.assertTrue(entered.wait(30), 'The dev CI probe did not start')
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(len(self.ci_calls()), 1)
            with patch.object(guards, 'recorded_base', side_effect=lambda task, _: 'dev' if task == self.task else 'main'), \
                    patch.dict('os.environ', {'IMPRINT_DISPATCH_DEPLOY_BRANCHES': 'main'}):
                self.assertIsNone(self.dispatcher.land())
                self.assertTrue(_until(lambda: store.base_ci(REPO, 'main')['verdict'] == 'green'))
                self.assertEqual(self.dispatcher.land()['task'], second)
            self.assertEqual(self.remote('dev'), self.initial)
            self.assertFalse(probe_expired.is_set(), 'Land did not finish while the dev CI probe was pending')
        finally:
            release.set()

    def test_failure_from_a_head_replaced_during_the_probe_is_ignored(self):
        self.person_done()
        entered, release = threading.Event(), threading.Event()

        def answer(*args, optional=True):
            if (ci_question(args) or {}).get('head_sha') == self.initial:
                entered.set()
                if not release.wait(10):
                    raise AssertionError('Dispatcher waited for the CI probe')
            return self.answer(*args)

        self.answers[self.initial] = {'conclusion': 'failure'}
        self.gh.side_effect = answer
        try:
            self.assertIsNone(self.dispatcher.land())
            self.assertTrue(entered.wait(5))
            moved = self.move_base('replaced.txt', 'replaces the checked base')
        finally:
            release.set()
        self.assertTrue(_until(lambda: not base_ci._checking, timeout=5))
        self.assertEqual(self.ci_rows(), [])
        self.assertIsNone(self.tick())
        self.assertEqual(store.base_ci(REPO, 'dev')['head'], moved)
        self.assertEqual(self.remote('dev'), moved)

    def test_an_expired_green_verdict_is_refreshed_before_landing(self):
        self.person_done()
        self.answers[self.initial] = {'conclusion': 'success'}
        self.assertIsNone(self.tick())
        self.assertEqual(store.base_ci(REPO, 'dev')['verdict'], 'green')

        self.advance()
        self.answers[self.initial] = {'conclusion': 'failure'}
        self.assertIsNone(self.tick())
        self.assertEqual(self.remote('dev'), self.initial)
        self.assertEqual(len(self.ci_rows()), 1)
