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


def _payload_json(payload: dict) -> str:
    # Restore always embeds afresh. In particular a redacted backfill must
    # never copy a received vector made from the original text (ADR 0439).
    from .vectorstore import local_vector_payload
    return json.dumps(local_vector_payload(payload), ensure_ascii=False, sort_keys=True)


def _rows(payloads: Iterable[dict]):
    identity = config.embedding_identity()
    for payload in payloads:
        if is_note(payload):
            yield (payload['_mid'], _payload_json(payload), identity, time.time())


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


def backfill_page(mids: Iterable[str], workspace: str, *, dry_run: bool = False) -> int:
    """Journal live legacy notes from one upkeep page, without writing vectors."""
    from . import vectorstore as vs, workspace_policy as policy

    missing = unrecorded(mids, workspace)
    if not missing:
        return 0
    rules = policy.exclusions(workspace)
    candidates = [
        payload for payload in vs.retrieve_payloads(missing, True, workspace)
        if is_note(payload) and payload.get('content') and not policy.record_excluded(payload, rules)
    ]
    if dry_run or not candidates:
        return len(candidates)

    # Redaction can require inference. Do it before taking the write guard,
    # then compare the inputs that determined the result with the live note.
    clean = vs._redacted(candidates, workspace)
    prepared = {old['_mid']: (old, new['content']) for old, new in zip(candidates, clean)}
    with policy.write_guard([], workspace) as rules:
        with _writing(workspace) as conn:
            rows = []
            identity = config.embedding_identity()
            for live in vs.retrieve_payloads(prepared, True, workspace):
                if not is_note(live) or policy.record_excluded(live, rules):
                    continue
                mid = live['_mid']
                old, content = prepared[mid]
                if any(live.get(key) != old.get(key)
                       for key in ('content', 'project', 'source', 'chunk_index', 'source_prefix')):
                    continue
                restored_mid = mid if content == live['content'] else vs.relabeled_id(mid, live, content=content)
                payload = {**live, '_mid': restored_mid, 'content': content}
                # Forget addresses the original ID. The payload carries the
                # ID its redacted content takes if the original is lost.
                rows.append((mid, _payload_json(payload), identity, time.time()))
            return conn.executemany(
                'INSERT INTO notes(mid, payload, embedding_identity, updated_at) VALUES(?,?,?,?) '
                'ON CONFLICT(mid) DO NOTHING', rows).rowcount


# IDs per Qdrant request: the full read before the guard, and the check of
# which notes exist under it, whose small replies make large batches cheap.
_READ_BATCH = 1024
_CHECK_BATCH = 4096


def _versions(conn: sqlite3.Connection | None) -> dict[str, float]:
    if conn is None:
        return {}
    return {row['mid']: row['updated_at'] for row in conn.execute('SELECT mid, updated_at FROM notes')}


def _prepared(payloads: Iterable[dict]) -> dict[str, tuple]:
    """Each note's classification stamp, what purge exclusions read, and its row text."""
    return {payload['_mid']: (payload.get('tagged_at'),
                              {key: payload[key] for key in ('source', 'source_path', 'source_path_local')
                               if key in payload},
                              _payload_json(payload))
            for payload in payloads if is_note(payload)}


def rebuild(workspace: str | None = None) -> None:
    """Replace the journal with live notes after a scrubbed snapshot import.

    Stores and deletes change Qdrant and the journal under the policy guard,
    so the journal is replaced under it too. That guard holds every
    workspace's writes, so the slow reads come before it: the ID scan and
    every note's payload. Under it, a light read says which notes exist, still
    as notes, and when each was last classified, and a note is read in full
    again only when it is new since, was classified since or its journal row
    changed since.
    """
    from . import vectorstore, workspace_policy

    started = time.time()
    with _reading(workspace) as conn:
        before = _versions(conn)
    # Discover candidates without blocking note writes or copying source chunks.
    mids = {payload['_mid'] for payload in
            vectorstore._scroll_all(['_mid', 'source_format'], workspace) if is_note(payload)}
    notes = _prepared(vectorstore.retrieve_payloads(mids, True, workspace, batch=_READ_BATCH))
    with workspace_policy.write_guard([], workspace) as rules:
        with _writing(workspace, truncate=True) as conn:
            now = _versions(conn)
            # Notes stored during discovery have a journal row. A note a reindex or a received
            # snapshot made a chunk since keeps its ID, maybe with no row to forget: only notes count.
            live = {payload['_mid']: payload.get('tagged_at') for payload in vectorstore.retrieve_payloads(
                mids | now.keys(), ['_mid', 'tagged_at', 'source_format'], workspace, batch=_CHECK_BATCH)
                if is_note(payload)}
            # Rows written since the start: at or after it, or at any other time if the clock moved back.
            changed = [mid for mid, tagged_at in live.items()
                       if mid not in notes or notes[mid][0] != tagged_at
                       or now.get(mid) != before.get(mid) or now.get(mid, 0) >= started]
            # Every note's delete forgets its row first, which waits for this lock: each is re-read.
            notes.update(_prepared(vectorstore.retrieve_payloads(changed, True, workspace)))
            kept = {mid: text for mid, (_, provenance, text) in notes.items()
                    if mid in live and not workspace_policy.record_excluded(provenance, rules)}
            identity, written = config.embedding_identity(), time.time()
            # Writes are what stores wait for: rows already right stay as they are.
            conn.executemany('DELETE FROM notes WHERE mid=?', [(mid,) for mid in now.keys() - kept.keys()])
            conn.executemany(_UPSERT + ' WHERE notes.payload IS NOT excluded.payload'
                             ' OR notes.embedding_identity IS NOT excluded.embedding_identity',
                             [(mid, text, identity, written) for mid, text in kept.items()])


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
            (_payload_json(payload), time.time(), mid))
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
