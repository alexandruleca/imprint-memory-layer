"""Claims are leases held by the agent session (ADR 0210)."""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time

from .. import config
from ..sqlite_rows import fetch
from . import actors
from .actors import _actor
from .names import _name
from .store import _append, _project, _reading, _state, _states, _uid, _writing
from .validation import TEXT_CHARS, TITLE_CHARS, _redacted, status_ref, _text
from .view import _view


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _lease(conn: sqlite3.Connection, claim: str, now: float, pid: int | None, device: str,
           active_at: float | None) -> None:
    # ``renewed_at`` is the lease's sync version, so every renewal raises it,
    # even on a clock set back since the last one; ``stamped_at`` is this
    # device's clock at the renewal, which peers measure its times by (ADR 0360).
    conn.execute('INSERT INTO leases (claim, renewed_at, active_at, pid, device, received_at, stamped_at) '
                 'VALUES (?, ?, ?, ?, ?, ?, ?) '
                 'ON CONFLICT (claim) DO UPDATE SET renewed_at = MAX(excluded.renewed_at, renewed_at + 0.001), '
                 'active_at = MAX(COALESCE(active_at, 0), COALESCE(excluded.active_at, 0)), '
                 'pid = excluded.pid, device = excluded.device, '
                 'received_at = excluded.received_at, stamped_at = excluded.stamped_at',
                 (claim, now, active_at, pid, device, now, now))


def claim(task: str, *, actor: dict, token: str | None = None, pid: int | None = None,
          workspace: str | None = None, for_person: bool = False, landing: bool = False) -> dict:
    """Claim a Task for an agent session: ``{'task': state, 'token': token}``.

    The token proves the claim is this agent's: presented by a resumed
    conversation or a restarted server, it takes the claim back. A Task held
    by a live session is refused; a Stale one is taken over. Claiming moves a
    Backlog or Ready Task to In progress. Claiming a Task this session holds
    returns it with no token. ``for_person`` is the Dispatcher's Shepherd
    judging a Task assigned to the person (ADR 0271), the one claim an agent
    may hold on one. Only the Dispatcher can start a landing claim on
    a Done Task. The client can take it over with its token."""
    actor = _actor(actor)
    if actor['kind'] != 'agent':
        raise PermissionError('Agents claim tasks; assign it to "user" to take it on yourself')
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
        state = view.by_uid[uid]
        if uid in view.features:
            raise ValueError(f"{state['id']} is a Feature: agents claim its Tasks, in order, from "
                             f"tasks(action=\"next\", feature=\"{state['id']}\")")
        holder = state['holder']
        taking_back = bool(holder and token and _hash(token) == holder.get('token_hash'))
        landing = landing or bool(taking_back and holder.get('landing'))
        if landing and state['status'] != 'done':
            raise ValueError(f"{state['id']} is no longer Done")
        if state['status'] == 'cancelled' or (state['status'] == 'done' and not landing):
            raise ValueError(f"{state['id']} is {state['status'].title()}: move it back before claiming it")
        replaces = None
        if 'user' in state['assignees'] and not (for_person or taking_back):
            raise PermissionError(f"{state['id']} is assigned to the user: agents comment on it but do not claim it")
        stale = None
        if holder:
            if holder['session'] == actor['session']:
                if view.claim(state)[1]:
                    # Its own Stale claim nobody took: working again revives it at once.
                    now = time.time()
                    _lease(conn, holder['claim'], now, pid or os.getpid(), actor['device'], now)
                    view = _view(conn)
                return {'task': view.public(view.by_uid[uid]), 'token': None}
            stale = view.stale_why(state)
            if token and _hash(token) == holder.get('token_hash'):
                replaces = holder['claim']
            elif stale:
                replaces, token = holder['claim'], None
            else:
                since = time.strftime('%Y-%m-%d %H:%M', time.localtime(holder['since']))
                raise PermissionError(f"{state['id']} is held by {actors.label(holder)} on {holder['device']} since "
                                      f"{since}, and it is not stale")
        else:
            token = None
        token = token or secrets.token_urlsafe(24)
        data = {'token_hash': _hash(token)}
        if landing:
            data['landing'] = True
        if replaces:
            data['replaces'] = replaces
            if stale and data['token_hash'] != holder.get('token_hash'):
                data['stale'] = stale
        if replaces and data['token_hash'] == holder.get('token_hash') and holder.get('name') and not actor.get('name'):
            # The same agent after a restart: it keeps the name it had.
            _name(conn, actor['session'], holder['name'], actor.get('client'), pid, chosen=True)
            actor = {**actor, 'name': holder['name']}
        from .feature_branches import starting
        starting(conn, state, view)
        event = _append(conn, uid, 'claimed', data, actor)
        _lease(conn, event['id'], event['recorded_at'], pid or os.getpid(), actor['device'], event['recorded_at'])
        _project(conn, uid)
        view = _view(conn)
    if data.get('stale'):
        _poke_replaced(holder['session'])
    return {'task': view.public(view.by_uid[uid]), 'token': token}


def _poke_replaced(session: str) -> None:
    """Have the session whose Stale claim was taken over hear it within
    seconds rather than at its server's next renewal (ADR 0317)."""
    try:
        from .. import notices
        notices.poke([session])
    except Exception:  # A claim is never refused because a notice could not be hurried.
        pass


def _held(conn: sqlite3.Connection, uid: str, actor: dict) -> dict:
    view = _view(conn)
    state = view.by_uid[uid]
    _, stale = view.claim(state)
    holder = state['holder']
    if not holder or stale or holder['session'] != actor.get('session'):
        raise PermissionError(f"You do not hold {state['id']}: claim it first")
    return state


def checkpoint(task: str, text: str, *, branch: str | None = None, commit: str | None = None, files=(),
               next_step: str | None = None, check_git: bool = False, actor: dict, workspace: str | None = None) -> dict:
    """Record the holder's progress: what is done, what is next, and where
    the work is (its task branch and last commit, the files touched)."""
    actor = _actor(actor)
    texts = _redacted([_text(text, 'checkpoint', TEXT_CHARS, required=True), _text(next_step, 'next step', TEXT_CHARS)])
    data = {'text': texts[0]}
    if texts[1]:
        data['next'] = texts[1]
    if branch:
        data['branch'] = _text(branch, 'branch', TITLE_CHARS)
    if commit:
        data['commit'] = _text(commit, 'commit', 64)
    if files:
        data['files'] = [_text(f, 'file', 500) for f in list(files)[:200]]
    uid = None
    observations = {}
    if check_git and data.get('branch') and data.get('commit'):
        from .checkpoint_git import observe
        # Git may take seconds, so read the claim first and verify it again under
        # the write lock before appending the observation.
        with _reading(workspace) as conn:
            uid = _uid(conn, task)
            checked = _held(conn, uid, actor)
        if not checked['holder'].get('landing'):
            observations = observe(checked, data['branch'], data['commit'], actor, workspace)
    with _writing(workspace) as conn:
        uid = uid or _uid(conn, task)
        state = _held(conn, uid, actor)
        if state['holder'].get('landing'):
            data['landing'] = True
        if observations and state['project'] == checked['project']:
            start = observations.pop('manual_start', None)
            data.update(observations)
            if start:
                from .feature_branches import record_manual_start
                if state['feature'] != checked['feature'] or state['holder']['claim'] != checked['holder']['claim']:
                    raise ValueError('The Task changed during the Feature branch check. Read the Task again.')
                record_manual_start(conn, state, data, *start)
        event = _append(conn, uid, 'checkpoint', data, actor)
        if data.get('commit') and state.get('feature'):
            from .feature_branches import check_checkpoint
            check_checkpoint(conn, state)
        _lease(conn, state['holder']['claim'], event['recorded_at'], os.getpid(), actor['device'], event['recorded_at'])
        _project(conn, uid)
        view = _view(conn)
    return view.public(view.by_uid[uid])


def system_checkpoint(task: str, text: str, *, branch: str, commit: str,
                      next_step: str | None = None, base_gone: str | None = None,
                      workspace: str | None = None, check=None) -> dict:
    """Record a checkpoint as Imprint without a claim (Mend repoint, ADR 0312).
    ``base_gone`` names the Task-branch base this one replaces because the
    branch is no more (ADR 0495; ``work.checkpoint_base``)."""
    texts = _redacted([_text(text, 'checkpoint', TEXT_CHARS, required=True), _text(next_step, 'next step', TEXT_CHARS)])
    data = {'text': texts[0], 'branch': _text(branch, 'branch', TITLE_CHARS),
            'commit': _text(commit, 'commit', 64)}
    if texts[1]:
        data['next'] = texts[1]
    if base_gone:
        data['base_gone'] = _text(base_gone, 'base', TITLE_CHARS)
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        if check:
            check(conn, uid, _state(conn, uid))
        _append(conn, uid, 'checkpoint', data, _actor(actors.SYSTEM))
        from .feature_branches import check_checkpoint
        check_checkpoint(conn, _state(conn, uid))
        _project(conn, uid)
        view = _view(conn)
    return view.public(view.by_uid[uid])


def review_resolution(task: str, session: str, *, branch: str, reviewed: str, tip: str, workspace: str) -> None:
    """Replace the reviewed handoff and end its landing claim in the same transaction."""
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        state = _state(conn, uid)
        holder, last = state.get('holder') or {}, state.get('last_checkpoint') or {}
        if (state['status'] != 'done' or state.get('blocked') or not holder.get('landing')
                or holder.get('session') != session or last.get('branch') != branch
                or not last.get('commit') or not reviewed.startswith(last['commit'])):
            raise ValueError('The Task or landing claim changed during publication')
        actor = _actor(actors.SYSTEM)
        _append(conn, uid, 'checkpoint', {'text': 'Resolved the conflict with the Feature branch.',
                                        'branch': branch, 'commit': tip, 'next': 'Review the resolution.'}, actor)
        from .feature_branches import check_checkpoint
        check_checkpoint(conn, state)
        _append(conn, uid, 'moved', {'status': 'review'}, actor)
        _project(conn, uid)


def release(task: str, *, status: str | None = None, actor: dict | None = None,
            workspace: str | None = None, expected_session: str | None = None, preserve_status: bool = False, check=None) -> dict:
    """End a claim without finishing: its holder, the user, or Imprint
    itself (the Dispatcher ending a Dispatched session's claim, ADR 0220)
    lets it go. Work in progress goes back to Ready (Backlog without
    criteria) unless a status is given."""
    actor = _actor(actor)
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        state = _state(conn, uid) if actor['kind'] in ('user', 'system') else _held(conn, uid, actor)
        if not state['holder']:
            raise ValueError(f"{state['id']} has no claim to release")
        if expected_session and (actor['kind'] != 'system' or state['holder']['session'] != expected_session):
            raise PermissionError(f"The claim on {state['id']} changed")
        if check:
            check(conn, uid, state)
        if not preserve_status and status is None and state['status'] == 'in_progress':
            status = 'ready' if state['acceptance'] else 'backlog'
        data = {'claim': state['holder']['claim']}
        if status:
            if actor['kind'] == 'agent' and state['holder'].get('landing'):
                raise PermissionError('A landing session leaves its Task Done')
            data['status'] = status_ref(status)
            if data['status'] not in ('backlog', 'ready'):
                raise ValueError('Releasing puts a Task back in Backlog or Ready; move it to Review when it is finished')
            if data['status'] == 'ready' and not state['acceptance']:
                raise ValueError('A task moves to ready only with at least one acceptance criterion')
        _append(conn, uid, 'released', data, actor)
        _project(conn, uid)
        view = _view(conn)
    return view.public(view.by_uid[uid])


def past_dispatch_deadline() -> bool:
    """Whether this process's Dispatched session wall-clock limit has passed.

    Set on the client as ``IMPRINT_DISPATCH_DEADLINE`` (ADR 0376 / T-ytc4j).
    """
    deadline = os.environ.get('IMPRINT_DISPATCH_DEADLINE')
    if not deadline:
        return False
    try:
        return time.time() >= float(deadline)
    except ValueError:
        return False


def renew(session: str, *, pid: int | None = None, active_at: float | None = None) -> int:
    """Renew the lease of every claim ``session`` holds, in every workspace
    of this installation; ``active_at`` is the holder's latest Imprint
    activity. The holder's Imprint server calls it in the background.
    A Dispatched server past ``IMPRINT_DISPATCH_DEADLINE`` renews nothing
    (T-ytc4j), so a dead watcher cannot keep the claim alive forever."""
    if past_dispatch_deadline():
        return 0
    renewed, now, pid = 0, time.time(), pid or os.getpid()
    for workspace in config.get_known_workspaces():
        with _reading(workspace) as conn:
            if conn is None:
                continue
            held = [s['holder']['claim'] for s in _states(conn) if (s.get('holder') or {}).get('session') == session]
            named = conn.execute('SELECT pid, device FROM names WHERE session = ?', (session,)).fetchone()
        stale_name = named is not None and (named['pid'], named['device']) != (pid, actors._device())
        if not held and not stale_name:
            continue
        with _writing(workspace) as conn:
            for claim_id in held:
                _lease(conn, claim_id, now, pid, actors._device(), active_at)
                renewed += 1
            if stale_name:  # A resumed session: its name is live again, under this process.
                conn.execute('UPDATE names SET pid = ?, device = ? WHERE session = ?', (pid, actors._device(), session))
    return renewed


def lost_claims(session: str, workspace: str | None = None) -> list[dict]:
    """The claims ``session`` made that another, earlier claim beat."""
    with _reading(workspace) as conn:
        states = _states(conn)
    return [{'task': s['id'], 'title': s['title'], 'to': lost['to'], 'at': lost['at'], 'claim': lost['claim']}
            for s in states for lost in s.get('lost_claims', []) if lost['session'] == session]


def taken_over(session: str, workspace: str | None = None) -> list[dict]:
    """The Stale claims ``session`` held that another session took over (ADR 0317)."""
    with _reading(workspace) as conn:
        states = _states(conn)
    return [{'task': s['id'], 'title': s['title'], 'by': taken['by'], 'at': taken['at'], 'why': taken.get('why'),
             'claim': taken['claim']}
            for s in states for taken in s.get('taken_over', []) if taken['session'] == session]


def unseen(session: str, keys: list[str], workspace: str | None = None) -> list[str]:
    """The ``keys`` this session has not been told yet, left untold."""
    if not keys:
        return []
    with _reading(workspace) as conn:
        # A workspace without a Board yet has told nobody anything.
        told = {row['key'] for row in fetch(conn, 'SELECT key FROM seen WHERE session = ?', (session,))} if conn else set()
    return [key for key in keys if key not in told]


def take_unseen(session: str, keys: list[str], workspace: str | None = None) -> list[str]:
    """The ``keys`` this session has not been told yet, now marked told."""
    if not keys:
        return []
    with _writing(workspace) as conn:
        new = [key for key in keys if conn.execute('INSERT OR IGNORE INTO seen (session, key) VALUES (?, ?)',
                                                   (session, key)).rowcount]
    return new
