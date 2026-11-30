"""Finish a Refinement and apply the Board's ready-to-go wait (ADR 0257)."""

from __future__ import annotations

import time

from .actors import SYSTEM, _actor
from .questions import wait_hours
from .state import _can_promote
from .store import _append, _events, _project, _reading, _states, _uid, _writing
from .view import _view


def finish(task: str, sessions: set[str], *, ready: bool, started_at: float, workspace: str) -> tuple[bool, str | None]:
    """Release only this run's claim. Return whether it marked the Task
    ready to go, and any status the refiner improperly moved it to."""
    hours = wait_hours() if ready else 0
    system = _actor(SYSTEM)
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
        state = view.by_uid[uid]
        holder = state['holder']
        if (holder and holder['session'] not in sessions) or uid in view.features:
            return False, None
        last_move = next((e for e in reversed(_events(conn, uid))
                          if e['kind'] == 'moved' and e['recorded_at'] >= started_at), None)
        status = state['status']
        if status not in ('in_progress', 'backlog') and last_move and last_move['session'] in sessions:
            _append(conn, uid, 'moved', {'status': 'backlog'}, system)
            left = status
        else:
            left = None
        data = {}
        if holder:
            data['claim'] = holder['claim']
            if status in ('in_progress', 'backlog') or left:
                data['status'] = 'backlog'
                if (hours > 0 and not last_move and state['acceptance'] and not state['blocked']
                        and 'user' not in state['assignees']):
                    data['ready_at'] = time.time() + hours * 3600
            _append(conn, uid, 'released', data, system)
        if holder or left:
            _project(conn, uid)
        return 'ready_at' in data, left


def promote_due(workspace: str, *, now: float | None = None) -> list[str]:
    """Move expired, unobjectioned Refinements to Ready."""
    now = time.time() if now is None else now
    with _reading(workspace) as conn:
        due = [s['uid'] for s in _states(conn) if (s.get('ready_to_go') or {}).get('at', float('inf')) <= now]
    if not due:
        return []
    promoted, system = [], _actor(SYSTEM)
    with _writing(workspace) as conn:
        view = _view(conn)
        for uid in due:
            state = view.by_uid.get(uid)
            if not state or uid in view.features or not _can_promote(state):
                continue
            mark = state.get('ready_to_go')
            if not mark or mark['at'] > now:
                continue
            _append(conn, uid, 'refinement_promoted', {'mark': mark['id']}, system)
            if _project(conn, uid)['status'] == 'ready':
                promoted.append(state['id'])
    return promoted
