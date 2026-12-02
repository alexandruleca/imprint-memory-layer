"""Two first connections to each SQLite store's absent database both open.

``PRAGMA journal_mode=WAL`` on a rollback-mode file returns SQLITE_BUSY at once
while another connection holds the write lock (no busy handler), so each store
uses ``enable_wal`` and must survive the race a dashboard and an MCP server (or
two threads) hit on a cold data dir.
"""

from __future__ import annotations

import gc
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, chat_store, config, imprint_graph, queue, taxonomy
from imprint.tasks import store as tasks_store


# A process's threads share one pooled connection (_pool_lock), so each racer
# opens its own the way a second process would.
def _open_taxonomy():
    with closing(taxonomy._open('default')):
        pass


def _open_chat():
    with closing(chat_store._open('default')):
        pass


def _open_queue():
    with queue._connect():
        pass


def _open_graph():
    imprint_graph._get_conn('default')


def _open_agent_activity():
    # Callers take connection(); its lock serialises one process, while
    # enable_wal covers a second process opening the same absent file.
    with agent_activity.connection():
        pass


def _open_tasks():
    with closing(tasks_store._open(config.get_data_dir() / 'tasks.sqlite3')):
        pass


def _db_path(name: str) -> Path:
    data = config.get_data_dir()
    return {
        'taxonomy': config.graph_db_path('default'),
        'chat_store': chat_store._db_path('default'),
        'queue': queue._db_path(),
        'imprint_graph': config.graph_db_path('default'),
        'agent_activity': agent_activity._db_path(),
        'tasks': data / 'tasks.sqlite3',
    }[name]


def _cleanup_pools():
    taxonomy._close_all()
    taxonomy._conns.clear()
    chat_store._close_all()
    chat_store._conns.clear()
    imprint_graph._close_all()
    imprint_graph._conns.clear()
    agent_activity.close()
    # imprint_graph._get_conn, raced here without the _lock its callers hold, can
    # leave a connection the pool never held; sqlite3.Connection sits in a
    # reference cycle, so only the collector closes it. Without this, Windows
    # TemporaryDirectory cleanup raises WinError 32 on the .sqlite3 file.
    gc.collect()


STORES = (
    ('taxonomy', _open_taxonomy),
    ('chat_store', _open_chat),
    ('queue', _open_queue),
    ('imprint_graph', _open_graph),
    ('agent_activity', _open_agent_activity),
    ('tasks', _open_tasks),
)


class ConcurrentFirstConnectionTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.addCleanup(_cleanup_pools)

    def test_two_first_connections_to_an_absent_store_both_open(self):
        """Each store's first open may race another process creating the file;
        neither connection raises. Each round races once on a fresh data dir."""
        for name, open_one in STORES:
            with self.subTest(store=name):
                errors: list[BaseException] = []

                def first_connection(start: threading.Barrier) -> None:
                    try:
                        start.wait()
                        open_one()
                    except BaseException as error:
                        errors.append(error)

                for attempt in range(40):
                    data = Path(self.root.name) / f'{name}-{attempt}'
                    with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data), 'IMPRINT_WORKSPACE': ''}):
                        _cleanup_pools()
                        start = threading.Barrier(2, timeout=10)
                        threads = [threading.Thread(target=first_connection, args=(start,)) for _ in range(2)]
                        for thread in threads:
                            thread.start()
                        for thread in threads:
                            thread.join(30)
                            self.assertFalse(thread.is_alive())
                        self.assertEqual(errors, [], f'{name} round {attempt}')
                        _cleanup_pools()

    def test_a_first_connection_waits_while_another_creates_the_store(self):
        """Switching a new file to WAL needs its write lock; enable_wal waits
        instead of failing at once the way the bare pragma does."""
        for name, open_one in STORES:
            with self.subTest(store=name):
                data = Path(self.root.name) / f'wait-{name}'
                with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data), 'IMPRINT_WORKSPACE': ''}):
                    _cleanup_pools()
                    path = _db_path(name)
                    for sibling in (path.name, f'{path.name}-wal', f'{path.name}-shm'):
                        (path.parent / sibling).unlink(missing_ok=True)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    other = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
                    self.addCleanup(other.close)
                    other.execute('BEGIN IMMEDIATE')
                    release = threading.Timer(0.3, other.execute, ('COMMIT',))
                    self.addCleanup(release.cancel)
                    release.start()
                    open_one()
                    _cleanup_pools()


if __name__ == '__main__':
    unittest.main()
