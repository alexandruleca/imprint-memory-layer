"""Remote control of one local agent session (ADR 0509).

The activity row owns the switches and ends them all. A server starts
with one switch, which follows its first conversation as the client names
it. A shared server can then serve more conversations, each with its own
switch and stable id even when Live changes which one its main card shows.
A hosted session owns its switch directly. Its MCP bridge owns none.
"""

from __future__ import annotations

import os
import sqlite3
import time
import uuid

from . import agent_activity, client_session, config_schema
from .page_reading import page_reading
from .sqlite_rows import fetch
from .tasks.sessions import conversation_id

SCHEMA = """
    BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS agent_remote_control (
        id           TEXT PRIMARY KEY,
        session_id   TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
        conversation TEXT NOT NULL,
        enabled_by   TEXT CHECK (enabled_by IN ('person', 'agent', 'setting')),
        enabled_at   REAL,
        CHECK ((enabled_by IS NULL) = (enabled_at IS NULL)),
        UNIQUE (session_id, conversation)
    );
    CREATE TRIGGER IF NOT EXISTS end_remote_control AFTER UPDATE OF ended_at ON agent_sessions
    WHEN NEW.ended_at IS NOT NULL
    BEGIN
        DELETE FROM agent_remote_control WHERE session_id = NEW.id;
    END;

    -- Sessions already running at upgrade start off. Only new sessions
    -- consult the settings. A hosted bridge never gets a second switch.
    INSERT OR IGNORE INTO agent_remote_control (id, session_id, conversation)
    SELECT id, id, CASE WHEN hosted_id IS NULL AND board_session LIKE 'conversation:%'
                        THEN substr(board_session, length('conversation:') + 1) ELSE '' END
      FROM agent_sessions WHERE ended_at IS NULL AND (hosted_run IS NULL OR hosted_id IS NOT NULL);
    COMMIT;
"""


def install(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_remote_control'").fetchone():
        conn.executescript(SCHEMA)


def start(conn: sqlite3.Connection, session_id: str, *, hosted: bool = False, dispatched: bool = False,
          conversation: str = '', requested: bool = False) -> None:
    """Create the switch in the same transaction as the new session."""
    if dispatched:
        on = config_schema.resolve('remote.dispatched')[0] == 'on'
    else:
        mode = config_schema.resolve('remote.sessions')[0]
        on = mode == 'all' or (hosted and mode == 'hosted')
    by = 'person' if requested else ('setting' if on else None)
    switch_id = uuid.uuid4().hex if conversation else session_id
    conn.execute('INSERT INTO agent_remote_control (id, session_id, conversation, enabled_by, enabled_at)'
                 ' VALUES (?, ?, ?, ?, ?)',
                 (switch_id, session_id, conversation, by, time.time() if by else None))


def identify(conn: sqlite3.Connection, session_id: str, conversation: str) -> None:
    """Bind the session's switch to the conversation it answers.

    A shared OpenCode server answers several conversations at once, so each
    one gets a switch of its own. Every other client answers one at a time:
    Grok's ``/new`` goes on in the same window and the same Live card
    (ADR 0478), so the window keeps its one switch, which moves to the new
    conversation as it is, on or off.
    """
    if not conversation:
        return
    if conn.execute("UPDATE agent_remote_control SET conversation = ? WHERE session_id = ? AND conversation = ''",
                    (conversation, session_id)).rowcount:
        return
    if conn.execute('SELECT 1 FROM agent_remote_control WHERE session_id = ? AND conversation = ?',
                    (session_id, conversation)).fetchone():
        return
    client = conn.execute('SELECT client FROM agent_sessions WHERE id = ?', (session_id,)).fetchone()
    if not client or client['client'] != 'opencode':
        # Keep the switch that is on, if any, and only that one.
        kept = conn.execute('SELECT id FROM agent_remote_control WHERE session_id = ?'
                            ' ORDER BY enabled_by IS NULL, enabled_at DESC LIMIT 1', (session_id,)).fetchone()
        if kept:
            conn.execute('DELETE FROM agent_remote_control WHERE session_id = ? AND id != ?', (session_id, kept['id']))
            conn.execute('UPDATE agent_remote_control SET conversation = ? WHERE id = ?', (conversation, kept['id']))
            return
    start(conn, session_id, conversation=conversation, dispatched=bool(os.environ.get('IMPRINT_DISPATCH_RUN')))


def _state(row) -> dict:
    return {'id': row['id'], 'on': row['enabled_by'] is not None, 'by': row['enabled_by'], 'at': row['enabled_at']}


def _set(conn: sqlite3.Connection, row, action: str, who: str) -> dict:
    if action not in ('on', 'off'):
        raise ValueError('Choose on or off')
    state = _state(row)
    on = action == 'on'
    if state['on'] != on:
        # Repeated "on" preserves who actually turned it on and when.
        state.update(on=on, by=who if on else None, at=time.time() if on else None)
        conn.execute('UPDATE agent_remote_control SET enabled_by = ?, enabled_at = ? WHERE id = ?',
                     (state['by'], state['at'], row['id']))
    return state


def for_caller(action: str) -> bool:
    """The MCP caller supplies only an action, never an identity."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise ValueError('Remote control is unavailable in a Dispatched run')
    session_id = agent_activity.current()['session']
    if not session_id:
        raise ValueError('No active agent session')
    with agent_activity.connection() as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        session = conn.execute('SELECT hosted_run FROM agent_sessions WHERE id = ? AND pid = ? AND ended_at IS NULL',
                               (session_id, os.getpid())).fetchone()
        if session is None:
            raise ValueError('No active agent session')
        if session['hosted_run']:
            host = conn.execute('SELECT id, pid FROM agent_sessions WHERE hosted_run = ? AND hosted_id IS NOT NULL'
                                ' AND ended_at IS NULL', (session['hosted_run'],)).fetchone()
            if host is None or not agent_activity.is_alive(host['pid']):
                raise ValueError('No active hosted session')
            session_id, conversation = host['id'], ''
        else:
            conversation = client_session.conversation() or ''
            identify(conn, session_id, conversation)
        row = conn.execute('SELECT * FROM agent_remote_control WHERE session_id = ? AND conversation = ?',
                           (session_id, conversation)).fetchone()
        if row is None:
            raise ValueError('Could not identify the calling session')
        return _state(row)['on'] if action == 'status' else _set(conn, row, action, 'agent')['on']


def _folder(path: str) -> str:
    if not isinstance(path, str) or not path.strip() or not os.path.isabs(path):
        raise ValueError('Give an absolute folder path')
    return os.path.normcase(os.path.normpath(path))


def _sessions(conn: sqlite3.Connection, folder: str) -> list[dict]:
    here = _folder(folder)
    rows = fetch(conn, """
        SELECT r.id, r.enabled_by, r.enabled_at, s.pid, s.directory, s.client, s.workspace,
               CASE WHEN r.conversation = '' OR s.board_session = 'conversation:' || r.conversation
                    THEN s.agent_name END AS agent_name
        FROM agent_sessions s JOIN agent_remote_control r ON r.session_id = s.id
        WHERE s.ended_at IS NULL ORDER BY s.last_seen DESC, r.id
    """)
    matches = [r for r in rows if r['directory'] and os.path.normcase(os.path.normpath(r['directory'])) == here]
    live = agent_activity.alive(r['pid'] for r in matches)
    return [r for r in matches if r['pid'] in live]


def _summary(row) -> dict:
    return {**_state(row), 'client': row['client'], 'name': row['agent_name'],
            'directory': row['directory'], 'workspace': row['workspace']}


def sessions(folder: str) -> list[dict]:
    """The CLI and dashboard see only local sessions in this exact folder."""
    with page_reading(), agent_activity.connection() as conn:
        return [_summary(r) for r in _sessions(conn, folder)]


class SelectionError(LookupError):
    def __init__(self, message: str, rows: list[dict]):
        super().__init__(message)
        self.sessions = [_summary(r) for r in rows]


def set_for_person(folder: str, action: str, session_id: str | None = None) -> dict:
    """Select and change one switch under the same SQLite write lock."""
    if session_id is not None and (not isinstance(session_id, str) or not session_id.strip()):
        raise ValueError('Give a session id or a unique prefix')
    with page_reading(), agent_activity.connection() as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = _sessions(conn, folder)
        matches = rows
        if session_id:
            matches = [r for r in rows if r['id'] == session_id] or [r for r in rows if r['id'].startswith(session_id)]
        if not matches:
            raise SelectionError('No matching active session in this folder', rows)
        if len(matches) > 1:
            raise SelectionError('Choose a session by id or unique prefix', rows)
        row = matches[0]
        return {**_summary(row), **_set(conn, row, action, 'person')}


def attach(agents: list[dict], observed: dict[str, str | None]) -> None:
    """Look up all cards at once. Live can see a new conversation before
    its first tool call. Use the same binding as the server in that case."""
    if not agents:
        return

    def switches(conn: sqlite3.Connection) -> dict:
        return {(r['session_id'], r['conversation']): _state(r) for r in fetch(conn, 'SELECT * FROM agent_remote_control')}

    with page_reading(), agent_activity.connection() as conn, conn:
        states = switches(conn)
        missing = {(sid.partition('~')[0], name) for sid, name in observed.items() if name} - states.keys()
        if missing:
            conn.execute('BEGIN IMMEDIATE')
            running = {r['id'] for r in fetch(conn, 'SELECT id FROM agent_sessions WHERE ended_at IS NULL AND hosted_run IS NULL')}
            for owner, name in sorted(missing):
                if owner in running:
                    identify(conn, owner, name)
            states = switches(conn)
    for agent in agents:
        owner = agent['id'].partition('~')[0]
        conversation = '' if agent.get('hosted') else conversation_id(agent.get('board_session')) or ''
        agent['remote_control'] = states.get((owner, observed.get(agent['id'], conversation)))
