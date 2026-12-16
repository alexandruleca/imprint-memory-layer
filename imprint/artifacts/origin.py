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
Version. While the person presents the Version through a Public link (ADR
0418), the dashboard's frame opens it under a folder of its own inside the
Version's, ``<version>/.present-<key>/<path>``, which no file of a Version
can be named: every file is served there as at its own path, and every HTML
page also carries the pin tool, rrweb's recorder and the Presentation bridge
(``present.js``). Relative links keep the person's moves between the
Version's pages under that folder, so each page the person opens is
presented; the bridge tells the dashboard the key, which an outside site
opened in the frame does not know. Imprint's scripts go only into a page the
browser opens as a document or frame (``Sec-Fetch-Dest``), never into HTML a
page fetches as data. No other response changes, and the policy stays the
same.

A Demo (ADR 0419) is shown through Imprint's player, its viewer page, which
replays the recording in a frame of its own that runs no script. That frame
must be of the player's own origin, so the player's page alone is sandboxed
with ``allow-same-origin`` (``DEMO_SANDBOX``): it runs at this origin, and
its policy still keeps every load and fetch to its own Version's folder. The
presented Version's files are the Demo Version's own, under ``presented/``.

A deck (ADR 0457) is HTML shown as itself: the origin adds ``deck.js`` before
``</body>`` on a navigation to its entry, which shows one 16:9 slide at a
time. Its speaker notes are not among the Version's files, so this origin
never serves them: neither the deck's own scripts nor a Presentation's
recording can read them.

A canvas (ADR 0470) is drawn by the dashboard, which frames each screen's own
file from here. ``?view`` of its board is a still of its first page, for
thumbnails: Istaryo's own page without a script, at this origin as the Demo
player's is, so the screens it frames can name it in ``frame-ancestors``. The
screens themselves stay in the sandbox of every page, each at an opaque
origin of its own.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote

from .. import config
from ..http_security import local_host, loopback_address
from . import canvas, deck as D, demos, files as F, render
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
# The folder a presented Version's files are served under (ADR 0418): a dot
# and the dashboard's random key, so it is never a file's path (files.clean_path).
PRESENTED = re.compile(r'\.present-[A-Za-z0-9_-]{16,64}')
# The Sec-Fetch-Dest values of a navigation: only a page opened so gets
# Imprint's scripts. A client that sends none is taken as navigating.
NAVIGATIONS = frozenset({'document', 'iframe', 'frame'})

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


def policy(own: str, ancestors: tuple[str, ...], sandbox: str = SANDBOX, *, board: bool = False) -> str:
    """The content security policy of a Version's files under ``own``, its
    folder's address. A canvas's ``board`` runs no script and frames the
    Version's own screens."""
    cdns = ' '.join(F.CDNS)
    frames = ' '.join(ancestors) or "'none'"
    loads = ("style-src 'unsafe-inline'", f'frame-src {own}') if board else (
        f"script-src {own} 'unsafe-inline' 'unsafe-eval' {cdns}",
        f"style-src {own} 'unsafe-inline' {cdns}",
        f"font-src {own} data: {cdns}",
        f"img-src {own} data: blob: {cdns}",
        f"media-src {own} data: blob:",
        f"worker-src {own} blob:",
        f"connect-src {own}",
    )
    # One directive a line: cmd/relay_share_test.go reads the page's policy here for the share worker's.
    return '; '.join((
        "default-src 'none'",
        *loads,
        "form-action 'none'",
        "base-uri 'none'",
        f'frame-ancestors {frames}',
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


def respond(method: str, path: str, query: str, host: str, peer: str | None,
            dest: str | None = None) -> tuple[int, bytes, list]:
    """The response to one request, as (status, body, headers); ``dest`` is
    its Sec-Fetch-Dest. In the container image Docker's NAT hides the peer,
    as for the dashboard: the port published on the host's loopback is the
    boundary."""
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
    folder, _, inside = rest.partition('/')
    presented = PRESENTED.fullmatch(folder) is not None
    if presented:
        rest = inside
    try:
        # Each part of the folder goes into the policy as it is: only the
        # forms this device draws (a paired device's ids are checked alike).
        if (config.validate_workspace_name(workspace) or not ARTIFACT_ID.fullmatch(artifact)
                or not VERSION_ID.fullmatch(version)):
            raise LookupError('No such Version')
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
    try:
        data = get_file(workspace, item['sha256'])
    except LookupError:
        return _refusal(503, 'This file is still on its way from a paired device')
    own = f'http://{host}/{TOKEN}/{workspace}/{artifact}/{version}/'
    media = item.get('type') or ''
    if not F.MEDIA_TYPE.fullmatch(media):
        media = F.media_type(file_path)
    asked = parse_qs(query, keep_blank_values=True)
    sandbox, ancestors, board = SANDBOX, _state['ancestors'], False
    if found['kind'] == canvas.KIND and file_path != found['entry']:
        ancestors = (*ancestors, f'http://{host}')  # the board's still, below; no Artifact's own page has this origin
    if 'view' in asked and file_path == found['entry']:
        page = None
        if found['kind'] == canvas.KIND and not presented:
            try:
                page = render.board(canvas.parse(data, {f['path'] for f in found['files']}), state['title'])
                sandbox, board = DEMO_SANDBOX, True
            except ValueError:
                pass  # a board another device sent that this one cannot read: its source
        page = page or render.view(found['kind'], file_path, data, state['title'])
        if page is not None:
            data, media = page.encode('utf-8'), 'text/html'
            if found['kind'] == demos.KIND and not presented:
                sandbox = DEMO_SANDBOX
    entry = file_path == found['entry']
    opened = media == 'text/html' and (dest is None or dest in NAVIGATIONS)
    if opened and not entry and found['kind'] == canvas.KIND and 'prototype' in asked:
        if _pin['canvas'] is None:
            _pin['canvas'] = Path(__file__).with_name('canvas.js').read_bytes()
        data = _before_body(data, b'<script data-imprint-canvas>' + _pin['canvas'] + b'</script>')
    if opened and entry and found['kind'] == D.KIND:
        data = with_deck_script(data)  # before the pin tool, which draws the shown slide's pins
    if opened and presented:
        # Every page the person opens while presenting: Annotations take their spots from the pin tool.
        data = with_present_tool(with_pin_tool(data, found['kind'] if entry else 'page'))
    elif opened and not entry and found['kind'] == canvas.KIND and 'pin' in asked:
        data = with_pin_tool(data, 'page')
    elif opened and entry and 'pin' in asked and not board:
        data = with_pin_tool(data, found['kind'])
    if media.startswith('text/') or media in ('application/javascript', 'application/json', 'image/svg+xml'):
        media += '; charset=utf-8'
    headers = [('Content-Type', media), ('Content-Security-Policy', policy(own, ancestors, sandbox, board=board)),
               ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
               ('Access-Control-Allow-Origin', '*'), ('Cross-Origin-Resource-Policy', 'cross-origin'),
               ('Cache-Control', 'private, max-age=86400')]
    return 200, data, headers


def pin_script() -> bytes:
    """The pin tool's source (``pin.js``), read once."""
    if _pin['script'] is None:
        _pin['script'] = (Path(__file__).with_name('pin.js')).read_bytes()
    return _pin['script']


def deck_script() -> bytes:
    """The deck script's source (``deck.js``), read once."""
    if _pin['deck'] is None:
        _pin['deck'] = (Path(__file__).with_name('deck.js')).read_bytes()
    return _pin['deck']


_pin: dict = {'script': None, 'present': None, 'deck': None, 'canvas': None}

# rrweb's recorder, pinned (ADR 0418): @rrweb/record 2.4.0's
# dist/record.umd.min.cjs, unchanged, from the npm tarball whose integrity is
# sha512-YGBnyTvbqstR/3kiKpiHWGlq1qMVrXav2Fj6MUBfabhXpx7kJrCv0aAdbucHmcDjA4RY6gJglmbb0D9nnkNQJA==.
# Its licence is in THIRD_PARTY_LICENSES.md. Imprint serves it from its own
# files, never from a CDN.
RRWEB_VERSION = '2.4.0'
RRWEB_RECORDER = Path(__file__).with_name('vendor') / f'rrweb-record-{RRWEB_VERSION}.umd.min.cjs'
RRWEB_SHA256 = 'd82a39c5dbf52ae9467c5251157994167d1dd204250d3ff62b36c937abe5c92a'


def present_script() -> bytes:
    """The recorder and the Presentation bridge (``present.js``) as one
    script, read once: the recorder runs inside a function that hides the
    page's module loaders from its UMD wrapper and keeps it off the page's
    globals, and the bridge, after it in the same function, finds it as
    ``vendor.rrwebRecord``."""
    if _pin['present'] is None:
        recorder = RRWEB_RECORDER.read_bytes()
        if hashlib.sha256(recorder).hexdigest() != RRWEB_SHA256:
            raise RuntimeError(f'{RRWEB_RECORDER.name} is not the pinned rrweb {RRWEB_VERSION} recorder')
        _pin['present'] = (b'(function(){var vendor={};(function(define,module,exports){\n' + recorder
                           + b'\n}).call(vendor);\n' + Path(__file__).with_name('present.js').read_bytes()
                           + b'\n})();')
    return _pin['present']


def _before_body(page: bytes, tag: bytes) -> bytes:
    """``tag`` before the page's last ``</body>``, at its end when it has
    none. Imprint's scripts are ASCII, so they read alike in any charset a
    page declares; a page in UTF-16 is left as it is."""
    if page[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return page
    at = page.lower().rfind(b'</body')
    return page + tag if at == -1 else page[:at] + tag + page[at:]


def with_pin_tool(page: bytes, kind: str) -> bytes:
    """A page with the pin tool as an inline script, which the policy's
    ``'unsafe-inline'`` already lets run."""
    return _before_body(page, f'<script data-kind="{kind if kind in F.KINDS else "page"}">'.encode('ascii')
                        + pin_script() + b'</script>')


def with_deck_script(page: bytes) -> bytes:
    """A deck's entry with the deck script as an inline script (ADR 0457)."""
    return _before_body(page, b'<script data-imprint-deck>' + deck_script() + b'</script>')


def with_present_tool(page: bytes) -> bytes:
    """A presented page with rrweb's recorder and the Presentation bridge as
    one inline script, after the pin tool."""
    return _before_body(page, b'<script data-imprint-present>' + present_script() + b'</script>')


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
                                     headers.get('host', ''), client[0] if client else None,
                                     headers.get('sec-fetch-dest'))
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
                               f'Istaryo tries it again for a few minutes; if another program holds it, set another '
                               f'with `istaryo config set artifacts.port <port>`.')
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
