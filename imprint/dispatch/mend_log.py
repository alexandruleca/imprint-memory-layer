"""The Mend log for the person, and its daily digest (Mend 5, ADR 0315).

``mending.add_log`` writes one entry per mending on this device (ADR 0311),
and a repair Imprint performs or refuses is an entry too, with the outcome
``performed`` or ``refused`` (Mend 4, ADR 0313), as is a decision Mend made
for the person or was refused (ADR 0491). This module reads the log for the Agents page,
newest first and a page at a time, records the Tasks each mending filed, and
makes one Needs-you digest per local day that has ended: that day's
mendings, repairs and decisions, done or refused, and the Tasks filed. The digest
ends when the person reads it (dismisses it in Needs you).

The log, the Tasks filed and the digest are this device's: ``dispatch.sqlite3``
is never synced (ADR 0220).
"""

from __future__ import annotations

import datetime
import sys
import time
from contextlib import closing

from .. import tasks
from ..device import current
from . import decisions, mending, store

PAGE = 20
MAX_PAGE = 100
# Ended days whose digest still waits in Needs you; older days are in the Mend log only.
DIGEST_DAYS = 7
# Entries a digest shows itself; the rest are in the Mend log.
DIGEST_LINES = 8
# Decisions it lists, beside those: what Mend settled for the person is what they read it for (ADR 0497).
DIGEST_DECISIONS = 20
DIGEST_KIND = 'digest'
DIGEST_PREFIX = 'mend-digest:'
PERFORMED, REFUSED = 'performed', 'refused'  # a repair's or a decision's outcomes (ADRs 0313, 0491)
MENDED = 'mended'
REASON_CHARS = 240
LINE_CHARS = 200


def _ensure(conn) -> None:
    mending._ensure_tables(conn)
    conn.execute(
        'CREATE TABLE IF NOT EXISTS mend_filed ('
        ' run_id TEXT NOT NULL, workspace TEXT NOT NULL, task TEXT NOT NULL, at REAL NOT NULL,'
        ' PRIMARY KEY (run_id, task))')


def _short(text: str, limit: int) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


# ── Tasks a mending filed ──────────────────────────────────────


def note_filed(run_id: str, task: str, workspace: str, *, at: float | None = None) -> bool:
    """Record that the mending ``run_id`` filed ``task``. False when ``run_id``
    is not a mending this device started, so any Dispatched session may call it."""
    run = store.get(run_id)
    if not run or run['role'] != mending.ROLE:
        return False
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute('INSERT OR IGNORE INTO mend_filed (run_id, workspace, task, at) VALUES (?, ?, ?, ?)',
                     (run_id, workspace, task, time.time() if at is None else at))
    return True


def _sessions(run: dict) -> set[str]:
    """The Board sessions a mending acts as: the Dispatcher's ``dispatch:<run>``,
    its client's own session (Claude Code's ``--session-id``) and, on a Task,
    those that took a claim of its over (``mending.run_sessions``)."""
    found = {run['session']} if run.get('session') else set()
    if run.get('conversation'):
        found.add(tasks.sessions.conversation(run['conversation']))
    if run.get('task'):
        try:
            found |= mending.run_sessions(run)
        except (LookupError, ValueError):
            pass  # the Task was deleted, or its workspace is gone
    return found


def collect_filed(run: dict) -> list[str]:
    """When a mending ends: record the Tasks its own sessions created since it
    started, besides those its Imprint server recorded as they were created
    (``note_filed``). Returns the ids found."""
    sessions = _sessions(run)
    found = []
    for state in tasks.listing(workspace=run['workspace']):
        made_by = state.get('created_by') or {}
        if (made_by.get('kind') == 'agent' and made_by.get('session') in sessions
                and state['created_at'] >= run['started_at']):
            found.append(state['id'])
    for task in found:
        note_filed(run['id'], task, run['workspace'])
    return found


def filed_by(run_ids) -> dict[str, list[str]]:
    """The Tasks each of ``run_ids`` filed, in the order they were filed."""
    ids = [run_id for run_id in dict.fromkeys(run_ids) if run_id]
    if not ids:
        return {}
    with closing(store._connect()) as conn:
        _ensure(conn)
        marks = ','.join('?' * len(ids))
        rows = conn.execute(f'SELECT run_id, task FROM mend_filed WHERE run_id IN ({marks}) ORDER BY at, task',
                            ids).fetchall()
    found: dict[str, list[str]] = {}
    for row in rows:
        found.setdefault(row['run_id'], []).append(row['task'])
    return found


# ── The log, a page at a time ──────────────────────────────────


def _board(workspace: str) -> dict[str, dict]:
    """Every Task of the workspace by id, ended ones too, for titles and statuses."""
    return {state['id']: state for state in tasks.listing(workspace=workspace, archived=True)}


def _task_ref(task: str, board: dict[str, dict]) -> dict:
    known = board.get(task) or {}
    return {'id': task, 'title': known.get('title'), 'status': known.get('status')}


def _decision(row: dict) -> str | None:
    """The decision a ``performed`` or ``refused`` entry is about, what a mending
    left with the person (``decisions.LEAVE``) included, or None for a repair:
    ``repairs._log`` starts the detail with its name."""
    name = (row.get('detail') or '').partition(':')[0]
    return name if row.get('outcome') in (PERFORMED, REFUSED) and name in (*decisions.DECISIONS, decisions.LEAVE) else None


def _made(row: dict) -> bool:
    """Whether the entry is a decision Mend made for the person."""
    return row.get('outcome') == PERFORMED and _decision(row) in decisions.DECISIONS


def _why(row: dict) -> str:
    """The reason in a decision's entry: ``repairs._log`` puts it after the decision and its Task."""
    _, found, why = row['diagnosis'].partition(f" on {row.get('task')}: ")
    return why if found else ''


def _entry(row: dict, board: dict[str, dict], filed: dict[str, list[str]]) -> dict:
    task = row.get('task')
    known = (board.get(task) or {}) if task else {}
    return {
        'id': row['id'], 'at': row['at'], 'kind': row['kind'], 'task': task, 'title': known.get('title'),
        'project': row.get('project') or known.get('project'), 'diagnosis': row['diagnosis'],
        'outcome': row.get('outcome'), 'detail': row.get('detail'), 'run': row.get('run_id'),
        'live_holder': bool(row.get('live_holder')), 'decision': _decision(row),
        'filed': [_task_ref(made, board) for made in filed.get(row.get('run_id') or '', [])],
    }


def page(workspace: str, *, offset: int = 0, limit: int = PAGE) -> dict:
    """One page of this device's Mend log for ``workspace``, newest first:
    each entry with its Task's title and the Tasks it filed; ``next`` is the
    offset of the page after it, or None at the end."""
    offset, limit = max(0, int(offset)), max(1, min(MAX_PAGE, int(limit)))
    with closing(store._connect()) as conn:
        _ensure(conn)
        total = conn.execute('SELECT COUNT(*) FROM mend_log WHERE workspace = ?', (workspace,)).fetchone()[0]
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM mend_log WHERE workspace = ? ORDER BY at DESC, rowid DESC LIMIT ? OFFSET ?',
            (workspace, limit, offset))]
    board = _board(workspace) if rows else {}
    filed = filed_by(row.get('run_id') for row in rows)
    return {'workspace': workspace, 'device': current().get('name'), 'total': total, 'offset': offset,
            'entries': [_entry(row, board, filed) for row in rows],
            'next': offset + limit if offset + limit < total else None}


# ── One digest a day ───────────────────────────────────────────


def _midnight(day: datetime.date) -> float:
    return datetime.datetime.combine(day, datetime.time()).timestamp()


def _counts(entries: list[dict]) -> dict:
    mendings = [entry for entry in entries if entry.get('outcome') not in (PERFORMED, REFUSED)]
    diagnosed = sum(1 for entry in mendings if entry.get('outcome') == MENDED)
    left = sum(1 for entry in entries if entry.get('outcome') == PERFORMED and _decision(entry) == decisions.LEAVE)
    decided = [entry.get('outcome') for entry in entries if _decision(entry)]
    asked = [entry.get('outcome') for entry in entries if not _decision(entry)]
    return {'mendings': len(mendings), 'diagnosed': diagnosed, 'undiagnosed': len(mendings) - diagnosed,
            'performed': asked.count(PERFORMED), 'refused': asked.count(REFUSED),
            'decided': decided.count(PERFORMED) - left, 'left': left, 'decisions_refused': decided.count(REFUSED)}


def _times(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"


def summary(counts: dict, filed: list[dict], drift: list[dict] | None = None) -> str:
    """A digest in one line: what Mend did that day and what it filed."""
    parts = []
    if counts['mendings']:
        how = [f"{counts['diagnosed']} diagnosed"] if counts['diagnosed'] else []
        if counts['undiagnosed']:
            how.append(f"{counts['undiagnosed']} without a diagnosis")
        parts.append(_times(counts['mendings'], 'mending') + (f" ({', '.join(how)})" if how else ''))
    if counts['performed']:
        parts.append(_times(counts['performed'], 'repair') + ' performed')
    if counts['refused']:
        parts.append(_times(counts['refused'], 'repair') + ' refused')
    if counts['decided']:
        parts.append(_times(counts['decided'], 'decision') + ' made for you')
    if counts['left']:
        parts.append(_times(counts['left'], 'task') + ' left with you')
    if counts['decisions_refused']:
        parts.append(_times(counts['decisions_refused'], 'decision') + ' refused')
    text = ('; '.join(parts) + '.') if parts else 'No mendings.'
    if filed:
        text += f" Filed {', '.join(ref['id'] for ref in filed)}."
    elif parts:
        text += ' Nothing filed.'
    if drift:
        from . import stopgaps
        text += ' Settings unchanged 14+ days: ' + '; '.join(stopgaps.drift_lines(drift)) + '.'
    return _short(text, REASON_CHARS)


def _day_title(day: datetime.date) -> str:
    return f"Mend digest for {day:%a} {day.day} {day:%b}"


def _digest_id(device, day: datetime.date) -> str:
    return f'{DIGEST_PREFIX}{device}:{day.isoformat()}'


def _read(workspace: str, row_id: str) -> bool:
    """Whether the person dismissed (read) the Needs-you row ``row_id``."""
    from ..needs_you import DISMISSED
    return not tasks.unseen('user', [f'{DISMISSED}{row_id}'], workspace=workspace)


def digests(workspace: str, *, now: float | None = None) -> list[dict]:
    """One Needs-you row (kind ``digest``) for each of the last ``DIGEST_DAYS``
    local days that has ended and has entries in this device's Mend log,
    newest first. Its id names this device and the day, so reading it
    (dismissing it) ends that day's digest only.

    Unconditioned settings unchanged for 14+ days (ADR 0331) are listed on
    one digest: yesterday's, unless the person has read it already, when
    they wait for the next day's. That digest keeps them until it is read
    or ages out, and none lists them again until the setting changes."""
    from . import stopgaps
    at = time.time() if now is None else now
    today = datetime.date.fromtimestamp(at)
    first = today - datetime.timedelta(days=DIGEST_DAYS)
    start, end = _midnight(first), _midnight(today)
    with closing(store._connect()) as conn:
        _ensure(conn)
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM mend_log WHERE workspace = ? AND at >= ? AND at < ? ORDER BY at DESC, rowid DESC',
            (workspace, start, end))]
    by_day: dict[datetime.date, list[dict]] = {}
    for row in rows:
        by_day.setdefault(datetime.date.fromtimestamp(row['at']), []).append(row)
    device = current().get('id')
    drift = stopgaps.drift(now=at)
    waiting = [item for item in drift if not item['digest_day']]
    yesterday = today - datetime.timedelta(days=1)
    if waiting and not _read(workspace, _digest_id(device, yesterday)):
        stopgaps.list_drift_on([item['key'] for item in waiting], yesterday.isoformat())
        for item in waiting:
            item['digest_day'] = yesterday.isoformat()
    drift_by_day: dict[datetime.date, list[dict]] = {}
    for item in drift:
        if item['digest_day']:
            day = datetime.date.fromisoformat(item['digest_day'])
            if first <= day < today:
                drift_by_day.setdefault(day, []).append(item)
    days = sorted(set(by_day) | set(drift_by_day), reverse=True)
    if not days:
        return []
    board = _board(workspace) if rows else {}
    filed = filed_by(row.get('run_id') for row in rows) if rows else {}
    found = []
    for day in days:
        entries = by_day.get(day) or []
        counts = _counts(entries)
        made = [_task_ref(task, board) for entry in reversed(entries)
                for task in filed.get(entry.get('run_id') or '', [])]
        made = list({ref['id']: ref for ref in made}.values())
        day_drift = [{key: value for key, value in item.items() if key != 'digest_day'}
                     for item in drift_by_day.get(day, [])]
        settled = [entry for entry in entries if _made(entry)]
        others = [entry for entry in entries if not _made(entry)]
        lines = [{**_entry(entry, board, filed), 'diagnosis': _short(entry['diagnosis'], LINE_CHARS)}
                 for entry in others[:DIGEST_LINES]]
        made_for_you = [{'task': entry.get('task'), 'title': (board.get(entry.get('task')) or {}).get('title'),
                         'decision': _decision(entry), 'why': _short(_why(entry), LINE_CHARS), 'at': entry['at']}
                        for entry in settled[:DIGEST_DECISIONS]]
        since = entries[0]['at'] if entries else _midnight(day)
        found.append({
            'kind': DIGEST_KIND, 'id': _digest_id(device, day), 'task': None,
            'title': _day_title(day), 'reason': summary(counts, made, day_drift), 'since': since,
            'workspace': workspace, 'project': None,
            'digest': {'day': day.isoformat(), 'counts': counts, 'entries': lines,
                       'more': max(0, len(others) - DIGEST_LINES) + max(0, len(settled) - DIGEST_DECISIONS),
                       'decisions': made_for_you, 'filed': made,
                       'settings': day_drift},
        })
    return found


def needs_you_rows(workspace: str, *, now: float | None = None) -> list[dict]:
    """The digests for Needs you; an unreadable log must not empty the list."""
    try:
        return digests(workspace, now=now)
    except Exception as error:
        print(f'[imprint] needs-you could not read the Mend log: {error}', file=sys.stderr, flush=True)
        return []
