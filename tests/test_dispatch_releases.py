"""When landed work waits for a release, Mend offers the person a prerelease from a green base commit (ADR 0332).

A real repository with a bare remote holds the project; ``gh`` is a stub behind
the real GitHub gate that answers the base's CI run, the releases, the release
workflow's dispatch and its runs, and counts every call.
"""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, landing, tasks, workspace_policy
from imprint.dispatch import dispatched, github, mending, prs, releases, symptoms
from imprint.tasks import merge, questions

REPO = 'alex/shop'


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=Alex Example', '-c', 'user.email=alex@example.test',
                           *args], capture_output=True, text=True, check=True).stdout.strip()


def stamp(at: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at))


class ReleaseCase(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(root / 'data'), 'IMPRINT_WORKSPACE': 'default'})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        # Some of these tests reach code that opens agent_activity's database in this data folder;
        # close it before the folder goes, or Windows refuses to delete the open file.
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        # These tests give the landing answers themselves. Reading symptoms can start landing's
        # background refresh (ADR 0302), which outlived a test and held workspace-policy.sqlite3
        # open while Windows deleted this folder (WinError 32 on CI, 2026-12-03).
        later = patch.object(landing, '_refresh_later')
        later.start()
        self.addCleanup(later.stop)
        for forget in (prs.reset, symptoms.reset, github._said_held.clear):
            forget()
            self.addCleanup(forget)
        self.bare, self.work = root / 'shop.git', root / 'shop'
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'dev', str(self.bare)], check=True)
        subprocess.run(['git', 'clone', '-q', str(self.bare), str(self.work)], check=True, capture_output=True)
        self.old = self.commit('first.txt', 'First')
        git(self.work, 'push', '-q', 'origin', 'HEAD:dev')
        workspace_policy.map_project('shop', str(self.work))
        self.asked: list[tuple] = []
        self.ci: dict | None = None
        self.published: list[dict] = []
        self.release_runs: list[dict] = []
        for stub in (patch.object(github, '_run', side_effect=self.gh),
                     patch.object(prs, 'available', return_value=True),
                     patch.object(prs, 'github_repo', side_effect=lambda url: REPO if url else None)):
            stub.start()
            self.addCleanup(stub.stop)
        quiet = contextlib.redirect_stderr(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def commit(self, name: str, message: str) -> str:
        (self.work / name).write_text(message + '\n')
        git(self.work, 'add', name)
        git(self.work, 'commit', '-q', '-m', message)
        return git(self.work, 'rev-parse', 'HEAD')

    def push(self) -> str:
        git(self.work, 'push', '-q', 'origin', 'HEAD:dev')
        return git(self.work, 'rev-parse', 'HEAD')

    def gh(self, args, body, timeout):
        args = tuple(args)
        self.asked.append(args)
        option = lambda name: args[args.index(name) + 1]  # noqa: E731
        if args == ('api', 'rate_limit'):
            raise github.GitHubError('gh: not asked here')
        if args[:2] == ('run', 'list') and option('--workflow') == 'ci.yml':
            return json.dumps([self.ci] if self.ci else [])
        if args[:2] == ('release', 'list'):
            return json.dumps(self.published)
        if args[:2] == ('workflow', 'run'):
            return ''
        if args[:2] == ('run', 'list') and option('--event') == 'workflow_dispatch':
            return json.dumps(self.release_runs)
        raise AssertionError(args)

    def calls(self, *prefix) -> list[tuple]:
        return [a for a in self.asked if a[:len(prefix)] == prefix]

    def landed_task(self, title: str, commit: str, *, tag: bool = True) -> str:
        """A Done Task whose work is ``commit`` on dev, tagged needs-release."""
        made = tasks.create(title, project='shop', status='ready', acceptance=['ok'],
                            tags=[releases.NEEDS_RELEASE] if tag else [])['id']
        worker = tasks.agent(f'conversation:{made}', client='codex')
        tasks.claim(made, actor=worker)
        tasks.checkpoint(made, 'done', branch=f'task/{made[2:]}-work', commit=commit, actor=worker)
        tasks.move(made, 'review', actor=worker)
        tasks.move(made, 'done', actor=tasks.USER)
        return made

    def green(self, sha: str, conclusion: str = 'success') -> None:
        self.ci = {'databaseId': 77, 'headSha': sha, 'conclusion': conclusion,
                   'url': f'https://github.com/{REPO}/actions/runs/77', 'updatedAt': stamp(time.time() - 60)}

    def release_at(self, sha: str, tag: str) -> None:
        git(self.work, 'tag', tag, sha)
        git(self.work, 'push', '-q', 'origin', tag)
        self.published.insert(0, {'tagName': tag, 'isPrerelease': True, 'isDraft': False,
                                  'publishedAt': stamp(time.time() - 3600)})

    def due(self, landed: dict) -> list[dict]:
        releases.check('default', landed=landed)
        return [row for row in symptoms.compute('default', ci=symptoms.CACHED) if row['kind'] == symptoms.RELEASE_DUE]

    def ready(self) -> tuple[str, str, dict]:
        """A Task whose landed work is on dev, and dev's CI green on a tip carrying it, released by nothing."""
        work = self.commit('fix.txt', 'Fix landing (T-whatever)')
        tip = self.push()
        task = self.landed_task('Fix landing', work)
        self.green(tip)
        return task, tip, {task: {'landed': True}}


class ReleaseDue(ReleaseCase):
    def test_due_when_waiting_work_is_in_a_green_commit_no_release_carries(self):
        task, tip, landed = self.ready()
        [row] = self.due(landed)
        self.assertEqual((row['sha'], row['tasks'], row['base']), (tip, [task], 'dev'))
        self.assertIn(task, row['facts'])
        self.assertIn(tip[:12], row['facts'])
        self.assertIn('actions/runs/77', row['facts'])

    def test_not_due_while_ci_failed_or_is_green_only_on_a_commit_without_the_work(self):
        task, tip, landed = self.ready()
        self.green(tip, conclusion='failure')
        self.assertEqual(self.due(landed), [])
        releases.reset()
        self.green(self.old)  # green, but before the work
        self.assertEqual(self.due(landed), [])

    def test_not_due_when_a_release_carries_the_commit_or_already_carries_the_work(self):
        task, tip, landed = self.ready()
        self.release_at(tip, 'v1.0.0-dev.1')
        self.assertEqual(self.due(landed), [])
        releases.reset()
        newer = self.commit('more.txt', 'More')
        self.green(self.push())
        self.assertEqual(self.due(landed), [])  # its Task is in v1.0.0-dev.1 already: nothing waits
        self.assertIsNotNone(newer)

    def test_not_due_without_landed_work_and_then_no_gh_call_is_made(self):
        work = self.commit('fix.txt', 'Fix')
        self.green(self.push())
        task = self.landed_task('Fix', work)
        self.assertEqual(self.due({task: {'landed': False}}), [])
        untagged = self.landed_task('Other', work, tag=False)
        self.assertEqual(self.due({untagged: {'landed': True}}), [])
        self.assertEqual(self.asked, [])

    def test_the_release_check_costs_at_most_one_call_per_ttl_per_project(self):
        task, tip, landed = self.ready()
        for _ in range(3):
            self.due(landed)
        self.assertEqual(len(self.calls('release', 'list')), 1)
        self.assertEqual(len(self.calls('run', 'list')), 1)

    def test_a_task_a_stopgap_waits_for_is_waiting_too(self):
        from imprint import config_schema
        work = self.commit('fix.txt', 'Fix')
        self.green(self.push())
        task = self.landed_task('Fix', work, tag=False)
        self.assertEqual(self.due({task: {'landed': True}}), [])
        config_schema.set_value('dispatch.unlanded_limit', '0', until_tasks=task)  # a stopgap until it ships
        releases.reset()
        [row] = self.due({task: {'landed': True}})
        self.assertEqual(row['tasks'], [task])

    def test_one_mending_per_commit(self):
        task, tip, landed = self.ready()
        [row] = self.due(landed)
        self.assertEqual(mending.attempt_key(row), f"release_due:device:{row['device']}:{row['id']}")


class TheQuestion(ReleaseCase):
    def asked_offer(self) -> tuple[dict, str, str]:
        task, tip, landed = self.ready()
        [row] = self.due(landed)
        with patch.object(releases, 'check', side_effect=lambda ws, landed=None: releases._found[ws][1]):
            lines = '\n'.join(dispatched.release_lines(row))
        [offer] = releases._offers('default')
        self.assertIn(offer['question_task'], lines)
        return offer, task, tip

    def answer(self, offer: dict, index: int) -> None:
        """The person picks option ``index`` (0 is build, 1 is not now); the Board numbers them from 1."""
        tasks.answer(offer['question_task'], option=index + 1, actor=tasks.USER)

    def test_it_names_the_tasks_commit_and_ci_run_and_is_never_assumed(self):
        offer, task, tip = self.asked_offer()
        state = tasks.get(offer['question_task'])
        [asked] = state['questions']
        self.assertEqual(asked['category'], 'access')
        self.assertEqual(asked['options'], [f'Build a prerelease from dev@{tip[:12]}', 'Not now'])
        self.assertIn(task, asked['text'])
        self.assertIn('actions/runs/77', asked['text'])
        self.assertIn(tip, state['description'])
        self.assertEqual(questions.assume_due('default', hours=0, now=time.time() + 10 ** 6), [])
        self.assertIsNone(tasks.get(offer['question_task'])['questions'][0].get('answer'))
        # Asked once: the symptom no longer shows for this commit, and the mending's retry asks nothing new.
        self.assertEqual([r for r in symptoms.compute('default', ci=symptoms.CACHED)
                          if r['kind'] == symptoms.RELEASE_DUE], [])
        self.assertEqual(len(releases._offers('default')), 1)

    def test_yes_runs_the_release_workflow_on_the_base_once(self):
        offer, task, tip = self.asked_offer()
        self.answer(offer, 0)
        releases.follow('default')
        releases.follow('default')
        self.assertEqual(self.calls('workflow', 'run'), [('workflow', 'run', 'release.yml', '--repo', REPO, '--ref', 'dev')])
        self.assertTrue(any('Started release.yml on dev' in c['text'] for c in tasks.get(offer['question_task'])['comments']))

    def test_the_projects_own_workflow_runs(self):
        releases.set_workflow('shop', 'build-release.yml')
        offer, task, tip = self.asked_offer()
        self.answer(offer, 0)
        releases.follow('default')
        self.assertEqual(self.calls('workflow', 'run')[0][2], 'build-release.yml')

    def test_nothing_runs_when_the_base_moved_since(self):
        offer, task, tip = self.asked_offer()
        self.commit('later.txt', 'Later')
        self.push()
        self.answer(offer, 0)
        releases.follow('default')
        releases.follow('default')
        self.assertEqual(self.calls('workflow', 'run'), [])
        moved = [c for c in tasks.get(offer['question_task'])['comments'] if 'moved past' in c['text']]
        self.assertEqual(len(moved), 1)

    def test_a_failed_release_run_is_told_once_and_never_run_again(self):
        offer, task, tip = self.asked_offer()
        self.answer(offer, 0)
        releases.follow('default')
        self.release_runs = [{'databaseId': 9, 'status': 'completed', 'conclusion': 'failure', 'headSha': tip,
                              'url': f'https://github.com/{REPO}/actions/runs/9', 'createdAt': stamp(time.time())}]
        releases._runs.clear()
        releases.follow('default')
        releases._runs.clear()
        releases.follow('default')
        told = [c for c in tasks.get(offer['question_task'])['comments'] if 'ended failure' in c['text']]
        self.assertEqual(len(told), 1)
        self.assertEqual(len(self.calls('workflow', 'run')), 1)
        self.assertEqual(releases._offers('default')[0]['state'], 'failed')

    def test_a_published_release_is_told_and_the_question_task_is_done(self):
        offer, task, tip = self.asked_offer()
        self.answer(offer, 0)
        releases.follow('default')
        self.release_runs = [{'databaseId': 9, 'status': 'completed', 'conclusion': 'success', 'headSha': tip,
                              'url': f'https://github.com/{REPO}/actions/runs/9', 'createdAt': stamp(time.time())}]
        self.published.insert(0, {'tagName': 'v1.0.0-dev.2', 'isPrerelease': True, 'isDraft': False,
                                  'publishedAt': stamp(time.time() + 5)})
        releases._runs.clear()
        releases._listed.clear()
        releases.follow('default')
        state = tasks.get(offer['question_task'])
        self.assertEqual(state['status'], 'done')
        self.assertTrue(any('Published v1.0.0-dev.2' in c['text'] and 'Installing it stays yours' in c['text']
                            for c in state['comments']))

    def test_not_now_runs_nothing_and_quiets_the_base_for_a_day(self):
        offer, task, tip = self.asked_offer()
        self.answer(offer, 1)
        releases.follow('default')
        self.assertEqual(self.calls('workflow', 'run'), [])
        self.commit('newer.txt', 'Newer')
        self.green(self.push())
        releases.reset()
        self.assertEqual(self.due({task: {'landed': True}}), [])

    def test_a_dispatched_session_cannot_answer_it_or_act_on_it(self):
        offer, task, tip = self.asked_offer()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            with self.assertRaises(PermissionError):
                self.answer(offer, 0)
            with self.assertRaises(PermissionError):
                releases.set_workflow('shop', 'other.yml')
        self.answer(offer, 0)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            self.assertEqual(releases.follow('default'), [])
        self.assertEqual(self.calls('workflow', 'run'), [])


class TheWorkflowSetting(ReleaseCase):
    def test_a_project_names_its_release_workflow_and_paired_devices_take_only_a_file_name(self):
        self.assertEqual(releases.workflow('shop'), 'release.yml')
        self.assertEqual(releases.set_workflow('shop', 'build-release.yml'), 'build-release.yml')
        self.assertEqual(releases.workflow('shop'), 'build-release.yml')
        with self.assertRaises(ValueError):
            releases.set_workflow('shop', '../../evil.sh')
        self.assertTrue(merge._setting_ok('release:shop', 'release.yml'))
        self.assertFalse(merge._setting_ok('release:shop', 'rm -rf /'))


if __name__ == '__main__':
    unittest.main()
