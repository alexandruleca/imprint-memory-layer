"""``imprint rc``: each session's remote-control switch from a terminal (ADR 0509).

Usage:
    python -m imprint.cli_rc
    python -m imprint.cli_rc on|off [session]
    python -m imprint.cli_rc start <client> [folder]

A bare ``rc`` lists the sessions running in the current folder.
``on`` and ``off`` change one: the only session there, or the one named by
id or unique prefix. ``start`` asks the person's dashboard to show New session
with ``cursor``, ``grok`` or ``opencode``, the folder's project and remote
control filled in; the person writes the first message and presses Start
(ADR 0512). Where the terminal holds the dashboard's secret, as a container
pins it, it starts the session itself, with the first message from stdin.
The person runs these; a Dispatched session does not.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

from . import dashboard_auth, processes, remote_control
from .config import get_data_dir

HOSTED = ('cursor', 'grok', 'opencode')
LATER = ('claude', 'claude-code', 'codex')
START_TIMEOUT = 120
# The dashboard starts a hosted session only for the person's own dashboard
# (ADR 0320): a secret this terminal was given and the dashboard refused.
NOT_THE_DASHBOARD = ('Only your dashboard starts a hosted session: start it with New session on Live, '
                     'then turn on remote control in its panel')


class DashboardRefused(RuntimeError):
    """The dashboard answered 403: the request needs the person's dashboard."""


def _utf8_output() -> None:
    """Names and client labels are Unicode, and Windows gives redirected
    output its ANSI code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def _refuse_dispatched(action: str) -> None:
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError(f'`istaryo rc {action}` is refused inside a Dispatched session: only the person '
                              'sets remote control from the terminal')


def _folder(given: str | None) -> str:
    path = os.path.abspath(given or os.getcwd())
    if not os.path.isdir(path):
        raise ValueError(f'{path} is not a folder')
    return path


def _when(at) -> str:
    if not at:
        return ''
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(at))


def _line(session: dict) -> str:
    switch = 'on' if session['on'] else 'off'
    who = ''
    if session['on']:
        who = f"  {session['by'] or ''}  {_when(session['at'])}".rstrip()
    name = session.get('name') or ''
    client = session.get('client') or ''
    return f"{session['id']}  {client}  {name}  {switch}{who}".rstrip()


def _print_sessions(sessions: list[dict], folder: str) -> None:
    if not sessions:
        print(f'No sessions run in {folder}.', flush=True)
        return
    for session in sessions:
        print(_line(session), flush=True)


def _ui_state() -> dict:
    path = get_data_dir() / 'imprint_ui.json'
    try:
        registered = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise LookupError('The dashboard is not running: start it with `istaryo ui start`') from error
    if not processes.is_alive(registered.get('pid')) or not registered.get('port'):
        raise LookupError('The dashboard is not running: start it with `istaryo ui start`')
    return registered


def _dashboard_secret() -> str:
    """The person-acting secret, when this process was given it the way a
    container pins one (ADR 0320). Local launchers do not leave it here."""
    return os.environ.get(dashboard_auth.ENV, '').strip()


def _request(method: str, path: str, body: dict | None = None, *, person: bool = False) -> dict:
    state = _ui_state()
    url = f"http://127.0.0.1:{state['port']}{path}"
    data = None if body is None else json.dumps(body).encode('utf-8')
    headers = {'Accept': 'application/json'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    if person:
        secret = _dashboard_secret()
        if secret:
            headers[dashboard_auth.HEADER] = secret
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=START_TIMEOUT) as response:
            raw = response.read().decode('utf-8')
    except urllib.error.HTTPError as error:
        raw = error.read().decode('utf-8', errors='replace')
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        message = payload.get('error') or payload.get('detail') or raw or error.reason
        if error.code == 403:
            raise DashboardRefused(message) from error
        raise RuntimeError(message) from error
    except urllib.error.URLError as error:
        raise LookupError('The dashboard is not running: start it with `istaryo ui start`') from error
    return json.loads(raw) if raw else {}


def _project_for(folder: str) -> str:
    from . import config
    from .hosted import clients
    from .tasks.validation import folder_project

    workspace = config.get_active_workspace()
    want = os.path.normcase(os.path.normpath(folder))
    try:
        known = clients.projects(workspace)
    except Exception:  # noqa: BLE001 - naming still works from the folder
        known = []
    for item in known:
        path = item.get('path')
        if path and os.path.normcase(os.path.normpath(path)) == want:
            return item['project']
    name = folder_project(folder)
    if not name:
        raise ValueError(f'{folder} is not a project folder Istaryo can name')
    return name


def _first_message() -> str:
    stdin = sys.stdin
    isatty = bool(stdin is not None and getattr(stdin, 'isatty', lambda: False)())
    if stdin is not None and not isatty:
        text = stdin.read()
        if isinstance(text, bytes):
            text = text.decode('utf-8', errors='replace')
        if text.strip():
            return text
    if isatty:
        print('First message: ', end='', flush=True)
        text = stdin.readline()
        if text.strip():
            return text
    raise ValueError('Write a message first')


def _list(folder: str) -> int:
    sessions = remote_control.sessions(folder)
    _print_sessions(sessions, folder)
    return 0


def _set(folder: str, action: str, session_id: str | None) -> int:
    _refuse_dispatched(action)
    try:
        session = remote_control.set_for_person(folder, action, session_id)
    except remote_control.SelectionError as error:
        print(str(error), file=sys.stderr, flush=True)
        _print_sessions(error.sessions, folder)
        return 1
    print(_line(session), flush=True)
    return 0


def _start(client: str, folder: str) -> int:
    _refuse_dispatched('start')
    name = client.strip().lower()
    if name in LATER:
        raise ValueError('Remote control 08 adds Claude Code and Codex: Istaryo hosts cursor, grok and opencode today')
    if name not in HOSTED:
        raise ValueError(f'Istaryo hosts {", ".join(HOSTED)}: {client} is not one of them')
    project = _project_for(folder)
    if not _dashboard_secret():
        # A usual install: the terminal has no secret, so the person starts it (ADR 0512).
        _request('POST', '/api/agents/hosted/request', {'client': name, 'project': project, 'remote_control': True})
        print(f'New session is waiting on your dashboard: {name} in {folder}, with remote control on. '
              'Write the first message there and press Start.', flush=True)
        print('If no dashboard window is open, run `istaryo ui open`. The request waits ten minutes.', flush=True)
        return 0
    text = _first_message()
    try:
        started = _request('POST', '/api/agents/hosted',
                           {'project': project, 'text': text, 'client': name, 'remote_control': True},
                           person=True)
    except DashboardRefused as error:
        raise PermissionError(NOT_THE_DASHBOARD) from error
    session = started.get('session') or started
    sid = session.get('id') or ''
    label = session.get('label') or name
    print(f'Started {label} in {folder}' + (f' ({sid})' if sid else '') + ' with remote control on.', flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _utf8_output()
    try:
        if argv and argv[0] in ('-h', '--help'):
            print(__doc__.strip(), flush=True)
            return 0
        if not argv:
            return _list(_folder(None))
        command = argv[0]
        if command in ('on', 'off'):
            if len(argv) > 2:
                raise ValueError('Usage: istaryo rc on|off [session]')
            return _set(_folder(None), command, argv[1] if len(argv) == 2 else None)
        if command == 'start':
            if len(argv) < 2 or len(argv) > 3:
                raise ValueError('Usage: istaryo rc start <client> [folder]')
            return _start(argv[1], _folder(argv[2] if len(argv) == 3 else None))
        raise ValueError('Usage: istaryo rc | on|off [session] | start <client> [folder]')
    except (ValueError, LookupError, PermissionError, RuntimeError, OSError) as error:
        print(f'istaryo rc: {error}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    sys.exit(main())
