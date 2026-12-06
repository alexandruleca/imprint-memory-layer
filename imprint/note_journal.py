"""Per-workspace journal of stored notes outside Qdrant (ADR 0399).

Notes written straight to the collection (no ``source_format`` snapshot) are
also kept here as their payload JSON. Deletes, scrubs and moves keep the
journal in step. ``imprint restore --notes`` re-embeds what the collection
lacks. The journal is local to the device; sync already carries notes as the
``memories`` dataset.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from . import config
from .sqlite_wal import _busy, enable_wal

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    mid TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    embedding_identity TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


def is_note(payload: dict | None) -> bool:
    """A note has no top-level ``source_format``; file chunks do (ADR 0081)."""
    return bool(payload) and 'source_format' not in payload and payload.get('_mid')


def notes_db_path(workspace: str | None = None) -> Path:
    return config.notes_db_path(workspace)


def _open(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    enable_wal(conn, 10)
    conn.execute('PRAGMA busy_timeout=10000')
    conn.execute('PRAGMA secure_delete=ON')
    conn.executescript(_SCHEMA)
    if path.exists():
        os.chmod(path, 0o600)
    return conn


def _truncate_wal(conn: sqlite3.Connection, timeout: float = 1.0) -> None:
    """Best-effort WAL truncate after a successful COMMIT.

    SQLite returns busy at once when another connection holds the WAL, so
    overlapping forgets would raise after COMMIT and leave the Qdrant delete
    unrun. Retry briefly; if it stays busy, leave the WAL for a later truncate
    — the journal change is already durable.
    """
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            if not conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                return
        except sqlite3.OperationalError as error:
            if not _busy(error):
                raise
        if time.monotonic() >= deadline:
            return
        time.sleep(delay)
        delay = min(delay * 2, 0.1)


@contextmanager
def _writing(workspace: str | None, *, truncate: bool = False):
    conn = _open(notes_db_path(workspace))
    try:
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        conn.execute('COMMIT')
        if truncate:
            _truncate_wal(conn)
    finally:
        conn.close()


@contextmanager
def _reading(workspace: str | None):
    path = notes_db_path(workspace)
    if not path.exists():
        yield None
        return
    conn = _open(path)
    try:
        yield conn
    finally:
        conn.close()


def _rows(payloads: Iterable[dict]):
    identity = config.embedding_identity()
    for payload in payloads:
        if is_note(payload):
            yield (payload['_mid'], json.dumps(payload, ensure_ascii=False, sort_keys=True),
                   identity, time.time())


_UPSERT = (
    'INSERT INTO notes(mid, payload, embedding_identity, updated_at) VALUES(?,?,?,?) '
    'ON CONFLICT(mid) DO UPDATE SET payload=excluded.payload, '
    'embedding_identity=excluded.embedding_identity, updated_at=excluded.updated_at'
)


def upsert(payloads: Iterable[dict], workspace: str | None = None) -> int:
    """Record or replace journal rows for note payloads. Returns how many."""
    rows = list(_rows(payloads))
    if not rows:
        return 0
    with _writing(workspace) as conn:
        conn.executemany(_UPSERT, rows)
    return len(rows)


def rebuild(payloads: Iterable[dict], workspace: str | None = None,
            *, alive: set[str] | None = None) -> None:
    """Replace the journal with notes from a scrubbed snapshot import.

    Rows are materialised before the writer lock so scrolling Qdrant does not
    block unrelated journal writes. Under the lock the replacement is a
    compare-and-swap against the journal: scanned mids forgotten meanwhile are
    not reinserted; rows written after the scan started and absent from the
    scan (a concurrent store) are kept; other journal rows the scan did not
    see are removed. ``alive``, when given, is the mid set still in the
    collection just before the lock — mids absent from it are not inserted.
    """
    started = time.time()
    with _reading(workspace) as conn:
        before = ({row['mid'] for row in conn.execute('SELECT mid FROM notes')}
                  if conn is not None else set())
    rows = list(_rows(payloads))
    scanned = {row[0] for row in rows}
    with _writing(workspace, truncate=True) as conn:
        present = {row['mid']: row['updated_at']
                   for row in conn.execute('SELECT mid, updated_at FROM notes')}
        upserts = []
        kept = set()
        for row in rows:
            mid = row[0]
            if alive is not None and mid not in alive:
                continue
            if mid in present:
                upserts.append(row)
                kept.add(mid)
            elif mid not in before:
                # New since the scan started (typical of a snapshot import).
                upserts.append(row)
                kept.add(mid)
            # else: was journaled at scan start and is gone → forgotten; do not
            # resurrect it for restore.
        for mid, updated_at in present.items():
            if mid in kept:
                continue
            if mid not in scanned and updated_at >= started:
                continue  # concurrent store while we scrolled
            conn.execute('DELETE FROM notes WHERE mid=?', (mid,))
        if upserts:
            conn.executemany(_UPSERT, upserts)


def unrecorded(mids: Iterable[str], workspace: str | None = None) -> list[str]:
    """The supplied IDs that have no journal row."""
    ids = list(dict.fromkeys(mids))
    if not ids:
        return []
    with _reading(workspace) as conn:
        if conn is None:
            return ids
        stored = set()
        for start in range(0, len(ids), 256):
            batch = ids[start:start + 256]
            params = ','.join('?' for _ in batch)
            stored.update(row[0] for row in conn.execute(f'SELECT mid FROM notes WHERE mid IN ({params})', batch))
        return [mid for mid in ids if mid not in stored]


def forget(mids: list[str], workspace: str | None = None) -> int:
    """Drop journal rows for the given memory ids. Returns how many removed."""
    ids = [mid for mid in dict.fromkeys(mids) if mid]
    if not ids:
        return 0
    path = notes_db_path(workspace)
    if not path.exists():
        return 0
    with _writing(workspace, truncate=True) as conn:
        before = conn.total_changes
        conn.executemany('DELETE FROM notes WHERE mid=?', [(mid,) for mid in ids])
        return conn.total_changes - before


def patch(mid: str, fields: dict, workspace: str | None = None) -> bool:
    """Merge ``fields`` into a journaled note's payload. False when absent."""
    if not mid or not fields:
        return False
    path = notes_db_path(workspace)
    if not path.exists():
        return False
    with _writing(workspace) as conn:
        row = conn.execute('SELECT payload FROM notes WHERE mid=?', (mid,)).fetchone()
        if row is None:
            return False
        payload = json.loads(row['payload'])
        payload.update(fields)
        conn.execute(
            'UPDATE notes SET payload=?, updated_at=? WHERE mid=?',
            (json.dumps(payload, ensure_ascii=False, sort_keys=True), time.time(), mid))
    return True


def count(workspace: str | None = None) -> int:
    with _reading(workspace) as conn:
        if conn is None:
            return 0
        return int(conn.execute('SELECT COUNT(*) FROM notes').fetchone()[0])


def all_payloads(workspace: str | None = None) -> list[dict]:
    """Every journaled note as ``{mid, payload, embedding_identity}``."""
    with _reading(workspace) as conn:
        if conn is None:
            return []
        return [{'mid': row['mid'], 'payload': json.loads(row['payload']),
                 'embedding_identity': row['embedding_identity']}
                for row in conn.execute(
                    'SELECT mid, payload, embedding_identity FROM notes ORDER BY mid')]


def missing(workspace: str | None, present_mids: set[str]) -> list[dict]:
    """Journal rows whose mid is not in ``present_mids``."""
    return [row for row in all_payloads(workspace) if row['mid'] not in present_mids]
