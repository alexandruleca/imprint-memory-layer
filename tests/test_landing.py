"""Landing status for Done Tasks (ADR 0288)."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import landing, needs_you, tasks
from imprint.dispatch import folders, git, guards, status, store

from test_needs_you import NeedsYouCase


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _commit(cwd: Path, path: str, text: str, message: str) -> str:
    (cwd / path).parent.mkdir(parents=True, exist_ok=True)
    (cwd / path).write_text(text)
    _git(cwd, 'add', path)
    _git(cwd, 'commit', '-qm', message)
    return _git(cwd, 'rev-parse', 'HEAD')


class LandingReasons(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        landing.reset()
        guards._landing_cache.clear()
        self.addCleanup(landing.reset)
        self.addCleanup(guards._landing_cache.clear)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        _git(self.repo, 'init', '-q', '-b', 'dev')
        _git(self.repo, 'config', 'user.name', 'Alex Example')
        _git(self.repo, 'config', 'user.email', 'alex@example.test')
        self.base = _commit(self.repo, 'README.md', 'start\n', 'start')
        _git(self.repo, 'remote', 'add', 'origin', str(self.root / 'remote.git'))
        _git(self.root, 'init', '-q', '--bare', 'remote.git')
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev')

    def folder(self) -> dict:
        return {'ok': True, 'path': str(self.repo), 'project': 'shop', 'branch': 'dev', 'commit': self.base}

    def state(self, **over) -> dict:
        tip = over.pop('commit', None)
        branch = over.pop('branch', 'task/abc12-work')
        last = {'branch': branch, 'commit': tip, 'text': 'done', 'by': {'kind': 'agent'}, 'at': time.time()}
        if 'pushed' in over:
            last['pushed'] = over.pop('pushed')
        if 'stacked_on' in over:
            last['stacked_on'] = over.pop('stacked_on')
        return {
            'id': 'T-abc12', 'title': 'Ship it', 'status': 'done', 'kind': 'task', 'project': 'shop',
            'created_at': time.time() - 3600, 'status_at': time.time() - 100, 'updated_at': time.time() - 100,
            'ended_at': time.time() - 100, 'last_checkpoint': last, **over,
        }

    def compute(self, state, *, deploy_on=False, roles=None):
        roles = set(roles or ()) | ({'land'} if deploy_on else set())
        with patch.object(folders, 'resolve', return_value=self.folder()), \
                patch.object(store, 'roles', return_value=roles), \
                patch.object(guards, 'recorded_base', return_value=None), \
                patch.object(tasks, 'handoff', return_value={
                    'branch': state['last_checkpoint'].get('branch'),
                    'commit': state['last_checkpoint'].get('commit')}):
            return landing._compute_one(state, 'default', memo={})

    def branch_work(self, *, name='task/abc12-work', file='feature.py', text='feature\n',
                    message='Work on T-abc12') -> str:
        _git(self.repo, 'checkout', '-qb', name)
        tip = _commit(self.repo, file, text, message)
        _git(self.repo, 'checkout', '-q', 'dev')
        return tip

    def test_landed_when_work_is_ancestor(self):
        work = self.branch_work()
        _git(self.repo, 'merge', '-q', '--ff-only', 'task/abc12-work')
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        answer = self.compute(self.state(commit=work, pushed=True))
        self.assertTrue(answer['landed'])
        self.assertEqual(answer['label'], 'landed')

    def test_not_pushed(self):
        work = self.branch_work()
        answer = self.compute(self.state(commit=work, pushed=False))
        self.assertFalse(answer['landed'])
        self.assertEqual(answer['reason'], landing.NOT_PUSHED)

    def test_the_remote_dev_history_counts_before_the_release_on_main(self):
        _git(self.repo, 'push', '-q', 'origin', 'dev:main')
        work = _commit(self.repo, 'work', 'landed', 'the change')
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        _git(self.repo, 'checkout', '-qb', 'main', '--track', 'origin/main')
        with patch.object(self, 'folder', return_value={**self.folder(), 'branch': 'main'}):
            checkpoint = self.state(commit=work, branch='dev', pushed=True)
            answer = self.compute(checkpoint)
            self.assertTrue(answer['landed'], answer)
            self.assertFalse(answer['as_guard'])
            self.assertTrue(self.compute(self.state(commit=work, pushed=True,
                                                    landing_commit={'reviewed': work, 'commit': work}))['landed'])
            with patch.object(landing, '_branch_origin', return_value=('main', self.base)):
                self.assertFalse(self.compute(checkpoint)['landed'])
            _git(self.repo, 'update-ref', '-d', 'refs/remotes/origin/dev')
            self.assertFalse(self.compute(checkpoint)['landed'])

    def test_stacked_from_checkpoint(self):
        work = self.branch_work()
        _git(self.repo, 'push', '-q', 'origin', 'task/abc12-work')
        answer = self.compute(self.state(commit=work, pushed=True, stacked_on=['T-other']))
        self.assertEqual(answer['reason'], landing.STACKED)
        self.assertIn('T-other', answer['action'])

    def test_conflicts_with_the_base(self):
        work = self.branch_work(file='README.md', text='from work\n')
        _git(self.repo, 'checkout', '-q', 'dev')
        _commit(self.repo, 'README.md', 'from base\n', 'base moved')
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        _git(self.repo, 'push', '-q', 'origin', 'task/abc12-work')
        answer = self.compute(self.state(commit=work, pushed=True))
        self.assertEqual(answer['reason'], landing.CONFLICTS)

    def test_waiting_for_deploy_when_deploy_may_push(self):
        work = self.branch_work()
        _git(self.repo, 'push', '-q', 'origin', 'task/abc12-work')
        with patch.object(landing.deploy, '_allowed', return_value=True):
            answer = self.compute(self.state(commit=work, pushed=True), deploy_on=True)
        self.assertEqual(answer['reason'], landing.WAITING_DEPLOY)

    def test_waiting_for_your_merge_when_deploy_may_not(self):
        work = self.branch_work()
        _git(self.repo, 'push', '-q', 'origin', 'task/abc12-work')
        with patch.object(landing.deploy, '_allowed', return_value=False):
            answer = self.compute(self.state(commit=work, pushed=True), deploy_on=True)
        self.assertEqual(answer['reason'], landing.WAITING_MERGE)

    def test_waiting_for_your_merge_when_deploy_is_off(self):
        work = self.branch_work()
        _git(self.repo, 'push', '-q', 'origin', 'task/abc12-work')
        answer = self.compute(self.state(commit=work, pushed=True), deploy_on=False)
        self.assertEqual(answer['reason'], landing.WAITING_MERGE)

    def test_unknown_here_without_a_folder(self):
        state = self.state(commit='deadbeef' * 5)
        with patch.object(folders, 'resolve', return_value={'ok': False, 'missing': True, 'project': 'shop'}), \
                patch.object(tasks, 'handoff', return_value={'branch': 'task/abc12-work', 'commit': None}):
            answer = landing._compute_one(state, 'default', memo={})
        self.assertEqual(answer['reason'], landing.UNKNOWN)
        self.assertTrue(answer['unknown'])

    def test_a_device_without_a_folder_uses_the_open_land_pull_request_note(self):
        state = self.state(commit='deadbeef' * 5)
        url = 'https://github.com/example/shop/pull/42'
        note = {'text': 'Imprint opened pull request #42 for this Task into origin/main (head task/abc12-work). '
                        f'It waits for you to merge it on GitHub: {url}',
                'at': time.time(), 'by': {'kind': 'system'}}
        state['comments'] = [note]
        with patch.object(folders, 'resolve', return_value={'ok': False}), \
             patch.object(tasks, 'handoff', return_value=state['last_checkpoint']), \
             patch.object(landing, '_read_setting', return_value=None) as peer, \
             patch.object(tasks, 'project_source', return_value={'remote': 'git@github.com:Example/Shop.git'}) as source:
            answer = landing._compute_one(state, 'default', memo={})
            self.assertEqual(answer['reason'], landing.WAITING_MERGE)
            self.assertEqual(answer['links'], [{'label': 'Pull request', 'url': url}])
            self.assertFalse(landing._may_write(None, None, answer, landing._inputs(state)))
            with landing.cached_only(), patch.object(tasks, 'listing', return_value=[state]), \
                 patch.object(store, 'roles', return_value=set()), \
                 patch.object(landing, '_rows', return_value=({}, {})), \
                 patch.object(landing, '_refresh_later'):
                cached = landing.refresh('default')[state['id']]
            self.assertEqual((cached['reason'], cached['links']), (answer['reason'], answer['links']))

            local = self.compute(state)
            self.assertEqual(local['links'], answer['links'])
            self.assertNotIn(state['id'], landing.settled({state['id']: local}))

            source.return_value = None
            self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])
            source.return_value = {'remote': 'https://github.com/example/shop'}
            for change in (url.replace('/shop/', '/other/'), url.replace('/42', '/43')):
                state['comments'] = [{**note, 'text': note['text'].replace(url, change)}]
                self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])
            state['comments'] = [note]

            peer.return_value = landing._answer(landed=True)
            self.assertTrue(landing._compute_one(state, 'default', memo={})['landed'])

            peer.return_value = None
            for text in ('Deployed into main.', "Imprint's pull request #42 for this Task into origin/main was closed without merging."):
                state['comments'] = [note, {'text': text, 'by': {'kind': 'system'}}]
                self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])
            state['comments'] = [{**note, 'text': 'Session summary: ' + note['text']}]
            self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])
            state['comments'] = [{**note, 'by': {'kind': 'agent'}}]
            self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])

    def test_a_missing_checkpoint_is_identified_on_the_device_that_checked_it(self):
        commit = 'deadbeef' * 5
        state = self.state(commit=commit)
        handoff = {**state['last_checkpoint'], 'commit_missing_device': 'this-device'}
        with patch.object(folders, 'resolve', return_value=self.folder()), \
             patch.object(tasks, 'handoff', return_value=handoff), \
             patch.object(landing.actors, '_device', return_value='this-device') as device:
            answer = landing._compute_one(state, 'default', memo={})
            self.assertEqual(answer['reason'], 'missing_checkpoint_commit')
            self.assertIn(commit[:12], answer['action'])
            self.assertTrue(landing.waits(answer))

            device.return_value = 'elsewhere'
            self.assertTrue(landing._compute_one(state, 'default', memo={})['unknown'])

    def test_shown_label(self):
        self.assertEqual(landing.shown({'landed': True}), 'landed')
        self.assertEqual(landing.shown({'landed': False, 'reason': landing.NOT_PUSHED}),
                         'not landed: not pushed')


class LandingByOwnWork(LandingReasons):
    """What a device can say of a Done Task's own work, and what it cannot (ADR 0306)."""

    def test_a_task_with_no_commit_has_nothing_to_land_wherever_its_project_lives(self):
        for branch in (None, 'dev', 'main'):
            state = self.state(branch=branch)
            with patch.object(folders, 'resolve', return_value={'ok': False, 'missing': True, 'project': 'shop'}), \
                    patch.object(tasks, 'handoff', return_value={'branch': branch, 'commit': None}):
                answer = landing._compute_one(state, 'default', memo={})
            self.assertTrue(answer['landed'], branch)
            self.assertFalse(answer['unknown'], branch)

    def test_a_commit_on_the_base_never_takes_the_bases_tip_as_its_work(self):
        _commit(self.repo, 'local.py', 'local\n', 'feat: committed on dev, never pushed')
        local = _git(self.repo, 'rev-parse', 'HEAD')
        answer = self.compute(self.state(branch='dev', commit=local))
        self.assertEqual(answer['reason'], landing.NOT_PUSHED)
        _git(self.repo, 'push', '-q', 'origin', 'dev')
        landing.reset()
        self.assertTrue(self.compute(self.state(branch='dev', commit=local))['landed'])

    def test_work_whose_commits_are_not_here_is_unknown_not_unpushed(self):
        answer = self.compute(self.state(commit='a' * 40, branch='task/abc12-elsewhere'))
        self.assertTrue(answer['unknown'])
        self.assertEqual(answer['reason'], landing.UNKNOWN)
        self.assertFalse(landing.waits(answer))

    def test_a_copy_of_the_base_older_than_a_day_says_nothing_of_what_waits(self):
        work = self.branch_work()
        logged = self.repo / '.git' / 'logs' / 'refs' / 'remotes' / 'origin' / 'dev'
        self.assertTrue(logged.exists())  # the push wrote it
        old = time.time() - landing.FRESH_FOR - 60
        os.utime(logged, (old, old))
        stale = self.compute(self.state(commit=work, pushed=False))
        self.assertTrue(stale['unknown'])
        self.assertIn('fetched origin/dev over a day ago', stale['action'])
        os.utime(logged, None)
        landing.reset()
        fresh = self.compute(self.state(commit=work, pushed=False))
        self.assertEqual(fresh['reason'], landing.NOT_PUSHED)
        self.assertGreater(fresh['fetched'], time.time() - 60)

    def test_fetching_another_branch_does_not_freshen_the_base(self):
        """FETCH_HEAD from origin/other must not make a stale origin/dev look fresh (ADR 0319)."""
        work = self.branch_work()
        _git(self.repo, 'checkout', '-qb', 'other')
        _commit(self.repo, 'other.md', 'other\n', 'docs: other branch')
        _git(self.repo, 'push', '-q', 'origin', 'other')
        _git(self.repo, 'checkout', '-q', 'dev')
        logged = self.repo / '.git' / 'logs' / 'refs' / 'remotes' / 'origin' / 'dev'
        old = time.time() - landing.FRESH_FOR - 60
        os.utime(logged, (old, old))
        fetch_head = self.repo / '.git' / 'FETCH_HEAD'
        if fetch_head.exists():
            os.utime(fetch_head, (old, old))
        _git(self.repo, 'fetch', '-q', 'origin', 'other')
        self.assertIn("branch 'other' of", fetch_head.read_text(encoding='utf-8'))
        self.assertNotIn("branch 'dev' of", fetch_head.read_text(encoding='utf-8'))
        self.assertGreater(fetch_head.stat().st_mtime, old + 30)
        self.assertLess(logged.stat().st_mtime, time.time() - landing.FRESH_FOR)
        stale = self.compute(self.state(commit=work, pushed=False))
        self.assertTrue(stale['unknown'])
        self.assertIn('fetched origin/dev over a day ago', stale['action'])

    def test_the_background_refresh_fetches_a_stale_base_at_most_hourly(self):
        other = self.root / 'other'
        _git(self.root, 'clone', '-q', '-b', 'dev', str(self.root / 'remote.git'), str(other))
        _git(other, 'config', 'user.name', 'Alex Example')
        _git(other, 'config', 'user.email', 'alex@example.test')
        moved = _commit(other, 'news.md', 'news\n', 'docs: news')
        _git(other, 'push', '-q', 'origin', 'dev')
        logged = self.repo / '.git' / 'logs' / 'refs' / 'remotes' / 'origin' / 'dev'
        old = time.time() - landing.FETCH_AFTER - 60
        os.utime(logged, (old, old))
        done = [self.state(commit=self.base)]
        with patch.object(folders, 'resolve', return_value=self.folder()):
            landing._fetch_stale('default', done, {})
            self.assertEqual(_git(self.repo, 'rev-parse', 'refs/remotes/origin/dev'), moved)
            with patch.object(git, 'fetch_branch') as again:
                os.utime(logged, (old, old))
                landing._fetch_stale('default', done, {})
        again.assert_not_called()  # tried within the hour already


class SyncedAnswers(unittest.TestCase):
    """Which device's answer stands, and which a device without the folder shows (ADR 0306)."""

    def state(self) -> dict:
        return {'id': 'T-abc12', 'last_checkpoint': {'commit': 'c' * 40, 'branch': 'task/abc12-work'}}

    def row(self, **over) -> dict:
        return {'landed': False, 'reason': landing.NOT_PUSHED, 'unknown': False, 'device': 'peer',
                'inputs': landing._inputs(self.state()), 'computed_at': 1_000_000.0, **over}

    def test_a_device_without_the_folder_shows_only_answers_it_can_trust(self):
        state = self.state()
        self.assertFalse(landing._trusted(None, state))
        self.assertFalse(landing._trusted(self.row(), state))  # says not when it fetched: before ADR 0306, or never
        self.assertTrue(landing._trusted(self.row(fetched=1_000_000.0 - 3600), state))
        self.assertFalse(landing._trusted(self.row(fetched=1_000_000.0 - landing.FRESH_FOR - 1), state))
        self.assertTrue(landing._trusted(self.row(landed=True, reason=None), state))
        self.assertFalse(landing._trusted(self.row(landed=True, reason=None, inputs='["other"]'), state))
        self.assertFalse(landing._trusted(self.row(unknown=True, reason=landing.UNKNOWN), state))

    def test_two_devices_never_take_turns_rewriting_one_answer(self):
        inputs = landing._inputs(self.state())
        landed = {'landed': True, 'unknown': False, 'fetched': 5.0}
        waiting = {'landed': False, 'unknown': False, 'fetched': 5.0}
        unknown = {'landed': False, 'unknown': True}
        peer_landed = self.row(landed=True, reason=None, fetched=9.0)
        peer_waiting = self.row(fetched=3.0)
        self.assertTrue(landing._may_write(None, None, waiting, inputs))
        self.assertFalse(landing._may_write(None, None, unknown, inputs))
        self.assertFalse(landing._may_write({'landed': False, 'unknown': False}, None, unknown, inputs))  # keeps the last known
        self.assertFalse(landing._may_write(None, peer_landed, unknown, inputs))
        self.assertFalse(landing._may_write(None, peer_landed, waiting, inputs))  # the peer found it in its base
        self.assertFalse(landing._may_write(None, peer_landed, landed, inputs))  # says the same
        self.assertTrue(landing._may_write(None, peer_waiting, landed, inputs))
        self.assertTrue(landing._may_write(None, peer_waiting, waiting, inputs))  # fetched later than the peer
        self.assertFalse(landing._may_write(None, self.row(fetched=9.0), waiting, inputs))
        self.assertTrue(landing._may_write(None, self.row(), waiting, inputs))  # the peer says not when it fetched
        self.assertTrue(landing._may_write(None, {**peer_landed, 'inputs': '["older work"]'}, waiting, inputs))


class LandingNeedsYou(NeedsYouCase):
    def setUp(self):
        super().setUp()
        landing.reset()
        self.addCleanup(landing.reset)
        # A read may start a background refresh that writes to this test's data folder:
        # wait for it before the folder is removed (macOS: "Directory not empty").
        self.addCleanup(self.settled)
        status.set_roles('default', {'review'})  # quiet Review column

    def settled(self, timeout: float = 10.0) -> None:
        end = time.time() + timeout
        while landing._refreshing and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(landing._refreshing)

    def _done(self, title='Done work', **landing_answer):
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        task = tasks.create(title, project='shop', acceptance=['ok'], status='ready')['id']
        tasks.claim(task, actor=agent)
        tasks.checkpoint(task, 'worked', branch='task/x-work', commit='a' * 40, actor=agent)
        tasks.move(task, 'review', actor=agent)
        tasks.move(task, 'done')
        answer = landing._answer(
            landed=landing_answer.get('landed', False),
            reason=landing_answer.get('reason', landing.WAITING_MERGE),
            since=landing_answer.get('since', time.time() - 100),
            links=landing_answer.get('links'),
        )
        # Seed the cache so Needs you does not need a real git folder.
        # deploy_on must match store.roles or refresh() treats the entry as stale.
        landing._cache['default'] = {
            'at': time.time(), 'by_id': {task: answer},
            'deploy_on': 'land' in store.roles('default'),
        }
        return task, answer

    def test_waiting_to_land_group_lists_not_landed_done_tasks(self):
        task, _ = self._done()
        [row] = self.rows('landing')
        self.assertEqual(row['task'], task)
        self.assertIn('Waiting to land', row['reason'])
        self.assertIn('waiting for your merge', row['reason'])
        self.assertFalse(row.get('escalated'))

    def test_landed_done_task_leaves_needs_you(self):
        task, _ = self._done(landed=True, reason=None)
        self.assertEqual(self.rows('landing'), [])
        # Board still shows landed.
        with patch.object(landing, 'refresh', return_value={task: landing._answer(landed=True, since=time.time())}):
            shown = self.api.get('/api/tasks/board').json()['columns']['done']
        found = next(t for t in shown if t['id'] == task)
        self.assertTrue(found['landing']['landed'])
        self.assertEqual(found['landing']['label'], 'landed')

    def test_escalated_entry_counts_on_orb_fresh_does_not(self):
        fresh, _ = self._done('Fresh', since=time.time() - 60)
        old, _ = self._done('Old', since=time.time() - landing.ESCALATE_AFTER - 10,
                            reason=landing.WAITING_MERGE)
        # Rebuild cache with both.
        landing._cache['default'] = {
            'at': time.time(),
            'deploy_on': 'land' in store.roles('default'),
            'by_id': {
                fresh: landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 60),
                old: landing._answer(landed=False, reason=landing.WAITING_MERGE,
                                    since=time.time() - landing.ESCALATE_AFTER - 10),
            },
        }
        rows = needs_you.rows()['rows']
        landing_rows = [r for r in rows if r['kind'] == 'landing']
        self.assertEqual({r['task'] for r in landing_rows}, {fresh, old})
        escalated = [r for r in landing_rows if r.get('escalated')]
        self.assertEqual([r['task'] for r in escalated], [old])
        # Orb count uses beyond(): only escalated landing rows.
        counted = needs_you.beyond(rows, [])
        self.assertEqual([r['task'] for r in counted if r['kind'] == 'landing'], [old])
        self.assertEqual(needs_you.entries(landing_rows), 2)  # tab lists both

    def test_peer_setting_syncs(self):
        self.assertTrue(landing.setting_ok('landing:T-abc12', json.dumps({
            'landed': False, 'reason': 'not_pushed', 'action': 'Push it.', 'links': [],
            'since': 1.0, 'device': 'other', 'unknown': False})))
        self.assertFalse(landing.setting_ok('landing:T-abc12', 'nope'))

    def test_attach_invalidates_when_done_set_grows(self):
        # Warm cache with one Done Task; a later Done Task must get a badge
        # without waiting for TTL (attach goes through refresh).
        old, old_answer = self._done('Old')
        new = tasks.create('New', project='shop', acceptance=['ok'], status='ready')['id']
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        tasks.claim(new, actor=agent)
        tasks.checkpoint(new, 'worked', branch='task/y-work', commit='b' * 40, actor=agent)
        tasks.move(new, 'review', actor=agent)
        tasks.move(new, 'done')
        # Cache still only knows about old (TTL warm).
        landing._cache['default'] = {
            'at': time.time(),
            'deploy_on': 'land' in store.roles('default'),
            'by_id': {old: old_answer},
        }
        fresh = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 50)

        def compute(state, workspace, memo=None):
            return old_answer if state['id'] == old else fresh

        with patch.object(landing, '_compute_one', side_effect=compute):
            shown = landing.attach([
                {'id': old, 'status': 'done', 'kind': 'task'},
                {'id': new, 'status': 'done', 'kind': 'task'},
            ], 'default')
        by_id = {s['id']: s for s in shown}
        self.assertIn('landing', by_id[old])
        self.assertIn('landing', by_id[new])
        self.assertFalse(by_id[new]['landing']['landed'])
        self.assertEqual(by_id[new]['landing']['reason'], landing.WAITING_MERGE)

    def test_attach_invalidates_when_deploy_flips(self):
        task, _ = self._done('Deploy flip', reason=landing.WAITING_DEPLOY)
        # Warm cache recorded while Deploy was on; role is now off.
        landing._cache['default'] = {
            'at': time.time(),
            'deploy_on': True,
            'by_id': {task: landing._answer(
                landed=False, reason=landing.WAITING_DEPLOY, since=time.time() - 100)},
        }
        status.set_roles('default', {'review'})  # Deploy off
        updated = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 100)
        with patch.object(landing, '_compute_one', return_value=updated):
            [shown] = landing.attach([{'id': task, 'status': 'done', 'kind': 'task'}], 'default')
        self.assertEqual(shown['landing']['reason'], landing.WAITING_MERGE)
        self.assertIn('your merge', shown['landing']['label'])

    def test_attach_recomputes_escalated_at_serve_time(self):
        # Baked escalated=False from when the answer was computed; since then
        # the Task crossed 24h — serve must escalate without waiting for TTL.
        since = time.time() - landing.ESCALATE_AFTER - 30
        task, answer = self._done('Crossing', since=since, reason=landing.WAITING_MERGE)
        # Force a not-yet-escalated answer into the warm cache.
        stale = dict(answer)
        stale['age'] = 60.0
        stale['escalated'] = False
        landing._cache['default'] = {
            'at': time.time(),
            'deploy_on': 'land' in store.roles('default'),
            'by_id': {task: stale},
        }
        [shown] = landing.attach([{'id': task, 'status': 'done', 'kind': 'task'}], 'default')
        self.assertTrue(shown['landing']['escalated'])


class LandingRefreshCost(NeedsYouCase):
    """What a read pays for landing (T-9chy8): through WSL each git call takes
    about a quarter of a second, so a read must not ask git for every Done
    Task. A landed answer stays for the same work, an answer that is only old
    is refreshed in the background, and a read spends at most READ_BUDGET."""

    def setUp(self):
        super().setUp()
        landing.reset()
        self.addCleanup(landing.reset)
        self.addCleanup(self.settled)
        status.set_roles('default', {'review'})

    def settled(self, timeout: float = 10.0) -> None:
        """Wait for the background refresh, which writes to this test's Board."""
        end = time.time() + timeout
        while landing._refreshing and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(landing._refreshing)

    def done(self, title: str, commit: str) -> str:
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        task = tasks.create(title, project='shop', acceptance=['ok'], status='ready')['id']
        tasks.claim(task, actor=agent)
        tasks.checkpoint(task, 'worked', branch=f'task/{commit[:5]}-work', commit=commit, actor=agent)
        tasks.move(task, 'review', actor=agent)
        tasks.move(task, 'done')
        return task

    def expire(self) -> None:
        landing._cache['default']['at'] = 0.0

    def test_a_landed_answer_stays_while_its_work_and_target_are_unchanged(self):
        task = self.done('Shipped', 'a' * 40)
        landed = {**landing._answer(landed=True, since=time.time() - 50), 'target': '["/repo", "dev"]'}
        target = ['["/repo", "dev"]']
        with patch.object(landing, '_compute_one', return_value=landed) as compute, \
                patch.object(landing, '_target_now', side_effect=lambda state, workspace, memo: (target[0], True)):
            self.assertTrue(landing.refresh('default')[task]['landed'])
            self.expire()  # old in memory: served, and checked in the background
            self.assertTrue(landing.refresh('default')[task]['landed'])
            self.settled()
            landing.reset()  # a restart: only the Board's setting is left
            self.assertTrue(landing.refresh('default')[task]['landed'])
            self.settled()
            self.assertEqual(compute.call_count, 1)
            # The setting records what the answer was computed from, and where it landed.
            stored = landing._stored('default')[task]
            self.assertEqual((stored['inputs'], stored['target']), (landing._inputs(tasks.get(task)), target[0]))
            # The project's base changes (dev to main): the background asks again (T-9chy8 review).
            target[0] = '["/repo", "main"]'
            self.expire()
            landing.refresh('default')
            self.settled()
            self.assertEqual(compute.call_count, 2)
            landing.refresh('default', force=True)  # asked for: computed again
            self.assertEqual(compute.call_count, 3)

    def test_a_read_serves_an_old_answer_and_refreshes_it_in_the_background(self):
        task = self.done('Waiting', 'b' * 40)
        waiting = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 50)
        with patch.object(landing, '_compute_one', return_value=waiting):
            landing.refresh('default')
        self.expire()
        merged = landing._answer(landed=True, since=time.time() - 50)
        threads = []

        def compute(state, workspace, memo=None):
            threads.append(threading.current_thread().name)
            return merged

        with patch.object(landing, '_compute_one', side_effect=compute):
            served = landing.refresh('default')[task]
            self.assertFalse(served['landed'])  # the old answer, at once
            self.settled()
        self.assertEqual(threads, ['landing-default'])  # computed in the background only
        self.assertTrue(landing.refresh('default')[task]['landed'])

    def test_cached_only_after_restart_shows_the_local_answer_without_using_it_for_blockers(self):
        task = self.done('Waiting', 'b' * 40)
        state = tasks.get(task)
        waiting = landing._answer(landed=False, reason=landing.CONFLICTS, since=time.time() - 50)
        landing._write_setting(task, {**waiting, 'into_project': True, 'as_guard': True}, 'default',
                               inputs=landing._inputs(state))
        landing.reset()
        with landing.cached_only(), patch.object(landing, '_refresh_later'):
            served = landing.refresh('default')
        self.assertEqual(served[task]['reason'], landing.CONFLICTS)
        self.assertTrue(landing.waits(served[task]))
        self.assertEqual(landing.settled(served), {})

    def test_a_read_that_runs_out_of_time_leaves_the_rest_to_the_background(self):
        first, second = self.done('One', 'c' * 40), self.done('Two', 'd' * 40)
        landing.reset()
        waiting = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 50)

        def slow(state, workspace, memo=None):
            time.sleep(0.06)
            return waiting

        with patch.object(landing, 'READ_BUDGET', 0.05), patch.object(landing, '_compute_one', side_effect=slow):
            started = time.monotonic()
            served = landing.refresh('default')
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertTrue(served[first]['unknown'] and served[second]['unknown'])  # not yet known here
            self.settled()
        held = landing.refresh('default')
        self.assertEqual((held[first]['reason'], held[second]['reason']), (landing.WAITING_MERGE,) * 2)

    def test_an_unchanged_answer_is_not_written_again(self):
        task = self.done('Waiting', 'e' * 40)
        waiting = landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 50)
        with patch.object(landing, '_compute_one', return_value=waiting), \
                patch.object(landing, '_write_setting', wraps=landing._write_setting) as write:
            landing.refresh('default')
            landing.reset()
            landing.refresh('default')
        self.assertEqual([c.args[0] for c in write.call_args_list], [task])


class BlockersTakeLandingAnswers(unittest.TestCase):
    """A Blocker check takes a Done Task's landing answer about the project's
    own base instead of asking git (T-9chy8, ADR 0302), only where it is the
    same question: a Task on the project's base takes both answers, a Task
    on another Task's branch only the landed ones, and a Task on any other
    base asks git."""

    commits = {'T-a': 'a' * 40, 'T-b': 'b' * 40, 'T-c': 'c' * 40}
    settled = {'T-a': True, 'T-b': False}  # T-c: no answer here

    def check(self, recorded):
        state = {'id': 'T-dep', 'project': 'shop'}
        with patch.object(guards, 'recorded_base', return_value=recorded), \
                patch.object(guards, '_unlanded_by_git', side_effect=lambda s, w, m, asked: sorted(asked)) as by_git:
            missing = guards.unlanded_blockers(state, 'default', commits=dict(self.commits), settled=self.settled)
        asked = by_git.call_args.args[3] if by_git.called else {}
        return sorted(missing), sorted(asked)

    def test_a_task_on_the_project_base_takes_both_answers(self):
        self.assertEqual(self.check(None), (['T-b', 'T-c'], ['T-c']))

    def test_a_task_on_another_tasks_branch_takes_only_landed(self):
        # The branch may already hold a not-landed Blocker's work: git answers that.
        self.assertEqual(self.check('task/x1y2z-work'), (['T-b', 'T-c'], ['T-b', 'T-c']))

    def test_a_task_on_another_base_asks_git(self):
        self.assertEqual(self.check('release'), (['T-a', 'T-b', 'T-c'], ['T-a', 'T-b', 'T-c']))

    def test_settled_keeps_this_devices_answers_about_the_project_base(self):
        here = landing.actors._device() or tasks.device_name()
        by_id = {
            'T-a': {**landing._answer(landed=True, device=here), 'into_project': True, 'as_guard': True},
            'T-b': {**landing._answer(landed=False, reason=landing.NOT_PUSHED, device=here), 'into_project': True,
                    'as_guard': True},
            'T-c': {**landing._answer(landed=True, device='another'), 'into_project': True, 'as_guard': True},
            'T-d': {**landing._answer(landed=True, device=here), 'into_project': False, 'as_guard': True},
            'T-e': {**landing._answer(landed=False, reason=landing.UNKNOWN, device=here, unknown=True),
                    'into_project': True, 'as_guard': True},
            # Compared with another ref than the Blocker check reads, such as origin/dev while dev
            # tracks origin/integration (T-2s6s3, ADR 0303).
            'T-f': {**landing._answer(landed=True, device=here), 'into_project': True, 'as_guard': False},
            'T-g': {**landing._answer(landed=False, reason=landing.NOT_PUSHED, device=here), 'into_project': True},
        }
        self.assertEqual(landing.settled(by_id), {'T-a': True, 'T-b': False})


class LandingFollowsItsBase(NeedsYouCase):
    """The T-9chy8 review's repros, over real repositories: a landed answer and
    a landed Blocker stop counting once the project's base changes, and a
    repository with no upstream keeps its Blocker rows to what git says."""

    def setUp(self):
        super().setUp()
        landing.reset()
        guards._landing_cache.clear()
        guards._blockers_landed.clear()
        for clear in (landing.reset, guards._landing_cache.clear, guards._blockers_landed.clear):
            self.addCleanup(clear)
        self.addCleanup(self.settled)
        status.set_roles('default', {'review'})
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        _git(self.repo, 'init', '-q', '-b', 'dev')
        _git(self.repo, 'config', 'user.name', 'Alex Example')
        _git(self.repo, 'config', 'user.email', 'alex@example.test')
        self.base = _commit(self.repo, 'README.md', 'start\n', 'start')
        self.branch = 'dev'

    def settled(self, timeout: float = 10.0) -> None:
        end = time.time() + timeout
        while landing._refreshing and time.time() < end:
            time.sleep(0.01)

    def upstream(self) -> None:
        _git(self.root, 'init', '-q', '--bare', 'remote.git')
        _git(self.repo, 'remote', 'add', 'origin', str(self.root / 'remote.git'))
        _git(self.repo, 'push', '-q', '-u', 'origin', 'dev')
        _git(self.repo, 'branch', '-q', 'main', self.base)
        _git(self.repo, 'push', '-q', '-u', 'origin', 'main')

    def folder(self, project, workspace=None) -> dict:
        return {'ok': True, 'path': str(self.repo), 'project': 'shop', 'branch': self.branch,
                'commit': _git(self.repo, 'rev-parse', 'HEAD')}

    def landed_blocker(self, *, push: bool) -> tuple[str, str]:
        """A Done Blocker whose work is merged into dev, and an open Task waiting on it."""
        _git(self.repo, 'checkout', '-qb', 'task/blk01-work')
        work = _commit(self.repo, 'feature.py', 'feature\n', 'Work on the Blocker')
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'merge', '-q', '--no-ff', '-m', 'Merge the Blocker', 'task/blk01-work')
        if push:
            _git(self.repo, 'push', '-q', 'origin', 'dev')
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        blocker = tasks.create('The Blocker', project='shop', acceptance=['ok'], status='ready')['id']
        tasks.claim(blocker, actor=agent)
        tasks.checkpoint(blocker, 'worked', branch='task/blk01-work', commit=work, actor=agent)
        tasks.move(blocker, 'review', actor=agent)
        tasks.move(blocker, 'done')
        waiting = tasks.create('Waits on it', project='shop', acceptance=['ok'], status='ready', blockers=[blocker])['id']
        return blocker, waiting

    def blocker_rows(self) -> list[dict]:
        return [r for r in needs_you._task_rows('default') if r['kind'] == 'blocker']

    def naming(self, read, commit: str) -> tuple:
        """``read()``'s answer and the git commands on its thread that name ``commit``."""
        calls, real, reading = [], git.result, threading.current_thread()

        def counted(path, *args, **options):
            if threading.current_thread() is reading and any(commit in arg for arg in args):
                calls.append(args)
            return real(path, *args, **options)
        with patch.object(git, 'result', side_effect=counted):
            return read(), calls

    def test_a_landed_answer_and_a_landed_blocker_stop_counting_when_the_base_changes(self):
        self.upstream()
        blocker, waiting = self.landed_blocker(push=True)
        with patch.object(folders, 'resolve', side_effect=self.folder):
            self.assertTrue(landing.refresh('default')[blocker]['landed'])
            self.assertEqual(guards.unlanded_blockers(tasks.get(waiting), 'default'), [])
            self.assertEqual(self.blocker_rows(), [])
            # The project's folder moves to main, which never took the Blocker's work.
            self.branch = 'main'
            _git(self.repo, 'checkout', '-q', 'main')
            self.assertEqual(guards.unlanded_blockers(tasks.get(waiting), 'default'), [blocker])
            landing._cache['default']['at'] = 0.0
            landing.refresh('default')  # served as it stands, checked in the background
            self.settled()
            self.assertFalse(landing.refresh('default')[blocker]['landed'])
            self.assertEqual([r['task'] for r in self.blocker_rows()], [waiting])

    def test_a_repository_without_an_upstream_shows_no_false_blocker_row(self):
        blocker, _ = self.landed_blocker(push=False)
        with patch.object(folders, 'resolve', side_effect=self.folder):
            answer = landing.refresh('default')[blocker]
            self.assertEqual((answer['landed'], answer['reason']), (False, landing.NO_FOLDER))
            self.assertNotIn(blocker, landing.settled(landing.refresh('default')))
            self.assertEqual(self.blocker_rows(), [])  # git's own check: its work is in local dev

    def test_a_base_tracking_a_differently_named_upstream_shows_no_false_blocker_row(self):
        """Local dev tracks origin/integration, which holds the Blocker's work while
        origin/dev does not (basalt-review on T-9chy8, T-2s6s3): landing compares with
        origin/dev, the Blocker check with dev's upstream, so it takes no landing answer."""
        self.upstream()
        blocker, waiting = self.landed_blocker(push=False)
        _git(self.repo, 'push', '-q', 'origin', 'dev:integration')
        _git(self.repo, 'branch', '-q', '--set-upstream-to=origin/integration', 'dev')
        work = tasks.get(blocker)['last_checkpoint']['commit']
        integration = _git(self.repo, 'rev-parse', 'origin/integration')
        with patch.object(folders, 'resolve', side_effect=self.folder):
            # Cold, before anything asked git: one question names the Blocker's commit, the
            # Blocker check's at dev's upstream; landing's, at origin/dev, waits for the
            # background (landing-blocker-review on T-2s6s3, ADR 0303).
            rows, calls = self.naming(self.blocker_rows, work)
            self.assertEqual(rows, [])
            self.assertEqual(calls, [('merge-base', '--is-ancestor', work, integration)])
            self.settled()
            guards._blockers_landed.clear()
            self.assertEqual(guards.unlanded_blockers(tasks.get(waiting), 'default'), [])  # the guard alone agrees
            self.assertEqual(self.blocker_rows(), [])
            answer = landing.refresh('default')[blocker]
            self.assertFalse(answer['landed'])  # not in origin/dev, where Deploy would push it
            self.assertFalse(answer.get('as_guard'))
            self.assertNotIn(blocker, landing.settled(landing.refresh('default')))
            self.settled()
            landing.refresh('default', force=True)  # every answer computed in full
            self.assertEqual(self.blocker_rows(), [])
            # Tracking origin/dev again, the two agree: the Blocker check takes landing's answer.
            _git(self.repo, 'branch', '-q', '--set-upstream-to=origin/dev', 'dev')
            answer = landing.refresh('default', force=True)[blocker]
            self.assertTrue(answer['as_guard'])
            self.assertEqual(landing.settled(landing.refresh('default')), {blocker: False})
            self.assertEqual([r['task'] for r in self.blocker_rows()], [waiting])

    def test_a_kept_landed_answer_stops_counting_once_its_base_tracks_another_upstream(self):
        self.upstream()
        blocker, waiting = self.landed_blocker(push=True)
        with patch.object(folders, 'resolve', side_effect=self.folder):
            self.assertEqual(landing.settled(landing.refresh('default')), {blocker: True})
            stored = landing._stored('default')[blocker]
            self.assertTrue(stored['as_guard'])
            # dev now integrates through origin/integration, which never took the Blocker's work.
            _git(self.repo, 'push', '-q', 'origin', f'{self.base}:refs/heads/integration')
            _git(self.repo, 'branch', '-q', '--set-upstream-to=origin/integration', 'dev')
            landing._cache['default']['at'] = 0.0
            landing.refresh('default')  # served as it stands, checked in the background
            self.settled()
            answer = landing.refresh('default')[blocker]
            self.assertTrue(answer['landed'])  # still in origin/dev: the kept answer stands
            self.assertFalse(answer['as_guard'])
            self.assertFalse(landing._stored('default')[blocker].get('as_guard'))
            self.assertEqual(landing.settled(landing.refresh('default')), {})
            self.assertEqual([r['task'] for r in self.blocker_rows()], [waiting])


class OneQuestionAboutTheWork(unittest.TestCase):
    """A read asks git one question about a Task's work, whether it is in the
    base, and leaves answers that need another to the background (T-2s6s3, ADR
    0303); the shared probe also says whether the commit is here."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for clear in (guards._ancestry.clear, guards._landing_cache.clear, landing._conflicting.clear):
            clear()
            self.addCleanup(clear)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        _git(self.repo, 'init', '-q', '-b', 'dev')
        _git(self.repo, 'config', 'user.name', 'Alex Example')
        _git(self.repo, 'config', 'user.email', 'alex@example.test')
        self.base = _commit(self.repo, 'README.md', 'start\n', 'start')

    def test_the_ancestry_probe_says_whether_the_commit_is_here(self):
        path = str(self.repo)
        _git(self.repo, 'checkout', '-qb', 'work')
        work = _commit(self.repo, 'feature.py', 'feature\n', 'Work')
        self.assertIs(guards.in_history(path, self.base, work), True)
        self.assertIs(guards.in_history(path, work, self.base), False)
        self.assertIsNone(guards.in_history(path, 'f' * 40, self.base))
        self.assertNotIn((path, 'f' * 40, self.base), guards._ancestry)  # asked again next time
        self.assertEqual(guards.work_commit(path, work, None, tip=self.base), work)
        self.assertEqual(guards.work_commit(path, 'f' * 40, 'work', tip=self.base), work)  # the branch's tip

    def test_a_second_question_about_the_work_is_deferred_on_a_read(self):
        path = str(self.repo)
        _git(self.repo, 'checkout', '-qb', 'work')
        work = _commit(self.repo, 'README.md', 'from work\n', 'Work')
        with self.assertRaises(guards.Deferred):
            landing._conflicts(path, self.base, work, once=True)
        self.assertFalse(landing._conflicts(path, self.base, work))  # computed in the background
        self.assertFalse(landing._conflicts(path, self.base, work, once=True))  # then kept
