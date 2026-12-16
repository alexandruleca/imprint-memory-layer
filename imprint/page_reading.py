"""What one dashboard page reads, read once.

A page that reports on many Tasks asks the same stores and settings again
for each of them: the Dispatcher's status opened its store 134 times and
read ``config.json`` 69 times. Alone each read takes a fraction of a
millisecond; beside a busy thread it waits its turn for the interpreter
(``sqlite_rows``), and on Windows a page took minutes. Inside
``page_reading`` a store's connection stays open and a value read once is
answered again.

A change made inside is seen by what is read after it (``forget``); one by
another thread or process is not. So this is for reads that answer a page:
code that decides on a claim or changes something reads outside it. Values
may be shared, so a caller that changes one copies it first.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable


class Connection(sqlite3.Connection):
    """A connection a page may keep. Closing it then ends only the caller's
    use of it, and with the last one the transaction it left open."""
    kept = False
    uses = 0

    def close(self) -> None:
        if not self.kept:
            super().close()
            return
        self.uses -= 1
        if not self.uses and self.in_transaction:
            self.rollback()


class _Reading:
    def __init__(self) -> None:
        self.thread = threading.get_ident()
        self.values: dict = {}
        self.connections: dict[str, Connection] = {}

    def close(self) -> None:
        for conn in self.connections.values():
            conn.kept = False
            conn.close()


_current: ContextVar[_Reading | None] = ContextVar('imprint_page_reading', default=None)


@contextmanager
def page_reading():
    """Read each store and setting once for everything inside. Inside
    another one it is part of that."""
    if current() is not None:
        yield
        return
    reading = _Reading()
    token = _current.set(reading)
    try:
        yield
    finally:
        _current.reset(token)
        reading.close()


def current() -> _Reading | None:
    """The reading this thread is in. A thread started inside one with a
    copy of its context is not: SQLite's connections stay on their thread."""
    reading = _current.get()
    return reading if reading is not None and reading.thread == threading.get_ident() else None


def once(key, read: Callable[[], object]):
    """``read()``, or what it answered before in this reading."""
    reading = current()
    if reading is None:
        return read()
    if key not in reading.values:
        reading.values[key] = read()
    return reading.values[key]


def forget(key) -> None:
    """Read ``key`` again the next time: it changed."""
    if (reading := current()) is not None:
        reading.values.pop(key, None)


def connection(path: str, connect: Callable[[], Connection]) -> Connection:
    """``connect()``, or the connection to ``path`` this reading holds."""
    reading = current()
    if reading is None:
        return connect()
    if path not in reading.connections:
        conn = connect()
        conn.kept = True
        reading.connections[path] = conn
    conn = reading.connections[path]
    conn.uses += 1
    return conn
