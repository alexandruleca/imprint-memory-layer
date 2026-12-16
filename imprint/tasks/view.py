"""Reading the Board: every Task as read at one moment, its claim live, Stalling or Stale by its lease."""

from __future__ import annotations

import json
import sqlite3
import time
from functools import cached_property

from .. import config, page_reading
from ..sqlite_rows import fetch
from . import actors
from .state import _short
from .store import PRIORITIES, STATUSES, _events, _events_of, _reading, _state, _states, _uid, _workspace, task_ref
from .validation import _priority, project_filter, status_ref


ARCHIVE_DAYS = 14


def _order(state: dict) -> tuple:
    position = state.get('position')
    return (PRIORITIES.index(state['priority']), position is None, position or 0, state['created_hlc'])


def _archived(state: dict, now: float) -> bool:
    ended = state['ended_at']
    if ended is None or now - ended <= ARCHIVE_DAYS * 86400:
        return False
    if state['status'] == 'done':
        # A Feature with finished Tasks can still be waiting for publication.
        if any(entry.get('mode') == 'branch' and entry.get('branch') and entry.get('landing') != 'landed'
               for entry in (state.get('branches') or {}).values()):
            return False
        since = max(ended, state.get('_landing_at', 0))
        if any(q.get('landing') and q['at'] > since for q in state.get('questions', ())):
            return False  # keep the landing Question and its resumption available past the archive date
    return True


def _minutes(key: str) -> float:
    from ..config_schema import resolve
    return float(resolve(key)[0]) * 60


def _leases(conn: sqlite3.Connection | None, states: list[dict]) -> dict:
    """The leases of the claims ``states`` hold, by claim. The store keeps
    every lease there ever was, thousands of them for a few Tasks at work."""
    claims = [state['holder']['claim'] for state in states if state.get('holder')]
    if conn is None or not claims:
        return {}
    found = fetch(conn, 'SELECT * FROM leases WHERE claim IN (SELECT value FROM json_each(?))', (json.dumps(claims),))
    return {lease['claim']: lease for lease in found}


def _view(conn: sqlite3.Connection | None) -> '_View':
    """The Board as ``conn`` reads it, or as the page reading it is in
    already read it: a page sees every Task as it stood at one moment. Its
    rows may share their lists, so none is changed in place."""
    def read() -> _View:
        states = _states(conn)
        return _View(states, _leases(conn, states))
    board = getattr(conn, 'board', None)
    return read() if board is None else page_reading.once(('board', board), read)


STARTED = ('in_progress', 'review', 'done')


def _follow(feature: dict, tasks: list[dict]) -> None:
    """Give a Feature the status its Tasks add up to (ADR 0242): Backlog
    with none or only Backlog ones, Ready once one is Ready, In progress
    once one is started, Done once every Task not Cancelled is Done. A
    Cancelled Feature stays Cancelled: that is the one status set by hand."""
    if feature['status'] == 'cancelled':
        return
    live = [t for t in tasks if t['status'] != 'cancelled']
    # Derive reopening from membership, including a link, a project change
    # or a child synced after a peer published. Work creates the ref lazily.
    for project, entry in (feature.get('branches') or {}).items():
        proof = entry.get('verification') or {}
        if (entry.get('landing') == 'landed' and proof.get('landed')
                and any(t['project'] == project and t['id'] not in entry.get('published', {}) for t in live)):
            reopened = dict(entry, landing='open', branch=None, verification={}, reopened_from=proof['landed'])
            feature['branches'] = {**feature['branches'], project: reopened}
    statuses = {t['status'] for t in live}
    if live and statuses == {'done'}:
        status = 'done'
    elif statuses & set(STARTED):
        status = 'in_progress'
    elif 'ready' in statuses:
        status = 'ready'
    else:
        status = 'backlog'
    feature['status'] = status
    feature['ended_at'] = max(t['ended_at'] or t['status_at'] for t in live) if status == 'done' else None
    feature['status_at'] = max([feature['created_at'], *(t['status_at'] for t in tasks)])


class _View:
    """Every Task of a store as read once, at one moment: uids resolve to
    ids, Tasks look up their blockers and Features, each Feature has the
    status its Tasks add up to (ADR 0242), and each claim is live, Stalling
    or Stale by its lease (ADR 0210)."""

    def __init__(self, states: list[dict], leases: dict | None = None):
        self.by_uid = {state['uid']: state for state in states}
        self.by_id = {state['id']: state for state in states}
        self.blocked_by: dict[str, list[str]] = {}
        for state in states:
            for blocker in dict.fromkeys(state['blockers']):
                self.blocked_by.setdefault(blocker, []).append(state['id'])
        self.histories: dict[str, list[dict]] = {}
        self.leases = leases or {}
        self.now = time.time()
        self.device = actors._device()
        self.limits = None
        # A Feature is created as one, or is a Task other Tasks belong to.
        self.tasks_of: dict[str, list[dict]] = {}
        for state in states:
            if state['feature'] in self.by_uid:
                self.tasks_of.setdefault(state['feature'], []).append(state)
        self.features = {uid for uid, state in self.by_uid.items()
                         if state.get('kind') == 'feature' or uid in self.tasks_of}
        for uid in self.features:
            _follow(self.by_uid[uid], self.tasks_of.get(uid, []))

    def claim(self, state: dict) -> tuple[bool, bool]:
        """(stalling, stale) for the Task's claim."""
        why, stalling = self._judge(state)
        return stalling, why is not None

    def stale_why(self, state: dict) -> str | None:
        """Why the Task's claim is Stale: ``ended`` (its process ended on this
        device), ``lease`` (its lease went unrenewed) or ``idle`` (no progress
        for ``tasks.stale_minutes``); None while it is live."""
        return self._judge(state)[0]

    def holder_alive_here(self, state: dict) -> bool:
        """Whether the claim's lease was last renewed on this device by a
        process that is still alive."""
        holder = state.get('holder')
        lease = (self.leases.get(holder['claim']) or {}) if holder else {}
        if lease.get('device') != self.device or not lease.get('pid'):
            return False
        from ..processes import is_alive
        return is_alive(lease['pid'])

    def _judge(self, state: dict) -> tuple[str | None, bool]:
        holder = state.get('holder')
        if not holder:
            return None, False
        if self.limits is None:
            self.limits = (_minutes('tasks.lease_minutes'), _minutes('tasks.stalling_minutes'),
                           _minutes('tasks.stale_minutes'))
        lease_limit, stalling_limit, stale_limit = self.limits
        lease = self.leases.get(holder['claim']) or {}
        renewed, active = self._freshness(holder, lease)
        if lease.get('device') == self.device and lease.get('pid'):
            from ..processes import is_alive
            if not is_alive(lease['pid']):
                return 'ended', False  # Its process ended on this device: released at once.
        if self.now - renewed > lease_limit:
            return 'lease', False
        if self.now - active > stale_limit:
            return 'idle', False
        return None, self.now - active > stalling_limit

    def _freshness(self, holder: dict, lease: dict) -> tuple[float, float]:
        """When the claim was last known live here, and when it last made
        progress, on this device's clock (ADR 0360). A remote lease is live
        from when this device received its latest renewal. The holder's
        progress is on the holder's clock, as is the renewal's stamp, so the
        gap between that stamp and the renewal's arrival moves it onto this
        clock, never past the arrival. A local lease, and a remote claim
        whose lease this device has never held, keep the holder's times."""
        received = float(lease.get('received_at') or 0)
        progress = max(holder['progress_at'], lease.get('active_at') or 0)
        if lease.get('device') and lease['device'] != self.device and received > 0:
            stamped = float(lease.get('stamped_at') or lease.get('renewed_at') or received)
            return received, min(progress + received - stamped, received)
        return max(holder['since'], lease.get('renewed_at') or 0), progress

    def id(self, uid: str | None) -> str | None:
        state = self.by_uid.get(uid) if uid else None
        return state['id'] if state else None

    @cached_property
    def branch_warnings(self) -> dict[str, list[dict]]:
        from .feature_trials import warnings
        return warnings(self)

    def public(self, state: dict) -> dict:
        shown = {key: value for key, value in state.items() if key not in ('uid', 'appended', '_landing_at', '_trials')}
        shown['description'] = '\n\n'.join(part for part in [state['description'], *state['appended']] if part)
        shown['platform'] = state.get('platform')  # a projection stored by an earlier release has none (ADR 0438)
        shown['feature'] = self.id(state['feature'])
        shown['feature_title'] = self.by_uid[state['feature']]['title'] if shown['feature'] else None
        if shown['feature']:
            # Keep each Task and its repository's Feature state in the same Board snapshot.
            parent = self.by_uid[state['feature']]
            entry = (parent.get('branches') or {}).get(state['project'])
            past = (entry or {}).get('published', {}).get(state['id'])
            if past:
                shown['feature_branch'] = dict(branch=past['branch'], base=past['base'], mode='branch',
                                               landing='landed', cancelled=False)
            elif entry and entry.get('branch'):
                current = dict(entry, cancelled=parent['status'] == 'cancelled')
                current.pop('published', None)
                shown['feature_branch'] = current
        shown['blockers'] = [i for i in map(self.id, state['blockers']) if i]
        shown['open_blockers'] = [self.id(uid) for uid in state['blockers']
                                  if uid in self.by_uid and self.by_uid[uid]['status'] != 'done']
        children = self.tasks_of.get(state['uid'], [])
        feature = state['uid'] in self.features
        shown['kind'] = 'feature' if feature else 'task'
        mark = shown.pop('ready_to_go', None)
        if mark and not feature:
            shown['ready_at'] = mark['at']
        # Whether the person lets the Dispatcher work it, on a Feature only (ADR 0258).
        shown.pop('dispatch', None)
        shown.pop('branches', None)
        if feature:
            shown['dispatch'] = state.get('dispatch') is True
            # Feature branch state per project (branch, base, mode, pause, landing).
            branches = state.get('branches') or {}
            if isinstance(branches, dict) and branches:
                shown['branches'] = {
                    project: {key: value for key, value in entry.items()
                              if key in ('branch', 'base', 'mode', 'paused', 'landing', 'verification', 'reopened_from')}
                    for project, entry in branches.items() if isinstance(entry, dict) and entry
                }
        if feature or shown['feature']:
            warnings = self.branch_warnings.get(state['uid'] if feature else state['feature'], ())
            relevant = [row for row in warnings if feature or row['project'] == state['project']]
            if relevant:
                shown['branch_warnings'] = relevant
        shown['tasks'] = sorted(s['id'] for s in children)
        shown['blocking'] = sorted(self.blocked_by.get(state['uid'], []))
        live = [s for s in children if s['status'] != 'cancelled']
        shown['progress'] = {'done': sum(1 for s in live if s['status'] == 'done'),
                             'working': sum(1 for s in live if s['status'] in ('in_progress', 'review')),
                             'total': len(live)} if feature else None
        stalling, stale = self.claim(state)
        holder = state.get('holder')
        shown['stalling'], shown['stale'] = stalling, stale
        shown['holder'] = None if stale or not holder else {**_short(holder), 'progress_at': holder['progress_at']}
        if shown['holder'] and holder.get('landing'):
            shown['holder']['landing'] = True
        if stale:
            shown['previous_holder'] = _short(holder)
        shown.pop('lost_claims', None)
        shown.pop('taken_over', None)
        return shown


def get(task: str, workspace: str | None = None) -> dict:
    with _reading(workspace) as conn:
        if page_reading.current() is not None and (state := _view(conn).by_id.get(task_ref(task))):
            return _view(conn).public(state)  # a former id, or none, is looked up in the store below
        uid = _uid(conn, task)
        view = _view(conn)
    return view.public(view.by_uid[uid])


def project_of(task: str, workspace: str | None = None) -> str:
    """A Task's project without computing claims or linked Task state."""
    with _reading(workspace) as conn:
        if conn is not None:
            conn.execute('BEGIN')  # Resolve the current id and projection in the same snapshot.
        return _state(conn, _uid(conn, task))['project']


def project_names(workspace: str | None = None) -> set[str]:
    """Projects from all Board Tasks, including archived ones."""
    with _reading(workspace) as conn:
        if conn is None:
            return set()
        return {name for name, in conn.execute("SELECT DISTINCT json_extract(state, '$.project') FROM tasks")}


def get_uid(uid: str, workspace: str | None = None) -> dict:
    """A Task by its stable Board identity (not the public id, which a sync
    collision can move to another Task)."""
    with _reading(workspace) as conn:
        if conn is None or conn.execute('SELECT 1 FROM tasks WHERE uid = ?', (uid,)).fetchone() is None:
            raise LookupError(f'No task {uid}')
        view = _view(conn)
    return view.public(view.by_uid[uid])


def related(task: str, workspace: str | None = None) -> dict[str, dict]:
    """The Tasks one Task links to, by id: its Feature, the Feature's Tasks
    when it is one, the Tasks it waits on and those that wait on it, each
    with what a link to it shows."""
    with _reading(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
    state = view.by_uid[uid]
    linked = [state['feature'], *state['blockers'],
              *(s['uid'] for s in view.by_uid.values() if s['feature'] == uid or uid in s['blockers'])]
    found = {}
    for other in linked:
        other_state = view.by_uid.get(other) if other else None
        if other_state and other != uid:
            found[other_state['id']] = {**{key: other_state[key] for key in ('title', 'status', 'priority', 'project')},
                                        'stale': view.claim(other_state)[1], 'blocked': other_state['blocked'] is not None}
    return found


def claimed_by(sessions: list[str], workspace: str | None = None) -> dict[str, list[str]]:
    """The Tasks each agent session claimed on the Board, by session, in the order it claimed them."""
    if not sessions:
        return {}
    with _reading(workspace) as conn:
        if conn is None:
            return {}
        rows = conn.execute(f"SELECT task, session FROM events WHERE kind = 'claimed' AND session IN "
                            f"({','.join('?' * len(sessions))}) ORDER BY hlc", sessions).fetchall()
        view = _view(conn)
    found: dict[str, list[str]] = {}
    for row in rows:
        task = view.id(row['task'])
        if task and task not in found.setdefault(row['session'], []):
            found[row['session']].append(task)
    return found


def _contains(state: dict, text: str) -> bool:
    haystack = ' '.join([state['id'], *state.get('former_ids', []), state['title'], state['description'],
                         *state['appended'], *state['acceptance'], *state['tags']]).lower()
    return text.lower() in haystack


def listing(*, project: str | None = None, feature: str | None = None, tag: str | None = None,
            status: str | None = None, priority: str | None = None, assignee: str | None = None,
            holder: str | None = None, text: str | None = None, archived: bool = False,
            workspace: str | None = None) -> list[dict]:
    """The workspace's Tasks that match every filter given, in Board order.
    Done and Cancelled Tasks that ended more than 14 days ago are left out
    unless ``archived``."""
    with _reading(workspace) as conn:
        view = _view(conn)
        feature_uid = _uid(conn, feature) if feature else None
    states, now = list(view.by_uid.values()), view.now
    project = project_filter(project)
    status = status_ref(status) if status else None
    priority = _priority(priority) if priority else None
    tag = tag.strip().lower() if tag else None
    assignee = assignee.strip().lower() if assignee else None
    holder = holder.strip().lower() if holder else None
    held_by = {}
    if holder:
        for s in states:
            live = s.get('holder') if not view.claim(s)[1] else None
            held_by[s['uid']] = {(live.get('name') or '').lower(), (live.get('session') or '').lower()} if live else set()
    found = [s for s in states
             if (archived or not _archived(s, now))
             and (not holder or holder in held_by[s['uid']])
             and (not project or s['project'] == project)
             and (not feature_uid or s['feature'] == feature_uid)
             and (not tag or tag in s['tags'])
             and (not status or s['status'] == status)
             and (not priority or s['priority'] == priority)
             and (not assignee or assignee in s['assignees'])
             and (not text or _contains(s, text))]
    return [view.public(s) for s in sorted(found, key=_order)]


def board(*, project: str | None = None, workspace: str | None = None, **filters) -> dict:
    """The workspace's Tasks laid out by status, and its Features beside
    them: a Feature's status follows its Tasks, so it has no column (ADR 0242)."""
    name = _workspace(workspace)
    columns = {status: [] for status in STATUSES}
    features = []
    for state in listing(project=project, workspace=name, **filters):
        if state['kind'] == 'feature':
            features.append(state)
        else:
            columns[state['status']].append(state)
    return {'workspace': name, 'columns': columns, 'features': features}


def histories(refs, kinds=None, workspace: str | None = None) -> dict[str, list[dict]]:
    """Several Tasks' events by Task id, oldest first, read at once;
    ``kinds`` only, when given. An id the Board does not hold is left out."""
    with _reading(workspace) as conn:
        if conn is None:
            return {}
        uids = {state['id']: uid for uid, state in _view(conn).by_uid.items()}
        named = {ref: uids[ref] for ref in refs if ref in uids}
        found = _events_of(conn, named.values(), kinds)
        return {ref: found[uid] for ref, uid in named.items()}


def history(task: str, workspace: str | None = None) -> list[dict]:
    """A Task's events, oldest first."""
    with _reading(workspace) as conn:
        uid = _uid(conn, task)
        if page_reading.current() is None:
            return _events(conn, uid)
        histories = _view(conn).histories  # read again after a change, with the Board
        if uid not in histories:
            histories[uid] = _events(conn, uid)
        return histories[uid]
