"""Which clients the Dispatcher can start on this device (ADR 0222).

A client is available when its binary is found, its ``--help`` lists the
safety flags its runner passes (an older version is refused rather than
run with less safety), nothing else keeps it from running there (Cursor
CLI's sandbox, ADR 0237), and Imprint is connected to it, so the session
can take its claim over. Every available client is allowed until the person
unticks it (``dispatch.excluded_clients``); the default client is
``dispatch.default_client``, else the first allowed one in the runners'
order. The check runs when the dashboard server starts, every hour, and
when the Board's strip asks for it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

from . import runners

# Clients with a one-shot mode but no sandbox and no check of each action:
# listed when installed, never started (ADR 0222).
UNSAFE = (('opencode', 'OpenCode', 'opencode'), ('cline', 'Cline', 'cline'), ('openclaw', 'OpenClaw', 'openclaw'))
CHECK_EVERY = 3600.0
TIMEOUT = 15
_cache: dict = {}
_lock = threading.Lock()


def _setting(key: str) -> str:
    from ..config_schema import resolve
    return str(resolve(key)[0] or '').strip()


def excluded() -> set[str]:
    return {name.strip() for name in _setting('dispatch.excluded_clients').split(',') if name.strip()}


def _run(argv: list[str], where: str | None = None) -> str:
    if where:
        from . import wsl
        return wsl.run(where, argv, timeout=TIMEOUT)
    return _call(argv)[1]


def _call(argv: list[str], where: str | None = None) -> tuple[int, str]:
    """(exit code, output) of ``argv`` here, or in the WSL distribution ``where``."""
    if where:
        from . import wsl
        code, out, err = wsl.call(where, argv, timeout=TIMEOUT)
        return code, out + err
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run(argv, capture_output=True, timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL,
                              **options)
    except subprocess.SubprocessError as error:
        raise RuntimeError(str(error)) from None
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace')


def binary(runner: runners.Runner, where: str | None = None) -> str | None:
    """The client's binary here (``runners.find``) or inside the WSL
    distribution ``where``: its setting when it names a Linux path, the
    login shell's PATH, then a VS Code Server extension's bundled binary."""
    if not where:
        return runners.find(runner)
    from . import wsl
    configured = _setting(runner.setting)
    if configured.startswith('/'):
        return configured if wsl.is_file(where, configured) else None
    found = next((path for name in runner.names if (path := wsl.which(where, name))), None)
    if found:
        return found
    bundled = wsl.bundled(where, runner)
    return bundled[0] if bundled else None


def connected(runner: runners.Runner, where: str | None = None) -> bool:
    """Whether the client's own configuration starts Imprint's MCP server."""
    if where:
        from . import wsl
        home = wsl.home(where)
        try:
            if runner.client == 'claude-code':
                text = wsl.read(where, home + '/.claude.json')
                return bool(text) and 'imprint' in (json.loads(text).get('mcpServers') or {})
            if runner.client == 'codex':
                text = wsl.read(where, home + '/.codex/config.toml')
                return bool(text) and 'imprint' in (tomllib.loads(text).get('mcp_servers') or {})
            if runner.client == 'cursor':
                return _cursor_has_imprint(wsl.read(where, home + '/.cursor/mcp.json'))
        except (ValueError, tomllib.TOMLDecodeError):
            return False
        return False
    try:
        if runner.client == 'claude-code':
            home = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home())
            for path in (home / '.claude.json', Path.home() / '.claude.json'):
                if path.is_file():
                    servers = json.loads(path.read_text(encoding='utf-8')).get('mcpServers') or {}
                    if 'imprint' in servers:
                        return True
            return False
        if runner.client == 'codex':
            path = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'config.toml'
            return path.is_file() and 'imprint' in (tomllib.loads(path.read_text(encoding='utf-8')).get('mcp_servers') or {})
        if runner.client == 'cursor':
            path = Path.home() / '.cursor' / 'mcp.json'  # always the home's: CURSOR_CONFIG_DIR does not move it
            return path.is_file() and _cursor_has_imprint(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        return False
    return False


def _cursor_has_imprint(text: str | None) -> bool:
    """Whether Cursor's user ``mcp.json`` starts Imprint's server: user servers
    need no approval, so a Dispatched session reaches it (ADR 0237)."""
    if not text:
        return False
    found = json.loads(text)
    return isinstance(found, dict) and isinstance(found.get('mcpServers'), dict) and 'imprint' in found['mcpServers']


def detect(runner: runners.Runner, where: str | None = None) -> dict:
    """``{'client', 'label', 'where', 'available', 'version', 'binary',
    'reason'}`` for one client on this system, or in the WSL distribution ``where``."""
    found = {'client': runner.client, 'label': runner.label, 'where': where, 'available': False, 'version': None,
             'binary': None, 'reason': None}
    try:
        binary = globals()['binary'](runner, where)
    except RuntimeError as error:
        return {**found, 'reason': str(error)}
    if not binary:
        configured = _setting(runner.setting)
        if configured and (not where or configured.startswith('/')):
            return {**found, 'reason': f'not installed: {runner.setting} names {configured}, which is not a program '
                                       f'{"in " + where if where else "on this system"}'}
        places = 'on PATH or in VS Code' if runner.extension else 'on PATH'
        # In a distribution only a Linux path in the setting is used.
        setting = f'{runner.setting} names no Linux path' if configured else f'{runner.setting} is not set'
        return {**found, 'reason': f'not installed: no {runner.names_text} {places}, and {setting}'}
    found['binary'] = binary
    try:
        found['version'] = (_run([binary, '--version'], where).strip().splitlines() or [''])[0][:80] or None
        text = _run([binary, *runner.help_args], where)
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        return {**found, 'reason': f'{binary} did not run: {error}'}
    missing = [flag for flag in runner.required if flag not in text]
    if missing:
        return {**found, 'reason': f'this version lacks {", ".join(missing)}, which Dispatched sessions need: update it'}
    problem = runner.problem(binary, lambda argv: _call(argv, where), where)
    if problem:
        return {**found, 'reason': problem}
    if where and not connected(runner, where):
        # A distribution's profile is enrolled by imprint wsl setup, not by connect (ADR 0235).
        return {**found, 'reason': f'Imprint is not connected to {runner.label} in {where}: '
                                   f'run `imprint wsl setup --distribution {where} --target {runner.client}`'}
    if not where and not connected(runner):
        return {**found, 'reason': f'Imprint is not connected to {runner.label}: run `imprint connect {runner.client}`'}
    return {**found, 'available': True}


def detected(*, refresh: bool = False, where: str | None = None) -> list[dict]:
    """Every runner's client on this system, or in the WSL distribution
    ``where``, in the runners' order, checked at most hourly unless ``refresh``."""
    with _lock:
        cached = _cache.get(where)
        if refresh or cached is None or time.monotonic() - cached['at'] >= CHECK_EVERY:
            found = [detect(runner, where) for runner in runners.RUNNERS.values()]
            if not where:
                found += [{'client': client, 'label': label, 'where': None, 'available': False, 'version': None,
                           'binary': binary,
                           'reason': 'installed, but it has no safe unattended mode (no sandbox and no check of '
                                     'each action), so the Dispatcher never starts it'}
                          for client, label, name in UNSAFE if (binary := shutil.which(name))]
            _cache[where] = cached = {'at': time.monotonic(), 'found': found}
        return [dict(found) for found in cached['found']]


def allowed(*, refresh: bool = False, where: str | None = None) -> list[str]:
    """The clients available here, or in the WSL distribution ``where``,
    that the person has not unticked, in the runners' order."""
    off = excluded()
    return [found['client'] for found in detected(refresh=refresh, where=where)
            if found['available'] and found['client'] not in off]


def default(choices: list[str] | None = None) -> str | None:
    """The client for a Task assigned to none: the person's choice when it is allowed, else the first allowed."""
    choices = allowed() if choices is None else choices
    chosen = _setting('dispatch.default_client')
    return chosen if chosen in choices else (choices[0] if choices else None)


def listing(*, refresh: bool = False, places=()) -> list[dict]:
    """The clients as the Board's strip shows them, on this system and in
    each WSL distribution of ``places``, with ``allowed`` and ``default``."""
    off = excluded()
    shown = []
    for where in (None, *places):
        found = detected(refresh=refresh, where=where)
        choices = [f['client'] for f in found if f['available'] and f['client'] not in off]
        chosen = default(choices)
        shown += [{**f, 'allowed': f['available'] and f['client'] not in off, 'default': f['client'] == chosen}
                  for f in found]
    return shown


def for_task(state: dict, choices: list[str], device: str) -> str | None:
    """Which client works ``state``: a client it is assigned to (alone, or
    on this device) when allowed, else the default client; None when it is
    assigned only to clients that are not allowed here."""
    named = []
    for assignee in state.get('assignees') or []:
        client, _, on = assignee.partition('@')
        if client and client in runners.RUNNERS and (not on or on.lower() == device.lower()):
            named.append(client)
        elif client and client not in runners.RUNNERS and client not in ('user',):
            named.append(client)  # a client no runner starts: never the default instead
    if named:
        return next((client for client in named if client in choices), None)
    return default(choices)
