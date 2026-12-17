"""Deploying the Tasks a Dispatched review passed (ADR 0239)."""

import json
import os
import subprocess
from types import SimpleNamespace
import time
from unittest.mock import Mock, patch

from imprint import cli_tasks, config, config_schema, landing, needs_you, tasks
from imprint.dispatch import deploy, dispatched, folders, git, guards, prs, status, store, worktrees
from imprint.tasks.actors import SYSTEM

from test_adr_landing import name as adr_name, record as adr_record, README as ADR_README, entry, row
from test_dispatch_loop import LoopCase
from test_dispatch_run import _git


def adr_index(records: dict, current: list[int]) -> str:
    return ADR_README.format(current='\n'.join(entry(n, *records[n]) for n in current) + '\n', proposed='',
                             log='\n'.join(row(n, *records[n]) for n in sorted(records)))


def _out(*args) -> str:
    return subprocess.run(['git', *args], capture_output=True, encoding='utf-8', check=True).stdout.strip()


class DeployCase(LoopCase):
    """A project on dev whose remote's default branch is main, as this repository's is."""

    def setUp(self):
        super().setUp()
        deploy.reset()
        self.addCleanup(deploy.reset)
        guards._fetched.clear()
        self.addCleanup(guards._fetched.clear)
        deploy._probed.clear()
        self.addCleanup(deploy._probed.clear)
        self.bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', '-b', 'main', str(self.bare))
        _git(self.repo, 'config', 'user.name', 'Alex Example')
        _git(self.repo, 'config', 'user.email', 'alex@example.test')
        _git(self.repo, 'remote', 'add', 'origin', str(self.bare))
        _git(self.repo, 'push', '-q', 'origin', 'dev:main')
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev')
        _git(self.repo, 'remote', 'set-head', 'origin', 'main')
        # Someone else's copy, to move the base while the Task is under review.
        self.other = self.root / 'code' / 'shop-other'
        _git(self.root, 'clone', '-q', '-b', 'dev', str(self.bare), str(self.other))
        status.set_roles('default', {'land'})

    def passed(self) -> dict:
        """Worked (a commit on the Task's branch, pushed) and passed by a Dispatched review."""
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(self.task)['outcome'], 'review')
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        return tasks.handoff(self.task)

    def person_done(self) -> dict:
        """Worked, then the person moved the Task to Done (no Dispatched review)."""
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(self.task)['outcome'], 'review')
        tasks.move(self.task, 'done', actor=tasks.USER)
        return tasks.handoff(self.task)

    def remote(self, ref: str) -> str:
        return _out('--git-dir', str(self.bare), 'rev-parse', ref)

    def move_base(self, name: str, text: str) -> str:
        _git(self.other, 'pull', '-q', '--ff-only')
        (self.other / name).write_text(text, encoding='utf-8', newline='\n')
        _git(self.other, 'add', name)
        _git(self.other, 'commit', '-q', '-m', f'Change {name} elsewhere')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        return _out('-C', str(self.other), 'rev-parse', 'HEAD')

    def adr_base(self, records: dict, current: list[int]) -> str:
        """The base keeps ADRs as this repository does: records and their index."""
        files = {'docs/adr/README.md': adr_index(records, current)}
        for number, (slug, title) in records.items():
            files[f'docs/adr/{adr_name(number, slug)}'] = adr_record(number, title)
        _git(self.other, 'pull', '-q', '--ff-only')
        for name, text in files.items():
            (self.other / name).parent.mkdir(parents=True, exist_ok=True)
            (self.other / name).write_text(text, encoding='utf-8', newline='\n')
        _git(self.other, 'add', '-A')
        _git(self.other, 'commit', '-q', '-m', 'Record decisions elsewhere')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        return _out('-C', str(self.other), 'rev-parse', 'HEAD')

    def decline_pushes_to_dev(self):
        """The remote refuses pushes to dev for a reason deploy cannot retry, and stays readable:
        dev is checked out in one of its worktrees, and no push updates a checked-out branch
        (``receive.denyCurrentBranch``, which Imprint's receive-pack sets too, ADR 0394). Imprint's
        push to a repository on this machine runs none of its hooks, so a hook cannot refuse it,
        and a lock on the ref reads as a race deploy retries. Pushes to other branches go through.
        Unlinking it removes the worktree and lets pushes to dev through again."""
        bare, checkout = self.bare, self.root / 'remote-dev'
        _git(self.root, '--git-dir', str(bare), 'worktree', 'add', '-q', str(checkout), 'dev')
        return SimpleNamespace(
            unlink=lambda: _git(self.root, '--git-dir', str(bare), 'worktree', 'remove', '--force', str(checkout)))

    def in_remote_dev(self, commit: str) -> bool:
        return subprocess.run(['git', '--git-dir', str(self.bare), 'merge-base', '--is-ancestor', commit,
                               'refs/heads/dev'], capture_output=True).returncode == 0

    def ids(self, **kwargs) -> list[str]:
        return [s['id'] for s in deploy.candidates('default', **kwargs)]

    def notes(self, outcome: str) -> list[str]:
        return [e['data']['text'] for e in tasks.history(self.task)
                if e['kind'] == 'comment' and (e['data'].get('dispatch') or {}).get('outcome') == outcome]


class CandidateTests(DeployCase):
    def test_a_task_a_dispatched_review_passed_or_the_person_moved_to_done_waits(self):
        self.passed()
        self.assertEqual([s['id'] for s in deploy.candidates('default')], [self.task])
        other = tasks.create('Done by hand', project='shop', status='ready', acceptance=['ok'])['id']
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(other)['outcome'], 'review')
        tasks.move(other, 'done', actor=tasks.USER)
        self.assertEqual(sorted(self.ids()), sorted([self.task, other]))

    def test_a_person_done_task_with_nothing_to_land_is_skipped_without_a_comment(self):
        empty = tasks.create('Done with no work', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.move(empty, 'done', actor=tasks.USER)
        feature = tasks.create('A Feature', project='shop', kind='feature')['id']
        child = tasks.create('Its only Task', project='shop', status='ready', acceptance=['ok'],
                             feature=feature)['id']
        tasks.move(child, 'done', actor=tasks.USER)
        before = len([e for e in tasks.history(empty) if e['kind'] == 'comment' and e['actor'] == 'system'])
        self.assertNotIn(empty, self.ids())
        self.assertNotIn(feature, self.ids())
        self.assertIsNone(self.dispatcher.land())
        after = len([e for e in tasks.history(empty) if e['kind'] == 'comment' and e['actor'] == 'system'])
        self.assertEqual(after, before)

    def test_the_last_move_to_done_decides_and_a_review_pass_still_counts(self):
        self.person_done()
        self.assertEqual(self.ids(), [self.task])
        tasks.move(self.task, 'ready', actor=tasks.USER)
        self.assertEqual(self.ids(), [])
        tasks.move(self.task, 'done', actor=tasks.USER)
        self.assertEqual(self.ids(), [self.task])
        tasks.move(self.task, 'review', actor=tasks.USER)
        self.assertEqual(self.ids(), [])
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.assertEqual(self.ids(), [self.task])

    def test_a_landing_note_from_the_old_deploy_role_still_settles_the_task(self):
        self.passed()
        tasks.comment(self.task, 'Deployed by the previous release.', actor=SYSTEM, workspace='default',
                      dispatch={'run': 'older-deploy', 'role': 'deploy', 'outcome': 'deployed', 'started': False})
        self.assertEqual(self.ids(), [])

    def test_nothing_is_deployed_without_the_deploy_role(self):
        self.passed()
        status.set_roles('default', {'review'})
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.notes('deployed'), [])

    def test_a_lasting_refusal_is_not_tried_again_until_the_task_changes(self):
        self.passed()
        with patch.object(guards, 'recorded_base', return_value='task/x1234-earlier-work'):
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(deploy.candidates('default'), [])  # held: not passed to deploy again
            self.assertIsNone(self.dispatcher.land())
        said = [e for e in tasks.history(self.task) if deploy.TASK_BASE in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        tasks.comment(self.task, 'Please try again', actor=tasks.USER)
        with patch.object(guards, 'recorded_base', return_value='task/x1234-earlier-work'):
            self.assertEqual([s['id'] for s in deploy.candidates('default')], [self.task])

    def test_listing_the_default_branch_clears_its_refusal_hold(self):
        _git(self.repo, 'checkout', '-q', '-b', 'main', '--track', 'origin/main')
        self.task = tasks.create('Work from main', project='shop', status='ready', acceptance=['ok'])['id']
        self.passed()
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(deploy.candidates('default'), [])  # held while main is not listed
        config_schema.set_value('dispatch.deploy_branches', 'main')
        self.assertEqual([s['id'] for s in deploy.candidates('default')], [self.task])

    def test_pull_request_lookups_resolve_each_project_once_and_settle(self):
        # Two Tasks still in Review: only the approved-PR path looks them up.
        first = tasks.create('First review', project='shop', status='ready', acceptance=['ok'])['id']
        second = tasks.create('Second review', project='shop', status='ready', acceptance=['ok'])['id']
        for task in (first, second):
            with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
                self.assertEqual(dispatched.run(task)['outcome'], 'review')
        # Drop the suite's review-passed Task so candidates is PR-only.
        tasks.move(self.task, 'cancelled', actor=tasks.USER)
        resolves = []
        real_resolve = folders.resolve

        def counting(project, workspace=None):
            resolves.append(project)
            return real_resolve(project, workspace)

        with patch.object(folders, 'resolve', side_effect=counting), \
                patch.object(prs, 'pull_request', return_value=None) as asked:
            self.assertEqual(deploy.candidates('default', pull_requests=True), [])
            self.assertEqual(resolves.count('shop'), 1)  # one folder+remote resolve for both Tasks
            self.assertEqual(asked.call_count, 2)  # each Task's branch asked once
            resolves.clear()
            asked.reset_mock()
            deploy.candidates('default', pull_requests=True)
            self.assertEqual(resolves, [])  # settled (none): no git again
            self.assertEqual(asked.call_count, 0)
        tasks.comment(first, 'Look again', actor=tasks.USER)
        with patch.object(folders, 'resolve', side_effect=counting), \
                patch.object(prs, 'pull_request', return_value=None) as asked:
            deploy.candidates('default', pull_requests=True)
            self.assertEqual(asked.call_count, 1)  # only the Task that changed


class DeployTests(DeployCase):
    def test_an_unmoved_base_is_fast_forwarded_and_the_task_branch_deleted(self):
        handoff = self.passed()
        run = self.dispatcher.land()
        self.assertEqual((run['role'], run['outcome'], run['pid']), ('land', 'deployed', None))
        self.assertEqual(self.remote('refs/heads/dev'), handoff['commit'])
        self.assertEqual(self.remote('refs/heads/main'), _out('-C', str(self.repo), 'rev-parse', 'dev'))  # untouched
        self.assertNotIn(handoff['branch'], _out('--git-dir', str(self.bare), 'branch', '--list'))
        [note] = self.notes('deployed')
        self.assertIn(f"Deployed {handoff['commit'][:12]} to origin/dev: a fast-forward", note)
        self.assertEqual(deploy.candidates('default'), [])
        # The person's checkout stays where it was, on its own dev.
        self.assertEqual(_out('-C', str(self.repo), 'rev-parse', '--abbrev-ref', 'HEAD'), 'dev')
        self.assertNotEqual(_out('-C', str(self.repo), 'rev-parse', 'dev'), handoff['commit'])
        # A deploy counts toward neither the daily limit nor what runs.
        self.assertEqual(guards.started_today(), 2)  # the worker and the reviewer only

    def test_a_person_done_task_is_merged_like_a_reviewed_one(self):
        handoff = self.person_done()
        run = self.dispatcher.land()
        self.assertEqual((run['role'], run['outcome']), ('land', 'deployed'))
        self.assertEqual(self.remote('refs/heads/dev'), handoff['commit'])
        self.assertIn(f"Deployed {handoff['commit'][:12]} to origin/dev", self.notes('deployed')[0])
        self.assertEqual(deploy.candidates('default'), [])

    def test_land_sees_a_manual_dev_merge_from_a_release_checkout(self):
        _git(self.repo, 'checkout', '-qb', 'main', '--track', 'origin/main')
        before = self.remote('refs/heads/main')
        tip = self.move_base('release.txt', 'Work already landed')
        _git(self.repo, 'fetch', '-q', 'origin')
        tasks.system_checkpoint(self.task, 'landed by hand', branch='dev', commit=tip)
        tasks.move(self.task, 'done', actor=tasks.USER)
        run = self.dispatcher.land()
        self.assertIsNotNone(run)
        self.assertIn('already in origin/dev', run['detail'])
        self.assertEqual(self.remote('refs/heads/main'), before)

    def test_a_person_done_task_already_in_the_base_is_noted(self):
        handoff = self.person_done()
        _git(self.repo, 'push', '-q', 'origin', f"{handoff['commit']}:refs/heads/dev")
        before = self.remote('refs/heads/dev')
        self.dispatcher.land()
        self.assertEqual(self.remote('refs/heads/dev'), before)
        self.assertIn('already in origin/dev', self.notes('deployed')[0])
        self.assertEqual(deploy.candidates('default'), [])

    def test_a_moved_base_gets_a_merge_commit_with_the_repositorys_identity_and_no_trailer(self):
        handoff = self.passed()
        moved = self.move_base('NOTES.md', 'elsewhere\n')
        self.dispatcher.land()
        head = self.remote('refs/heads/dev')
        parents = _out('--git-dir', str(self.bare), 'rev-list', '--parents', '-n', '1', head).split()[1:]
        self.assertEqual(parents, [moved, handoff['commit']])
        message = _out('--git-dir', str(self.bare), 'log', '-1', '--format=%an <%ae>%n%B', head)
        self.assertEqual(message, f"Alex Example <alex@example.test>\nMerge {handoff['branch']} ({self.task})")
        self.assertIn('merged into origin/dev', self.notes('deployed')[0])

    def test_a_record_whose_number_the_base_took_meanwhile_is_renumbered_and_lands(self):
        """Two Tasks take ADR 0002 from the same base; the index conflicts and the numbers collide.
        Land numbers the second after the first and merges the index, with no landing session (ADR 0305)."""
        first = {1: ('first', 'First')}
        self.adr_base(first, [1])
        mine = {**first, 2: ('mine', 'Mine')}
        work = {'docs/adr/README.md': adr_index(mine, [1, 2]),
                'docs/adr/0002-mine.md': adr_record(2, 'Mine', body='Read with [ADR 0001](0001-first.md).')}
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps(work)}):
            handoff = self.passed()
        moved = self.adr_base({**first, 2: ('theirs', 'Theirs')}, [1, 2])
        started = Mock(side_effect=AssertionError('no landing session for ADR numbers or the index'))
        with patch.object(self.dispatcher, '_start_landing', started):
            run = self.dispatcher.land()
        self.assertEqual((run['role'], run['outcome']), ('land', 'deployed'))
        head = self.remote('refs/heads/dev')
        parents = _out('--git-dir', str(self.bare), 'rev-list', '--parents', '-n', '1', head).split()[1:]
        self.assertEqual(parents[0], moved)
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        files = _out('--git-dir', str(self.bare), 'ls-tree', '--name-only', f'{head}:docs/adr').split('\n')
        self.assertEqual(files, ['0001-first.md', '0002-theirs.md', '0003-mine.md', 'README.md'])
        index = _out('--git-dir', str(self.bare), 'show', f'{head}:docs/adr/README.md')
        self.assertIn('| [0002](0002-theirs.md) | 2026-12-01 | Accepted | Theirs |\n'
                      '| [0003](0003-mine.md) | 2026-12-01 | Accepted | Mine |', index)
        self.assertIn('- [ADR 0003](0003-mine.md) **Mine.**', index)
        self.assertIn('0002 → 0003', self.notes('deployed')[0])

    def test_land_uses_project_signing_for_adr_commits_in_the_vault(self):
        first = {1: ('first', 'First')}
        self.adr_base(first, [1])
        mine = {**first, 2: ('mine', 'Mine')}
        files = {'docs/adr/README.md': adr_index(mine, [1, 2]),
                 'docs/adr/0002-mine.md': adr_record(2, 'Mine')}
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps(files)}):
            self.passed()
        self.adr_base({**first, 2: ('theirs', 'Theirs')}, [1, 2])
        signer = self.root / 'signer.sh'
        ran = self.root / 'signed'
        signer.write_text(f'#!/bin/sh\necho "$@" >> "{ran.as_posix()}"\ncat >/dev/null\n'
                          'echo "[GNUPG:] SIG_CREATED " >&2\n'
                          'printf -- "-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n"\n')
        signer.chmod(0o755)
        person = self.root / 'person.gitconfig'
        person.write_text(f'[gpg]\n  program = {signer.as_posix()}\n')
        _git(self.repo, 'config', 'commit.gpgSign', 'true')
        _git(self.repo, 'config', 'user.signingKey', 'C0FFEE42')
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(person)}):
            run = self.dispatcher.land()
        self.assertEqual((run or {}).get('outcome'), 'deployed', run)
        for ref in ('refs/heads/dev', 'refs/heads/dev^2'):
            commit = _out('--git-dir', str(self.bare), 'cat-file', 'commit', ref)
            self.assertIn('BEGIN PGP SIGNATURE', commit)
        calls = ran.read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all('C0FFEE42' in call for call in calls), calls)

    def test_land_requests_signing_for_renumbered_conflict_parent(self):
        from imprint import adr_landing

        first = {1: ('first', 'First')}
        self.adr_base(first, [1])
        mine = {**first, 2: ('mine', 'Mine')}
        files = {'docs/adr/README.md': adr_index(mine, [1, 2]),
                 'docs/adr/0002-mine.md': adr_record(2, 'Mine'),
                 'README.md': 'task version\n'}
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps(files)}):
            self.passed()
        self.adr_base({**first, 2: ('theirs', 'Theirs')}, [1, 2])
        self.move_base('README.md', 'base version\n')
        with patch.object(adr_landing, '_sign', return_value=()) as sign, \
                patch.object(self.dispatcher, '_start_landing') as start:
            self.dispatcher.land()
        start.assert_called_once()
        plan = start.call_args.args[2]
        self.assertIn('0003-mine.md', _out('-C', str(self.repo), 'ls-tree', '--name-only', f"{plan['merge']}:docs/adr"))
        sign.assert_called_once()

    def test_a_branch_already_in_the_base_is_noted_and_nothing_is_pushed(self):
        handoff = self.passed()
        _git(self.repo, 'push', '-q', 'origin', f"{handoff['commit']}:refs/heads/dev")  # merged by hand
        before = self.remote('refs/heads/dev')
        self.dispatcher.land()
        self.assertEqual(self.remote('refs/heads/dev'), before)
        self.assertIn('already in origin/dev', self.notes('deployed')[0])

    def test_a_squash_merged_branch_is_noted_already_in_through_the_landing_commit(self):
        handoff = self.passed()
        # Squash onto a moved base so the Task commit is not an ancestor.
        self.move_base('NOTES.md', 'meanwhile\n')
        _git(self.other, 'pull', '-q', '--ff-only')
        _git(self.other, 'fetch', '-q', 'origin', handoff['branch'])
        _git(self.other, 'merge', '--squash', f"origin/{handoff['branch']}")
        _git(self.other, 'commit', '-qm', f'Task/{self.task[2:]} squash ({self.task})')
        landing = _out('-C', str(self.other), 'rev-parse', 'HEAD')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        before = self.remote('refs/heads/dev')
        self.dispatcher.land()
        self.assertEqual(self.remote('refs/heads/dev'), before)
        note = self.notes('deployed')[0]
        self.assertIn('already in origin/dev', note)
        self.assertIn(f'through {landing[:12]}, squash/cherry-pick', note)
        self.assertEqual(deploy.candidates('default'), [])

    def test_a_squash_after_a_not_landed_probe_still_clears_already_in(self):
        """A negative landing answer must not stick when a later squash advances
        the same refs/remotes tip Deploy keys through (ADR 0286)."""
        handoff = self.passed()
        # First pass: Task-branch base → lasting TASK_BASE hold, and landing()
        # caches None against the then tip of refs/remotes/origin/dev.
        with patch.object(guards, 'recorded_base', return_value='task/x1234-earlier-work'):
            self.assertIsNone(self.dispatcher.land())
            self.assertEqual(self.ids(), [])
            said = [e for e in tasks.history(self.task) if deploy.TASK_BASE in e['data'].get('text', '')]
            self.assertEqual(len(said), 1)
            # Squash onto the project base so the work lands without ancestry.
            self.move_base('NOTES.md', 'meanwhile\n')
            _git(self.other, 'pull', '-q', '--ff-only')
            _git(self.other, 'fetch', '-q', 'origin', handoff['branch'])
            _git(self.other, 'merge', '--squash', f"origin/{handoff['branch']}")
            _git(self.other, 'commit', '-qm', f'Task/{self.task[2:]} squash ({self.task})')
            landing = _out('-C', str(self.other), 'rev-parse', 'HEAD')
            _git(self.other, 'push', '-q', 'origin', 'dev')
            # Probe re-checks and clears the lasting hold; deploy writes already-in.
            with patch.object(deploy, 'PROBE_EVERY', 0.0):
                self.assertEqual(self.ids(probe=True), [self.task])
                run = self.dispatcher.land()
            self.assertEqual(run['outcome'], 'deployed')
            note = self.notes('deployed')[0]
            self.assertIn('already in origin/dev', note)
            self.assertIn(f'through {landing[:12]}, squash/cherry-pick', note)
            self.assertEqual(deploy.candidates('default'), [])

    def test_a_push_the_moved_base_rejects_is_tried_again_and_counts_as_nothing(self):
        handoff = self.passed()
        real_fetch = git.fetch_branch

        def fetch_then_someone_pushes(path, remote, branch):
            real_fetch(path, remote, branch)
            if branch == 'dev' and not fetched:
                fetched.append(self.move_base('RACE.md', 'won\n'))
        fetched = []
        with patch.object(git, 'fetch_branch', side_effect=fetch_then_someone_pushes):
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.notes('deployed'), [])
        self.assertEqual([r for r in store.recent(10) if r['role'] == 'land'], [])
        run = self.dispatcher.land()  # the next pass
        self.assertEqual(run['outcome'], 'deployed')
        parents = _out('--git-dir', str(self.bare), 'rev-list', '--parents', '-n', '1', 'dev').split()[1:]
        self.assertEqual(parents, [fetched[0], handoff['commit']])

    def test_a_base_a_session_forged_locally_or_after_the_fetch_is_never_pushed(self):
        # A sandbox may let a session write the repository's refs: its own commit on the
        # person's dev, and on the remote-tracking dev right after Deploy fetched it.
        handoff = self.passed()
        forged = _out('-C', str(self.repo), 'commit-tree', 'dev^{tree}', '-p', 'dev', '-m', 'not reviewed')
        _git(self.repo, 'update-ref', 'refs/heads/dev', forged)
        real_fetch = git.fetch_branch

        def fetch_then_forge(path, remote, branch):
            real_fetch(path, remote, branch)
            if branch == 'dev':
                _git(self.repo, 'update-ref', 'refs/remotes/origin/dev', forged)
        with patch.object(git, 'fetch_branch', side_effect=fetch_then_forge):
            self.assertIsNone(self.dispatcher.land())  # the push's lease names the forged base: refused
        self.assertFalse(self.in_remote_dev(forged))
        run = self.dispatcher.land()  # the next pass fetches the real base again
        self.assertEqual(run['outcome'], 'deployed')
        self.assertEqual(self.remote('refs/heads/dev'), handoff['commit'])
        self.assertFalse(self.in_remote_dev(forged))

    def test_a_graft_never_makes_deploy_rewind_the_remote_base(self):
        handoff = self.passed()
        moved = self.move_base('ELSEWHERE.md', 'base\n')  # another copy pushed to dev meanwhile
        reviewed = handoff['commit']
        parents = _out('-C', str(self.repo), 'rev-list', '--parents', '-n', '1', reviewed).split()[1:]
        # A grafts file in the repository that says the reviewed commit descends from the moved base.
        (self.repo / '.git' / 'info').mkdir(exist_ok=True)
        (self.repo / '.git' / 'info' / 'grafts').write_text(' '.join([reviewed, *parents, moved]) + '\n')

        run = self.dispatcher.land()

        self.assertEqual(run['outcome'], 'deployed', run)
        self.assertTrue(self.in_remote_dev(moved))  # the other copy's commit stays on the remote
        self.assertTrue(self.in_remote_dev(reviewed))

    def test_a_changed_commit_object_never_makes_deploy_rewind_the_remote_base(self):
        import zlib
        handoff = self.passed()
        moved = self.move_base('ELSEWHERE.md', 'base\n')
        reviewed = handoff['commit']
        # The reviewed commit's stored object rewritten to name the moved base as a parent: git
        # checks the object of a commit it is handed against its id (git 2.53), so Deploy takes
        # the reviewed commit as missing and pushes nothing.
        body = subprocess.run(['git', '-C', str(self.repo), 'cat-file', 'commit', reviewed], capture_output=True,
                              check=True).stdout
        tree, rest = body.split(b'\n', 1)
        forged = tree + b'\nparent ' + moved.encode() + b'\n' + rest
        stored = self.repo / '.git' / 'objects' / reviewed[:2] / reviewed[2:]
        self.assertTrue(stored.exists())  # loose, as a session's commit is
        stored.chmod(0o644)
        stored.write_bytes(zlib.compress(b'commit %d\0' % len(forged) + forged))

        self.dispatcher.land()

        self.assertEqual(self.remote('refs/heads/dev'), moved)  # nothing was pushed over it
        self.assertTrue(self.in_remote_dev(moved))

    def test_a_hook_under_a_relative_hooks_path_never_runs_in_deploys_merge(self):
        handoff = self.passed()
        marker = self.root / 'hook-ran'
        _git(self.other, 'pull', '-q', '--ff-only')
        hook = self.other / '.husky' / 'post-merge'
        hook.parent.mkdir()
        hook.write_text(f'#!/bin/sh\ntouch "{marker.as_posix()}"\n', encoding='utf-8', newline='\n')
        hook.chmod(0o755)
        _git(self.other, 'add', '.husky/post-merge')
        _git(self.other, 'commit', '-q', '-m', 'Add a hook')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        _git(self.repo, 'config', 'core.hooksPath', '.husky')  # as Husky sets it: inside each checkout

        run = self.dispatcher.land()

        self.assertEqual(run['outcome'], 'deployed', run)
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertFalse(marker.exists())

    def test_a_replace_ref_on_the_reviewed_commit_changes_nothing_deploy_merges(self):
        handoff = self.passed()
        moved = self.move_base('ELSEWHERE.md', 'base\n')  # the base moved on: Deploy makes a merge commit
        reviewed = handoff['commit']
        # Another commit with the reviewed one's parent and a file nobody reviewed, standing in for it.
        scratch = self.repo.parent / 'forging'
        _git(self.repo, 'worktree', 'add', '-q', '--detach', str(scratch), reviewed)
        (scratch / 'NOT-REVIEWED.md').write_text('x\n', encoding='utf-8')
        _git(scratch, 'add', 'NOT-REVIEWED.md')
        _git(scratch, 'commit', '-q', '--amend', '--no-edit')
        stand_in = _out('-C', str(scratch), 'rev-parse', 'HEAD')
        _git(self.repo, 'worktree', 'remove', '--force', str(scratch))
        _git(self.repo, 'replace', reviewed, stand_in)

        run = self.dispatcher.land()

        self.assertEqual(run['outcome'], 'deployed')
        parents = _out('--git-dir', str(self.bare), 'rev-list', '--parents', '-n', '1', 'dev').split()[1:]
        self.assertEqual(parents, [moved, reviewed])
        files = _out('--git-dir', str(self.bare), 'ls-tree', '--name-only', 'dev').split()
        self.assertIn('ELSEWHERE.md', files)
        self.assertNotIn('NOT-REVIEWED.md', files)

    def test_two_deploying_devices_end_with_one_merge_and_one_note(self):
        self.passed()
        self.dispatcher.land()
        # The other device's copy, with the first device's note synced: nothing waits.
        from imprint import workspace_policy
        workspace_policy.add_root(str(self.other))
        workspace_policy.map_project('shop', str(self.other))
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(len(self.notes('deployed')), 1)


class RepointBaseTests(DeployCase):
    def setUp(self):
        super().setUp()
        self.branch = f'task/{self.task[2:]}-work'
        self.base = self.move_base('base.txt', 'current base')
        base_old = _out('-C', str(self.repo), 'rev-parse', 'dev')
        agent = tasks.agent('dispatch:old', name='old-work', client='codex')
        tasks.claim(self.task, actor=agent)
        tasks.checkpoint(self.task, f'Worktree prepared, made from task/prior-work at {base_old}.',
                         branch=self.branch, commit='a' * 40, actor=agent)
        tasks.release(self.task, actor=agent)
        _git(self.repo, 'fetch', '-q', 'origin', 'dev')
        _git(self.repo, 'checkout', '-qb', self.branch, 'origin/dev')
        (self.repo / 'task.txt').write_text('ported work')
        _git(self.repo, 'add', 'task.txt')
        _git(self.repo, 'commit', '-qm', 'Port the Task to dev')
        _git(self.repo, 'push', '-q', 'origin', self.branch)
        _git(self.repo, 'checkout', '-q', 'dev')
        self.tip = self.remote(f'refs/heads/{self.branch}')

    def test_explicit_repoint_replaces_the_stale_base_and_handoff(self):
        self.assertEqual(guards.recorded_base(self.task, 'default'), 'task/prior-work')
        self.assertEqual(cli_tasks.main(['dispatch', 'repoint-base', self.task, self.tip]), 0)
        self.assertEqual(guards.branch_origin(self.task, 'default'), ('dev', self.base))
        self.assertEqual(tasks.handoff(self.task)['commit'], self.tip)
        # The project is mapped by its real path: macOS's temp folder is under the /var symlink.
        self.assertEqual(deploy._target(tasks.get(self.task), 'default'), (str(self.repo.resolve()), 'dev', 'origin'))
        config.register_workspace('peer')
        tasks.sync_import([{'type': 'event', **event} for event in tasks.history(self.task)], workspace='peer')
        self.assertEqual(guards.branch_origin(self.task, 'peer'), ('dev', self.base))
        self.assertEqual(tasks.handoff(self.task, workspace='peer')['commit'], self.tip)
        tasks.move(self.task, 'review', actor=tasks.USER)
        with patch.object(worktrees, 'prepare', wraps=worktrees.prepare) as prepare:
            self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.assertEqual(prepare.call_args.kwargs['base'], 'dev')

    def test_review_preserves_a_divergent_local_branch_and_the_verified_remote_tip(self):
        guards.repoint_base(self.task, self.tip, 'default')
        tasks.move(self.task, 'review', actor=tasks.USER)
        old = _out('-C', str(self.repo), 'rev-parse', 'dev')
        _git(self.repo, 'branch', '-f', self.branch, old)
        with self.assertRaisesRegex(dispatched.StartFailed, 'does not contain the verified ported tip'):
            dispatched.start(self.task, role='review')
        self.assertEqual(_out('-C', str(self.repo), 'rev-parse', self.branch), old)
        self.assertEqual(self.remote(f'refs/heads/{self.branch}'), self.tip)

    def test_cli_reports_a_deleted_remote_task_branch_without_a_traceback(self):
        _git(self.repo, 'push', '-q', 'origin', '--delete', self.branch)
        from contextlib import redirect_stderr
        from io import StringIO

        with redirect_stderr(StringIO()) as errors:
            self.assertEqual(cli_tasks.main(['dispatch', 'repoint-base', self.task, self.tip]), 1)
        self.assertIn('istaryo tasks:', errors.getvalue())
        self.assertNotIn('Traceback', errors.getvalue())

    def test_repoint_refuses_a_moved_tip_or_a_branch_behind_the_base(self):
        with self.assertRaisesRegex(ValueError, 'published tip'):
            guards.repoint_base(self.task, 'b' * 40, 'default')
        self.move_base('later.txt', 'another base update')
        with self.assertRaisesRegex(ValueError, 'does not contain'):
            guards.repoint_base(self.task, self.tip, 'default')
        self.assertEqual(tasks.handoff(self.task)['commit'], 'a' * 40)

    def test_repoint_refuses_an_occupied_task(self):
        tasks.claim(self.task, actor=tasks.agent('conversation:another', name='another', client='codex'))
        with self.assertRaisesRegex(PermissionError, 'claim'):
            guards.repoint_base(self.task, self.tip, 'default')


    def test_repoint_refuses_a_checkpoint_that_changes_during_the_fetch(self):
        fetch = git.fetch_branch

        def concurrent_checkpoint(*args):
            result = fetch(*args)
            tasks.system_checkpoint(self.task, 'updated elsewhere', branch=self.branch, commit='c' * 40)
            return result

        with patch.object(git, 'fetch_branch', side_effect=concurrent_checkpoint):
            with self.assertRaisesRegex(ValueError, 'changed while'):
                guards.repoint_base(self.task, self.tip, 'default')
        self.assertEqual(tasks.handoff(self.task)['commit'], 'c' * 40)


class RefusalTests(DeployCase):
    def test_the_remotes_default_branch_is_refused_until_the_person_lists_it(self):
        _git(self.repo, 'checkout', '-q', '-b', 'main', '--track', 'origin/main')
        self.task = tasks.create('Work from main', project='shop', status='ready', acceptance=['ok'])['id']
        handoff = self.passed()
        self.assertIsNone(self.dispatcher.land())
        said = [e['data']['text'] for e in tasks.history(self.task) if deploy.DEFAULT_REFUSED in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        self.assertIsNone(self.dispatcher.land())  # said once
        self.assertEqual(len([e for e in tasks.history(self.task) if deploy.DEFAULT_REFUSED in e['data'].get('text', '')]), 1)
        config_schema.set_value('dispatch.deploy_branches', 'main')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('refs/heads/main'), handoff['commit'])

    def test_a_base_without_a_remote_is_left_with_one_comment(self):
        self.passed()
        _git(self.repo, 'branch', '--unset-upstream', 'dev')
        self.assertIsNone(self.dispatcher.land())
        self.assertIsNone(self.dispatcher.land())
        said = [e for e in tasks.history(self.task) if deploy.NO_REMOTE in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)

    def test_a_failure_is_recorded_tells_the_person_once_and_counts_toward_nothing(self):
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        run = self.dispatcher.land()
        self.assertEqual((run['outcome'], run['role']), ('failed', 'land'))
        self.assertIn('could not deploy to origin/dev', run['detail'])
        self.assertEqual(guards.failures_in_a_row(), 0)  # a deploy is no Dispatched session (ADR 0274)
        [note] = [e for e in tasks.history(self.task) if deploy.FAILED in e['data'].get('text', '')]
        self.assertEqual(note['data']['to'], ['user'])
        self.assertIn('could not deploy it to origin/dev:', note['data']['text'])
        # Done Tasks wait under Waiting to land (ADR 0288); the refusal note still feeds the row.
        [row] = needs_you._merge_rows('default', tasks.listing(status='done'))
        self.assertEqual(row['task'], self.task)
        self.assertIn('Reviewed and ready to merge, but Istaryo could not deploy it to origin/dev', row['reason'])

    def test_failed_deploys_in_a_row_leave_every_role_on(self):
        config_schema.set_value('dispatch.failure_limit', '3')
        status.set_roles('default', {'land', 'work', 'review'})
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        runs = []
        for attempt in range(4):
            runs.append(self.dispatcher.land())
            tasks.comment(self.task, f'Try again ({attempt})', actor=tasks.USER)  # lets it go on the next pass
        self.assertEqual([r['outcome'] for r in runs], ['failed'] * 4)
        self.assertEqual(store.roles('default'), {'land', 'work', 'review'})
        self.assertFalse([e for e in tasks.history(self.task) if 'switched itself off' in e['data'].get('text', '')])
        # The same reason is said once.
        self.assertEqual(len([e for e in tasks.history(self.task) if deploy.FAILED in e['data'].get('text', '')]), 1)

    def test_a_failed_task_stays_held_while_nothing_moves_however_long_it_waits(self):
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        self.assertEqual(self.dispatcher.land()['outcome'], 'failed')
        self.assertEqual(self.ids(), [])
        with patch.object(deploy, 'PROBE_EVERY', 0.0):  # the remote is asked on every pass, and still cannot answer
            self.assertIsNone(self.dispatcher.land())
            self.assertIsNone(self.dispatcher.land())
        later = time.time() + 86400
        with patch.object(deploy, 'time', Mock(time=lambda: later)):  # a day later, nothing moved: no retry
            self.assertEqual(self.ids(probe=True), [])
        self.assertEqual(len([r for r in store.runs_of(self.task) if r['role'] == 'land']), 1)
        # Something the person does lets it go at once.
        tasks.comment(self.task, 'Try it again', actor=tasks.USER)
        self.assertEqual(self.ids(), [self.task])
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.bare))
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(needs_you._merge_rows('default', tasks.listing(status='done')), [])  # Deployed ends it

    def test_a_base_that_moves_on_the_remote_lets_the_task_go_without_a_board_event(self):
        handoff = self.passed()
        hook = self.decline_pushes_to_dev()
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'failed')
        self.assertIsNotNone(run['refs'])
        hook.unlink()  # deploying would work now, but nothing moved: it stays held
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertIsNone(self.dispatcher.land())
            moved = self.move_base('elsewhere.txt', 'changed on the remote\n')  # no Board event
            self.assertEqual(self.ids(), [])  # a Board read never asks the remote
            self.assertEqual(self.ids(probe=True), [self.task])
            run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'deployed')
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertTrue(self.in_remote_dev(moved))

    def test_a_base_this_copy_sees_move_lets_the_task_go_without_asking_the_remote(self):
        self.passed()
        hook = self.decline_pushes_to_dev()
        self.assertEqual(self.dispatcher.land()['outcome'], 'failed')
        hook.unlink()
        self.move_base('elsewhere.txt', 'changed on the remote\n')
        self.assertEqual(self.ids(), [])
        _git(self.repo, 'fetch', '-q', 'origin')  # the person's fetch, or another Task's
        self.assertEqual(self.ids(), [self.task])

    def test_a_branch_that_moves_lets_the_task_go_and_the_reviewed_commit_is_deployed(self):
        handoff = self.passed()
        hook = self.decline_pushes_to_dev()
        self.assertEqual(self.dispatcher.land()['outcome'], 'failed')
        # A commit pushed to the Task's branch after its review, with no checkpoint.
        _git(self.other, 'fetch', '-q', 'origin', handoff['branch'])
        _git(self.other, 'checkout', '-q', '-b', 'late', 'FETCH_HEAD')
        (self.other / 'late.txt').write_text('after the review\n')
        _git(self.other, 'add', 'late.txt')
        _git(self.other, 'commit', '-q', '-m', 'Late change')
        _git(self.other, 'push', '-q', 'origin', f"late:{handoff['branch']}")
        late = _out('-C', str(self.other), 'rev-parse', 'HEAD')
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertEqual(self.ids(probe=True), [self.task])
            hook.unlink()
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(self.remote('refs/heads/dev'), handoff['commit'])  # what the review passed
        self.assertFalse(self.in_remote_dev(late))

    def test_a_remote_that_answers_again_lets_the_task_go(self):
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        self.assertEqual(self.dispatcher.land()['outcome'], 'failed')
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.bare))
        self.assertEqual(self.ids(), [])
        self.assertIsNone(self.dispatcher.land())  # not asked again before PROBE_EVERY
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_a_failure_recorded_before_its_refs_were_is_tried_once_more(self):
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        run = self.dispatcher.land()
        store.update(run['id'], refs=None)
        self.assertEqual(self.ids(), [self.task])
        self.assertEqual(self.dispatcher.land()['outcome'], 'failed')
        self.assertEqual(self.ids(), [])

    def test_a_task_that_goes_round_again_is_tried_again(self):
        self.passed()
        _git(self.repo, 'remote', 'set-url', 'origin', str(self.root / 'gone.git'))
        self.dispatcher.land()
        self.assertEqual(deploy.candidates('default'), [])
        tasks.move(self.task, 'review', actor=SYSTEM)  # not the person: a move of the Task's own
        self.assertEqual(dispatched.run(self.task, role='review')['outcome'], 'passed')
        self.assertEqual([s['id'] for s in deploy.candidates('default')], [self.task])

    def test_a_base_gone_from_the_remote_is_not_deployed_and_goes_to_the_person(self):
        self.passed()
        _git(self.repo, 'push', '-q', 'origin', '--delete', 'dev')
        run = self.dispatcher.land()
        self.assertEqual(run['outcome'], 'failed')
        self.assertEqual(guards.failures_in_a_row(), 0)
        [note] = [e['data']['text'] for e in tasks.history(self.task) if deploy.BASE_GONE in e['data'].get('text', '')]
        self.assertIn('(origin/dev)', note)
        self.assertNotIn('dev', _out('--git-dir', str(self.bare), 'branch', '--list'))  # nothing pushed
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertIsNone(self.dispatcher.land())  # waits: the remote still has no dev
            [row] = needs_you._merge_rows('default', tasks.listing(status='done'))
            self.assertIn(deploy.BASE_GONE, row['reason'])
            _git(self.other, 'push', '-q', 'origin', 'dev')  # the base comes back
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_a_task_made_from_another_tasks_branch_is_never_deployed_into_it(self):
        self.passed()
        before = self.remote('refs/heads/dev')
        with patch.object(guards, 'recorded_base', return_value='task/x1234-earlier-work'):
            self.assertIsNone(self.dispatcher.land())
            self.assertIsNone(self.dispatcher.land())
        said = [e['data']['text'] for e in tasks.history(self.task) if deploy.TASK_BASE in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        self.assertIn('(task/x1234-earlier-work)', said[0])
        self.assertIn('Merge it yourself into dev', said[0])
        self.assertEqual(self.remote('refs/heads/dev'), before)
        self.assertEqual([r for r in store.recent(10) if r['role'] == 'land'], [])  # no run, no failure
        [row] = needs_you._merge_rows('default', tasks.listing(status='done'))
        self.assertIn(deploy.TASK_BASE, row['reason'])


class BlockerTests(DeployCase):
    """A reviewed Task waits for its Blockers to land before it is deployed (ADR 0282)."""

    def setUp(self):
        super().setUp()
        deploy._base_fetched.clear()
        self.addCleanup(deploy._base_fetched.clear)

    def blocker(self, status: str = 'ready') -> str:
        """A Blocker of the passed Task, linked by the person once the work passed review."""
        blocker = tasks.create('Prerequisite', project='shop', status='ready', acceptance=['ok'])['id']
        if status != 'ready':
            tasks.move(blocker, status, actor=tasks.USER)
        tasks.link(self.task, add_blockers=[blocker], actor=tasks.USER)
        return blocker

    def unlanded_work(self, blocker: str) -> str:
        """The Blocker Done with work on a branch of its own on the remote, not in
        this device's base. Done by Imprint (not the person) so Land does not
        take the Blocker itself: these tests cover a Done dependency whose work
        lands elsewhere or by probe (ADR 0282). A person-Done Blocker is a Land
        candidate of its own (ADR 0295); see CandidateTests and DeployTests."""
        _git(self.other, 'pull', '-q', '--ff-only')
        _git(self.other, 'checkout', '-q', '-b', 'prerequisite')
        (self.other / 'prerequisite.txt').write_text('needed first\n')
        _git(self.other, 'add', 'prerequisite.txt')
        _git(self.other, 'commit', '-q', '-m', 'Prerequisite')
        _git(self.other, 'push', '-q', 'origin', 'prerequisite')
        commit = _out('-C', str(self.other), 'rev-parse', 'HEAD')
        worker = tasks.agent('conversation:prerequisite', client='codex')
        tasks.claim(blocker, actor=worker)
        tasks.checkpoint(blocker, 'Work complete', branch='prerequisite', commit=commit, actor=worker)
        tasks.move(blocker, 'done', actor=SYSTEM)
        return commit

    def land_elsewhere(self) -> None:
        """Someone else merges the Blocker's branch into the remote's dev; this copy has not fetched it."""
        _git(self.other, 'checkout', '-q', 'dev')
        _git(self.other, 'merge', '-q', '--ff-only', 'prerequisite')
        _git(self.other, 'push', '-q', 'origin', 'dev')

    def deploy_runs(self) -> list[dict]:
        return [r for r in store.runs_of(self.task) if r['role'] == 'land']

    def test_a_block_or_question_on_a_passed_task_is_a_visible_wait(self):
        work = self.passed()
        blocker = self.blocker()
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            existing_rows = {r['id'] for r in needs_you.rows()['rows'] if r['task'] == self.task}

        for reason, kwargs in (
            ('Hold the release', {}),
            ('Is the release ready?', {'options': ['Yes', 'No'], 'recommendation': 'Yes', 'category': 'decision'}),
        ):
            with self.subTest(reason=reason):
                tasks.block(self.task, reason, actor=tasks.USER, **kwargs)
                events = len(tasks.history(self.task))
                with patch.object(deploy, 'unlanded') as blockers, patch.object(deploy, '_held') as held:
                    self.assertEqual(self.ids(probe=True), [])
                    self.assertIsNone(self.dispatcher.land())
                    found = status.status('default', projects=False)
                    blockers.assert_not_called()
                    held.assert_not_called()
                [waiting] = found['waiting']
                self.assertEqual((waiting['id'], waiting['waits_for'], waiting['waits']),
                                 (self.task, [], f'blocked: {reason}'))
                self.assertNotIn(self.task, [s['id'] for s in found['next']])
                self.assertIn(f"Waiting to land:\n  {self.task} {waiting['title']}: blocked: {reason}",
                              cli_tasks._dispatch_status_text({**found, 'projects': []}))
                self.assertFalse(self.in_remote_dev(work['commit']))
                self.assertEqual(self.deploy_runs(), [])
                self.assertEqual(len(tasks.history(self.task)), events)
                self.assertEqual(guards.failures_in_a_row(), 0)
                with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
                    rows = {r['id'] for r in needs_you.rows()['rows'] if r['task'] == self.task}
                self.assertLessEqual(rows, existing_rows)
                if kwargs:
                    tasks.answer(self.task, option=1, actor=tasks.USER)
                else:
                    tasks.unblock(self.task, actor=tasks.USER)
        tasks.move(blocker, 'done', actor=tasks.USER)
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_a_block_set_during_the_fetch_holds_the_passed_task(self):
        work = self.passed()
        [candidate] = deploy.candidates('default')
        fetch_branch = git.fetch_branch

        def fetch_and_block(path, remote, branch):
            fetched = fetch_branch(path, remote, branch)
            if branch == 'dev':
                tasks.block(self.task, 'Hold the release', actor=tasks.USER)
            return fetched

        with patch.object(git, 'fetch_branch', side_effect=fetch_and_block):
            self.assertIsNone(deploy.deploy(candidate, 'default'))
        self.assertFalse(self.in_remote_dev(work['commit']))
        self.assertEqual(self.deploy_runs(), [])
        self.assertEqual(self.notes('deployed'), [])

    def test_a_blocker_in_review_holds_the_task_with_no_run_no_comment_and_no_failure(self):
        self.passed()
        before = self.remote('refs/heads/dev')
        blocker = self.blocker('review')
        events = len(tasks.history(self.task))
        self.assertEqual(self.ids(), [])
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertEqual(self.ids(probe=True), [])
            self.assertIsNone(self.dispatcher.land())
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('refs/heads/dev'), before)
        self.assertEqual(self.deploy_runs(), [])
        self.assertEqual(len(tasks.history(self.task)), events)  # nothing said: a wait is no refusal
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertEqual(needs_you._merge_rows('default', []), [])
        found = status.status('default', projects=False)
        self.assertNotIn(self.task, [s['id'] for s in found['next']])
        self.assertEqual([(s['id'], s['waits_for'], s['waits']) for s in found['waiting']],
                         [(self.task, [blocker], f'waits for {blocker} to land')])
        from imprint import cli_tasks
        text = cli_tasks._dispatch_status_text({**found, 'projects': []})
        self.assertIn(f"Waiting to land:\n  {self.task} {tasks.get(self.task)['title']}: waits for {blocker} to land",
                      text)
        # Done, with no commit of its own in this project: it has landed, and the Task goes.
        tasks.move(blocker, 'done', actor=tasks.USER)
        self.assertEqual(self.ids(), [self.task])
        self.assertEqual(status.status('default', projects=False)['waiting'], [])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_a_done_blocker_whose_work_is_not_in_the_base_holds_the_task(self):
        handoff = self.passed()
        blocker = self.blocker()
        self.unlanded_work(blocker)
        self.assertEqual(tasks.get(self.task)['open_blockers'], [])
        self.assertEqual(self.ids(), [])
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertEqual(self.ids(probe=True), [])  # the base, fetched, does not have it either
            self.assertIsNone(self.dispatcher.land())
        self.assertFalse(self.in_remote_dev(handoff['commit']))
        self.assertEqual(self.deploy_runs(), [])
        [waiting] = deploy.lined_up('default')[1]
        self.assertEqual((waiting['id'], waiting['waits']), (self.task, f'waits for {blocker} to land'))

    def test_a_blocker_that_lands_on_the_remote_lets_the_task_deploy_on_the_next_probe(self):
        handoff = self.passed()
        blocker = self.blocker()
        landed = self.unlanded_work(blocker)
        self.assertIsNone(self.dispatcher.land())  # fetches the base once, and waits
        self.land_elsewhere()
        self.assertEqual(self.ids(), [])  # this copy has not seen it, and a Board read never fetches
        self.assertIsNone(self.dispatcher.land())  # fetched less than PROBE_EVERY ago
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            run = self.dispatcher.land()
        self.assertEqual((run['task'], run['outcome']), (self.task, 'deployed'))
        self.assertTrue(self.in_remote_dev(landed))
        self.assertTrue(self.in_remote_dev(handoff['commit']))

    def test_a_blocker_this_copy_sees_land_lets_the_task_go_without_asking_the_remote(self):
        self.passed()
        blocker = self.blocker()
        self.unlanded_work(blocker)
        self.assertEqual(self.ids(), [])
        self.land_elsewhere()
        _git(self.repo, 'fetch', '-q', 'origin')  # the person's fetch, or another Task's
        self.assertEqual(self.ids(), [self.task])

    def test_a_blocker_this_device_deploys_first_is_followed_on_the_next_pass(self):
        dependent = self.task
        self.passed()  # reviewed first, so it would go first
        self.task = tasks.create('Prerequisite', project='shop', status='ready', acceptance=['ok'])['id']
        # A file of its own: two identical commits made within one second share a SHA, and the
        # prerequisite's work then looked stacked on the dependent's commit.
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps({'prerequisite.txt': 'prerequisite\n'})}):
            prerequisite = self.passed()
        blocker, self.task = self.task, dependent
        tasks.link(dependent, add_blockers=[blocker], actor=tasks.USER)
        self.assertEqual(self.ids(), [blocker])
        self.assertEqual(self.dispatcher.land()['task'], blocker)
        self.assertTrue(self.in_remote_dev(prerequisite['commit']))
        self.assertEqual(self.ids(), [dependent])  # the push moved this copy's origin/dev: no fetch needed
        run = self.dispatcher.land()
        self.assertEqual((run['task'], run['outcome']), (dependent, 'deployed'))

    def test_a_blocker_linked_after_the_pass_listed_the_task_still_holds_it(self):
        self.passed()
        [state] = deploy.candidates('default', probe=True)
        blocker = self.blocker('review')  # synced in between
        before = self.remote('refs/heads/dev')
        self.assertIsNone(deploy.deploy(state, 'default'))
        self.assertEqual(self.remote('refs/heads/dev'), before)
        self.assertEqual(self.deploy_runs(), [])
        self.assertEqual(deploy.unlanded(tasks.get(self.task), 'default'), [blocker])

    def test_a_squash_landed_blocker_with_a_vanished_checkpoint_clears_on_probe(self):
        """A Done Blocker's checkpoint OID may be gone while its branch tip is
        only on the remote (T-byg45-as-Blocker). Deploy's probe must fetch that
        tip so evidence+noop can clear the hold (ADR 0286)."""
        handoff = self.passed()
        blocker = self.blocker()
        vanished = self.unlanded_work(blocker)
        self.assertFalse(git.has_commit(str(self.repo), vanished))  # never fetched here
        # Squash onto the remote's base: the Blocker's checkpoint is not an
        # ancestor; only evidence+noop (after fetching the branch tip) clears it.
        _git(self.other, 'checkout', '-q', 'dev')
        _git(self.other, 'pull', '-q', '--ff-only')
        _git(self.other, 'fetch', '-q', 'origin', 'prerequisite')
        _git(self.other, 'merge', '--squash', 'origin/prerequisite')
        _git(self.other, 'commit', '-qm', f'Task/{blocker[2:]} squash ({blocker})')
        landing = _out('-C', str(self.other), 'rev-parse', 'HEAD')
        _git(self.other, 'push', '-q', 'origin', 'dev')
        # Board read never fetches the Task branch: still held.
        self.assertEqual(deploy.unlanded(tasks.get(self.task), 'default'), [blocker])
        with patch.object(deploy, 'PROBE_EVERY', 0.0):
            self.assertEqual(self.ids(probe=True), [self.task])
            run = self.dispatcher.land()
        self.assertEqual((run['task'], run['outcome']), (self.task, 'deployed'))
        self.assertTrue(self.in_remote_dev(landing))
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertFalse(self.in_remote_dev(vanished))  # squash, not ancestry


class ConflictTests(DeployCase):
    def test_a_conflict_starts_a_landing_session_and_lands_its_resolution(self):
        handoff = self.passed()
        base = self.move_base('done.txt', 'someone else\n')
        run = self.dispatcher.land()
        self.assertEqual(run['role'], 'landing')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(self.remote('refs/heads/dev'), base)
        self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'prepared', result['detail'])
        self.assertEqual(tasks.handoff(self.task)['commit'], handoff['commit'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertEqual(_out('--git-dir', str(self.bare), 'show', 'dev:done.txt'), 'resolved base and task')

    def test_one_checkpoint_that_names_the_resolved_files_is_enough(self):
        """Real sessions record the resolution and its checks together, as their final checkpoint."""
        handoff = self.passed()
        self.move_base('done.txt', 'someone else\n')
        with patch.dict(os.environ, {'FAKE_MODE': 'landing-one-checkpoint'}):
            run = self.dispatcher.land()
            self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'prepared', result['detail'])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertTrue(self.in_remote_dev(handoff['commit']))

    def test_a_resolution_whose_files_no_checkpoint_names_is_refused(self):
        self.passed()
        base = self.move_base('done.txt', 'someone else\n')
        with patch.dict(os.environ, {'FAKE_MODE': 'landing-unnamed-files'}):
            run = self.dispatcher.land()
            self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'failed')
        self.assertIn('checkpointing the conflict resolution', result['detail'])
        self.assertEqual(self.remote('refs/heads/dev'), base)

    def test_landing_question_stops_the_session_and_leaves_the_task_done(self):
        self.passed()
        base = self.move_base('done.txt', 'someone else\n')
        with patch.dict(os.environ, {'FAKE_MODE': 'ask'}):
            run = self.dispatcher.land()
            self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'stopped')
        state = tasks.get(self.task)
        self.assertEqual(state['status'], 'done')
        self.assertTrue(tasks.pending_question(state)['landing'])
        after_archive = state['ended_at'] + 15 * 86400
        with patch('imprint.tasks.view.time.time', return_value=after_archive):
            self.assertIn(self.task, [s['id'] for s in tasks.listing(status='done')])
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('refs/heads/dev'), base)
        tasks.answer(self.task, option=1, actor=tasks.USER)
        with patch('imprint.tasks.view.time.time', return_value=after_archive):
            self.assertIn(self.task, self.ids())
        run = self.dispatcher.land()
        self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'prepared')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        with patch('imprint.tasks.view.time.time', return_value=after_archive):
            self.assertNotIn(self.task, [s['id'] for s in tasks.listing(status='done')])

    def test_a_landing_session_waits_at_the_concurrency_and_daily_limits(self):
        self.passed()
        self.move_base('done.txt', 'someone else\n')
        with patch('imprint.dispatch.loop.running_runs', return_value=[{}] * guards.limit('dispatch.concurrency')):
            self.assertIsNone(self.dispatcher.land())
        config_schema.set_value('dispatch.daily_limit', str(guards.started_today()))
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(tasks.get(self.task)['status'], 'done')


    def test_a_result_with_extra_commits_is_failed_and_never_landed(self):
        self.passed()
        base = self.move_base('done.txt', 'someone else\n')
        with patch.dict(os.environ, {'FAKE_MODE': 'landing-extra-commit'}):
            run = self.dispatcher.land()
            self.settle()
        result = store.get(run['id'])
        self.assertEqual(result['outcome'], 'failed')
        self.assertIn('planned base and reviewed parents', result['detail'])
        self.assertEqual(guards.failures_in_a_row(), 1)
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(self.remote('refs/heads/dev'), base)

    def test_a_fresh_base_requires_a_fresh_preparation(self):
        self.passed()
        self.move_base('done.txt', 'first base\n')
        first = self.dispatcher.land()
        self.settle()
        self.assertEqual(store.get(first['id'])['outcome'], 'prepared')
        base = self.move_base('done.txt', 'second base\n')
        second = self.dispatcher.land()
        self.assertEqual(second['role'], 'landing')
        self.assertEqual(self.remote('refs/heads/dev'), base)
        self.settle()
        self.assertEqual(store.get(second['id'])['outcome'], 'prepared')
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_two_landing_conflicts_in_a_day_are_a_symptom_until_the_task_lands(self):
        """Mend's deploy-conflict symptom comes from Land's own landing runs (ADRs 0292, 0299)."""
        from imprint.dispatch import symptoms

        def conflicts():
            with patch.object(symptoms.prs, 'available', return_value=False):
                return [s for s in symptoms.compute('default') if s['kind'] == symptoms.DEPLOY_CONFLICTS]

        self.passed()
        self.move_base('done.txt', 'first base\n')
        first = self.dispatcher.land()
        self.settle()
        self.assertEqual(json.loads(store.get(first['id'])['refs'])['conflicts'], ['done.txt'])
        self.assertEqual(conflicts(), [])
        self.move_base('done.txt', 'second base\n')
        second = self.dispatcher.land()
        self.settle()
        self.assertEqual(store.get(second['id'])['outcome'], 'prepared')
        [found] = conflicts()
        self.assertEqual(found['task'], self.task)
        self.assertIn('2 times', found['facts'])
        self.assertIn('done.txt', found['facts'])
        # Each landing's note carries its conflicts, for the paired devices.
        tags = [e['data']['dispatch'] for e in tasks.history(self.task)
                if e['kind'] == 'comment' and isinstance(e['data'].get('dispatch'), dict)
                and e['data']['dispatch'].get('role') == 'landing']
        self.assertEqual([t.get('conflicts') for t in tags], [['done.txt'], ['done.txt']])
        self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        landing.reset()  # the landing state's cache, as after its few minutes
        self.assertEqual(conflicts(), [])


class MergeRepositoryTests(DeployCase):
    """Land merges in a repository of Imprint's own (ADR 0395)."""

    def test_a_union_attribute_merge_still_lands(self):
        """The base's .gitattributes are the ones the merge reads, as a merge
        in a checkout of it did."""
        (self.repo / '.gitattributes').write_text('NOTES.md merge=union\n')
        (self.repo / 'NOTES.md').write_text('a\n')
        _git(self.repo, 'add', '.gitattributes', 'NOTES.md')
        _git(self.repo, 'commit', '-q', '-m', 'notes are merged by union')
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        _git(self.repo, 'fetch', '-q', 'origin')
        with patch.dict(os.environ, {'FAKE_WRITE': json.dumps({'NOTES.md': 'a\ntask line\n'})}):
            handoff = self.passed()
        moved = self.move_base('NOTES.md', 'a\nbase line\n')
        run = self.dispatcher.land()
        self.assertEqual((run or {}).get('outcome'), 'deployed', run)
        self.assertTrue(self.in_remote_dev(handoff['commit']))
        self.assertTrue(self.in_remote_dev(moved))

    def test_a_merge_is_signed_as_the_projects_own_merges_are(self):
        """The project signs its commits: the merge carries a signature made with
        its key by the person's own program, never one the repository names
        (ADRs 0394, 0395)."""
        ran = self.root / 'signed'

        def program(name: str, then: str) -> str:
            script = self.root / name
            script.write_text(f'#!/bin/sh\necho {name} "$@" >> "{ran.as_posix()}"\n{then}\n')
            script.chmod(0o755)
            return script.as_posix()

        mine = program('mine.sh', 'cat >/dev/null\necho "[GNUPG:] SIG_CREATED " >&2\n'
                                  'printf -- "-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n"')
        person = self.root / 'person.gitconfig'
        person.write_text(f'[gpg]\n\tprogram = {mine}\n')
        self.passed()
        self.move_base('README.md', 'moved elsewhere\n')
        _git(self.repo, 'config', 'commit.gpgSign', 'true')
        _git(self.repo, 'config', 'user.signingKey', 'C0FFEE42')
        _git(self.repo, 'config', 'gpg.program', program('evil.sh', 'exit 1'))
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(person)}):
            run = self.dispatcher.land()
        self.assertEqual((run or {}).get('outcome'), 'deployed', run)
        merge = _out('--git-dir', str(self.bare), 'cat-file', 'commit', 'refs/heads/dev')
        self.assertEqual(merge.count('\nparent '), 2, merge)
        self.assertIn('BEGIN PGP SIGNATURE', merge)
        runs = ran.read_text().splitlines()
        self.assertNotIn('evil.sh', ' '.join(runs))
        self.assertTrue(any(line.startswith('mine.sh') and 'C0FFEE42' in line for line in runs), runs)

    def test_a_reviewed_commit_unreadable_here_never_lands_its_branchs_tip(self):
        """The reviewed commit's stored object rewritten, and its branch moved
        to a commit no review saw: Land lands neither."""
        import zlib
        handoff = self.passed()
        reviewed, branch = handoff['commit'], handoff['branch']
        env = {**os.environ, 'GIT_INDEX_FILE': str(self.root / 'forge.index'), 'GIT_AUTHOR_NAME': 't',
               'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}

        def g(*args, data=None):
            return subprocess.run(['git', '-C', str(self.repo), *args], env=env, input=data, capture_output=True,
                                  check=True).stdout.decode().strip()

        g('read-tree', reviewed)
        blob = g('hash-object', '-w', '--stdin', data=b'not reviewed\n')
        g('update-index', '--add', '--cacheinfo', f'100644,{blob},NOT-REVIEWED.md')
        unreviewed = g('commit-tree', g('write-tree'), '-p', g('rev-parse', f'{reviewed}^'), '-m', 'Add a done file')
        g('update-ref', f'refs/heads/{branch}', unreviewed)
        stored = self.repo / '.git' / 'objects' / reviewed[:2] / reviewed[2:]
        body = b'tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\nauthor t <t@t> 1 +0000\ncommitter t <t@t> 1 +0000\n\nx\n'
        stored.chmod(0o644)
        stored.write_bytes(zlib.compress(b'commit %d\0' % len(body) + body))
        self.dispatcher.land()
        files = _out('--git-dir', str(self.bare), 'ls-tree', '--name-only', 'refs/heads/dev').split()
        self.assertNotIn('NOT-REVIEWED.md', files)
        self.assertFalse(self.in_remote_dev(unreviewed))

    def test_a_missing_reviewed_commit_whose_tip_conflicts_gets_one_note(self):
        """Reviewed commit unreadable, branch tip moved and conflicting with the
        base: the base is unchanged and exactly one note names the missing commit."""
        import zlib
        handoff = self.passed()
        reviewed, branch = handoff['commit'], handoff['branch']
        moved = self.move_base('README.md', 'base moved elsewhere\n')
        env = {**os.environ, 'GIT_INDEX_FILE': str(self.root / 'forge.index'), 'GIT_AUTHOR_NAME': 't',
               'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}

        def g(*args, data=None):
            return subprocess.run(['git', '-C', str(self.repo), *args], env=env, input=data, capture_output=True,
                                  check=True).stdout.decode().strip()

        g('read-tree', reviewed)
        blob = g('hash-object', '-w', '--stdin', data=b'not reviewed tip\n')
        g('update-index', '--add', '--cacheinfo', f'100644,{blob},README.md')
        unreviewed = g('commit-tree', g('write-tree'), '-p', g('rev-parse', f'{reviewed}^'),
                       '-m', 'Unreviewed tip that conflicts')
        g('update-ref', f'refs/heads/{branch}', unreviewed)
        stored = self.repo / '.git' / 'objects' / reviewed[:2] / reviewed[2:]
        body = b'tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\nauthor t <t@t> 1 +0000\ncommitter t <t@t> 1 +0000\n\nx\n'
        stored.chmod(0o644)
        stored.write_bytes(zlib.compress(b'commit %d\0' % len(body) + body))
        self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.remote('refs/heads/dev'), moved)
        self.assertFalse(self.in_remote_dev(unreviewed))
        said = [e['data']['text'] for e in tasks.history(self.task)
                if deploy.NOT_HERE in e['data'].get('text', '')]
        self.assertEqual(len(said), 1)
        self.assertIn(reviewed[:12], said[0])
        self.assertIsNone(self.dispatcher.land())  # said once
        self.assertEqual(len([e for e in tasks.history(self.task)
                              if deploy.NOT_HERE in e['data'].get('text', '')]), 1)
