"""The person's messages to an agent session on this device (ADR 0245).

The dashboard's Live view lets the person write to any running agent
session, with or without a Task. A message is redacted and kept with the
session in ``agent_activity.sqlite3`` on this device, never synced. It
reaches the agent through the notice registry (ADRs 0240, 0475), each
message once: after its next tool call or on its next prompt where its
client's hook runs, else on its next Imprint tool reply. Sending pokes the session's
server, which prepares the hook's notice within seconds.

When the session holds a Task, a copy of the message lands on the Task as
the person's comment, already marked told to that session, so the Task's
history and paired devices see it and the agent hears it once.

A Claude Code session's own server also writes each new message into the
session's inbox (``claude_inbox``), which reaches it at once, idle or mid-turn.
While it is out there (``inbox``) the notice path leaves it alone; once the
session's transcript shows Claude Code queued it, it is delivered by
``inbox``. One the transcript has not shown after :data:`INBOX_WAIT` seconds
is ``held`` (Claude Code may hold it for approval or refuse it; the two
cannot be told apart), and one that could not be written is ``failed``;
both go to the notice path.

A message's state is ``waiting`` until it is told, then ``delivered`` with
how (``via``: ``reply``, ``tool``, ``prompt`` or ``inbox``) and when.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid

from . import agent_activity, notices, tasks
from .redaction import redact

PREFIX = 'msg'
TEXT_CHARS = 4000
HEADING = "From the user, sent from Istaryo's dashboard:"
STATES = ('waiting', 'inbox', 'delivered', 'held', 'refused', 'failed')
INBOX_WAIT = 30.0     # seconds a message may be out in Claude Code's inbox before the notice path takes it
HELD_NOTE = ("Claude Code has not taken it in: it may be holding it for your approval in the session, or refusing "
             "messages from other sessions. It hears it on its next Istaryo call instead.")


def _running(board_session: str) -> dict | None:
    """The running session on this device that ``board_session`` names, if any."""
    from . import live_stores
    for session in agent_activity.connected_sessions():
        if (session.get('board_session') == board_session or f"process:{session['id']}" == board_session
                or board_session in live_stores.boards_of(session['id'])):
            return session
    return None


def board_session_of(session_id: str, *, running: bool = True) -> str | None:
    """The Board's name for the session with this record id (as Live lists
    it): only a session running on this device, unless ``running`` is False.
    For Grok and OpenCode it is the conversation the session's card shows,
    where they tell it (ADR 0475)."""
    from . import live_stores
    shown = live_stores.board_of(session_id)
    if running:
        for session in agent_activity.connected_sessions():
            if shown and session['id'] == session_id.partition('~')[0]:
                return shown
            if session['id'] == session_id:
                return session.get('board_session') or f"process:{session['id']}"
        return None
    if shown:
        return shown
    if not agent_activity._db_path().exists():
        return None
    with agent_activity.connection() as conn:
        row = conn.execute('SELECT id, board_session FROM agent_sessions WHERE id = ?', (session_id,)).fetchone()
    return (row['board_session'] or f"process:{row['id']}") if row else None


def _held_task(board_session: str, workspace: str | None) -> dict | None:
    """The Task this session holds on its workspace's Board, if any."""
    try:
        for state in tasks.listing(workspace=workspace):
            if (state.get('holder') or {}).get('session') == board_session and not state.get('stale'):
                return state
    except (LookupError, ValueError, OSError):
        return None
    return None


def copy_to_task(board_session: str, workspace: str | None, text: str) -> str | None:
    """Keep the message on the held Task without delivering it a second time."""
    held = _held_task(board_session, workspace)
    if held is None:
        return None
    try:
        state = tasks.comment(held['id'], text, to=['holder'], workspace=workspace)
        told = [c for c in state.get('comments', []) if c.get('text') == text and c['by'].get('kind') == 'user']
        if told:
            tasks.take_unseen(board_session, [f"notified:{told[-1]['id']}"], workspace=workspace)
        return held['id']
    except (LookupError, ValueError, PermissionError) as error:
        print(f'[imprint] the message was not copied to {held["id"]}: {error}', file=sys.stderr, flush=True)
        return None


def send(board_session: str, text: str, *, remote_device: str | None = None,
         expected_workspace: str | None = None) -> dict:
    """Store the person's message to a running session and have its server
    tell it within seconds; a copy goes on the Task it holds. Refused, with
    the reason, when the text is empty or the session no longer runs here."""
    text = redact((text or '').strip())
    if not text:
        raise ValueError('Write a message first')
    if len(text) > TEXT_CHARS:
        raise ValueError(f'A message is at most {TEXT_CHARS} characters')
    session = _running(board_session)
    if session is None:
        raise LookupError("That agent's session has ended on this device, so it can no longer be told anything")
    workspace = session.get('workspace') or None
    if expected_workspace is not None and workspace != expected_workspace:
        raise LookupError('That agent is not shared with this device')
    if remote_device:
        text = f'From {remote_device}: {text}'
    message = {'id': uuid.uuid4().hex, 'board_session': board_session, 'text': text, 'sent_at': time.time(),
               'state': 'waiting', 'via': None, 'delivered_at': None, 'seen_at': None, 'note': None,
               'task': copy_to_task(board_session, workspace, text), 'workspace': workspace}
    with agent_activity.connection() as conn:
        conn.execute('INSERT INTO agent_messages (id, board_session, text, sent_at, state, task, workspace) '
                     'VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (message['id'], board_session, text, message['sent_at'], 'waiting', message['task'], workspace))
        conn.commit()
    notices.poke([board_session])
    return message


def follow(before: str, now: str) -> None:
    """Hand what waits for a session under the name ``before`` to ``now``,
    the name its server learned for it since."""
    if before == now or not agent_activity._db_path().exists():
        return
    with agent_activity.connection() as conn:
        conn.execute("UPDATE agent_messages SET board_session = ? WHERE board_session = ? AND state != 'delivered'",
                     (now, before))
        conn.commit()


def messages(board_session: str, *, limit: int = 200) -> list[dict]:
    """A session's messages, oldest first."""
    if not agent_activity._db_path().exists():
        return []
    with agent_activity.connection() as conn:
        rows = conn.execute('SELECT * FROM agent_messages WHERE board_session = ? ORDER BY sent_at DESC LIMIT ?',
                            (board_session, limit)).fetchall()
    return [dict(row) for row in reversed(rows)]


def recent(board_sessions: list[str], per_session: int = 3) -> dict[str, list[dict]]:
    """The last few messages of each session, oldest first, for Live's cards."""
    if not board_sessions or not agent_activity._db_path().exists():
        return {}
    marks = ','.join('?' * len(board_sessions))
    with agent_activity.connection() as conn:
        rows = conn.execute(f'SELECT * FROM agent_messages WHERE board_session IN ({marks}) ORDER BY sent_at DESC',
                            board_sessions).fetchall()
    found: dict[str, list[dict]] = {}
    for row in rows:
        shown = found.setdefault(row['board_session'], [])
        if len(shown) < per_session:
            shown.insert(0, dict(row))
    return found


def _waiting(board_session: str) -> list[dict]:
    """What the notice path should tell: every message not yet delivered,
    except one out in Claude Code's inbox for less than :data:`INBOX_WAIT`."""
    if not agent_activity._db_path().exists():
        return []
    with agent_activity.connection() as conn:
        rows = conn.execute("SELECT * FROM agent_messages WHERE board_session = ? AND state != 'delivered'"
                            " AND NOT (state = 'inbox' AND inbox_at > ?) ORDER BY sent_at",
                            (board_session, time.time() - INBOX_WAIT)).fetchall()
    return [dict(row) for row in rows]


def _section(me: dict, workspace: str | None):
    """The messages a session has not been told, for the notice registry."""
    pending = _waiting(me['session'])
    if not pending:
        return None
    lines = []
    for message in pending:
        lines.append(f"- {message['text']}" if '\n' not in message['text']
                     else '- ' + message['text'].replace('\n', '\n  '))
    return notices.Section(HEADING, [f"{PREFIX}:{m['id']}" for m in pending], lines,
                           more="More messages from the user wait: they are on Istaryo's dashboard.")


def _settle(keys: list[str], session: str, via: str, at: float, *, workspace: str | None = None) -> list[str]:
    """Mark the messages ``keys`` name delivered to ``session`` by ``via``;
    returns the keys newly marked, so no path tells a message twice."""
    told = []
    with agent_activity.connection() as conn:
        for key in keys:
            message_id = key.split(':', 1)[1]
            cursor = conn.execute("UPDATE agent_messages SET state = 'delivered', via = ?, delivered_at = ?, note = NULL "
                                  "WHERE id = ? AND board_session = ? AND state != 'delivered'",
                                  (via, at, message_id, session))
            if cursor.rowcount:
                told.append(key)
        conn.commit()
    return told


def mark(message_id: str, state: str, note: str | None = None) -> None:
    """Record what became of a message on a path that did not tell it: held
    or refused by the client, or a send that failed (the inbox, ADR 0245).
    A delivered message stays delivered."""
    if state not in STATES or state == 'delivered':
        raise ValueError(f'state is one of {", ".join(s for s in STATES if s != "delivered")}')
    with agent_activity.connection() as conn:
        conn.execute("UPDATE agent_messages SET state = ?, note = ? WHERE id = ? AND state != 'delivered'",
                     (state, note, message_id))
        conn.commit()


def mark_seen(message_ids: list[str], at: float | None = None) -> None:
    """The agent's transcript shows these delivered messages (ADR 0244)."""
    if not message_ids:
        return
    with agent_activity.connection() as conn:
        conn.executemany("UPDATE agent_messages SET seen_at = ? WHERE id = ? AND state = 'delivered' AND seen_at IS NULL",
                         [(at or time.time(), message_id) for message_id in message_ids])
        conn.commit()


def _queued(raw: bytes, text: str) -> bool:
    """Whether a part of a Claude Code transcript shows the inbox message
    ``text`` queued for the agent: an enqueue, a queued command or a turn
    started on it. A notice about a held message does not count."""
    first = text.strip().splitlines()[0][:60] if text.strip() else ''
    needle = json.dumps(first, ensure_ascii=False)[1:-1].encode('utf-8') if first else b''
    if not needle or needle not in raw:
        return False
    for line in raw.split(b'\n'):
        if needle not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        kind = record.get('type') if isinstance(record, dict) else None
        attached = record.get('attachment') if isinstance(record.get('attachment'), dict) else {}
        if (kind == 'queue-operation' and record.get('operation') == 'enqueue') or kind == 'user' \
                or (kind == 'attachment' and attached.get('type') == 'queued_command'):
            return True
    return False


def _transcript(board_session: str) -> str | None:
    from .tasks.sessions import conversation_id
    conversation = conversation_id(board_session)
    found = agent_activity.transcripts([conversation]) if conversation else []
    return found[0]['path'] if found else None


TRANSCRIPT_TAIL = 2 * 1024 * 1024


def _tail(path: str) -> bytes:
    try:
        with open(path, 'rb') as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - TRANSCRIPT_TAIL))
            return handle.read()
    except OSError:
        return b''


def by_inbox(board_session: str, now: float | None = None) -> None:
    """In a Claude Code session's own server: write its new messages into
    the session's inbox, and settle those Claude Code took in, by its
    transcript (ADR 0245). Without an inbox, or a transcript to confirm by,
    the notice path tells them. Nothing here fails the caller."""
    from . import claude_inbox
    inbox = claude_inbox.address()
    if inbox is None or not board_session.startswith('conversation:') or not agent_activity._db_path().exists():
        return
    now = time.time() if now is None else now
    with agent_activity.connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM agent_messages WHERE board_session = ? AND state IN"
                                              " ('waiting', 'inbox') ORDER BY sent_at", (board_session,)).fetchall()]
    if not rows:
        return
    path = _transcript(board_session)
    out = [m for m in rows if m['state'] == 'inbox']
    if out:
        raw = _tail(path) if path else b''
        for message in out:
            if _queued(raw, message['text']):
                _settle([f"{PREFIX}:{message['id']}"], board_session, 'inbox', now)
            elif now - (message['inbox_at'] or now) > INBOX_WAIT:
                mark(message['id'], 'held', HELD_NOTE)
    if path is None:
        return  # Nothing to confirm a send by: the notice path tells them.
    for message in (m for m in rows if m['state'] == 'waiting'):
        with agent_activity.connection() as conn:
            claimed = conn.execute("UPDATE agent_messages SET state = 'inbox', inbox_at = ? WHERE id = ? AND state = 'waiting'",
                                   (now, message['id'])).rowcount
            conn.commit()
        if not claimed:
            continue  # A reply told it meanwhile.
        try:
            claude_inbox.send(message['text'], inbox)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            mark(message['id'], 'failed', f'Its inbox could not be reached ({error}). It hears it on its next Istaryo call instead.')


def _register() -> None:
    notices.register_provider('messages', _section)
    notices.register_settler(PREFIX, _settle)


_register()
