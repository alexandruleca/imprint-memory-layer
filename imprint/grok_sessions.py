"""Grok's sessions as transcripts Istaryo can read (ADR 0478).

Grok keeps each session in a folder of its own under its home
(``$GROK_HOME``, default ``~/.grok``): ``agent-host/sessions/<id>/``, or
``daemon/run/<profile>/sessions/<id>/`` for a sandbox profile of the person's
own. ``session.sqlite`` there holds the conversation and is written within a
second of each step. The transcript Grok's hooks name is written only at the
end of a turn, only where a hook is registered, and without times, tool
results, model or tokens, so it is not what Istaryo reads.

The database holds blobs under their SHA-256. The newest root, a protobuf
message, names the others; of its fields (seen in Grok 2.0.15 to 2.0.21):

===== ==================================================================
1     each message of the context, a JSON blob, in order
4     the assistant message whose tools run now, JSON, not a blob yet
5     the context in use and the model's window, in tokens
8     each turn: its prompt, request id, steps with their times, status,
      model and tokens
9     the working directory, as a URI
13    each compaction's archive: the messages it took out of the context
52    the newest turn's status and times
===== ==================================================================

So a compaction loses nothing: the archives' messages come first, then the
context's. Each session is exported (``session_log``) as a header, then
``grok.message`` records in the content blocks the other readers know, a
``grok.turn`` where a turn starts and ends, and ``grok.usage`` with the
session's tokens so far.

Subagents have session folders too. Theirs have no ``grok-last-active-at``,
which Grok writes for a session a person or a script talks to: always in
``agent-host/sessions/<id>``, with the model's name, also for a session whose
database is in a profile's folder.

Stdlib only: the Stop hook's learner reads a session through it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import client_database, session_log, transcripts

SESSION, MESSAGE, TURN, USAGE = 'grok.session', 'grok.message', 'grok.turn', 'grok.usage'
SESSION_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
DATABASE = 'session.sqlite'
_TALKED_TO = 'grok-last-active-at'
_MANIFEST = 'manifest.json'
_RUNNING, _DONE, _CANCELLED = 1, 2, 4       # a turn's status
_SENT = re.compile(r'<timestamp>.*?</timestamp>', re.DOTALL)


# ── Where the sessions are ────────────────────────────────────────────

def default_home() -> Path:
    """Grok's home as Grok resolves it, in the session's path context."""
    home = os.environ.get('IMPRINT_WSL_HOME')
    if os.environ.get('IMPRINT_WSL_DISTRO') and home:
        from .wsl_paths import native_path
        return Path(native_path(f'{home}/.grok'))
    return Path(os.environ.get('GROK_HOME') or Path.home() / '.grok')


def stores(home: Path) -> list[Path]:
    """The folders that hold sessions in a Grok home."""
    return [place for place in (home / 'agent-host' / 'sessions', *sorted((home / 'daemon' / 'run').glob('*/sessions')))
            if place.is_dir()]


def folder_of(home: Path, session_id: str) -> Path | None:
    """A session's own folder, the one used last where two profiles have it."""
    if not SESSION_ID.fullmatch(session_id or ''):
        return None
    found = [place / session_id for place in stores(home) if (place / session_id / DATABASE).is_file()]
    return max(found, key=lambda folder: changed(folder) or (0, 0), default=None)


def talked_to(folder: Path) -> bool:
    """Whether a person said anything in a session: a window nobody used, and
    Grok's subagents, have a session as well."""
    return (_notes(folder) / _TALKED_TO).exists()


def _notes(folder: Path) -> Path:
    """Where Grok's window keeps what it notes of a session."""
    return home_of(folder) / 'agent-host' / 'sessions' / folder.name


def changed(folder: Path) -> tuple[int, int] | None:
    """What changes with each step of a session: its ``meta.json``."""
    try:
        stat = (folder / 'meta.json').stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def of_transcript(transcript: str) -> Path | None:
    """The folder of the session whose transcript Grok's hooks name:
    ``<root>/projects/<folder>/agent-transcripts/<id>/<id>.jsonl``, with its
    sessions in ``<root>/sessions``. None for another client's transcript."""
    path = Path(transcript)
    if path.parent.parent.name != 'agent-transcripts' or not SESSION_ID.fullmatch(path.stem):
        return None
    folder = path.parents[4] / 'sessions' / path.stem
    return folder if (folder / DATABASE).is_file() else None


def home_of(folder: Path) -> Path:
    """The Grok home a session's folder is in."""
    place = folder.parents[1]
    return place.parent if place.name == 'agent-host' else place.parents[2]


def export_root() -> Path:
    from .config import get_data_dir
    return get_data_dir() / 'grok_sessions'


# ── Reading a session ─────────────────────────────────────────────────

def _varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, at
        shift += 7


def _fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    """A protobuf message's fields in order: (number, value), with a nested
    message, a string and bytes all as bytes. ValueError when it is none."""
    at = 0
    try:
        while at < len(data):
            tag, at = _varint(data, at)
            kind = tag & 7
            if kind == 0:
                value, at = _varint(data, at)
            elif kind == 2:
                size, at = _varint(data, at)
                value, at = data[at:at + size], at + size
            elif kind in (1, 5):
                size = 8 if kind == 1 else 4
                value, at = data[at:at + size], at + size
            else:
                raise ValueError('not a protobuf message')
            if at > len(data):
                raise ValueError('a cut-off protobuf message')
            yield tag >> 3, value
    except IndexError:
        raise ValueError('a cut-off protobuf message') from None


def _first(data: bytes) -> dict[int, int | bytes]:
    """A message's fields by number, for one whose fields do not repeat."""
    found: dict[int, int | bytes] = {}
    for number, value in _fields(data):
        found.setdefault(number, value)
    return found


def _number(value) -> int:
    return value if isinstance(value, int) else 0


def _string(value) -> str:
    return value.decode('utf-8', 'replace') if isinstance(value, bytes) else ''


class Session:
    """One session's database, read a piece at a time: each :meth:`update`
    exports what was not read before."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.path = session_log.directory(export_root(), home_of(folder)) / f'{folder.name}.jsonl'
        self._cwd = ''
        self._start_over()

    def _start_over(self) -> None:
        self.root: str | None = None
        self._read: set[str] = set()                        # blobs whose content has been taken in
        self._request = ''                                  # the turn the events are in
        self._sent: dict[str, int] = {}                     # turn → when its prompt was sent
        self._said: dict[tuple[str, str], int] = {}         # (turn, text) → when it began
        self._ran: dict[str, tuple[int, int]] = {}          # tool call → its start and end
        self._status: dict[str, tuple[int, int]] = {}       # turn → its status and end
        self._used: dict[str, dict] = {}                    # turn → its model and tokens
        self._closed: set[str] = set()                      # turns whose end has been told
        self._totals = {'new_input': 0, 'cached_input': 0, 'output': 0, 'thinking': 0}
        self._model: str | None = None
        self._at = 0                                        # the time of the newest event

    def header(self) -> dict:
        """What the export says of the session, from its ``meta.json``."""
        try:
            meta = json.loads((self.folder / 'meta.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            meta = {}
        folders = meta.get('workspacePaths')
        return {'type': SESSION, 'id': self.folder.name, 'cwd': folders[0] if isinstance(folders, list) and folders else self._cwd,
                'title': meta.get('title') or '', 'database': str(self.folder / DATABASE)}

    def update(self, *, wait: bool = True) -> bool:
        """Bring the session's export up to date; False when another process
        is at it and the caller does not wait."""
        with client_database.connect(self.folder / DATABASE) as conn:
            for whole in ([True] if self.root is None else [False, True]):
                if whole:
                    self._start_over()
                before = self.root
                try:
                    events = self._events(conn)
                    if before and before == self.root:
                        return True
                    if session_log.update(self.path, self.header(), events, whole=whole, wait=wait):
                        return True
                except session_log.Gone:
                    continue
                except BaseException:
                    self._start_over()  # what was read now reached no file
                    raise
                self._start_over()
                return False
        return False

    def _blob(self, conn, name: str) -> bytes | None:
        row = conn.execute('SELECT value FROM cursorDiskKV WHERE key=?', (f'agentKv:blob:{name}',)).fetchone()
        return None if row is None else row[0] if isinstance(row[0], bytes) else str(row[0]).encode('utf-8')

    def _events(self, conn) -> list[session_log.Event]:
        if not {'ItemTable', 'cursorDiskKV'} <= client_database.tables(conn):
            raise ValueError(f'{self.folder / DATABASE} is not a database of Grok\'s')
        row = conn.execute("SELECT value FROM ItemTable WHERE key='agentHost:sessionManifest'").fetchone()
        root = json.loads(row[0]).get('latestRootBlobIdHex') if row else None
        if not root or root == self.root:
            return []
        data = self._blob(conn, root)
        if data is None:
            return []
        fields: dict[int, list] = {}
        for number, value in _fields(data):
            fields.setdefault(number, []).append(value)
        self._cwd = unquote(urlparse(_string(fields.get(9, [b''])[0])).path)
        for turn in fields.get(8, []):
            self._turn(conn, turn.hex())
        for newest in fields.get(52, []):
            self._take_status(_first(newest))
        events: list[session_log.Event] = []
        for name in self._messages(conn, fields):
            if name not in self._read:
                self._read.add(name)
                if (message := self._blob(conn, name)) is not None:
                    events += self._message(json.loads(message), name)
        for pending in fields.get(4, []):
            events += self._message(json.loads(pending), hashlib.sha256(pending).hexdigest())
        if self._status.get(self._request, (_RUNNING, 0))[0] != _RUNNING:
            events += self._end()
        context = _first(fields[5][0]) if fields.get(5) else {}
        events += self._usage(_number(context.get(1)) or None, _number(context.get(2)) or None)
        self.root = root
        return events

    def _messages(self, conn, fields: dict[int, list]) -> list[str]:
        """The conversation's messages, those that compactions took out of
        the context first, each once."""
        names = []
        for archive in fields.get(13, []):
            name = archive.hex()
            if name not in self._read:
                self._read.add(name)
                names += [value.hex() for number, value in _fields(self._blob(conn, name) or b'') if number == 1]
        return list(dict.fromkeys(names + [value.hex() for value in fields.get(1, [])]))

    def _turn(self, conn, name: str) -> None:
        """Take in a turn: when its prompt was sent, its steps ran and it
        ended, and what it used. A turn under way is a new blob at each step."""
        if name in self._read:
            return
        self._read.add(name)
        steps, turn = [], {}
        for number, value in _fields(_first(self._blob(conn, name) or b'').get(1) or b''):
            if number == 2:
                steps.append(value.hex())
            else:
                turn.setdefault(number, value)
        request = _string(turn.get(3))
        if request not in self._sent and isinstance(turn.get(1), bytes):
            self._sent[request] = _number(_first(self._blob(conn, turn[1].hex()) or b'').get(25))
        for step in steps:
            if step in self._read:
                continue
            self._read.add(step)
            for number, value in _fields(self._blob(conn, step) or b''):
                if not isinstance(value, bytes):
                    continue
                said = _first(value)
                if number in (1, 3):   # text, thinking
                    self._said.setdefault((request, _string(said.get(1))), _number(said.get(2)))
                elif number == 2:      # a tool call
                    self._ran[_string(said.get(57))] = _number(said.get(59)), _number(said.get(60))
        if isinstance(turn.get(17), bytes):
            self._take_status(_first(turn[17]))
        if isinstance(turn.get(1000), bytes):
            used = _first(turn[1000])
            tokens = _first(used[3]) if isinstance(used.get(3), bytes) else {}
            given, cached = _number(tokens.get(1)), _number(tokens.get(3))
            self._used[request] = {'model': _string(used.get(2)) or None, 'new_input': max(0, given - cached), 'cached_input': cached,
                                   'output': _number(tokens.get(2)), 'thinking': _number(tokens.get(5))}

    def _take_status(self, status: dict) -> None:
        self._status[_string(status.get(1))] = _number(status.get(2)), _number(status.get(4))

    def _time(self, at: int | None) -> int:
        """``at``, or for what Grok gives no time the newest event's."""
        self._at = max(self._at, at or 0)
        return at or self._at

    def _record(self, key: str, role: str, block: dict, at: int | None) -> session_log.Event:
        return key, {'type': MESSAGE, 'role': role, 'content': [block], 'timestamp': self._time(at)}

    def _message(self, message: dict, name: str) -> Iterator[session_log.Event]:
        role, content = message.get('role'), message.get('content')
        ours = (message.get('providerOptions') or {}).get('cursor') or {}
        name = name[:32]
        if role == 'user':
            request = ours.get('requestId')
            if request and request != self._request:
                yield from self._begin(request)
            at = self._sent.get(self._request)
            typed, added = '', content
            if isinstance(content, list):
                added = '\n\n'.join(str(block.get('text') or '') for block in content if block.get('type') == 'text')
                typed = transcripts._cursor_query(added)
                added = _SENT.sub('', transcripts._CURSOR_QUERY.sub('', added))
            if str(added or '').strip():
                yield self._record(f'{name}:c', 'context', {'type': 'text', 'text': added.strip()}, at)
            if typed.strip():
                yield self._record(f'{name}:p', 'user', {'type': 'text', 'text': typed}, at)
        elif role == 'assistant':
            for block in content if isinstance(content, list) else [{'type': 'text', 'text': content}]:
                key, kind, text = self._step_key(message, block), block.get('type'), str(block.get('text') or '')
                if kind == 'tool-call':
                    call = str(block.get('toolCallId') or '')
                    yield self._record(key, 'assistant', {'type': 'tool_use', 'id': call, 'name': str(block.get('toolName') or 'tool'),
                                                          'input': block.get('args')},
                                       self._ran.get(call, (0, 0))[0] or _number(ours.get('pendingToolCallStartedAtMs')))
                elif kind == 'reasoning' or kind == 'text' and text:
                    yield self._record(key, 'assistant', {'type': kind, 'text': text}, self._said.get((self._request, text)))
        elif role == 'tool':
            failed = bool((ours.get('highLevelToolCallResult') or {}).get('isError'))
            for place, block in enumerate(content if isinstance(content, list) else []):
                if block.get('type') == 'tool-result':
                    call = str(block.get('toolCallId') or '')
                    yield self._record(f'{name}:{place}', 'tool', {'type': 'tool_result', 'tool_use_id': call, 'content': block.get('result'),
                                                                   **({'is_error': True} if failed else {})},
                                       self._ran.get(call, (0, 0))[1])

    @staticmethod
    def _step_key(message: dict, block: dict) -> str:
        """The same for a step whose tools run as once they have: the message
        is no blob yet then. Several messages can share an id."""
        said = [message.get('id'), {name: value for name, value in block.items() if name != 'providerOptions'}]
        return hashlib.sha256(json.dumps(said, sort_keys=True, ensure_ascii=False).encode('utf-8', 'replace')).hexdigest()[:32]

    def _begin(self, request: str) -> Iterator[session_log.Event]:
        if self._request:
            yield from self._end()
        self._request = request
        yield f'turn:{request}', {'type': TURN, 'status': 'started', 'timestamp': self._time(self._sent.get(request))}

    def _end(self) -> Iterator[session_log.Event]:
        """The end of the turn the events are in, with the tokens so far."""
        request = self._request
        status, at = self._status.get(request, (0, 0))
        key = f'turn:{request}:{at}'
        if key in self._closed:
            return
        self._closed.add(key)
        word = {_DONE: 'done', _CANCELLED: 'cancelled'}.get(status, 'ended')
        yield key, {'type': TURN, 'status': word, 'timestamp': self._time(at)}
        if used := self._used.pop(request, None):
            self._model = used.pop('model') or self._model
            for name, count in used.items():
                self._totals[name] += count
            yield from self._usage(None, None)

    def _usage(self, context: int | None, window: int | None) -> Iterator[session_log.Event]:
        if not self._model:
            try:
                self._model = (_notes(self.folder) / 'grok-session-model').read_text(encoding='utf-8').strip() or None
            except (OSError, ValueError):
                pass
        told = {'model': self._model, 'context': context, 'window': window,
                'tokens': dict(self._totals) if any(self._totals.values()) else None}
        if any(told.values()):
            yield 'usage:' + hashlib.sha256(json.dumps(told).encode()).hexdigest()[:32], {
                'type': USAGE, **told, 'timestamp': self._time(None)}


# ── Exports for learning ──────────────────────────────────────────────

def _states(manifest: Path) -> dict:
    """What each session was like when it was last exported."""
    try:
        found = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return found.get('sessions') or {} if isinstance(found, dict) and found.get('format') == session_log.FORMAT else {}


def export(home: str | os.PathLike | None = None) -> list[Path]:
    """Export every session of a Grok home that changed since the last time;
    the paths of all its sessions' transcripts, with those kept from
    Dispatched runs on the same system. A session's export goes once Grok has
    deleted the session. A session that cannot be read keeps the export it
    has and the others are exported; OSError when there is nothing to show
    at all."""
    home = Path(home) if home else default_home()
    directory = session_log.directory(export_root(), home)
    known = _states(directory / _MANIFEST)
    folders: dict[str, Path] = {}
    for place in stores(home):
        for folder in place.iterdir():
            if SESSION_ID.fullmatch(folder.name) and talked_to(folder) and (folder / DATABASE).is_file():
                if folder.name not in folders or (changed(folder) or (0, 0)) > (changed(folders[folder.name]) or (0, 0)):
                    folders[folder.name] = folder
    exported, states, failure = [], {}, None
    for name, folder in sorted(folders.items()):
        path, state = directory / f'{name}.jsonl', list(changed(folder) or ())
        if not (state and known.get(name) == state and path.is_file()):
            try:
                Session(folder).update()
            except Exception as error:  # Grok's format is its own and can change in any way
                failure = failure or error
                session_log.unread(f'the Grok session {folder}', error)
                if path.is_file():
                    exported.append(path)
                continue
        states[name] = state
        exported.append(path)
    if directory.is_dir():
        for stale in directory.glob('*.jsonl'):
            if stale.stem not in folders:
                session_log.forget(stale)
        made = directory / f'{_MANIFEST}.tmp'
        made.write_text(json.dumps({'format': session_log.FORMAT, 'sessions': states}, sort_keys=True), encoding='utf-8')
        os.replace(made, directory / _MANIFEST)
    if failure and not exported:
        raise OSError(f'none of the Grok sessions in {home} could be read: {type(failure).__name__}: {failure}') from failure
    return exported + sorted(session_log.kept(export_root(), home).glob('*.jsonl'))


def export_session(folder: Path) -> Path:
    """Export one session; its transcript's path."""
    session = Session(folder)
    session.update()
    return session.path
