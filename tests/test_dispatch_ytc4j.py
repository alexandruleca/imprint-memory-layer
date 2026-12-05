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

    def test_stop_past_deadline_stops_an_overdue_alive_run_without_a_watcher(self):
        """Expiry is callable on its own; the dashboard tick is not required."""
        run = store.add({'id': 'overdue-run', 'workspace': 'default', 'task': self.task,
                         'title': 'late', 'project': 'shop', 'client': 'claude-code', 'role': 'work',
                         'pid': os.getpid(), 'pid_started': 'test', 'started_at': time.time() - 10_000})
        with patch.object(dispatched, 'alive', return_value=True), \
             patch.object(dispatched, 'request_stop', return_value=run) as stop, \
             patch.object(guards, 'limit', side_effect=lambda key: 1 if key == 'dispatch.session_minutes' else 0):
            stopped = dispatched.stop_past_deadline()
        self.assertEqual(stopped, ['overdue-run'])
        stop.assert_called_once_with('overdue-run', reason='reached its session time limit')


if __name__ == '__main__':
    unittest.main()
