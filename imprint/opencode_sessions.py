"""OpenCode sessions as transcripts Imprint can learn (ADR 0124).

OpenCode keeps every session in one SQLite database in its data directory
(``$XDG_DATA_HOME/opencode``, default ``~/.local/share/opencode``, on every
platform): ``opencode.db``, or ``opencode-<channel>.db`` for a build of
another release channel, or the file ``OPENCODE_DB`` names. Learning reads
files, so each top-level session is exported to a JSONL transcript in
Imprint's data directory and learned from there like any other client's.

Two schemas are read, chosen by the tables a database has:

- OpenCode 2 (``session_v2``, ``session_message``, ``session_part``): a
  message row's ``type`` says what it is; an assistant's text, reasoning and
  tool calls are its parts, or its data's ``content`` when it has none.
- OpenCode 1.2 to 1.x (``session``, ``message``, ``part``): a message's data
  has a ``role`` and its parts say what was written.

The export (``session_log``) starts with a record that states the session:
``{"type": "opencode.session", "id", "cwd", "title", "database"}``. Each
``{"type": "opencode.message", "role", "content": [block], "timestamp", "at"}``
after it is one thing said or done: ``timestamp`` is its message's, ``at`` its
own. Roles are ``user`` and ``assistant`` for the conversation, ``context``
for what OpenCode wrote into it itself (synthetic and system messages, skills,
compaction summaries) and ``tool`` for a shell command the user ran. What
OpenCode is still writing waits until it is whole. OpenCode 2 also says when a
turn ended (``opencode.turn``) and what each reply used (``opencode.usage``,
the session's tokens so far), for Live (ADR 0467).

An export changes only when its session did (its ``time_updated``), so an
unchanged session keeps its file's modification time and learning skips it.
Exports of sessions no longer in their database are removed, but not those of
Dispatched runs, whose database goes with the run. Subagent sessions (those
with a parent) are not learned, as no other client's are.

Stdlib only: the OpenCode plugin's learner reads a session through it.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from . import client_database, session_log

SESSION = 'opencode.session'
MESSAGE = 'opencode.message'
TURN = 'opencode.turn'
USAGE = 'opencode.usage'
# OpenCode session ids: "ses_" and an ascending identifier.
SESSION_ID = re.compile(r'^ses_[A-Za-z0-9]+$')
_MANIFEST = 'manifest.json'


def data_dir() -> Path:
    """OpenCode's data directory, as OpenCode resolves it. For a session in a
    WSL distribution, the registered path the bridge names (probe's
    OpenCodeData, which follows that home's XDG_DATA_HOME), else the default
    under that home."""
    home = os.environ.get('IMPRINT_WSL_HOME')
    if os.environ.get('IMPRINT_WSL_DISTRO') and home:
        from .wsl_paths import native_path
        named = os.environ.get('IMPRINT_OPENCODE_DATA')
        linux = named if named and named.startswith('/') else f'{home}/.local/share/opencode'
        return Path(native_path(linux))
    base = os.environ.get('XDG_DATA_HOME') or str(Path.home() / '.local' / 'share')
    return Path(base) / 'opencode'


def databases(store: str | os.PathLike | None = None) -> list[Path]:
    """The session databases in an OpenCode data directory: every release
    channel's, and the one ``OPENCODE_DB`` names."""
    root = Path(store) if store else data_dir()
    found = {path for path in root.glob('opencode*.db') if path.is_file()}
    named = os.environ.get('OPENCODE_DB')
    if named and named != ':memory:':
        path = Path(named) if Path(named).is_absolute() else root / named
        if path.is_file():
            found.add(path)
    if session_log.of_run(root):  # OpenCode made one there; others are the work of the run's commands
        return [max(found, key=lambda path: path.stat().st_mtime)] if found else []
    return sorted(found)


def dispatched_id(conversation: str) -> str:
    """OpenCode's own id of a Dispatched run's session, as its runner names it
    (``dispatch/opencode.py``); one that is OpenCode's already stays."""
    return conversation if conversation.startswith('ses_') else 'ses_' + conversation.replace('-', '')


def export_root() -> Path:
    from .config import get_data_dir
    return get_data_dir() / 'opencode_sessions'


def _json(value):
    if isinstance(value, (bytes, str)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _sessions(conn, tables) -> list[dict]:
    """The top-level sessions, with ``updated`` and, from OpenCode 2, when a
    turn began (``busy``) and the last one ended (``idle``)."""
    table = 'session_v2' if 'session_v2' in tables else 'session' if 'session' in tables else None
    if table is None:
        return []
    columns = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
    given = ', '.join(f"{name if name in columns else default} AS {alias}" for name, alias, default in (
        ('title', 'title', "''"), ('time_created', 'created', '0'), ('time_updated', 'updated', '0'),
        ('time_busy', 'busy', '0'), ('time_idle', 'idle', '0')))
    rows = conn.execute(f'SELECT id, parent_id, directory, {given} FROM {table}')
    return [dict(row) for row in rows if not row['parent_id']]


def running(session: dict) -> bool:
    """Whether a turn of the session is under way."""
    return (session.get('busy') or 0) > (session.get('idle') or 0)


def _block_text(text):
    return {'type': 'text', 'text': text} if isinstance(text, str) and text else None


def _tool_blocks(call_id, name, state) -> list[dict]:
    """A tool call and, once it has one, its result."""
    state = state if isinstance(state, dict) else {}
    blocks = [{'type': 'tool_use', 'id': str(call_id or ''), 'name': str(name or 'tool'), 'input': state.get('input', '')}]
    result = state.get('content', state.get('output'))
    if result in (None, '', []) and state.get('error') is not None:
        result = state['error']
    if result in (None, '', []) and state.get('status') in ('completed', 'error'):
        result = ''  # it said nothing, but it has ended
    if result not in (None, []):
        blocks.append({'type': 'tool_result', 'tool_use_id': str(call_id or ''), 'content': result,
                       **({'is_error': True} if state.get('status') == 'error' else {})})
    return blocks


class Session:
    """One session, read a piece at a time: each :meth:`update` exports what
    was not read before."""

    def __init__(self, database: Path, session_id: str):
        self.database, self.id = database, session_id
        self.path = session_log.directory(export_root(), database) / f'{session_id}.jsonl'
        self._start_over()

    def _start_over(self) -> None:
        self._whole = True      # nothing was read yet
        self._settled = -1      # the messages up to this one will not change any more
        self._totals = {'new_input': 0, 'cached_input': 0, 'output': 0, 'thinking': 0}

    def update(self, conn, tables: set[str], session: dict, *, wait: bool = True) -> bool:
        """Bring the export up to date; False when another process is at it
        and the caller does not wait. ``session``: its row of ``_sessions``."""
        header = {'type': SESSION, 'id': self.id, 'cwd': session['directory'] or '', 'title': session['title'] or '',
                  'database': str(self.database)}
        if not self._in_v2(conn, tables):
            events = self._events_v1(conn) if {'message', 'part'} <= tables else ()
            return session_log.update(self.path, header, events, whole=True, anew=True, wait=wait)
        for _ in range(2):
            whole = self._whole
            try:
                events = list(self._events_v2(conn, session, 'session_part' in tables))
                if session_log.update(self.path, header, events, whole=whole, wait=wait):
                    self._whole = False
                    return True
            except session_log.Gone:
                self._start_over()
                continue
            except BaseException:
                self._start_over()  # what was read now reached no file
                raise
            break
        self._start_over()
        return False

    def _in_v2(self, conn, tables: set[str]) -> bool:
        return 'session_message' in tables and bool(
            conn.execute('SELECT 1 FROM session_message WHERE session_id=? LIMIT 1', (self.id,)).fetchone())

    def _record(self, key: str, role: str, blocks: list, created, at=None) -> Iterator[session_log.Event]:
        blocks = [block for block in blocks if block]
        if blocks:
            yield key, {'type': MESSAGE, 'role': role, 'content': blocks, 'timestamp': created, 'at': at or created}

    def _events_v2(self, conn, session, parted: bool) -> Iterator[session_log.Event]:
        settled = True  # whether every message before this one is whole
        for row in conn.execute('SELECT id, type, seq, time_created, data FROM session_message WHERE session_id=? AND seq>? ORDER BY seq',
                                (self.id, self._settled)).fetchall():
            data = _json(row['data'])
            data = data if isinstance(data, dict) else {}
            kind, key, created = row['type'], row['id'], row['time_created']
            whole = True
            if kind == 'user':
                yield from self._record(key, 'user', [_block_text(data.get('text'))], created)
            elif kind == 'assistant':
                times = data.get('time') if isinstance(data.get('time'), dict) else {}
                whole = bool(times.get('completed')) or not running(session)
                yield from self._reply(conn if parted else None, key, data, times, created, whole)
                if whole and settled:
                    yield from self._usage(key, data, times.get('completed') or created)
            elif kind in ('synthetic', 'system', 'skill'):
                yield from self._record(key, 'context', [_block_text(data.get('text'))], created)
            elif kind == 'compaction':
                if data.get('status') == 'completed':
                    yield from self._record(key, 'context', [_block_text(data.get('summary'))], created)
                whole = data.get('status') != 'running' or not running(session)
            elif kind == 'shell':
                output = data.get('output')
                if isinstance(output, dict):
                    output = output.get('text', output.get('output', json.dumps(output, ensure_ascii=False)))
                whole = output is not None or not running(session)
                if whole:
                    text = f"$ {data.get('command', '')}" + (f'\n{output}' if isinstance(output, str) and output else '')
                    yield from self._record(key, 'tool', [_block_text(text)], created)
            elif kind == 'idle':
                yield key, {'type': TURN, 'status': str(data.get('outcome') or 'ended'), 'timestamp': created}
            settled = settled and whole
            if settled:
                self._settled = row['seq']

    def _reply(self, conn, key: str, data: dict, times: dict, created, whole: bool) -> Iterator[session_log.Event]:
        """An assistant's text, reasoning and tool calls, in order. A text is
        whole once the model has gone on to the next part or has finished; a
        tool call once the model has written its input."""
        rows = conn.execute('SELECT ordinal, data, time_created FROM session_part WHERE message_id=? ORDER BY ordinal',
                            (key,)).fetchall() if conn else []
        parts = [(row['ordinal'], _json(row['data']), row['time_created']) for row in rows] or [
            (place, item, None) for place, item in enumerate(data.get('content') or [])]
        for place, (ordinal, item, at) in enumerate(parts):
            if not isinstance(item, dict):
                continue
            kind, name = item.get('type'), f'{key}:{ordinal}'
            if kind in ('text', 'reasoning'):
                if whole or times.get('streamed') or place + 1 < len(parts):
                    block = _block_text(item.get('text')) if kind == 'text' else {'type': 'reasoning', 'text': item.get('text') or ''}
                    yield from self._record(name, 'assistant', [block], created, at)
            elif kind == 'tool':
                state, ran = item.get('state') if isinstance(item.get('state'), dict) else {}, item.get('time') or {}
                if state.get('status') == 'streaming' and not whole:
                    continue
                call, *result = _tool_blocks(item.get('id'), item.get('name'), state)
                yield from self._record(name, 'assistant', [call], created, ran.get('ran') or ran.get('created') or at)
                yield from self._record(f'{name}:r', 'assistant', result, created, ran.get('completed') or at)

    def _usage(self, key: str, data: dict, at) -> Iterator[session_log.Event]:
        tokens = data.get('tokens') if isinstance(data.get('tokens'), dict) else {}
        cache = tokens.get('cache') if isinstance(tokens.get('cache'), dict) else {}
        count = lambda value: value if isinstance(value, int) else 0
        new, cached = count(tokens.get('input')) + count(cache.get('write')), count(cache.get('read'))
        for name, value in (('new_input', new), ('cached_input', cached), ('output', count(tokens.get('output'))),
                            ('thinking', count(tokens.get('reasoning')))):
            self._totals[name] += value
        model = data.get('model') if isinstance(data.get('model'), dict) else {}
        yield f'{key}:usage', {'type': USAGE, 'model': model.get('id'), 'context': new + cached or None, 'window': None,
                               'tokens': dict(self._totals), 'timestamp': at}

    def _events_v1(self, conn) -> Iterator[session_log.Event]:
        parts: dict[str, list] = {}
        for row in conn.execute('SELECT message_id, data FROM part WHERE session_id=? ORDER BY message_id, id', (self.id,)):
            parts.setdefault(row['message_id'], []).append(_json(row['data']))
        for row in conn.execute('SELECT id, time_created, data FROM message WHERE session_id=? ORDER BY time_created, id',
                                (self.id,)).fetchall():
            data = _json(row['data'])
            role = data.get('role') if isinstance(data, dict) else None
            if role not in ('user', 'assistant'):
                continue
            typed, injected = [], []
            for part in parts.get(row['id'], []):
                if not isinstance(part, dict) or part.get('ignored'):
                    continue
                kind = part.get('type')
                if kind == 'text' and _block_text(part.get('text')):
                    (injected if part.get('synthetic') else typed).append(_block_text(part['text']))
                elif kind == 'reasoning' and role == 'assistant':
                    typed.append({'type': 'reasoning', 'text': part.get('text') or ''})
                elif kind == 'tool' and role == 'assistant':
                    typed.extend(_tool_blocks(part.get('callID'), part.get('tool'), part.get('state')))
            yield from self._record(f"{row['id']}:c", 'context', injected, row['time_created'])
            yield from self._record(row['id'], role, typed, row['time_created'])


def _states(manifest: Path) -> dict:
    """When each session had changed last as it was exported."""
    try:
        found = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return found.get('sessions') or {} if isinstance(found, dict) and found.get('format') == session_log.FORMAT else {}


def _export_database(database: Path, only: str | None = None) -> list[Path]:
    """Export a database's sessions that changed, or only the one asked for;
    the paths of the transcripts. A session that cannot be read keeps the
    export it has and the others are exported; OSError when there is nothing
    to show at all."""
    directory = session_log.directory(export_root(), database)
    states, exported, failure = _states(directory / _MANIFEST), [], None
    with client_database.connect(database) as conn:
        tables = client_database.tables(conn)
        for session in _sessions(conn, tables):
            name = session['id']
            if not isinstance(name, str) or not SESSION_ID.match(name) or only and name != only:
                continue
            path = directory / f'{name}.jsonl'
            if only or states.get(name) != session['updated'] or not path.is_file():
                conn.allow()
                try:
                    Session(database, name).update(conn, tables, session)
                except Exception as error:  # OpenCode's format is its own and can change in any way
                    if only:
                        raise
                    failure = failure or error
                    states.pop(name, None)
                    session_log.unread(f'the OpenCode session {name} in {database}', error)
                    if path.is_file():
                        exported.append(path)
                    continue
                states[name] = session['updated']
            exported.append(path)
    if only:
        return exported
    if failure and not exported:
        raise OSError(f'none of the OpenCode sessions in {database} could be read: {type(failure).__name__}: {failure}') from failure
    if directory.is_dir():
        found = {path.stem for path in exported}
        for stale in directory.glob('*.jsonl'):
            if stale.stem not in found:
                session_log.forget(stale)
        made = directory / f'{_MANIFEST}.tmp'
        made.write_text(json.dumps({'format': session_log.FORMAT, 'sessions': {name: states[name] for name in sorted(found & states.keys())}}),
                        encoding='utf-8')
        os.replace(made, directory / _MANIFEST)
    return exported


def export(store: str | os.PathLike | None = None) -> list[Path]:
    """Export every top-level session in an OpenCode data directory; the
    paths of their transcripts, with those kept from Dispatched runs on the
    same system. A database that cannot be read raises."""
    root, paths = Path(store) if store else data_dir(), []
    for database in databases(root):
        paths.extend(_export_database(database))
    return paths + sorted(session_log.kept(export_root(), root).glob('*.jsonl'))


def export_session(session_id: str, store: str | os.PathLike | None = None) -> Path | None:
    """Export one session, wherever its database is; its transcript's path,
    or None when no database in the data directory has it. One that could not
    be read is named by its error when no other has the session."""
    if not SESSION_ID.match(session_id or ''):
        return None
    failure = None
    for database in databases(store):
        try:
            found = _export_database(database, only=session_id)
        except sqlite3.Error as error:
            failure = error
            continue
        if found:
            return found[0]
    if failure:
        raise failure
    return None


def is_export(record: dict) -> bool:
    return record.get('type') == SESSION
