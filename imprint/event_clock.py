"""The hybrid logical clock of an event store kept in SQLite: the Board's
(ADR 0209) and the Artifacts' (ADR 0406).

A store that uses it has an ``events`` table with ``hlc``, ``device`` and
``recorded_at`` columns and a one-row ``clock`` table. A timestamp is the
wall clock in milliseconds and a counter, ``0000000000000.0000``, so stores
compare them as text, and every device that holds the same events orders
them the same way.
"""

from __future__ import annotations

import re
import sqlite3
import time
from typing import Callable

from . import peer_clock


CLOCK_TABLE = """
CREATE TABLE IF NOT EXISTS clock (
    one     INTEGER PRIMARY KEY CHECK (one = 1),
    wall    INTEGER NOT NULL,
    counter INTEGER NOT NULL
);
"""


_AHEAD_MS = int(peer_clock.AHEAD * 1000)
HLC = re.compile(r'^(\d{13})\.(\d{4})$')


def _latest_hlc(conn: sqlite3.Connection, query: str, params: tuple) -> tuple[int, int] | None:
    """The first timestamp in the form peers read (13.4 digits) of ``query``'s rows."""
    for row in conn.execute(query, params):
        found = HLC.match(str(row['hlc']))
        if found:
            return int(found.group(1)), int(found.group(2))
    return None


def tick(conn: sqlite3.Connection, device: Callable[[], str]) -> str:
    """The next hybrid logical clock timestamp: the wall clock in
    milliseconds, or the last timestamp's plus a counter when the wall clock
    stood still or went back. ``device`` gives this device's id; it is asked
    only when the stored clock is far ahead."""
    now = int(time.time() * 1000)
    row = conn.execute('SELECT wall, counter FROM clock').fetchone()
    wall, counter = (row['wall'], row['counter']) if row else (0, -1)
    if wall > now + _AHEAD_MS:
        # Past the latest time a peer may send (ADR 0384). A clock this device
        # set back keeps its order: this device's own clock once read that far,
        # as its events' recorded_at show. One an import moved there before
        # imports were bounded, past anything this device's clock ever read,
        # goes back to the latest timestamp within the bound, so peers take what
        # it writes next and it still sorts after every event held within it.
        reached = conn.execute('SELECT max(recorded_at) AS at FROM events WHERE device = ?', (device(),)).fetchone()['at']
        if reached is None or wall > float(reached) * 1000 + _AHEAD_MS:
            bound = f'{now + _AHEAD_MS:013d}.9999'
            within = _latest_hlc(conn, 'SELECT hlc FROM events WHERE hlc <= ? ORDER BY hlc DESC LIMIT 50', (bound,))
            wall, counter = within or (0, -1)
    if now > wall:
        wall, counter = now, 0
    else:
        counter += 1
        if counter > 9999:
            wall, counter = wall + 1, 0
    if wall > 9_999_999_999_999:
        wall, counter = now, 0  # past what peers read: order cannot be kept within 13 digits
    conn.execute('INSERT INTO clock (one, wall, counter) VALUES (1, ?, ?) '
                 'ON CONFLICT (one) DO UPDATE SET wall = excluded.wall, counter = excluded.counter', (wall, counter))
    return f'{wall:013d}.{counter:04d}'


def observe(conn: sqlite3.Connection, hlc: str, latest: float | None = None) -> None:
    """Move the clock past a timestamp of an event another device sent, so
    what this device writes next sorts after it. Never past ``latest``, the
    latest time a peer may send (ADR 0384, ``peer_clock.latest()`` when not
    given): an event stamped later is kept as sent, but this device's next
    timestamps do not follow it."""
    found = HLC.match(str(hlc or ''))
    if not found:
        return
    wall, counter = int(found.group(1)), int(found.group(2))
    if wall > (peer_clock.latest() if latest is None else latest) * 1000:
        return
    row = conn.execute('SELECT wall, counter FROM clock').fetchone()
    if row is None or (wall, counter) > (row['wall'], row['counter']):
        conn.execute('INSERT INTO clock (one, wall, counter) VALUES (1, ?, ?) '
                     'ON CONFLICT (one) DO UPDATE SET wall = excluded.wall, counter = excluded.counter',
                     (wall, counter))


def seconds(hlc: str) -> float:
    """The wall-clock time of a timestamp, in seconds."""
    found = HLC.match(str(hlc or ''))
    return int(found.group(1)) / 1000 if found else 0.0
