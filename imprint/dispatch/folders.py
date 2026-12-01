"""Where a project lives on this device (ADR 0220, "Projects").

A Task names its project, never a folder. The Dispatcher needs the folder:

1. the project's mapping in this device's project roots (written by ingest
   and ``imprint workspace map``), else
2. the folder of the most recent agent session in that project, named the
   way the Board names a session's project ([`server.py`](../server.py),
   ``_board_project``).

The folder must be in a git repository: Dispatched sessions work in a
worktree of it, on a branch made from the branch checked out there
(ADR 0223). A project with no such folder is reported with the reason,
never guessed.

A project's folder is its repository's main checkout. Agents also work in
linked worktrees (the Dispatcher's own under ``~/.imprint/worktrees/``,
Claude Code's subagents' under ``.claude/worktrees/``), so a session
folder there is taken only when no other folder of the project exists,
and a linked worktree found either way stands for its repository's main
worktree, at the same place inside it, while that main worktree exists
(ADR 0268: the project's folder never follows whichever Task ran last).
"""

from __future__ import annotations

import os
import posixpath
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar

from .. import agent_activity, config, workspace_policy
from ..cli_conversations import derive_project
from ..wsl_paths import linux_to_windows, windows_to_linux
from . import git

# How many recent session folders are looked at for a project with no mapping.
RECENT_FOLDERS = 200
OPEN_STATUSES = ('ready', 'in_progress', 'review')


# How long the project a session folder is named after is kept: naming it reads the folder's
# manifests, through \\wsl.localhost for a WSL folder, for up to RECENT_FOLDERS folders (T-r2w21).
SESSION_PROJECT_TTL = 600.0
_session_projects: dict[tuple[str, str], tuple[float, str]] = {}


def _session_project(directory: str) -> str:
    """The project the Board gives a session working in ``directory``: named
    from the folder as the session's client sees it, so a WSL session's
    folder is taken as its Linux path. Kept for ``SESSION_PROJECT_TTL``."""
    key = (str(config.get_data_dir()), directory)
    held = _session_projects.get(key)
    if held and time.monotonic() - held[0] < SESSION_PROJECT_TTL:
        return held[1]
    located = windows_to_linux(directory)
    found = (derive_project(located[1]) or derive_project(directory)) if located else derive_project(directory)
    if len(_session_projects) >= 4 * RECENT_FOLDERS:
        _session_projects.clear()
    _session_projects[key] = (time.monotonic(), found)
    return found


# A read that only shows where projects live and what is checked out there (the Dispatcher's
# status) may take a resolution or worktree listing this many seconds old; a start never does.
_reuse: ContextVar[float] = ContextVar('folders_reuse', default=0.0)
_kept: dict[tuple, tuple[float, object]] = {}


@contextmanager
def reuse(seconds: float):
    """Within this block, ``resolve`` and ``worktrees.listing`` answer from
    one at most ``seconds`` old, from this block or any other caller
    (T-r2w21)."""
    token = _reuse.set(seconds)
    try:
        yield
    finally:
        _reuse.reset(token)


def kept(key: tuple, compute):
    """``compute()``, or within ``reuse`` its answer for ``key`` when it is
    young enough; every answer is kept for the next ``reuse`` read."""
    key = (str(config.get_data_dir()), *key)
    age = _reuse.get()
    held = _kept.get(key)
    if age > 0 and held and time.monotonic() - held[0] < age:
        return held[1]
    found = compute()
    if len(_kept) >= 500:
        _kept.clear()
    _kept[key] = (time.monotonic(), found)
    return found


def forget() -> None:
    """Drop what ``kept`` and ``_session_project`` hold (tests)."""
    _kept.clear()
    _session_projects.clear()


# Where agents keep worktrees of a project: the Dispatcher's (ADR 0223) and Claude Code's subagents'.
AGENT_WORKTREES = (('.imprint', 'worktrees'), ('.claude', 'worktrees'))


def _agent_worktree(directory: str) -> bool:
    """Whether ``directory`` is inside a folder where agents keep worktrees,
    written with either separator."""
    parts = [part.lower() for part in re.split(r'[\\/]+', directory)]
    return any(tuple(parts[i:i + 2]) == place for place in AGENT_WORKTREES for i in range(len(parts) - 1))


def _from_sessions(project: str) -> str | None:
    """The most recent session folder of ``project`` that still exists, one
    outside agents' worktrees when there is any."""
    fallback = None
    for directory in agent_activity.recent_directories(RECENT_FOLDERS):
        try:
            if _session_project(directory) != project or not os.path.isdir(directory):
                continue
        except (OSError, ValueError):
            continue
        if not _agent_worktree(directory):
            return directory
        fallback = fallback or directory
    return fallback


def _unavailable(project: str, reason: str, path: str | None = None, source: str | None = None, *,
                 missing: bool = False) -> dict:
    """``missing``: no folder is known for it here at all, so the device may set it up (ADR 0253)."""
    return {'project': project, 'ok': False, 'path': path, 'source': source, 'reason': reason, 'missing': missing}


def resolve(project: str, workspace: str | None = None) -> dict:
    """Where ``project`` lives on this device (``_resolve``); within
    ``reuse``, a resolution young enough stands."""
    return dict(kept(('resolve', project, workspace), lambda: _resolve(project, workspace)))


def _resolve(project: str, workspace: str | None = None) -> dict:
    """Where ``project`` lives on this device.

    Available: ``{'project', 'ok': True, 'path', 'source', 'distro',
    'repository', 'subfolder', 'branch', 'commit', 'git_dir'}``. ``path`` is the folder
    as this runtime opens it; ``source`` is ``mapping`` or ``session``;
    ``distro`` names the WSL distribution it lives in, if any, and
    ``repository`` is the repository's top folder as git there reports it;
    ``subfolder`` is the folder's place inside the repository (``''`` at
    its top); ``branch`` is the checked-out branch (``None`` on a detached
    HEAD), ``commit`` the checked-out commit and ``git_dir`` the repository's
    git directory as git there names it. Otherwise ``{'project',
    'ok': False, 'reason', …}``."""
    path, source = workspace_policy.project_root(project, workspace), 'mapping'
    if path is None:
        path, source = _from_sessions(project), 'session'
    if path is None:
        return _unavailable(project, f'No folder is known for {project} on this device: '
                                     f'map one with `imprint workspace map {project} <dir>`', missing=True)
    if not os.path.isdir(path):
        return _unavailable(project, f'{path} is not a folder on this device', path, source)
    try:
        # One git call: a WSL folder costs a wsl.exe start for each.
        # --abbrev-ref applies to the revisions after it, so the full commit comes first.
        top, inside, git_dir, common_dir, commit, branch = git.run(
            path, 'rev-parse', '--show-toplevel', '--show-prefix',
            '--path-format=absolute', '--git-dir', '--git-common-dir',
            'HEAD', '--abbrev-ref', 'HEAD').splitlines()
    except git.GitError as error:
        return _unavailable(project, f'{path} is not in a git repository that git can read here: {error}', path, source)
    except ValueError:
        return _unavailable(project, f'git did not report the repository of {path}', path, source)
    distro, _ = git.location(path)
    found = {'project': project, 'ok': True, 'path': path, 'source': source, 'distro': distro,
             'repository': top, 'subfolder': inside.rstrip('/'),
             'branch': None if branch == 'HEAD' else branch, 'commit': commit, 'git_dir': common_dir}
    if _same_path(git_dir, common_dir, distro):
        return found
    return _main_checkout(found, common_dir) or found


def _same_path(a: str, b: str, distro: str | None) -> bool:
    """Whether two folders git named are one: a WSL distribution's as
    written, since this runtime cannot resolve them; this system's by their
    real paths, as git lists worktrees by theirs."""
    if distro:
        return posixpath.normpath(a) == posixpath.normpath(b)
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _main_checkout(found: dict, common_dir: str) -> dict | None:
    """``found``, a folder in a linked worktree, moved to the same place in
    its repository's main worktree, with what is checked out there; None
    when there is none to move to, so the folder stays as it was found: a
    bare repository, a git directory kept apart from its main worktree
    (git then lists that directory as the main worktree), a main worktree
    without that folder, or git failing."""
    paths = posixpath if found['distro'] else os.path
    top, name = paths.split(paths.normpath(common_dir))
    if name != '.git':
        return None
    try:
        listing = git.run(found['path'], 'worktree', 'list', '--porcelain')
    except git.GitError:
        return None
    # The main worktree comes first, its lines up to the first blank one.
    main = {}
    for line in listing.splitlines():
        if not line.strip():
            break
        key, _, value = line.partition(' ')
        main[key] = value
    listed = main.get('worktree')
    if not listed or 'bare' in main or not main.get('HEAD') or not _same_path(listed, top, found['distro']):
        return None
    parts = [part for part in found['subfolder'].split('/') if part]
    if found['distro']:
        try:
            path = linux_to_windows(posixpath.join(listed, *parts), found['distro'])
        except ValueError:
            return None
    else:
        path = os.path.normpath(os.path.join(listed, *parts))
    if not os.path.isdir(path):
        return None
    branch = main.get('branch', '')
    return {**found, 'path': path, 'repository': listed,
            'branch': branch[len('refs/heads/'):] if branch.startswith('refs/heads/') else None,
            'commit': main['HEAD']}


def open_projects(workspace: str | None = None) -> list[dict]:
    """Each project with Tasks the Dispatcher could take (Ready, In progress
    or Review), and where it lives on this device."""
    from .. import tasks
    projects = sorted({state['project'] for state in tasks.listing(workspace=workspace)
                       if state['status'] in OPEN_STATUSES and state['project']})
    return [resolve(project, workspace) for project in projects]


RUNNING_TTL = 30.0  # how stale the Board's strip, polling every 5 s, lets the list of running distributions be
_running: dict = {'at': 0.0, 'names': None}


def _running_distributions(max_age: float) -> list[str]:
    import time
    from ..wsl_paths import running_distributions
    now = time.monotonic()
    # No age allowed means ask now: on Windows the monotonic clock moves in ~15 ms steps, so an
    # age test alone would let two calls in one step share an answer.
    if max_age <= 0 or _running['names'] is None or now - _running['at'] > max_age:
        _running.update(at=now, names=running_distributions() or [])
    return _running['names']


def distributions(workspace: str | None = None, *, max_age: float = 0.0) -> list[str]:
    """The WSL distributions this device's projects live in, as their
    mappings and recent sessions name them; only running ones, since
    looking into a stopped one starts it (ADR 0201). Which are running is
    asked afresh unless ``max_age`` lets an answer that old stand: the
    Board's strip only shows it; the Dispatcher acts on a fresh one."""
    places = set()
    for path in [*workspace_policy.mapped_roots(workspace), *agent_activity.recent_directories(RECENT_FOLDERS)]:
        located = windows_to_linux(path)
        if located:
            places.add(located[0])
    running = _running_distributions(max_age)
    return sorted(place for place in places if place in running)
