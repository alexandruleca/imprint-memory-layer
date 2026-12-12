"""The Artifact origin (ADR 0407): a second loopback listener of the
dashboard server that serves only Artifact files.

Every address is ``/<token>/<workspace>/<artifact>/<version>/<path>``. The
token is drawn once per server process, so only the dashboard, which reads it
from its own API, and the pages it frames know the addresses; a page of
another site cannot read an Artifact even though every response allows any
origin to read it (an Artifact runs at an opaque origin, so its own requests
for its files are cross-origin). Each response carries a content security
policy that lets the page load its own Version's files and the CDNs Imprint
allows, fetch only its own Version's files, submit no form and run in a
sandbox without ``allow-same-origin``. Responses set no cookie and send no
referrer, so the token never reaches a CDN.

A Version that is not a page is shown through a viewer page Imprint renders
(``render.view``) at its entry's address with ``?view``.
"""

from __future__ import annotations

import logging
import secrets
import socket
import threading
from urllib.parse import parse_qs, unquote

from .. import config
from ..http_security import local_host, loopback_address
from . import files as F, render
from .state import version_of
from .store import get_file, reading, state_of, uid_of

log = logging.getLogger(__name__)

TOKEN = secrets.token_urlsafe(18)
HOST = '127.0.0.1'
# The sandbox the policy puts every response in; the dashboard's frame has
# the same flags (ADR 0407): scripts run, links open outside the sandbox.
SANDBOX = 'allow-scripts allow-popups allow-popups-to-escape-sandbox'

_state: dict = {'port': None, 'error': None, 'server': None, 'thread': None, 'ancestors': ()}


def port() -> int:
    from ..config_schema import resolve
    value, _ = resolve('artifacts.port')
    return int(value)


def base_url() -> str | None:
    """``http://127.0.0.1:<port>/<token>/``, or None while the origin is not
    serving."""
    return f'http://{HOST}:{_state["port"]}/{TOKEN}/' if _state['server'] is not None else None


def status() -> dict:
    """Where the origin serves, or why it does not: shown on the dashboard
    and by ``imprint doctor``."""
    return {'port': _state['port'] or port(), 'url': base_url(), 'error': _state['error']}


def version_url(workspace: str, artifact: str, version: str, path: str, *, view: bool = False) -> str | None:
    base = base_url()
    if base is None:
        return None
    return f'{base}{workspace}/{artifact}/{version}/{path}' + ('?view' if view else '')


def policy(own: str, ancestors: tuple[str, ...]) -> str:
    """The content security policy of a Version's files under ``own``, its
    folder's address."""
    cdns = ' '.join(F.CDNS)
    frames = ' '.join(ancestors) or "'none'"
    return '; '.join((
        "default-src 'none'",
        f"script-src {own} 'unsafe-inline' 'unsafe-eval' {cdns}",
        f"style-src {own} 'unsafe-inline' {cdns}",
        f"font-src {own} data: {cdns}",
        f"img-src {own} data: blob: {cdns}",
        f"media-src {own} data: blob:",
        f"worker-src {own} blob:",
        f"connect-src {own}",
        "form-action 'none'",
        "base-uri 'none'",
        f"frame-ancestors {frames}",
        f'sandbox {SANDBOX}',
    ))


async def _send(send, status: int, body: bytes, headers: list[tuple[str, str]]) -> None:
    await send({'type': 'http.response.start', 'status': status,
                'headers': [(k.encode('latin-1'), v.encode('latin-1')) for k, v in headers]})
    await send({'type': 'http.response.body', 'body': body})


def _refusal(status: int, text: str) -> tuple[int, bytes, list[tuple[str, str]]]:
    return status, text.encode(), [('Content-Type', 'text/plain; charset=utf-8'),
                                   ('Content-Security-Policy', "default-src 'none'; sandbox"),
                                   ('X-Content-Type-Options', 'nosniff'), ('Cache-Control', 'no-store'),
                                   ('Referrer-Policy', 'no-referrer')]


def respond(method: str, path: str, query: str, host: str, peer: str | None) -> tuple[int, bytes, list]:
    """The response to one request, as (status, body, headers)."""
    if peer is None or not loopback_address(peer):
        return _refusal(403, 'Only loopback connections are allowed')
    if not local_host(host):
        return _refusal(403, 'The Artifact origin requires a loopback host')
    if method not in ('GET', 'HEAD'):
        return _refusal(405, 'Artifacts are read here, never changed')
    parts = path.lstrip('/').split('/', 4)
    if len(parts) < 5 or not secrets.compare_digest(parts[0], TOKEN):
        return _refusal(404, 'Not found')
    _, workspace, artifact, version, rest = (unquote(part) for part in parts)
    try:
        if config.validate_workspace_name(workspace):
            raise LookupError('No such workspace')
        file_path = F.clean_path(rest)
        with reading(workspace) as conn:
            state = state_of(conn, uid_of(conn, artifact))
        found = version_of(state, version)
        if found['id'] != version:
            raise LookupError('Versions are addressed by their id')
    except (LookupError, ValueError):
        return _refusal(404, 'Not found')
    if found['pruned']:
        return _refusal(410, f'v{found["number"]} was pruned: only its line in the history is left')
    item = next((f for f in found['files'] if f['path'] == file_path), None)
    if item is None:
        return _refusal(404, 'Not found')
    data = get_file(workspace, item['sha256'])
    own = f'http://{host}/{TOKEN}/{workspace}/{artifact}/{version}/'
    media = item.get('type') or F.media_type(file_path)
    if 'view' in parse_qs(query, keep_blank_values=True) and file_path == found['entry']:
        page = render.view(found['kind'], file_path, data, state['title'])
        if page is not None:
            data, media = page.encode('utf-8'), 'text/html'
    if media.startswith('text/') or media in ('application/javascript', 'application/json', 'image/svg+xml'):
        media += '; charset=utf-8'
    headers = [('Content-Type', media), ('Content-Security-Policy', policy(own, _state['ancestors'])),
               ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
               ('Access-Control-Allow-Origin', '*'), ('Cross-Origin-Resource-Policy', 'cross-origin'),
               ('Cache-Control', 'private, max-age=86400')]
    return 200, data, headers


async def app(scope, receive, send) -> None:
    """The origin's ASGI application: files only, no API, no cookies."""
    if scope['type'] == 'lifespan':
        while (await receive())['type'] != 'lifespan.shutdown':
            pass
        await send({'type': 'lifespan.shutdown.complete'})
        return
    if scope['type'] != 'http':
        return
    headers = {k.decode('latin-1').lower(): v.decode('latin-1') for k, v in scope.get('headers') or []}
    client = scope.get('client')
    status_code, body, out = respond(scope['method'], scope['path'], scope.get('query_string', b'').decode('latin-1'),
                                     headers.get('host', ''), client[0] if client else None)
    await _send(send, status_code, b'' if scope['method'] == 'HEAD' else body,
                out + [('Content-Length', str(len(body)))])


def start(dashboard_port: int, dev_origins=()) -> dict:
    """Serve the origin on ``artifacts.port`` in a thread of its own. A port
    another program holds is recorded as the reason, and the dashboard goes
    on without Artifacts' views."""
    import asyncio
    import uvicorn
    if _state['server'] is not None:
        return status()
    wanted = port()
    _state.update(port=wanted, error=None,
                  ancestors=(f'http://127.0.0.1:{dashboard_port}', f'http://localhost:{dashboard_port}',
                             *sorted(dev_origins)))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((HOST, wanted))
        sock.listen(128)
    except OSError as error:
        sock.close()
        _state['error'] = (f'Port {wanted} is taken by another program, so Artifacts cannot be shown: '
                           f'{error.strerror or error}. Set another with `imprint config set artifacts.port <port>`.')
        log.warning(_state['error'])
        return status()
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='warning', proxy_headers=False,
                                           server_header=False, date_header=False))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])),
                              name='imprint-artifact-origin', daemon=True)
    _state.update(server=server, thread=thread, socket=sock)
    thread.start()
    return status()


def stop(timeout: float = 5.0) -> None:
    server, thread = _state.get('server'), _state.get('thread')
    if server is None:
        return
    server.should_exit = True
    if thread is not None:
        thread.join(timeout)
    sock = _state.pop('socket', None)
    if sock is not None:
        sock.close()
    _state.update(server=None, thread=None)
