"""Changing a Task as the user or an agent: each change one event, refused when it breaks a rule."""

from __future__ import annotations

import json
import sqlite3
import uuid

from .actors import _actor
from .state import _set_changes
from .store import _append, _draw_id, _project, _state, _states, _uid, _writing
from .validation import ASSIGNEES, CRITERION_CHARS, TAGS, TEXT_CHARS, TITLE_CHARS, _assignees, _criteria, _limit, _platform, _priority, _project_name, _question, _redacted, STATUS_LABELS, status_ref, _tags, _text
from .view import _view


def _change(task: str, kind: str, data, actor: dict | None, workspace: str | None, check=None) -> dict:
    """Append one event to an existing Task and return its new state.
    ``check(conn, uid, state)`` refuses a change that breaks a rule; ``data``
    may be ``data(conn, uid)``, built inside the write."""
    actor = _actor(actor)
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        if check:
            check(conn, uid, _state(conn, uid))
        if callable(data):
            data = data(conn, uid)
        _append(conn, uid, kind, data, actor)
        _project(conn, uid)
        view = _view(conn)
    return view.public(view.by_uid[uid])


KINDS = ('task', 'feature')


def _kind(value) -> str:
    kind = str(value or 'task').strip().lower()
    if kind not in KINDS:
        raise ValueError('kind is "task" or "feature"')
    return kind


def _held(conn: sqlite3.Connection, uid: str) -> dict | None:
    """The live claim on a Task, if any: a Stale one does not count."""
    view = _view(conn)
    state = view.by_uid[uid]
    return state['holder'] if state['holder'] and not view.claim(state)[1] else None


def _check_feature(conn: sqlite3.Connection, uid: str, feature_uid: str | None, kind: str | None = None) -> None:
    if not feature_uid:
        return
    if feature_uid == uid:
        raise ValueError('A Task cannot be a Feature of itself')
    feature = _state(conn, feature_uid)
    if feature['feature']:
        raise ValueError("That Task belongs to a Feature, so it cannot be one: Features do not nest")
    has_tasks = any(state['feature'] == uid for state in _states(conn))
    if has_tasks or (kind or 'task') == 'feature':
        raise ValueError('This Task is a Feature, so it cannot belong to a Feature: Features do not nest')
    if feature_uid not in _view(conn).features:
        # Linking a Task to it would make a Task some agent is working on a Feature (ADR 0242).
        holder = _held(conn, feature_uid)
        if holder:
            raise ValueError(f"{feature['id']} is held by {holder.get('name') or holder['session']}, so it cannot "
                             'become a Feature until that claim ends')


def _is_feature(conn: sqlite3.Connection, uid: str) -> bool:
    return uid in _view(conn).features


def _following(conn: sqlite3.Connection, uid: str) -> str:
    """Why a Feature's status is not set by hand, with the status its Tasks give it."""
    view = _view(conn)
    state = view.by_uid[uid]
    return (f"{state['id']} is a Feature: its status follows its Tasks (now {STATUS_LABELS[state['status']]}). "
            'Move its Tasks instead, or cancel the Feature')


def _check_blockers(conn: sqlite3.Connection, uid: str, blockers: list[str]) -> None:
    if uid in blockers:
        raise ValueError('A Task cannot block itself')
    edges = {state['uid']: state['blockers'] for state in _states(conn)}
    seen, stack = set(), list(blockers)
    while stack:  # Does any new blocker wait, directly or not, on this Task?
        current = stack.pop()
        if current == uid:
            raise ValueError('That would make a cycle of blockers')
        if current not in seen:
            seen.add(current)
            stack.extend(edges.get(current, []))


def create(title: str, *, project: str, description: str = '', status: str = 'backlog', priority: str = 'P2',
           acceptance=(), tags=(), assignees=(), feature: str | None = None, blockers=(), kind: str = 'task',
           platform: str | None = None, actor: dict | None = None, workspace: str | None = None,
           generation_session: str | None = None) -> dict:
    """Put a new Task on the workspace's Board. A Feature (``kind='feature'``)
    groups Tasks and its status follows theirs, so it starts in Backlog
    whatever its criteria (ADR 0242). ``platform`` is the one its work needs
    (ADR 0438); None is any.

    ``generation_session`` attributes Generation to a Dispatched run without
    rewriting the caller's event session (ADR 0375).
    """
    actor = _actor(actor)
    title = _text(title, 'title', TITLE_CHARS, required=True)
    project = _project_name(project)
    description = _text(description, 'description', TEXT_CHARS)
    criteria = _criteria(acceptance)
    status = status_ref(status)
    kind = _kind(kind)
    platform = _platform(platform)
    if status not in ('backlog', 'ready'):
        raise ValueError('a new task starts in backlog or ready')
    if kind == 'feature' and status != 'backlog':
        raise ValueError("A Feature's status follows its Tasks: create it without a status, then its Tasks")
    if status == 'ready' and not criteria:
        raise ValueError('A task moves to ready only with at least one acceptance criterion')
    texts = _redacted([title, description, *criteria])
    data = {'title': texts[0], 'description': texts[1], 'project': project, 'status': status,
            'priority': _priority(priority), 'acceptance': texts[2:], 'tags': _tags(tags),
            'assignees': _assignees(assignees)}
    if kind == 'feature':
        data['kind'] = kind  # A Task's events stay as earlier releases wrote them.
    if platform:
        data['platform'] = platform
    if isinstance(generation_session, str) and generation_session:
        data['generation_session'] = generation_session
    with _writing(workspace) as conn:
        uid = uuid.uuid4().hex
        if feature:
            data['feature'] = _uid(conn, feature)
            _check_feature(conn, uid, data['feature'], kind)
        if blockers:
            data['blockers'] = [_uid(conn, b) for b in blockers]
            _check_blockers(conn, uid, data['blockers'])
        data['id'] = _draw_id(conn)
        _append(conn, uid, 'created', data, actor)
        _project(conn, uid)
        view = _view(conn)
    return view.public(view.by_uid[uid])


_UNSET = object()


def edit(task: str, *, title=_UNSET, description=_UNSET, project=_UNSET, priority=_UNSET, acceptance=_UNSET,
         position=_UNSET, kind=_UNSET, platform=_UNSET, actor: dict | None = None,
         workspace: str | None = None) -> dict:
    """Replace some of a Task's fields; each field keeps its last edit.
    ``kind`` makes a Task a Feature or a Feature without Tasks a Task again;
    ``platform`` None or empty lets any platform do the work (ADR 0438)."""
    fields = {}
    if title is not _UNSET:
        fields['title'] = _redacted([_text(title, 'title', TITLE_CHARS, required=True)])[0]
    if description is not _UNSET:
        fields['description'] = _redacted([_text(description, 'description', TEXT_CHARS)])[0]
    if project is not _UNSET:
        fields['project'] = _project_name(project)
    if priority is not _UNSET:
        fields['priority'] = _priority(priority)
    if acceptance is not _UNSET:
        fields['acceptance'] = _redacted(_criteria(acceptance))
    if position is not _UNSET:
        fields['position'] = None if position is None else float(position)
    if kind is not _UNSET:
        fields['kind'] = _kind(kind)
    if platform is not _UNSET:
        fields['platform'] = _platform(platform)
    if not fields:
        raise ValueError('Nothing to change: pass a field to edit')

    def check(conn, uid, state):
        feature = _is_feature(conn, uid)
        if fields.get('kind') == 'task' and feature and any(
                other['feature'] == uid for other in _states(conn)):
            raise ValueError(f"{state['id']} has Tasks of its own, so it stays a Feature: take them out first")
        if fields.get('kind') == 'feature' and not feature:
            if state['feature']:
                raise ValueError(f"{state['id']} belongs to a Feature, so it cannot be one: Features do not nest")
            holder = _held(conn, uid)
            if holder:
                raise ValueError(f"{state['id']} is held by {holder.get('name') or holder['session']}, so it "
                                 'cannot become a Feature until that claim ends')
        if 'acceptance' in fields and not fields['acceptance'] and state['status'] == 'ready' and not feature:
            raise ValueError('A Ready task keeps at least one acceptance criterion')
        if 'project' in fields and fields['project'] != state['project'] and state['checkpoints']:
            from .feature_branches import check_checkpoint
            check_checkpoint(conn, {**state, 'project': fields['project']})
    return _change(task, 'edited', fields, actor, workspace, check)


def dispatch_feature(task: str, on: bool, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    """Let the Dispatcher work a Feature, or stop it (ADR 0258): while it is
    on, devices take the Feature's frontier and review its Tasks. Only the
    person switches it; agents get no tool for it."""
    if not isinstance(on, bool):
        raise ValueError('on is true or false')
    if (actor or {}).get('kind', 'user') != 'user':
        raise PermissionError('Only the person lets the Dispatcher work a Feature')

    def check(conn, uid, state):
        if state.get('kind') != 'feature' and not _is_feature(conn, uid):
            raise ValueError(f"{state['id']} is not a Feature: the Dispatcher takes a standalone Task by itself")
    return _change(task, 'edited', {'dispatch': on}, actor, workspace, check)


def append(task: str, text: str, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    """Add text to the end of a Task's description. Appends from several
    agents at once all stay (ADR 0209)."""
    text = _redacted([_text(text, 'text', TEXT_CHARS, required=True)])[0]
    return _change(task, 'appended', {'text': text}, actor, workspace)


def move(task: str, status: str, *, position: float | None = None, actor: dict | None = None,
         workspace: str | None = None, generation_session: str | None = None) -> dict:
    """Move a Task to another status, and optionally to a position in it.

    ``generation_session`` attributes Generation to a Dispatched run without
    rewriting the caller's event session used for holder checks (ADR 0375).
    """
    status = status_ref(status)
    actor = _actor(actor)
    data = {'status': status}
    if position is not None:
        data['position'] = float(position)
    if isinstance(generation_session, str) and generation_session:
        data['generation_session'] = generation_session

    def check(conn, uid, state):
        if actor['kind'] == 'agent':
            session = actor['session']
            holder = state['holder'] or {}
            if holder.get('session') == session:
                if holder.get('landing'):
                    raise PermissionError('A landing session hands its result to Land in a checkpoint')
            else:
                # A live other claim blocks every non-holder, including a session that
                # lost this Task earlier (ADR 0351 / T-j1q82). Name that holder; do not
                # tell them to claim again while the claim is live. With no live holder,
                # a lost session may move like any bystander (Done→Ready, person-assigned).
                live = _held(conn, uid)
                if live:
                    who = live.get('name') or live.get('session') or 'another session'
                    raise PermissionError(
                        f"{state['id']} is held by {who}: only that session, "
                        'the person or Istaryo can move it while the claim is live')
        if _is_feature(conn, uid):
            # Only Cancelled is set by hand; a move out of it hands the status back to the Tasks (ADR 0242).
            if status != 'cancelled' and state['status'] != 'cancelled':
                raise ValueError(_following(conn, uid))
            return
        if status == 'ready' and not state['acceptance']:
            raise ValueError('A task moves to ready only with at least one acceptance criterion')
        if status == 'done' and actor['kind'] == 'agent':
            # A Dispatched reviewer holds a Task in Review while it checks it (ADR 0221).
            if (state['holder'] or {}).get('session') == actor['session'] and state['status'] != 'review':
                raise PermissionError('Move it to Review first: another session or the user marks it Done')
            if actor['session'] in (state['worked_by'], state.get('submitted_by')):
                raise PermissionError('The session that did the work does not mark it Done: '
                                      'another session or the user does')
        if status in ('in_progress', 'review', 'done'):
            from .feature_branches import starting
            starting(conn, state)
    return _change(task, 'moved', data, actor, workspace, check)


def tag(task: str, *, add=(), remove=(), actor: dict | None = None, workspace: str | None = None) -> dict:
    data = {'add': _tags(add), 'remove': _tags(remove)}
    if not data['add'] and not data['remove']:
        raise ValueError('Name tags to add or remove')
    return _change(task, 'tagged', data, actor, workspace,
                   lambda conn, uid, state: _limit(len(_set_changes(state['tags'], data)), TAGS, 'tags'))


def assign(task: str, *, add=(), remove=(), actor: dict | None = None, workspace: str | None = None,
           check=None) -> dict:
    """Change assignees. ``check(conn, uid, state)`` runs in the same write
    as the assignment and may refuse it (for example the review-round
    hand-off that must see Ready, no holder, and the return still being
    the operative Ready placement, ADR 0304). Only the person takes ``user``
    off a Task (ADR 0343): an agent that did would hand the person's Task to
    ``next`` and the Dispatcher."""
    data = {'add': _assignees(add), 'remove': _assignees(remove)}
    if not data['add'] and not data['remove']:
        raise ValueError('Name assignees to add or remove')
    if 'user' in data['remove'] and _actor(actor)['kind'] == 'agent':
        raise PermissionError('Only the person takes user off a Task: comment to user to ask for it, or for '
                              'Ready for pickup')

    def gates(conn, uid, state):
        _limit(len(_set_changes(state['assignees'], data)), ASSIGNEES, 'assignees')
        if check:
            check(conn, uid, state)

    return _change(task, 'assigned', data, actor, workspace, gates)


def link(task: str, *, feature=_UNSET, add_blockers=(), remove_blockers=(), actor: dict | None = None,
         workspace: str | None = None, check=None) -> dict:
    """Put a Task in a Feature (``''`` takes it out) and add or remove the
    Tasks that block it."""
    if feature is _UNSET and not add_blockers and not remove_blockers:
        raise ValueError('Nothing to link: pass a feature or blockers')

    def links(conn, uid):
        data = {}
        if feature is not _UNSET:
            data['feature'] = _uid(conn, feature) if feature else None
            state = _state(conn, uid)
            _check_feature(conn, uid, data['feature'], state.get('kind'))
            if data['feature'] != state['feature'] and state['checkpoints']:
                from .feature_branches import check_checkpoint
                check_checkpoint(conn, {**state, 'feature': data['feature']})
        if add_blockers:
            data['add_blockers'] = [_uid(conn, b) for b in add_blockers]
            _check_blockers(conn, uid, data['add_blockers'])
        if remove_blockers:
            data['remove_blockers'] = [_uid(conn, b) for b in remove_blockers]
        return data
    return _change(task, 'linked', links, actor, workspace, check)


def _keep_persons_question(actor: dict | None):
    """A check that refuses an agent's change of the Blocked mark while it
    asks a Question that waits for the person however long: ``security``,
    ``data-loss``, ``spending`` or ``access`` (ADRs 0256, 0343). The person's
    answer clears it; a ``decision`` Question an agent may still settle."""
    agent = _actor(actor)['kind'] == 'agent'

    def check(conn, uid, state):
        from .questions import ASSUMABLE, pending
        asked = pending(state) if agent else None
        if asked and asked.get('category') != ASSUMABLE:
            raise PermissionError(f"{state['id']} waits for the person's answer to a {asked.get('category')} "
                                  'Question: only the person clears it, on Needs you or with istaryo tasks answer')
    return check


def block(task: str, reason: str, *, options=None, recommendation=None, category=None,
          stopgap: str | None = None, actor: dict | None = None,
          workspace: str | None = None) -> dict:
    """Mark a Task Blocked; it keeps its status. With ``options`` the mark
    is a Question to the person (ADR 0256): the reason is its text, two to
    four options, the ``recommendation`` (one of them) and a ``category``.
    ``stopgap`` ties a restore Question to a device-local stopgap id."""
    if options is not None or recommendation not in (None, '') or category:
        text, question = _question(reason, options or [], recommendation, category)
        if stopgap:
            question['stopgap'] = str(stopgap)
        return _change(task, 'blocked', {'reason': text, 'question': question}, actor, workspace,
                       _keep_persons_question(actor))
    reason = _redacted([_text(reason, 'reason', CRITERION_CHARS)])[0]
    if not reason:
        raise ValueError('Say why it is blocked: a reason is required')
    return _change(task, 'blocked', {'reason': reason}, actor, workspace, _keep_persons_question(actor))


def unblock(task: str, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    return _change(task, 'unblocked', {}, actor, workspace, _keep_persons_question(actor))


def delete(task: str, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    """Delete a Task: only the user may. Its events keep their ids and kinds
    and lose their content; the deletion stays as a tombstone (ADR 0209)."""
    actor = _actor(actor)
    if actor['kind'] != 'user':
        raise PermissionError('Only the user deletes tasks: cancel it instead')
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        state = _state(conn, uid)
        conn.execute("UPDATE events SET data = '{}' WHERE task = ?", (uid,))
        _append(conn, uid, 'deleted', {'id': state['id']}, actor)
        _project(conn, uid)
    return {'id': state['id'], 'deleted': True}
