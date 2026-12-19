"""Grok's and OpenCode's running sessions, for Live, the conversation panel
and History (ADR 0478).

Both clients keep their conversations in a database, which is exported to a
file that only grows (``grok_sessions``, ``opencode_sessions``). Here each
session Live knows is matched to its conversation, and the conversation's
export is brought up to date when something changed.

- Grok starts one worker process per window, and the worker starts Imprint's
  server. A lease file names the worker of each conversation it opened, so the
  newest lease of a worker above the server is the conversation on screen,
  also after ``/new``. Where no lease tells, the conversation is the one the
  session's hook recorded nearest its start, in its folder.
- OpenCode starts one server per folder for every conversation there. The
  server's session on Live is the conversation in that folder that works, or
  the one used last; others that are under way have cards of their own. A
  conversation nobody used for a while is written to History by itself, since
  the server outlives it by days.
- A Dispatched run names its conversation and keeps it in the run's own temp
  folder (ADRs 0447, 0463).

Once a client has told its server whose call it answers (ADR 0475), the card
goes by the Board's name of the conversation it shows, which may not have
called yet: that one's Task is on it, and a message to it waits for that one.

An unchanged conversation costs one ``stat``, of all at the same time, since
each takes some milliseconds inside a WSL distribution. Reading a changed one
is done behind the request when it takes longer than :data:`WAIT`, and then not
again for ten times as long: a database in a distribution is copied first.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import NamedTuple

from . import agent_activity, client_database, grok_sessions, opencode_sessions

CLIENTS = ('grok', 'opencode')
WAIT = 0.15               # how long one request waits for what is being read
SETTLING = 2.0            # seconds a change stays young: more of the same moment may follow it
PAUSE = 10                # a read that took a second is followed by a pause of this many
QUIET = 15 * 60.0         # an OpenCode conversation unused for this long is over, as Live's WAITING_MINUTES
MATCH = 300.0             # a hook's record or a lease is this near its session's start (agents_live.MATCH)
_LOOK = 30.0              # how often the databases of an OpenCode folder are listed
_LEASES = 10.0            # and Grok's leases, when none was added: one opened again is written in place
_KEEP = 1800.0            # what nobody asked about for this long is dropped (live_transcripts.TAIL_TTL)
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='live-stores')
_lock = threading.RLock()


class _Source:
    """Something a client writes to, read again when it changed."""

    def __init__(self):
        self._seen: tuple | None = None     # what it was like when it was last read whole
        self._again = 0.0                   # not read again before this
        self._future: Future | None = None
        self._said = ''
        self.asked = time.monotonic()

    def state(self) -> tuple | None:
        """What changes with every write, its newest time (ns) first; None when it is gone."""
        raise NotImplementedError

    def take(self) -> bool:
        """Read what is new; False when another process is at it."""
        raise NotImplementedError

    def refresh(self) -> Future | None:
        """The look under way, or a new one, which reads what changed; None
        while the last read is too recent."""
        with _lock:
            self.asked = time.monotonic()
            if self._future and not self._future.done():
                return self._future
            if time.monotonic() < self._again:
                return None
            self._future = _pool.submit(self._look)
            return self._future

    def _look(self) -> None:
        state = self.state()
        if state is None or state == self._seen:
            return
        began, said = time.monotonic(), ''
        try:
            done = self.take()
        except Exception as error:  # the clients' formats are their own and can change in any way
            done, said = True, f'{type(error).__name__}: {error}'  # again at its next change
            if said != self._said:
                print(f'[imprint] Live could not read {self}: {said}', file=sys.stderr, flush=True)
        self._said = said
        self._again = time.monotonic() + PAUSE * (time.monotonic() - began)
        if done and time.time() - state[0] / 1e9 > SETTLING:
            self._seen = state


class _Grok(_Source):
    """One Grok conversation."""

    def __init__(self, folder: Path):
        super().__init__()
        self.session = grok_sessions.Session(folder)
        self.path = str(self.session.path)

    def __str__(self) -> str:
        return f'the Grok session {self.session.folder}'

    def state(self):
        return grok_sessions.changed(self.session.folder)

    def take(self):
        return self.session.update(wait=False)


class _OpenCode(_Source):
    """One OpenCode database: the conversations in it, and the exports of
    those used in a folder since a server started there (``folders``)."""

    def __init__(self, database: Path):
        super().__init__()
        self.database = database
        self.folders: dict[str, float] = {}
        self.sessions: list[dict] = []
        self._readers: dict[str, opencode_sessions.Session] = {}
        self._taken: dict[str, tuple] = {}

    def __str__(self) -> str:
        return f'the OpenCode database {self.database}'

    def state(self):
        times = []
        for path in (self.database, client_database.log_of(self.database)):
            try:
                stat = path.stat()
            except OSError:
                continue
            times.append((stat.st_mtime_ns, stat.st_size))
        return (max(at for at, _ in times), *times, *sorted(self.folders.items())) if times else None

    def want(self, folder: str, since: float) -> None:
        """Export what was used in ``folder`` since a time as well."""
        self.folders[folder] = min(since, self.folders.get(folder, since))

    def take(self):
        done, failure = True, None
        with client_database.connect(self.database) as conn:
            tables = client_database.tables(conn)
            # Databases of OpenCode 1.x say neither when a turn ends nor what is finished.
            listed = opencode_sessions._sessions(conn, tables) if 'session_v2' in tables else []
            for session in listed:
                name, since = session['id'], self.folders.get(_folder(session['directory']))
                if since is None or used(session) < since or not opencode_sessions.SESSION_ID.match(name):
                    continue
                state = (session['updated'], session['busy'], session['idle'])
                if self._taken.get(name) == state and not opencode_sessions.running(session):
                    continue
                conn.allow()
                reader = self._readers.get(name) or self._readers.setdefault(name, opencode_sessions.Session(self.database, name))
                try:
                    taken = reader.update(conn, tables, session, wait=False)
                except Exception as error:  # the others are shown all the same
                    failure = failure or error
                    continue
                if taken:
                    self._taken[name] = state
                else:
                    done = False
        self.sessions = listed
        if failure:
            raise failure
        return done

    def path_of(self, name: str) -> str | None:
        return str(self._readers[name].path) if name in self._taken else None


_groks: dict[str, _Grok] = {}              # session folder → its conversation
_databases: dict[str, _OpenCode] = {}      # database → its conversations
_listed: dict[str, tuple[float, list[Path]]] = {}             # OpenCode data folder → its databases, and when looked
_leases: dict[str, '_Leases'] = {}         # lease folder → what it held
_homes: dict[str, Future] = {}             # WSL distribution → its home folder
_shown: dict[str, tuple[_Source, str]] = {}    # Live's session id → where its conversation is, and its name
_boards: dict[str, str] = {}               # Live's session id → the Board's name of that conversation, once its client tells it
_settled: dict[str, float] = {}            # OpenCode conversation → when it was used last, as History has it


class _Leases(NamedTuple):
    changed: int                                # the folder's mtime
    looked: float
    files: dict[str, tuple[int, int | None]]    # lease → its mtime and worker


class Found(NamedTuple):
    paths: dict[str, str]       # Live's session id → its conversation's export
    further: list[dict]         # OpenCode conversations beside their server's own, as sessions of Live's
    reading: bool               # whether something is still being read


def forget() -> None:
    """Drop everything read so far (tests)."""
    with _lock:
        for kept in (_groks, _databases, _listed, _leases, _homes, _shown, _boards, _settled):
            kept.clear()


def _drop_old() -> None:
    for kept in (_groks, _databases):
        for key in [key for key, source in kept.items() if time.monotonic() - source.asked > _KEEP]:
            del kept[key]
    for key in [key for key, (source, _) in _shown.items() if time.monotonic() - source.asked > _KEEP]:
        del _shown[key]
        _boards.pop(key, None)


def _folder(directory: str | None) -> str:
    return (directory or '').replace('\\', '/').rstrip('/').casefold()


def used(session: dict) -> float:
    """When an OpenCode conversation was last used, in seconds."""
    return max(session.get(key) or 0 for key in ('updated', 'busy', 'idle', 'created')) / 1000


# ── Where a session's client keeps its conversations ─────────────────

def _distribution_home(directory: str) -> str | None:
    """The home of the person in the WSL distribution a folder is in, for a
    folder outside it; None until the distribution has said."""
    from .dispatch import wsl
    from .wsl_paths import linux_to_windows, windows_to_linux
    located = windows_to_linux(directory)
    if not located:
        return None
    asked = _homes.get(located[0]) or _homes.setdefault(located[0], _pool.submit(wsl.home, located[0]))
    if wait([asked], timeout=WAIT).not_done:
        return None
    if asked.exception():
        del _homes[located[0]]  # asked again at the next look
        return None
    return linux_to_windows(asked.result(), located[0])


def _place(session: dict, run: dict | None, client: str) -> Path | None:
    """Grok's home, or OpenCode's data folder, for a session: its Dispatched
    run's own, the one of its WSL distribution, or this computer's. None
    while the distribution's is not known."""
    from .agents_live import _home, _join
    directory = session.get('directory') or ''
    share = directory.startswith('\\\\')
    home = _home(directory)[0] or (_distribution_home(directory) if share else None)
    if share and not home:
        return None
    if run and home:
        own = _join(home, '.imprint', 'tmp', run['id'])
        return Path(_join(own, '.grok') if client == 'grok' else _join(own, '.opencode', 'data', 'opencode'))
    if share:
        return Path(_join(home, '.grok') if client == 'grok' else _join(home, '.local', 'share', 'opencode'))
    return grok_sessions.default_home() if client == 'grok' else opencode_sessions.data_dir()


# ── Grok ──────────────────────────────────────────────────────────────

def _workers(home: Path) -> dict[int, list[tuple[float, str]]]:
    """The conversations each Grok worker process opened, and when, from the
    lease files: a conversation's third line is its worker."""
    found: dict[int, list[tuple[float, str]]] = {}
    for place in grok_sessions.stores(home):
        folder = place.parent / 'session-leases'
        kept = _leases.get(str(folder))
        try:
            changed = folder.stat().st_mtime_ns
            if kept is None or kept.changed != changed or time.monotonic() - kept.looked > _LEASES:
                files: dict[str, tuple[int, int | None]] = {}
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if entry.name.endswith('.lock'):
                            at = entry.stat().st_mtime_ns
                            before = kept.files.get(entry.name) if kept else None
                            files[entry.name] = before if before and before[0] == at else (at, _worker_in(entry.path))
                kept = _leases[str(folder)] = _Leases(changed, time.monotonic(), files)
        except OSError:
            continue
        for name, (at, worker) in kept.files.items():
            if worker is not None:
                found.setdefault(worker, []).append((at / 1e9, str(place / name.removesuffix('.lock'))))
    return found


def _worker_in(lease: str) -> int | None:
    """The worker a lease names; None while Grok is still writing it."""
    try:
        lines = Path(lease).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return None
    return int(lines[2]) if len(lines) > 2 and lines[2].isdigit() else None


def _named(session: dict, conversation: str, home: Path) -> str | None:
    """The folder of a conversation a Grok session is known to have open."""
    source, name = _shown.get(session['id'], (None, ''))
    if isinstance(source, _Grok) and name == conversation:
        return str(source.session.folder)
    folder = grok_sessions.folder_of(home, conversation)
    return str(folder) if folder else None


def _leased(session: dict, workers: dict[int, list[tuple[float, str]]], until: float) -> str | None:
    """The folder of the conversation a Grok session's worker opened last."""
    above = {int(pid) for pid in (session.get('client_pids') or '').split(',') if pid}
    opened = sorted((lease for worker, leases in workers.items() if worker in above for lease in leases
                     if session['started_at'] - MATCH <= lease[0] <= until), reverse=True)
    # One nobody has written to yet, as after /new, shows once someone has; a subagent's never does.
    return next((folder for _, folder in opened if grok_sessions.talked_to(Path(folder))), None)


def _hooked(sessions: list[dict], hooks: list[dict], until: Callable[[dict], float], taken: set[str]) -> dict[str, str]:
    """Each session's conversation by the hook record nearest its start in its
    folder, one to one; ``taken``: those another session is known to have."""
    pairs = sorted((abs(t['recorded_at'] - s['started_at']), s['id'], t['conversation']) for s in sessions for t in hooks
                   if t.get('client') == 'grok' and t['conversation'] not in taken and _folder(t.get('cwd')) == _folder(s.get('directory'))
                   and abs(t['recorded_at'] - s['started_at']) <= MATCH and t['recorded_at'] <= until(s))
    found: dict[str, str] = {}
    for _, session_id, conversation in pairs:
        if session_id not in found and conversation not in found.values():
            found[session_id] = conversation
    return found


# ── OpenCode ──────────────────────────────────────────────────────────

def _sources(place: Path, wanted: list[tuple[str, float]]) -> list[_OpenCode]:
    """The databases in an OpenCode data folder, told which folders are of interest."""
    looked = _listed.get(str(place))
    if looked is None or time.monotonic() - looked[0] > _LOOK:
        looked = _listed[str(place)] = time.monotonic(), opencode_sessions.databases(place)
    sources = [_databases.get(str(database)) or _databases.setdefault(str(database), _OpenCode(database)) for database in looked[1]]
    for source in sources:
        for folder, since in wanted:
            source.want(folder, since)
    return sources


def _served(server: dict, sources: Iterable[_OpenCode], until: float) -> list[tuple[dict, str, _OpenCode]]:
    """The conversations used in a server's folder while it ran, with their
    exports and databases, the last used first."""
    folder = _linux(server.get('directory'))
    found = [(session, path, source) for source in sources for session in source.sessions
             if _folder(session['directory']) == folder and server['started_at'] <= used(session) <= until
             and (path := source.path_of(session['id']))]
    return sorted(found, key=lambda one: -used(one[0]))


def _linux(directory: str | None) -> str:
    """A session's folder as its client names it, to compare."""
    from .agents_live import _home
    return _folder(_home(directory)[1] or directory)


# ── For Live and History ─────────────────────────────────────────────

def find(sessions: list[dict], now: float, *, hooks: Iterable[dict] = (), runs: Callable[[], list[dict]] = list,
         patience: float | None = None) -> Found:
    """Each Grok and OpenCode session's export, brought up to date. What is
    still being read after ``patience`` seconds (:data:`WAIT`) shows at the
    next request.
    ``runs``: the Dispatcher's unfinished ones, asked for when needed."""
    from .agents_live import _client, _until
    from .tasks.sessions import conversation_id
    sessions = [s for s in sessions if _client(s.get('client')) in CLIENTS]
    if not sessions:
        return Found({}, [], False)
    named = {s['id']: conversation_id(s.get('board_session')) for s in sessions}
    # A run is never named by an id of OpenCode's own, so those ask nothing of the Dispatcher.
    by_run = {r.get('conversation'): r for r in runs()} if any(c and not opencode_sessions.SESSION_ID.match(c) for c in named.values()) else {}
    recorded = {t['conversation']: t['path'] for t in agent_activity.transcripts([c for c in named.values() if c])}
    with _lock:
        _drop_old()
        kept: dict[str, str] = {}
        groks: dict[str, _Grok] = {}
        servers: list[tuple[dict, str | None, list[_OpenCode]]] = []
        unmatched = []
        told: set[str] = set()  # whose client names its conversations, where a Dispatched run has the one
        workers: dict[Path, dict[int, list[tuple[float, str]]]] = {}  # each Grok home's leases, looked at once
        for session in sessions:
            client, conversation = _client(session.get('client')), named[session['id']]
            run = by_run.get(conversation) if conversation else None
            if not session.get('connected') and session.get('transcript'):
                kept[session['id']] = session['transcript']
                continue
            if conversation and run is None and recorded.get(conversation, '').endswith('.jsonl') and _exported(recorded[conversation]):
                kept[session['id']] = recorded[conversation]  # a Dispatched run that ended
                continue
            if run is None and _told(client, conversation):
                told.add(session['id'])
            place = _place(session, run, client)
            if place is None:
                continue
            if client == 'opencode':
                sources = _sources(place, [(_linux(session.get('directory')), session['started_at'])])
                servers.append((session, None if session['id'] in told else conversation, sources))
                continue
            folder = None
            if run is None:  # the one on screen, which after /new may not have called Istaryo yet
                if place not in workers:
                    workers[place] = _workers(place)
                folder = _leased(session, workers[place], _until(session))
            if folder is None and conversation:
                folder = _named(session, conversation, place)
            if folder:
                groks[session['id']] = _groks.get(folder) or _groks.setdefault(folder, _Grok(Path(folder)))
            else:
                unmatched.append((session, place))
        asking = {session['id'] for session, _ in unmatched}
        taken = {source.session.folder.name for source in groks.values()}
        taken |= {name for session_id, (source, name) in _shown.items() if isinstance(source, _Grok) and session_id not in asking}
        for session_id, conversation in _hooked([s for s, _ in unmatched], list(hooks), _until, taken).items():
            place = next(place for session, place in unmatched if session['id'] == session_id)
            if folder := _named({'id': session_id}, conversation, place):
                groks[session_id] = _groks.get(folder) or _groks.setdefault(folder, _Grok(Path(folder)))
        asked: list[_Source] = [*groks.values(), *{id(s): s for _, _, found in servers for s in found}.values()]
        waiting = [future for source in asked if (future := source.refresh())]
    reading = bool(waiting and wait(waiting, timeout=WAIT if patience is None else patience).not_done)
    with _lock:
        for session in sessions:
            source = groks.get(session['id'])
            if source and Path(source.path).is_file():
                kept[session['id']], _shown[session['id']] = source.path, (source, source.session.folder.name)
                if session['id'] in told and session.get('connected'):
                    _stand_for(session, source.session.folder.name)
                    session['remote_conversation'] = source.session.folder.name
                if session.get('transcript') != source.path and grok_sessions.talked_to(source.session.folder):
                    agent_activity.set_transcript(session['id'], source.path)
                    session['transcript'] = source.path
        return Found(kept, _opencode(servers, kept, told, now), reading)


def _told(client: str, conversation: str | None) -> bool:
    """Whether an interactive session's client named this conversation. A
    Dispatched OpenCode run's is Istaryo's own name for it."""
    return bool(conversation) and (client != 'opencode' or bool(opencode_sessions.SESSION_ID.match(conversation)))


def _stand_for(session: dict, conversation: str) -> None:
    """Have a running session's card go by the conversation it shows, where
    its server's record has the one that called last."""
    from .tasks import names
    from .tasks.sessions import CONVERSATION
    board = f'{CONVERSATION}{conversation}'
    if board != session.get('board_session'):
        session.update(board_session=board, agent_name=names.name_of(board, session.get('workspace')))
    _boards[session['id']] = board


def board_of(session_id: str) -> str | None:
    """The Board's name of the conversation a card shows; None where the
    session's client has told it none."""
    return _boards.get(session_id)


def boards_of(server: str) -> set[str]:
    """The same of every card a server's session has on Live."""
    return {board for session_id, board in list(_boards.items()) if session_id.partition('~')[0] == server}


def _exported(path: str) -> bool:
    return any(root in path.replace('\\', '/') for root in ('/grok_sessions/', '/opencode_sessions/')) and Path(path).is_file()


def _opencode(servers: list[tuple[dict, str | None, list[_OpenCode]]], kept: dict[str, str], told: set[str], now: float) -> list[dict]:
    """Each OpenCode server's conversation into ``kept``, those that are over
    into History, and the others that are under way as sessions."""
    from .agents_live import _until
    further: list[dict] = []
    taken: set[str] = set()
    for server, conversation, sources in sorted(servers, key=lambda one: (not one[0].get('connected'), -one[0]['started_at'])):
        served = [one for one in _served(server, sources, _until(server)) if one[0]['id'] not in taken]
        taken.update(session['id'] for session, *_ in served)
        if not served:
            continue
        before = _shown.get(server['id'], (None, ''))[1]
        at_work = [one for one in served if opencode_sessions.running(one[0])]
        main = next((one for one in at_work if one[0]['id'] == before), None) or (at_work or served)[0]
        if server.get('connected') or conversation:
            kept[server['id']], _shown[server['id']] = main[1], (main[2], main[0]['id'])
        if conversation:  # a Dispatched run has the one
            if server.get('transcript') != main[1]:
                agent_activity.set_transcript(server['id'], main[1])
            continue
        before_these = len(further)
        for session, path, source in served:
            name, last = session['id'], used(session)
            active = server.get('connected') and (opencode_sessions.running(session) or now - last < QUIET)
            # Even before its first MCP call, Live knows which conversation
            # the card shows. An idle card may already belong to History.
            if name == main[0]['id']:
                server['remote_conversation'] = name if active else None
            if not active:
                if _settled.get(name) != last:
                    agent_activity.record_served(name, server, started_at=max(server['started_at'], (session['created'] or 0) / 1000),
                                                 last_seen=last, transcript=path)
                    _settled[name] = last
            elif name != main[0]['id']:
                own = f"{server['id']}~{name}"
                kept[own], _shown[own] = path, (source, name)
                further.append({**server, 'id': own, 'board_session': f'process:{own}', 'agent_name': None, 'calls': 0, 'errors': 0,
                                'last_tool': None, 'started_at': (session['created'] or 0) / 1000, 'last_seen': last,
                                'remote_conversation': name})
        if not server.get('connected'):
            continue
        if server['id'] in told:
            for session in [server, *further[before_these:]]:
                _stand_for(session, _shown[session['id']][1])
        elif len(further) > before_these:  # a message to the server reaches whichever of them calls first
            for session in [server, *further[before_these:]]:
                session['served_by'] = server['id']
    return further


def name_of(session_id: str) -> str | None:
    """The client's own id of the conversation a session of Live's shows now."""
    return _shown.get(session_id, (None, None))[1]


def shown(session_id: str) -> str | None:
    """That conversation's export, brought up to date; None when Live has none."""
    source, name = _shown.get(session_id, (None, ''))
    if source is None:
        return None
    if future := source.refresh():
        wait([future], timeout=WAIT)
    path = source.path if isinstance(source, _Grok) else source.path_of(name)
    return path if path and Path(path).is_file() else None


def settle(now: float | None = None, patience: float = 5.0) -> None:
    """Let History know the conversations that are over, also those nobody
    looked at Live for while they ran."""
    from .tasks.sessions import conversation_id
    sessions = agent_activity.unsettled()
    if not sessions:
        return
    now = time.time() if now is None else now
    hooks = agent_activity.transcripts(since=min(s['started_at'] for s in sessions) - MATCH)
    found = find(sessions, now, hooks=hooks, patience=patience)
    for session in sessions:
        # Where a conversation was found, and where a Grok session or a Dispatched run names one, History reads its totals.
        conversation = conversation_id(session.get('board_session'))
        named = conversation and not (session['client'] == 'opencode' and _told('opencode', conversation))
        if not (session['connected'] or found.reading or session.get('transcript') or named):
            agent_activity.save_totals(session['id'], model=None, transcript=None, tokens=None)
