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
import sys
import time
import uuid
from contextlib import closing
from datetime import date, datetime

from .. import git_isolation, tasks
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
_RELEASE_TAG = re.compile(r'^v?\d+\.\d+\.\d+(?:[-+.][0-9A-Za-z.-]+)?$')
_TASK_ID = re.compile(r'^T-[a-z0-9]+$', re.I)

VERSION_TTL = 300.0  # seconds the installed version string is kept

# Tests inject the installed tip; production reads the binary's version string.
_installed_tip: str | None | object = ...
_ancestry_repo: str | None | object = ...
_version_cache: tuple[float, str] | None = None


def _ensure(conn) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS stopgaps ('
        ' id TEXT PRIMARY KEY, workspace TEXT NOT NULL, kind TEXT NOT NULL,'
        ' key TEXT NOT NULL, previous TEXT NOT NULL, current TEXT NOT NULL,'
        ' until_kind TEXT NOT NULL, until_value TEXT NOT NULL,'
        ' at REAL NOT NULL, question_task TEXT, resolved_at REAL)')
    # Config is device-wide. Roles belong to a workspace.
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS stopgaps_active_role ON stopgaps (workspace, key)'
        " WHERE resolved_at IS NULL AND kind = 'role'")
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'stopgaps_active'"
    ).fetchone():
        # Development builds could have multiple workspace records for one setting.
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            duplicates = conn.execute(
                "SELECT key FROM stopgaps WHERE kind = 'setting' AND resolved_at IS NULL"
                ' GROUP BY key HAVING COUNT(*) > 1').fetchall()
            for duplicate in duplicates:
                entries = conn.execute(
                    "SELECT id, previous FROM stopgaps WHERE kind = 'setting' AND resolved_at IS NULL"
                    ' AND key = ? ORDER BY at, rowid', (duplicate['key'],)).fetchall()
                conn.executemany('DELETE FROM stopgaps WHERE id = ?', [(row['id'],) for row in entries[:-1]])
                # Old Questions may offer a different baseline. Give the surviving record a new ID.
                conn.execute('UPDATE stopgaps SET id = ?, previous = ?, question_task = NULL WHERE id = ?',
                             (uuid.uuid4().hex, entries[0]['previous'], entries[-1]['id']))
            conn.execute('DROP INDEX IF EXISTS stopgaps_active')
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS stopgaps_active_setting ON stopgaps (key)'
        " WHERE resolved_at IS NULL AND kind = 'setting'")
    # digest_day: the ended day whose Mend digest lists the drift, NULL until listed.
    conn.execute(
        'CREATE TABLE IF NOT EXISTS setting_changes ('
        ' key TEXT PRIMARY KEY, value TEXT NOT NULL, at REAL NOT NULL, digest_day TEXT)')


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
    """Record or replace the active stopgap for ``kind``/``key`` on this device.

    A stopgap that replaces an active one keeps that one's earlier value: the
    restore goes back to the value before the first temporary change."""
    if kind not in (KIND_SETTING, KIND_ROLE):
        raise ValueError(f'kind must be {KIND_SETTING} or {KIND_ROLE}')
    if until_kind not in UNTIL_KINDS:
        raise ValueError(f'until_kind must be one of {", ".join(UNTIL_KINDS)}')
    if kind == KIND_SETTING and _secret_setting(key):
        raise ValueError(f'Secret setting {key} cannot be marked temporary')
    scope = 'resolved_at IS NULL AND kind = ? AND key = ?'
    args = [kind, key]
    if kind == KIND_ROLE:
        scope += ' AND workspace = ?'
        args.append(workspace)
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
        conn.execute('BEGIN IMMEDIATE')
        earlier = conn.execute(f'SELECT previous FROM stopgaps WHERE {scope}', args).fetchone()
        if earlier is not None:
            entry['previous'] = _decode(earlier['previous'])
            conn.execute(f'DELETE FROM stopgaps WHERE {scope}', args)
        conn.execute(
            'INSERT INTO stopgaps (id, workspace, kind, key, previous, current, until_kind, until_value, at,'
            ' question_task, resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)',
            (entry['id'], workspace, kind, key, _encode(entry['previous']), _encode(current),
             until_kind, _encode(until_value), entry['at']))
    return entry


def _secret_setting(key: str) -> bool:
    from ..config_schema import SETTINGS_BY_KEY

    setting = SETTINGS_BY_KEY.get(key)
    return setting is not None and setting.secret


def _is_secret(entry) -> bool:
    return entry['kind'] == KIND_SETTING and _secret_setting(entry['key'])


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
    return [_row(row) for row in rows if not _is_secret(row)]


def resolve_key(kind: str, key: str | None = None, *, workspace: str | None = None) -> None:
    """End the active stopgaps of ``kind`` (for ``key``, or every key): the
    person changed the value by hand, so no restore is due any more."""
    sql = 'UPDATE stopgaps SET resolved_at = ? WHERE resolved_at IS NULL AND kind = ?'
    args: list = [time.time(), kind]
    if key is not None:
        sql += ' AND key = ?'
        args.append(key)
    if workspace is not None:
        sql += ' AND workspace = ?'
        args.append(workspace)
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute(sql, args)


def get(stopgap_id: str) -> dict | None:
    with closing(store._connect()) as conn:
        _ensure(conn)
        row = conn.execute('SELECT * FROM stopgaps WHERE id = ?', (stopgap_id,)).fetchone()
    return _row(row) if row and not _is_secret(row) else None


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
    """Remember when a setting last changed, for the unconditioned 14-day digest."""
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        conn.execute(
            'INSERT INTO setting_changes (key, value, at, digest_day) VALUES (?, ?, ?, NULL)'
            ' ON CONFLICT(key) DO UPDATE SET value = excluded.value, at = excluded.at, digest_day = NULL',
            (key, _encode(value), time.time() if at is None else at))


def clear_setting_change(key: str | None = None) -> None:
    """Forget a setting's last change (every setting's when ``key`` is None)."""
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        if key is None:
            conn.execute('DELETE FROM setting_changes')
        else:
            conn.execute('DELETE FROM setting_changes WHERE key = ?', (key,))


def installed_version() -> str:
    """The installed CLI's version as ``imprint version`` prints it, without
    the ``imprint`` prefix, as the dashboard's ``/api/version`` reads it; ''
    when the binary cannot answer. Kept for ``VERSION_TTL`` seconds, so an
    update is noticed without a restart."""
    global _version_cache
    at = time.monotonic()
    if _version_cache is not None and at - _version_cache[0] < VERSION_TTL:
        return _version_cache[1]
    from .. import queue as job_queue
    try:
        out = subprocess.run([job_queue.find_imprint_binary(), 'version'], capture_output=True,
                             text=True, encoding='utf-8', errors='replace', timeout=5, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ''
    text = out.split(' ', 1)[1].strip() if out.startswith('imprint ') else out
    _version_cache = (at, text)
    return text


def installed_tip(*, version: str | None = None, repo: str | None = None) -> str | None:
    """The commit the installed Imprint binary was built from, or None when unknown.

    A checkout build's version is ``git describe`` output and carries the
    commit (``-gHASH``). A release is stamped with its bare tag
    (``v0.68.0-dev.2``), which ``repo``, the Imprint checkout, resolves.
    """
    if _installed_tip is not ...:
        return _installed_tip  # type: ignore[return-value]
    text = (installed_version() if version is None else version).strip()
    match = _DESCRIBE_HASH.search(text)
    if match:
        return match.group(1).lower()
    tag = text.removesuffix('-dirty')
    if not _RELEASE_TAG.match(tag):
        return None
    repo = _repo_for_ancestry() if repo is None else repo
    if not repo:
        return None
    for name in (tag,) if tag.startswith('v') else (tag, f'v{tag}'):
        try:
            argv, options = git_isolation.native_command(repo, 'rev-parse', '--verify', '--quiet',
                                                         f'refs/tags/{name}^{{commit}}')
            done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10, check=False, **options)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip().lower()
    return None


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
        argv, options = git_isolation.native_command(repo, 'merge-base', '--is-ancestor', commit, tip)
        done = subprocess.run(argv, capture_output=True, timeout=10, check=False, **options)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def task_commit(task_id: str, workspace: str) -> str | None:
    """A Task's commit the installed release must carry: the landing Land
    recorded, else its last checkpoint's commit (merged, it is in the base's
    history too); None when the Task has neither."""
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
    commit = (state.get('last_checkpoint') or {}).get('commit')
    return commit if isinstance(commit, str) and len(commit) >= 7 else None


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
    repo = _repo_for_ancestry() if repo is None else repo
    if not repo:
        return False
    tip = installed_tip(repo=repo) if tip is None else tip
    if not tip:
        return False
    commits = required_commits(entry)
    if not commits:
        return False
    return all(_is_ancestor(commit, tip, repo) for commit in commits)


def due(workspace: str, *, now: float | None = None) -> list[dict]:
    """Active stopgaps whose condition holds in ``workspace``. An answered
    restore Question is applied first, wherever the person answered it."""
    found = []
    for entry in active(workspace):
        if entry.get('question_task') and apply_synced_answer(entry):
            continue
        if condition_holds(entry, now=now):
            found.append(entry)
    return found


def _answered_question(entry: dict) -> dict | None:
    """The person's answer to ``entry``'s restore Question, as the Board has it, or None."""
    try:
        state = tasks.get(entry['question_task'], workspace=entry['workspace'])
    except LookupError:
        return None
    for asked in state.get('questions') or []:
        answer = asked.get('answer')
        if asked.get('stopgap') == entry['id'] and answer and not answer.get('assumed'):
            return asked
    return None


def apply_synced_answer(entry: dict) -> bool:
    """Apply the person's answer to ``entry``'s restore Question when the
    answer reached this device from another one (the Board syncs, the stopgap
    does not). Returns True when the stopgap is resolved now. A Dispatched
    session's process leaves it to the Dispatcher's own pass."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        return False
    asked = _answered_question(entry)
    if asked is None:
        return False
    answer = asked['answer']
    try:
        return apply_answer(asked, answer.get('text') or '', answer.get('option')) is not None
    except (ValueError, KeyError, PermissionError, OSError) as error:
        # The stopgap stays active, so the next pass tries again; the symptom list must not fail.
        print(f"[imprint] could not apply the answer to {entry['question_task']} "
              f"(stopgap for {label(entry)}): {error}", file=sys.stderr, flush=True)
        return False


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

    if _is_secret(entry):
        raise ValueError('Secret settings cannot have restore Questions')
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
    """When the person answers a stopgap Question, restore or keep, on the
    device that holds the stopgap. Returns the stopgap, or None when this
    device has none to apply (another device's, or resolved already)."""
    stopgap_id = asked.get('stopgap')
    if not stopgap_id:
        return None
    entry = get(stopgap_id)
    if not entry or entry.get('resolved_at'):
        return None
    options = asked.get('options') or []
    picked = options[option] if isinstance(option, int) and 0 <= option < len(options) else reply
    restored = picked == restore_option(entry)
    if restored:
        _restore(entry)
    resolve(entry['id'])
    _close_question_task(entry, restored)
    return entry


def _close_question_task(entry: dict, restored: bool) -> None:
    """The restore Task is done once the person answered: say what was applied and move it to Done."""
    task = entry.get('question_task')
    if not task:
        return
    from ..tasks.actors import SYSTEM
    what = (f"Restored {label(entry)} to {entry['previous']}" if restored
            else f"Kept {label(entry)} at {entry['current']}")
    try:
        tasks.comment(task, f'{what} on this device, as you answered.', actor=SYSTEM, workspace=entry['workspace'])
        tasks.move(task, 'done', actor=SYSTEM, workspace=entry['workspace'])
    except (LookupError, ValueError, PermissionError) as error:  # deleted, or moved by the person meanwhile
        print(f"[imprint] could not close {task} after the stopgap answer: {error}", file=sys.stderr, flush=True)


def _raw(value) -> str:
    """A stored value as the person would type it for ``set_value``."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (list, tuple)):
        return ','.join(str(item) for item in value)
    return str(value)


def _restore(entry: dict) -> None:
    """Apply the earlier value through the same write path as the person's own
    change: ``set_value`` for a setting, ``set_roles`` for a role. Both refuse
    inside a Dispatched session."""
    if entry['kind'] == KIND_SETTING:
        from ..config_schema import set_value
        set_value(entry['key'], _raw(entry['previous']), workspace=entry['workspace'])
        return
    from . import status as dispatch_status
    roles = set(store.roles(entry['workspace']))
    if entry['previous'] == 'on':
        roles.add(entry['key'])
    else:
        roles.discard(entry['key'])
    dispatch_status.set_roles(entry['workspace'], roles)


def drift(*, now: float | None = None) -> list[dict]:
    """Settings changed with no stopgap, differing from the default and
    unchanged for over 14 days, each with ``digest_day``: the ended day whose
    Mend digest lists it, None while none does yet."""
    from ..config_schema import SETTINGS_BY_KEY, resolve as resolve_setting

    at = time.time() if now is None else now
    with closing(store._connect()) as conn:
        _ensure(conn)
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM setting_changes WHERE at <= ? ORDER BY key', (at - DRIFT_SECONDS,))]
    marked = {entry['key'] for entry in active() if entry['kind'] == KIND_SETTING}
    found = []
    for row in rows:
        setting = SETTINGS_BY_KEY.get(row['key'])
        if setting is None or setting.secret or row['key'] in marked:
            continue
        current, _source = resolve_setting(row['key'])
        if current == setting.default:
            clear_setting_change(row['key'])
            continue
        if _encode(current) != row['value']:
            continue
        found.append({'key': row['key'], 'value': current, 'default': setting.default,
                      'at': row['at'], 'days': int((at - row['at']) / 86400),
                      'digest_day': row['digest_day']})
    return found


def list_drift_on(keys, day: str) -> None:
    """Have the digest of ``day`` (YYYY-MM-DD) list these drifted settings:
    it keeps them until the person reads it, and no later digest lists them
    again until the setting changes."""
    with closing(store._connect()) as conn, conn:
        _ensure(conn)
        for key in keys:
            conn.execute('UPDATE setting_changes SET digest_day = ? WHERE key = ? AND digest_day IS NULL',
                         (day, key))


def drift_lines(entries: list[dict]) -> list[str]:
    return [f"{item['key']} has been {item['value']} (default {item['default']}) for {item['days']}+ days"
            for item in entries]
