"""A workspace's store of events: connections, the hybrid logical clock, appending events and keeping
the projection of each Task's state."""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .. import config, event_clock
from ..page_reading import Connection, connection, forget
from ..sqlite_rows import fetch
from ..sqlite_wal import enable_wal
from .state import _fold

log = logging.getLogger(__name__)


STATUSES = ('backlog', 'ready', 'in_progress', 'review', 'done', 'cancelled')


PRIORITIES = ('P0', 'P1', 'P2', 'P3')


# Crockford's base32 in lower case: no i, l, o or u to misread.
ID_ALPHABET = '0123456789abcdefghjkmnpqrstvwxyz'


ID_LENGTH = 5


_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          TEXT PRIMARY KEY,
    task        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    data        TEXT NOT NULL,
    hlc         TEXT NOT NULL,
    device      TEXT NOT NULL,
    actor       TEXT NOT NULL,
    session     TEXT,
    agent       TEXT,
    client      TEXT,
    recorded_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_task ON events (task, hlc, id);
CREATE TABLE IF NOT EXISTS tasks (
    uid   TEXT PRIMARY KEY,
    id    TEXT NOT NULL,
    state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_by_id ON tasks (id);
CREATE TABLE IF NOT EXISTS leases (
    claim       TEXT PRIMARY KEY,
    renewed_at  REAL NOT NULL,
    active_at   REAL,
    pid         INTEGER,
    device      TEXT NOT NULL,
    received_at REAL NOT NULL DEFAULT 0,
    stamped_at  REAL
);
CREATE TABLE IF NOT EXISTS seen (
    session TEXT NOT NULL,
    key     TEXT NOT NULL,
    PRIMARY KEY (session, key)
);
CREATE TABLE IF NOT EXISTS names (
    session    TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    lower      TEXT NOT NULL,
    client     TEXT,
    device     TEXT NOT NULL,
    pid        INTEGER,
    chosen     INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS names_by_lower ON names (lower);
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clock (
    one     INTEGER PRIMARY KEY CHECK (one = 1),
    wall    INTEGER NOT NULL,
    counter INTEGER NOT NULL
);
"""


def _workspace(workspace: str | None) -> str:
    name = workspace or config.get_active_workspace()
    error = config.validate_workspace_name(name)
    if error:
        raise ValueError(f'Invalid workspace {name!r}: {error}')
    if name not in config.get_known_workspaces():
        raise ValueError(f'Unknown workspace {name!r}')
    return name


def _open(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout=10000')
    # A page opens the store once a question; each statement below is a wait
    # beside a busy thread (``sqlite_rows``), so a process prepares a store once,
    # and again when its tables changed or another file took its place.
    if _prepared.get(str(path)) != _versions(conn):
        _prepare(conn, path)
    return conn


# The stores this process prepared, each with ``_versions`` as it left them.
_prepared: dict[str, tuple[int, int]] = {}


def _versions(conn: sqlite3.Connection) -> tuple[int, int]:
    """The version of the fold that projected the store's Tasks, and SQLite's
    count of changes to its tables."""
    return tuple(conn.execute('SELECT user_version, schema_version FROM pragma_user_version, pragma_schema_version')
                 .fetchone())


def _prepare(conn: sqlite3.Connection, path: Path) -> None:
    """Give a store this release's tables, columns and projection."""
    enable_wal(conn, 10)  # a first connection may find another creating the file
    conn.executescript(_SCHEMA)
    # A store made before settings synced (ADR 0209) gains their change time.
    if 'updated_at' not in {row['name'] for row in conn.execute('PRAGMA table_info(settings)')}:
        conn.execute('ALTER TABLE settings ADD COLUMN updated_at REAL NOT NULL DEFAULT 0')
    # Remote leases are judged by when this device received them, and their
    # holder's times by the holder's clock when it renewed (ADR 0360).
    # A lease stored before them has received_at 0 and is judged by its
    # holder's times, as before, until its next renewal arrives.
    from ..private_store import add_column
    add_column(conn, 'leases', 'received_at', 'REAL NOT NULL DEFAULT 0')
    add_column(conn, 'leases', 'stamped_at', 'REAL')
    if conn.execute('PRAGMA user_version').fetchone()[0] < FOLD_VERSION:
        try:
            _fold_again(conn)
        except sqlite3.OperationalError as error:  # another process held the store too long: the next open does it
            log.warning('Board store %s: could not project older events again yet: %s', path, error)
            return
    _prepared[str(path)] = _versions(conn)


# Event fields each release of the fold began to read, by the store's
# ``user_version`` that release brings. An older release kept such fields of
# a paired device's events as they came but folded the Task without them;
# once a store's version is behind, the Tasks whose events carry one are
# projected again, once.
_FOLD_READS = {
    1: ('platform',),  # ADR 0438
    2: ('branches', 'branch_default'),  # ADR 0453
    3: ('feature_trial',),  # ADR 0464
    4: ('branches',),  # ADR 0469: retain earlier Feature publications
    5: ('by',),  # ADR 0491: Mend's answer to an access Question, and its name on what it writes
}
FOLD_VERSION = max(_FOLD_READS)


def _fold_again(conn: sqlite3.Connection) -> None:
    """Project again the Tasks holding event fields an older release of the
    fold did not read (``_FOLD_READS``), then record the fold's version.
    Another process that got there first leaves nothing to do."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        held = conn.execute('PRAGMA user_version').fetchone()[0]
        fields = sorted({field for version, read in _FOLD_READS.items() if version > held for field in read})
        if fields:
            carries = ' OR '.join(f"json_extract(data, '$.{field}') IS NOT NULL" for field in fields)
            for row in conn.execute(f'SELECT DISTINCT task FROM events WHERE {carries} ORDER BY task').fetchall():
                _project(conn, row['task'])
            conn.execute(f'PRAGMA user_version = {FOLD_VERSION}')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')


@contextmanager
def _reading(workspace: str | None):
    """A connection to the workspace's store, or None when it has none yet:
    reading an empty Board makes no file."""
    path = config.tasks_db_path(_workspace(workspace))
    if not path.exists():
        yield None
        return
    conn = connection(str(path), lambda: _open(path))
    conn.board = str(path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _writing(workspace: str | None):
    workspace = _workspace(workspace)
    path = config.tasks_db_path(workspace)
    conn = _open(path)
    conn.notices = []
    try:
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        conn.execute('COMMIT')
        forget(('board', str(path)))  # what is read next sees this change
    finally:
        conn.close()
    if conn.notices:
        try:
            from . import push
            push.enqueue(workspace, conn.notices)
        except Exception:
            log.warning('Could not queue Board notifications')


class _Connection(Connection):
    """A connection that knows the store it reads for a caller (``_reading``);
    None on one that writes, which always reads the store itself."""
    board: str | None = None
    notices: list


def _tick(conn: sqlite3.Connection) -> str:
    """The next hybrid logical clock timestamp of this store (``event_clock.tick``)."""
    from .actors import _device
    return event_clock.tick(conn, _device)


def _append(conn: sqlite3.Connection, task: str, kind: str, data: dict, actor: dict) -> dict:
    event = {'id': uuid.uuid4().hex, 'task': task, 'kind': kind, 'data': data, 'hlc': _tick(conn),
             'device': actor['device'], 'actor': actor['kind'], 'session': actor.get('session'),
             'agent': actor.get('name'), 'client': actor.get('client'), 'recorded_at': time.time()}
    conn.execute('INSERT INTO events (id, task, kind, data, hlc, device, actor, session, agent, client, recorded_at) '
                 'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                 (event['id'], task, kind, json.dumps(data, ensure_ascii=False), event['hlc'], event['device'],
                  event['actor'], event['session'], event['agent'], event['client'], event['recorded_at']))
    # Only local writes pass here. Imports and re-projection never enqueue
    # anything, and _writing hands these ids over only after COMMIT.
    if (kind == 'blocked' and data.get('question')
            or kind == 'moved' and data.get('status') == 'review'
            or kind == 'comment' and actor['kind'] != 'user' and 'user' in data.get('to', ())):
        conn.notices.append((task, kind, event['id'], event['recorded_at']))
    return event


def _event(row: sqlite3.Row | dict) -> dict:
    event = dict(row)
    event['data'] = json.loads(event['data'])
    return event


def _events(conn: sqlite3.Connection, task: str) -> list[dict]:
    return [_event(row) for row in fetch(conn, 'SELECT * FROM events WHERE task = ? ORDER BY hlc, id', (task,))]


def _events_of(conn: sqlite3.Connection, tasks, kinds=None) -> dict[str, list[dict]]:
    """The events of several Tasks, by uid and oldest first, in one query;
    ``kinds`` only, when given."""
    found: dict[str, list[dict]] = {uid: [] for uid in tasks}
    sql = 'SELECT * FROM events WHERE task IN (SELECT value FROM json_each(?))'
    params = [json.dumps(list(found))]
    if kinds is not None:
        sql += ' AND kind IN (SELECT value FROM json_each(?))'
        params.append(json.dumps(list(kinds)))
    for row in fetch(conn, f'{sql} ORDER BY hlc, id', params):
        found[row['task']].append(_event(row))
    return found


def _project(conn: sqlite3.Connection, task: str) -> dict:
    """Recompute one Task's state from its events and keep it; a deleted
    Task leaves the projection."""
    state = _fold(_events(conn, task))
    if state.get('deleted'):
        conn.execute('DELETE FROM tasks WHERE uid = ?', (task,))
        return state
    conn.execute('INSERT INTO tasks (uid, id, state) VALUES (?, ?, ?) '
                 'ON CONFLICT (uid) DO UPDATE SET id = excluded.id, state = excluded.state',
                 (task, state['id'], json.dumps(state, ensure_ascii=False)))
    return state


def _states(conn: sqlite3.Connection | None) -> list[dict]:
    """Every Task's state, fetched at once as ``sqlite_rows`` does; the
    states are JSON already, so they need no second encoding."""
    if conn is None:
        return []
    states = conn.execute("SELECT group_concat(state, ',') FROM (SELECT state FROM tasks ORDER BY rowid)").fetchone()[0]
    return json.loads(f'[{states}]') if states else []


def task_ref(value: str) -> str:
    """A Task id in its stored form, from ``T-7f3kq``, ``t-7F3KQ`` or ``7f3kq``."""
    text = (value or '').strip()
    if text[:2].lower() == 't-':
        text = text[2:]
    return 'T-' + text.lower()


def _draw_id(conn: sqlite3.Connection) -> str:
    while True:
        candidate = 'T-' + ''.join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
        if conn.execute('SELECT 1 FROM tasks WHERE id = ?', (candidate,)).fetchone() is None:
            return candidate


def _uid(conn: sqlite3.Connection | None, ref: str) -> str:
    task_id = task_ref(ref)
    row = conn.execute('SELECT uid FROM tasks WHERE id = ?', (task_id,)).fetchone() if conn else None
    if row is None and conn is not None:
        # An id collision on sync renames the Task and keeps the old id in
        # former_ids (ADR 0218); a Dispatched run that still names the old id
        # must keep finding it (ADR 0376 / T-ytc4j).
        row = conn.execute(
            "SELECT uid FROM tasks WHERE EXISTS ("
            "SELECT 1 FROM json_each(json_extract(state, '$.former_ids')) WHERE value = ?)",
            (task_id,)).fetchone()
    if row is None:
        deleted = conn.execute("SELECT 1 FROM events WHERE kind = 'deleted' AND json_extract(data, '$.id') = ?",
                               (task_id,)).fetchone() if conn else None
        raise LookupError(f'Task {task_id} was deleted' if deleted else f'No task {task_id}')
    return row['uid']


def _state(conn: sqlite3.Connection, uid: str) -> dict:
    return json.loads(conn.execute('SELECT state FROM tasks WHERE uid = ?', (uid,)).fetchone()['state'])
