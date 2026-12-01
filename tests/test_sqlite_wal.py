"""A first connection switches a database to WAL while another holds its write lock."""

import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from imprint.sqlite_wal import enable_wal


class EnableWalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'store.sqlite3'
        # A first connection that has the new file's write lock, as one does while it makes the file WAL.
        self.other = sqlite3.connect(str(self.path), isolation_level=None, check_same_thread=False)
        self.addCleanup(self.other.close)
        self.other.execute('BEGIN IMMEDIATE')

    def test_sqlite_refuses_without_waiting_so_the_timeout_alone_does_not_help(self):
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            started = time.monotonic()
            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                conn.execute('PRAGMA journal_mode=WAL')
            self.assertLess(time.monotonic() - started, 1)

    def test_it_waits_for_the_other_connection(self):
        release = threading.Timer(0.3, self.other.execute, ('COMMIT',))
        self.addCleanup(release.cancel)
        release.start()
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            enable_wal(conn, 5)
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0], 'wal')

    def test_it_gives_up_after_its_timeout(self):
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            started = time.monotonic()
            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                enable_wal(conn, 0.3)
            self.assertGreaterEqual(time.monotonic() - started, 0.3)
        self.other.execute('COMMIT')


if __name__ == '__main__':
    unittest.main()
