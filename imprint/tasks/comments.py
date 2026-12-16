"""Comments (ADR 0212): addressed messages on Tasks, and each session's unread ones."""

from __future__ import annotations

import json
import re
import sqlite3

from ..sqlite_rows import fetch
from .actors import _who
from .changes import _change
from .claims import take_unseen
from .store import _event, _reading
from .validation import ASSIGNEES, TEXT_CHARS, _redacted, _text
from .view import _View, _view


_MENTION = re.compile(r'(?<![\w@])@([A-Za-z0-9][A-Za-z0-9._-]*(?:@[A-Za-z0-9][A-Za-z0-9._-]*)?)')


_FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')
_PARAGRAPH_BREAK = re.compile(r'(\n[ \t\r]*\n)')
_BACKTICKS = re.compile(r'`+')


def _mentions(text: str) -> list[str]:
    """The ``@name`` mentions of a comment's prose: what its Markdown code
    says (``@dataclass``, ``npm install -g @github/copilot``) addresses nobody,
    nor does an ``@name`` followed by ``/``, a package scope or a path
    (``@types/node``)."""
    prose = ''.join(_outside_code_spans(part) for part in _PARAGRAPH_BREAK.split(_outside_fences(text)))
    return [match.group(1).rstrip('.') for match in _MENTION.finditer(prose)
            if not prose.startswith('/', match.end())]


def _outside_fences(text: str) -> str:
    """``text`` with each fenced code block's lines emptied, as CommonMark
    reads fences: up to three spaces, then three or more backticks or tildes,
    closed by a run of the same character at least as long, or by the end."""
    lines, fence = [], ''
    for line in text.split('\n'):
        run = _FENCE.match(line)
        rest = line[run.end():] if run else ''
        if fence:
            if run and run.group(1)[0] == fence[0] and len(run.group(1)) >= len(fence) and not rest.strip():
                fence = ''
            line = ''
        elif run and not (run.group(1)[0] == '`' and '`' in rest):  # ```x``` on one line is a code span
            fence, line = run.group(1), ''
        lines.append(line)
    return '\n'.join(lines)


def _outside_code_spans(paragraph: str) -> str:
    """``paragraph`` with each inline code span replaced by a space. A span
    opens with a run of backticks and closes at the next run of the same
    length; a run nothing closes is a literal backtick."""
    runs = list(_BACKTICKS.finditer(paragraph))
    kept, at, index = [], 0, 0
    while index < len(runs):
        opening = runs[index]
        closing = next((later for later in range(index + 1, len(runs))
                        if len(runs[later].group()) == len(opening.group())), None)
        if closing is None:
            index += 1
            continue
        kept += [paragraph[at:opening.start()], ' ']
        at, index = runs[closing].end(), closing + 1
    return ''.join(kept) + paragraph[at:]


_ADDRESS = re.compile(r'^(?:@?[a-z0-9][a-z0-9._-]{0,63}|[a-z0-9][a-z0-9._-]{0,63}@[a-z0-9][a-z0-9._-]{0,63})$')


INBOX = 20


def _addresses(values, text: str) -> list[str]:
    found = []
    for value in [*(values or []), *_mentions(text)]:
        address = str(value or '').strip().lower()
        if not _ADDRESS.match(address):
            raise ValueError(f'{value!r} is not an address: use "user", "holder", a name, a client, '
                             '"@device" or "client@device"')
        if address not in found:
            found.append(address)
    return found[:ASSIGNEES]


DISPATCH_OUTCOMES = ('passed', 'returned', 'failed', 'stopped', 'deployed', 'conflict', 'handed-back', 'kept',
                     'prepared', 'mended', 'refined')
DISPATCH_ROLES = ('work', 'review', 'refine', 'land', 'deploy', 'shepherd', 'landing', 'mend')


def comment(task: str, text: str, *, to=(), actor: dict | None = None, workspace: str | None = None,
            dispatch: dict | None = None, check=None) -> dict:
    """Comment on a Task, optionally addressed; ``@name`` in the text
    addresses too, outside Markdown code and unless ``/`` follows it. ``dispatch`` tags Imprint's own note at the end of a
    Dispatched run: ``{'run', 'role', 'outcome', 'started'}``, and
    ``'counted': False`` for a failure outside the Task (ADR 0255), which
    every paired device counts (ADR 0234). A Land deployment can carry its
    reviewed and landed commit IDs (ADR 0292). Only Imprint may tag a note."""
    text = _redacted([_text(text, 'comment', TEXT_CHARS, required=True)])[0]
    data = {'text': text, 'to': _addresses(to, text)}
    if dispatch is not None:
        data['dispatch'] = _dispatch_tag(dispatch, actor)
    state = _change(task, 'comment', data, actor, workspace, check)
    _poke(state, data['to'], workspace)
    return state


def _poke(state: dict, to: list[str], workspace: str | None) -> None:
    """Have the sessions a comment reaches hear it within seconds rather than
    at their server's next renewal (ADR 0240): the Task's holder when the
    comment is for it, and the sessions it names. Clients and devices it
    names hear it at the renewal."""
    try:
        from .. import notices
        sessions = []
        holder = state.get('holder')
        if holder and (not to or 'holder' in to):
            sessions.append(holder['session'])
        names = {a.lstrip('@').lower() for a in to if '@' not in a[1:]} - {'user', 'holder'}
        if names:
            with _reading(workspace) as conn:
                if conn is not None:
                    marks = ','.join('?' * len(names))
                    sessions += [row['session'] for row in
                                 conn.execute(f'SELECT session FROM names WHERE lower IN ({marks})', tuple(names))]
        notices.poke(sessions)
    except Exception:  # A comment is never refused because a notice could not be hurried.
        pass


def _dispatch_tag(tag: dict, actor: dict | None) -> dict:
    if (actor or {}).get('kind') != 'system':
        raise PermissionError('Only Istaryo tags its note at the end of a Dispatched run')
    if not isinstance(tag, dict) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', str(tag.get('run') or '')) \
            or tag.get('role') not in DISPATCH_ROLES or tag.get('outcome') not in DISPATCH_OUTCOMES \
            or not isinstance(tag.get('started'), bool):
        raise ValueError('a dispatch tag requires run, role, outcome and started, with counted false when supplied')
    if 'counted' in tag and tag['counted'] is not False:
        raise ValueError('a dispatch tag requires run, role, outcome and started, with counted false when supplied')
    kept = {key: tag[key] for key in ('run', 'role', 'outcome', 'started')}
    if tag.get('counted') is False:
        kept['counted'] = False
    if 'landing' in tag:
        evidence = tag['landing']
        if (tag['role'] != 'land' or tag['outcome'] != 'deployed' or not isinstance(evidence, dict)
                or set(evidence) != {'reviewed', 'commit'} or any(
                    not isinstance(oid, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', oid)
                    for oid in evidence.values())):
            raise ValueError('landing evidence requires reviewed and landed Git object IDs on a Land deployment')
        kept['landing'] = evidence
    if 'conflicts' in tag:
        # The files Git stopped on when a landing session began, which Mend counts on
        # every device (ADR 0299).
        files = tag['conflicts']
        if (tag['role'] != 'landing' or not isinstance(files, list) or not 0 < len(files) <= 20
                or any(not isinstance(name, str) or not 0 < len(name) <= 300 for name in files)):
            raise ValueError('conflicts requires 1 to 20 file names on a landing session')
        kept['conflicts'] = list(files)
    return kept


def _addressed(to: list[str], holder: dict | None, session: str, name: str | None, client: str | None,
               device: str | None) -> bool:
    name, client, device = (name or '').lower(), (client or '').lower(), (device or '').lower()
    is_holder = bool(holder) and holder['session'] == session
    if not to:
        return is_holder
    for address in to:
        if address == 'holder' and is_holder:
            return True
        if '@' in address[1:]:
            if client and device and address == f'{client}@{device}':
                return True
            continue
        bare = address.lstrip('@')  # "@grimforge", "@codex" and "@bedrock" read as the bare word.
        if bare in {a for a in (name, client, device) if a} and bare not in ('user', 'holder'):
            return True
    return False


def _comment_rows(conn: sqlite3.Connection, view: _View) -> list[tuple[dict, dict]]:
    """(comment event, its Task's state) for every comment, oldest first."""
    rows = fetch(conn, "SELECT * FROM events WHERE kind = 'comment' ORDER BY hlc, id")
    return [(event, view.by_uid[event['task']]) for event in map(_event, rows) if event['task'] in view.by_uid]


def _inbox_item(event: dict, state: dict) -> dict:
    return {'id': event['id'], 'task': state['id'], 'title': state['title'], 'project': state.get('project'),
            'text': event['data'].get('text', ''), 'to': event['data'].get('to', []), 'by': _who(event),
            'at': event['recorded_at']}


def _unread(reader: str, wanted, mark: bool, workspace: str | None, limit: int | None = INBOX) -> list[dict]:
    """The newest ``limit`` comments (all with None) ``wanted(event, state,
    view)`` picks that ``reader`` has not read and did not write, oldest
    first; ``mark`` marks them read."""
    with _reading(workspace) as conn:
        if conn is None:
            return []
        view = _view(conn)
        read = {row['key'] for row in fetch(conn, 'SELECT key FROM seen WHERE session = ?', (reader,))}
        found = [_inbox_item(event, state) for event, state in _comment_rows(conn, view)
                 if event.get('session') != reader and f"read:{event['id']}" not in read and wanted(event, state, view)]
    if limit is not None:
        found = found[-limit:]
    if mark and found:
        take_unseen(reader, [f"read:{item['id']}" for item in found], workspace=workspace)
    return found


def inbox(session: str, *, name: str | None = None, client: str | None = None, device: str | None = None,
          mark: bool = True, workspace: str | None = None) -> list[dict]:
    """Unread comments addressed to this session, oldest first (at most the
    20 newest); ``mark`` marks them read."""
    def addressed(event, state, view):
        holder = None if view.claim(state)[1] else state['holder']
        return _addressed(event['data'].get('to', []), holder, session, name, client, device)
    return _unread(session, addressed, mark, workspace)


ENDED = ('done', 'cancelled')


def _for_user(event: dict, state: dict, view: _View) -> bool:
    return event['actor'] in ('agent', 'system') and 'user' in event['data'].get('to', []) \
        and state['status'] not in ENDED


def user_inbox(*, mark: bool = True, workspace: str | None = None) -> list[dict]:
    """Every unread comment agents, or Imprint itself (the Dispatcher, ADR
    0220), addressed to the user on a Task still open, oldest first. A Done
    or Cancelled Task's comments wait for no one (ADR 0265), and none is left
    out for being old: each one read is gone, never replaced by an older one."""
    return _unread('user', _for_user, mark, workspace, limit=None)


def mark_user_read(ids: list[str], workspace: str | None = None) -> int:
    """Mark these comments to the user read; returns how many were unread."""
    return len(take_unseen('user', [f'read:{i}' for i in ids if isinstance(i, str) and i], workspace=workspace))


def read_task_for_user(conn: sqlite3.Connection, uid: str) -> int:
    """Within a write, mark every comment to the user on one Task read
    (Ready for pickup, ADR 0266); returns how many were unread."""
    rows = conn.execute("SELECT id, data FROM events WHERE task = ? AND kind = 'comment'", (uid,)).fetchall()
    return mark_read(conn, [row['id'] for row in rows if 'user' in (json.loads(row['data']).get('to') or [])])


def mark_read(conn: sqlite3.Connection, ids: list[str]) -> int:
    """Within a write, mark these comments read for the user; returns how many were unread."""
    return sum(conn.execute("INSERT OR IGNORE INTO seen (session, key) VALUES ('user', ?)", (f'read:{ref}',)).rowcount
               for ref in ids)
