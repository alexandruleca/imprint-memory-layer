"""A device's Dispatcher sets up the projects it has work for (ADR 0253).

A device whose folder for a project is a git repository with a remote
records, in the workspace's Board, where the repository is cloned from and
the branch its work starts from (``tasks.record_project_source``). A
device whose Dispatcher has a role on for a workspace, and which has no
folder for a project with work for those roles, clones that record into
``~/.imprint/projects/<project>`` (on a Windows runtime whose projects all
live in one WSL distribution, inside it), approves and maps the clone as
the project's folder in that workspace, and leaves installing the
project's dependencies to the Dispatched session. A clone that fails shows
on the Board's strip and is tried again later, backing off up to hourly.
Imprint never deletes a clone it made.

All of it runs on one background thread, so a slow clone never keeps the
Dispatcher from watching its sessions.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import tasks, workspace_policy
from . import folders, git, store

# How often a project's source is recorded again, and how long a failed setup waits before its next try.
RECORD_EVERY = 3600.0
BACKOFF = (60.0, 300.0, 900.0, 3600.0)
CLONE_TIMEOUT = 900
# What a clone may use to reach a remote: never ext::, fd:: or a local path (ADR 0253).
ALLOWED_PROTOCOLS = 'https:http:ssh'

_lock = threading.Lock()
_recorded: dict[tuple[str, str], float] = {}
_state: dict[tuple[str, str], dict] = {}
_worker: threading.Thread | None = None


def _setting(key: str):
    from ..config_schema import resolve
    return resolve(key)[0]


def enabled() -> bool:
    return bool(_setting('dispatch.setup_projects'))


def folder_name(project: str) -> str:
    """The clone's folder name: the project's name with anything but
    letters, digits, dots, hyphens and underscores made a hyphen."""
    return re.sub(r'[^A-Za-z0-9._-]+', '-', project).strip('.-') or 'project'


# ── Recording where a project is cloned from ─────────────────────────────

def record(workspace: str, project: str, folder: dict) -> bool:
    """Record ``folder``'s remote and branch for ``project``, at most hourly
    unless it changed: the remote its branch tracks, else ``origin``."""
    key = (workspace, project)
    if time.monotonic() - _recorded.get(key, -RECORD_EVERY) < RECORD_EVERY or not folder.get('branch'):
        return False
    _recorded[key] = time.monotonic()
    path = folder['path']
    remote_name = git.upstream_remote(path, folder['branch']) or 'origin'
    try:
        url = git.run(path, 'remote', 'get-url', remote_name)
    except git.GitError:
        return False
    return tasks.record_project_source(project, url, folder['branch'], workspace=workspace)


def record_all(workspace: str) -> None:
    """Record the source of each project of the workspace's open Tasks that has a folder here."""
    for folder in folders.open_projects(workspace):
        if folder['ok']:
            try:
                record(workspace, folder['project'], folder)
            except Exception as error:  # one project's trouble must not stop the others
                print(f"[imprint] dispatcher could not record where {folder['project']} comes from: {error}",
                      file=sys.stderr, flush=True)


# ── Setting projects up ──────────────────────────────────────────────────

def wanted(workspace: str, roles: set[str]) -> list[str]:
    """The projects with work for ``roles`` in ``workspace`` that have no
    folder on this device: Ready or Stale Tasks for Work, Tasks in Review for
    Review, Backlog Tasks without criteria for Refine."""
    from . import loop
    states = [*(loop.candidates(workspace) if 'work' in roles else []),
              *(loop.reviews(workspace) if 'review' in roles else []),
              *(loop.refinements(workspace) if 'refine' in roles else [])]
    projects = []
    for project in dict.fromkeys(state['project'] for state in states if state.get('project')):
        if folders.resolve(project, workspace).get('missing'):
            projects.append(project)
    return projects


def place(workspace: str) -> str | None:
    """Where this device sets projects up: on a Windows runtime whose
    projects all live in one running WSL distribution, that distribution;
    otherwise this system (None)."""
    if sys.platform != 'win32':
        return None
    from .. import agent_activity
    from ..wsl_paths import windows_to_linux
    paths = [*workspace_policy.mapped_roots(workspace), *agent_activity.recent_directories(folders.RECENT_FOLDERS)]
    found = {(windows_to_linux(path) or (None,))[0] for path in paths if path}
    if len(found) == 1 and None not in found:
        distro = next(iter(found))
        if distro in folders.distributions(workspace):
            return distro
    return None


def _clone_env() -> dict:
    return {'GIT_TERMINAL_PROMPT': '0', 'GIT_ALLOW_PROTOCOL': ALLOWED_PROTOCOLS}


def clone(project: str, source: dict, distro: str | None) -> str:
    """Clone ``source`` for ``project`` into ``~/.imprint/projects`` on
    this system or in ``distro``, its base branch checked out: the folder as
    this runtime opens it. An existing clone there is kept as it is.
    RuntimeError with git's own words when it fails."""
    name = folder_name(project)
    remote = tasks.clean_remote(source['remote'])
    base = tasks.clean_branch(source['base'])
    if not remote or not base:
        raise RuntimeError('the recorded source cannot be cloned')
    argv = ['git', 'clone', '--branch', base, '--', remote]
    if distro:
        from . import wsl
        from ..wsl_paths import linux_to_windows
        target = f'{wsl.home(distro)}/.imprint/projects/{name}'
        native = linux_to_windows(target, distro)
        if not os.path.isdir(os.path.join(native, '.git')):
            wsl.run(distro, ['mkdir', '-p', target.rsplit('/', 1)[0]], timeout=30)
            env = [f'{key}={value}' for key, value in _clone_env().items()]
            code, out, err = wsl.call(distro, ['env', *env, *argv, target], timeout=CLONE_TIMEOUT)
            if code:
                raise RuntimeError(_last_line(err or out) or f'git clone exited with {code}')
        return native
    target = Path.home() / '.imprint' / 'projects' / name
    if not (target / '.git').exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
        try:
            done = subprocess.run([*argv, str(target)], capture_output=True, timeout=CLONE_TIMEOUT, check=False,
                                  stdin=subprocess.DEVNULL, env={**os.environ, **_clone_env()}, **options)
        except FileNotFoundError:
            raise RuntimeError('git is not installed') from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'git clone did not finish within {CLONE_TIMEOUT // 60} minutes') from None
        if done.returncode:
            raise RuntimeError(_last_line(done.stderr.decode('utf-8', 'replace') or done.stdout.decode('utf-8', 'replace'))
                               or f'git clone exited with {done.returncode}')
    return str(target)


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    return lines[-1][:300] if lines else ''


def set_up(workspace: str, project: str) -> dict:
    """Set ``project`` up in ``workspace`` on this device: clone it, approve
    and map the clone. The project's state as the strip shows it."""
    key = (workspace, project)
    now = time.time()
    held = _state.get(key) or {}
    if held.get('state') == 'failed' and now < held.get('next_at', 0):
        return held
    source = tasks.project_source(project, workspace=workspace)
    if not source:
        return _failed(key, project, 'no device has recorded where its repository is cloned from yet', held)
    distro = place(workspace)
    _state[key] = {'project': project, 'state': 'cloning', 'remote': source['remote'], 'distro': distro, 'at': now}
    try:
        path = clone(project, source, distro)
        workspace_policy.add_root(path, workspace)
        workspace_policy.map_project(project, path, workspace)
    except (RuntimeError, ValueError, OSError) as error:
        return _failed(key, project, str(error), held, remote=source['remote'], distro=distro)
    store.add_clone(workspace, project, path, distro, source['remote'])
    _state[key] = {'project': project, 'state': 'ready', 'path': path, 'remote': source['remote'], 'distro': distro,
                   'at': time.time()}
    print(f'[imprint] dispatcher set up {project} at {path} from {source["remote"]}', file=sys.stderr, flush=True)
    return _state[key]


def _failed(key, project: str, reason: str, held: dict, **more) -> dict:
    tries = held.get('tries', 0) + 1 if held.get('state') == 'failed' else 1
    wait = BACKOFF[min(tries, len(BACKOFF)) - 1]
    _state[key] = {'project': project, 'state': 'failed', 'reason': reason, 'tries': tries,
                   'next_at': time.time() + wait, 'at': time.time(), **more}
    return _state[key]


def setup_pass() -> None:
    """One pass: record this device's projects' sources, in the active
    workspace and every one with a role on, so that devices lacking them can
    clone them even when this one dispatches nothing; then set up the
    projects the switched-on roles have work for, one clone at a time."""
    from .. import config
    switched = set(store.switched_on_workspaces()) | set(store.workspaces_with('refine'))
    try:
        active = {config.get_active_workspace()}
    except Exception:
        active = set()
    for workspace in sorted(switched | active):
        try:
            record_all(workspace)
            if workspace not in switched or not enabled():
                continue
            for project in wanted(workspace, store.roles(workspace)):
                set_up(workspace, project)
        except Exception as error:  # the next pass tries again
            print(f'[imprint] dispatcher could not set projects up in {workspace}: {error}', file=sys.stderr, flush=True)


def start() -> bool:
    """Run a setup pass on the background thread unless one is running."""
    global _worker
    with _lock:
        if _worker is not None and _worker.is_alive():
            return False
        _worker = threading.Thread(target=setup_pass, name='imprint-dispatch-setup', daemon=True)
        _worker.start()
        return True


def status(workspace: str) -> list[dict]:
    """What the strip shows: projects being set up, failed with the reason
    and when they are tried next, and the clones Imprint made."""
    shown = {project: dict(state) for (ws, project), state in _state.items() if ws == workspace}
    for clone in store.clones(workspace):
        shown.setdefault(clone['project'], {'project': clone['project'], 'state': 'ready', 'path': clone['path'],
                                            'remote': clone['remote'], 'distro': clone['distro'],
                                            'at': clone['created_at']})
        shown[clone['project']]['imprint_clone'] = True
    return sorted(shown.values(), key=lambda s: s['project'].lower())


def reset() -> None:
    """Forget what this process tried (tests)."""
    _recorded.clear()
    _state.clear()
