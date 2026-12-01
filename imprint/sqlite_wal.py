"""Switch a SQLite database to WAL when other connections may be opening it too.

``PRAGMA journal_mode=WAL`` on a database still in rollback mode (a file just
created, say) needs that file's write lock. When another connection holds it,
SQLite returns SQLITE_BUSY at once, without calling the busy handler, since
waiting could deadlock: the connection's ``timeout`` does not apply. Two first
connections to an absent database therefore race, and one of them fails with
"database is locked". The retry here waits for the other connection instead.
"""

from __future__ import annotations

import sqlite3
import time

_BUSY = (5, 6)  # SQLITE_BUSY, SQLITE_LOCKED (primary codes)


def _busy(error: sqlite3.OperationalError) -> bool:
    code = getattr(error, 'sqlite_errorcode', None)
    if code is not None:
        return code & 0xFF in _BUSY
    message = str(error)
    return 'locked' in message or 'busy' in message


def enable_wal(conn: sqlite3.Connection, timeout: float) -> None:
    """Put ``conn``'s database in WAL mode, retrying for up to ``timeout``
    seconds while another connection holds its write lock."""
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            conn.execute('PRAGMA journal_mode=WAL')
            return
        except sqlite3.OperationalError as error:
            if not _busy(error) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.1)
