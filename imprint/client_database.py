"""Read the SQLite database a client keeps its sessions in, while the client
may be writing to it (ADRs 0124, 0447).

The client owns the database, so it is only read. One inside a WSL
distribution, read by Istaryo on Windows, is copied first: clients keep their
databases in write-ahead mode, which SQLite cannot open over the
distribution's network share.

A Dispatched run's commands can write its client's database too, so nothing in
one may hold a reader up: only plain tables are read, each session within a
time, and a run's database only up to :data:`LARGEST` bytes.

Stdlib only: the hooks' learners read sessions through it.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from . import session_log

LIMIT = 60.0               # seconds SQLite may take over one session
RUN_LIMIT = 10.0           # and over a Dispatched run's, which the Dispatcher waits for
LARGEST = 1 << 30          # bytes a Dispatched run's one conversation may take


class Connection(sqlite3.Connection):
    """One whose statements are interrupted (OperationalError) once its time
    is over."""
    limit = LIMIT

    def allow(self) -> None:
        """Start the time again, for the next session."""
        until = time.monotonic() + self.limit
        self.set_progress_handler(lambda: time.monotonic() > until, 10_000)


def log_of(database: Path) -> Path:
    """The write-ahead log beside a database: there while a client has it open."""
    return database.with_name(database.name + '-wal')


def on_share(database: Path) -> bool:
    return str(database).startswith('\\\\')


def _state(database: Path, log: Path) -> tuple:
    """What a checkpoint changes: the database file and its log's header.
    Commits in between only append to the log."""
    stat = database.stat()
    try:
        with open(log, 'rb') as file:
            header = file.read(32)
    except FileNotFoundError:
        header = b''
    return stat.st_size, stat.st_mtime_ns, header


def copy(database: Path, directory: Path, attempts: int = 5) -> Path:
    """Copy a database and its write-ahead log while the client may be writing
    to it; again when a checkpoint ran in between, since the two files would
    then be of different times, or when the client quit, which takes the log
    away."""
    log = log_of(database)
    made = directory / 'copy.db'
    for attempt in range(attempts):
        try:
            before = _state(database, log)
            shutil.copyfile(database, made)
            if before[2]:
                shutil.copyfile(log, log_of(made))
            else:
                log_of(made).unlink(missing_ok=True)
            if _state(database, log) == before:
                return made
        except FileNotFoundError:
            pass
        time.sleep(0.2 * (attempt + 1))
    raise sqlite3.OperationalError(f'{database} kept changing while it was copied')


def tables(conn: sqlite3.Connection) -> set[str]:
    """The tables that hold what was written to them: neither views nor
    virtual tables, nor any with a computed column, whose reading can run
    anything for any time."""
    names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'")]
    return {name for name in names
            if not conn.execute('SELECT 1 FROM pragma_table_xinfo(?) WHERE hidden IN (2, 3)', (name,)).fetchone()}


def _check_size(database: Path) -> None:
    """OSError for a Dispatched run's database that is too large to read."""
    size = sum(path.stat().st_size for path in (database, log_of(database)) if path.exists())
    if size > LARGEST:
        raise OSError(f'{database} takes {size / 1e6:,.0f} MB, more than one conversation does')


@contextmanager
def connect(database: Path) -> Iterator[Connection]:
    """A read-only connection. A database without a log has no writer: it is
    opened as one that does not change, or SQLite would leave a log and its
    index in the client's folder."""
    of_run = session_log.of_run(database)
    if of_run:
        _check_size(database)
    place = tempfile.TemporaryDirectory(prefix='imprint-client-') if on_share(database) else nullcontext()
    with place as folder:
        if folder:
            conn = sqlite3.connect(copy(database, Path(folder)), timeout=10, factory=Connection)
        else:
            closed = '' if log_of(database).exists() else '&immutable=1'
            conn = sqlite3.connect(f'{database.resolve().as_uri()}?mode=ro{closed}', uri=True, timeout=10, factory=Connection)
        conn.row_factory = sqlite3.Row
        conn.limit = RUN_LIMIT if of_run else LIMIT
        conn.allow()
        with closing(conn):
            yield conn
