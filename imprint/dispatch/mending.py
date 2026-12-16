"""Dispatched mendings: diagnose a symptom on a throwaway copy (ADR 0311 / Mend 2).

With the Mend role on, a due symptom starts a read-only Dispatched session
first in a pass. The session diagnoses and writes it down; repairs come later
(Mend 4). Limits: one mending at a time on this device, one diagnosis plus a retry after failure per symptom, and ``dispatch.mend.daily_limit``.
Each mending counts toward ``dispatch.concurrency`` and ``dispatch.daily_limit``.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import time
import uuid
from contextlib import closing

from .. import tasks
from ..device import current
from ..tasks import mend as board_mend
from ..tasks.actors import SYSTEM
from ..tasks.validation import _redacted
from . import clients, folders, guards, store, symptoms, waiting

ROLE = 'mend'
MEND_MARK = 'Dispatched to mend'
# The person's own request, with or without a symptom (ADR 0314): each request is its own attempt.
ASKED = 'asked'

DEFAULT_DAILY = 6
# Attempts outlive a symptom's brief absence (a claim clears the pass-over; status
# polls and later passes must not forget the mending). Facts in the key already
# change when the cause does; age alone retires the row.
ATTEMPT_MAX_AGE = 7 * 24 * 3600

# Last-message diagnosis line the skill asks for (device symptoms have no Task).
_DIAGNOSIS = __import__('re').compile(
    r'^\W*MEND:\s*(?:diagnosis\s*)?[-—–:]?\s*(.+)$', __import__('re').I | __import__('re').M)


def _setting(key: str, default):
    from ..config_schema import resolve
    try:
        return resolve(key)[0]
    except (ValueError, TypeError, KeyError):
        return default


def daily_limit() -> int:
    return int(_setting('dispatch.mend.daily_limit', DEFAULT_DAILY))


def started_today(now: float | None = None) -> int:
    """Mending sessions started on this device since local midnight."""
    midnight = datetime.datetime.combine(
        datetime.date.fromtimestamp(now or time.time()), datetime.time()).timestamp()
    with closing(store._connect()) as conn:
        return conn.execute(
            "SELECT count(*) FROM runs WHERE role = ? AND started_at >= ? "
            "AND (pid IS NOT NULL OR ended_at IS NULL OR outcome = 'failed')",
            (ROLE, midnight)).fetchone()[0]


def held() -> str | None:
    """Why Mend starts no mending now, or None."""
    limit = daily_limit()
    if limit <= 0:
        return 'dispatch.mend.daily_limit is 0: Mend starts no sessions'
    count = started_today()
    if count >= limit:
        return (f'{limit} mendings started today, the Mend daily limit (dispatch.mend.daily_limit): '
                'more start tomorrow')
    return None


def running() -> list[dict]:
    """Unfinished mending runs on this device."""
    return [run for run in store.unfinished() if run['role'] == ROLE]


def one_at_a_time() -> str | None:
    """Why another mending must wait, or None."""
    active = running()
    if not active:
        return None
    run = active[0]
    what = run['task'] or run.get('title') or 'a symptom'
    return f'a mending is already running ({what}, run {run["id"]}): one at a time on this device'


def live_holder(state: dict | None) -> dict | None:
    """The Task's live interactive holder, or None when free, Stale, or held by a Dispatched session.

    ``tasks.get`` already clears ``holder`` when the claim is Stale (``previous_holder``
    remains), so a present holder is live. Dispatched sessions use ``dispatch:<run>``.
    """
    if not state or state.get('stale'):
        return None
    holder = state.get('holder')
    if not holder:
        return None
    session = holder.get('session') or ''
    if session.startswith(tasks.work.DISPATCH_SESSION):
        return None
    return holder


def _ensure_tables(conn) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS mend_attempts ('
        ' symptom_id TEXT PRIMARY KEY, workspace TEXT NOT NULL, kind TEXT NOT NULL,'
        ' task TEXT, device TEXT, facts TEXT NOT NULL, run_id TEXT, at REAL NOT NULL)')
    conn.execute(
        'CREATE TABLE IF NOT EXISTS mend_log ('
        ' id TEXT PRIMARY KEY, workspace TEXT NOT NULL, at REAL NOT NULL,'
        ' kind TEXT NOT NULL, symptom_id TEXT, task TEXT, device TEXT,'
        ' project TEXT, diagnosis TEXT NOT NULL, run_id TEXT, live_holder INTEGER NOT NULL,'
        ' outcome TEXT, detail TEXT)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mend_log_at ON mend_log(at DESC)')


def attempt_key(symptom: dict) -> str:
    """Stable identity until the symptom's facts change: kind + Task (or device) + facts.

    Symptom ids embed ``since``, which moves when a pass-over is re-recorded after a
    mending's unfinished run made Work forget that pass-over. Keying by facts keeps
    one mending per cause.
    """
    subject = symptom.get('task') or f"device:{symptom.get('device') or ''}"
    facts = (symptom.get('facts') or symptom.get('reason') or '').strip()
    if symptom['kind'] in (symptoms.PR_CI_FAILED, symptoms.BASE_FLAKE, symptoms.BASE_MOVED_BROKE,
                           symptoms.RELEASE_DUE) or symptom['id'].startswith(symptoms.BASE_CI_KEY):
        # One mending per failure: its id names the head, or the base and failure; the facts grow
        # as logs are read and more pull requests fail the same way (ADR 0327).
        return f"{symptom['kind']}:{subject}:{symptom['id']}"
    if symptom['kind'] in (symptoms.SWITCH_OFF, symptoms.CI_FAILED, symptoms.STOPGAP_DUE, ASKED):
        facts = f"{symptom['id']}:{facts}"
    return f"{symptom['kind']}:{subject}:{facts}"


def board_key(symptom: dict) -> str:
    """The Board event already identifies the Task, even if its display ID changes."""
    key = attempt_key({**symptom, 'task': None, 'device': None})
    return hashlib.sha256(key.encode()).hexdigest()


def _waiting(symptom: dict | None) -> bool:
    """Whether a mending of ``symptom`` looks at what waits for the person,
    reserved row by row (``waiting``), rather than at one Task or the device."""
    return (symptom or {}).get('kind') == waiting.KIND


def reserves(symptom: dict) -> bool:
    """Whether a mending of ``symptom`` is reserved on the Board, which the paired devices must hear of first."""
    return bool(symptom.get('task')) or _waiting(symptom)


def is_local(symptom: dict) -> bool:
    return bool(symptom.get('task') or symptom.get('device') == current()['id'])


def _local_results(symptom: dict) -> list[dict]:
    with closing(store._connect()) as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT mend_log.outcome, mend_log.diagnosis, runs.refs FROM mend_log "
            "JOIN runs ON runs.id = mend_log.run_id WHERE mend_log.workspace = ? "
            "AND mend_log.kind = ? AND mend_log.device = ? AND mend_log.at > ? "
            "AND mend_log.outcome IN ('mended', 'failed') ORDER BY mend_log.at",
            (symptom['workspace'], symptom['kind'], symptom.get('device'), time.time() - ATTEMPT_MAX_AGE))
        return [dict(row) for row in rows
                if (prior := symptom_of(dict(row))) and attempt_key(prior) == attempt_key(symptom)]


def failed_diagnoses(symptom: dict) -> list[str]:
    task = symptom.get('task')
    if task:
        try:
            results = board_mend.attempts(task, board_key(symptom), symptom['workspace'])
        except LookupError:
            return []
    else:
        results = _local_results(symptom)
    diagnoses = [result['diagnosis'] for result in results if result['outcome'] == 'failed']
    return _redacted(diagnoses) if diagnoses and not task else diagnoses


def available(symptom: dict) -> bool:
    if _waiting(symptom):
        return waiting.still(symptom) is not None
    task = symptom.get('task')
    if task:
        try:
            if not board_mend.available(task, board_key(symptom), symptom['workspace']):
                return False
        except LookupError:
            return False
        # The local marker can predate Board reservations. A recorded failure permits a retry.
        return not already_mended(symptom) or bool(failed_diagnoses(symptom))
    if not already_mended(symptom):
        return True
    results = _local_results(symptom)
    return len(results) == 1 and results[0]['outcome'] == 'failed'


def holds_claim(run: dict) -> bool:
    if _waiting(symptom_of(run)):
        return waiting.holds(run)
    claim = _refs(run).get('mend_claim')
    if not claim:
        return True  # device symptom or a run started by an earlier release
    try:
        return board_mend.holds(run['task'], board_key(symptom_of(run)), run['workspace'], claim)
    except LookupError:
        return False


def finish_claim(run: dict, outcome: str, diagnosis: str) -> None:
    if _waiting(symptom_of(run)):
        waiting.finish(run, outcome, diagnosis)
        return
    claim = _refs(run).get('mend_claim')
    if claim:
        try:
            board_mend.finish(run['task'], board_key(symptom_of(run)), run['workspace'], claim,
                              outcome, diagnosis)
        except LookupError:
            pass  # The Task was deleted while this mending ran.


def already_mended(symptom: dict | str) -> bool:
    """Whether this device already ran a mending for ``symptom`` (facts unchanged)."""
    key = attempt_key(symptom) if isinstance(symptom, dict) else symptom
    with closing(store._connect()) as conn:
        _ensure_tables(conn)
        row = conn.execute('SELECT 1 FROM mend_attempts WHERE symptom_id = ?', (key,)).fetchone()
    return row is not None


def remember_attempt(symptom: dict, run_id: str) -> None:
    """Record that a mending for ``symptom`` started, so it is not tried again until facts change."""
    with closing(store._connect()) as conn, conn:
        _ensure_tables(conn)
        conn.execute(
            'INSERT OR REPLACE INTO mend_attempts '
            '(symptom_id, workspace, kind, task, device, facts, run_id, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (attempt_key(symptom), symptom['workspace'], symptom['kind'], symptom.get('task'),
             symptom.get('device'), symptom.get('facts') or symptom.get('reason') or '',
             run_id, time.time()))


def forget_attempt(symptom: dict | str) -> None:
    """Drop a recorded attempt (tests)."""
    key = attempt_key(symptom) if isinstance(symptom, dict) else symptom
    with closing(store._connect()) as conn, conn:
        _ensure_tables(conn)
        conn.execute('DELETE FROM mend_attempts WHERE symptom_id = ?', (key,))


def expire_attempts(workspace: str | None = None, *, now: float | None = None,
                    max_age: float = ATTEMPT_MAX_AGE) -> int:
    """Forget attempts older than ``max_age`` (default 7 days).

    Scoped to ``workspace`` when given, so one workspace's pass never deletes
    another's attempts. Absence of the symptom is not a reason to prune: a
    mending's own claim clears the pass-over, and status polls call ``due``
    while facts are briefly gone.
    """
    cutoff = (now if now is not None else time.time()) - max_age
    with closing(store._connect()) as conn, conn:
        _ensure_tables(conn)
        if workspace is None:
            cur = conn.execute('DELETE FROM mend_attempts WHERE at < ?', (cutoff,))
        else:
            cur = conn.execute(
                'DELETE FROM mend_attempts WHERE workspace = ? AND at < ?',
                (workspace, cutoff))
        return cur.rowcount


def add_log(*, workspace: str, symptom: dict | None, diagnosis: str, run_id: str | None = None,
            live_holder: bool = False, outcome: str | None = None, detail: str | None = None) -> dict:
    """Log each repair request and deduplicate the final diagnosis by run."""
    entry_id = run_id
    if not entry_id or outcome in ('performed', 'refused'):
        entry_id = uuid.uuid4().hex
    entry = {
        'id': entry_id,
        'workspace': workspace,
        'at': time.time(),
        'kind': (symptom or {}).get('kind') or 'mend',
        'symptom_id': (symptom or {}).get('id'),
        'task': (symptom or {}).get('task'),
        'device': (symptom or {}).get('device') or current().get('id'),
        'project': (symptom or {}).get('project'),
        'diagnosis': (diagnosis or '').strip()[:4000] or '(no diagnosis)',
        'run_id': run_id,
        'live_holder': int(bool(live_holder)),
        'outcome': outcome,
        'detail': detail,
    }
    with closing(store._connect()) as conn, conn:
        _ensure_tables(conn)
        conn.execute(
            'INSERT OR IGNORE INTO mend_log (id, workspace, at, kind, symptom_id, task, device, project,'
            ' diagnosis, run_id, live_holder, outcome, detail)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry['id'], entry['workspace'], entry['at'], entry['kind'], entry['symptom_id'],
             entry['task'], entry['device'], entry['project'], entry['diagnosis'], entry['run_id'],
             entry['live_holder'], entry['outcome'], entry['detail']))
    return entry


def list_log(*, workspace: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    """This device's Mend log, newest first."""
    with closing(store._connect()) as conn:
        _ensure_tables(conn)
        if workspace:
            rows = conn.execute(
                'SELECT * FROM mend_log WHERE workspace = ? ORDER BY at DESC LIMIT ? OFFSET ?',
                (workspace, limit, offset)).fetchall()
        else:
            rows = conn.execute(
                'SELECT * FROM mend_log ORDER BY at DESC LIMIT ? OFFSET ?',
                (limit, offset)).fetchall()
    return [dict(row) for row in rows]


def project_for(symptom: dict, workspace: str, state: dict | None = None) -> dict | None:
    """Where a mending for ``symptom`` reads its throwaway copy, or None when no folder is here.

    A Task symptom reads its own Task's project and nothing else: a copy of an
    unrelated checkout would diagnose the wrong code. Only a device symptom,
    which has no project of its own, falls back to the first open project.
    What waits for the person is read in its own project too.
    """
    project = symptom.get('project') or (state or {}).get('project')
    if project:
        folder = folders.resolve(project, workspace)
        if folder.get('ok'):
            return folder
    if symptom.get('task') or _waiting(symptom):
        return None
    for folder in folders.open_projects(workspace):
        if folder.get('ok'):
            return folder
    return None


def departed(symptom: dict, state: dict) -> bool:
    """Only automatic pass-overs depend on eligibility for the original role."""
    return symptom['kind'] == symptoms.PASS_OVER and not symptoms.pass_over_active(symptom.get('passed_role'), state)


def left_elsewhere(state: dict, workspace: str) -> str | None:
    """Why this device leaves a Task symptom to another device, or None.

    The guards every other Dispatcher role applies: Keep to this device
    (ADR 0272) and a Task assigned to another device.
    """
    if tasks.kept_away(state, tasks.keeping(workspace)):
        return (f"{state['id']} is left to the device it was made on, or this device keeps to itself "
                '(Keep to this device, ADR 0272)')
    device = tasks.device_name()
    devices = [a for a in state.get('assignees') or [] if '@' in a]
    if devices and not any(a.split('@', 1)[1].lower() == device for a in devices):
        return f"{state['id']} is assigned to another device"
    return None


# Symptoms no Mend session can mend: a git that cannot keep a repository's
# settings out of Imprint's git, or a folder it kept, waits for the person
# (ADR 0424). symptoms.GIT_ISOLATION, named here since symptoms imports this
# module through the loop.
NOT_MENDED = frozenset({'git_isolation'})


def due(workspace: str, *, choices: list[str] | None = None) -> list[dict]:
    """Symptoms due for a mending in ``workspace`` now, each with role and client.

    Skips symptoms already mended while their facts are unchanged, Tasks that
    already have an unfinished Dispatched session on this device, Tasks left
    to another device (``left_elsewhere``), and Tasks whose own project has no
    folder here. Device symptoms stay on this device. Last comes what waits
    for the person (``waiting``), one project's at a time.
    """
    if ROLE not in store.roles(workspace):
        return []
    found = [symptom for symptom in symptoms.compute(workspace, ci=symptoms.CACHED)
             if symptom['kind'] not in NOT_MENDED]
    expire_attempts(workspace)
    # Same set as loop._under_way: one session a Task, so a mending is not
    # refused (and remembered) for a Task a landing/work/review run still holds.
    busy = {run['task'] for run in store.unfinished() if run['workspace'] == workspace}
    here = current()
    lined = []
    found = [symptom for symptom in found if is_local(symptom) and available(symptom)]
    # A Task with a symptom gets a mending of its own; its rows are looked at when that did not end them.
    found += waiting.due(workspace, busy=busy | {symptom['task'] for symptom in found})
    for symptom in found:
        task_id = symptom.get('task')
        if task_id and task_id in busy:
            continue
        state = None
        if task_id:
            try:
                state = tasks.get(task_id, workspace=workspace)
            except LookupError:
                continue
            if departed(symptom, state) or left_elsewhere(state, workspace):
                continue
        folder = project_for(symptom, workspace, state)
        if not folder:
            continue
        place = folder.get('distro')
        client = clients.for_task(
            state or {'id': symptom.get('task') or symptom['id'], 'assignees': [], 'project': folder.get('project')
                      or symptom.get('project') or 'project'},
            choices or clients.allowed(where=place),
            here.get('name') or '',
            workspace=workspace, place=place, role=ROLE)
        if client is None:
            continue
        lined.append({
            **(state or {}),
            'id': symptom.get('task') or '',
            'title': symptom.get('title') or symptom['kind'],
            'project': folder.get('project') or symptom.get('project') or state and state.get('project'),
            'client': client,
            'role': ROLE,
            'symptom': symptom,
            'folder': folder,
            'live_holder': live_holder(state),
        })
        if _waiting(symptom):
            break  # one project's rows at a time
    return lined


def symptom_of(run: dict) -> dict | None:
    """The symptom a mending run carried in its refs, or None."""
    raw = run.get('refs')
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data.get('symptom') if 'symptom' in data else data if data.get('kind') else None


def run_sessions(run: dict) -> set[str]:
    """The Board sessions a mending on a Task comments as: those that hold
    its claim when one exists (``dispatched._our_sessions``), and its client's
    own session. Task mendings are comment-only, so diagnosis comes from that
    client session (Claude Code's ``--session-id``) or the ``MEND:`` line of
    the last message; Codex and Cursor name their own sessions, so without a
    claim their diagnosis is read from the ``MEND:`` line."""
    from . import dispatched
    ours = dispatched._our_sessions(run['task'], run['id'], run['workspace'])
    if run.get('conversation'):
        ours.add(tasks.sessions.conversation(run['conversation']))
    return ours


def diagnosis_from(run: dict, state: dict | None) -> str:
    """Diagnosis from the session's own Task comment or its ``MEND: diagnosis`` line only:
    never another session's comment, such as the live holder's own note."""
    from . import dispatched
    workspace = run['workspace']
    task = run.get('task')
    texts = []
    if task and state is not None:
        ours = run_sessions(run)
        for event in tasks.history(task, workspace=workspace):
            if (event['kind'] != 'comment' or event['recorded_at'] < run['started_at']
                    or event.get('session') not in ours):
                continue
            text = ((event.get('data') or {}).get('text') or '').strip()
            if text and not text.startswith(('The Dispatched', MEND_MARK)):
                texts.append(text)
    if texts:
        return texts[-1]
    tail = dispatched.log_tail(store.log_path(run['id']), limit=4000, client=run.get('client') or '')
    found = list(_DIAGNOSIS.finditer(tail or ''))
    if found:
        return found[-1].group(1).strip()[:2000]
    return ''


def _refs(run: dict) -> dict:
    raw = run.get('refs')
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def release_if_held(run: dict, state: dict | None) -> None:
    """No-op for comment-only mendings (``skip_claim``). Kept so a run that
    somehow held a claim still releases only that claim, never one another
    session took since (``expected_session``, ADR 0304)."""
    from . import dispatched
    refs = _refs(run)
    task = run.get('task')
    if not task or state is None or refs.get('skip_claim'):
        return
    workspace = run['workspace']
    current = dispatched._state_or_none(task, workspace) or state
    holder = current.get('holder') or (current.get('previous_holder') if current.get('stale') else None)
    if holder and holder['session'] in dispatched._our_sessions(task, run['id'], workspace):
        try:
            tasks.release(task, actor=SYSTEM, workspace=workspace, expected_session=holder['session'])
        except (PermissionError, ValueError):
            pass  # the claim changed or already ended between the read and the write


def _name_the_other_work(run: dict, state: dict | None, symptom: dict, diagnosis: str) -> None:
    """A ``base_moved_broke`` mending's Task always names the work its pull
    request met (ADR 0328): when the session's diagnosis does not, Imprint does."""
    others = symptom.get('others') or []
    task = run.get('task')
    if symptom.get('kind') != symptoms.BASE_MOVED_BROKE or not task or state is None or not others:
        return
    if all(other.lower() in (diagnosis or '').lower() for other in others):
        return
    tasks.comment(task, f"Mend: the work that landed on {symptom.get('base') or 'the base'} and that this pull "
                        f"request met is {', '.join(others)}. Look there for the conflict in meaning.",
                  to=['holder'] if live_holder(state) else [], actor=SYSTEM, workspace=run['workspace'])


def finish_mending(run: dict, state: dict | None, label: str | None = None, *,
                   exit_code: int | None = None) -> tuple[str, str]:
    """Record the Mend log and release a claimed mending. Returns (outcome, detail).

    A nonzero exit, or no diagnosis from the session, is ``failed`` — never treat a
    client sign-in error as a diagnosis.
    """
    refs = _refs(run)
    symptom = refs.get('symptom') or symptom_of(run) or {}
    live = bool(refs.get('live_holder'))
    diagnosis = diagnosis_from(run, state)
    if exit_code not in (0, None) or not diagnosis:
        outcome = 'failed'
    else:
        outcome = 'mended'
    if outcome == 'mended':
        detail = 'diagnosed the symptom'
    elif exit_code not in (0, None):
        detail = 'client exited with an error'
    else:
        detail = 'ended without a diagnosis'
    finish_claim(run, outcome, diagnosis or detail)
    logged_diagnosis = diagnosis or detail
    if symptom.get('kind') == symptoms.BASE_FLAKE:
        from . import pr_ci
        filed = pr_ci.record_filed(run, symptom)
        if filed:
            logged_diagnosis += f'\n\nFiled {filed}; once it lands, Istaryo reruns the waiting runs once.'
    from . import repairs
    refused = repairs.refusals_for(run['id'])  # repairs (ADR 0313) and decisions (ADR 0491)
    if refused:
        lines = [f"- {entry.get('detail') or entry.get('diagnosis')}" for entry in refused]
        block = 'Refused repairs and decisions:\n' + '\n'.join(lines)
        logged_diagnosis = f'{diagnosis or detail}\n\n{block}'
    add_log(workspace=run['workspace'], symptom=symptom or {
        'kind': run.get('title') or 'mend', 'id': None, 'task': run.get('task'),
        'device': current().get('id'), 'project': run.get('project'), 'workspace': run['workspace'],
    }, diagnosis=logged_diagnosis, run_id=run['id'], live_holder=live,
            outcome=outcome, detail=detail)
    release_if_held(run, state)
    _name_the_other_work(run, state, symptom, diagnosis)
    if not label:
        from . import runners
        label = runners.RUNNERS[run['client']].label if run.get('client') in runners.RUNNERS else (
            run.get('client') or 'mend')
    task = run.get('task')
    if task and state is not None and refused:
        tasks.comment(task, f'The Dispatched mending ({label})\n\n{logged_diagnosis}'[:4000],
                      to=['holder'] if live_holder(state) else [], actor=SYSTEM, workspace=run['workspace'])
    elif task and state is not None and not live and not diagnosis:
        tasks.comment(task, f'The Dispatched mending ({label}) {detail}.',
                      actor=SYSTEM, workspace=run['workspace'])
    return outcome, detail
