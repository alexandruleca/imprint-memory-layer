"""Read the SQLite database a client keeps its sessions in, while the client
may be writing to it (ADRs 0124, 0447).

The client owns the database, so it is only read. One inside a WSL
distribution, read by Istaryo on Windows, is copied first: clients keep their
databases in write-ahead mode, which SQLite cannot open over the
distribution's network share.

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


@contextmanager
def connect(database: Path) -> Iterator[sqlite3.Connection]:
    """A read-only connection. A database without a log has no writer: it is
    opened as one that does not change, or SQLite would leave a log and its
    index in the client's folder."""
    place = tempfile.TemporaryDirectory(prefix='imprint-client-') if on_share(database) else nullcontext()
    with place as folder:
        if folder:
            conn = sqlite3.connect(copy(database, Path(folder)), timeout=10)
        else:
            closed = '' if log_of(database).exists() else '&immutable=1'
            conn = sqlite3.connect(f'{database.resolve().as_uri()}?mode=ro{closed}', uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        with closing(conn):
            yield conn
