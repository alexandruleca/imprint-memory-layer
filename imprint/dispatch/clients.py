"""Which clients the Dispatcher can start on this device (ADR 0222).

A client is available when its binary is found, its ``--help`` lists the
safety flags its runner passes (an older version is refused rather than
run with less safety), nothing else keeps it from running there (Cursor
CLI's sandbox, ADR 0247), and Imprint is connected to it, so the session
can take its claim over. Every available client is allowed until the person
unticks it (``dispatch.excluded_clients``). A Task assigned to no client
goes to the next allowed client in this device's Rotation for the
workspace and place, in the runners' order, unless a role pins a client or
``dispatch.default_client`` names one (ADR 0261, amended for per-role
clients). The check runs when the dashboard server starts, every hour, and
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
from concurrent.futures import Future, wait
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import runners

# Clients with a one-shot mode but no sandbox and no check of each action:
# listed wherever they are installed, on this system and in each WSL
# distribution, and never started (ADR 0222).
UNSAFE = (('cline', 'Cline', 'cline'), ('openclaw', 'OpenClaw', 'openclaw'))
UNSAFE_REASON = ('installed, but it has no safe unattended mode (no sandbox and no check of each action), so the '
                 'Dispatcher never starts it')
CHECK_EVERY = 3600.0
TIMEOUT = 15
_cache: dict = {}
_lock = threading.Lock()
_status_snapshot: ContextVar[dict | None] = ContextVar('dispatch_client_snapshot', default=None)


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


def _call(argv: list[str], where: str | None = None, cwd: str | None = None) -> tuple[int, str]:
    """(exit code, output) of ``argv`` here, or in the WSL distribution
    ``where``; in the folder ``cwd`` (as it is named there) when given."""
    if where:
        from . import wsl
        code, out, err = wsl.call(where, argv, timeout=TIMEOUT, cwd=cwd)
        return code, out + err
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run(argv, capture_output=True, timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL,
                              cwd=cwd, **options)
    except subprocess.TimeoutExpired:  # whose text would hold the whole command
        raise RuntimeError(f'{argv[0]} did not answer within {TIMEOUT} seconds') from None
    except subprocess.SubprocessError as error:
        raise RuntimeError(str(error)) from None
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace')


def lookup(runner: runners.Runner, where: str | None = None) -> runners.Found:
    """The client's binary here (``runners.lookup``) or inside the WSL
    distribution ``where``: its setting when it names a Linux path, the
    login shell's PATH (for Cursor CLI also its installer's folder, passing
    over another program that took its name; ADR 0440), then a VS Code
    Server extension's bundled binary."""
    if not where:
        return runners.lookup(runner)
    from . import wsl
    configured = runners.configured(runner, where)
    if configured:
        return runners.Found(configured if wsl.is_program(where, configured) else None)
    if runner.versions:
        found = wsl.lookup(where, runner)
    elif runner.folders:
        found = runners.Found(wsl.find(where, runner.binary, runner.folders))
    else:
        found = runners.Found(next((path for name in runner.names if (path := wsl.which(where, name))), None))
    if found.binary:
        return found
    bundled = wsl.bundled(where, runner)
    return runners.Found(bundled[0] if bundled else None, found.foreign)


def binary(runner: runners.Runner, where: str | None = None) -> str | None:
    """The client's binary here, or in the WSL distribution ``where`` (``lookup``)."""
    return lookup(runner, where).binary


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
            if runner.client == 'opencode':
                return _opencode_has_imprint(wsl.read(where, home + '/.config/opencode/opencode.json'))
            if runner.client == 'grok':
                text = wsl.read(where, home + '/.grok/config.toml')
                return bool(text) and 'imprint' in (tomllib.loads(text).get('mcp_servers') or {})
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
        if runner.client == 'opencode':
            folder = os.environ.get('OPENCODE_CONFIG_DIR') or os.path.join(
                os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config', 'opencode')
            path = Path(folder, 'opencode.json')
            return path.is_file() and _opencode_has_imprint(path.read_text(encoding='utf-8'))
        if runner.client == 'grok':
            path = Path(os.environ.get('GROK_HOME') or Path.home() / '.grok') / 'config.toml'
            return path.is_file() and 'imprint' in (tomllib.loads(path.read_text(encoding='utf-8')).get('mcp_servers') or {})
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        return False
    return False


def _cursor_has_imprint(text: str | None) -> bool:
    """Whether Cursor's user ``mcp.json`` starts Imprint's server: user servers
    need no approval, so a Dispatched session reaches it (ADR 0247)."""
    if not text:
        return False
    found = json.loads(text)
    return isinstance(found, dict) and isinstance(found.get('mcpServers'), dict) and 'imprint' in found['mcpServers']


def _opencode_has_imprint(text: str | None) -> bool:
    """Whether OpenCode's ``opencode.json`` starts Istaryo's server, in the
    layout setup writes or in OpenCode 2's own (``mcp.servers``)."""
    found = json.loads(text or '{}')
    entries = found.get('mcp') if isinstance(found, dict) else None
    return isinstance(entries, dict) and ('imprint' in entries or 'imprint' in (entries.get('servers') or {}))


def detect(runner: runners.Runner, where: str | None = None) -> dict:
    """``{'client', 'label', 'where', 'available', 'version', 'binary',
    'reason'}`` for one client on this system, or in the WSL distribution ``where``."""
    found = {'client': runner.client, 'label': runner.label, 'where': where, 'available': False, 'version': None,
             'binary': None, 'reason': None}
    unsupported = runner.unsupported(where)
    if unsupported:
        return {**found, 'reason': unsupported}
    try:
        looked = lookup(runner, where)
    except RuntimeError as error:
        return {**found, 'reason': str(error)}
    binary = looked.binary
    if not binary:
        return {**found, 'reason': _missing(runner, where, looked.foreign)}
    found['binary'] = binary
    try:
        found['version'] = (_run([binary, '--version'], where).strip().splitlines() or [''])[0][:80] or None
        text = _run([binary, *runner.help_args], where)
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        return {**found, 'reason': f'{binary} did not run: {error}'}
    missing = [flag for flag in runner.required if flag not in text]
    said = found['version'] or ''
    if missing and not runner.is_own(binary if where else os.path.realpath(binary), said):
        # Another program the setting names, which the lookup takes as it is (ADR 0440).
        return {**found, 'reason': f'{runner.setting} names {binary}, which is {runners.program(binary, said)}, not '
                                   f"{runner.label}: set it to {runner.label}'s binary, or clear it"}
    if missing:
        return {**found, 'reason': f'this version lacks {", ".join(missing)}, which Dispatched sessions need: update it'}
    problem = runner.problem(binary, lambda argv: _call(argv, where), where)
    if problem:
        return {**found, 'reason': problem}
    if where and not connected(runner, where):
        # A distribution's profile is enrolled by imprint wsl setup, not by connect (ADR 0235).
        return {**found, 'reason': f'Istaryo is not connected to {runner.label} in {where}: '
                                   f'run `istaryo wsl setup --distribution {where} --target {runner.client}`'}
    if not where and not connected(runner):
        return {**found, 'reason': f'Istaryo is not connected to {runner.label}: run `istaryo connect {runner.client}`'}
    if runner.auth:
        # Only a clear "not signed in" makes it unavailable: an answer it cannot read leaves it available (ADR 0255).
        try:
            output = _call([binary, *runner.auth], where)[1]
        except (OSError, RuntimeError):
            output = ''
        if runner.signed_out(output):
            return {**found, 'reason': f'{runner.label} is not signed in here: run `{runner.login_with(binary)}`'}
    return {**found, 'available': True}


def _missing(runner: runners.Runner, where: str | None = None, foreign: runners.Foreign | None = None) -> str:
    """Why the client was not found here, or in the WSL distribution
    ``where``; ``foreign``: another program that holds its name there."""
    named = runners.configured(runner, where)
    if named:
        return f'{runner.setting} names {named}, which is not a program {f"in {where}" if where else "on this system"}'
    if foreign:
        return foreign.reason(runner)
    places = 'on PATH or in VS Code' if runner.extension else 'on PATH'
    value = _setting(runner.setting)
    if not value:
        return f'not installed: no {runner.names_text} {places}, and {runner.setting} is not set'
    # The setting names the binary for the other place: a Linux path for WSL, or a Windows one for here.
    other = 'is no Linux path' if where else 'names a program in WSL'
    return f'not installed: no {runner.names_text} {places}, and {runner.setting} ({value}) {other}'


def offers(runner: runners.Runner, binary: str, where: str | None = None, cwd: str | None = None) -> dict:
    """``Runner.offers`` asked now of ``binary``, here or in the WSL
    distribution ``where``, in the folder ``cwd`` the client starts in: a run
    asks the binary it starts as it starts it and from where it starts it,
    never the hourly detection, which may have seen another, nor from the
    Dispatcher's own folder, from which a launcher may find another
    interpreter (ADR 0260)."""
    return runner.offers(binary, lambda argv: _call(argv, where, cwd), where)


def installed(name: str, where: str | None = None) -> str | None:
    """A command installed on this system, or in the WSL distribution
    ``where``: on PATH (the login shell's, in WSL), else in one of the
    folders under the home where installers put it (``runners.USER_BINS``)."""
    if where:
        from . import wsl
        return wsl.find(where, name, runners.USER_BINS)
    return shutil.which(name) or runners.in_folders(name, runners.USER_BINS)


def detected(*, refresh: bool = False, where: str | None = None) -> list[dict]:
    """Every runner's client on this system, or in the WSL distribution
    ``where``, in the runners' order, checked at most hourly unless ``refresh``."""
    snapshot = _status_snapshot.get()
    if snapshot is not None:
        return [dict(found) for found in snapshot.get(where, ())]
    with _lock:
        cached = _cache.get(where)
        if refresh or cached is None or time.monotonic() - cached['at'] >= CHECK_EVERY:
            found = [detect(runner, where) for runner in runners.RUNNERS.values()]
            found += [{'client': client, 'label': label, 'where': where, 'available': False, 'version': None,
                       'binary': binary, 'reason': UNSAFE_REASON}
                      for client, label, name in UNSAFE if (binary := installed(name, where))]
            _cache[where] = cached = {'at': time.monotonic(), 'found': found}
        return [dict(found) for found in cached['found']]


@contextmanager
def status_snapshot(places, *, refresh: bool, seconds: float):
    """Use one bounded detection snapshot throughout an advisory status read."""
    checks: dict[str | None, Future] = {where: Future() for where in (None, *places)}

    def probe() -> None:
        for where, check in checks.items():
            if not check.set_running_or_notify_cancel():
                continue
            try:
                check.set_result(detected(refresh=refresh, where=where))
            except Exception as error:
                check.set_exception(error)

    # A CLI process can exit while a probe is still inside a subprocess timeout.
    threading.Thread(target=probe, name='imprint-status-clients', daemon=True).start()
    done, pending = wait(checks.values(), timeout=seconds)
    for check in pending:
        check.cancel()
    snapshot = {where: check.result() for where, check in checks.items() if check in done}
    token = _status_snapshot.set(snapshot)
    try:
        yield [where or 'this system' for where, check in checks.items() if check in pending]
    finally:
        _status_snapshot.reset(token)


def launch_problem(runner: runners.Runner, binary: str, where: str | None = None) -> str | None:
    """Check that the selected executable still meets the runner's requirements."""
    problem = runner.problem(binary, lambda argv: _call(argv, where), where)
    if problem:
        forget(where)
    return problem


def forget(where: str | None = None) -> None:
    """Check the clients of this system, or of the WSL distribution
    ``where``, again on their next use after a launch check or run failed."""
    with _lock:
        _cache.pop(where, None)


def allowed(*, refresh: bool = False, where: str | None = None) -> list[str]:
    """The clients available here, or in the WSL distribution ``where``,
    that the person has not unticked, in the runners' order."""
    off = excluded()
    return [found['client'] for found in detected(refresh=refresh, where=where)
            if found['available'] and found['client'] not in off]


def rotation(choices: list[str], last: str | None) -> list[str]:
    """``choices`` in the runners' order, starting after ``last``: the order
    a Rotation offers them in (ADR 0261)."""
    order = [c for c in runners.RUNNERS if c in choices] + [c for c in choices if c not in runners.RUNNERS]
    if last in order:
        at = order.index(last) + 1
        order = order[at:] + order[:at]
    return order


def busy(place: str | None = None) -> set[str]:
    """The clients with a Dispatched session running on this device at
    ``place`` (this system, or a WSL distribution)."""
    from . import store
    return {run['client'] for run in store.unfinished() if (run.get('distro') or '') == (place or '')}


def default(choices: list[str] | None = None, *, workspace: str | None = None, place: str | None = None,
            skip=(), rotate_only: bool = False) -> str | None:
    """The client for a Task assigned to none (ADR 0261): the one
    ``dispatch.default_client`` names, when allowed; else the next in this
    device's Rotation for ``workspace`` at ``place``, preferring one with no
    session running there. ``skip``: clients not to choose (a reviewer's
    worker). ``rotate_only``: skip ``dispatch.default_client`` and go straight
    to the Rotation (an unavailable role pin)."""
    choices = allowed(where=place) if choices is None else choices
    if not rotate_only:
        chosen = _setting('dispatch.default_client')
        if chosen in choices and chosen not in skip:
            return chosen
    from . import store
    order = [c for c in rotation(choices, store.rotation_last(workspace or '', place or '')) if c not in skip]
    running = busy(place)
    return next((c for c in order if c not in running), order[0] if order else None)


def listing(*, refresh: bool = False, places=(), workspace: str | None = None) -> list[dict]:
    """The clients as the Board's strip shows them, on this system and in
    each WSL distribution of ``places``, with ``allowed`` and ``next``, the
    one an unassigned Task in ``workspace`` would go to (``default``, its
    earlier name, says the same)."""
    off = excluded()
    shown = []
    for where in (None, *places):
        found = detected(refresh=refresh, where=where)
        choices = [f['client'] for f in found if f['available'] and f['client'] not in off]
        chosen = default(choices, workspace=workspace, place=where)
        shown += [{**f, 'allowed': f['available'] and f['client'] not in off, 'default': f['client'] == chosen,
                   'next': f['client'] == chosen} for f in found]
    return shown


def for_task(state: dict, choices: list[str], device: str, *, workspace: str | None = None,
             place: str | None = None, role: str | None = None) -> str | None:
    """Which client works ``state``: a client it is assigned to (alone, or
    on this device) when allowed; else the role's pinned client when that
    role has one and it is allowed here; else ``dispatch.default_client``
    then the Rotation of ``workspace`` at ``place``. An unavailable role pin
    falls back to the Rotation alone. None when it is assigned only to
    clients that are not allowed here."""
    named = []
    for assignee in state.get('assignees') or []:
        client, _, on = assignee.partition('@')
        if client and client in runners.RUNNERS and (not on or on.lower() == device.lower()):
            named.append(client)
        elif client and client not in runners.RUNNERS and client not in ('user',):
            named.append(client)  # a client no runner starts: never the default instead
    if named:
        return next((client for client in named if client in choices), None)
    pinned = role_pin(workspace, role) if role else ''
    if pinned:
        if pinned in choices:
            return pinned
        return default(choices, workspace=workspace, place=place, rotate_only=True)
    return default(choices, workspace=workspace, place=place)


def role_pin(workspace: str | None, role: str | None) -> str:
    """The client pinned for ``role`` in ``workspace``, or '' for Any."""
    if not workspace or not role:
        return ''
    from . import store
    if role not in store.CLIENT_ROLES:
        return ''
    return store.role_client(workspace, role)


def role_notes(workspace: str, choices_by_place: dict[str | None, list[str]], *,
               next_reviews: list[dict] | None = None) -> list[dict]:
    """What the Board's strip says about role pins: an unavailable pin falls
    back to Rotation, and a Review pin that matches the worker yields to the
    next client. Each note once while the condition holds."""
    from . import runners, store
    notes = []
    pins = store.role_clients(workspace)
    # Availability is per place; a pin is unavailable when it is missing from
    # every place's allowed list (or from this system's when there is only one).
    allowed_anywhere = {client for choices in choices_by_place.values() for client in choices}
    for role, pinned in pins.items():
        if not pinned:
            continue
        label = runners.RUNNERS[pinned].label if pinned in runners.RUNNERS else pinned
        if pinned not in allowed_anywhere:
            notes.append({'role': role, 'kind': 'unavailable',
                          'text': f"{role.capitalize()} is pinned to {label}, which cannot run here; "
                                  'clients take those tasks in turn.'})
    for state in next_reviews or ():
        if state.get('role') != 'review':
            continue
        pinned = pins.get('review') or ''
        if not pinned:
            continue
        from . import guards
        did = guards.worker_client(state, workspace)
        if pinned == did and state.get('client') and state['client'] != pinned:
            label = runners.RUNNERS[pinned].label if pinned in runners.RUNNERS else pinned
            other = runners.RUNNERS[state['client']].label if state['client'] in runners.RUNNERS else state['client']
            notes.append({'role': 'review', 'kind': 'independence', 'task': state['id'],
                          'text': f"Review is pinned to {label}, which did {state['id']}'s work; "
                                  f"{other} reviews it."})
            break  # one note: the strip says so once
    return notes
