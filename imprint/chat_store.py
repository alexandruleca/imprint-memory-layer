"""SQLite persistence for dashboard chat sessions.

Per-workspace database (`chat.sqlite3` or `chat_{ws}.sqlite3`) sitting in the
imprint data directory. Stores session metadata and full message transcripts so
conversations survive dashboard restart. A session's ``kind`` says where it
started: ``chat`` on the Chat page, ``voice`` in Echo (ADR 0146).
"""

from __future__ import annotations

import atexit
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import config
from .private_store import add_column
from .sqlite_wal import enable_wal

KINDS = ("chat", "voice")

_TIMEOUT = 5  # sqlite3.connect's default; a first connection may wait for another creating the file
_conns: dict[str, sqlite3.Connection] = {}
# Held while a workspace's connection is opened and pooled, so threads making
# a process's first call share one: a connection the pool drops stays open
# until the cycle collector runs, and Windows cannot delete its files until then.
_pool_lock = threading.Lock()


def _db_path(workspace: str | None = None) -> Path:
    ws = workspace or config.get_active_workspace()
    if ws == "default":
        return config.get_data_dir() / "chat.sqlite3"
    return config.get_data_dir() / f"chat_{ws}.sqlite3"


def _get_conn(workspace: str | None = None) -> sqlite3.Connection:
    ws = workspace or config.get_active_workspace()
    conn = _conns.get(ws)
    if conn is not None:
        return conn
    with _pool_lock:
        conn = _conns.get(ws)
        if conn is None:
            conn = _open(ws)
            _conns[ws] = conn
        return conn


def _open(ws: str) -> sqlite3.Connection:
    config.get_data_dir().mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_db_path(ws)), check_same_thread=False, timeout=_TIMEOUT)
    conn.row_factory = sqlite3.Row
    enable_wal(conn, _TIMEOUT)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id         TEXT PRIMARY KEY,
            title      TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_updated
            ON chat_sessions(updated_at DESC);

        CREATE TABLE IF NOT EXISTS chat_messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
            seq        INTEGER NOT NULL,
            role       TEXT NOT NULL,
            content    TEXT NOT NULL,
            tool_name  TEXT,
            tool_args  TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_session
            ON chat_messages(session_id, seq);

        -- The running summary of a session's earliest messages, up to and
        -- including seq ``covers`` (ADR 0141). One row per session.
        CREATE TABLE IF NOT EXISTS chat_summaries (
            session_id  TEXT PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
            summary     TEXT NOT NULL,
            covers      INTEGER NOT NULL,
            retry_after INTEGER NOT NULL DEFAULT 0,
            updated_at  REAL NOT NULL
        );
        """
    )
    # Where a session started; older databases have only Chat sessions.
    add_column(conn, "chat_sessions", "kind", "TEXT NOT NULL DEFAULT 'chat'")
    # What a reply says about how it was written, such as which model stood in for another.
    add_column(conn, "chat_messages", "note", "TEXT")
    conn.commit()
    return conn


def _close_all() -> None:
    with _pool_lock:
        for conn in _conns.values():
            try:
                conn.close()
            except Exception:
                pass
        _conns.clear()


atexit.register(_close_all)


# ── Sessions ─────────────────────────────────────────────────

def create_session(workspace: str | None = None, title: str = "New chat", kind: str = "chat") -> str:
    if kind not in KINDS:
        raise ValueError(f"Unknown chat kind: {kind}")
    conn = _get_conn(workspace)
    sid = uuid.uuid4().hex
    now = time.time()
    conn.execute(
        "INSERT INTO chat_sessions (id, title, created_at, updated_at, kind) VALUES (?, ?, ?, ?, ?)",
        (sid, title, now, now, kind),
    )
    conn.commit()
    return sid


def list_sessions(workspace: str | None = None, limit: int = 100) -> list[dict]:
    conn = _get_conn(workspace)
    rows = conn.execute(
        """
        SELECT s.id, s.title, s.created_at, s.updated_at, s.kind,
               (SELECT COUNT(*) FROM chat_messages m WHERE m.session_id = s.id) AS message_count
        FROM chat_sessions s
        ORDER BY s.updated_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str, workspace: str | None = None) -> dict | None:
    conn = _get_conn(workspace)
    row = conn.execute(
        "SELECT id, title, created_at, updated_at, kind FROM chat_sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    return dict(row) if row else None


def rename_session(session_id: str, title: str, workspace: str | None = None) -> bool:
    conn = _get_conn(workspace)
    cur = conn.execute(
        "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
        (title, time.time(), session_id),
    )
    conn.commit()
    return cur.rowcount > 0


def delete_session(session_id: str, workspace: str | None = None) -> bool:
    conn = _get_conn(workspace)
    cur = conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
    conn.commit()
    return cur.rowcount > 0


# ── Messages ─────────────────────────────────────────────────

def get_messages(session_id: str, workspace: str | None = None) -> list[dict]:
    conn = _get_conn(workspace)
    rows = conn.execute(
        """
        SELECT seq, role, content, tool_name, tool_args, created_at, note
        FROM chat_messages
        WHERE session_id = ?
        ORDER BY seq ASC
        """,
        (session_id,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("tool_args"):
            try:
                d["tool_args"] = json.loads(d["tool_args"])
            except (json.JSONDecodeError, TypeError):
                pass
        out.append(d)
    return out


def last_seq(session_id: str, workspace: str | None = None) -> int:
    """The number of the session's latest message; 0 when it has none."""
    row = _get_conn(workspace).execute(
        "SELECT COALESCE(MAX(seq), 0) AS last FROM chat_messages WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row["last"]


def get_summary(session_id: str, workspace: str | None = None) -> dict | None:
    """The session's running summary: ``text``, ``covers`` (the last message
    seq it stands in for), ``exchanges`` (user messages it covers),
    ``retry_after`` and ``updated_at``; None before the first one."""
    conn = _get_conn(workspace)
    row = conn.execute(
        """
        SELECT summary, covers, retry_after, updated_at,
               (SELECT COUNT(*) FROM chat_messages m
                WHERE m.session_id = s.session_id AND m.role = 'user' AND m.seq <= s.covers) AS exchanges
        FROM chat_summaries s WHERE session_id = ?
        """,
        (session_id,),
    ).fetchone()
    if not row:
        return None
    return {"text": row["summary"], "covers": row["covers"], "exchanges": row["exchanges"],
            "retry_after": row["retry_after"], "updated_at": row["updated_at"]}


def set_summary(session_id: str, text: str, covers: int, retry_after: int = 0,
                workspace: str | None = None) -> None:
    """Replace the session's running summary. A session that no longer
    exists keeps none."""
    conn = _get_conn(workspace)
    conn.execute(
        """
        INSERT INTO chat_summaries (session_id, summary, covers, retry_after, updated_at)
        SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM chat_sessions WHERE id = ?)
        ON CONFLICT(session_id) DO UPDATE SET summary = excluded.summary, covers = excluded.covers,
            retry_after = excluded.retry_after, updated_at = excluded.updated_at
        """,
        (session_id, text, int(covers), int(retry_after), time.time(), session_id),
    )
    conn.commit()


def append_message(
    session_id: str,
    role: str,
    content: str,
    tool_name: str | None = None,
    tool_args: dict | None = None,
    workspace: str | None = None,
    note: str | None = None,
) -> int:
    """Append a message. Auto-bumps seq, touches session updated_at,
    and sets the session title to the first user message if still default."""
    conn = _get_conn(workspace)
    now = time.time()
    seq_row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 AS next FROM chat_messages WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    seq = seq_row["next"] if seq_row else 1

    cur = conn.execute(
        """
        INSERT INTO chat_messages
            (session_id, seq, role, content, tool_name, tool_args, created_at, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            seq,
            role,
            content,
            tool_name,
            json.dumps(tool_args) if tool_args is not None else None,
            now,
            note,
        ),
    )

    # Touch session; seed title from first user message if still "New chat"
    if role == "user" and seq == 1:
        title = content.strip().splitlines()[0][:60] if content.strip() else "New chat"
        conn.execute(
            "UPDATE chat_sessions SET updated_at = ?, title = CASE WHEN title = 'New chat' THEN ? ELSE title END WHERE id = ?",
            (now, title, session_id),
        )
    else:
        conn.execute(
            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
            (now, session_id),
        )

    conn.commit()
    return cur.lastrowid
