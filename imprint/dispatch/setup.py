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
on the Board's strip with git's own reason (an SSH failure says so) and is
tried again later, backing off up to hourly.

A clone is made in a temporary folder beside its place and moved there only
once complete, so a clone cut short never sits where the next pass would
take it for a good one. A folder already in that place is adopted when it is
a clone of the recorded repository with a commit checked out; anything else
there is moved aside, never deleted, and the project cloned again (ADR 0267).
Imprint never deletes a clone it made.

All of it runs on one background thread, so a slow clone never keeps the
Dispatcher from watching its sessions.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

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
    """Record, at most hourly unless it changed, ``project``'s remote and the
    branch its new work starts from: the project's base as Tasks here take it
    (``guards.project_base``), never a Task's branch, and the remote that
    branch tracks, else ``origin`` (ADR 0268)."""
    from . import guards
    key = (workspace, project)
    if time.monotonic() - _recorded.get(key, -RECORD_EVERY) < RECORD_EVERY:
        return False
    _recorded[key] = time.monotonic()
    path = folder['path']
    try:
        base = guards.project_base({**folder, 'project': project}, workspace)
    except ValueError:
        return False
    if not base or base == folder.get('commit'):
        return False  # a detached HEAD: no branch to record
    remote_name = git.upstream_remote(path, base) or 'origin'
    try:
        url = git.run(path, 'remote', 'get-url', remote_name)
    except git.GitError:
        return False
    return tasks.record_project_source(project, url, base, workspace=workspace)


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


def _clone_env(ssh_configured: bool) -> dict:
    """What every clone runs with: no prompt for a password, only network
    protocols, and, unless the person configured how git runs ssh, ssh in
    batch mode, so it fails at once rather than wait for a passphrase or a
    host key no one can type in."""
    env = {'GIT_TERMINAL_PROMPT': '0', 'GIT_ALLOW_PROTOCOL': ALLOWED_PROTOCOLS}
    if not ssh_configured:
        env['GIT_SSH_COMMAND'] = 'ssh -o BatchMode=yes'
    return env


class _Here:
    """Clone operations on this system, with its own paths."""

    def __init__(self):
        self.options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}

    def call(self, argv: list[str], timeout: float, env: dict | None = None) -> tuple[int, str, str]:
        try:
            done = subprocess.run(argv, capture_output=True, timeout=timeout, check=False, stdin=subprocess.DEVNULL,
                                  env={**os.environ, **(env or {})}, **self.options)
        except FileNotFoundError:
            raise RuntimeError('git is not installed') from None
        except subprocess.TimeoutExpired:
            return 124, '', f'{argv[0]} {argv[1]} did not finish within {int(timeout) // 60} minutes'
        return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')

    def ssh_configured(self) -> bool:
        return bool(os.environ.get('GIT_SSH_COMMAND') or os.environ.get('GIT_SSH')) or \
            self.call(['git', 'config', '--get', 'core.sshCommand'], 30)[0] == 0

    def join(self, *parts: str) -> str:
        return os.path.join(*parts)

    def parent(self, path: str) -> str:
        return os.path.dirname(path)

    def is_dir(self, path: str) -> bool:
        return os.path.isdir(path)

    def is_empty(self, path: str) -> bool:
        return not os.listdir(path)

    def make_parent(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    def move(self, source: str, target: str) -> None:
        os.replace(source, target)

    def remove_dir(self, path: str) -> None:
        os.rmdir(path)

    def discard(self, path: str) -> None:
        """Remove a temporary clone this pass started and git left behind."""
        shutil.rmtree(path, ignore_errors=True)


class _InDistro:
    """Clone operations inside a WSL distribution, with its Linux paths."""

    def __init__(self, distro: str):
        from . import wsl
        self.distro, self.wsl = distro, wsl

    def call(self, argv: list[str], timeout: float, env: dict | None = None) -> tuple[int, str, str]:
        pairs = [f'{key}={value}' for key, value in (env or {}).items()]
        return self.wsl.call(self.distro, ['env', *pairs, *argv] if pairs else argv, timeout=timeout)

    def ssh_configured(self) -> bool:
        return self.call(['sh', '-c', 'test -n "$GIT_SSH_COMMAND$GIT_SSH" || git config --get core.sshCommand'],
                         30)[0] == 0

    def join(self, *parts: str) -> str:
        return '/'.join(part.rstrip('/') for part in parts)

    def parent(self, path: str) -> str:
        return path.rsplit('/', 1)[0]

    def is_dir(self, path: str) -> bool:
        return self.call(['test', '-d', path], 30)[0] == 0

    def is_empty(self, path: str) -> bool:
        code, out, _ = self.call(['ls', '-A', path], 30)
        return code == 0 and not out.strip()

    def make_parent(self, path: str) -> None:
        self.wsl.run(self.distro, ['mkdir', '-p', self.parent(path)], timeout=30)

    def move(self, source: str, target: str) -> None:
        self.wsl.run(self.distro, ['mv', '-T', '--', source, target], timeout=60)

    def remove_dir(self, path: str) -> None:
        self.wsl.run(self.distro, ['rmdir', '--', path], timeout=30)

    def discard(self, path: str) -> None:
        self.call(['rm', '-rf', '--', path], 120)


def repository(url: str) -> str:
    """A remote's repository, the same for its forms: host and path, without
    a user, a port, a trailing ``.git`` or slash, so ``git@github.com:a/b.git``
    and ``https://github.com/a/b`` are one. A local path stays itself."""
    url = (url or '').strip()
    scp = re.fullmatch(r'(?:[^@/]+@)?([^:/]+):(?!/)(.+)', url)
    if scp and '://' not in url:
        host, path = scp.group(1), scp.group(2)
    elif '://' in url:
        parts = urlsplit(url)
        host, path = parts.hostname or '', parts.path
    else:
        return os.path.normpath(url)
    path = path.strip('/')
    path = path[:-4] if path.endswith('.git') else path
    return f'{host.lower()}/{path}'


def _adoptable(ops, folder: str, remote: str) -> bool:
    """Whether ``folder`` is a clone to keep: a commit checked out, and its
    ``origin`` the recorded repository."""
    if ops.call(['git', '-C', folder, 'rev-parse', '--verify', '--quiet', 'HEAD'], 60)[0]:
        return False
    code, out, _ = ops.call(['git', '-C', folder, 'remote', 'get-url', 'origin'], 60)
    return code == 0 and repository(out.strip()) == repository(remote)


def clone(project: str, source: dict, distro: str | None) -> str:
    """Clone ``source`` for ``project`` into ``~/.imprint/projects`` on
    this system or in ``distro``, its base branch checked out: the folder as
    this runtime opens it. A clone of the same repository already there is
    kept as it is; anything else there is moved aside to
    ``<folder>.aside-<time>-<random>``. RuntimeError with git's own words when it
    fails."""
    name = folder_name(project)
    remote = tasks.clean_remote(source['remote'])
    base = tasks.work._project_base(source['base'])
    if not remote or not base:
        raise RuntimeError('the recorded source cannot be cloned')
    if distro:
        from . import wsl
        from ..wsl_paths import linux_to_windows
        ops, target = _InDistro(distro), f'{wsl.home(distro)}/.imprint/projects/{name}'
        opened = linux_to_windows(target, distro)
    else:
        ops = _Here()
        target = opened = str(Path.home() / '.imprint' / 'projects' / name)
    if ops.is_dir(target):
        if ops.is_dir(ops.join(target, '.git')) and _adoptable(ops, target, remote):
            return opened
        if ops.is_empty(target):
            ops.remove_dir(target)
        else:
            aside = f'{target}.aside-{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:4]}'
            ops.move(target, aside)
            print(f'[imprint] dispatcher moved {target} aside to {aside}: it is not a clone of {remote}',
                  file=sys.stderr, flush=True)
    ops.make_parent(target)
    temporary = ops.join(ops.parent(target), f'.{name}.cloning-{uuid.uuid4().hex[:8]}')
    env = _clone_env(ops.ssh_configured())
    code, out, err = ops.call(['git', 'clone', '--branch', base, '--', remote, temporary], CLONE_TIMEOUT, env)
    if code:
        ops.discard(temporary)
        raise RuntimeError(git_error(err or out) or f'git clone exited with {code}')
    ops.move(temporary, target)
    return opened


# What git and ssh print when ssh could not reach the remote.
_SSH_FAILURES = ('Permission denied (publickey', 'Host key verification failed', 'Could not read from remote repository',
                 'Connection closed by remote host', 'no matching host key type')
SSH_HINT = ('This device could not reach the repository over SSH: the user the dashboard runs as needs an SSH key the '
            'remote accepts, available without a prompt (ssh-agent, or the macOS Keychain), and the host in its '
            'known_hosts. Cloning it once in a terminal sets that up.')


def git_error(text: str) -> str:
    """Why a git command failed, in git's words: its ``fatal:`` or
    ``error:`` line with the line before it (ssh's own reason), rather
    than the last line, which for every ssh failure is "and the repository
    exists."; an ssh failure gets what to do about it."""
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    lines = [line for line in lines if not line.startswith('Cloning into')]
    if not lines:
        return ''
    found = next((i for i, line in enumerate(lines) if line.lower().startswith(('fatal:', 'error:'))), None)
    said = lines[-1] if found is None else ' '.join(lines[max(0, found - 1):found + 1])
    if any(marker in (text or '') for marker in _SSH_FAILURES):
        said = f'{said} {SSH_HINT}'
    return said[:600]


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
