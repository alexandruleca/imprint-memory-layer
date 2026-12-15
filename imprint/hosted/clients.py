"""The clients Imprint can host over ACP, and where each runs (ADR 0278).

The hosting layer speaks the Agent Client Protocol and knows nothing of the
client but what this module says: how its ACP server starts, which options
its start form offers, and where it may run. Only Cursor CLI is hosted for
now (its hidden ``cursor-agent acp``); Claude Code and Codex, which have ACP
adapters, would each be one more entry.

A session runs where the project lives, by the Dispatcher's rules (ADR
0222): inside the project's WSL distribution on a Windows runtime, natively
on macOS and Linux, never natively on Windows, where Cursor CLI's sandbox
does not run. Its binary is found as the Dispatcher finds it
(``dispatch.cursor.command``, the login shell's PATH, Cursor's own install
folder when another program holds its names there, ADR 0440).
The command line never holds a flag that switches the client's approvals
off (``--force``, ``--yolo``): ``dispatch.runners.check`` refuses it.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import dataclass

from ..dispatch import runners

MODES = ('agent', 'plan', 'ask')
# A model id as Cursor CLI names one, with its bracketed parameters ('claude-opus-4-8[effort=high]'); never an option.
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}(\[[A-Za-z0-9=,._ -]{0,200}\])?')
_MODEL_LINE = re.compile(r'^(\S+) - (.+?)\s*$')
MODELS_TTL = 3600.0
_models: dict = {}
_models_lock = threading.Lock()


@dataclass(frozen=True)
class HostedClient:
    client: str                  # as the Board names it: "cursor"
    label: str                   # as people read it: "Cursor CLI"
    runner: runners.Runner       # how its binary is found, shared with the Dispatcher

    def argv(self, binary: str, model: str | None) -> list[str]:
        """The checked command line of its ACP server: options before the
        ``acp`` command, which takes the root program's (Cursor's facts)."""
        model_args = ['--model', model] if model else []
        return runners.check([binary, *model_args, 'acp'])

    def unsupported(self, distro: str | None) -> str | None:
        """Why it never runs at this place: a folder of this Windows system
        outside WSL."""
        if not distro and sys.platform == 'win32':
            return (f'{self.label} sessions run inside WSL on Windows, where the project\'s folder is: this project\'s '
                    'folder is not in a WSL distribution')
        return None


CURSOR = HostedClient('cursor', 'Cursor CLI', runners.CURSOR)
CLIENTS = {CURSOR.client: CURSOR}


def get(client: str) -> HostedClient:
    try:
        return CLIENTS[client]
    except KeyError:
        raise LookupError(f'Istaryo does not host {client}: it hosts {", ".join(sorted(CLIENTS))}') from None


def check_model(model) -> str | None:
    """The chosen model, or None for the client's default; ValueError for
    anything that is not a model id."""
    if model in (None, ''):
        return None
    if not isinstance(model, str) or not _MODEL.fullmatch(model.strip()):
        raise ValueError('Choose a model from the list, or leave it to the default')
    return model.strip()


def check_mode(mode) -> str:
    if mode in (None, ''):
        return 'agent'
    if mode not in MODES:
        raise ValueError(f'The mode is one of {", ".join(MODES)}')
    return mode


def binary(client: HostedClient, distro: str | None) -> str:
    """The client's binary at the session's place; LookupError when missing."""
    from ..dispatch import clients as dispatch_clients
    try:
        found = dispatch_clients.lookup(client.runner, distro)
    except RuntimeError as error:
        raise LookupError(f'{client.label} could not be looked for{f" in {distro}" if distro else ""}: {error}') from None
    if not found.binary:
        where = f' in {distro}' if distro else ' on this device'
        why = (found.foreign.reason(client.runner) if found.foreign else
               f'install it, put {client.runner.names_text} on PATH or set {client.runner.setting}')
        raise LookupError(f'{client.label} was not found{where}: {why}')
    return found.binary


def parse_models(text: str) -> list[dict]:
    """``cursor-agent models``' list: ``{'id', 'name', 'current'}`` for each."""
    found = []
    for line in (text or '').splitlines():
        match = _MODEL_LINE.match(line.strip())
        if not match or not _MODEL.fullmatch(match[1]):
            continue
        name = match[2]
        current = '(current' in name or '(default' in name
        name = re.sub(r'\s*\((?:current|default)[^)]*\)\s*$', '', name)
        found.append({'id': match[1], 'name': name, 'current': current})
    return found


def models(client: HostedClient, distro: str | None, *, refresh: bool = False) -> list[dict]:
    """The models the client offers at a place, as its own ``models`` command
    lists them; asked at most hourly. LookupError when it cannot say."""
    key = (client.client, distro or '')
    with _models_lock:
        cached = _models.get(key)
        if cached and not refresh and time.monotonic() - cached['at'] < MODELS_TTL:
            return [dict(m) for m in cached['models']]
    from ..dispatch import clients as dispatch_clients
    found = binary(client, distro)
    try:
        code, text = dispatch_clients._call([found, 'models'], distro)
    except (OSError, RuntimeError) as error:
        raise LookupError(f'{client.label} did not list its models: {error}') from None
    listed = parse_models(text) if code == 0 else []
    if not listed:
        detail = ' '.join(text.split())[:200]
        raise LookupError(f'{client.label} did not list its models' + (f': {detail}' if detail else ''))
    with _models_lock:
        _models[key] = {'at': time.monotonic(), 'models': listed}
    return [dict(m) for m in listed]


# ── Where a project lives ─────────────────────────────────────────────

def _located(path: str) -> tuple[str | None, str]:
    """(WSL distribution, folder as the client there sees it)."""
    from ..dispatch import git
    return git.location(path)


def place(project: str, workspace: str | None) -> dict:
    """Where a project's hosted session runs on this device: ``{'project',
    'path', 'distro', 'cwd'}``, ``path`` as this runtime opens the folder
    and ``cwd`` as the client sees it. The folder is the project's mapping,
    else that of the latest agent session in it, as the Dispatcher finds it
    (ADR 0220); no git repository is needed. LookupError with the reason."""
    from .. import workspace_policy
    from ..dispatch import folders
    path = workspace_policy.project_root(project, workspace) or folders._from_sessions(project)
    if not path:
        raise LookupError(f'No folder is known for {project} on this device: map one with '
                          f'`istaryo workspace map {project} <dir>`')
    if not os.path.isdir(path):
        raise LookupError(f'{path} is not a folder on this device')
    distro, cwd = _located(path)
    return {'project': project, 'path': path, 'distro': distro, 'cwd': cwd}


def projects(workspace: str | None, *, limit: int = 60) -> list[dict]:
    """The projects this device knows a folder for, for the start form:
    mapped ones, then those of recent agent sessions, each once, with where
    its session would run. A folder in a WSL distribution that is not
    running is listed without looking into it, which would start it."""
    from .. import agent_activity, workspace_policy
    from ..dispatch import folders
    seen: dict[str, dict] = {}
    try:
        with workspace_policy._db(immediate=False) as conn:
            mapped = list(conn.execute('SELECT project, path FROM project_roots WHERE workspace=? ORDER BY project',
                                       (workspace_policy.workspace_name(workspace),)))
    except Exception:  # noqa: BLE001 - the form lists the recent folders without the mappings
        mapped = []
    recent = [(folders._session_project(d), d) for d in agent_activity.recent_directories(folders.RECENT_FOLDERS)]
    running = None
    for project, path in [*mapped, *recent]:
        if not project or project in seen or len(seen) >= limit:
            continue
        distro, cwd = _located(path)
        if distro:
            if running is None:
                running = set(folders._running_distributions(30.0))
            if distro not in running:
                seen[project] = {'project': project, 'path': path, 'distro': distro, 'cwd': cwd, 'available': True,
                                 'reason': None}
                continue
        if not os.path.isdir(path):
            continue
        reason = CURSOR.unsupported(distro)
        seen[project] = {'project': project, 'path': path, 'distro': distro, 'cwd': cwd, 'available': not reason,
                         'reason': reason}
    return list(seen.values())
