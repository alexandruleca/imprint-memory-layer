import atexit
import contextlib
import json
import math
import sqlite3
import threading
import time
from typing import Literal

from . import config
from .sqlite_wal import enable_wal

_TIMEOUT = 5  # sqlite3.connect's default; a first connection may wait for another creating the file
_conns: dict[str, sqlite3.Connection] = {}
_files: dict[str, tuple[int, int] | None] = {}  # the file each connection opened
# Each workspace shares one connection across threads (MCP tool calls,
# recall's concurrent steps). A sqlite3 connection must not run statements
# from two threads at once: they share prepared statements, and concurrent
# queries came back empty or raised "bad parameter or other API misuse".
_lock = threading.RLock()


@contextlib.contextmanager
def _connection(workspace: str | None = None):
    """The workspace's connection, held by one thread at a time."""
    with _lock:
        yield _get_conn(workspace)


def _get_conn(workspace: str | None = None) -> sqlite3.Connection:
    ws = workspace or config.get_active_workspace()
    db_path = config.graph_db_path(ws)
    if ws in _conns:
        if ws not in _files or _files[ws] == _identity(db_path):
            return _conns[ws]
        _let_go(_conns.pop(ws))  # the workspace was deleted: facts written there would be lost

    data_dir = config.get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=_TIMEOUT)
    conn.row_factory = sqlite3.Row
    enable_wal(conn, _TIMEOUT)
    conn.execute('BEGIN IMMEDIATE')
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object TEXT NOT NULL,
            valid_from REAL NOT NULL,
            ended REAL,
            source TEXT DEFAULT ''
        )
    """
    )
    from .private_store import add_column
    add_column(conn, 'facts', 'recorded_device', "TEXT NOT NULL DEFAULT '{}'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_subject ON facts(subject)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_predicate ON facts(predicate)"
    )
    conn.commit()
    _conns[ws], _files[ws] = conn, _identity(db_path)
    return conn


def _identity(path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_dev, found.st_ino


def _let_go(conn: sqlite3.Connection) -> None:
    """Close a connection whose file was deleted. Closing the last connection
    deletes the WAL by name, which may belong to a new file of that name by
    now, so this one leaves it alone."""
    with contextlib.suppress(sqlite3.Error):
        if hasattr(conn, 'setconfig'):  # Python 3.12
            conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.close()


def _close_all() -> None:
    with _lock:
        for conn in _conns.values():
            try:
                conn.close()
            except Exception:
                pass
        _conns.clear()
        _files.clear()


atexit.register(_close_all)


def backup(destination, workspace: str | None = None) -> None:
    """Write a consistent copy of the workspace's graph database to
    ``destination``: SQLite's online backup through this process's
    connection, so commits still in the ``-wal`` file are included. A copy
    of the main file alone would miss them, schema included."""
    with _connection(workspace) as conn:
        target = sqlite3.connect(str(destination))
        try:
            conn.backup(target)
            # The copy is a file to carry, not a live database: a rollback
            # journal lets it be read where nothing can be written beside it.
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()


def _open_backup(source) -> sqlite3.Connection:
    """A read-only connection to the graph database at ``source``, after it
    passed SQLite's integrity check and was found to hold the facts table."""
    from pathlib import Path
    # immutable: nothing writes a bundle's copy, so SQLite need create no
    # -wal or -shm beside it, which a read-only folder would refuse.
    incoming = sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        if incoming.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(f"The graph database in {source} fails SQLite's integrity check")
        if not incoming.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='facts'").fetchone():
            raise ValueError(f"{source} holds no facts table")
    except BaseException:
        incoming.close()
        raise
    return incoming


def check_backup(source) -> None:
    """Raise unless ``source`` is a graph database ``restore`` would take."""
    _open_backup(source).close()


def restore(source, workspace: str | None = None) -> None:
    """Replace the workspace's graph database with the database at ``source``.

    The copy goes through the live connection with SQLite's backup, so
    connections other threads and processes hold see the restored database,
    and nothing writes the file under them. Copying the file over a database
    in WAL mode instead lost the import or left the database malformed once
    the old ``-wal`` file was checkpointed into it. A source that is not a
    sound graph database is refused before anything changes."""
    incoming = _open_backup(source)
    try:
        with _connection(workspace) as conn:
            incoming.backup(conn)
            # The restored schema may predate a column this release adds.
            from .private_store import add_column
            add_column(conn, 'facts', 'recorded_device', "TEXT NOT NULL DEFAULT '{}'")
            conn.commit()
    finally:
        incoming.close()


def add(
    subject: str,
    predicate: str,
    object: str,
    source: str = "",
    workspace: str | None = None,
    recorded_device: dict | None = None,
) -> int:
    """Add a temporal fact, its secrets redacted (ADR 0060). Returns the fact ID."""
    from .workspace_policy import workspace_name, write_guard
    from .redaction import redact_all
    workspace = workspace_name(workspace)
    subject, predicate, object = redact_all([subject, predicate, object])
    from .device import current, _identity
    origin = current() if recorded_device is None else _identity(recorded_device)
    with write_guard([{'source': source}], workspace), _connection(workspace) as conn:
        cur = conn.execute(
            "INSERT INTO facts (subject, predicate, object, valid_from, source, recorded_device) VALUES (?, ?, ?, ?, ?, ?)",
            (subject, predicate, object, time.time(), source, json.dumps(origin)),
        )
        conn.commit()
    return cur.lastrowid


def query(
    subject: str = "",
    predicate: str = "",
    active_only: bool = True,
    limit: int = 20,
    workspace: str | None = None,
) -> list[dict]:
    """Query facts. Filters by subject and/or predicate."""
    conditions = []
    params = []

    if subject:
        conditions.append("subject LIKE ?")
        params.append(f"%{subject}%")
    if predicate:
        conditions.append("predicate LIKE ?")
        params.append(f"%{predicate}%")
    if active_only:
        conditions.append("ended IS NULL")

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with _connection(workspace) as conn:
        rows = conn.execute(
            f"SELECT * FROM facts{where} ORDER BY valid_from DESC LIMIT ?",
            params + [limit],
        ).fetchall()

    return [
        {
            "id": r["id"],
            "subject": r["subject"],
            "predicate": r["predicate"],
            "object": r["object"],
            "valid_from": r["valid_from"],
            "ended": r["ended"],
            "source": r["source"],
            "recorded_device": json.loads(r['recorded_device'] or '{}'),
        }
        for r in rows
    ]


def invalidate(fact_id: int, workspace: str | None = None) -> bool:
    """Mark a fact as ended (no longer valid)."""
    with _connection(workspace) as conn:
        cur = conn.execute(
            "UPDATE facts SET ended = ? WHERE id = ? AND ended IS NULL",
            (time.time(), fact_id),
        )
        conn.commit()
    return cur.rowcount > 0


def _supersedes(newer: tuple, older: tuple) -> bool:
    """Whether fact text ``newer`` is ``older`` redacted further (ADR 0060)."""
    from .redaction import supersedes
    return (all(new == old or supersedes(new, old) for new, old in zip(newer, older))
            and any(supersedes(new, old) for new, old in zip(newer, older)))


def import_fact(record: dict, workspace: str | None = None) -> bool:
    """Import the fact and report whether it changed the local graph."""
    return merge_fact(record, workspace) != 'skipped'


def merge_fact(record: dict, workspace: str | None = None) -> Literal['inserted', 'updated', 'skipped']:
    """Preserve origin/timestamps, enforce exclusions and redact secrets
    (whatever the sender did, ADR 0060) on imported facts.

    A fact's versions share its valid_from. Keep the most redacted text and
    the latest recorded end, even when a more redacted copy arrives open."""
    from .workspace_policy import workspace_name, write_guard
    from .device import _identity
    from .redaction import redact_all
    ws = workspace_name(workspace)
    text = tuple(redact_all([record.get('subject', ''), record.get('predicate', ''), record.get('object', '')]))
    when, source = record.get('valid_from', 0), record.get('source', '') or ''
    ended = record.get('ended')
    if ended is not None and (type(ended) not in (int, float) or not math.isfinite(ended) or ended <= 0):
        raise ValueError('A fact end must be a positive finite timestamp')
    with write_guard([{'source': source}], ws), _connection(ws) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        versions = [(row, (row['subject'], row['predicate'], row['object'])) for row in conn.execute(
            'SELECT id, subject, predicate, object, ended FROM facts WHERE valid_from=?', (when,))]
        kept = [row['id'] for row, held in versions if held == text or _supersedes(held, text)]
        if kept:
            if ended is None:
                return 'skipped'
            changed = conn.executemany('UPDATE facts SET ended=? WHERE id=? AND (ended IS NULL OR ended<?)',
                                       [(ended, fact_id, ended) for fact_id in kept])
            return 'updated' if changed.rowcount > 0 else 'skipped'
        replaced = [row for row, held in versions if _supersedes(text, held)]
        ends = [row['ended'] for row in replaced if row['ended'] is not None]
        if ended is not None:
            ends.append(ended)
        ended = max(ends, default=None)
        conn.executemany('DELETE FROM facts WHERE id=?', [(row['id'],) for row in replaced])
        conn.execute('INSERT INTO facts (subject, predicate, object, valid_from, ended, source, recorded_device) VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (*text, when, ended, source, json.dumps(_identity(record.get('recorded_device')))))
    return 'updated' if replaced else 'inserted'


def recent(limit: int = 5, workspace: str | None = None) -> list[dict]:
    """Get the most recent active facts."""
    return query(active_only=True, limit=limit, workspace=workspace)


def count(active_only: bool = True, workspace: str | None = None) -> int:
    """Return the total number of facts (active only by default)."""
    where = " WHERE ended IS NULL" if active_only else ""
    with _connection(workspace) as conn:
        row = conn.execute(f"SELECT COUNT(*) FROM facts{where}").fetchone()
    return row[0]
