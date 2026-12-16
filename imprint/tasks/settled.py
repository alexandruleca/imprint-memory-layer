"""What Mend settled for the person, and their way to change it (ADR 0497).

Every decision (``settlements``) is a ``mend_decided`` event on its Task, so
the list is the Board's: the same on every paired device, whichever ran the
mending. ``decisions`` reads it, newest first. ``change`` is the person's
alone, and works after the Task has moved on:

- ``answer``: another answer to a Question Mend settled (``questions.answer``);
- ``undo``: what Mend changed goes back to how it was, unless someone has
  changed it again since;
- ``take``: the Task is the person's, and a session at work on it ends;
- ``follow_up``: for a Done Task, a Ready Task with what they want instead.

A change is kept as the person's ``mend_changed`` event. Mend makes that
decision on that Task no more (``settlements.stays``).
"""

from __future__ import annotations

import os

from ..sqlite_rows import fetch
from .actors import MEND, SYSTEM, _actor, label
from .changes import _check_blockers, create
from .comments import _poke
from .questions import _differs, _short, answer
from .settlements import CHANGED, DECIDED, _FIELDS
from .state import _set_changes
from .store import _append, _events, _events_of, _project, _reading, _uid, _writing
from .validation import QUESTION_CHARS, TEXT_CHARS, TITLE_CHARS, _redacted, _text
from .view import _view

PAGE = 20
MAX_PAGE = 100
WAYS = ('answer', 'undo', 'take', 'follow_up')


def _mends_last(events: list[dict], kind: str, until: str) -> dict | None:
    """What Mend wrote as ``kind`` with the decision ``until``: its last such event before it."""
    last = None
    for event in events:
        if event['id'] == until:
            return last
        if event['kind'] == kind and event['actor'] == 'system' and event['data'].get('by') == MEND:
            last = event
    return None


def _asked(state: dict, made: dict) -> dict | None:
    """The Question a ``settle_question`` was about, as it stands now."""
    ref = (made['data'].get('replaced') or {}).get('question')
    return next((asked for asked in state.get('questions') or [] if asked['id'] == ref), None)


def _answerable(asked: dict | None) -> bool:
    return bool(asked and (asked.get('answer') or {}).get('assumed'))


# ── Undoing ────────────────────────────────────────────────────


def _uncorrect(conn, uid, state, events, made, view):
    wrote = _mends_last(events, 'edited', made['id'])
    replaced = made['data'].get('replaced') or {}
    fields = {field: replaced[field] for field in _FIELDS if wrote and field in wrote['data'] and field in replaced}
    if not fields:
        raise ValueError('What stood there before is not known')
    if since := [_FIELDS[field] for field in fields if state[field] != wrote['data'][field]]:
        raise ValueError(f"Its {' and '.join(since)} changed since, so that text stands")
    if state['status'] == 'ready' and 'acceptance' in fields and not fields['acceptance']:
        raise ValueError('It had no acceptance criteria before, and a Ready Task needs one')
    later = list(state['appended']) if 'description' in fields else []
    return [('edited', fields), *(('appended', {'text': text}) for text in [*replaced.get('appended', []), *later])]


def _unlink(conn, uid, state, events, made, view):
    wrote = (_mends_last(events, 'linked', made['id']) or {'data': {}})['data']
    back = [ref for ref in wrote.get('remove_blockers') or [] if ref not in state['blockers'] and ref in view.by_uid]
    off = [ref for ref in wrote.get('add_blockers') or [] if ref in state['blockers']]
    if not back and not off:
        raise ValueError('Its Blockers changed since: nothing of this is left to put back')
    _check_blockers(conn, uid, _set_changes(state['blockers'], {'add': back, 'remove': off}))
    return [('linked', {'add_blockers': back, 'remove_blockers': off})]


def _block_again(conn, uid, state, events, made, view):
    if state['blocked']:
        raise ValueError('It is marked Blocked again already')
    reason = (made['data'].get('replaced') or {}).get('blocked')
    if not reason:
        raise ValueError('What stood there before is not known')
    return [('blocked', {'reason': reason})]


def _comments_back(conn, uid, state, events, made, view):
    """A read mark cannot be taken back from paired devices, so what they said comes as one new comment."""
    refs = (made['data'].get('replaced') or {}).get('comments') or []
    said = [event for event in events if event['id'] in refs and event['kind'] == 'comment']
    if not said:
        raise ValueError('Those comments are gone')
    room = (TEXT_CHARS - 1000) // len(said)
    quoted = '\n\n'.join(
        f"{label({'name': event['agent'], 'client': event['client']}) if event['actor'] == 'agent' else 'Istaryo'} "
        f"wrote: {event['data'].get('text', '')[:room]}" for event in said)
    return [('comment', {'text': f'You took this back from Mend.\n\n{quoted}', 'to': ['user']})]


_UNDO = {'correct_task': _uncorrect, 'correct_blockers': _unlink, 'clear_block': _block_again,
         'settle_comments': _comments_back}


def _take(state: dict, events: list[dict], made: dict) -> list[tuple[str, dict]]:
    """The Task becomes the person's; their release ends a Dispatched session on it (ADR 0225)."""
    if 'user' in state['assignees']:
        raise ValueError('You have this Task already')
    writes: list[tuple[str, dict]] = [('assigned', {'add': ['user'], 'remove': []})]
    if holder := state['holder']:
        released = {'claim': holder['claim']}
        if state['status'] == 'in_progress':
            released['status'] = 'ready' if state['acceptance'] else 'backlog'
        writes.append(('released', released))
    at = next(i for i, event in enumerate(events) if event['id'] == made['id'])
    if (made['data']['decision'] == 'start_work' and state['status'] == 'ready'
            and (made['data'].get('replaced') or {}).get('status') == 'review'
            and not any(event['kind'] == 'claimed' for event in events[at:])):
        writes.append(('moved', {'status': 'review'}))  # nobody began: the finished work waits for review as before
    return writes


# ── The list ───────────────────────────────────────────────────


def _standing(state: dict, events: list[dict], made: dict) -> dict | None:
    """How the person changed this decision, or None while it stands."""
    for event in events:
        if event['kind'] == CHANGED and event['actor'] == 'user' and event['data'].get('of') == made['id']:
            return {'how': event['data'].get('how'), 'at': event['recorded_at'],
                    'follow_up': event['data'].get('follow_up')}
    asked = _asked(state, made) if made['data']['decision'] == 'settle_question' else None
    held = (asked or {}).get('answer') or {}
    if asked and held and not held.get('assumed'):
        theirs = next((event for event in reversed(events) if event['kind'] == 'answered' and event['actor'] == 'user'
                       and event['data'].get('question') == asked['id']), None)
        mends = next((event for event in events if event['kind'] == 'answered' and event['actor'] == 'system'
                      and event['data'].get('question') == asked['id']), None)
        if theirs and mends:
            said = {'text': mends['data'].get('answer'), 'option': mends['data'].get('option')}
            kept = not _differs(asked, said, theirs['data'].get('option'), str(theirs['data'].get('answer') or ''))
            return {'how': 'kept' if kept else 'answer', 'at': theirs['recorded_at'], 'follow_up': None}
    return None


def _ways(conn, uid: str, state: dict, events: list[dict], made: dict, view) -> tuple[list[str], str | None]:
    """What the person may do about this decision now, and why it cannot simply be undone, when that is so."""
    decision = made['data']['decision']
    if state['status'] == 'cancelled':
        return [], 'The Task was cancelled since'
    if uid in view.features:
        return [], 'It is a Feature now, whose status follows its Tasks'
    if decision == 'settle_question':
        if not _answerable(_asked(state, made)):
            return [], None
        return (['answer'] if state['status'] == 'done' or 'user' in state['assignees'] else ['answer', 'take']), None
    if state['status'] == 'done':
        return ['follow_up'], 'The work is done: say what you want instead, and it becomes a new Task'
    ways, kept = [], None
    if undo := _UNDO.get(decision):
        try:
            undo(conn, uid, state, events, made, view)
            ways.append('undo')
        except ValueError as error:
            kept = str(error)
    if 'user' not in state['assignees']:
        ways.append('take')
    elif not ways:
        kept = kept or 'You have this Task already'
    return ways, kept


def _entry(conn, made: dict, events: list[dict], view) -> dict:
    uid, data = made['task'], made['data']
    state = view.by_uid[uid]
    changed = _standing(state, events, made)
    ways, kept = ([], None) if changed else _ways(conn, uid, state, events, made, view)
    asked = _asked(state, made) if data['decision'] == 'settle_question' else None
    return {'id': made['id'], 'task': state['id'], 'title': state['title'], 'project': state.get('project'),
            'status': state['status'], 'decision': data['decision'], 'at': made['recorded_at'],
            'why': data.get('why') or '', 'did': data.get('changed') or '', 'changed': changed, 'ways': ways,
            'kept': kept,
            'question': asked and {'id': asked['id'], 'text': asked['text'], 'options': asked['options'],
                                   'picked': (asked.get('answer') or {}).get('option')}}


def decisions(workspace: str | None = None, *, offset: int = 0, limit: int = PAGE) -> dict:
    """One page of what Mend settled in the workspace, on any device, newest
    first: ``{'total', 'offset', 'entries', 'next'}``."""
    offset, limit = max(0, int(offset)), max(1, min(MAX_PAGE, int(limit)))
    with _reading(workspace) as conn:
        if conn is None:
            return {'total': 0, 'offset': offset, 'entries': [], 'next': None}
        view = _view(conn)
        found = [row for row in fetch(conn, "SELECT id, task FROM events WHERE kind = ? AND actor = 'system' "
                                            'ORDER BY recorded_at DESC, hlc DESC', (DECIDED,)) if row['task'] in view.by_uid]
        page = found[offset:offset + limit]
        events = _events_of(conn, dict.fromkeys(row['task'] for row in page))
        entries = []
        for row in page:
            made = next(event for event in events[row['task']] if event['id'] == row['id'])
            if made['data'].get('decision'):
                entries.append(_entry(conn, made, events[row['task']], view))
    end = offset + limit
    return {'total': len(found), 'offset': offset, 'entries': entries, 'next': end if end < len(found) else None}


# ── Changing one ───────────────────────────────────────────────

_SAID = {'undo': 'Undid what Mend decided here', 'take': 'Took this Task back from Mend, who had decided'}


def _follow_up(state: dict, made: dict, did: str, text: str, actor: dict, workspace: str | None) -> str:
    """The Ready Task that changes finished work, as for an answer that differs from an assumption (ADR 0256)."""
    return create(
        _text(f"Change what Mend decided on {state['id']}: {_short(text)}"[:TITLE_CHARS], 'title', TITLE_CHARS),
        project=state['project'], status='ready', priority=state['priority'],
        description=(f"{state['id']} was finished after Mend decided something on it for the person, who wants it "
                     f"done differently.\n\n- Mend's decision: {did}\n- Its reason: {made['data'].get('why') or ''}\n"
                     f'- What the person wants instead: {text}'),
        acceptance=[f"The work of {state['id']} does what the person asks for here: \"{_short(text)}\""],
        tags=['assumption'], feature=state.get('feature'), blockers=[state['id']], actor=actor, workspace=workspace)['id']


def change(task: str, decision: str, how: str, *, option=None, text: str = '', actor: dict | None = None,
           workspace: str | None = None) -> dict:
    """The person changes the decision with the event id ``decision`` on
    ``task``. Returns ``{'task', 'how', 'reopened', 'follow_up'}``."""
    actor = _actor(actor)
    if actor['kind'] != 'user':
        raise PermissionError('Only the person changes what Mend decided')
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError('Only the person changes what Mend decided: refused inside a Dispatched session')
    if how not in WAYS:
        raise ValueError(f"how is one of {', '.join(WAYS)}")
    text = _redacted([_text(text, 'answer' if how == 'answer' else 'text', QUESTION_CHARS)])[0]
    if how == 'follow_up' and not text:
        raise ValueError('Say what you want instead')
    with _reading(workspace) as conn:
        made = next((event for event in _events(conn, _uid(conn, task)) if event['id'] == decision
                     and event['kind'] == DECIDED and event['actor'] == 'system'), None)
    if made is None:
        raise LookupError(f'No decision of Mend\'s with that id on {task}')
    if how == 'answer':
        ref = (made['data'].get('replaced') or {}).get('question')
        if made['data']['decision'] != 'settle_question' or not ref:
            raise ValueError('That decision answered no Question')
        return {'how': how, **answer(task, text, option=option, question=ref, actor=actor, workspace=workspace)}
    did = made['data'].get('changed') or made['data']['decision']

    def allowed(conn) -> tuple[str, dict, list[dict], object]:
        """The Task as it stands, once this way of changing the decision is still open."""
        uid = _uid(conn, task)
        view, events = _view(conn), _events(conn, uid)
        state = view.by_uid[uid]
        if _standing(state, events, made):
            raise ValueError('You changed that decision already')
        ways, kept = _ways(conn, uid, state, events, made, view)
        if how not in ways:
            raise ValueError(kept or f"{state['id']} cannot be changed that way now")
        return uid, state, events, view

    follow_up = None
    if how == 'follow_up':
        with _reading(workspace) as conn:
            uid, state, _, view = allowed(conn)
            shown = view.public(state)
        follow_up = _follow_up(shown, made, did, text, actor, workspace)
    with _writing(workspace) as conn:
        uid, state, events, view = allowed(conn)
        writes = (_UNDO[made['data']['decision']](conn, uid, state, events, made, view) if how == 'undo'
                  else _take(state, events, made) if how == 'take' else [])
        for kind, data in writes:
            # Istaryo brings the comments back: the person does not write to themselves.
            _append(conn, uid, kind, data, _actor(SYSTEM) if kind == 'comment' else actor)
        if how != 'follow_up':
            _append(conn, uid, 'comment', {'text': f'{_SAID[how]}: {did}.', 'to': ['holder']}, actor)
        _append(conn, uid, CHANGED, {'of': made['id'], 'decision': made['data']['decision'], 'how': how,
                                     **({'follow_up': follow_up} if follow_up else {})}, actor)
        _project(conn, uid)
        view = _view(conn)
        shown = view.public(view.by_uid[uid])
    if how != 'follow_up':
        _poke(shown, ['holder'], workspace)
    return {'how': how, 'task': shown, 'reopened': how == 'take' and shown['status'] == 'ready', 'follow_up': follow_up}
