"""Dispatcher concurrency, session deadline and renamed-Task lookup (T-ytc4j)."""

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from imprint import tasks
from imprint.dispatch import guards, store
from imprint.tasks.actors import SYSTEM, _actor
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


class DeadlineRenewTests(unittest.TestCase):
    def test_renew_past_dispatch_deadline_renews_nothing(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEADLINE': str(time.time() - 1)}):
            self.assertEqual(tasks.renew('conversation:past-deadline'), 0)


if __name__ == '__main__':
    unittest.main()
