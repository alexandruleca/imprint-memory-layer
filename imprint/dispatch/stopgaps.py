"""Device-local stopgap settings and role switches (Mend 5.4).

When the person changes a setting or a Dispatcher role as a temporary
workaround, they may record a stopgap: the earlier value plus a restore
condition (until the installed release carries named Tasks or commits, or
until a date). Stopgaps live in this device's Dispatcher store and never
sync. When the condition holds here, a ``stopgap_due`` symptom appears; its
mending re-checks and asks a Question that always waits; the person's
answer restores through the same write path as their own change. Mend never
changes the setting itself.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from contextlib import closing
from datetime import date, datetime

from .. import tasks
from ..device import current
from . import store

KIND_SETTING = 'setting'
KIND_ROLE = 'role'
UNTIL_TASKS = 'tasks'
UNTIL_COMMITS = 'commits'
UNTIL_DATE = 'date'
UNTIL_KINDS = (UNTIL_TASKS, UNTIL_COMMITS, UNTIL_DATE)

# Settings changed with no stopgap, differing from the default for this long,
# are listed once in the Mend digest (ADR 0315), never asked.
DRIFT_DAYS = 14
DRIFT_SECONDS = DRIFT_DAYS * 24 * 3600

_DESCRIBE_HASH = re.compile(r'(?:^|-)g([0-9a-f]{7,40})(?:-dirty)?$', re.I)
_TASK_ID = re.compile(r'^T-[a-z0-9]+$', re.I)

# Tests inject the installed tip; production reads the binary's version string.
_installed_tip: str | None | object = ...
_ancestry_repo: str | None | object = ...


def _ensure(conn) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS stopgaps ('
        ' id TEXT PRIMARY KEY, workspace TEXT NOT NULL, kind TEXT NOT NULL,'
        ' key TEXT NOT NULL, previous TEXT NOT NULL, current TEXT NOT NULL,'
        ' until_kind TEXT NOT NULL, until_value TEXT NOT NULL,'
        ' at REAL NOT NULL, question_task TEXT, resolved_at REAL,'
        ' UNIQUE (workspace, kind, key))')
    conn.execute(
        'CREATE TABLE IF NOT EXISTS setting_changes ('
        ' key TEXT PRIMARY KEY, value TEXT NOT NULL, at REAL NOT NULL,'
        ' digest_listed INTEGER NOT NULL DEFAULT 0)')


def _encode(value) -> str:
    return json.dumps(value, separators=(',', ':'), default=str)


def _decode(raw: str):
    return json.loads(raw)


def _row(row) -> dict:
    entry = dict(row)
    entry['previous'] = _decode(entry['previous'])
    entry['current'] = _decode(entry['current'])
    entry['until_value'] = _decode(entry['until_value'])
    return entry


def refuse_dispatched(action: str = 'change a setting') -> None:
    """A Dispatched session never changes settings or restores stopgaps."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError(
            f'{action} is refused inside a Dispatched session: only the person '
            'changes settings and role switches (ADRs 0229, 0312, 0313)')


def parse_until(*, until_tasks=None, until_commits=None, until_date=None) -> tuple[str, object] | None:
    """One restore condition from the optional until_* inputs, or None when none given."""
    tasks_raw = until_tasks
    commits_raw = until_commits
    date_raw = until_date
    given = sum(1 for value in (tasks_raw, commits_raw, date_raw) if value not in (None, '', []))
    if given == 0:
        return None
    if given > 1:
        raise ValueError('Give one restore condition: until_tasks, until_commits or until_date')
    if tasks_raw not in (None, '', []):
        items = _split_list(tasks_raw)
        if not items or any(not _TASK_ID.match(item) for item in items):
            raise ValueError('until_tasks must be Task ids such as T-99bj7')
        return UNTIL_TASKS, items
    if commits_raw not in (None, '', []):
        items = _split_list(commits_raw)
        if not items or any(len(item) < 7 for item in items):
            raise ValueError('until_commits must be git commit prefixes of at least 7 characters')
        return UNTIL_COMMITS, [item.lower() for item in items]
    text = str(date_raw).strip()
    try:
        date.fromisoformat(text)
    except ValueError as error:
        raise ValueError('until_date must be YYYY-MM-DD') from error
    return UNTIL_DATE, text


def _split_list(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [part.strip() for part in str(raw).replace(';', ',').split(',') if part.strip()]


def record(workspace: str, kind: str, key: str, previous, current, until_kind: str, until_value,
           *, at: float | None = None) -> dict:
    """Record or replace the active stopgap for ``kind``/``key`` on this device."""
    if kind not in (KIND_SETTING, KIND_ROLE):
        raise ValueError(f'kind must be {KIND_SETTING} or {KIND_ROLE}')
    if until_kind not in UNTIL_KINDS:
        raise ValueError(f'until_kind must be one of {", ".join(UNTIL_KINDS)}')
    entry = {
        'id': uuid.uuid4().hex,
        'workspace': workspace,
        'kind': kind,
        'key': key,
        'previous': previous,
        'current': current,
        'until_kind': until_kind,
        'until_value': until_value,
        'at': time.time() if at is None else at,
        'question_task': None,
        'resolved_at': None,
    }
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute('DELETE FROM stopgaps WHERE workspace = ? AND kind = ? AND key = ? AND resolved_at IS NULL',
                     (workspace, kind, key))
        conn.execute(
            'INSERT INTO stopgaps (id, workspace, kind, key, previous, current, until_kind, until_value, at,'
            ' question_task, resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)',
            (entry['id'], workspace, kind, key, _encode(previous), _encode(current),
             until_kind, _encode(until_value), entry['at']))
    return entry


def active(workspace: str | None = None, *, key: str | None = None) -> list[dict]:
    """Unresolved stopgaps on this device, optionally for one workspace or key."""
    with closing(store._connect()) as conn:
        _ensure(conn)
        sql = 'SELECT * FROM stopgaps WHERE resolved_at IS NULL'
        args: list = []
        if workspace is not None:
            sql += ' AND workspace = ?'
            args.append(workspace)
        if key is not None:
            sql += ' AND key = ?'
            args.append(key)
        sql += ' ORDER BY at'
        rows = conn.execute(sql, args).fetchall()
    return [_row(row) for row in rows]


def get(stopgap_id: str) -> dict | None:
    with closing(store._connect()) as conn:
        _ensure(conn)
        row = conn.execute('SELECT * FROM stopgaps WHERE id = ?', (stopgap_id,)).fetchone()
    return _row(row) if row else None


def resolve(stopgap_id: str, *, at: float | None = None) -> None:
    """Mark a stopgap resolved (restored or kept)."""
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute('UPDATE stopgaps SET resolved_at = ? WHERE id = ? AND resolved_at IS NULL',
                     (time.time() if at is None else at, stopgap_id))


def set_question_task(stopgap_id: str, task: str) -> None:
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute('UPDATE stopgaps SET question_task = ? WHERE id = ?', (task, stopgap_id))


def note_setting_change(key: str, value, *, at: float | None = None) -> None:
    """Remember when a setting last changed, for the uncconditioned 14-day digest."""
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute(
            'INSERT INTO setting_changes (key, value, at, digest_listed) VALUES (?, ?, ?, 0)'
            ' ON CONFLICT(key) DO UPDATE SET value = excluded.value, at = excluded.at, digest_listed = 0',
            (key, _encode(value), time.time() if at is None else at))


def clear_setting_change(key: str) -> None:
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute('DELETE FROM setting_changes WHERE key = ?', (key,))


def installed_tip(*, version: str | None = None) -> str | None:
    """The commit the installed Imprint binary was built from, when the version string carries it."""
    if _installed_tip is not ...:
        return _installed_tip  # type: ignore[return-value]
    text = version
    if text is None:
        try:
            from .. import api
            text = (api.version() or {}).get('version') or ''
        except Exception:
            text = ''
    match = _DESCRIBE_HASH.search((text or '').strip())
    return match.group(1).lower() if match else None


def set_installed_tip(tip: str | None) -> None:
    """Tests: pin or clear the installed tip override."""
    global _installed_tip
    _installed_tip = tip if tip is not None else ...


def set_ancestry_repo(path: str | None) -> None:
    """Tests: pin the git folder used for ancestry checks."""
    global _ancestry_repo
    _ancestry_repo = path if path is not None else ...


def _repo_for_ancestry() -> str | None:
    if _ancestry_repo is not ...:
        return _ancestry_repo  # type: ignore[return-value]
    from . import folders
    folder = folders.resolve('imprint-memory-layer', None)
    if folder.get('ok') and folder.get('path'):
        return folder['path']
    return None


def _is_ancestor(commit: str, tip: str, repo: str) -> bool:
    try:
        done = subprocess.run(
            ['git', '-C', repo, 'merge-base', '--is-ancestor', commit, tip],
            capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def task_commit(task_id: str, workspace: str) -> str | None:
    """A Task's landed commit when known, else None."""
    try:
        state = tasks.get(task_id, workspace=workspace)
    except LookupError:
        return None
    landing = state.get('landing_commit') or {}
    if isinstance(landing, dict):
        for field in ('commit', 'reviewed'):
            value = landing.get(field)
            if isinstance(value, str) and len(value) >= 7:
                return value
    for checkpoint in reversed(state.get('checkpoints') or []):
        commit = checkpoint.get('commit')
        if isinstance(commit, str) and len(commit) >= 7:
            return commit
    return None


def required_commits(entry: dict) -> list[str] | None:
    """Commits the installed tip must contain for ``entry``, or None when unknown."""
    if entry['until_kind'] == UNTIL_COMMITS:
        return list(entry['until_value'])
    if entry['until_kind'] != UNTIL_TASKS:
        return []
    found = []
    for task_id in entry['until_value']:
        commit = task_commit(task_id, entry['workspace'])
        if not commit:
            return None
        found.append(commit)
    return found


def condition_holds(entry: dict, *, now: float | None = None, tip: str | None = None,
                    repo: str | None = None) -> bool:
    """Whether ``entry``'s restore condition holds on this device."""
    if entry.get('resolved_at'):
        return False
    at = time.time() if now is None else now
    if entry['until_kind'] == UNTIL_DATE:
        try:
            due = date.fromisoformat(str(entry['until_value']))
        except ValueError:
            return False
        return date.fromtimestamp(at) >= due
    tip = installed_tip() if tip is None else tip
    if not tip:
        return False
    commits = required_commits(entry)
    if commits is None:
        return False
    repo = _repo_for_ancestry() if repo is None else repo
    if not repo or not commits:
        return False
    return all(_is_ancestor(commit, tip, repo) for commit in commits)


def due(workspace: str, *, now: float | None = None) -> list[dict]:
    """Active stopgaps whose condition holds in ``workspace``."""
    return [entry for entry in active(workspace) if condition_holds(entry, now=now)]


def label(entry: dict) -> str:
    """Human name for the setting or role the stopgap covers."""
    if entry['kind'] == KIND_ROLE:
        return f"Dispatcher role {entry['key']}"
    return entry['key']


def restore_option(entry: dict) -> str:
    return f"Restore {label(entry)} to {entry['previous']}"


def keep_option() -> str:
    return 'Keep it'


def condition_text(entry: dict) -> str:
    if entry['until_kind'] == UNTIL_DATE:
        return f"until {entry['until_value']}"
    if entry['until_kind'] == UNTIL_TASKS:
        return 'until the installed release carries ' + ', '.join(entry['until_value'])
    return 'until the installed release carries commit ' + ', '.join(entry['until_value'])


def ask_restore(entry: dict, *, actor: dict | None = None) -> dict:
    """Create a Backlog Task and ask the restore Question (category=access).

    Called when a stopgap_due mending verifies the condition. Returns the Task.
    """
    from ..tasks.actors import SYSTEM
    from ..tasks import changes

    if entry.get('question_task'):
        try:
            return tasks.get(entry['question_task'], workspace=entry['workspace'])
        except LookupError:
            pass
    who = actor or SYSTEM
    title = f"Restore stopgap: {label(entry)}"
    description = (
        f"A stopgap on this device set {label(entry)} to {entry['current']} "
        f"(was {entry['previous']}), {condition_text(entry)}. "
        f"The condition holds on this device. Restore it, or keep the temporary value."
    )
    made = changes.create(
        title, project='imprint-memory-layer', status='backlog', priority='P2',
        description=description, tags=['stopgap', 'mend'],
        acceptance=[f"The person's answer restores or keeps {label(entry)}"],
        actor=who, workspace=entry['workspace'])
    restore, keep = restore_option(entry), keep_option()
    changes.block(
        made['id'],
        f"The stopgap for {label(entry)} is due ({condition_text(entry)}). "
        f"Restore it to {entry['previous']}, or keep {entry['current']}?",
        options=[restore, keep], recommendation=restore, category='access',
        stopgap=entry['id'], actor=who, workspace=entry['workspace'])
    set_question_task(entry['id'], made['id'])
    return tasks.get(made['id'], workspace=entry['workspace'])


def apply_answer(asked: dict, reply: str, option: int | None) -> dict | None:
    """When the person answers a stopgap Question, restore or keep. Returns the stopgap or None."""
    stopgap_id = asked.get('stopgap')
    if not stopgap_id:
        return None
    entry = get(stopgap_id)
    if not entry or entry.get('resolved_at'):
        return None
    options = asked.get('options') or []
    picked = options[option] if isinstance(option, int) and 0 <= option < len(options) else reply
    if picked == restore_option(entry) or (option == 0 and options and options[0] == restore_option(entry)):
        _restore(entry)
    resolve(entry['id'])
    return entry


def _restore(entry: dict) -> None:
    """Apply the earlier value through the same write path as the person's own change."""
    if entry['kind'] == KIND_SETTING:
        from ..config_schema import set_value
        set_value(entry['key'], str(entry['previous']), stopgap=False, _stopgap_restore=True)
        return
    from . import status as dispatch_status
    roles = set(store.roles(entry['workspace']))
    if entry['previous'] in (True, 'on', 1, '1'):
        roles.add(entry['key'])
    else:
        roles.discard(entry['key'])
    dispatch_status.set_roles(entry['workspace'], roles)


def drift_for_digest(*, now: float | None = None) -> list[dict]:
    """Settings changed with no stopgap, differing from the default for >14 days, not yet listed."""
    from ..config_schema import SETTINGS_BY_KEY, resolve as resolve_setting

    at = time.time() if now is None else now
    with closing(store._connect()) as conn:
        _ensure(conn)
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM setting_changes WHERE digest_listed = 0 AND at <= ?',
            (at - DRIFT_SECONDS,))]
    found = []
    for row in rows:
        setting = SETTINGS_BY_KEY.get(row['key'])
        if setting is None:
            continue
        if any(sg['kind'] == KIND_SETTING and sg['key'] == row['key'] for sg in active()):
            continue
        current, _source = resolve_setting(row['key'])
        if current == setting.default:
            clear_setting_change(row['key'])
            continue
        if _encode(current) != row['value']:
            continue
        found.append({'key': row['key'], 'value': current, 'default': setting.default,
                      'at': row['at'], 'days': int((at - row['at']) / 86400)})
    return found


def mark_digest_listed(keys) -> None:
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        for key in keys:
            conn.execute('UPDATE setting_changes SET digest_listed = 1 WHERE key = ?', (key,))


def drift_lines(entries: list[dict]) -> list[str]:
    return [f"{item['key']} has been {item['value']} (default {item['default']}) for {item['days']}+ days"
            for item in entries]
