"""One pull request per reviewed Task where Deploy may not push (ADR 0290).

A stub ``gh`` stands in at ``prs._gh``: it keeps one repository's pull
requests in memory, answers ``gh pr list``/``create``/``edit`` as gh does,
and refuses a pull request whose head is not on the remote. A merge "on
GitHub" is a merge commit pushed to the bare remote by another copy.
"""

import contextlib
import json
import os
import threading
import time
from unittest.mock import patch

from imprint import config_schema, landing, needs_you, tasks
from imprint.dispatch import deploy, dispatched, git, guards, pr_landing, prs, status, store

from test_adr_landing import README as ADR_README, entry, name, record, row
from test_dispatch_deploy import DeployCase, _out
from test_dispatch_run import _git


class FakeGitHub:
    """``gh`` for one repository, alex/shop, whose git remote is ``bare``."""

    def __init__(self, bare):
        self.bare = bare
        self.prs: list[dict] = []
        self.calls: list[tuple] = []

    def gh(self, *args, body=None, optional=True):
        self.calls.append(args)
        a = list(args)
        option = lambda name: a[a.index(name) + 1]  # noqa: E731
        assert option('--repo') == 'alex/shop', args
        if a[:2] == ['pr', 'list']:
            fields = option('--json').split(',')
            # One branch's pull requests of any state, or every open one (ADR 0326's batch).
            found = [{key: pr.get(key) for key in fields} for pr in reversed(self.prs)
                     if (pr['headRefName'] == option('--head') if '--head' in a else pr['state'] == 'OPEN')]
            return json.dumps(found[:int(option('--limit'))])
        if a[:2] == ['pr', 'create']:
            head, base = option('--head'), option('--base')
            if _out('--git-dir', str(self.bare), 'branch', '--list', head) == '':
                raise prs.GitHubError(f'gh: Head ref must be a branch ({head})')
            if any(pr['state'] == 'OPEN' and pr['headRefName'] == head and pr['baseRefName'] == base for pr in self.prs):
                raise prs.GitHubError(f'gh: a pull request for branch "{head}" into branch "{base}" already exists')
            number = len(self.prs) + 1
            url = f'https://github.com/alex/shop/pull/{number}'
            self.prs.append({'number': number, 'url': url, 'state': 'OPEN', 'isDraft': False, 'reviewDecision': '',
                             'baseRefName': base, 'headRefName': head, 'statusCheckRollup': [], 'mergeCommit': None,
                             'title': option('--title'), 'body': body})
            return url + '\n'
        if a[:2] == ['pr', 'edit']:
            pr = self.prs[int(a[2]) - 1]
            pr['body'] = body
            return pr['url'] + '\n'
        raise AssertionError(f'gh was asked something it does not answer here: {args}')

    def created(self) -> int:
        return sum(1 for call in self.calls if call[:2] == ('pr', 'create'))

    def edited(self) -> int:
        return sum(1 for call in self.calls if call[:2] == ('pr', 'edit'))


class PullRequestCase(DeployCase):
    """A project whose work starts from main, the remote's default branch, which Deploy may not push to."""

    def setUp(self):
        super().setUp()
        prs.reset()
        self.addCleanup(prs.reset)
        self.github = FakeGitHub(self.bare)
        for stub in (patch.object(prs, '_gh', side_effect=self.github.gh),
                     patch.object(prs, 'available', return_value=True),
                     patch.object(prs, 'github_repo', side_effect=lambda url: 'alex/shop' if url else None),
                     patch.object(prs, 'TTL', 0.0)):  # every lookup asks the stub
            stub.start()
            self.addCleanup(stub.stop)
        _git(self.repo, 'checkout', '-q', '-b', 'main', '--track', 'origin/main')
        tasks.move(self.task, 'cancelled', actor=tasks.USER)  # the suite's Task on dev
        self.task = tasks.create('Work from main', project='shop', status='ready', acceptance=['ok'])['id']

    def notes(self, marker: str) -> list[str]:
        return [e['data']['text'] for e in tasks.history(self.task)
                if e['kind'] == 'comment' and e['actor'] == 'system' and marker in e['data'].get('text', '')]

    def waiting_rows(self) -> list[dict]:
        """The Task's entries under Needs you's Waiting to land (ADR 0288), computed afresh."""
        landing.reset()
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            return [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing' and r['task'] == self.task]

    def merge_on_github(self, number: int) -> str:
        """The person merges the pull request on GitHub: a merge commit on main."""
        pr = self.github.prs[number - 1]
        head = pr['headRefName']
        _git(self.other, 'fetch', '-q', 'origin', f'+refs/heads/{head}:refs/remotes/origin/{head}',
             '+refs/heads/main:refs/remotes/origin/main')
        _git(self.other, 'checkout', '-q', '-B', 'main', 'origin/main')
        _git(self.other, 'merge', '-q', '--no-ff', '-m', f'Merge pull request #{number} from alex/{head}',
             f'origin/{head}')
        _git(self.other, 'push', '-q', 'origin', 'main')
        oid = _out('-C', str(self.other), 'rev-parse', 'HEAD')
        pr.update(state='MERGED', mergeCommit={'oid': oid})
        return oid

    def commit_on(self, branch: str, name: str, text: str, message: str, *, start: str | None = None) -> str:
        """A commit on ``branch`` (made from ``start`` when given), pushed, from the other copy."""
        _git(self.other, 'fetch', '-q', 'origin', '+refs/heads/*:refs/remotes/origin/*')
        _git(self.other, 'checkout', '-q', '-B', branch, start or f'origin/{branch}')
        (self.other / name).write_text(text)
        _git(self.other, 'add', name)
        _git(self.other, 'commit', '-q', '-m', message)
        _git(self.other, 'push', '-q', 'origin', f'{branch}:{branch}')
        return _out('-C', str(self.other), 'rev-parse', 'HEAD')

    def commit_files(self, branch: str, files: dict[str, str], message: str, *, start: str = 'origin/main') -> str:
        _git(self.other, 'fetch', '-q', 'origin')
        _git(self.other, 'checkout', '-q', '-B', branch, start)
        for path, content in files.items():
            dest = self.other / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding='utf-8')
        _git(self.other, 'add', '-A')
        _git(self.other, 'commit', '-qm', message)
        _git(self.other, 'push', '-q', 'origin', branch)
        return _out('-C', str(self.other), 'rev-parse', 'HEAD')

    @staticmethod
    def adr_files(*slugs: str) -> dict[str, str]:
        records = list(enumerate(slugs, 1))
        files = {f'docs/adr/{name(n, slug)}': record(n, slug.title()) for n, slug in records}
        files['docs/adr/README.md'] = ADR_README.format(
            current='\n'.join(entry(n, slug, slug.title()) for n, slug in records) + '\n',
            proposed='',
            log='\n'.join(row(n, slug, slug.title()) for n, slug in records))
        return files

    def worked_by_hand(self, task: str, branch: str, commit: str, name: str) -> None:
        """An agent's checkpoint of ``commit`` on ``branch``, and the Task in Review."""
        worker = tasks.agent(f'conversation:{name}', client='codex')
        tasks.claim(task, actor=worker)
        tasks.checkpoint(task, f'{name} done', branch=branch, commit=commit, actor=worker)
        tasks.move(task, 'review', actor=worker)

    def round_again(self) -> str:
        """The Task goes round again: a worker adds a commit naming it, and a Dispatched review passes it."""
        branch = tasks.handoff(self.task)['branch']
        commit = self.commit_on(branch, 'more.txt', 'more\n', f'Add more.txt ({self.task})')
        tasks.move(self.task, 'ready', actor=tasks.USER)
        self.worked_by_hand(self.task, branch, commit, 'second-round')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        return commit

    def stacked(self, touches: str = 'b.txt') -> dict:
        """Another Task's unlanded work beneath this Task's branch; this Task reviewed and Done.
        ``touches``: the file this Task's own commit writes."""
        earlier = tasks.create('Earlier work', project='shop', status='ready', acceptance=['ok'])['id']
        under = f'task/{earlier[2:]}-earlier-work'
        a_commit = self.commit_on(under, 'a.txt', 'a\n', f'Earlier work ({earlier})', start='origin/main')
        worker = tasks.agent('conversation:earlier', client='codex')
        tasks.claim(earlier, actor=worker)
        tasks.checkpoint(earlier, 'Earlier work', branch=under, commit=a_commit, actor=worker)
        branch = f'task/{self.task[2:]}-work-from-main'
        b_commit = self.commit_on(branch, touches, 'b\n', f'This work ({self.task})', start=under)
        self.worked_by_hand(self.task, branch, b_commit, 'this')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        return {'earlier': earlier, 'under': under, 'a': a_commit, 'b': b_commit, 'branch': branch,
                'land': f'land/{self.task}-work-from-main'}


class OpenTests(PullRequestCase):
    def test_an_adr_collision_is_resolved_on_a_separate_pr_head(self):
        start = self.commit_files('main', self.adr_files('first'), 'Initial record')
        branch = f'task/{self.task[2:]}-work-from-main'
        files = self.adr_files('first', 'mine')
        files['decision.md'] = 'See [ADR 0002](docs/adr/0002-mine.md).\n'
        work = self.commit_files(branch, files, f'Add a decision ({self.task})', start=start)
        self.worked_by_hand(self.task, branch, work, 'adr-worker')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        published = self.commit_files('main', self.adr_files('first', 'theirs'), 'Publish ADR 0002')

        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'pull-request')
        [pr] = self.github.prs
        head = pr['headRefName']
        self.assertTrue(head.startswith('land/'))
        self.assertEqual(self.remote(f'refs/heads/{branch}'), work)
        self.assertEqual(self.remote('refs/heads/main'), published)
        self.assertIn('0002-mine.md → 0003-mine.md', pr['body'])
        previous = self.remote(f'refs/heads/{head}')
        pr['headRefOid'] = previous
        with patch.object(guards, '_fetched', {}):
            self.round_again()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.created(), 1)
        updated = self.remote(f'refs/heads/{head}')
        self.assertNotEqual(updated, previous)
        self.assertIn(previous, _out('--git-dir', str(self.bare), 'rev-list', updated).splitlines())
        # An approval on the old head must not push a newly renumbered tree to main.
        moved = self.commit_files('main', self.adr_files('first', 'theirs', 'another'), 'Publish ADR 0003')
        pr.update(headRefOid=updated, reviewDecision='APPROVED')
        config_schema.set_value('dispatch.deploy_branches', 'main')
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.created(), 1)
        self.assertEqual(self.remote('refs/heads/main'), moved)
        self.assertIn('0003-mine.md → 0004-mine.md', pr['body'])
        merged = self.merge_on_github(1)
        files = _out('--git-dir', str(self.bare), 'ls-tree', '--name-only', f'{merged}:docs/adr')
        self.assertEqual(files.splitlines(), ['0001-first.md', '0002-theirs.md', '0003-another.md', '0004-mine.md', 'README.md'])
        show = lambda path: _out('--git-dir', str(self.bare), 'show', f'{merged}:{path}')
        self.assertEqual(show('decision.md'), 'See [ADR 0004](docs/adr/0004-mine.md).')
        self.assertIn('title: ADR 0004 — Mine', show('docs/adr/0004-mine.md'))
        self.assertIn('| [0004](0004-mine.md) | 2026-12-01 | Accepted | Mine |', show('docs/adr/README.md'))
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(_out('--git-dir', str(self.bare), 'branch', '--list', head), '')

    def test_a_new_record_on_an_advanced_base_keeps_the_task_branch_as_head(self):
        """No renumbering and no index conflict: GitHub's own merge gives the same tree (T-h4r3w)."""
        start = self.commit_files('main', self.adr_files('first'), 'Initial record')
        branch = f'task/{self.task[2:]}-work-from-main'
        work = self.commit_files(branch, self.adr_files('first', 'mine'), f'Add a decision ({self.task})', start=start)
        self.worked_by_hand(self.task, branch, work, 'adr-worker')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.commit_files('main', {'unrelated.txt': 'the base moved on\n'}, 'Unrelated work')

        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [pr] = self.github.prs
        self.assertEqual(pr['headRefName'], branch)
        self.assertEqual(_out('--git-dir', str(self.bare), 'branch', '--list', 'land/*'), '')

    def test_the_current_remote_default_is_protected_even_with_a_stale_local_head(self):
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'remote', 'set-head', 'origin', 'main')
        _git(self.repo, '--git-dir', str(self.bare), 'symbolic-ref', 'HEAD', 'refs/heads/dev')
        handoff = self.passed()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.prs[0]['baseRefName'], 'dev')
        self.assertFalse(self.in_remote_dev(handoff['commit']))

    def test_a_pr_only_device_opens_then_lands_an_approved_pr_for_dev(self):
        _git(self.repo, 'checkout', '-q', 'dev')
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})
        handoff = self.passed()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [pr] = self.github.prs
        self.assertEqual(pr['baseRefName'], 'dev')
        self.assertFalse(self.in_remote_dev(handoff['commit']))
        pr.update(reviewDecision='APPROVED', headRefOid=handoff['commit'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertEqual(self.github.created(), 1)

    def test_an_approved_pr_that_now_conflicts_is_updated_with_the_landing_resolution(self):
        _git(self.repo, 'checkout', '-q', 'dev')
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})
        handoff = self.passed()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [pr] = self.github.prs
        base = self.move_base('done.txt', 'new base\n')
        pr.update(reviewDecision='APPROVED', headRefOid=handoff['commit'])

        run = self.dispatcher.land()
        self.assertEqual(run['role'], 'landing')
        self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'prepared', result['detail'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.created(), 1)
        self.assertEqual(self.remote('refs/heads/dev'), base)
        self.assertIn('Resolved the integrated changes', pr['body'])

        tip = self.remote(f"refs/heads/{handoff['branch']}")
        pr.update(reviewDecision='REVIEW_REQUIRED', headRefOid=tip)
        self.assertIsNone(self.dispatcher.land())
        pr.update(reviewDecision='APPROVED')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('refs/heads/dev'), tip)

    def test_a_reviewed_task_gets_one_pull_request_from_its_branch_into_main(self):
        handoff = self.passed()
        before = self.remote('refs/heads/main')
        run = self.dispatcher.land()
        self.assertEqual((run['role'], run['outcome']), ('land', 'pull-request'))
        self.assertEqual(self.remote('refs/heads/main'), before)  # nothing merged or pushed to main
        [pr] = self.github.prs
        self.assertEqual((pr['headRefName'], pr['baseRefName'], pr['state']), (handoff['branch'], 'main', 'OPEN'))
        self.assertTrue(pr['title'].startswith(f'{self.task}: Work from main'))
        self.assertIn(f'**{self.task} · Work from main**', pr['body'])
        self.assertIn('## Review', pr['body'])
        self.assertIn('> Checked both criteria: they hold', pr['body'])  # the passing review's comment
        self.assertIn(f"`{handoff['commit'][:12]}` Add done.txt", pr['body'])
        self.assertIn(f'/agents/?task={self.task}#board', pr['body'])
        self.assertNotIn('Left out', pr['body'])
        [note] = self.notes(pr_landing.WAITS)
        self.assertIn(f"pull request #1 for this Task into origin/main (head {handoff['branch']})", note)
        self.assertEqual(self.notes(deploy.DEFAULT_REFUSED), [])
        [row] = self.waiting_rows()
        self.assertEqual(row['landing']['reason'], landing.WAITING_MERGE)
        self.assertIn('Merge it yourself into its base.', row['reason'])
        self.assertEqual(row['links'], [{'label': 'Pull request', 'url': pr['url']}])

    def test_a_person_done_task_gets_one_pull_request_on_a_protected_base(self):
        handoff = self.person_done()
        before = self.remote('refs/heads/main')
        run = self.dispatcher.land()
        self.assertEqual((run['role'], run['outcome']), ('land', 'pull-request'))
        self.assertEqual(self.remote('refs/heads/main'), before)
        [pr] = self.github.prs
        self.assertEqual((pr['headRefName'], pr['baseRefName'], pr['state']), (handoff['branch'], 'main', 'OPEN'))
        self.assertTrue(pr['title'].startswith(f'{self.task}:'))
        self.assertIn(pr_landing.WAITS, self.notes(pr_landing.WAITS)[0])
        self.assertEqual(self.ids(), [])

    def test_a_second_pass_finds_the_pull_request_and_opens_no_other(self):
        self.passed()
        self.dispatcher.land()
        self.assertEqual(self.ids(), [])  # held while its pull request is open and the Task unchanged
        self.assertIsNone(self.dispatcher.land())
        tasks.comment(self.task, 'Any news?', actor=tasks.USER)  # a change: Deploy looks again
        self.assertEqual(self.ids(), [self.task])
        self.assertIsNone(self.dispatcher.land())  # found open and up to date
        self.assertEqual(self.ids(), [])  # and held again
        self.assertEqual((self.github.created(), self.github.edited(), len(self.github.prs)), (1, 0, 1))
        self.assertEqual(len(self.notes(pr_landing.WAITS)), 1)

    def test_a_new_checkpoint_after_another_review_updates_the_pull_request(self):
        self.passed()
        self.dispatcher.land()
        commit = self.round_again()
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'pull-request')
        self.assertIn('updated pull request #1', run['detail'])
        [pr] = self.github.prs
        self.assertEqual(self.github.created(), 1)
        self.assertIn(f'`{commit[:12]}` Add more.txt', pr['body'])
        self.assertEqual(self.remote(f"refs/heads/{pr['headRefName']}"), commit)  # its branch has the new commit
        self.assertIn('Imprint updated pull request #1', self.notes(pr_landing.WAITS)[-1])
        self.assertEqual(self.ids(), [])

    def test_with_the_shepherd_alone_main_gets_a_pull_request_and_is_never_merged(self):
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})
        self.passed()
        before = self.remote('refs/heads/main')
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.remote('refs/heads/main'), before)
        self.assertEqual(self.github.prs[0]['baseRefName'], 'main')

    def test_a_base_deploy_may_push_to_is_merged_as_before_with_gh_there(self):
        _git(self.repo, 'checkout', '-q', 'dev')
        self.task = tasks.create('Work from dev', project='shop', status='ready', acceptance=['ok'])['id']
        handoff = self.passed()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('refs/heads/dev'), handoff['commit'])
        self.assertEqual(self.github.created(), 0)


class LifecycleTests(PullRequestCase):
    def test_a_merged_pull_request_lands_the_task_with_a_deployed_note_naming_it(self):
        handoff = self.passed()
        self.dispatcher.land()
        merge = self.merge_on_github(1)
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'deployed')
        [note] = self.notes('Deployed ')
        self.assertIn(f"Deployed {handoff['commit'][:12]} to origin/main: pull request #1 merged as {merge[:12]}", note)
        self.assertIn('https://github.com/alex/shop/pull/1', note)
        self.assertEqual(deploy.candidates('default'), [])
        self.assertEqual(self.waiting_rows(), [])
        self.assertNotIn(handoff['branch'], _out('--git-dir', str(self.bare), 'branch', '--list'))

    def test_a_pull_request_closed_unmerged_goes_back_to_the_person_until_they_act(self):
        self.passed()
        self.dispatcher.land()
        self.github.prs[0]['state'] = 'CLOSED'
        self.assertIsNone(self.dispatcher.land())
        [note] = self.notes(pr_landing.CLOSED)
        self.assertIn("Imprint's pull request #1", note)
        [row] = self.waiting_rows()
        self.assertIn(pr_landing.CLOSED, row['reason'])
        self.assertIn('reopen and merge it on GitHub', row['reason'])
        self.assertEqual(row['landing']['reason'], landing.WAITING_MERGE)
        self.assertEqual(row['links'], [{'label': 'Pull request', 'url': 'https://github.com/alex/shop/pull/1'}])
        self.assertEqual(self.ids(), [])  # held: said once, until the Task changes
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(len(self.notes(pr_landing.CLOSED)), 1)
        tasks.comment(self.task, 'Open it again please', actor=tasks.USER)
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual([pr['state'] for pr in self.github.prs], ['CLOSED', 'OPEN'])

    def test_without_gh_deploy_comments_with_the_compare_link_as_before(self):
        handoff = self.passed()
        with patch.object(prs, 'available', return_value=False):
            self.assertIsNone(self.dispatcher.land())
            self.assertIsNone(self.dispatcher.land())
        [note] = self.notes(deploy.DEFAULT_REFUSED)
        self.assertIn(f"https://github.com/alex/shop/compare/main...{handoff['branch']}", note)
        self.assertEqual(self.github.calls, [])

    def test_a_task_refused_before_gh_was_there_gets_one_pull_request_once_it_is(self):
        self.passed()
        with patch.object(prs, 'available', return_value=False):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(len(self.notes(deploy.DEFAULT_REFUSED)), 1)
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')  # let through once, unasked
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.github.created(), 1)

    def test_on_a_remote_not_on_github_deploy_comments_as_before(self):
        handoff = self.passed()
        with patch.object(prs, 'github_repo', return_value=None):
            self.assertIsNone(self.dispatcher.land())
        [note] = self.notes(deploy.DEFAULT_REFUSED)
        self.assertIn(f"Merge {handoff['branch']} into main.", note)
        self.assertEqual(self.github.calls, [])


class GitHubFailureTests(PullRequestCase):
    def test_gh_failing_holds_an_open_pull_request_and_a_failed_open_is_told_once(self):
        self.passed()
        self.dispatcher.land()
        prs.reset()
        with patch.object(prs, 'TTL', 300.0), \
                patch.object(prs, '_gh', side_effect=prs.GitHubError('gh: HTTP 502')) as asked:
            self.assertEqual(self.ids(), [])  # GitHub could not say: still held
            self.assertEqual(self.ids(), [])
            # The repository's list, then the branch alone (ADR 0326), and nothing again until prs.TTL.
            self.assertEqual(asked.call_count, 2)
        self.github.prs.clear()
        prs.reset()
        with patch.object(prs, '_gh', side_effect=prs.GitHubError('gh: not logged in')):
            run = self.dispatcher.land()
            self.assertEqual(run['outcome'], 'failed')
            self.assertIn('gh: not logged in', run['detail'])
            self.assertIsNone(self.dispatcher.land())  # held until the branch, the base or the Task moves
        [note] = self.notes(deploy.FAILED)
        self.assertIn('could not deploy it to origin/main: gh: not logged in', note)

    def test_a_call_the_github_gate_holds_during_a_landing_is_tried_again_not_failed(self):
        """GitHub's stop holds even a landing's calls (ADR 0326): the deploy waits, nothing failed."""
        from imprint.dispatch import github
        self.passed()
        with patch.object(prs, '_gh', side_effect=github.Deferred('GitHub asked to wait until 12:00')):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.notes(deploy.FAILED), [])
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')  # the next pass opens it

    def test_a_pull_request_gh_opened_but_could_not_list_is_still_noted_and_held(self):
        self.passed()
        answer = self.github.gh

        def list_fails_after_create(*args, body=None, optional=True):
            if args[:2] == ('pr', 'list') and self.github.created():
                raise prs.GitHubError('gh: HTTP 502')
            return answer(*args, body=body)

        with patch.object(prs, '_gh', side_effect=list_fails_after_create):
            self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [note] = self.notes(pr_landing.WAITS)
        self.assertIn('pull request #1', note)
        self.assertIn('https://github.com/alex/shop/pull/1', note)
        self.assertEqual(self.ids(), [])  # held on its open pull request
        self.assertEqual(self.github.created(), 1)


class StackedTests(PullRequestCase):
    def test_needs_you_shares_the_done_tasks_branch_origin_history(self):
        from imprint.tasks import questions, refinement, view, work

        self.stacked()
        landing.reset()
        self.addCleanup(landing.reset)
        uid = tasks.history(self.task)[0]['task']
        reading = threading.current_thread()
        reads = []

        def waiting():
            return [row['landing']['reason'] for row in needs_you._task_rows('default')
                    if row['kind'] == 'landing' and row['task'] == self.task]

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(landing, 'READ_BUDGET', 10.0))
            stack.enter_context(patch.object(landing, '_refresh_later'))
            for module in (questions, refinement, view, work):
                def counted_events(conn, task, real=module._events):
                    if task == uid and threading.current_thread() is reading:
                        reads.append(task)
                    return real(conn, task)
                stack.enter_context(patch.object(module, '_events', side_effect=counted_events))
            self.assertEqual(waiting(), [landing.WAITING_MERGE])
            self.assertLessEqual(len(reads), 2)

            reads.clear()
            # Recompute the landing answer with the branch origin cache still warm.
            with patch.object(landing, '_cache', {}):
                self.assertEqual(waiting(), [landing.WAITING_MERGE])
            self.assertLessEqual(len(reads), 1)

    def prepare_landing(self):
        run = self.dispatcher.land()
        self.assertEqual(run['role'], 'landing')
        self.assertEqual(self.github.created(), 0)
        self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'prepared', result['detail'])

    def test_a_stacked_adr_collision_lands_only_the_tasks_pick(self):
        start = self.commit_files('main', self.adr_files('first'), 'Initial record')
        earlier = tasks.create('Earlier ADR', project='shop', status='ready', acceptance=['ok'])['id']
        under = f'task/{earlier[2:]}-earlier'
        inherited = self.commit_files(under, self.adr_files('first', 'inherited'), f'Earlier ADR ({earlier})', start=start)
        worker = tasks.agent('conversation:earlier-adr', client='codex')
        tasks.claim(earlier, actor=worker)
        tasks.checkpoint(earlier, 'Earlier ADR', branch=under, commit=inherited, actor=worker)
        branch = f'task/{self.task[2:]}-work-from-main'
        work = self.commit_files(branch, self.adr_files('first', 'inherited', 'mine'),
                                 f'Add my ADR ({self.task})', start=inherited)
        self.worked_by_hand(self.task, branch, work, 'stacked-adr')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.commit_files('main', self.adr_files('first', 'second', 'third'), 'Publish ADRs 0002 and 0003')

        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [pr] = self.github.prs
        tip = self.remote(f"refs/heads/{pr['headRefName']}")
        self.assertIn(f'(cherry picked from commit {work})',
                      _out('--git-dir', str(self.bare), 'show', '-s', '--format=%B', tip))
        files = _out('--git-dir', str(self.bare), 'ls-tree', '--name-only', f'{tip}:docs/adr')
        self.assertEqual(files.splitlines(), ['0001-first.md', '0002-second.md', '0003-third.md',
                                              '0004-mine.md', 'README.md'])
        self.assertIn('title: ADR 0004 — Mine',
                      _out('--git-dir', str(self.bare), 'show', f'{tip}:docs/adr/0004-mine.md'))

    def test_a_stacked_branch_brings_only_the_commits_naming_the_task(self):
        work = self.stacked()
        self.prepare_landing()
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'pull-request')
        [pr] = self.github.prs
        self.assertEqual((pr['headRefName'], pr['baseRefName']), (work['land'], 'main'))
        land = self.remote(f"refs/heads/{work['land']}")
        main = self.remote('refs/heads/main')
        self.assertEqual(_out('--git-dir', str(self.bare), 'rev-list', '--count', f'{main}..{land}'), '1')
        self.assertEqual(_out('--git-dir', str(self.bare), 'diff', '--name-only', main, land), 'b.txt')
        message = _out('--git-dir', str(self.bare), 'log', '-1', '--format=%B', land)
        self.assertIn(f"(cherry picked from commit {work['b']})", message)
        self.assertIn(f"`{work['b'][:12]}` This work ({self.task})", pr['body'])
        self.assertIn('## Left out', pr['body'])
        self.assertIn(f"stacked on {work['earlier']}", pr['body'])
        self.assertIn(f"`{work['a'][:12]}` Earlier work", pr['body'])
        self.assertIn(f"stacked on {work['earlier']}", self.notes(pr_landing.WAITS)[0])
        # Merged on GitHub: the Task is landed though its own branch is not in main.
        merge = self.merge_on_github(1)
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        [note] = self.notes('Deployed ')
        self.assertIn(f'pull request #1 merged as {merge[:12]}', note)
        self.assertNotIn(work['land'], _out('--git-dir', str(self.bare), 'branch', '--list'))

    def test_direct_landing_isolates_the_stack_and_satisfies_a_later_blocker(self):
        work = self.stacked()
        config_schema.set_value('dispatch.deploy_branches', 'main')
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

        tip = self.remote('refs/heads/main')
        self.assertEqual(_out('--git-dir', str(self.bare), 'ls-tree', '--name-only', tip), 'README.md\nb.txt')
        state = tasks.get(self.task)
        self.assertEqual(state['landing_commit'], {'reviewed': work['b'], 'commit': tip})
        self.assertEqual(guards.missing_from_base(str(self.repo), 'origin/main', {self.task: work['b']},
                                                  workspace='default'), [])
        self.assertEqual(self.waiting_rows(), [])

    def test_a_new_review_extends_the_existing_stacked_pr(self):
        work = self.stacked()
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        old_tip = self.remote(f"refs/heads/{work['land']}")
        self.github.prs[0]['headRefOid'] = old_tip
        with patch.object(guards, '_fetched', {}):
            added = self.round_again()

        run = self.dispatcher.land()
        self.assertEqual(run['role'], 'landing')
        self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'prepared', result['detail'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.created(), 1)
        tip = self.remote(f"refs/heads/{work['land']}")
        self.assertEqual(_out('--git-dir', str(self.bare), 'rev-parse', f'{tip}^'), old_tip)
        self.assertIn(f"(cherry picked from commit {added})",
                      _out('--git-dir', str(self.bare), 'log', '-1', '--format=%B', tip))

    def test_a_task_made_from_another_tasks_branch_gets_a_pull_request_of_its_own_commits(self):
        work = self.stacked()
        with patch('imprint.dispatch.guards.recorded_base', return_value=work['under']):
            self.prepare_landing()
            self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        self.assertEqual(self.github.prs[0]['headRefName'], work['land'])
        self.assertEqual(self.notes(deploy.TASK_BASE), [])

    def test_stacked_commits_that_conflict_are_resolved_and_described_in_the_pr(self):
        work = self.stacked(touches='a.txt')
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        [pr] = self.github.prs
        self.assertIn('## Landing resolutions and checks', pr['body'])
        self.assertIn('Resolved the integrated changes', pr['body'])
        land = self.remote(f"refs/heads/{work['land']}")
        self.assertEqual(_out('--git-dir', str(self.bare), 'show', f'{land}:a.txt'), 'resolved base and task')
        self.assertIn(f"(cherry picked from commit {work['b']})",
                      _out('--git-dir', str(self.bare), 'log', '-1', '--format=%B', land))

    def blocked_by_this(self) -> str:
        """A Ready Task of the project that this Task blocks."""
        tasks.set_autonomy('ready', workspace='default')
        later = tasks.create('Builds on this work', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.link(later, add_blockers=[self.task], actor=tasks.USER)
        return later

    def holds(self, later: str) -> dict:
        """What each Blocker check (ADR 0254) says of ``later``: the Board's reads (the check
        itself, Ready work and Needs you), each a ``board_read``, and the Blockers Deploy
        (ADR 0282) waits for."""
        landing.reset()
        found = {'unlanded': self.board_read(lambda: guards.unlanded_blockers(tasks.get(later), 'default')),
                 'takeable': self.board_read(lambda: later in [
                     s['id'] for s in tasks.takeable(projects={'shop'}, workspace='default')]),
                 'needs_you': self.board_read(lambda: [r['reason'] for r in needs_you._task_rows('default')
                                                       if r['kind'] == 'blocker' and r['task'] == later])}
        end_by = time.time() + 10  # landing's background refresh the read started, done before the test goes on
        while landing._refreshing and time.time() < end_by:
            time.sleep(0.01)
        self.assertFalse(landing._refreshing)
        found['deploy'] = deploy.unlanded(tasks.get(later), 'default')
        return found

    def board_read(self, read):
        """``read()``'s answer, checked on its own thread (a background refresh it starts
        runs on another) to reach no network, and its Blocker check to read this Task's
        events, the Blocker's history, at most once: the landing note's commit comes from
        the Board's projection. (Needs you's Waiting to land reads this Done Task's history
        for its own landing answer, whether or not a Task waits for it.)"""
        from imprint.tasks import questions, refinement, view, work
        uid, reading = tasks.history(self.task)[0]['task'], threading.current_thread()
        histories, network, checking = [], [], []
        real_result, real_check = git.result, guards.unlanded_blockers

        def counted_git(path, *args, **options):
            if threading.current_thread() is reading and (options.get('network') or {'fetch', 'ls-remote'} & set(args)):
                network.append(args)
            return real_result(path, *args, **options)

        def check(*args, **options):
            checking.append(True)
            try:
                return real_check(*args, **options)
            finally:
                checking.pop()
        stubs = [patch.object(git, 'result', side_effect=counted_git),
                 patch.object(guards, 'unlanded_blockers', side_effect=check)]
        for module in (questions, refinement, view, work):
            def counted_events(conn, task, real=module._events):
                if task == uid and checking and threading.current_thread() is reading:
                    histories.append(task)
                return real(conn, task)
            stubs.append(patch.object(module, '_events', side_effect=counted_events))
        with contextlib.ExitStack() as stack:
            for stub in stubs:
                stack.enter_context(stub)
            answer = read()
        self.assertEqual(network, [])
        self.assertLessEqual(len(histories), 1)
        return answer

    def test_a_stacked_blocker_landed_through_its_pull_request_lets_the_task_it_blocks_deploy_and_start(self):
        later = self.blocked_by_this()
        work = self.stacked()
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        waiting = self.holds(later)
        self.assertEqual((waiting['unlanded'], waiting['takeable'], waiting['deploy']), ([self.task], False, [self.task]))
        self.assertEqual(len(waiting['needs_you']), 1)
        merge = self.merge_on_github(1)
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['landing_commit'], {'reviewed': work['b'], 'commit': merge})
        # Its last checkpoint is still the tip of its stacked branch, which carries the earlier
        # Task's work that main does not have: only the note's merge commit says it landed.
        _git(self.repo, 'fetch', '-q', 'origin')
        main = _out('-C', str(self.repo), 'rev-parse', 'origin/main')
        self.assertFalse(git.is_ancestor(str(self.repo), work['b'], main))
        self.assertFalse(git.is_ancestor(str(self.repo), work['a'], main))
        self.assertEqual(guards.missing_from_base(str(self.repo), 'refs/remotes/origin/main', {self.task: work['b']},
                                                  workspace='default'), [])
        self.assertEqual(self.holds(later), {'unlanded': [], 'takeable': True, 'needs_you': [], 'deploy': []})
        # The Dispatcher's start check lets it run, and Deploy opens its pull request.
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(later)['outcome'], 'review')
        self.assertEqual(dispatched.run(later, role='review')['outcome'], 'passed')
        run = self.dispatcher.land()
        self.assertEqual((run['task'], run['outcome']), (later, 'pull-request'))

    def test_a_landing_note_citing_a_commit_not_in_the_base_still_holds_the_task_it_blocks(self):
        later = self.blocked_by_this()
        work = self.stacked()
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'pull-request')
        # A Deploy note whose merge commit never reached main: the land branch's own tip.
        unmerged = self.remote(f"refs/heads/{work['land']}")
        self.assertTrue(git.has_commit(str(self.repo), unmerged))
        deploy._note(self.task, 'default', 'elsewhere1', 'deployed',
                     f"Deployed {work['b'][:12]} to origin/main: pull request #1 merged as {unmerged[:12]}.",
                     reviewed=work['b'], landed=unmerged)
        self.assertEqual(tasks.get(self.task)['landing_commit'], {'reviewed': work['b'], 'commit': unmerged})
        self.assertEqual(guards.missing_from_base(str(self.repo), 'refs/remotes/origin/main', {self.task: work['b']},
                                                  workspace='default'), [self.task])
        held = self.holds(later)
        self.assertEqual((held['unlanded'], held['takeable'], held['deploy']), ([self.task], False, [self.task]))
        self.assertEqual(len(held['needs_you']), 1)
        self.assertIn(self.task, held['needs_you'][0])
        with self.assertRaisesRegex(ValueError, f'{later} is waiting for {self.task}'):
            dispatched.run(later)

    def test_a_stacked_task_whose_own_commits_are_on_main_already_is_noted_landed(self):
        work = self.stacked()
        # Its own commit cherry-picked onto main by hand, as PR #84 did.
        _git(self.other, 'checkout', '-q', '-B', 'main', 'origin/main')
        _git(self.other, 'cherry-pick', work['b'])
        _git(self.other, 'push', '-q', 'origin', 'main')
        self.prepare_landing()
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        [note] = self.notes('Deployed ')
        self.assertIn('its own commits (1) were already in origin/main', note)
        self.assertEqual(self.github.created(), 0)


if __name__ == '__main__':
    import unittest
    unittest.main()
