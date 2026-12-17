"""The Dispatcher's switches and record of its runs, in ``data/dispatch.sqlite3``.

Device-local and never synced (ADR 0220): each device switches its own
Dispatcher's roles on per workspace (ADR 0237) and keeps what it started.
Each run's output goes to ``data/dispatch/<run id>.log``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .. import config, page_reading
from ..sqlite_rows import fetch
from ..sqlite_wal import enable_wal

_TIMEOUT = 5  # seconds a connection waits for another's write lock

# What a device's Dispatcher may do in a workspace, each switched on by the person (ADR 0291).
# Mend diagnoses flow-health symptoms on a throwaway copy (ADR 0299 / Mend 2).
ROLES = ('refine', 'work', 'review', 'land', 'mend')
LAND_ROLES = ('deploy', 'land')  # Git-only operations, including the old role's records
LANDING_ROLE = 'landing'  # a session started by Land
LEGACY_ROLES = {'deploy', 'shepherd'}
# The old single switch meant both of these (ADR 0220).
SWITCH_ROLES = ('work', 'review')
# Roles that start agent sessions and may pin a client of their own (amends ADR 0261).
# Land and Mend join the strip when those roles exist; Deploy never does (no agent).
CLIENT_ROLES = ('work', 'review', 'refine', 'land', 'mend')
DASHBOARD_SHUTDOWN = 'was stopped because the dashboard server stopped'
REMOTE_STOP_PREFIX = 'was stopped by the person from '

COLUMNS = ('id', 'workspace', 'task', 'title', 'project', 'client', 'role', 'session', 'conversation', 'claim',
           'pid', 'worktree', 'branch', 'base', 'started_at', 'ended_at', 'exit_code', 'outcome', 'detail',
           'watcher', 'stop_reason', 'distro', 'cleaned', 'pid_started', 'watcher_started', 'refs', 'handback',
           'guard', 'task_uid')
# Columns later Tasks of the Dispatcher added to a store that existed before them. ``pid_started``
# and ``watcher_started`` identify the processes behind ``pid`` and ``watcher`` (processes.started),
# so a pid the system gave to another process later is never taken for them. ``refs``: where a failed
# deploy's branch and base stood, or the landing session's plan and validated result, as JSON.
# ``guard``: the repository's refs as the run started, which it must leave alone (refguard), as JSON,
# until its end compares them; lists of runs leave it out (``_LISTED``).
# ``task_uid``: the Board Task's stable identity so a sync id collision that keeps the old public
# id on another Task cannot retarget this run (ADR 0376 / T-ytc4j).
_ADDED = {'watcher': 'INTEGER', 'stop_reason': 'TEXT', 'distro': 'TEXT', 'cleaned': 'REAL', 'pid_started': 'TEXT',
          'watcher_started': 'TEXT', 'refs': 'TEXT', 'handback': 'INTEGER', 'guard': 'TEXT', 'task_uid': 'TEXT'}
# The columns a list of runs reads: every one but ``guard``, which only the run's own end needs
# and which may hold thousands of refs.
_LISTED = ', '.join(column for column in COLUMNS if column != 'guard')


def _db_path() -> Path:
    return config.get_data_dir() / 'dispatch.sqlite3'


def log_path(run_id: str) -> Path:
    return config.get_data_dir() / 'dispatch' / f'{run_id}.log'


@contextmanager
def _write_locked(conn: sqlite3.Connection):
    """Hold the database's write lock from a check of the schema to the change
    it decides, so two first connections (the Dispatcher's thread and the
    project setup thread, say) never both migrate: the second waits, then sees
    the change made. Inside a transaction that holds it already, that one's
    commit covers the change."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _missing_columns(conn: sqlite3.Connection) -> list[str]:
    have = {row[1] for row in conn.execute('PRAGMA table_info(runs)')}
    return [column for column in _ADDED if column not in have]


def _has_roles(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'roles'").fetchone() is not None


# The store files this process made and brought up to date, by path and file identity: a later
# connection to the same file skips the dozen statements that check it (T-r2w21; on Windows they
# cost about 7 ms a connection, and the Dispatcher's status opens dozens).
_ready: set[tuple[str, int, int]] = set()


def _identity(path: Path) -> tuple[str, int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return str(path), found.st_ino, found.st_ctime_ns


def _connect() -> sqlite3.Connection:
    """A connection to the store; a page keeps one (``page_reading``)."""
    path = _db_path()
    return page_reading.connection(str(path), lambda: _open(path))


def _open(path: Path) -> page_reading.Connection:
    known = _identity(path)
    if known is not None and known in _ready:
        conn = sqlite3.connect(str(path), timeout=_TIMEOUT, factory=page_reading.Connection)
        conn.row_factory = sqlite3.Row
        try:
            _take_legacy(conn)
        except BaseException:
            conn.close()
            raise
        return conn
    config.get_data_dir().mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=_TIMEOUT, factory=page_reading.Connection)
    conn.row_factory = sqlite3.Row
    try:
        _prepare(conn)
        _take_legacy(conn)
    except BaseException:
        conn.close()
        raise
    if (made := _identity(path)) is not None:
        if len(_ready) >= 64:
            _ready.clear()
        _ready.add(made)
    return conn


def _prepare(conn: sqlite3.Connection) -> None:
    """Put the store in WAL mode and bring its tables up to this release.

    A new store is made in one commit. Each commit waits for the disk, and
    with one for every table a busy disk kept the write lock from a second
    first connection for longer than its timeout: "database is locked".
    """
    enable_wal(conn, _TIMEOUT)  # a first connection may find another creating the file
    if conn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
        _bring_up_to_date(conn)
    else:
        with _write_locked(conn):
            _bring_up_to_date(conn)


def _bring_up_to_date(conn: sqlite3.Connection) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, workspace TEXT, task TEXT, title TEXT, project TEXT,'
        ' client TEXT, role TEXT, session TEXT, conversation TEXT, claim TEXT, pid INTEGER, worktree TEXT,'
        ' branch TEXT, base TEXT, started_at REAL NOT NULL, ended_at REAL, exit_code INTEGER, outcome TEXT,'
        ' detail TEXT)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC)')
    if _missing_columns(conn):
        with _write_locked(conn):
            for column in _missing_columns(conn):
                conn.execute(f'ALTER TABLE runs ADD COLUMN {column} {_ADDED[column]}')
    if conn.execute('SELECT 1 FROM runs WHERE guard IS NOT NULL AND ended_at IS NOT NULL LIMIT 1').fetchone():
        # Runs that ended under a release that kept their recorded refs: those were compared already.
        with _write_locked(conn):
            conn.execute('UPDATE runs SET guard = NULL WHERE guard IS NOT NULL AND ended_at IS NOT NULL')
    conn.execute('CREATE TABLE IF NOT EXISTS switches (workspace TEXT PRIMARY KEY, enabled INTEGER NOT NULL,'
                 ' changed_at REAL NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS refine_switches (workspace TEXT PRIMARY KEY, enabled INTEGER NOT NULL,'
                 ' changed_at REAL NOT NULL)')
    if not _has_roles(conn):
        with _write_locked(conn):
            if not _has_roles(conn):  # another connection may have made it while this one waited
                conn.execute('CREATE TABLE roles (workspace TEXT NOT NULL, role TEXT NOT NULL,'
                             ' enabled INTEGER NOT NULL, changed_at REAL NOT NULL, PRIMARY KEY (workspace, role))')
                # The switches of earlier releases, once: on is Work and Review, refinement is Refine (ADR 0237).
                for role in SWITCH_ROLES:
                    conn.execute('INSERT INTO roles SELECT workspace, ?, enabled, changed_at FROM switches', (role,))
                conn.execute("INSERT INTO roles SELECT workspace, 'refine', enabled, changed_at FROM refine_switches")
    conn.execute('CREATE TABLE IF NOT EXISTS land_policy (workspace TEXT PRIMARY KEY,'
                 ' pr_only INTEGER NOT NULL, handbacks INTEGER NOT NULL, handback_only INTEGER NOT NULL)')
    # Whether Mend may decide for the person in a workspace on this device; no row is off (ADR 0491).
    conn.execute('CREATE TABLE IF NOT EXISTS mend_policy (workspace TEXT PRIMARY KEY, decides INTEGER NOT NULL,'
                 ' changed_at REAL NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS rotation (workspace TEXT NOT NULL, place TEXT NOT NULL, last TEXT NOT NULL,'
                 ' changed_at REAL NOT NULL, PRIMARY KEY (workspace, place))')
    # Optional client per session-starting role, per workspace on this device (amends ADR 0261).
    # client '' means Any (Rotation through default_client then the Rotation).
    conn.execute('CREATE TABLE IF NOT EXISTS role_clients (workspace TEXT NOT NULL, role TEXT NOT NULL,'
                 ' client TEXT NOT NULL, changed_at REAL NOT NULL, PRIMARY KEY (workspace, role))')
    # The projects this device's Dispatcher cloned because it had no folder for them (ADR 0253).
    conn.execute('CREATE TABLE IF NOT EXISTS clones (workspace TEXT NOT NULL, project TEXT NOT NULL, path TEXT NOT NULL,'
                 ' distro TEXT, remote TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY (workspace, project))')
    # Each base's tip as Imprint's own fetch last brought it, by the repository's git folder: where a
    # failed fetch starts work from, rather than a remote-tracking ref anything in the repository may move.
    conn.execute('CREATE TABLE IF NOT EXISTS fetched_tips (repository TEXT NOT NULL, remote TEXT NOT NULL,'
                 ' branch TEXT NOT NULL, tip TEXT NOT NULL, at REAL NOT NULL,'
                 ' PRIMARY KEY (repository, remote, branch))')
    # Pass-over reasons the Dispatcher has been holding, with when each reason started (ADR 0299).
    # Device-local like the rest of this store, so CLI status and a restarted dashboard share them.
    # ``check``: 'guard' when a check before any start gave the reason (its project's folder, a
    # takeover's missing work), which a held pass checks again; 'start' when a start attempt did.
    conn.execute('CREATE TABLE IF NOT EXISTS pass_overs (workspace TEXT NOT NULL, task TEXT NOT NULL,'
                 " role TEXT NOT NULL, reason TEXT NOT NULL, since REAL NOT NULL, \"check\" TEXT NOT NULL DEFAULT 'start',"
                 ' PRIMARY KEY (workspace, task))')
    # A failure-limit switch-off, recorded when the Dispatcher switched a workspace off itself and
    # forgotten when a role is switched on there again, so a person's own off is never taken for it.
    conn.execute('CREATE TABLE IF NOT EXISTS switch_offs (workspace TEXT PRIMARY KEY, at REAL NOT NULL,'
                 ' failure_limit INTEGER NOT NULL, failures INTEGER NOT NULL, task TEXT)')
    # Workspaces whose last claim did not reach a paired device in time, and until when no other claim
    # is tried there (ADR 0352): kept here so the CLI's status shows what holds the dashboard server's.
    conn.execute('CREATE TABLE IF NOT EXISTS claim_holds (workspace TEXT PRIMARY KEY, until REAL NOT NULL,'
                 ' reason TEXT NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS claim_links (pair TEXT PRIMARY KEY)')  # what the server is linked with
    if 'check' not in {row[1] for row in conn.execute('PRAGMA table_info(pass_overs)')}:
        with _write_locked(conn):  # a table made by this Task's first version (ADR 0299)
            if 'check' not in {row[1] for row in conn.execute('PRAGMA table_info(pass_overs)')}:
                conn.execute("ALTER TABLE pass_overs ADD COLUMN \"check\" TEXT NOT NULL DEFAULT 'start'")
    conn.execute('CREATE TABLE IF NOT EXISTS base_ci (repo TEXT NOT NULL, base TEXT NOT NULL,'
                 ' workspace TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY (repo, base))')
    # The GitHub gate's record (ADR 0326): this device's gh calls, each budget as last read, and
    # GitHub's own stops, shared by the dashboard server, the CLI and every other process here.
    conn.execute('CREATE TABLE IF NOT EXISTS github_calls (at REAL NOT NULL, resource TEXT NOT NULL,'
                 ' optional INTEGER NOT NULL, outcome TEXT NOT NULL)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_github_calls_at ON github_calls(at)')
    conn.execute('CREATE TABLE IF NOT EXISTS github_budget (resource TEXT PRIMARY KEY, lim INTEGER,'
                 ' remaining INTEGER, reset REAL, read_at REAL NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS github_stops (resource TEXT PRIMARY KEY, until REAL NOT NULL,'
                 ' reason TEXT NOT NULL, at REAL NOT NULL, strikes INTEGER NOT NULL)')
    # Failed Actions runs of Task pull requests, read once for their failing tests and steps, and the
    # Task each base failure's mending filed, with the runs that wait for it to land (ADR 0327).
    conn.execute('CREATE TABLE IF NOT EXISTS pr_run_failures (repo TEXT NOT NULL, run TEXT NOT NULL, tests TEXT NOT NULL,'
                 ' steps TEXT NOT NULL, jobs TEXT NOT NULL, by_job TEXT, error TEXT, read_at REAL NOT NULL,'
                 ' PRIMARY KEY (repo, run))')
    conn.execute('CREATE TABLE IF NOT EXISTS mend_flake_fixes (symptom_id TEXT PRIMARY KEY, workspace TEXT NOT NULL,'
                 ' fix_task TEXT NOT NULL, run_id TEXT, at REAL NOT NULL, prs TEXT NOT NULL, done INTEGER NOT NULL)')
    # Each Task pull request head's outcome, and how a red head moved from a green one (ADR 0328).
    conn.execute('CREATE TABLE IF NOT EXISTS pr_heads (repo TEXT NOT NULL, number INTEGER NOT NULL, head TEXT NOT NULL,'
                 ' outcome TEXT NOT NULL, runs TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (repo, number, head))')
    conn.execute('CREATE TABLE IF NOT EXISTS pr_moves (repo TEXT NOT NULL, green TEXT NOT NULL, red TEXT NOT NULL,'
                 ' result TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (repo, green, red))')
    # Prerelease offers this device asked the person about, and where each stands (ADR 0332).
    conn.execute('CREATE TABLE IF NOT EXISTS release_offers (id TEXT PRIMARY KEY, workspace TEXT NOT NULL,'
                 ' project TEXT NOT NULL, repo TEXT NOT NULL, base TEXT NOT NULL, sha TEXT NOT NULL,'
                 ' remote TEXT NOT NULL, workflow TEXT NOT NULL, tasks TEXT NOT NULL, ci_run TEXT,'
                 ' question_task TEXT NOT NULL, state TEXT NOT NULL, at REAL NOT NULL, answered_at REAL,'
                 ' dispatched_at REAL, run TEXT, told TEXT)')


def _take_legacy(conn: sqlite3.Connection) -> None:
    """Turn the Deploy and Shepherd roles of earlier releases into Land, once per workspace.
    Asked on every connection: an earlier release may still switch them in this store."""
    with conn:
        # A Land row, even a disabled one, marks a workspace already handled by this release.
        legacy = conn.execute("SELECT workspace, MAX(role = 'deploy') AS deploy,"
                              " MAX(role = 'shepherd') AS shepherd, MAX(changed_at) AS changed_at"
                              " FROM roles old WHERE enabled = 1 AND role IN ('deploy', 'shepherd')"
                              " AND NOT EXISTS (SELECT 1 FROM roles WHERE workspace = old.workspace AND role = 'land')"
                              " GROUP BY workspace").fetchall()
        for row in legacy:
            workspace = row['workspace']
            inserted = conn.execute("INSERT OR IGNORE INTO roles VALUES (?, 'land', 1, ?)",
                                    (workspace, row['changed_at']))
            if inserted.rowcount:
                # Shepherd's judgment becomes Review. Keep the old Review switch
                # intact on disk when the migration enabled only that judgment.
                review = conn.execute("SELECT enabled FROM roles WHERE workspace = ? AND role = 'review'",
                                      (workspace,)).fetchone()
                conn.execute('INSERT INTO land_policy VALUES (?, ?, ?, ?)',
                             (workspace, not row['deploy'], row['shepherd'],
                              row['shepherd'] and not (review and review['enabled'])))


def base_ci(repo: str, base: str) -> dict | None:
    with closing(_connect()) as conn:
        row = conn.execute('SELECT state FROM base_ci WHERE repo = ? AND base = ?', (repo, base)).fetchone()
    return json.loads(row['state']) if row else None


def base_ci_rows(workspace: str) -> list[dict]:
    with closing(_connect()) as conn:
        rows = conn.execute('SELECT state FROM base_ci WHERE workspace = ?', (workspace,)).fetchall()
    return [json.loads(row['state']) for row in rows]


def save_base_ci(state: dict) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT INTO base_ci VALUES (?, ?, ?, ?) ON CONFLICT(repo, base) DO UPDATE'
                     ' SET workspace = excluded.workspace, state = excluded.state',
                     (state['repo'], state['base'], state['workspace'], json.dumps(state)))


def rotation_last(workspace: str, place: str) -> str | None:
    """The client this device last started in ``workspace`` at ``place``
    (this system: '', else a WSL distribution), where its Rotation goes on
    from (ADR 0261); kept on this device only."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT last FROM rotation WHERE workspace = ? AND place = ?', (workspace, place)).fetchone()
    return row['last'] if row else None


def rotated(workspace: str, place: str, client: str) -> None:
    """Record that this device started ``client`` in ``workspace`` at ``place``."""
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT INTO rotation (workspace, place, last, changed_at) VALUES (?, ?, ?, ?)'
                     ' ON CONFLICT(workspace, place) DO UPDATE SET last = excluded.last, changed_at = excluded.changed_at',
                     (workspace, place, client, time.time()))


def add_clone(workspace: str, project: str, path: str, distro: str | None, remote: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO clones (workspace, project, path, distro, remote, created_at)'
                     ' VALUES (?, ?, ?, ?, ?, ?)', (workspace, project, path, distro, remote, time.time()))


def remember_fetched(repository: str, remote: str, branch: str, tip: str) -> None:
    """Record ``tip`` as ``branch``'s commit on ``remote`` as Imprint's own fetch brought it."""
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT INTO fetched_tips VALUES (?, ?, ?, ?, ?) ON CONFLICT (repository, remote, branch)'
                     ' DO UPDATE SET tip = excluded.tip, at = excluded.at',
                     (repository, remote, branch, tip, time.time()))


def fetched_tip(repository: str, remote: str, branch: str) -> str | None:
    """``branch``'s commit on ``remote`` as Imprint last fetched it into ``repository``, if ever."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT tip FROM fetched_tips WHERE repository = ? AND remote = ? AND branch = ?',
                           (repository, remote, branch)).fetchone()
    return row['tip'] if row else None


def clones(workspace: str | None = None) -> list[dict]:
    """The projects this device's Dispatcher set up (ADR 0253); Imprint never deletes them."""
    with closing(_connect()) as conn:
        rows = conn.execute('SELECT * FROM clones' + (' WHERE workspace = ?' if workspace else '') + ' ORDER BY project',
                            (workspace,) if workspace else ()).fetchall()
    return [dict(row) for row in rows]


def _roles(conn: sqlite3.Connection, workspace: str) -> set[str]:
    enabled = {row['role'] for row in conn.execute(
        'SELECT role FROM roles WHERE workspace = ? AND enabled = 1', (workspace,)) if row['role'] in ROLES}
    policy = _land_policy(conn, workspace)
    if policy and policy['handback_only']:
        enabled.add('review')
    return enabled


def roles(workspace: str) -> set[str]:
    """The roles the person switched on for ``workspace`` on this device."""
    with closing(_connect()) as conn:
        return _roles(conn, workspace)


def _land_policy(conn, workspace: str) -> sqlite3.Row | None:
    return conn.execute('SELECT * FROM land_policy WHERE workspace = ?', (workspace,)).fetchone()


def pr_only(workspace: str) -> bool:
    with closing(_connect()) as conn:
        policy = _land_policy(conn, workspace)
        return bool(policy and policy['pr_only'])


def review_handbacks(workspace: str) -> bool:
    with closing(_connect()) as conn:
        policy = _land_policy(conn, workspace)
        return not policy or bool(policy['handbacks'])


def review_branches(workspace: str) -> bool:
    with closing(_connect()) as conn:
        policy = _land_policy(conn, workspace)
        return not policy or not policy['handback_only']


def set_roles(workspace: str, wanted, *, legacy: set[str] | None = None, review_branches: bool = False,
              failure: dict | None = None) -> set[str]:
    """Switch on exactly ``wanted`` for ``workspace`` on this device, and the
    rest off; returns them."""
    wanted = set(wanted)
    unknown = wanted - set(ROLES)
    if unknown:
        raise ValueError(f"unknown Dispatcher role {', '.join(sorted(unknown))}: the roles are {', '.join(ROLES)}")
    now = time.time()
    with closing(_connect()) as conn, _write_locked(conn):
        if failure is not None:
            current = _roles(conn, workspace)
            if not current - {'mend'}:
                return current
            # Preserve the setting under the same lock as the switch-off write.
            wanted = current & {'mend'}
        if legacy:
            shepherd = 'shepherd' in legacy
            conn.execute('INSERT OR REPLACE INTO land_policy VALUES (?, ?, ?, ?)',
                         (workspace, 'deploy' not in legacy, shepherd, shepherd and not review_branches))
        elif review_branches or 'review' not in wanted:
            conn.execute("UPDATE land_policy SET handback_only = 0 WHERE workspace = ?", (workspace,))
        policy = _land_policy(conn, workspace)
        for role in ROLES:
            if role == 'review' and policy and policy['handback_only']:
                continue  # preserve the old switch for downgrade
            conn.execute('INSERT INTO roles (workspace, role, enabled, changed_at) VALUES (?, ?, ?, ?) '
                         'ON CONFLICT (workspace, role) DO UPDATE SET enabled = excluded.enabled, '
                         'changed_at = CASE WHEN enabled = excluded.enabled THEN changed_at ELSE excluded.changed_at END',
                         (workspace, role, int(role in wanted), now))
        if failure is not None:
            conn.execute('INSERT OR REPLACE INTO switch_offs (workspace, at, failure_limit, failures, task)'
                         ' VALUES (?, ?, ?, ?, ?)',
                         (workspace, now, failure['limit'], failure['count'], failure['task']))
        elif wanted - {'mend'}:  # Restarting the flow clears the switch-off (ADR 0299).
            conn.execute('DELETE FROM switch_offs WHERE workspace = ?', (workspace,))
        # Kept for a release that reads only these, should the device go back to one (ADR 0237).
        for table, on in (('switches', any(role in wanted for role in SWITCH_ROLES)),
                          ('refine_switches', 'refine' in wanted)):
            conn.execute(f'INSERT INTO {table} (workspace, enabled, changed_at) VALUES (?, ?, ?) ON CONFLICT '
                         '(workspace) DO UPDATE SET enabled = excluded.enabled, changed_at = excluded.changed_at',
                         (workspace, int(on), now))
    return wanted


def mend_decides(workspace: str) -> bool:
    """Whether the person lets Mend decide for them in ``workspace`` on this
    device (ADR 0491); off until they switch it on. It is not a role: paired
    devices are not told, and it says nothing while Mend is off."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT decides FROM mend_policy WHERE workspace = ?', (workspace,)).fetchone()
    return bool(row and row['decides'])


def set_mend_decides(workspace: str, on: bool) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT INTO mend_policy (workspace, decides, changed_at) VALUES (?, ?, ?) ON CONFLICT'
                     ' (workspace) DO UPDATE SET decides = excluded.decides, changed_at = excluded.changed_at',
                     (workspace, int(on), time.time()))


def set_role(workspace: str, role: str, enabled: bool) -> set[str]:
    """Switch one role on or off for ``workspace``; returns the roles now on."""
    current = roles(workspace)
    return set_roles(workspace, current | {role} if enabled else current - {role})


def switched_on(workspace: str) -> bool:
    """Whether any role is on for ``workspace`` on this device; off by default."""
    return bool(roles(workspace))


def switch(workspace: str, enabled: bool) -> bool:
    """The old switch, kept as a shortcut: on is Work and Review, off is every role off."""
    set_roles(workspace, roles(workspace) | set(SWITCH_ROLES) if enabled else set(), review_branches=enabled)
    return bool(enabled)


def last_switched_on() -> float:
    """When a role on this device was last switched on; 0 when never."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT MAX(changed_at) AS at FROM roles WHERE enabled = 1 AND role IN (%s)'
                           % ','.join('?' * len(ROLES)), ROLES).fetchone()
    return float(row['at'] or 0)


def switched_on_workspaces() -> list[str]:
    """The workspaces with any role on, on this device."""
    with closing(_connect()) as conn:
        return [row['workspace'] for row in conn.execute(
            'SELECT workspace FROM roles WHERE enabled = 1 AND role IN (%s)'
            ' UNION SELECT workspace FROM land_policy WHERE handback_only = 1 ORDER BY workspace'
            % ','.join('?' * len(ROLES)), ROLES)]


def workspaces_with(role: str) -> list[str]:
    """The workspaces where ``role`` is on, on this device."""
    with closing(_connect()) as conn:
        query = 'SELECT workspace FROM roles WHERE role = ? AND enabled = 1'
        if role == 'review':
            query += ' UNION SELECT workspace FROM land_policy WHERE handback_only = 1'
        return [row['workspace'] for row in conn.execute(query + ' ORDER BY workspace', (role,))]


def refining(workspace: str) -> bool:
    """Whether the Refine role is on for ``workspace`` on this device (ADRs 0230, 0237)."""
    return 'refine' in roles(workspace)


def switch_refining(workspace: str, enabled: bool) -> bool:
    set_role(workspace, 'refine', enabled)
    return bool(enabled)


def refining_workspaces() -> list[str]:
    return workspaces_with('refine')


def role_client(workspace: str, role: str) -> str:
    """The client pinned for ``role`` in ``workspace`` on this device, or
    '' for Any (Rotation). Unknown roles raise; an unset pin is Any."""
    if role not in CLIENT_ROLES:
        raise ValueError(f"unknown client role {role}: the roles are {', '.join(CLIENT_ROLES)}")
    with closing(_connect()) as conn:
        row = conn.execute('SELECT client FROM role_clients WHERE workspace = ? AND role = ?',
                           (workspace, role)).fetchone()
    return (row['client'] if row else '') or ''


def role_clients(workspace: str) -> dict[str, str]:
    """Every session-starting role's pinned client for ``workspace`` on this
    device; missing roles are Any ('')."""
    with closing(_connect()) as conn:
        found = {row['role']: row['client'] or ''
                 for row in conn.execute('SELECT role, client FROM role_clients WHERE workspace = ?', (workspace,))
                 if row['role'] in CLIENT_ROLES}
    return {role: found.get(role, '') for role in CLIENT_ROLES}


def set_role_client(workspace: str, role: str, client: str) -> str:
    """Pin ``client`` for ``role`` in ``workspace`` on this device, or clear
    it with '' / 'any'. Returns the stored value ('' for Any)."""
    if role not in CLIENT_ROLES:
        raise ValueError(f"unknown client role {role}: the roles are {', '.join(CLIENT_ROLES)}")
    pinned = '' if not client or client.strip().lower() in ('any', 'in-turn', 'rotation') else client.strip()
    if pinned and pinned not in runners_clients():
        raise ValueError(f"unknown client {pinned}: choose one of {', '.join(runners_clients())}, or any")
    now = time.time()
    with closing(_connect()) as conn, conn:
        if not pinned:
            conn.execute('DELETE FROM role_clients WHERE workspace = ? AND role = ?', (workspace, role))
        else:
            conn.execute('INSERT INTO role_clients (workspace, role, client, changed_at) VALUES (?, ?, ?, ?) '
                         'ON CONFLICT (workspace, role) DO UPDATE SET client = excluded.client, '
                         'changed_at = excluded.changed_at',
                         (workspace, role, pinned, now))
    return pinned


def set_role_clients(workspace: str, wanted: dict) -> dict[str, str]:
    """Set each given role's client for ``workspace``; returns all pins."""
    for role, client in wanted.items():
        set_role_client(workspace, role, client if client is not None else '')
    return role_clients(workspace)


def runners_clients() -> tuple[str, ...]:
    """The clients a role may pin, in the runners' order."""
    from . import runners
    return tuple(runners.RUNNERS)


def mark_run_cleaned(run_id: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('UPDATE runs SET cleaned = ? WHERE id = ? AND cleaned IS NULL', (time.time(), run_id))


# Roles that share dispatch.concurrency (Land and Deploy do not; ADR 0239).
_SESSION_ROLES = frozenset({'work', 'review', 'refine', 'mend', 'shepherd'})


def add(run: dict, *, concurrency: int | None = None) -> dict:
    """Record a new run. With ``concurrency``, refuse under the same write
    lock when that many unfinished session runs already exist, so the CLI and
    the dashboard loop cannot both start past the limit (T-ytc4j)."""
    run = {column: run.get(column) for column in COLUMNS}
    run['started_at'] = run['started_at'] or time.time()
    with closing(_connect()) as conn, _write_locked(conn):
        if concurrency is not None and (run.get('role') or '') in _SESSION_ROLES:
            held = conn.execute(
                f"SELECT COUNT(*) FROM runs WHERE ended_at IS NULL AND role IN "
                f"({','.join('?' * len(_SESSION_ROLES))})", tuple(_SESSION_ROLES)).fetchone()[0]
            if held >= max(0, concurrency):
                raise PermissionError(
                    f'Not started: {concurrency} Dispatched session'
                    f'{"s" if concurrency != 1 else ""} already run on this device, '
                    'the limit (dispatch.concurrency)')
        conn.execute(f'INSERT INTO runs ({", ".join(COLUMNS)}) VALUES ({", ".join("?" * len(COLUMNS))})',
                     [run[column] for column in COLUMNS])
    return run


def update(run_id: str, **fields) -> None:
    fields = {k: v for k, v in fields.items() if k in COLUMNS and k != 'id'}
    if not fields:
        return
    with closing(_connect()) as conn, conn:
        conn.execute(f'UPDATE runs SET {", ".join(f"{k} = ?" for k in fields)} WHERE id = ?',
                     [*fields.values(), run_id])


def stop_watched(watcher: int, identity: str | None, reason: str) -> None:
    """Preserve the stop reason for unfinished runs watched by this process."""
    with closing(_connect()) as conn, conn:
        conn.execute('UPDATE runs SET stop_reason = ? WHERE watcher = ? AND watcher_started IS ? '
                     'AND ended_at IS NULL AND stop_reason IS NULL', (reason, watcher, identity))


def get(run_id: str) -> dict | None:
    with closing(_connect()) as conn:
        row = conn.execute('SELECT * FROM runs WHERE id = ?', (run_id,)).fetchone()
    return dict(row) if row else None


def runs_of(task: str) -> list[dict]:
    """Every run this device started on ``task``, newest first."""
    with closing(_connect()) as conn:
        return fetch(conn, f'SELECT {_LISTED} FROM runs WHERE task = ? ORDER BY started_at DESC', (task,))


def remote_stops(session: str) -> list[dict]:
    """The stop requests from a paired device for this agent's conversation."""
    if not _db_path().exists():
        return []
    conversation = session.removeprefix('conversation:') if session.startswith('conversation:') else None
    with closing(_connect()) as conn:
        return [dict(row) for row in conn.execute(
            'SELECT id, ended_at, stop_reason FROM runs WHERE (session = ? OR conversation = ?)'
            ' AND stop_reason LIKE ? ORDER BY started_at DESC LIMIT 10',
            (session, conversation, REMOTE_STOP_PREFIX + '%'))]


def unfinished() -> list[dict]:
    """Runs that have not recorded how they ended, oldest first."""
    with closing(_connect()) as conn:
        return fetch(conn, f'SELECT {_LISTED} FROM runs WHERE ended_at IS NULL ORDER BY started_at')


def uncleaned(known_workspaces: set[str]) -> list[dict]:
    """Ended runs awaiting cleanup, newest first. In existing workspaces
    the latest run determines cleanup for the Task's shared worktree. Landing
    sessions each have an independent worktree."""
    with closing(_connect()) as conn:
        rows = fetch(conn, f'SELECT {_LISTED} FROM runs WHERE ended_at IS NOT NULL AND cleaned IS NULL AND worktree IS NOT NULL '
                           'ORDER BY started_at DESC')
    seen, found = set(), []
    for row in rows:
        key = (row['workspace'], row['task'])
        if row['role'] == LANDING_ROLE:
            found.append(row)
        elif row['workspace'] not in known_workspaces or key not in seen:
            seen.add(key)
            found.append(row)
    return found


def mark_cleaned(workspace: str, task: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('UPDATE runs SET cleaned = ? WHERE workspace = ? AND task = ? AND cleaned IS NULL AND role != ?',
                     (time.time(), workspace, task, LANDING_ROLE))


def distributions() -> list[str]:
    """The WSL distributions runs on this device were started in (ADR 0324's sweep)."""
    with closing(_connect()) as conn:
        return [row[0] for row in conn.execute("SELECT DISTINCT distro FROM runs WHERE distro IS NOT NULL AND distro != ''")]


def recent(limit: int = 20) -> list[dict]:
    with closing(_connect()) as conn:
        return fetch(conn, f'SELECT {_LISTED} FROM runs ORDER BY started_at DESC LIMIT ?', (limit,))


def remember_pass_over(workspace: str, task: str, role: str, reason: str, since: float, *,
                       check: str = 'start') -> None:
    """Record that ``task`` in ``workspace`` is being passed over for ``reason`` since ``since``;
    ``check`` says what gave the reason: 'guard' (checked again on a held pass) or 'start'."""
    with closing(_connect()) as conn, conn:
        conn.execute(
            'INSERT INTO pass_overs (workspace, task, role, reason, since, "check") VALUES (?, ?, ?, ?, ?, ?) '
            'ON CONFLICT(workspace, task) DO UPDATE SET role = excluded.role, reason = excluded.reason, '
            'since = excluded.since, "check" = excluded."check"',
            (workspace, task, role, reason, since, check))


def forget_pass_over(workspace: str, task: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute('DELETE FROM pass_overs WHERE workspace = ? AND task = ?', (workspace, task))


def list_pass_overs(workspace: str | None = None) -> list[dict]:
    """Pass-overs this device's Dispatcher has recorded, optionally for one workspace."""
    with closing(_connect()) as conn:
        if workspace is None:
            rows = conn.execute(
                'SELECT workspace, task, role, reason, since, "check" FROM pass_overs ORDER BY since').fetchall()
        else:
            rows = conn.execute(
                'SELECT workspace, task, role, reason, since, "check" FROM pass_overs WHERE workspace = ? ORDER BY since',
                (workspace,)).fetchall()
    return [dict(row) for row in rows]


def hold_claims(workspace: str, until: float, reason: str) -> None:
    """Try no other claim in ``workspace`` before ``until``, for ``reason``."""
    with closing(_connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO claim_holds VALUES (?, ?, ?)', (workspace, until, reason))


def claim_hold(workspace: str) -> dict | None:
    """``hold_claims``' last hold on ``workspace``, over or not."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT until, reason FROM claim_holds WHERE workspace = ?', (workspace,)).fetchone()
    return dict(row) if row else None


def claims_linked(pairs: list[str]) -> None:
    """The pairs the dashboard server has a live link with for claims now."""
    if linked_claims() == sorted(pairs):
        return
    with closing(_connect()) as conn, conn:
        conn.execute('DELETE FROM claim_links')
        conn.executemany('INSERT INTO claim_links VALUES (?)', [(pair,) for pair in pairs])


def linked_claims() -> list[str]:
    """``claims_linked``' last report, the server running or not."""
    with closing(_connect()) as conn:
        return [row['pair'] for row in conn.execute('SELECT pair FROM claim_links ORDER BY pair')]


def switch_off(workspace: str) -> dict | None:
    """The failure-limit switch-off for ``workspace``, until a flow role is on again."""
    with closing(_connect()) as conn:
        row = conn.execute('SELECT * FROM switch_offs WHERE workspace = ?', (workspace,)).fetchone()
    return dict(row) if row else None
