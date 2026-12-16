"""How a page reads the Board: in one fetch, once a request, beside busy threads."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, config, config_schema, page_reading as reading, processes, shared_reads, sqlite_rows
from imprint import tasks, thread_switching
from imprint.dispatch import status, store as dispatch_store
from imprint.page_reading import page_reading
from imprint.tasks import store, view

from test_dispatch_api import DispatchApiCase

DAY = 86400


class BoardCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        environment = patch.dict(os.environ, {'IMPRINT_DATA_DIR': temporary.name})
        environment.start()
        self.addCleanup(environment.stop)

    def board(self):
        return sqlite3.connect(config.tasks_db_path('default'))


class BusyThreadTests(BoardCase):
    def test_a_large_board_is_read_quickly_beside_a_thread_that_never_waits(self):
        """Fetched row by row, each row is a wait for Python's lock: 5 ms here, up to 95 ms on Windows."""
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        held = tasks.create('Held', project='shop', acceptance=['done'], status='ready')['id']
        tasks.claim(held, actor=agent)
        with self.board() as conn:
            [state] = conn.execute('SELECT state FROM tasks').fetchone()
            [uid] = conn.execute('SELECT uid FROM tasks').fetchone()
            conn.executemany('INSERT INTO tasks (uid, id, state) VALUES (?, ?, ?)', [
                (f'{n:032x}', f'T-{n:05d}', state.replace(uid, f'{n:032x}').replace(held, f'T-{n:05d}'))
                for n in range(900)])
            conn.executemany("INSERT INTO leases (claim, renewed_at, pid, device) VALUES (?, 1, 0, 'elsewhere')",
                             [(f'old-{n}',) for n in range(3000)])
        conn.close()
        stop = threading.Event()

        def busy():
            count = 0
            while not stop.is_set():
                count += 1
        thread = threading.Thread(target=busy, daemon=True)
        thread.start()
        try:
            started = time.perf_counter()
            with page_reading(), store._reading(None) as conn:
                read = view._view(conn)
            took = time.perf_counter() - started
        finally:
            stop.set()
            thread.join()
        self.assertEqual(len(read.by_uid), 901)
        self.assertLess(took, 1.0)

    def test_only_the_leases_of_claims_tasks_hold_are_read(self):
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        first, second = (tasks.create(title, project='shop', acceptance=['done'], status='ready')['id']
                         for title in ('First', 'Second'))
        tasks.claim(first, actor=agent)
        tasks.release(first, actor=agent)
        tasks.claim(second, actor=agent)
        with self.board() as conn:
            conn.execute("INSERT INTO leases (claim, renewed_at, pid, device) VALUES ('old', 1, 0, 'elsewhere')")
        conn.close()
        with store._reading(None) as conn:
            read = view._view(conn)
        holder = next(s['holder'] for s in read.by_uid.values() if s['id'] == second)
        self.assertEqual(list(read.leases), [holder['claim']])
        self.assertTrue(tasks.get(second)['holder'])


class FetchTests(unittest.TestCase):
    def test_rows_come_back_as_sqlite_holds_them_in_the_order_asked_for(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.execute('CREATE TABLE t (name TEXT, at REAL, n INTEGER, data TEXT)')
        rows = [('b', 1797408004.9636586, 2, '{"to": ["user"]}'), ('a "quoted" \n é 鍛', None, 2**60, None), ('c', 3.0, None, '')]
        conn.executemany('INSERT INTO t VALUES (?, ?, ?, ?)', rows)
        names = ('name', 'at', 'n', 'data')
        self.assertEqual(sqlite_rows.fetch(conn, 'SELECT * FROM t ORDER BY name DESC'),
                         [dict(zip(names, row)) for row in sorted(rows, reverse=True)])
        self.assertEqual(sqlite_rows.fetch(conn, 'SELECT name, n + 1 AS more FROM t WHERE at > ? AND n = ?', (10, 2)),
                         [{'name': 'b', 'more': 3}])
        self.assertEqual(sqlite_rows.fetch(conn, "SELECT name FROM t WHERE name = 'none'"), [])


class RunningSessionTests(BoardCase):
    def setUp(self):
        super().setUp()
        agent_activity.close()
        self.addCleanup(agent_activity.close)

    def add(self, name, pid, *, ended_at=None, last_seen=None):
        with agent_activity.connection() as conn:
            conn.execute('INSERT INTO agent_sessions (id, pid, client, started_at, last_seen, ended_at) VALUES (?, ?, ?, ?, ?, ?)',
                         (name, pid, 'codex', 1.0, last_seen or time.time(), ended_at))
            conn.commit()

    def ended_at(self, name):
        with agent_activity.connection() as conn:
            return conn.execute('SELECT ended_at FROM agent_sessions WHERE id = ?', (name,)).fetchone()[0]

    def test_a_session_whose_process_is_gone_is_looked_at_once(self):
        gone = subprocess.Popen([sys.executable, '-c', ''])
        gone.wait()
        now = time.time()
        self.add('here', os.getpid())
        self.add('gone', gone.pid, last_seen=now - 5)
        self.add('long-gone', gone.pid, last_seen=now - 90 * DAY)
        self.assertEqual([s['id'] for s in agent_activity.connected_sessions()], ['here'])
        self.assertEqual((self.ended_at('here'), self.ended_at('gone')), (None, now - 5))
        asked = []
        with patch.object(agent_activity, 'alive', side_effect=lambda pids: asked.extend(pids) or {os.getpid()}):
            today = agent_activity.connected_sessions(seen_since=now - DAY)
        self.assertEqual([(s['id'], s['connected']) for s in today], [('here', True), ('gone', False)])
        self.assertEqual(asked, [os.getpid()])
        self.assertEqual(agent_activity.client_totals()[0]['connected'], 1)
        page = agent_activity.page_sessions()
        self.assertEqual(([s['id'] for s in page['running']], [s['id'] for s in page['sessions']]), (['here'], ['gone', 'long-gone']))

    def test_a_session_that_calls_again_is_running_again(self):
        agent_activity.start_session(None, 'default')
        self.addCleanup(agent_activity.end_session)
        mine = agent_activity.current()['session']
        with agent_activity.connection() as conn:
            conn.execute('UPDATE agent_sessions SET ended_at = last_seen')
            conn.commit()
        agent_activity.record_call('search', time.time(), 1.0, ok=True)
        self.assertEqual([s['id'] for s in agent_activity.connected_sessions()], [mine])

    def test_many_processes_are_told_apart(self):
        gone = subprocess.Popen([sys.executable, '-c', ''])
        gone.wait()
        self.assertEqual(processes.alive([os.getpid(), gone.pid, 0, None, -1]), {os.getpid()})


class OneReadingTests(BoardCase):
    def test_tasks_read_together_come_from_one_read_of_the_board(self):
        ids = [tasks.create(f'Task {n}', project='shop')['id'] for n in range(4)]
        with patch.object(view, '_states', wraps=view._states) as reads:
            with page_reading():
                listed = {s['id']: s for s in tasks.listing()}
                self.assertEqual([tasks.get(i) for i in ids], [listed[i] for i in ids])
            self.assertEqual(reads.call_count, 1)
            tasks.get(ids[0])
            self.assertEqual(reads.call_count, 2)  # outside, each read is its own

    def test_a_change_made_inside_is_seen_by_what_is_read_next(self):
        task = tasks.create('Before', project='shop')['id']
        with page_reading():
            self.assertEqual(tasks.get(task)['title'], 'Before')
            tasks.edit(task, title='After')
            self.assertEqual(tasks.get(task)['title'], 'After')
            added = tasks.create('Added', project='shop')['id']
            self.assertIn(added, [s['id'] for s in tasks.listing()])

    def test_a_tasks_history_is_read_once_and_again_after_a_change(self):
        task = tasks.create('Here', project='shop')['id']
        with patch.object(view, '_events', wraps=view._events) as reads, page_reading():
            self.assertEqual(tasks.history(task), tasks.history(task))
            self.assertEqual(reads.call_count, 1)
            tasks.edit(task, title='There')
            self.assertEqual(len(tasks.history(task)), 2)

    def test_a_task_lists_the_tasks_it_blocks(self):
        blocker = tasks.create('First', project='shop')['id']
        later = [tasks.create(f'Later {n}', project='shop', blockers=[blocker])['id'] for n in range(2)]
        self.assertEqual(tasks.get(blocker)['blocking'], sorted(later))
        self.assertEqual(tasks.get(later[0])['blocking'], [])

    def test_a_task_not_on_the_board_is_still_said_to_be_missing(self):
        task = tasks.create('Here', project='shop')['id']
        with page_reading():
            tasks.get(task)
            with self.assertRaisesRegex(LookupError, 'No task T-zzzzz'):
                tasks.get('T-zzzzz')

    def test_another_thread_reads_the_board_itself(self):
        task = tasks.create('Before', project='shop')['id']
        with page_reading():
            tasks.get(task)

            def change():
                tasks.edit(task, title='After')
                seen.append(tasks.get(task)['title'])
            seen = []
            thread = threading.Thread(target=change)
            thread.start()
            thread.join()
            self.assertEqual((seen, tasks.get(task)['title']), (['After'], 'Before'))
        self.assertEqual(tasks.get(task)['title'], 'After')

    def test_settings_and_workspaces_are_read_once_and_again_after_a_change(self):
        # This test acts as the person. BoardCase restores the environment after it.
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        os.environ.pop('IMPRINT_WORKSPACE', None)
        with patch.object(config_schema, '_load_config', wraps=config_schema._load_config) as settings, \
                patch.object(config, '_read_workspace_config', wraps=config._read_workspace_config) as workspaces:
            with page_reading():
                before = config_schema.resolve('tasks.stale_minutes')[0]
                self.assertEqual(config_schema.resolve('tasks.stale_minutes')[0], before)
                self.assertEqual(config.get_known_workspaces(), config.get_known_workspaces())
                self.assertEqual((settings.call_count, workspaces.call_count), (1, 1))
                config_schema.set_value('tasks.stale_minutes', str(before + 5))
                self.assertEqual(config_schema.resolve('tasks.stale_minutes')[0], before + 5)
                config.register_workspace('forge')
                self.assertIn('forge', config.get_known_workspaces())
            read = settings.call_count
            config_schema.resolve('tasks.stale_minutes')
            config_schema.resolve('tasks.stale_minutes')
            self.assertEqual(settings.call_count, read + 2)  # outside, each read is its own

    def test_a_store_keeps_one_connection_while_a_page_reads_and_closes_it_after(self):
        dispatch_store.recent()  # makes the store
        with patch.object(dispatch_store, '_open', wraps=dispatch_store._open) as opened:
            with page_reading():
                dispatch_store.recent()
                dispatch_store.unfinished()
                conn = dispatch_store._connect()
                conn.close()
                self.assertEqual(opened.call_count, 1)
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                conn.execute('SELECT 1')
            dispatch_store.recent()
            self.assertEqual(opened.call_count, 2)

    def test_a_kept_connection_ends_the_transaction_its_last_user_left_open(self):
        task = tasks.create('Here', project='shop')['id']
        with page_reading():
            with store._reading(None) as outer:
                self.assertEqual(view.project_of(task), 'shop')  # begins a transaction of its own
                self.assertTrue(outer.in_transaction)  # one is still reading
            self.assertFalse(outer.in_transaction)
            self.assertEqual(view.project_of(task), 'shop')

    def test_a_thread_given_the_pages_context_reads_for_itself(self):
        import contextvars
        dispatch_store.recent()
        with page_reading():
            mine = dispatch_store._connect()
            theirs = []
            thread = threading.Thread(target=contextvars.copy_context().run,
                                      args=(lambda: theirs.extend([reading.current(), dispatch_store.recent()]),))
            thread.start()
            thread.join()
            self.assertEqual(theirs, [None, []])
            mine.close()

    def test_a_store_replaced_by_an_empty_file_gets_its_tables_again(self):
        tasks.create('Old', project='shop')
        path = config.tasks_db_path('default')
        for name in (path, Path(f'{path}-wal'), Path(f'{path}-shm')):
            name.unlink(missing_ok=True)
        path.touch()
        self.assertEqual(tasks.listing(), [])
        self.assertEqual(len([tasks.create('New', project='shop')]), 1)


class PageTests(DispatchApiCase):
    """A request reads the whole Board at most twice, however many Blockers it looks up."""

    def setUp(self):
        super().setUp()
        for patcher in (patch('imprint.agents_live.answer_report', return_value={'agents': []}),
                        patch('imprint.dispatch.symptoms._check_soon')):  # the strip's background CI check
            patcher.start()
            self.addCleanup(patcher.stop)
        blockers = [tasks.create(f'Blocker {n}', project='shop', acceptance=['done'], status='ready')['id']
                    for n in range(6)]
        for blocker in blockers:
            tasks.move(blocker, 'done')
        tasks.link(self.task, add_blockers=blockers)
        long_ago = time.time() - 60 * DAY
        with sqlite3.connect(config.tasks_db_path('default')) as conn:  # archived: the listing leaves them out
            conn.execute("UPDATE tasks SET state = json_set(state, '$.ended_at', ?) "
                         "WHERE json_extract(state, '$.status') = 'done'", (long_ago,))
        conn.close()
        self.assertFalse(set(blockers) & {s['id'] for s in tasks.listing()})

    def reads(self, ask):
        with patch.object(view, '_states', wraps=view._states) as reads:
            ask()
        return reads.call_count

    def test_needs_you_reads_the_board_at_most_twice(self):
        self.assertLessEqual(self.reads(lambda: self.api.get('/api/tasks/needs-you').raise_for_status()), 2)

    def test_the_dispatcher_strip_reads_the_board_at_most_twice(self):
        status.set_roles('default', set(dispatch_store.SWITCH_ROLES) - {'land'})
        self.assertLessEqual(self.reads(lambda: self.api.get('/api/tasks/dispatch').raise_for_status()), 2)

    def test_a_write_through_the_api_keeps_a_later_request_from_joining_an_earlier_one(self):
        runs, started, go = [], threading.Event(), threading.Event()

        def compute():
            runs.append(1)
            started.set()
            go.wait(5)
            return len(runs)
        earlier = threading.Thread(target=shared_reads.shared, args=('page', compute))
        earlier.start()
        self.assertTrue(started.wait(5))
        try:
            self.api.post('/api/tasks', json={'title': 'Added meanwhile', 'project': 'shop'}).raise_for_status()
            go.set()  # a request that joins the earlier report waits for it, so let both end
            shared_reads.shared('page', compute)
        finally:
            go.set()
            earlier.join(5)
        self.assertEqual(len(runs), 2)


class SharedReadTests(BoardCase):
    def ask(self, compute, count, *, between=None):
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(shared_reads.shared('page', compute)))
                   for _ in range(count)]
        for thread in threads:
            thread.start()
            time.sleep(0.02)
            if between:
                between()
        return threads, answers

    def test_requests_for_a_report_being_computed_wait_for_it(self):
        runs, go = [], threading.Event()

        def compute():
            runs.append(1)
            go.wait(5)
            return {'run': len(runs)}
        threads, answers = self.ask(compute, 4)
        go.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual((len(runs), answers), (1, [{'run': 1}] * 4))
        self.assertEqual(shared_reads.shared('page', compute), {'run': 2})  # none is running: computed afresh

    def test_a_request_after_a_write_is_computed_afresh(self):
        runs, go = [], threading.Event()

        def compute():
            runs.append(1)
            go.wait(5)
        threads, _ = self.ask(compute, 2, between=shared_reads.changed)
        go.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(len(runs), 2)

    def test_every_waiting_request_gets_the_failure_and_the_next_one_tries_again(self):
        go, failures = threading.Event(), []

        def fail():
            go.wait(5)
            raise ValueError('no such workspace')

        def ask():
            try:
                shared_reads.shared('page', fail)
            except ValueError as error:
                failures.append(str(error))
        threads = [threading.Thread(target=ask) for _ in range(3)]
        for thread in threads:
            thread.start()
        time.sleep(0.05)
        go.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(failures, ['no such workspace'] * 3)
        self.assertEqual(shared_reads.shared('page', lambda: 'well'), 'well')


class ThreadSwitchingTests(unittest.TestCase):
    def test_windows_switches_every_millisecond_and_other_systems_are_left_alone(self):
        before = sys.getswitchinterval()
        self.addCleanup(sys.setswitchinterval, before)
        done = thread_switching.answer_sooner()
        self.assertEqual(done, sys.platform == 'win32')
        self.assertAlmostEqual(sys.getswitchinterval(), 0.001 if done else before)


if __name__ == '__main__':
    unittest.main()
