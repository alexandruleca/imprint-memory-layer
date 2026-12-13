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
(``render.view``) at its entry's address with ``?view``. With ``?pin`` the
entry page, a Version's own or its viewer page, also carries the pin tool
(``pin.js``, ADR 0417), which the dashboard asks for when it shows the
Version; no other response changes.

A Demo (ADR 0419) is shown through Imprint's player, its viewer page, which
replays the recording in a frame of its own that runs no script. That frame
must be of the player's own origin, so the player's page alone is sandboxed
with ``allow-same-origin``: it runs at this origin, and its policy still
keeps every load and fetch to its own Version's folder. Under that folder,
``.presented/<path>`` serves the files of the Version the Demo presents,
which the recording names.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, unquote

from .. import config
from ..http_security import local_host, loopback_address
from . import demos, files as F, render
from .state import version_of
from .store import ARTIFACT_ID, VERSION_ID, get_file, reading, state_of, uid_of

log = logging.getLogger(__name__)

TOKEN = secrets.token_urlsafe(18)
HOST = '127.0.0.1'
# The sandbox the policy puts every response in; the dashboard's frame has
# the same flags (ADR 0407): scripts run, links open outside the sandbox.
SANDBOX = 'allow-scripts allow-popups allow-popups-to-escape-sandbox'
# The Demo player's page (ADR 0419): Imprint's own, at this origin, so the
# replay's frame, which runs no script, is of its origin.
DEMO_SANDBOX = SANDBOX + ' allow-same-origin'

_state: dict = {'port': None, 'error': None, 'server': None, 'thread': None, 'ancestors': (), 'container': False}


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


def policy(own: str, ancestors: tuple[str, ...], sandbox: str = SANDBOX) -> str:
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
        f'sandbox {sandbox}',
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
    """The response to one request, as (status, body, headers). In the
    container image Docker's NAT hides the peer, as for the dashboard: the
    port published on the host's loopback is the boundary."""
    if not _state['container'] and (peer is None or not loopback_address(peer)):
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
        # Each part of the folder goes into the policy as it is: only the
        # forms this device draws (a paired device's ids are checked alike).
        if (config.validate_workspace_name(workspace) or not ARTIFACT_ID.fullmatch(artifact)
                or not VERSION_ID.fullmatch(version)):
            raise LookupError('No such Version')
        presented = rest.startswith(demos.PRESENTED)
        file_path = F.clean_path(rest[len(demos.PRESENTED):] if presented else rest)
        with reading(workspace) as conn:
            state = state_of(conn, uid_of(conn, artifact))
        found = version_of(state, version)
        if found['id'] != version or (presented and found['kind'] != demos.KIND):
            raise LookupError('Versions are addressed by their id')
    except (LookupError, ValueError):
        return _refusal(404, 'Not found')
    if found['pruned']:
        return _refusal(410, f'v{found["number"]} was pruned: only its line in the history is left')
    if presented:
        try:
            item, data = demos.presented_file(workspace, found, file_path)
        except LookupError:
            return _refusal(404, 'Not found')
    else:
        item = next((f for f in found['files'] if f['path'] == file_path), None)
        if item is None:
            return _refusal(404, 'Not found')
        try:
            data = get_file(workspace, item['sha256'])
        except LookupError:
            return _refusal(503, 'This file is still on its way from a paired device')
    own = f'http://{host}/{TOKEN}/{workspace}/{artifact}/{version}/'
    media = item.get('type') or ''
    if not F.MEDIA_TYPE.fullmatch(media):
        media = F.media_type(file_path)
    asked = parse_qs(query, keep_blank_values=True)
    sandbox = SANDBOX
    if 'view' in asked and file_path == found['entry'] and not presented:
        page = render.view(found['kind'], file_path, data, state['title'])
        if page is not None:
            data, media = page.encode('utf-8'), 'text/html'
            if found['kind'] == demos.KIND:
                sandbox = DEMO_SANDBOX
    if 'pin' in asked and file_path == found['entry'] and media == 'text/html':
        data = with_pin_tool(data, found['kind'])
    if media.startswith('text/') or media in ('application/javascript', 'application/json', 'image/svg+xml'):
        media += '; charset=utf-8'
    headers = [('Content-Type', media), ('Content-Security-Policy', policy(own, _state['ancestors'], sandbox)),
               ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
               ('Access-Control-Allow-Origin', '*'), ('Cross-Origin-Resource-Policy', 'cross-origin'),
               ('Cache-Control', 'private, max-age=86400')]
    return 200, data, headers


def pin_script() -> bytes:
    """The pin tool's source (``pin.js``), read once."""
    if _pin['script'] is None:
        from pathlib import Path
        _pin['script'] = (Path(__file__).with_name('pin.js')).read_bytes()
    return _pin['script']


_pin: dict = {'script': None}


def with_pin_tool(page: bytes, kind: str) -> bytes:
    """An entry page with the pin tool as an inline script before its last
    ``</body>`` (at its end when it has none), which the policy's
    ``'unsafe-inline'`` already lets run. The script is ASCII, so it reads
    alike in any charset a page declares; a page in UTF-16 is left as it is."""
    if page[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return page
    tag = (f'<script data-kind="{kind if kind in F.KINDS else "page"}">'.encode('ascii') + pin_script()
           + b'</script>')
    at = page.lower().rfind(b'</body')
    return page + tag if at == -1 else page[:at] + tag + page[at:]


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


# How often and how long a port in use is tried again: long enough for the
# connections of the server's last start to close (Linux holds them a minute,
# Windows up to four).
RETRY_EVERY = 2.0
RETRY_FOR = 240.0

_lock = threading.Lock()


def _bind(wanted: int) -> socket.socket:
    host = '0.0.0.0' if _state['container'] else HOST
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == 'nt':
            # Windows' SO_REUSEADDR would let another program take the port.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # Binds over the connections of the last start still closing,
            # never over a program that listens.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, wanted))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def _serve(sock: socket.socket) -> None:
    import asyncio
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='warning', proxy_headers=False,
                                           server_header=False, date_header=False))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])),
                              name='imprint-artifact-origin', daemon=True)
    _state.update(server=server, thread=thread, socket=sock, error=None)
    thread.start()


def _retry(wanted: int, stopping: threading.Event) -> None:
    deadline = time.monotonic() + RETRY_FOR
    while not stopping.wait(RETRY_EVERY):
        try:
            sock = _bind(wanted)
        except OSError:
            if time.monotonic() >= deadline:
                log.warning(_state['error'])
                return
            continue
        with _lock:
            if stopping.is_set():
                sock.close()
                return
            _state.pop('retrying', None)
            _serve(sock)
        log.info('The Artifact origin serves on port %s', wanted)
        return


def start(dashboard_port: int, dev_origins=(), *, container: bool = False) -> dict:
    """Serve the origin on ``artifacts.port`` in a thread of its own, on
    the container's interfaces when the dashboard does (``container``). A
    port in use is recorded as the reason and tried again for a few minutes,
    in case it is the last start's still closing; meanwhile the dashboard
    goes on without Artifacts' views."""
    with _lock:
        if _state['server'] is not None or _state.get('retrying') is not None:
            return status()
        wanted = port()
        _state.update(port=wanted, error=None, container=container,
                      ancestors=(f'http://127.0.0.1:{dashboard_port}', f'http://localhost:{dashboard_port}',
                                 *sorted(dev_origins)))
        try:
            sock = _bind(wanted)
        except OSError as error:
            _state['error'] = (f'Port {wanted} is in use, so Artifacts cannot be shown: {error.strerror or error}. '
                               f'Imprint tries it again for a few minutes; if another program holds it, set another '
                               f'with `imprint config set artifacts.port <port>`.')
            log.info(_state['error'])
            stopping = threading.Event()
            _state['retrying'] = stopping
            threading.Thread(target=_retry, args=(wanted, stopping), name='imprint-artifact-origin-port',
                             daemon=True).start()
            return status()
        _serve(sock)
        return status()


def stop(timeout: float = 5.0) -> None:
    with _lock:
        stopping = _state.pop('retrying', None)
        if stopping is not None:
            stopping.set()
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
