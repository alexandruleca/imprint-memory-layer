"""Dispatcher concurrency, session deadline and renamed-Task lookup (T-ytc4j)."""

import os
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from imprint import tasks
from imprint.dispatch import guards, store, dispatched
from imprint.tasks.actors import SYSTEM, _actor
from imprint.tasks.merge import _rename_collisions
from imprint.tasks.store import _append, _project, _uid, _writing

from test_dispatch_loop import LoopCase


class FormerIdTests(LoopCase):
    def test_uid_resolves_a_former_id_after_rename(self):
        made = tasks.create('Keep looking', project='shop', status='ready', acceptance=['ok'])
        old = made['id']
        with _writing('default') as conn:
            uid = _uid(conn, old)
            _append(conn, uid, 'renamed', {'id': 'T-renamed1', 'was': old}, _actor(SYSTEM))
            _project(conn, uid)
            self.assertEqual(_uid(conn, old), uid)
            self.assertEqual(_uid(conn, 'T-renamed1'), uid)
        self.assertEqual(tasks.get(old)['id'], 'T-renamed1')
        self.assertEqual(tasks.get('T-renamed1')['former_ids'], [old])

    def test_a_real_sync_collision_keeps_the_run_on_its_task_uid(self):
        """Older Task keeps the public id; the run's Task is renamed. Looking
        up only the public id would find the competing Task (ADR 0218)."""
        import json
        ours = tasks.create('Ours', project='shop', status='ready', acceptance=['ok'])
        peer = tasks.create('Peer', project='shop', status='ready', acceptance=['ok'])
        old_id = ours['id']
        with _writing('default') as conn:
            our_uid = _uid(conn, ours['id'])
            peer_uid = _uid(conn, peer['id'])
            for uid, title, hlc in ((peer_uid, 'Peer', '0000000000001.0000'),
                                    (our_uid, 'Ours', '0000000000002.0000')):
                body = json.loads(conn.execute('SELECT state FROM tasks WHERE uid = ?', (uid,)).fetchone()['state'])
                body.update(id=old_id, title=title, created_hlc=hlc)
                conn.execute('UPDATE tasks SET id = ?, state = ? WHERE uid = ?',
                             (old_id, json.dumps(body), uid))
            _rename_collisions(conn)
            self.assertEqual(_uid(conn, old_id), peer_uid)  # older kept the id
            renamed = json.loads(conn.execute('SELECT state FROM tasks WHERE uid = ?',
                                              (our_uid,)).fetchone()['state'])['id']
            self.assertNotEqual(renamed, old_id)
            self.assertEqual(json.loads(conn.execute('SELECT state FROM tasks WHERE uid = ?',
                                                     (our_uid,)).fetchone()['state'])['former_ids'], [old_id])
        run = store.add({'id': 'run-collision', 'workspace': 'default', 'task': old_id,
                         'task_uid': our_uid, 'title': 'Ours', 'project': 'shop',
                         'client': 'claude-code', 'role': 'work', 'started_at': time.time()})
        state = dispatched._state_for_run(dict(run))
        self.assertIsNotNone(state)
        self.assertEqual(state['id'], renamed)
        self.assertEqual(store.get('run-collision')['task'], renamed)
        # Without task_uid, the public id alone would resolve to the peer.
        self.assertEqual(tasks.get(old_id)['title'], 'Peer')


class ConcurrencySlotTests(LoopCase):
    def test_two_adds_under_concurrency_one_cannot_both_succeed(self):
        config_limit = max(0, guards.limit('dispatch.concurrency'))
        self.assertEqual(config_limit, 1)
        first = {'id': 'slot-a', 'workspace': 'default', 'task': self.task, 'title': 'a',
                 'project': 'shop', 'client': 'claude-code', 'role': 'work', 'started_at': time.time()}
        second = {**first, 'id': 'slot-b', 'task': 'T-other01'}
        barrier = []

        def try_add(run):
            try:
                store.add(run, concurrency=1)
                barrier.append('ok')
                return 'ok'
            except PermissionError:
                barrier.append('refused')
                return 'refused'

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(try_add, (first, second)))
        self.assertEqual(sorted(results), ['ok', 'refused'])
        self.assertEqual(len([r for r in store.unfinished() if r['id'] in ('slot-a', 'slot-b')]), 1)


class DeadlineRenewTests(LoopCase):
    def test_renew_past_dispatch_deadline_skips_a_held_claim(self):
        """A real claim under IMPRINT_DISPATCH_DEADLINE must not renew."""
        agent = tasks.agent(f'dispatch:{uuid.uuid4().hex[:12]}', client='claude-code')
        claimed = tasks.claim(self.task, actor=agent)
        self.assertTrue(claimed['token'])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEADLINE': str(time.time() - 1)}):
            self.assertEqual(tasks.renew(agent['session']), 0)
        state = tasks.get(self.task)
        self.assertEqual(state['holder']['session'], agent['session'])

    def test_mcp_renew_past_deadline_stops_the_run_without_a_dashboard(self):
        """The holder's MCP renew path ends the run; the dashboard tick is not required."""
        from imprint import tasks_tool
        run = store.add({'id': 'overdue-run', 'workspace': 'default', 'task': self.task,
                         'title': 'late', 'project': 'shop', 'client': 'claude-code', 'role': 'work',
                         'pid': os.getpid(), 'pid_started': 'test', 'started_at': time.time() - 10_000})
        agent = tasks.agent(f'dispatch:overdue-run', client='claude-code')
        tasks.claim(self.task, actor=agent)
        with patch.object(tasks_tool, 'session', return_value=agent['session']), \
             patch.object(dispatched, 'request_stop', return_value=run) as stop, \
             patch.dict(os.environ, {
                 'IMPRINT_DISPATCH_DEADLINE': str(time.time() - 1),
                 'IMPRINT_DISPATCH_RUN': 'overdue-run',
             }):
            self.assertEqual(tasks_tool.renew_now(), 0)
        stop.assert_called_once_with('overdue-run', reason='reached its session time limit')

    def test_cleanup_uses_the_recorded_worktree_after_a_task_rename(self):
        """After run.task is updated to a renamed id, cleanup still removes the old path."""
        from imprint.dispatch import loop
        recorded = '/tmp/imprint-ytc4j-old-worktree'
        store.add({'id': 'rename-clean', 'workspace': 'default', 'task': 'T-oldid01',
                   'title': 'gone', 'project': 'shop', 'client': 'claude-code', 'role': 'work',
                   'worktree': recorded, 'distro': None,
                   'started_at': time.time() - 100, 'ended_at': time.time() - 1,
                   'outcome': 'ok', 'detail': 'done'})
        store.update('rename-clean', task='T-newid01')  # as _state_for_run would after a rename
        with patch.object(dispatched, '_state_for_run', return_value={'id': 'T-newid01', 'status': 'done'}), \
             patch('imprint.dispatch.loop.folders.resolve', return_value={'ok': True, 'path': '/tmp/p', 'project': 'shop'}), \
             patch('imprint.dispatch.loop.worktrees.remove_recorded', return_value=True) as remove_rec, \
             patch('imprint.dispatch.loop.worktrees.remove') as remove_by_id:
            self.assertEqual(loop.cleanup(), 1)
        remove_rec.assert_called_once_with(recorded, None)
        remove_by_id.assert_not_called()
        self.assertTrue(store.get('rename-clean')['cleaned'])

    def test_cleanup_retries_when_recorded_worktree_removal_fails(self):
        """A busy worktree (remove_recorded False, path still there) is not marked cleaned."""
        from imprint.dispatch import loop
        recorded = '/tmp/imprint-ytc4j-busy-worktree'
        store.add({'id': 'busy-clean', 'workspace': 'default', 'task': self.task,
                   'title': 'busy', 'project': 'shop', 'client': 'claude-code', 'role': 'work',
                   'worktree': recorded, 'distro': None,
                   'started_at': time.time() - 100, 'ended_at': time.time() - 1,
                   'outcome': 'ok', 'detail': 'done'})
        with patch.object(dispatched, '_state_for_run', return_value={'id': self.task, 'status': 'done'}), \
             patch('imprint.dispatch.loop.folders.resolve', return_value={'ok': True, 'path': '/tmp/p', 'project': 'shop'}), \
             patch('imprint.dispatch.loop.worktrees.remove_recorded', return_value=False), \
             patch('imprint.dispatch.loop.os.path.exists', return_value=True):
            self.assertEqual(loop.cleanup(), 0)
        self.assertIsNone(store.get('busy-clean')['cleaned'])


if __name__ == '__main__':
    unittest.main()
