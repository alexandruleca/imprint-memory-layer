"""A Workspace's store of Artifacts (ADR 0406): its events, the projection of
each Artifact's state, and its files, kept once by their SHA-256."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .. import config, event_clock
from ..sqlite_wal import enable_wal
from .deck import every_file
from .state import COMMENT_ACTORS, fold

log = logging.getLogger(__name__)


# Crockford's base32 in lower case, as the Board draws Task ids.
ID_ALPHABET = '0123456789abcdefghjkmnpqrstvwxyz'
ID_LENGTH = 5
VERSION_ID_LENGTH = 10
# The forms of the ids this device draws; ids a paired device sends must
# match them, since the origin puts them in addresses and policies.
ARTIFACT_ID = re.compile(f'A-[{ID_ALPHABET}]{{{ID_LENGTH}}}')
VERSION_ID = re.compile(f'v[{ID_ALPHABET}]{{{VERSION_ID_LENGTH}}}')


_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          TEXT PRIMARY KEY,
    artifact    TEXT NOT NULL,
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
CREATE INDEX IF NOT EXISTS events_by_artifact ON events (artifact, hlc, id);
CREATE TABLE IF NOT EXISTS artifacts (
    uid   TEXT PRIMARY KEY,
    id    TEXT NOT NULL,
    state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS artifacts_by_id ON artifacts (id);
CREATE TABLE IF NOT EXISTS refs (
    sha      TEXT NOT NULL,
    artifact TEXT NOT NULL,
    PRIMARY KEY (sha, artifact)
);
CREATE TABLE IF NOT EXISTS comments (
    id       TEXT NOT NULL,
    artifact TEXT NOT NULL,
    version  TEXT NOT NULL,
    session  TEXT,
    state    TEXT NOT NULL,
    at       REAL NOT NULL,
    PRIMARY KEY (artifact, id)
);
CREATE INDEX IF NOT EXISTS comments_by_id ON comments (id);
CREATE INDEX IF NOT EXISTS comments_by_session ON comments (session, state);
CREATE TABLE IF NOT EXISTS comment_notices (
    session TEXT NOT NULL,
    key     TEXT NOT NULL,
    at      REAL NOT NULL,
    PRIMARY KEY (session, key)
);
""" + event_clock.CLOCK_TABLE


def workspace_name(workspace: str | None) -> str:
    name = workspace or config.get_active_workspace()
    error = config.validate_workspace_name(name)
    if error:
        raise ValueError(f'Invalid workspace {name!r}: {error}')
    if name not in config.get_known_workspaces():
        raise ValueError(f'Unknown workspace {name!r}')
    return name


# Event kinds each release of the fold began to read, by the store's
# ``user_version`` that release brings. An older release kept such events
# from paired devices as they came, unread; once a store's version is
# behind, the Artifacts that hold them are projected again, once.
_FOLD_READS = {1: frozenset(COMMENT_ACTORS),
               # Demos (ADR 0419): a Demo's Version names what it presents in
               # its ``published`` event, and the presented Artifact keeps it.
               2: frozenset({'demo_ref', 'published'}),
               # Decks (ADR 0457): a Version names its speaker notes apart
               # from its files.
               3: frozenset({'published'}),
               # A legacy reader stored external links without exposing their key at a v1 address.
               4: frozenset({'shared_external'})}
FOLD_VERSION = max(_FOLD_READS)


def _open(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    enable_wal(conn, 10)
    conn.execute('PRAGMA busy_timeout=10000')
    conn.executescript(_SCHEMA)
    if conn.execute('PRAGMA user_version').fetchone()[0] < FOLD_VERSION:
        try:
            _fold_again(conn)
        except sqlite3.OperationalError as error:  # another process held the store too long: the next open does it
            log.warning('Artifacts store %s: could not project older events again yet: %s', path, error)
    return conn


def _fold_again(conn: sqlite3.Connection) -> None:
    """Project again the Artifacts holding events an older release of the
    fold did not read (``_FOLD_READS``), then record the fold's version.
    Another process that got there first leaves nothing to do."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        held = conn.execute('PRAGMA user_version').fetchone()[0]
        kinds = sorted(set().union(*(reads for version, reads in _FOLD_READS.items() if version > held)))
        if kinds:
            marks = ', '.join('?' * len(kinds))
            for row in conn.execute(f'SELECT DISTINCT artifact FROM events WHERE kind IN ({marks}) ORDER BY artifact',
                                    kinds).fetchall():
                project(conn, row['artifact'])
            conn.execute(f'PRAGMA user_version = {FOLD_VERSION}')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')


@contextmanager
def reading(workspace: str | None):
    """A connection to the Workspace's store, or None when it has none yet."""
    path = config.artifacts_db_path(workspace_name(workspace))
    if not path.exists():
        yield None
        return
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def writing(workspace: str | None):
    conn = _open(config.artifacts_db_path(workspace_name(workspace)))
    try:
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        conn.execute('COMMIT')
    finally:
        conn.close()


def _device() -> str:
    try:
        from ..device import current
        return current()['id']
    except (OSError, ValueError):
        return ''


def append(conn: sqlite3.Connection, artifact: str, kind: str, data: dict, actor: dict) -> dict:
    """Add one event to an Artifact's log and return it."""
    event = {'id': uuid.uuid4().hex, 'artifact': artifact, 'kind': kind, 'data': data,
             'hlc': event_clock.tick(conn, _device), 'device': actor['device'], 'actor': actor['kind'],
             'session': actor.get('session'), 'agent': actor.get('name'), 'client': actor.get('client'),
             'recorded_at': time.time()}
    conn.execute('INSERT INTO events (id, artifact, kind, data, hlc, device, actor, session, agent, client, '
                 'recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                 (event['id'], artifact, kind, json.dumps(data, ensure_ascii=False), event['hlc'], event['device'],
                  event['actor'], event['session'], event['agent'], event['client'], event['recorded_at']))
    return event


def _event(row: sqlite3.Row) -> dict:
    event = dict(row)
    event['data'] = json.loads(event['data'])
    return event


def events(conn: sqlite3.Connection, artifact: str) -> list[dict]:
    rows = conn.execute('SELECT * FROM events WHERE artifact = ? ORDER BY hlc, id', (artifact,))
    return [_event(row) for row in rows]


def project(conn: sqlite3.Connection, artifact: str, released: set[str] | None = None) -> dict:
    """Recompute one Artifact's state from its events and keep it, with the
    files it still needs. Files it no longer needs go into ``released``, for
    ``remove_unneeded`` once the write is committed. A deleted Artifact
    leaves the projection."""
    state = fold(events(conn, artifact))
    before = {row['sha'] for row in conn.execute('SELECT sha FROM refs WHERE artifact = ?', (artifact,))}
    needed = set() if state.get('deleted') else needed_files(state)
    conn.execute('DELETE FROM refs WHERE artifact = ?', (artifact,))
    conn.executemany('INSERT INTO refs (sha, artifact) VALUES (?, ?)', [(sha, artifact) for sha in needed])
    if state.get('deleted'):
        conn.execute('DELETE FROM artifacts WHERE uid = ?', (artifact,))
    else:
        conn.execute('INSERT INTO artifacts (uid, id, state) VALUES (?, ?, ?) '
                     'ON CONFLICT (uid) DO UPDATE SET id = excluded.id, state = excluded.state',
                     (artifact, state['id'], json.dumps(state, ensure_ascii=False)))
    _project_comments(conn, artifact, state)
    if released is not None:
        released.update(before - needed)
    return state


def _project_comments(conn: sqlite3.Connection, artifact: str, state: dict) -> None:
    """The Artifact's Comments as rows (ADR 0417): what draws new ids and
    what the notice registry asks, without reading every state. ``session``
    is the agent session that published the Version a Comment is on;
    ``state`` is ``open``, ``addressed`` (open, and a Version addresses it)
    or ``resolved``."""
    conn.execute('DELETE FROM comments WHERE artifact = ?', (artifact,))
    if state.get('deleted'):
        return
    sessions = {version['id']: version['by'].get('session') if version['by'].get('kind') == 'agent' else None
                for version in state.get('versions') or []}
    conn.executemany('INSERT INTO comments (id, artifact, version, session, state, at) VALUES (?, ?, ?, ?, ?, ?)',
                     [(comment['id'], artifact, comment['version'], sessions.get(comment['version']),
                       comment['state'] if comment['state'] == 'resolved' or not comment['addressed'] else 'addressed',
                       comment['at']) for comment in state.get('comments') or []])


def remove_unneeded(workspace: str, candidates: set[str]) -> None:
    """Remove the files among ``candidates`` that no Artifact needs, after
    the write that released them was committed. It holds the store's write
    lock, as every write that keeps a file does (``put_file`` runs inside
    one), so a file another write is about to need is either kept or
    written again."""
    if not candidates:
        return
    with writing(workspace) as conn:
        for sha in candidates:
            if conn.execute('SELECT 1 FROM refs WHERE sha = ?', (sha,)).fetchone() is None:
                _remove_file(workspace, sha)


def needed_files(state: dict) -> set[str]:
    """The files an Artifact's kept Versions and their thumbnails need."""
    needed = set()
    for version in state.get('versions', []):
        if version.get('pruned'):
            continue
        needed.update(item['sha256'] for item in every_file(version))
        if version.get('thumbnail'):
            needed.add(version['thumbnail'])
    return needed


def states(conn: sqlite3.Connection | None) -> list[dict]:
    if conn is None:
        return []
    return [json.loads(row['state']) for row in conn.execute('SELECT state FROM artifacts')]


def artifact_ref(value: str) -> str:
    """An Artifact id in its stored form, from ``A-7k2pq``, ``a-7K2PQ`` or ``7k2pq``."""
    text = (value or '').strip()
    if text[:2].lower() == 'a-':
        text = text[2:]
    return 'A-' + text.lower()


def draw_id(conn: sqlite3.Connection) -> str:
    while True:
        candidate = 'A-' + ''.join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
        if conn.execute('SELECT 1 FROM artifacts WHERE id = ?', (candidate,)).fetchone() is None:
            return candidate


def draw_version_id() -> str:
    return 'v' + ''.join(secrets.choice(ID_ALPHABET) for _ in range(VERSION_ID_LENGTH))


def uid_of(conn: sqlite3.Connection | None, ref: str) -> str:
    artifact_id = artifact_ref(ref)
    row = conn.execute('SELECT uid FROM artifacts WHERE id = ?', (artifact_id,)).fetchone() if conn else None
    if row is None:
        deleted = conn.execute("SELECT 1 FROM events e WHERE kind = 'deleted' AND EXISTS ("
                               "SELECT 1 FROM events c WHERE c.artifact = e.artifact AND c.kind = 'created' "
                               "AND json_extract(c.data, '$.id') = ?)", (artifact_id,)).fetchone() if conn else None
        raise LookupError(f'Artifact {artifact_id} was deleted' if deleted else f'No Artifact {artifact_id}')
    return row['uid']


def state_of(conn: sqlite3.Connection, uid: str) -> dict:
    return json.loads(conn.execute('SELECT state FROM artifacts WHERE uid = ?', (uid,)).fetchone()['state'])


# ── Files, kept once by their SHA-256 ──

def file_path(workspace: str, sha: str) -> Path:
    if len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
        raise ValueError(f'{sha!r} is not a SHA-256')
    return config.artifacts_files_dir(workspace) / sha[:2] / sha


def part_path(workspace: str, sha: str) -> Path:
    """Where a file another device sends gathers, piece by piece, until
    it is whole (ADR 0408)."""
    return file_path(workspace, sha).with_name(f'{sha}.part')


def put_file(workspace: str, sha: str, data: bytes) -> None:
    """Keep ``data`` under its SHA-256, once; a file already held is left.
    Call it inside the write that records the file's use."""
    target = file_path(workspace, sha)
    if target.is_file() and target.stat().st_size == len(data):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f'{sha}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
    partial.write_bytes(data)
    os.replace(partial, target)


def get_file(workspace: str, sha: str) -> bytes:
    try:
        return file_path(workspace, sha).read_bytes()
    except FileNotFoundError:
        raise LookupError(f'This device does not hold file {sha[:12]} yet') from None


def has_file(workspace: str, sha: str) -> bool:
    return file_path(workspace, sha).is_file()


def _remove_file(workspace: str, sha: str) -> None:
    """Remove a file no Artifact needs, and what arrived of it from
    another device. One that cannot go now (open on Windows) stays and is
    logged: the write that released it has already committed, so it must
    not fail on that."""
    for path in (file_path(workspace, sha), part_path(workspace, sha)):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning('Could not remove the unneeded Artifact file %s: %s', path.name, error)
