"""Live: who is working on what on this device right now (ADR 0233).

Joins what Imprint already has, without asking any model:

- the Imprint servers' session records (``agent_activity``): client, folder,
  workspace, whether the process runs, the agent's Board name, Claude Code's
  conversation id and the session's Imprint tool calls;
- the Board: the Task each session holds, its status, Stalling and Stale, and
  its last checkpoint; and paired devices' holders, which the Board syncs;
- the Dispatcher's runs: a Dispatched session's role (work, review, takeover);
- the tail of each session's own transcript (``live_transcripts``): model,
  tokens, the tool call in flight and the last few, and whether a turn runs.

Transcripts are found by the path the client's SessionStart or Stop hook
recorded, else by Claude Code's layout (folder and conversation id), else,
for Codex, by matching the folder and start time to a rollout, and for
Cursor to a transcript in its folder's ``agent-transcripts`` (ADR 0262).
Grok's and OpenCode's come from their databases (``live_stores``, ADR 0478).
A finished session matches only evidence from its own lifespan. They are
read only when Live is asked for, and only the bytes added since the last
read.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from pathlib import Path

from . import agent_activity, live_stores, live_transcripts

WAITING_MINUTES = 15      # after a turn ends, the agent waits for you this long, then counts as idle
RECENT_CALL = 60.0        # an Imprint call this recent is what a session without a transcript is doing
LONG_TOOL = 60.0          # a tool call without a result this long may be waiting for approval
MATCH = 300.0             # a transcript's first record comes within this many seconds of its Imprint server's start
RESCAN = 30.0             # a session without a transcript is looked for again after this long
PROBE = 10.0              # Cursor starts its Imprint server once to list its tools and stops it within a second
ROUNDING = 60.0           # a finished session's evidence may be timed this long after its end: a Cursor prompt's minute, clocks
_FOLDER = re.compile(r'[^A-Za-z0-9]')
_projects: dict[str, str] = {}
_found: dict[str, str] = {}        # session id → its transcript (a Cursor session's is reconsidered on every read)
_cursor_owners: dict[str, str] = {}  # hook conversation → session id
_looked: dict[str, float] = {}     # session id → when its transcript was last looked for
_firsts: dict[str, tuple[float | None, str | None]] = {}  # transcript → its first record's time and folder


def _project(directory: str | None) -> str:
    """The project a session's folder holds, named as the Board names it: a
    WSL folder by the path its client sees (ADR 0211)."""
    if not directory:
        return ''
    if directory not in _projects:
        try:
            from .projects import derive_project
            _, folder = _home(directory)
            _projects[directory] = derive_project(folder or directory) or ''
        except Exception:  # noqa: BLE001 - a folder Live cannot name shows without a project
            _projects[directory] = ''
    return _projects[directory]


def _client(name: str | None) -> str:
    from .tasks import client_id
    return client_id(name) or 'unknown'


# ── Finding a session's transcript ────────────────────────────────────

def _home(directory: str | None) -> tuple[str | None, str | None]:
    """The client's home folder, as this runtime reads it, and the session's
    folder as the client sees it. A WSL session served by a Windows runtime
    has a \\\\wsl.localhost folder: its home is the distribution's /home/<user>."""
    if not directory:
        return None, None
    if directory.startswith('\\\\'):
        from .wsl_paths import windows_to_linux
        located = windows_to_linux(directory)
        found = re.match(r'(/home/[^/]+|/root)(?=/|$)', located[1]) if located else None
        if not found:
            return None, None
        return f'\\\\wsl.localhost\\{located[0]}' + found.group(1).replace('/', '\\'), located[1]
    return str(Path.home()), directory


def _join(home: str, *parts: str) -> str:
    separator = '\\' if home.startswith('\\\\') else '/'
    return separator.join([home.rstrip('\\/'), *parts]) if separator == '\\' else str(Path(home, *parts))


def _claude_path(directory: str | None, conversation: str) -> str | None:
    home, folder = _home(directory)
    if not home:
        return None
    candidate = _join(home, '.claude', 'projects', _FOLDER.sub('-', folder), f'{conversation}.jsonl')
    return candidate if Path(candidate).is_file() else None


def _reader(client: str) -> str:
    """How a client's transcript is read: its own name, or ``claude``."""
    return client if client in ('codex', 'cursor', *live_stores.CLIENTS) else 'claude'


def _cursor_path(directory: str | None, conversation: str) -> str | None:
    """Where Cursor keeps a conversation's transcript, once its first turn has
    written it: ``~/.cursor/projects/<folder>/agent-transcripts/<id>/<id>.jsonl``."""
    from .transcripts import folder_name
    home, folder = _home(directory)
    if not home or not re.fullmatch(r'[A-Za-z0-9-]{1,80}', conversation or ''):
        return None
    candidate = _join(home, '.cursor', 'projects', folder_name(folder), 'agent-transcripts', conversation, f'{conversation}.jsonl')
    return candidate if Path(candidate).is_file() else None


def _cursor_first(path: str) -> float | None:
    """When a Cursor transcript's first prompt was sent, by its ``<timestamp>``
    (to the minute); Cursor's records carry no other time. Kept once its first
    prompt has been read whole: while that line is still being written, the
    file is read again next time."""
    if path not in _firsts:
        try:
            with open(path, encoding='utf-8', errors='replace') as handle:
                for number, line in enumerate(handle):
                    if number > 20:
                        break
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(record, dict) and record.get('role') == 'user':
                        _firsts[path] = (live_transcripts.prompt_time(json.dumps(record.get('message'), ensure_ascii=False)), None)
                        break
                else:
                    return None  # its first prompt is not written whole yet
        except OSError:
            return None
        _firsts.setdefault(path, (None, None))
    return _firsts[path][0]


def _stem(path: str) -> str:
    """A transcript's file name without ``.jsonl``: a Cursor conversation's id."""
    name = re.split(r'[\\/]', path)[-1]
    return name[:-6] if name.endswith('.jsonl') else name


def _first(path: str) -> tuple[float | None, str | None]:
    """When a transcript's first timestamped record was written, and the
    folder it names (Codex's session_meta). Read once per file."""
    if path not in _firsts:
        found: tuple[float | None, str | None] = (None, None)
        try:
            with open(path, encoding='utf-8', errors='replace') as handle:
                for number, line in enumerate(handle):
                    if number > 50:
                        break
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    payload = record.get('payload') if isinstance(record.get('payload'), dict) else {}
                    at = live_transcripts._timestamp(payload) or live_transcripts._timestamp(record)
                    if at is not None:
                        found = (at, payload.get('cwd') or record.get('cwd'))
                        break
        except OSError:
            return None, None  # unreadable now: try again next time
        _firsts[path] = found
    return _firsts[path]


def _candidates(client: str, directory: str | None, started: float) -> list[str]:
    """Transcripts this session's client may be writing: Claude Code's in the
    folder's projects entry, Codex's rollouts of the days around its start,
    Cursor's in its folder's agent-transcripts."""
    home, folder = _home(directory)
    if not home:
        return []
    try:
        if client == 'claude-code':
            paths = list(Path(_join(home, '.claude', 'projects', _FOLDER.sub('-', folder))).glob('*.jsonl'))
        elif client == 'cursor':
            from .transcripts import folder_name
            paths = list(Path(_join(home, '.cursor', 'projects', folder_name(folder), 'agent-transcripts')).glob('*/*.jsonl'))
        elif client == 'codex':
            root = Path(_join(home, '.codex', 'sessions'))
            days = {time.strftime('%Y/%m/%d', time.localtime(started + offset)) for offset in (-86400, 0)}
            paths = [path for day in days for path in (root / day).glob('rollout-*.jsonl')]
        else:
            return []
        return [str(path) for path in paths if path.stat().st_mtime >= started - MATCH]
    except OSError:
        return []


def _until(session: dict) -> float:
    """The latest time a session's evidence may carry: none while it runs; a
    finished session's ends with it, give or take :data:`ROUNDING`."""
    ended = session.get('ended_at')
    return float('inf') if ended is None or session.get('connected') else ended + ROUNDING


def _resolve(sessions: list[dict], recorded: dict[str, dict], hooks: list[dict], now: float, *,
             known: Iterable[dict] = (), taken: Iterable[str] = (), discover: bool = True) -> dict[str, str]:
    """Each session's transcript, one transcript per session: by Claude
    Code's conversation id, else the path its hook recorded, else the
    transcript whose first record is nearest the session's start (within
    :data:`MATCH`, and for a finished session no later than its end,
    :func:`_until`). Matches are kept; a session without one is looked for
    again after :data:`RESCAN`. Cursor sessions are matched apart and again
    on every call (:func:`_match_cursor`): ``known`` are the other Cursor
    sessions around them, which keep their own evidence though they are not
    matched here. Grok's and OpenCode's are ``live_stores``' to find.
    ``taken``: transcripts other sessions hold. With discovery
    off, use known paths and hook records without searching transcript
    directories (Needs you)."""
    from .tasks.sessions import conversation_id
    found: dict[str, str] = {}
    taken = set(taken)
    cursor = [s for s in sessions if _client(s.get('client')) == 'cursor']
    others = [s for s in sessions if _client(s.get('client')) not in ('cursor', *live_stores.CLIENTS)]
    for session in others:
        conversation = conversation_id(session.get('board_session'))
        path = _found.get(session['id'])
        if not path and conversation:
            path = recorded[conversation]['path'] if conversation in recorded else (
                _claude_path(session.get('directory'), conversation) if _client(session.get('client')) == 'claude-code' else None)
        if path in taken:
            _found.pop(session['id'], None)
        elif path:
            found[session['id']] = _found[session['id']] = path
    taken.update(found.values())
    pairs = []
    for session in others:
        if session['id'] in found:
            continue
        if discover and now - _looked.get(session['id'], 0) < RESCAN:
            continue
        client, started, until = _client(session.get('client')), session['started_at'], _until(session)
        options = [(abs(t['recorded_at'] - started), t['path']) for t in hooks
                   if t.get('client') == client and t.get('cwd') == session.get('directory') and t.get('path')
                   and t['recorded_at'] <= until]
        if discover:
            _, folder = _home(session.get('directory'))
            for path in _candidates(client, session.get('directory'), started):
                at, cwd = _first(path)
                if at is not None and at <= until and (client != 'codex' or cwd == folder):
                    options.append((abs(at - started), path))
            _looked[session['id']] = now
        pairs += [(distance, session['id'], path) for distance, path in options if distance <= MATCH]
    for distance, session_id, path in sorted(pairs):
        if session_id not in found and path not in taken:
            found[session_id] = path
            taken.add(path)
            if discover:
                _found[session_id] = path
                _looked.pop(session_id, None)
    if cursor or known:
        _match_cursor(cursor, [s for s in known if _client(s.get('client')) == 'cursor'], hooks, found, taken, now,
                      discover=discover)
    return found


def _probe(session: dict) -> bool:
    """Cursor first starts its Imprint server only to list its tools: a
    process that ended within :data:`PROBE` seconds without a call is no
    session (ADR 0262)."""
    return bool(session.get('ended_at') and session['ended_at'] - session['started_at'] < PROBE and not session.get('calls'))


def _match_cursor(sessions: list[dict], known: list[dict], hooks: list[dict], found: dict[str, str], taken: set[str],
                  now: float, *, discover: bool = True) -> None:
    """Cursor sessions to their transcripts, one to one (ADR 0262). Cursor
    passes its Imprint server no conversation id, and a session waits for the
    person's first prompt, so the match is by folder and time, without an
    upper bound while it runs, and a finished one's within its lifespan
    (:func:`_until`):

    1. The hook's record of each conversation's sessionStart comes first:
       each session pairs with its folder's record nearest its start (from
       :data:`MATCH` before it), a conversation whose transcript is not
       written yet included. ``known`` sessions take part, so a record stays
       with its own session after that one has ended. The pair is found
       once the transcript is; until then the session has no transcript
       and no other.
    2. Only a session paired with no record takes a transcript of its folder
       by its first prompt's time, and never one of a conversation the hook
       recorded, whose session is matched by that record. Only ``sessions``
       look; ``known`` ones keep what they took.

    Each call considers new hook evidence. A match by first prompt gives
    way to a hook record, and a closer new record can replace a session's
    current pair. A handshake alone cannot take another session's paired
    record. A process Cursor started only to list Imprint's tools takes none."""
    sessions = [s for s in sessions if not _probe(s)]
    targets = {s['id'] for s in sessions}
    everyone = sessions + [s for s in known if s['id'] not in targets and not _probe(s)]
    rows = {t['conversation']: t for t in hooks if t.get('client') == 'cursor' and t.get('conversation')}
    options = [(abs(t['recorded_at'] - s['started_at']), s['id'], conversation)
               for s in everyone for conversation, t in rows.items()
               if t.get('cwd') == s.get('directory') and s['started_at'] - MATCH <= t['recorded_at'] <= _until(s)]
    owners = {conversation: session_id for _, session_id, conversation in options
              if _cursor_owners.get(conversation) == session_id}
    paired: dict[str, str] = {}
    used: set[str] = set()
    for _, session_id, conversation in sorted(options):
        if conversation in owners and owners[conversation] != session_id:
            continue
        if session_id not in paired and conversation not in used:
            paired[session_id] = conversation
            used.add(conversation)
    for conversation in rows:
        _cursor_owners.pop(conversation, None)
    _cursor_owners.update((conversation, session_id) for session_id, conversation in paired.items())

    def keep(session_id: str, path: str | None) -> bool:
        if not path or path in taken:
            _found.pop(session_id, None)
            return False
        _found[session_id] = path
        taken.add(path)
        if session_id in targets:
            found[session_id] = path
            _looked.pop(session_id, None)
        return True

    for session_id, conversation in paired.items():
        t = rows[conversation]
        keep(session_id, t.get('path') or _cursor_path(t.get('cwd'), conversation))
    looking = []
    for session in everyone:
        if session['id'] in paired:
            continue
        path = _found.get(session['id'])  # taken by its first prompt, while no record names its conversation
        if path and (_stem(path) in rows or
                     (not session['connected'] and (_cursor_first(path) or float('inf')) > _until(session))):
            path = None
        if not keep(session['id'], path) and session['id'] in targets:
            looking.append(session)
    if not discover:
        return
    pairs = []
    for session in looking:
        if now - _looked.get(session['id'], 0) < RESCAN:
            continue
        started, until = session['started_at'], _until(session)
        for path in _candidates('cursor', session.get('directory'), started):
            if path in taken or _stem(path) in rows:
                continue
            at = _cursor_first(path)
            if at is not None and started - MATCH <= at <= until:
                pairs.append((abs(at - started), session['id'], path))
        _looked[session['id']] = now
    for _, session_id, path in sorted(pairs):
        if session_id not in found and path not in taken:
            keep(session_id, path)


def transcript_for(session_id: str) -> tuple[str, str] | None:
    """The transcript of a running session on this device and how to read it
    (:func:`_reader`), for its conversation panel (ADRs 0244, 0276); None
    while none is found."""
    stored = live_stores.shown(session_id)
    if not stored and session_id not in _found:
        live()  # finds and keeps every running session's transcript
        stored = live_stores.shown(session_id)
    path = stored or _found.get(session_id)
    if not path:
        return None
    server = session_id.partition('~')[0]  # an OpenCode server's further conversation (live_stores)
    session = next((s for s in agent_activity.connected_sessions() if s['id'] == server), None)
    if session is None:
        return None
    return path, _reader(_client(session.get('client')))


def conversation(session_id: str, *, after: int | None = None, before: int | None = None) -> dict:
    """What the conversation panel shows for a session on this device (ADR 0244):
    redacted transcript pages and the person's messages. Raises ``OSError`` when
    the transcript file cannot be read. The live link's ``trail`` op answers with
    the same shape (ADR 0251)."""
    from . import agent_conversation, agent_messages, config, permission_prompts
    from .dispatch import store
    found = transcript_for(session_id)
    board_session = agent_messages.board_session_of(session_id, running=False)
    sent = agent_messages.messages(board_session) if board_session else []
    remote_actions = permission_prompts.remote_answers(config.get_data_dir(), session_id)
    if board_session:
        remote_actions.extend({'id': f"stop:{run['id']}", 'kind': 'notice', 'at': run['ended_at'],
                               'text': f"Stop requested from {run['stop_reason'].removeprefix(store.REMOTE_STOP_PREFIX)}"}
                              for run in store.remote_stops(board_session))
    audit = {'remote_actions': remote_actions} if remote_actions else {}
    if found is None:
        return {'client': None, 'entries': [], 'start': 0, 'next': 0, 'size': 0, 'more_before': False,
                'messages': sent, 'transcript': False, **audit}
    path, client = found
    part = agent_conversation.read(path, client, after=after, before=before)
    raw = part.pop('raw')
    shown = agent_conversation.seen(raw, sent) if client != 'cursor' else []
    if shown:
        agent_messages.mark_seen(shown)
        sent = agent_messages.messages(board_session)
    # A panel starts over when this changes: Grok's /new and OpenCode's server go on with another conversation.
    name = live_stores.name_of(session_id)
    which = {'conversation': name} if name else {}
    return {**part, **which, 'client': client, 'messages': sent, 'transcript': True, **audit}


# ── What a session is doing ───────────────────────────────────────────

def _imprint_activity(tool: str | None) -> dict:
    action = live_transcripts.classify(f'mcp__imprint__{tool}', None) if tool else {}
    return {'kind': action.get('kind', 'imprint'), 'label': action.get('label', 'Using Istaryo'), 'detail': action.get('detail', '')}


ANSWER_HINTS = {'choice': 'Answer it in its terminal', 'permission': 'May be waiting for your permission in its terminal',
                'question': 'Asked you something'}
PROMPT_FIELDS = ('id', 'tool', 'kind', 'description', 'preview', 'questions', 'suggestions', 'created_at', 'expires_at',
                 'answered', 'answered_from', 'client', 'terminal_allow', 'hosted', 'project', 'allowlist', 'always', 'options')


def prompts() -> list[dict]:
    """Claude Code's permission prompts and questions waiting on this
    device, as its PermissionRequest hook recorded them (ADR 0249), with
    Cursor CLI's (ADR 0277), Codex's (ADR 0515) and those of the sessions
    this device hosts (ADR 0281); those whose hook or server has gone are
    dropped. A hosted one
    matches no session's card: Live shows it on its hosted session's row."""
    from . import config, permission_prompts, processes
    try:
        return permission_prompts.pending(config.get_data_dir(), alive=processes.is_alive)
    except Exception:  # noqa: BLE001 - Live shows the agents without their prompts rather than nothing
        return []


def _same_path(one: str | None, other: str | None) -> bool:
    return bool(one and other) and one.replace('\\', '/').casefold() == other.replace('\\', '/').casefold()


def _prompt_view(prompt: dict) -> dict:
    return {key: prompt.get(key) for key in PROMPT_FIELDS}


def _prompted(current: dict, prompt: dict) -> tuple[str, dict]:
    """The session waits for the person's answer to a prompt its client
    shows (ADR 0249): exactly, so the dashboard can answer it."""
    if prompt['kind'] == 'question':
        questions = prompt.get('questions') or []
        question = questions[0]['question'] if questions else 'It asks you to choose.'
        state, doing = _needs_answer({**current, 'options': [o['label'] for q in questions[:1] for o in q['options']]},
                                     prompt['created_at'], 'choice', question)
    else:
        said = prompt.get('description') or prompt.get('preview') or prompt['tool']
        state, doing = _needs_answer(current, prompt['created_at'], 'permission', f"{prompt['tool']}: {said}")
        doing['label'] = 'Asks your permission'
    # Cursor's gate takes no approval from a hook: Deny here, Allow in its terminal (ADR 0277).
    hint = 'Deny it here, or allow it in its terminal' if prompt.get('terminal_allow') else 'Answer it here or in its terminal'
    if prompt.get('client') == 'codex':  # Codex asks in its terminal only once its hook stops waiting (ADR 0515)
        hint = 'Allow or deny it here; its terminal asks once this closes'
    if prompt.get('hosted'):
        hint = 'Answer it here'
    doing.update(hint=hint, prompt=_prompt_view(prompt), long=False)
    return state, doing



def _needs_answer(current: dict, since: float, rule: str, question: str | None) -> tuple[str, dict]:
    """The session waits for the person's answer, by one of ADR 0246's rules."""
    labels = {'choice': 'Asks you to choose', 'permission': 'May need your permission', 'question': 'Asked you something'}
    return 'needs_answer', {**{k: current.get(k) for k in ('kind', 'label', 'detail')}, 'label': labels[rule],
                            'since': since, 'long': rule == 'permission', 'rule': rule, 'hint': ANSWER_HINTS[rule],
                            'question': question, 'options': current.get('options') or []}


def activity(state: live_transcripts.State | None, session: dict, now: float) -> tuple[str, dict]:
    """``(state, activity)``: needs_answer, working, waiting or idle, and
    what it is doing.

    From the transcript when there is one, a session needs the person's
    answer (ADR 0246) when a choice question is pending, when a tool call the
    client usually asks to approve has had no result for :data:`LONG_TOOL`,
    or when its turn ended on a question. Otherwise the newest tool call in
    flight, else Thinking while a turn runs, else Waiting for you for
    :data:`WAITING_MINUTES` after a turn ends, then Idle. Without a
    transcript, a recent Imprint call, else Idle since the session was last
    seen."""
    if state is not None and (state.turn_changed or state.last_at):
        running = sorted(state.pending.values(), key=lambda a: a.get('at') or 0, reverse=True)
        if running:
            current = running[0]
            since = current.get('at') or state.last_at or now
            if current['kind'] == 'asking':
                return _needs_answer(current, since, 'choice', current.get('question') or 'It asks you to choose.')
            # OpenCode runs commands and edits without asking unless the person set it otherwise.
            if current.get('tool') in live_transcripts.APPROVAL_TOOLS and now - since > LONG_TOOL and state.client != 'opencode':
                said = f"{current['label']}: {current['detail']}" if current.get('detail') else current['label']
                return _needs_answer(current, since, 'permission', said)
            return 'working', {**current, 'since': since, 'long': now - since > LONG_TOOL}
        if state.turn_running:
            return 'working', {'kind': 'thinking', 'label': 'Thinking', 'detail': '',
                               'since': state.last_at or state.turn_changed or now, 'long': False}
        ended = state.turn_changed or state.last_at or now
        question = live_transcripts.ending_question(state.last_text)
        if question:
            return _needs_answer({'kind': 'asking', 'detail': ''}, ended, 'question', question)
        if now - ended <= WAITING_MINUTES * 60:
            return 'waiting', {'kind': 'waiting', 'label': 'Waiting for you', 'detail': '', 'since': ended, 'long': False}
        return 'idle', {'kind': 'idle', 'label': 'Idle', 'detail': '', 'since': ended, 'long': False}
    last_call = session.get('last_call_at')
    if last_call and now - last_call <= RECENT_CALL:
        return 'working', {**_imprint_activity(session.get('last_tool')), 'since': last_call, 'long': False}
    since = last_call or session.get('last_seen') or session.get('started_at') or now
    return 'idle', {'kind': 'idle', 'label': 'Idle', 'detail': '', 'since': since, 'long': False}


TOKENLESS = {'cursor'}     # clients whose transcripts record no model and no tokens (ADR 0262)


def _within(at: float | None, low: float, high: float) -> float | None:
    return None if at is None else min(max(at, low), high)


def _bounded(doing: dict, actions: list[dict], session: dict, now: float) -> None:
    """Keep a Cursor card's times within its session: its records are timed
    by when they were read, and a resumed conversation's by an earlier
    session (ADR 0262)."""
    low = min(session['started_at'], now)
    doing['since'] = _within(doing.get('since'), low, now)
    for action in actions:
        action['at'] = _within(action.get('at'), low, now)


# ── The Board and the Dispatcher ──────────────────────────────────────

def _boards(workspaces: set[str]) -> dict[str, list[dict]]:
    from . import tasks
    found = {}
    for workspace in workspaces:
        try:
            found[workspace] = [t for t in tasks.listing(workspace=workspace) if t.get('holder')]
        except (ValueError, LookupError, OSError):
            found[workspace] = []
    return found


def _runs() -> list[dict]:
    from .dispatch import store
    if not store._db_path().exists():
        return []
    try:
        return store.unfinished()
    except Exception:  # noqa: BLE001 - Live shows sessions without their role rather than nothing
        return []


_ROLES = {'work': 'working', 'review': 'reviewing', 'takeover': 'taking-over', 'refine': 'refining'}


def _task(held: dict | None, run: dict | None) -> dict | None:
    if not held:
        return None
    checkpoint = held.get('last_checkpoint') or {}
    role = _ROLES.get((run or {}).get('role') or '', 'reviewing' if held['status'] == 'review' else 'working')
    return {'id': held['id'], 'title': held['title'], 'status': held['status'], 'role': role,
            'stalling': bool(held.get('stalling')), 'next': checkpoint.get('next') or None,
            'checkpoint_at': checkpoint.get('at')}


# ── Live ──────────────────────────────────────────────────────────────

def _calls(session_ids: list[str]) -> dict[str, float]:
    """When each session last called Imprint."""
    if not session_ids:
        return {}
    try:
        with agent_activity.connection() as conn:
            rows = conn.execute(f"SELECT session_id, MAX(started_at) AS at FROM agent_calls WHERE session_id IN "
                                f"({','.join('?' * len(session_ids))}) GROUP BY session_id", session_ids).fetchall()
    except Exception:  # noqa: BLE001
        return {}
    return {row['session_id']: row['at'] for row in rows}


def _today(now: float, *, earliest: float | None = None) -> tuple[float, list[dict], list[dict]]:
    """The hook matching cutoff, today's sessions as Live shows them, one per
    conversation, and ended Cursor sessions whose hook records are still
    considered for matching (ADR 0262)."""
    day_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    matching_since = min(day_start, earliest) - 86400 if earliest is not None else day_start - 86400
    ended = []
    # One card per conversation: a client that restarted its Imprint server keeps its newest process.
    newest: dict[str, dict] = {}
    for session in agent_activity.connected_sessions(seen_since=matching_since - ROUNDING):
        # A hosted session's MCP bridge and its History row are not Live cards of
        # their own: the hosted session's stream card is (ADR 0283).
        if session.get('hosted_run') or agent_activity.is_hosted(session):
            continue
        if not session['connected']:
            if _client(session.get('client')) in TOKENLESS:
                ended.append(session)
                continue
            if session['last_seen'] < day_start:
                continue
        key = session.get('board_session') or session['id']
        if key not in newest or session['last_seen'] > newest[key]['last_seen']:
            newest[key] = session
    shown = []
    for session in newest.values():
        # A session that never used the Board would claim as its process (tasks_tool.session).
        session['board_session'] = session.get('board_session') or f"process:{session['id']}"
        shown.append(session)
    return matching_since, shown, ended


def _paths(sessions: list[dict], ended: list[dict], hooks: list[dict], now: float, *,
           discover: bool = True) -> dict[str, str]:
    """The transcripts of ``sessions``, as Live finds them (:func:`_resolve`).
    With discovery off, reuse known matches and identified paths only."""
    from .tasks.sessions import conversation_id
    conversations = [c for c in (conversation_id(s.get('board_session')) for s in sessions) if c]
    recorded = {t['conversation']: t for t in agent_activity.transcripts(conversations)}
    return _resolve(sessions, recorded, hooks, now, known=ended, discover=discover)


def live(now: float | None = None, *, tokens: bool = True) -> dict:
    """This device's running agents, paired devices' Board holders, counts and today's tokens.
    Without ``tokens`` (who waits for the person, for the orb)
    sessions that ended today are left out: their transcripts are found and
    read only to count today's tokens, which then stay empty."""
    from .page_reading import page_reading
    with page_reading():
        return _live_report(now, tokens=tokens, answers_only=False)


def answer_report(now: float | None = None) -> dict:
    """Needs-you answers from pending prompts and the tails of known transcripts.

    Reuse Live's session-to-transcript matches and the paths the clients
    identify. Only Live searches transcript directories for unknown paths.
    """
    return _live_report(now, tokens=False, answers_only=True)


def _live_report(now: float | None, *, tokens: bool, answers_only: bool) -> dict:
    now = now if now is not None else time.time()
    from .tasks import actors
    from .tasks.sessions import conversation_id
    matching_since, sessions, ended = _today(now)
    if not answers_only:
        ids = {s['id'] for s in (*sessions, *ended)}
        for cache in (_found, _looked):
            for key in [k for k in list(cache) if k not in ids]:  # History may match at the same time
                cache.pop(key, None)
        for conversation, owner in list(_cursor_owners.items()):
            if owner not in ids:
                _cursor_owners.pop(conversation, None)
        if len(_firsts) > 5000:
            _firsts.clear()
    if not tokens:
        sessions = [s for s in sessions if s['connected']]
    calls = {} if answers_only else _calls([s['id'] for s in sessions])
    waiting_prompts = prompts()
    matched: set[str] = set()
    hooks = agent_activity.transcripts(since=matching_since)
    paths = _paths(sessions, ended, hooks, now, discover=not answers_only)
    stored = live_stores.find(sessions, now, hooks=hooks, runs=_runs)
    paths.update(stored.paths)
    sessions += stored.further
    for session in sessions:
        session['last_call_at'] = calls.get(session['id'])
    workspaces = {s['workspace'] for s in sessions if s.get('workspace')} | {_active_workspace()}
    boards = {} if answers_only else _boards(workspaces)
    held = {t['holder'].get('session'): t for tasks_ in boards.values() for t in tasks_}
    runs = [] if answers_only else _runs()
    from . import agent_messages
    sent = {} if answers_only else agent_messages.recent([s['board_session'] for s in sessions])
    today = time.strftime('%Y-%m-%d', time.localtime(now))
    agents, day_tokens, counted = [], {}, set()
    for session in sessions:
        client = _client(session.get('client'))
        path = paths.get(session['id'])
        conversation = conversation_id(session.get('board_session'))
        # Its client's own prompts, recorded by the PermissionRequest hook, come first (ADR 0249);
        # a Cursor call names its conversation, which is its transcript's name (ADR 0277).
        own = [p for p in waiting_prompts if session['connected'] and p['id'] not in matched and not p.get('hosted')
               and ((conversation and p.get('session') == conversation) or _same_path(p.get('transcript'), path)
                    or (client == 'cursor' and p.get('client') == 'cursor' and path and _stem(path) == p.get('session')))]
        matched.update(p['id'] for p in own)
        state = live_transcripts.read(path, _reader(client)) if path and not (answers_only and own) else None
        if state is not None and tokens and client not in TOKENLESS and path not in counted:
            counted.add(path)  # an OpenCode conversation used again is in History and here
            totals = day_tokens.setdefault(client, {'new_input': 0, 'cached_input': 0, 'output': 0})
            for key, value in state.day_tokens(today).items():
                totals[key] += value
        if not session['connected']:
            continue  # ended today: counted in today's tokens only
        status, doing = activity(state, session, now)
        actions = state.actions(now) if state and not answers_only else []
        if client == 'cursor':
            _bounded(doing, actions, session, now)
        if own:
            status, doing = _prompted(doing, own[0])
        if answers_only and status != 'needs_answer':
            continue
        agent = {
            'id': session['id'], 'board_session': session.get('board_session'), 'name': session.get('agent_name'),
            'client': client, 'project': _project(session.get('directory')), 'workspace': session.get('workspace'),
            'state': status, 'activity': doing,
            # What it waits for the person to answer, for Needs you (ADRs 0241, 0246).
            'question': doing.get('question') if status == 'needs_answer' else None,
            'since': doing.get('since') if status == 'needs_answer' else None,
            'prompts': [_prompt_view(p) for p in own],
            # One of several conversations open with one OpenCode server before any called it: a message would reach any of them.
            **({'served_by': session['served_by']} if session.get('served_by') else {}),
        }
        if answers_only:
            agents.append(agent)
            continue
        run = next((r for r in runs if (conversation and r.get('conversation') == conversation)
                    or (r.get('session') and r.get('session') == session.get('board_session'))), None)
        agents.append({
            **agent, 'client_version': session.get('client_version'),
            'model': state.model if state else None, 'directory': session.get('directory'),
            'pid': session.get('pid'), 'started_at': session['started_at'], 'last_seen': session['last_seen'],
            'task': _task(held.get(session.get('board_session')), run),
            'dispatched': {'run': run['id'], 'role': run.get('role')} if run else None,
            'actions': actions,
            'tokens': state.tokens() if state and client not in TOKENLESS else None, 'transcript': path is not None,
            'last_call_at': session.get('last_call_at'),
            # The person's last messages to it, with how far each got (ADR 0245).
            'messages': [{key: m[key] for key in ('id', 'text', 'sent_at', 'state', 'via', 'delivered_at', 'note', 'task')}
                         for m in sent.get(session['board_session'], [])],
        })
    # Hosted sessions: Live cards from Imprint's stream record, not from
    # transcript matching (ADR 0283). Their MCP bridges were left out above.
    try:
        from . import hosted
        hosted_cards = hosted.cards(now)
        for card in hosted_cards:
            own = [p for p in waiting_prompts if p.get('hosted') == card['id']]
            if own:
                state, doing = _prompted(card['activity'], own[0])
                card.update(state=state, activity=doing, question=doing['question'], since=doing['since'],
                            prompts=[_prompt_view(p) for p in own])
                matched.update(p['id'] for p in own)
        agents.extend(card for card in hosted_cards if not answers_only or card['state'] == 'needs_answer')
    except Exception:  # noqa: BLE001 - Live shows terminal sessions rather than nothing
        pass
    # Prompts of sessions Live does not show (no Imprint server of theirs runs), for Needs you.
    unmatched = [dict(_prompt_view(p), session=p.get('session'), cwd=p.get('cwd'))
                 for p in waiting_prompts if p['id'] not in matched]
    order = {'needs_answer': 0, 'waiting': 1, 'working': 2, 'idle': 3}
    agents.sort(key=lambda a: (a['project'] or '~', order[a['state']], -(a['activity'].get('since') or 0)))
    if answers_only:
        bare = [agent for agent in agents if 'task' not in agent]  # hosted cards come with theirs
        if bare:
            held = {t['holder'].get('session'): t for tasks_ in _boards(workspaces).values() for t in tasks_}
            for agent in bare:
                agent['task'] = _task(held.get(agent.get('board_session')), None)
        return {'agents': agents, 'prompts': unmatched}
    from . import remote_control
    remote_control.attach(agents, {s['id']: s['remote_conversation'] for s in sessions if 'remote_conversation' in s})
    device = actors._device()
    others = [{'name': t['holder'].get('name'), 'client': t['holder'].get('client'), 'device': t['holder'].get('device'),
               'task': t['id'], 'title': t['title'], 'project': t['project'], 'status': t['status'],
               'next': (t.get('last_checkpoint') or {}).get('next'), 'progress_at': t['holder'].get('progress_at'),
               'stalling': bool(t.get('stalling'))}
              for tasks_ in boards.values() for t in tasks_ if t['holder'].get('device') not in (device, None)]
    counts = {state: sum(1 for a in agents if a['state'] == state) for state in order}
    return {'now': now, 'device': device, 'agents': agents, 'others': others, 'prompts': unmatched,
            'counts': {**counts, 'others': len(others)},
            'today': [{'client': client, **totals} for client, totals in sorted(day_tokens.items())]}


# ── Paired devices' agents (ADR 0251) ─────────────────────────────

_ROLE_NAMES = frozenset(_ROLES.values())
_STATE_ORDER = ('needs_answer', 'waiting', 'working', 'idle')
REPORT_FRESH = 30.0  # seconds a linked device's last push shows its agents; it pushes every 3 while watched


def with_devices(report: dict, peers: list[dict] | None = None, now: float | None = None) -> dict:
    """Live's report with ``devices``: each device this one keeps a live link
    with (ADR 0251), online or not, with its name, when it was last heard and
    the agents of its last pushed report, in Live's own shape. A device whose
    report has not come yet or is older than REPORT_FRESH, or that is
    offline, has none.

    A Board holder the device's report shows as an agent leaves ``others``,
    where the rest stay: those of offline, unlinked or not yet reported
    devices, and those in workspaces the link does not share.
    ``counts.others`` counts both, as the "on other devices" chip does."""
    if peers is None:
        from . import live_link
        peers = live_link.peers()
    now = time.time() if now is None else now
    devices = []
    for peer in peers:
        fingerprint = peer.get('fingerprint')
        if not isinstance(fingerprint, str) or not fingerprint:
            continue
        pushed, at = peer.get('report') if peer.get('online') else None, _number(peer.get('report_at'))
        pushed = pushed if isinstance(pushed, dict) and at is not None and now - at < REPORT_FRESH else None
        agents = [a for a in (_remote_agent(one) for one in (pushed or {}).get('agents') or []) if a is not None]
        devices.append({
            'fingerprint': fingerprint, 'name': _short(peer.get('name'), 128) or fingerprint,
            'online': bool(peer.get('online')), 'since': _number(peer.get('since')), 'seen_at': _number(peer.get('seen_at')),
            'answer_workspaces': peer.get('answer_workspaces', []) if peer.get('online') else [],
            'report_at': at if pushed is not None else None,
            'agents': agents, 'counts': {state: sum(1 for a in agents if a['state'] == state) for state in _STATE_ORDER},
            'truncated': pushed.get('truncated') if pushed is not None and _count(pushed.get('truncated')) else 0,
            'error': _short(peer.get('error'), 240) or None,
        })
    devices.sort(key=lambda d: (d['name'].lower(), d['fingerprint']))
    shown = {(d['fingerprint'], a['task']['id']) for d in devices for a in d['agents'] if a['task']}
    others = [o for o in report.get('others') or [] if (o.get('device'), o.get('task')) not in shown]
    remote = sum(len(d['agents']) for d in devices)
    return {**report, 'others': others, 'devices': devices,
            'counts': {**report.get('counts', {}), 'others': len(others) + remote}}



def _number(value) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _short(value, limit: int = 2000) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _texts(value, limit: int = 40) -> list[str]:
    return [v[:300] for v in value[:limit] if isinstance(v, str)] if isinstance(value, list) else []


def _records(value, limit: int = 50) -> list[dict]:
    return [v for v in value[:limit] if isinstance(v, dict)] if isinstance(value, list) else []


def _remote_agent(agent) -> dict | None:
    """One agent of a linked device's report, as far as Live can show it.
    Another release may send fields this one does not know or lacks some:
    an agent without an id, a known state or an activity is left out, and a
    field of another type is emptied, so another device never breaks the page."""
    if not isinstance(agent, dict) or not isinstance(agent.get('id'), str) or not 0 < len(agent['id']) <= 200:
        return None
    activity = agent.get('activity')
    if agent.get('state') not in _STATE_ORDER or not isinstance(activity, dict) or _number(activity.get('since')) is None:
        return None
    since = activity['since']
    doing = {**activity, 'kind': _short(activity.get('kind'), 40) or 'other',
             'label': _short(activity.get('label'), 300) or 'Working', 'detail': _short(activity.get('detail'), 2000) or '',
             'long': activity.get('long') is True}
    if 'options' in activity:
        doing['options'] = _texts(activity['options'])
    for key in ('question', 'hint', 'rule'):
        if key in activity:
            doing[key] = _short(activity[key], 2000)
    if not isinstance(doing.get('prompt'), dict):
        doing.pop('prompt', None)
    task = agent.get('task')
    if not (isinstance(task, dict) and isinstance(task.get('id'), str) and isinstance(task.get('title'), str)
            and isinstance(task.get('role'), str) and task['role'] in _ROLE_NAMES):
        task = None
    else:
        task = {**task, 'next': _short(task.get('next')), 'stalling': task.get('stalling') is True}
    actions = [{**a, 'kind': _short(a.get('kind'), 40) or 'other', 'label': _short(a.get('label'), 300) or '',
                'detail': _short(a.get('detail')) or '', 'at': _number(a.get('at')), 'running': a.get('running') is True}
               for a in _records(agent.get('actions'), 10)]
    tokens = agent.get('tokens')
    if isinstance(tokens, dict) and all(_number(tokens.get(k)) is not None
                                        for k in ('context', 'new_input', 'cached_input', 'output', 'thinking')):
        tokens = {**tokens, 'window': _number(tokens.get('window')) or None, 'cache_share': _number(tokens.get('cache_share')),
                  'partial': tokens.get('partial') is True, 'rate_limit': None}  # the rate limit is the other account's
    else:
        tokens = None
    messages = [m for m in _records(agent.get('messages'))
                if isinstance(m.get('id'), str) and isinstance(m.get('text'), str) and _number(m.get('sent_at')) is not None]
    dispatched = agent.get('dispatched')
    started = _number(agent.get('started_at'))
    return {**agent,
            'name': _short(agent.get('name'), 64), 'client': _short(agent.get('client'), 40) or 'unknown',
            'model': _short(agent.get('model'), 120), 'directory': _short(agent.get('directory'), 1000),
            'project': _short(agent.get('project'), 200) or '', 'started_at': since if started is None else started,
            'activity': doing, 'question': _short(agent.get('question')), 'task': task,
            'dispatched': dispatched if isinstance(dispatched, dict) else None, 'actions': actions, 'tokens': tokens,
            'transcript': agent.get('transcript') is not False, 'messages': messages,
            'prompts': _records(agent.get('prompts'))}


def waiting(now: float | None = None, *, report: dict | None = None) -> dict:
    """The agents waiting for you, by Live's rules: ``{count, agents}``,
    each with its name, client, project, Task and since when (ADR 0232);
    those that need your answer first, with what they ask (ADR 0246).
    ``report``: Live's report when the caller has just read it."""
    report = live(now, tokens=False) if report is None else report
    found = [{'id': a['id'], 'name': a['name'], 'client': a['client'], 'project': a['project'],
              'task': {'id': a['task']['id'], 'title': a['task']['title']} if a['task'] else None,
              'since': a['activity']['since'], 'question': a.get('question'),
              'prompts': len(a.get('prompts') or [])}
             for a in report['agents'] if a['state'] in ('needs_answer', 'waiting')]
    return {'count': len(found), 'agents': found}


# ── History ───────────────────────────────────────────────────────────

HISTORY_TOTALS = 5        # finished sessions whose transcripts one History request may read for totals


def _source_key(path: str | None, conversation: str | None) -> str | None:
    """The source a learned conversation is stored under, as learning keys it
    (``cli_conversations.identify``)."""
    if path:
        from . import transcripts
        try:
            session = transcripts.session(path)
        except OSError:
            session = None
        return f"conversation/{session or Path(path.replace(chr(92), '/')).stem[:8]}"
    return f"conversation/{conversation[:8]}" if conversation else None


def _dispatch_runs(conversations: list[str], boards: list[str]) -> list[dict]:
    from .dispatch import store
    if not store._db_path().exists() or not (conversations or boards):
        return []
    from contextlib import closing
    try:
        with closing(store._connect()) as conn:
            return [dict(row) for row in conn.execute(
                f"SELECT {store._LISTED} FROM runs WHERE conversation IN ({','.join('?' * len(conversations)) or 'NULL'})"
                f" OR session IN ({','.join('?' * len(boards)) or 'NULL'}) ORDER BY started_at DESC", [*conversations, *boards])]
    except Exception:  # noqa: BLE001 - History shows sessions without their outcome rather than nothing
        return []


def history(sessions: list[dict], now: float | None = None) -> list[dict]:
    """History's sessions with what Live knows (ADR 0233): the project, the
    Tasks each claimed, a Dispatched run's outcome, the model and token
    totals, and its conversation in Imprint once learned. A finished
    session's totals are read from its transcript the first time it is
    shown, at most :data:`HISTORY_TOTALS` a request, and saved on it, so
    they are never read again; one without a transcript keeps none. Its
    transcript is matched only to evidence from its own lifespan, after
    the running sessions' transcripts are found as Live finds them, so a
    running session's is never saved on it (ADR 0262)."""
    from . import source_snapshots, tasks
    from .hosted import sessions as hosted_sessions
    from .tasks.sessions import conversation_id
    now = now if now is not None else time.time()
    boards = {s['id']: s.get('board_session') or f"process:{s['id']}" for s in sessions}
    by_workspace: dict[str, list[str]] = {}
    for session in sessions:
        by_workspace.setdefault(session.get('workspace') or _active_workspace(), []).append(boards[session['id']])
    claims: dict[str, list[str]] = {}
    for workspace, names in by_workspace.items():
        try:
            claims.update(tasks.claimed_by(names, workspace=workspace))
        except (ValueError, LookupError, OSError):
            pass
    conversations = {s['id']: conversation_id(boards[s['id']]) for s in sessions}
    runs = _dispatch_runs([c for c in conversations.values() if c], list(boards.values()))
    # A hosted session has no transcript to read them from: its model is the one the person chose.
    pending = [s for s in sessions if not s.get('connected') and s.get('totals_at') is None
               and not agent_activity.is_hosted(s)][:HISTORY_TOTALS]
    if pending:
        ids = {s['id'] for s in pending}
        # The running sessions' transcripts first, as Live finds them: they stay theirs.
        matching_since, today, ended = _today(now, earliest=min(s['started_at'] for s in pending))
        active = [s for s in today if s['connected']]
        hooks = agent_activity.transcripts(since=matching_since)
        for session in active:
            _looked.pop(session['id'], None)
        running = {**_paths(active, ended, hooks, now), **live_stores.find(active, now, hooks=hooks, runs=_runs).paths}
        # Cursor's running sessions participate in the next pass as known owners.
        taken = {running[s['id']] for s in active if s['id'] in running and _client(s.get('client')) != 'cursor'}
        reserved = set(running.values())
        known = [s for s in (*active, *ended) if s['id'] not in ids and _client(s.get('client')) == 'cursor']
        recorded = {t['conversation']: t for t in agent_activity.transcripts([c for c in (conversations[s['id']] for s in pending) if c])}
        for session in pending:
            session['board_session'] = boards[session['id']]
            _looked.pop(session['id'], None)  # its totals are saved once: look for its transcript now
            if _client(session.get('client')) != 'cursor' and not conversations[session['id']]:
                _found.pop(session['id'], None)  # recheck inferred evidence against its end and the active reservations
        paths = {**_resolve(pending, recorded, hooks, now, known=known, taken=taken),
                 **live_stores.find(pending, now, hooks=hooks, patience=5.0).paths}
        for session in pending:
            path = paths.get(session['id'])
            client = _client(session.get('client'))
            # An OpenCode conversation that is over may still be the one its server shows (live_stores).
            state = live_transcripts.summarize(path, _reader(client)) if path and (path not in reserved or session.get('served_by')) else None
            figures = state.tokens() if state and client not in TOKENLESS else None
            agent_activity.save_totals(session['id'], model=state.model if state else None, transcript=path if state else None,
                                       tokens=figures)
            session.update(model=state.model if state else None, transcript=path if state else None, totals_at=now,
                           tokens_new=(figures or {}).get('new_input'), tokens_cached=(figures or {}).get('cached_input'),
                           tokens_out=(figures or {}).get('output'))
    keys = {}
    for s in sessions:
        if agent_activity.is_hosted(s):
            from .hosted import learn as hosted_learn
            keys[s['id']] = hosted_learn.source_key(s.get('hosted_id') or s['id'])
        else:
            keys[s['id']] = _source_key(s.get('transcript') or _found.get(s['id']), conversations[s['id']])
    learned: dict[str, str] = {}
    for workspace in {s.get('workspace') or _active_workspace() for s in sessions}:
        try:
            learned.update(source_snapshots.learned([k for k in keys.values() if k], workspace))
        except Exception:  # noqa: BLE001 - a missing snapshot database means nothing is learned yet
            pass
    for session in sessions:
        board = boards[session['id']]
        run = next((r for r in runs if (conversations[session['id']] and r.get('conversation') == conversations[session['id']])
                    or r.get('session') == board), None)
        hosted = agent_activity.is_hosted(session)
        session['hosted'] = hosted
        session['project'] = session.get('project') or _project(session.get('directory'))
        session['tasks'] = claims.get(board, [])
        session['outcome'] = (run or {}).get('outcome')
        session['dispatched_role'] = (run or {}).get('role')
        # An ended terminal Claude Code conversation can go on as a hosted one (ADR 0512).
        session['continuable'] = hosted_sessions.continuable(session)
        if hosted:
            # History opens the panel from Imprint's record; no transcript totals.
            session['tokens'] = None
            if not session.get('project'):
                meta = _hosted_meta(session['id'])
                if meta and meta.get('project'):
                    session['project'] = meta['project']
            session['reopenable'] = _hosted_reopenable(session['id'])
        elif session.get('connected') and session['id'] in _found:  # running: Live's tail, never saved
            client = _client(session.get('client'))
            state = live_transcripts.read(_found[session['id']], _reader(client))
            figures = state.tokens() if client not in TOKENLESS else None
            session['model'] = state.model
            session['tokens'] = {key: figures[key] for key in ('new_input', 'cached_input', 'output')} if figures else None
        else:
            session['tokens'] = None if session.get('tokens_new') is None else {
                'new_input': session['tokens_new'], 'cached_input': session.get('tokens_cached') or 0,
                'output': session.get('tokens_out') or 0}
        key = keys[session['id']]
        session['conversation'] = {'source': key, 'project': learned[key]} if key in learned else None
    return sessions


def _hosted_meta(session_id: str) -> dict | None:
    from .hosted import sessions as hosted_sessions
    try:
        return hosted_sessions._read(hosted_sessions.folder() / f'{session_id}.json')
    except Exception:  # noqa: BLE001
        return None


def _hosted_reopenable(session_id: str) -> bool:
    """Whether History can reopen this ended hosted session (ADR 0283)."""
    from .hosted import sessions as hosted_sessions
    meta = _hosted_meta(session_id)
    return bool(meta and meta.get('ended_at') and hosted_sessions.reopenable(meta))


def _active_workspace() -> str:
    from . import config
    return config.get_active_workspace()
