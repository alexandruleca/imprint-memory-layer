"""Threads racing a process's first call for a workspace share one connection.

taxonomy and chat_store keep one sqlite3 connection per workspace.
A connection the pool does not keep is not closed until the cycle collector
runs, and holds the database files open until then: Windows cannot delete
them, and Python 3.13+ reports ``ResourceWarning: unclosed database``.
"""

from __future__ import annotations

import gc
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from imprint import chat_store, taxonomy

POOLS = (('taxonomy', taxonomy), ('chat_store', chat_store))
THREADS = 8


class FirstCallRaceTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_threads_racing_the_first_call_open_one_connection(self):
        real_connect = sqlite3.connect
        for name, module in POOLS:
            with self.subTest(store=name):
                opened = 0
                count_lock = threading.Lock()

                def slow_connect(*args, **kwargs):
                    # Count without keeping a reference, so a connection the
                    # pool drops becomes garbage the collector finalizes below.
                    nonlocal opened
                    conn = real_connect(*args, **kwargs)
                    with count_lock:
                        opened += 1
                    time.sleep(0.05)  # every thread reaches the pool check before any insert
                    return conn

                start = threading.Barrier(THREADS, timeout=10)
                got: list[sqlite3.Connection] = []
                errors: list[BaseException] = []

                def first_call() -> None:
                    try:
                        start.wait()
                        got.append(module._get_conn('default'))
                    except BaseException as error:
                        errors.append(error)

                env = {'IMPRINT_DATA_DIR': str(self.root / name), 'IMPRINT_WORKSPACE': ''}
                with patch.dict(os.environ, env), patch.dict(module._conns, clear=True), \
                        warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter('always', ResourceWarning)
                    try:
                        with patch.object(sqlite3, 'connect', slow_connect):
                            threads = [threading.Thread(target=first_call) for _ in range(THREADS)]
                            for thread in threads:
                                thread.start()
                            for thread in threads:
                                thread.join(30)
                                self.assertFalse(thread.is_alive())
                        pooled = dict(module._conns)
                        got_ids = {id(conn) for conn in got}
                        del got
                        gc.collect()
                    finally:
                        module._close_all()

                self.assertEqual(errors, [])
                self.assertEqual(list(pooled), ['default'])
                self.assertEqual(got_ids, {id(pooled['default'])}, f'{name} handed out other connections')
                self.assertEqual(opened, 1, f'{name} opened {opened} connections for one workspace')
                unclosed = [str(w.message) for w in caught
                            if issubclass(w.category, ResourceWarning) and 'unclosed database' in str(w.message)]
                self.assertEqual(unclosed, [])


if __name__ == '__main__':
    unittest.main()
