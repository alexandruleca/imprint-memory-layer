"""What waits for the person wakes Mend first (ADR 0494).

With Mend's decisions on (ADR 0491), each Needs-you row a mending could end is
offered to one once for each version of its reason, after
``dispatch.mend.waiting_minutes``. One mending takes the rows of one project,
up to ``BATCH``, those that hold up most Tasks first; what it can settle it
settles, and the rest it leaves with the person and says why.

Rows are read in the background (``look``) and a pass takes what the last look
found, so neither the Dispatcher nor the Needs-you page waits for them. Every
row is reserved on the Board before the session starts (``tasks.mend``), so
two paired devices never look at the same one. Permission prompts, workspace
approvals and symptoms are not among them: the first two are the person's to
give, the last start mendings of their own (ADR 0311).
"""

from __future__ import annotations

import hashlib
import sys
import threading
import time
from collections import defaultdict

from .. import tasks
from ..device import current
from ..page_reading import page_reading
from ..tasks import mend as board_mend
from ..tasks import settlements
from . import store

KIND = 'waiting'
# Each kind of row a mending looks at, with the decision that ends it when one does;
# repairs, instructions or the person end the others.
ROWS = {'question': 'settle_question', 'assigned': 'hand_back', 'fed': 'release_follow_up',
        'comment': 'settle_comments', 'review': None, 'stale': None, 'blocker': None, 'merge': None, 'landing': None}
BATCH = 10
# Seconds a look at what waits stands for; rows wait for minutes before they are offered at all.
REFRESH = 300.0
SETTING = 'dispatch.mend.waiting_minutes'
DEFAULT_MINUTES = 30

# What a Question only the person answers is about.
_ABOUT = {'security': 'security', 'data-loss': 'losing data', 'spending': 'spending money'}
# How long Mend may take to look at a row before it counts as the person's.
LOOKS_WITHIN = 24 * 3600.0

_lock = threading.Lock()
_found: dict[str, tuple[float, list[dict]]] = {}  # workspace -> (when, the rows a mending could take)
_looking: dict[str, threading.Thread] = {}


def _minutes() -> int:
    from ..config_schema import resolve
    try:
        return int(resolve(SETTING)[0])
    except (ValueError, TypeError, KeyError):
        return DEFAULT_MINUTES


def reset() -> None:
    """Forget what was found, once any look under way has ended (tests)."""
    for thread in list(_looking.values()):
        thread.join()
    _found.clear()


def _key(row: dict) -> str:
    """The row's identity on its Task: its id without the Task's own, which
    sync may change."""
    return hashlib.sha256(f"{KIND}:{row['id'].replace(':' + row['task'], '', 1)}".encode()).hexdigest()


_STAYS = {'limit': 'Mend settled this twice already, so it is yours now.', 'taken back': 'You took this back from Mend.'}


def _persons(row: dict, state: dict, events: list[dict]) -> str | None:
    """Why no mending on any device would end this row, in the words the
    person reads beside it, ``''`` when there is nothing to tell them; None
    when one could. What ``settlements`` would refuse in any case is not
    offered: it would only spend a session."""
    if state.get('kind') == 'feature' or state['status'] == 'cancelled' or state.get('holder'):
        return ''
    asked = tasks.pending_question(state)
    if asked and asked.get('category') not in settlements.CATEGORIES:
        return f"Only you answer a question about {_ABOUT.get(asked.get('category'), asked.get('category'))}."
    if row['kind'] == 'question' and (not asked or asked['id'] not in row['id'] or asked.get('stopgap')
                                      or asked['by'].get('kind') != 'agent'):
        return ''  # answered or assumed already, or Istaryo's own question to the person
    if settlements.assigned_by(events) == 'user':
        return 'You took this task yourself.'
    decision = ROWS[row['kind']]
    if decision and (why := settlements.stays(events, decision)):
        return _STAYS[why]
    return None


def _for_mend(row: dict, state: dict, workspace: str) -> bool:
    """Whether a mending on this device could end this row now."""
    from . import mending
    if mending.left_elsewhere(state, workspace):
        return False
    events = tasks.history(state['id'], workspace=workspace)
    # One mending at a time on a Task, on any device: not its other rows while one is being looked at.
    return (_persons(row, state, events) is None and not board_mend.under_way(events)
            and board_mend.available_in(events, _key(row), kept=None))


def _held_up(states: dict[str, dict]) -> dict[str, int]:
    """How many open Tasks wait for each Task, directly or through others."""
    waiters = defaultdict(set)
    for state in states.values():
        if state['status'] not in settlements.ENDED:
            for blocker in state.get('blockers') or []:
                waiters[blocker].add(state['id'])
    counts = {}
    for task in list(waiters):
        seen, ahead = {task}, [task]
        while ahead:
            for waiter in waiters.get(ahead.pop(), ()):
                if waiter not in seen:
                    seen.add(waiter)
                    ahead.append(waiter)
        counts[task] = len(seen) - 1
    return counts


def look(workspace: str) -> list[dict]:
    """Read what waits for the person in ``workspace`` and keep the rows a
    mending could take, those that hold up most Tasks first."""
    from .. import needs_you
    found = []
    with page_reading():
        states = {state['id']: state for state in tasks.listing(workspace=workspace)}
        held_up = _held_up(states)
        for row in needs_you.task_rows(workspace):
            if row['kind'] not in ROWS or not row.get('task'):
                continue
            try:
                state = states.get(row['task']) or tasks.get(row['task'], workspace=workspace)
                if not _for_mend(row, state, workspace):
                    continue
            except LookupError:
                continue
            found.append({**{key: row[key] for key in ('id', 'kind', 'task', 'title', 'reason', 'project')},
                          'since': row['since'] or 0.0, 'status': state['status'], 'status_at': state['status_at'],
                          'priority': state.get('priority'), 'holds_up': held_up.get(row['task'], 0)})
    found.sort(key=lambda row: (-row['holds_up'], row['priority'] or 'P9', row['task'], row['since']))
    with _lock:
        _found[workspace] = (time.time(), found)
    return found


def _look_soon(workspace: str) -> None:
    def run():
        try:
            look(workspace)
        except Exception as error:  # a background look must never take the server down
            print(f'[imprint] mend could not read what waits for the person in {workspace}: {error}',
                  file=sys.stderr, flush=True)
            with _lock:  # not again at once
                _found[workspace] = (time.time(), [])
        finally:
            with _lock:
                _looking.pop(workspace, None)
    with _lock:
        if workspace in _looking:
            return
        thread = _looking[workspace] = threading.Thread(target=run, name=f'mend-waiting-{workspace}', daemon=True)
        thread.start()


def _symptom(workspace: str, project: str | None, rows: list[dict]) -> dict:
    names = hashlib.sha256('\n'.join(row['id'] for row in rows).encode()).hexdigest()[:12]
    count = len(rows)
    facts = '; '.join(f"{row['task']}: {row['reason']}" for row in rows)
    return {'kind': KIND, 'id': f'{KIND}:{workspace}:{project}:{names}', 'task': None,
            'title': f"{count} thing{'' if count == 1 else 's'} waiting for you in {project}",
            'facts': facts, 'reason': facts, 'since': min(row['since'] for row in rows), 'project': project,
            'workspace': workspace, 'device': current()['id'], 'rows': rows}


def _batch(rows: list[dict]) -> list[dict]:
    """The first ``BATCH`` rows, a Task's rows together."""
    by_task = defaultdict(list)
    for row in rows:
        by_task[row['task']].append(row)
    taken: list[dict] = []
    for ours in by_task.values():
        if not taken or len(taken) + len(ours) <= BATCH:
            taken += ours[:BATCH]
    return taken


def due(workspace: str, *, busy=(), now: float | None = None) -> list[dict]:
    """What a mending could take in ``workspace`` now, one symptom per project,
    the project whose rows hold up most first. ``busy`` names Tasks something
    else is on: a session, or a symptom with a mending of its own to come.
    Answers from the last look and starts another when that one is old."""
    from . import decisions
    minutes = _minutes()
    if minutes <= 0 or not decisions.allowed(workspace):
        return []
    at = time.time() if now is None else now
    looked, rows = _found.get(workspace, (0.0, []))
    if not 0 <= time.time() - looked < REFRESH:
        _look_soon(workspace)
    by_project = defaultdict(list)
    for row in rows:
        if at - row['since'] >= minutes * 60 and row['task'] not in busy:
            by_project[row['project']].append(row)
    return [_symptom(workspace, project, _batch(ours)) for project, ours in by_project.items()]


def _still(row: dict, workspace: str) -> bool:
    """Whether the row found earlier waits yet: cheap reads of its Task only."""
    from .. import needs_you
    try:
        state = tasks.get(row['task'], workspace=workspace)
    except LookupError:
        return False
    mark = f"{'read:' if row['kind'] == 'comment' else needs_you.DISMISSED}{row['id']}"
    if not tasks.unseen('user', [mark], workspace=workspace):
        return False
    if row['kind'] == 'assigned' and 'user' not in state['assignees']:
        return False
    if row['kind'] not in ('question', 'comment', 'assigned') and state['status_at'] != row['status_at']:
        return False
    return _for_mend(row, state, workspace)


def still(symptom: dict) -> dict | None:
    """``symptom`` with the rows that wait yet, or None when none does or
    the person has switched the decisions off."""
    from . import decisions
    workspace = symptom['workspace']
    rows = [row for row in symptom['rows'] if _still(row, workspace)] if decisions.allowed(workspace) else []
    if ended := {row['id'] for row in symptom['rows']} - {row['id'] for row in rows}:
        with _lock:  # not offered again before the next look
            looked, found = _found.get(workspace, (0.0, []))
            _found[workspace] = (looked, [row for row in found if row['id'] not in ended])
    return _symptom(workspace, symptom['project'], rows) if rows else None


# ── Reservations on the Board ──────────────────────────────────


def reserve(symptom: dict, *, duration: float) -> dict[str, str]:
    """Reserve each row on its Task for this device: row id -> reservation."""
    claims = {}
    for row in symptom['rows']:
        try:
            event = board_mend.claim(row['task'], _key(row), symptom['workspace'], duration=duration, kept=None)
        except LookupError:
            continue
        if event:
            claims[row['id']] = event['id']
    with _lock:
        _found.pop(symptom['workspace'], None)  # what is left to take has changed
    return claims


def _attempt(row: dict, claim: str | None, workspace: str) -> dict | None:
    """The reservation ``claim`` of ``row`` as the Board holds it, or None when it lost or ended unused."""
    if not claim:
        return None
    try:
        found = board_mend.attempts(row['task'], _key(row), workspace, kept=None)
    except LookupError:
        return None
    return next((attempt for attempt in found if attempt['id'] == claim), None)


def keep_held(symptom: dict, claims: dict[str, str]) -> tuple[dict | None, dict[str, str]]:
    """``symptom`` and ``claims`` without the Tasks a paired device reserved
    first. A Task is looked at on one device only: losing one of its rows
    gives the others back."""
    workspace = symptom['workspace']
    lost = {row['task'] for row in symptom['rows'] if not _attempt(row, claims.get(row['id']), workspace)}
    rows = [row for row in symptom['rows'] if row['task'] not in lost]
    _finish([row for row in symptom['rows'] if row['task'] in lost], claims, workspace, 'stopped',
            'a paired device looks at this Task')
    if not rows:
        return None, {}
    return _symptom(workspace, symptom['project'], rows), {row['id']: claims[row['id']] for row in rows}


def _finish(rows: list[dict], claims: dict[str, str], workspace: str, outcome: str, text: str, **more) -> int:
    count = 0
    for row in rows:
        if claims.get(row['id']):
            try:
                count += board_mend.finish(row['task'], _key(row), workspace, claims[row['id']], outcome, text,
                                           kept=None, **more)
            except LookupError:
                pass  # the Task was deleted meanwhile
    return count


def _of(run: dict) -> tuple[list[dict], dict[str, str]]:
    from . import mending
    symptom = mending.symptom_of(run) or {}
    return symptom.get('rows') or [], mending._refs(run).get('mend_claims') or {}


def holds(run: dict) -> bool:
    """Whether the mending still has a row of its own, looked at or not."""
    rows, claims = _of(run)
    return any(_attempt(row, claims.get(row['id']), run['workspace']) for row in rows)


def open_rows(run: dict, task: str) -> list[dict]:
    """The rows on ``task`` this mending was given and has not left with the person."""
    rows, claims = _of(run)
    return [row for row in rows if row['task'] == task
            and (attempt := _attempt(row, claims.get(row['id']), run['workspace'])) and attempt['outcome'] is None]


def leave(run: dict, task: str, why: str) -> None:
    """Record that what waits on ``task`` needs the person, and why. Nothing
    on the Task changes, and no mending is offered these rows again."""
    _finish(open_rows(run, task), _of(run)[1], run['workspace'], 'mended', why, left=True)


def finish(run: dict, outcome: str, text: str) -> None:
    """End the reservations of the rows the mending has not left with the person itself."""
    rows, claims = _of(run)
    _finish(rows, claims, run['workspace'], outcome, text)


# ── For the person's list ──────────────────────────────────────

# The events ``_persons`` and a row's reservations are read from.
_READ = ('created', 'assigned', 'mend_claimed', 'mend_finished', settlements.DECIDED, settlements.CHANGED)
LEFT, YOURS, LOOKING = 'left', 'yours', 'looking'


def _decides_at(workspace: str) -> tuple[bool, bool]:
    """Whether Mend looks at what waits in ``workspace`` on this device, and on a paired one."""
    from . import decisions
    here = current()['id']
    return (_minutes() > 0 and decisions.allowed(workspace),
            any(d['decides'] for d in tasks.dispatching(workspace) if d['device'] != here))


def mark(rows: list[dict], workspace: str, *, now: float | None = None) -> None:
    """Say on each Needs-you row of ``workspace`` where Mend stands with it,
    as ``row['mend']`` (ADR 0497): ``left`` with the person, ``yours`` because
    no mending may end it, both with one line on why, or ``looking``: Mend
    looks first, so it does not count as waiting for the person yet. A row
    older than a day, or none Mend will look at, carries no such mark."""
    from . import mending
    ours = [row for row in rows if row['workspace'] == workspace and row.get('task') and row['kind'] in ROWS]
    if not ours:
        return
    at = time.time() if now is None else now
    here, there = _decides_at(workspace)
    states = {state['id']: state for state in tasks.listing(workspace=workspace, archived=True)}
    histories = tasks.histories({row['task'] for row in ours}, _READ, workspace=workspace)
    for row in ours:
        state, events = states.get(row['task']), histories.get(row['task']) or []
        if state is None:
            continue
        found = board_mend.attempts_in(events, _key(row), kept=None, now=at)
        last = found[-1] if found else None
        if last and last.get('left'):
            row['mend'] = {'state': LEFT, 'why': last['diagnosis']}
        elif not here and not there:
            continue
        elif (why := _persons(row, state, events)) is not None:
            if why:
                row['mend'] = {'state': YOURS, 'why': why}
        elif last and last['outcome'] and not board_mend.available_in(events, _key(row), kept=None):
            row['mend'] = {'state': LEFT, 'why': 'Mend looked at this and could not settle it.'}
        elif at - (row['since'] or 0.0) < LOOKS_WITHIN and (there or not mending.left_elsewhere(state, workspace)):
            row['mend'] = {'state': LOOKING, 'why': None}


# ── The session's prompt ───────────────────────────────────────


def prompt_lines(symptom: dict) -> list[str]:
    """What waits, Task by Task, and what to do with each."""
    from .dispatched import _line
    lines = ['- Your role: mend. Follow the "When things wait for the person" part of "Mending" below.',
             f"- Symptom: {KIND}: {_line(symptom['title'])}. The person lets you decide for them here.",
             '- What waits, the Tasks that hold up most others first:']
    last = None
    for row in symptom['rows']:
        if row['task'] != last:
            held = row['holds_up']
            facts = [tasks.STATUS_LABELS.get(row['status'], row['status']), row['priority'],
                     f"holds up {held} Task{'' if held == 1 else 's'}" if held else None]
            lines.append(f"  - {row['task']} ({', '.join(fact for fact in facts if fact)}): {_line(row['title'])}")
            last = row['task']
        name = f"comment {row['id'][:settlements.COMMENT_REF]}" if row['kind'] == 'comment' else row['kind']
        lines.append(f"    - {name}: {_line(row['reason'])}")
    return [*lines,
            '- Go through these Tasks and no others. For each, either settle it (mend_decide, or mend_repair when a '
            'checked repair applies) or leave it with mend_decide(decision="leave_with_person", task="T-…", '
            'reason="<one sentence that tells the person what it needs from them>"). Istaryo refuses what stays with '
            'the person.',
            '- Do not claim or checkpoint any of them, and write no comment to the person: your reason is what they read.',
            '- End your last message with `MEND: diagnosis — <one sentence on what you settled and what you left>`.']
