"""Durable filesystem scope and purge exclusions, independent of workspace.json.

Also which workspace a directory belongs to (ADR 0072): a project's
``.imprint/workspace.json`` proposes one, and this device's approved roots
decide whether it is honoured. A new root an agent asks for through
``use_workspace`` waits as a request until the person approves it (ADR 0386).

Stdlib only: the session-start and Stop hooks resolve a session's workspace
through it.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import stat

from . import config
from .git_marker import is_repository_marker
from .wsl_paths import client_path, native_path


def workspace_name(workspace=None):
    name = workspace or config.get_active_workspace()
    if config.validate_workspace_name(name) or name not in config.get_known_workspaces():
        raise ValueError(f'Unknown or invalid workspace: {name}')
    return name


@contextmanager
def _db(*, immediate: bool = True):
    """The policy database in one transaction. ``immediate`` takes the write
    lock at once, as every change and :func:`write_guard` do; a read leaves
    it out, so it never waits for a guard held across Qdrant writes."""
    directory = config.get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(directory / 'workspace-policy.sqlite3', timeout=10)
    try:
        conn.execute('CREATE TABLE IF NOT EXISTS roots (workspace TEXT, path TEXT, PRIMARY KEY(workspace, path))')
        conn.execute('CREATE TABLE IF NOT EXISTS exclusions (workspace TEXT, kind TEXT, path TEXT, recursive INTEGER, PRIMARY KEY(workspace, kind, path))')
        conn.execute('CREATE TABLE IF NOT EXISTS project_roots (workspace TEXT, project TEXT, path TEXT, PRIMARY KEY(workspace, project))')
        # Agents' use_workspace requests waiting for the person (ADR 0386). Device-local, never synced.
        conn.execute('CREATE TABLE IF NOT EXISTS use_requests (path TEXT, workspace TEXT, session TEXT, '
                     'client TEXT, asked_at REAL, PRIMARY KEY(path, workspace))')
        # Placement rules for moved memories (imprint.projects, ADR 0036)
        conn.execute('CREATE TABLE IF NOT EXISTS placements (workspace TEXT, project TEXT, source TEXT, target TEXT, PRIMARY KEY(workspace, project, source))')
        # When each rule last changed, and removed rules as an empty target,
        # so paired devices take the newest (ADR 0134).
        from .private_store import add_column
        add_column(conn, 'placements', 'updated_at', 'REAL NOT NULL DEFAULT 0')
        conn.commit()
        conn.execute('BEGIN IMMEDIATE' if immediate else 'BEGIN')
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def canonical(path):
    if not isinstance(path, str) or not path.strip() or '\x00' in path:
        raise ValueError('A nonempty filesystem path is required')
    return Path(native_path(path)).expanduser().resolve()


def contains(root, path):
    return path == root or path.is_relative_to(root)


def _overlaps(conn, ws, path):
    """Other workspaces whose roots contain, or lie inside, ``path``."""
    return sorted({owner for owner, other in conn.execute('SELECT workspace, path FROM roots')
                   if owner != ws and (contains(Path(other), path) or contains(path, Path(other)))})


def _add_root(conn, ws, path, allow_overlap):
    conflicts = _overlaps(conn, ws, path)
    if conflicts and not allow_overlap:
        raise ValueError(f'Root overlaps workspace(s): {", ".join(conflicts)}. Confirm with workspace roots add --allow-overlap.')
    conn.execute('INSERT OR IGNORE INTO roots VALUES (?, ?)', (ws, str(path)))
    return conflicts


def roots(workspace=None):
    ws = workspace_name(workspace)
    with _db(immediate=False) as conn:
        return [row[0] for row in conn.execute('SELECT path FROM roots WHERE workspace=? ORDER BY path', (ws,))]


def add_root(path, workspace=None, *, allow_overlap=False):
    ws, path = workspace_name(workspace), canonical(path)
    if not path.is_dir():
        raise ValueError('Workspace roots must be existing directories')
    with _db() as conn:
        conflicts = _add_root(conn, ws, path, allow_overlap)
    return {'workspace': ws, 'roots': roots(ws), 'overlaps': conflicts}


def remove_root(path, workspace=None):
    ws, path = workspace_name(workspace), canonical(path)
    with _db() as conn:
        conn.execute('DELETE FROM roots WHERE workspace=? AND path=?', (ws, str(path)))
    return {'workspace': ws, 'roots': roots(ws)}


def ensure_ingest_paths(paths, workspace=None):
    """Bind the first root atomically; later roots require an explicit add."""
    ws = workspace_name(workspace)
    paths = [canonical(path) for path in paths]
    if not paths:
        raise ValueError('At least one ingest path is required')
    with _db() as conn:
        approved = [Path(row[0]) for row in conn.execute('SELECT path FROM roots WHERE workspace=?', (ws,))]
        if not approved:
            first = ingest_root(paths[0])
            if not first.is_dir():
                raise ValueError('Ingest root does not exist')
            _add_root(conn, ws, first, False)
            approved = [first]
        for path in paths:
            if not any(contains(root, path) for root in approved):
                raise ValueError(f'{path} is outside workspace {ws!r} roots. Use istaryo workspace roots add <directory> to approve another root.')
    return ws


def ingest_root(path):
    """The directory whose approval admits ``path``: itself, or a file's folder."""
    return path if path.is_dir() else path.parent


def unapproved_root(path, workspace=None, *, bind_first=True):
    """The root ``ensure_ingest_paths([path], workspace)`` would refuse, without binding anything.

    None when that ingest is admitted, including, with ``bind_first``, when
    it would bind the first root of a workspace without roots. Otherwise the
    directory that admits ``path`` once approved, with the other workspaces
    whose roots it overlaps: adding it then needs their sharing confirmed
    (ADR 0015). Without ``bind_first`` that first root needs approval too:
    a job the person did not confirm gives no workspace its first root
    (ADR 0386).
    """
    ws, path = workspace_name(workspace), canonical(path)
    root = ingest_root(path)
    with _db(immediate=False) as conn:
        approved = [Path(row[0]) for row in conn.execute('SELECT path FROM roots WHERE workspace=?', (ws,))]
        if any(contains(other, path) for other in approved):
            return None
        if not approved and not root.is_dir():
            raise ValueError('Ingest root does not exist')
        overlaps = _overlaps(conn, ws, root)
        if bind_first and not approved and not overlaps:
            return None
        return {'workspace': ws, 'root': str(root), 'overlaps': overlaps}


def has_roots(workspace):
    """Whether ``workspace`` has an approved root on this device, read
    without the policy's write lock: what decides whether an ingest would
    bind its first root."""
    path = config.get_data_dir() / 'workspace-policy.sqlite3'
    if not path.exists():
        return False
    conn = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=10)
    try:
        return conn.execute('SELECT 1 FROM roots WHERE workspace=? LIMIT 1', (workspace,)).fetchone() is not None
    except sqlite3.OperationalError as error:
        if 'no such table' not in str(error):
            raise
        return False  # another process is creating the database
    finally:
        conn.close()


def path_allowed(path, workspace=None):
    resolved = canonical(str(path))
    return any(contains(Path(root), resolved) for root in roots(workspace))


def transcript_allowed(path, workspace=None):
    """Whether a client conversation belongs to ``workspace`` (ADR 0034, ADR 0072).

    Ownership comes from the recorded cwd evidence (Claude Code records it per
    entry, Codex per session and turn; ADR 0037; Cursor's folder name when it
    stands for exactly one existing directory, ADR 0052), never Claude's
    encoded folder name. Every cwd must be claimed by this workspace or by
    none (``Place.claimants``): a project file this device approved claims its
    project for the one workspace it names; otherwise every workspace whose
    roots contain the cwd claims it. A conversation about a project another
    workspace claimed stays there; one no workspace claimed is learned by the
    workspace that learns it. Without cwd evidence only an explicitly selected
    associations.unassigned_workspace may ingest it (ADR 0100).
    """
    from .transcripts import cwds
    ws = workspace_name(workspace)
    with _db(immediate=False) as conn:
        claims = _claims(conn)
    # Clients repeat the cwd on most records. Resolve each one once: through
    # \\wsl.localhost every resolution is a filesystem round trip.
    checked = set()
    for cwd in cwds(path):
        if not isinstance(cwd, str):
            return False
        if cwd in checked:
            continue
        checked.add(cwd)
        if not Path(native_path(cwd)).is_absolute():
            return False
        claimants = place(canonical(cwd), claims, git=False).claimants
        if claimants and ws not in claimants:
            return False
    return bool(checked) or config._get('associations.unassigned_workspace') == ws


# ── Which workspace a directory belongs to (ADR 0072) ──────────────────────

PROJECT_FILE = Path('.imprint', 'workspace.json')


def _claims(conn):
    return [(owner, Path(root)) for owner, root in conn.execute('SELECT workspace, path FROM roots')]


def _homes():
    """The home directories of the user whose paths are resolved: this
    runtime's and, for a WSL client of a Windows runtime, the client's."""
    homes = {Path.home().resolve()}
    if os.environ.get('IMPRINT_WSL_HOME'):
        homes.add(canonical(os.environ['IMPRINT_WSL_HOME']))
    return homes


def _candidates(directory):
    """``directory`` and its ancestors that can be a project, nearest first.

    A filesystem root, a home directory or an ancestor of one never is: a
    project file there would assign every directory beneath it, and a home
    that is a git repository (dotfiles) is not a project.
    """
    homes = _homes()
    for candidate in (directory, *directory.parents):
        if candidate.parent == candidate or any(contains(candidate, home) for home in homes):
            return
        yield candidate


def read_project_file(path):
    """(workspace the project file names, why it was ignored)."""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return None, f'{client_path(str(path))} was ignored: {error}'
    name = data.get('workspace') if isinstance(data, dict) else None
    error = config.validate_workspace_name(name) if isinstance(name, str) else 'expected {"workspace": "<name>"}'
    if error:
        return None, f'{client_path(str(path))} was ignored: {error}'
    return name, ''


class Place:
    """What this device says about one directory's workspace.

    ``project`` is the nearest directory that holds a project file or is a git
    repository's root (``None`` outside any project); ``file`` the nearest
    project file. The file's workspace is honoured (``trusted``) only when a
    root of that workspace contains the file's directory: the file proposes,
    this device's approval decides. ``assigned`` is the trusted file's
    workspace, else the workspace with the most specific root containing the
    directory, else ``None`` (no claim, or roots of several workspaces tie).
    """

    def __init__(self, directory, claims, *, git=True):
        self.project = self.file = self.proposal = None
        self.note = ''
        if directory is not None:
            for candidate in _candidates(directory):
                has_file = (candidate / PROJECT_FILE).is_file()
                if self.project is None and (has_file or git and is_repository_marker(candidate / '.git')):
                    self.project = candidate
                if has_file:
                    self.file = candidate / PROJECT_FILE
                    self.proposal, self.note = read_project_file(self.file)
                    break
        self.trusted = bool(self.proposal) and any(
            owner == self.proposal and contains(root, self.file.parent) for owner, root in claims)
        containing = [(owner, root) for owner, root in claims
                      if directory is not None and contains(root, directory)]
        self.roots = sorted({owner for owner, _ in containing})
        deepest = max((len(root.parts) for _, root in containing), default=0)
        nearest = sorted({owner for owner, root in containing if len(root.parts) == deepest})
        self.root = next((str(root) for _, root in containing if len(root.parts) == deepest), '')
        if self.trusted:
            self.assigned, self.reason = self.proposal, 'file'
        elif len(nearest) == 1:
            self.assigned, self.reason = nearest[0], 'root'
        else:
            self.assigned, self.reason = None, ''
        self.tied = nearest if len(nearest) > 1 else []

    @property
    def claimants(self):
        """The workspaces this directory's conversations belong to: the trusted
        file's, else every workspace whose roots contain it (shared roots
        share them), else none."""
        return [self.proposal] if self.trusted else self.roots


def place(directory, claims=None, *, git=True):
    if claims is None:
        with _db(immediate=False) as conn:
            claims = _claims(conn)
    return Place(directory, claims, git=git)


def _default(session):
    """(workspace, why) when nothing assigns a directory: the active workspace
    for a command; for an agent session ``workspace.unassigned`` when set."""
    if session:
        from .config_schema import resolve as setting
        name, _ = setting('workspace.unassigned')
        if name:
            return workspace_name(name), 'the workspace.unassigned setting'
    return workspace_name(), 'the active workspace'


def resolve(directory, *, session=False):
    """Which workspace a command or agent session in ``directory`` uses.

    ``IMPRINT_WORKSPACE`` first, then the directory's ``Place``: its trusted
    project file, else its most specific approved root. Otherwise the default
    (``_default``). ``directory`` is ``None`` for a session without a working
    directory. A tool's explicit ``workspace`` argument outranks all of these.
    """
    where = place(None if directory is None else canonical(str(directory)))
    pinned = os.environ.get('IMPRINT_WORKSPACE')
    if pinned:
        workspace, reason, source = workspace_name(pinned), 'env', 'IMPRINT_WORKSPACE'
    elif where.assigned:
        workspace, reason = workspace_name(where.assigned), where.reason
        source = client_path(str(where.file) if reason == 'file' else where.root)
    else:
        (workspace, source), reason = _default(session), 'default'
    return {'workspace': workspace, 'reason': reason, 'source': source,
            'project': client_path(str(where.project)) if where.project else None,
            'project_dir': str(where.project) if where.project else None,
            'file': client_path(str(where.file)) if where.file else None,
            'proposal': where.proposal, 'trusted': where.trusted, 'tied': where.tied, 'note': where.note}


def describe(resolution):
    """Why a resolution chose its workspace, for people and agents."""
    return {'env': 'IMPRINT_WORKSPACE', 'file': f'project file {resolution["source"]}',
            'root': f'approved root {resolution["source"]}'}.get(
        resolution['reason'], f'{resolution["source"]}; nothing assigns this directory')


def ask(resolution, *, workspace_tool=True):
    """What an agent should ask the user about this project's workspace, or ''.

    Nothing outside a project, and nothing once a trusted project file or an
    explicit ``IMPRINT_WORKSPACE`` decided. In a project its roots assign,
    only a project file proposing another workspace is asked about.
    """
    if not resolution['project'] or resolution['reason'] in ('env', 'file'):
        return ''
    proposal, current = resolution['proposal'], resolution['workspace']
    if resolution['reason'] == 'root' and proposal in (None, current):
        return ''
    known = config.get_known_workspaces()
    existing = ', '.join(known)
    change = ('then call use_workspace with their choice.' if workspace_tool else
              'then ask them to run `istaryo workspace use <name>` in this folder and reconnect.')
    if proposal:
        missing = '' if proposal in known else ', which does not exist on this device yet'
        return (f"{resolution['file']} asks for workspace '{proposal}'{missing}. "
                f"This device has not approved it for this project, so this session uses '{current}'. "
                f"Ask the user once whether to use '{proposal}' or another workspace ({existing}), " + change)
    shared = f"; roots of {' and '.join(resolution['tied'])} both cover it" if resolution['tied'] else ''
    return (f"No workspace is assigned to this project ({resolution['project']}{shared}), "
            f"so this session uses '{current}'. Ask the user once which workspace it should use, "
            f"an existing one ({existing}) or a new name, " + change)


def notice(resolution, *, workspace_tool=True):
    """The note and question an agent session in this directory gets, or ''."""
    told = ' '.join(part for part in (resolution['note'], ask(resolution, workspace_tool=workspace_tool)) if part)
    return f'Istaryo: {told}' if told else ''


def _project_directory(name, directory):
    """``directory`` as a project folder ``name`` may be assigned to, or ValueError."""
    error = config.validate_workspace_name(name) if isinstance(name, str) else 'a workspace name is required'
    if error:
        raise ValueError(f'Invalid workspace name: {error}')
    directory = canonical(str(directory))
    if not directory.is_dir():
        raise ValueError(f'{client_path(str(directory))} is not a directory')
    if next(_candidates(directory), None) != directory:
        raise ValueError('A filesystem root or home directory cannot be a project: '
                         'a project file there would assign every directory beneath it')
    return directory


def _shared(conn, name, directory, allow_overlap, claims):
    """Other workspaces whose roots overlap ``directory``; ValueError unless
    sharing is confirmed. A folder a root of ``name`` already contains was
    confirmed when the later of the overlapping roots was approved."""
    overlaps = _overlaps(conn, name, directory)
    if overlaps and not allow_overlap and not _approved(claims, name, directory):
        raise ValueError(f'{client_path(str(directory))} overlaps the roots of workspace(s) {", ".join(overlaps)}. '
                         f'Ask whether {name!r} should share it; if so, repeat with --allow-overlap '
                         '(command line) or allow_overlap=true (use_workspace).')
    return overlaps


def _approved(claims, name, directory):
    """Whether a root of ``name`` on this device already contains ``directory``."""
    return any(owner == name and contains(root, directory) for owner, root in claims)


def use_workspace(name, directory, *, allow_overlap=False):
    """Assign the project at ``directory`` to workspace ``name`` on this device.

    The person's choice: the CLI's ``imprint workspace use``, and Approve on
    an agent's request in the dashboard (ADR 0386). Creates the workspace if
    it is new (like the CLI and dashboard), approves ``directory`` as one of
    its roots unless a root of it already contains the directory, writes
    ``directory/.imprint/workspace.json`` and settles an agent's request for
    the same folder and workspace. Other workspaces' roots that overlap the
    directory need ``allow_overlap``, as any root does (ADR 0015); then
    nothing changes before it is confirmed. Git is left alone: committing
    the file is the user's choice.
    """
    directory = _project_directory(name, directory)
    with _db() as conn:
        claims = _claims(conn)
        return _assign(conn, name, directory, claims, _shared(conn, name, directory, allow_overlap, claims))


def _is_link(path):
    """Whether ``path`` itself leads elsewhere: a symbolic link, a junction,
    or a Linux link in a WSL folder, which Windows reports by its tag alone.
    0x20000000 is the bit of a tag that names something else; a file OneDrive
    keeps online has a tag without it."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(found.st_mode) or bool(getattr(found, 'st_reparse_tag', 0) & 0x20000000)


def _refuse_links(directory):
    """ValueError when the project's file or its folder is a link, as a
    cloned repository can bring one: writing there would change a file that
    is not the project's."""
    for path in ((directory / PROJECT_FILE).parent, directory / PROJECT_FILE):
        if _is_link(path):
            raise ValueError(f'{client_path(str(path))} is a link, and Istaryo writes the project\'s workspace '
                             'there. Check where it leads, remove it and try again.')


def _write_project_file(file, name):
    """Write the project file as a new file that takes the old one's place.
    Except on Windows this happens inside the folder that was opened, so a
    link put in the folder's place after :func:`_refuse_links` is not
    followed."""
    content = (json.dumps({'workspace': name}) + '\n').encode('utf-8')
    new = f'.{file.name}.{os.urandom(8).hex()}'
    folder = None
    try:
        file.parent.mkdir(exist_ok=True)
        if os.name != 'nt':
            folder = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        here = file.parent if folder is None else Path()
        creating = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
        stream = os.fdopen(os.open(here / new, creating, 0o666, dir_fd=folder), 'wb')
        try:
            with stream:
                stream.write(content)
            os.replace(here / new, here / file.name, src_dir_fd=folder, dst_dir_fd=folder)
        except OSError:
            os.unlink(here / new, dir_fd=folder)
            raise
    except OSError as error:
        raise ValueError(f'{client_path(str(file))} could not be written: {error}') from None
    finally:
        if folder is not None:
            os.close(folder)


def _assign(conn, name, directory, claims, overlaps):
    _refuse_links(directory)
    created = config.register_workspace(name)
    approved = not _approved(claims, name, directory)
    if approved:
        conn.execute('INSERT OR IGNORE INTO roots VALUES (?, ?)', (name, str(directory)))
    conn.execute('DELETE FROM use_requests WHERE path=? AND workspace=?', (str(directory), name))
    file = directory / PROJECT_FILE
    _write_project_file(file, name)
    return {'workspace': name, 'created': created, 'project': client_path(str(directory)),
            'file': client_path(str(file)), 'root_added': approved, 'overlaps': overlaps, 'pending': False}


# ── An agent's use_workspace: the person approves a new root (ADR 0386) ──

def request_workspace(name, directory, *, allow_overlap=False, session=None, client=None):
    """What the ``use_workspace`` MCP tool does for an agent in a project.

    A folder a root of ``name`` already contains is assigned at once, as
    :func:`use_workspace` does. Any other folder would need a new root, which
    only the person approves: the workspace is created if new (that approves
    nothing), and the request is recorded for the dashboard's Needs you,
    once per folder and workspace, with the asking session and client. No
    root is added and no file is written (``pending``) until the person
    approves it there or runs ``imprint workspace use`` in the folder.
    """
    import time
    directory = _project_directory(name, directory)
    with _db() as conn:
        claims = _claims(conn)
        overlaps = _shared(conn, name, directory, allow_overlap, claims)
        if _approved(claims, name, directory):
            return _assign(conn, name, directory, claims, overlaps)
        created = config.register_workspace(name)
        conn.execute('INSERT INTO use_requests VALUES (?, ?, ?, ?, ?) ON CONFLICT(path, workspace) DO UPDATE SET '
                     'session=excluded.session, client=excluded.client, asked_at=excluded.asked_at',
                     (str(directory), name, session or '', client or '', time.time()))
    return {'workspace': name, 'created': created, 'project': client_path(str(directory)),
            'file': client_path(str(directory / PROJECT_FILE)), 'root_added': False, 'overlaps': overlaps,
            'pending': True, 'request': request_id(name, directory)}


def request_id(name, directory):
    """A request's id: its folder and workspace, hashed, so a repeat ask keeps it."""
    from hashlib import sha256
    return sha256(f'{name}\n{directory}'.encode()).hexdigest()[:16]


def use_requests():
    """Agents' requests waiting for the person, newest first.

    Read without the policy's write lock, which a long ingest holds, since
    Needs you reads this every few seconds. A request whose folder a root of
    its workspace now contains is settled, however it was approved, and is
    left out. ``overlaps`` are the other workspaces the folder would be
    shared with if approved now.
    """
    path = config.get_data_dir() / 'workspace-policy.sqlite3'
    if not path.exists():
        return []
    conn = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=10)
    try:
        asked = conn.execute('SELECT path, workspace, session, client, asked_at FROM use_requests '
                             'ORDER BY asked_at DESC').fetchall()
        claims = _claims(conn) if asked else []
        found = []
        for folder, name, session, client, asked_at in asked:
            directory = Path(folder)
            if _approved(claims, name, directory):
                continue
            found.append({'id': request_id(name, directory), 'workspace': name, 'folder': client_path(folder),
                          'file': client_path(str(directory / PROJECT_FILE)), 'session': session or None,
                          'client': client or None, 'asked_at': asked_at,
                          'overlaps': _overlaps(conn, name, directory)})
    except sqlite3.OperationalError as error:
        if 'no such table' not in str(error):
            raise
        return []  # an older policy database, or another process is creating it
    finally:
        conn.close()
    return found


def _request(conn, request):
    if not isinstance(request, str) or not request or len(request) > 64:
        raise ValueError('a request id is a short text')
    for folder, name in conn.execute('SELECT path, workspace FROM use_requests'):
        if request_id(name, Path(folder)) == request:
            return folder, name
    raise LookupError('No such request: it was approved, declined or settled already.')


def approve_request(request, *, allow_overlap=False):
    """The person approves an agent's request: :func:`use_workspace` for its
    folder and workspace. ``allow_overlap`` confirms the sharing the
    dashboard showed. LookupError when it is gone; ValueError when the path
    no longer leads to the folder that was asked for and shown, for example
    after a link took its place."""
    with _db() as conn:
        folder, name = _request(conn, request)
    now = canonical(folder)
    if now != Path(folder):
        raise ValueError(f'{client_path(folder)} changed since the agent asked: it now leads to '
                         f'{client_path(str(now))}. Nothing was approved; decline this request and ask again.')
    return use_workspace(name, folder, allow_overlap=allow_overlap)


def decline_request(request):
    """The person declines an agent's request: it is forgotten and nothing
    changes. LookupError when it is gone."""
    with _db() as conn:
        folder, name = _request(conn, request)
        conn.execute('DELETE FROM use_requests WHERE path=? AND workspace=?', (folder, name))
    return {'workspace': name, 'folder': client_path(folder), 'declined': True}


def source_key(value):
    if not isinstance(value, str) or not value.strip() or value in ('.', '/', '\\') or '\x00' in value:
        raise ValueError('A specific source or directory prefix is required')
    value = value.replace('\\', '/').rstrip('/')
    if value in ('', '.', '..'):
        raise ValueError('A specific source or directory prefix is required')
    return value


def matches(value, target, recursive, kind):
    if kind == 'path':
        if not value:
            return False
        path = canonical(value)
        root = canonical(target)
        return contains(root, path) if recursive else path == root
    value = value.replace('\\', '/')
    return value == target or (recursive and value.startswith(target + '/'))


def exclude(target, kind, recursive, workspace=None):
    ws = workspace_name(workspace)
    with _db() as conn:
        conn.execute('INSERT OR REPLACE INTO exclusions VALUES (?, ?, ?, ?)', (ws, kind, target, int(recursive)))


def exclusions(workspace=None):
    ws = workspace_name(workspace)
    with _db(immediate=False) as conn:
        return [{'kind': kind, 'path': path, 'recursive': bool(recursive)} for kind, path, recursive in
                conn.execute('SELECT kind, path, recursive FROM exclusions WHERE workspace=? ORDER BY kind, path', (ws,))]


def exclusion_rules(workspace):
    """``exclusions`` of a workspace by name, read only: without creating
    the policy database or waiting for its write lock. Upkeep's due check
    and sync's listing of snapshots read it often."""
    path = config.get_data_dir() / 'workspace-policy.sqlite3'
    if not path.exists():
        return []
    conn = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=10)
    try:
        rows = conn.execute('SELECT kind, path, recursive FROM exclusions WHERE workspace=? ORDER BY kind, path',
                            (workspace,)).fetchall()
    except sqlite3.OperationalError as error:
        if 'no such table' not in str(error):
            raise  # an unreadable policy must not let a purged source leave
        return []  # another process is creating the database
    finally:
        conn.close()
    return [{'kind': kind, 'path': path, 'recursive': bool(recursive)} for kind, path, recursive in rows]


def is_excluded(*, path='', source='', workspace=None, rules=None):
    rules = exclusions(workspace) if rules is None else rules
    return any(matches(path if rule['kind'] == 'path' else source,
                       rule['path'], rule['recursive'], rule['kind']) for rule in rules)


def record_excluded(record, rules):
    """Whether ``rules`` exclude a memory or a snapshot head's provenance
    with its source. A physical path counts only where it was recorded:
    another device's path names no file here."""
    path = record.get('source_path', '') if record.get('source_path_local') is not False else ''
    return is_excluded(path=path, source=record.get('source', ''), rules=rules)


def _check_records(records, rules):
    for record in records:
        if record_excluded(record, rules):
            raise ValueError(f"Source excluded after purge: {record.get('source', '')}. Restore its workspace exclusion explicitly before importing it again.")


def check_records(records, workspace=None):
    _check_records(records, exclusions(workspace))


@contextmanager
def write_guard(records, workspace=None):
    # Serialize the final upsert against purge exclusions, after slow inference.
    ws = workspace_name(workspace)
    with _db() as conn:
        rules = [{'kind': kind, 'path': path, 'recursive': bool(recursive)} for kind, path, recursive in
                 conn.execute('SELECT kind, path, recursive FROM exclusions WHERE workspace=?', (ws,))]
        _check_records(records, rules)
        yield rules


def restore(target, kind, workspace=None):
    ws = workspace_name(workspace)
    target = str(canonical(target)) if kind == 'path' else source_key(target)
    with _db() as conn:
        conn.execute('DELETE FROM exclusions WHERE workspace=? AND kind=? AND path=?', (ws, kind, target))


def remove_workspace(workspace):
    from . import config_schema
    with _db() as conn:
        conn.execute('DELETE FROM roots WHERE workspace=?', (workspace,))
        conn.execute('DELETE FROM exclusions WHERE workspace=?', (workspace,))
        conn.execute('DELETE FROM project_roots WHERE workspace=?', (workspace,))
        conn.execute('DELETE FROM placements WHERE workspace=?', (workspace,))
        conn.execute('DELETE FROM use_requests WHERE workspace=?', (workspace,))
    # Sessions outside an assigned project fall back to the active workspace.
    if config_schema.resolve('workspace.unassigned') == (workspace, 'config'):
        config_schema.reset_value('workspace.unassigned')
    if config_schema.resolve('associations.unassigned_workspace') == (workspace, 'config'):
        config_schema.reset_value('associations.unassigned_workspace')


def map_project(project, path, workspace=None):
    ws, path = workspace_name(workspace), canonical(path)
    if not isinstance(project, str) or not project.strip() or len(project) > 256 or not path.is_dir():
        raise ValueError('A project name and existing local directory are required')
    ensure_ingest_paths([str(path)], ws)
    with _db() as conn:
        conn.execute('INSERT OR REPLACE INTO project_roots VALUES (?, ?, ?)', (ws, project, str(path)))
    return {'workspace': ws, 'project': project, 'path': str(path)}


def mapped_roots(workspace=None):
    """Every folder a project is mapped to in this workspace on this device."""
    ws = workspace_name(workspace)
    with _db(immediate=False) as conn:
        return [row[0] for row in conn.execute('SELECT path FROM project_roots WHERE workspace=?', (ws,))]


def project_root(project, workspace=None):
    ws = workspace_name(workspace)
    with _db(immediate=False) as conn:
        row = conn.execute('SELECT path FROM project_roots WHERE workspace=? AND project=?', (ws, project)).fetchone()
        return row[0] if row else None
