"""The dashboard's /api/artifacts: the library of the workspace's Artifacts,
each one's Versions and history, their files for comparing and downloading,
and the person's actions on them (ADRs 0406, 0407).

The API never serves an Artifact's HTML for a browser to run: Versions are
shown from the Artifact origin (``artifacts.origin``), and a file read here
comes as plain text or as a download, each in a sandbox. Every change here is
the person's, and needs the dashboard's secret (``dashboard_auth``)."""

from __future__ import annotations

import io
import json
import logging
import threading
import time
import zipfile
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from . import artifacts, config
from .artifacts import changes, comments as C, deck as D, demos, files as F, links as L, origin, search, thumbnails
from .artifacts.store import get_file
from .tasks import USER

router = APIRouter(prefix="/api/artifacts")
log = logging.getLogger(__name__)

# A file read here never runs, whatever it holds.
_INERT = {'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox",
          'Cache-Control': 'no-store'}


def _refused(error: Exception) -> JSONResponse:
    status = 404 if isinstance(error, LookupError) else 403 if isinstance(error, PermissionError) else \
        409 if isinstance(error, artifacts.Conflict) else 503 if isinstance(error, L.Unavailable) else 400
    return JSONResponse({"error": str(error)}, status_code=status)


def _workspace(workspace: str) -> str:
    name = workspace or config.get_active_workspace()
    error = config.validate_workspace_name(name)
    if error:
        raise ValueError(error)
    return name


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ValueError("A JSON object is required.")
    return body


def _device_names() -> dict[str, str]:
    """Device ids by the names the person knows them by: this device's and
    its paired devices'."""
    names: dict[str, str] = {}
    try:
        from . import device, sync_pairs
        here = device.current()
        names[here['id']] = here['name']
        for pair in sync_pairs.pairs(public=True):
            peer = pair.get('peer')
            if isinstance(peer, dict) and peer.get('id') and peer.get('name'):
                names.setdefault(peer['id'], peer['name'])
    except Exception:
        pass  # names are a courtesy; ids still tell devices apart
    return names


def _who(by: dict, names: dict[str, str]) -> dict:
    return {**by, 'device_name': names.get(by.get('device') or '', '')}


def _version(state: dict, version: dict, workspace: str, names: dict[str, str]) -> dict:
    twins = sum(1 for v in state['versions'] if v['number'] == version['number'])
    return {
        'id': version['id'], 'number': version['number'], 'note': version['note'], 'at': version['at'],
        'by': _who(version['by'], names), 'task': version['task'], 'kind': version['kind'],
        'entry': version['entry'], 'parent': version['parent'], 'restored_from': version['restored_from'],
        'kept': version['kept'], 'pruned': version['pruned'], 'thumbnail': bool(version['thumbnail']),
        'shared': sum(1 for link in L.live(state) if link['version'] == version['id']),
        'files': [{'path': f['path'], 'size': f['size'], 'type': f['type']} for f in D.every_file(version)],
        'size': sum(f['size'] for f in D.every_file(version)), 'concurrent': twins > 1,
        'presents': _presents(version, workspace),
        'link': artifacts.link(state, version, workspace),
        'view': None if version['pruned'] else origin.version_url(
            workspace, state['id'], version['id'], version['entry'],
            view=not D.shows_itself(version['kind'])),
    }


def _presents(version: dict, workspace: str) -> dict | None:
    """What a Demo's Version presents (ADR 0419): the Artifact's id, title
    and the Version, while that Artifact is on this device."""
    if version['kind'] != demos.KIND:
        return None
    found = demos.presented_of(workspace, version)
    if found is None:
        return None
    state, shown = found
    return {'artifact': state['id'], 'title': state['title'], 'version': shown['id'], 'number': shown['number'],
            'pruned': shown['pruned']}


def _card(state: dict, workspace: str, names: dict[str, str], demo_count: int) -> dict:
    """An Artifact as the library shows it, with what waits on it at a
    glance: its open Comments, its live Public links, the Demos on this
    device that replay one of its Versions and its latest Version's note.
    Each comes from the state already read, so listing reads no file."""
    latest = state['versions'][-1]
    return {
        'id': state['id'], 'title': state['title'], 'description': state['description'], 'kind': state['kind'],
        'project': state.get('project'), 'tags': state['tags'], 'pinned': state['pinned'],
        'created_at': state['created_at'], 'updated_at': state['updated_at'], 'number': state['number'],
        'latest': state['latest'], 'by': _who(latest['by'], names), 'created_by': _who(state['created_by'], names),
        'thumbnail': bool(latest['thumbnail']), 'link': artifacts.link(state, None, workspace),
        'latest_note': latest['note'], 'comments_open': len(C.open_ones(state)), 'links_live': len(L.live(state)),
        'demos': demo_count,
    }


def _demo_counts(states: list[dict]) -> dict[str, int]:
    """How many of the listed Demos replay a Version of each Artifact, by
    its uid: what ``demos.demos_of`` lists, counted from the states alone."""
    present = {state['uid'] for state in states if state.get('kind') == demos.KIND}
    return {state['uid']: sum(1 for ref in state.get('demos') or [] if ref['demo'] in present) for state in states}


def _links(state: dict, names: dict[str, str], shown: list[dict] | None = None) -> list[dict]:
    """An Artifact's Public links, newest first. ``shown`` are the same
    links with their addresses, given only on the person's POST (ADR 0412)."""
    numbers = {v['id']: v['number'] for v in state['versions']}
    now = time.time()
    urls = {link['link']: link.get('url') for link in shown or []}
    return [{'link': link['link'], 'version': link['version'], 'number': numbers.get(link['version']),
             'host': link.get('viewer_host', link['host']), 'expires_at': link['expires_at'], 'created_at': link['created_at'],
             'created_by': _who(link['created_by'], names), 'views': link['views'],
             'ended': link['ended'] and {**link['ended'], 'by': _who(link['ended']['by'], names)},
             'live': link['ended'] is None and link['expires_at'] > now,
             **({'url': urls.get(link['link'])} if shown is not None else {})}
            for link in reversed(state.get('links') or [])]


def _detail(state: dict, ws: str, names: dict[str, str]) -> dict:
    return {**_card(state, ws, names, len(demos.demos_of(state, ws))), 'workspace': ws,
            'versions': [_version(state, v, ws, names) for v in reversed(state['versions'])],
            'links': _links(state, names)}


def _authors(state: dict) -> list[dict]:
    return [state['created_by'], *(v['by'] for v in state['versions'])]


def _made_by(state: dict, *, client: str, agent: str, device: str) -> bool:
    authors = _authors(state)
    return ((not client or any((a.get('client') or a.get('kind')) == client for a in authors))
            and (not agent or any(a.get('name') == agent for a in authors))
            and (not device or any(a.get('device') == device for a in authors)))


def _options(states: list[dict], names: dict[str, str]) -> dict:
    authors = [a for s in states for a in _authors(s)]
    devices = sorted({a['device'] for a in authors if a.get('device')})
    return {
        'projects': sorted({s['project'] for s in states if s.get('project')}, key=str.lower),
        'kinds': sorted({s['kind'] for s in states if s.get('kind')}),
        'tags': sorted({t for s in states for t in s['tags']}),
        'clients': sorted({a.get('client') or a.get('kind') for a in authors if a.get('client') or a.get('kind')}),
        'agents': sorted({a['name'] for a in authors if a.get('name')}, key=str.lower),
        'devices': [{'id': d, 'name': names.get(d, '')} for d in devices],
    }


@router.get("")
def library(project: str = "", kind: str = "", client: str = "", agent: str = "", device: str = "", tag: str = "",
            pinned: bool | None = None, q: str = "", workspace: str = ""):
    """The library: Artifacts filtered, pinned first and then the newest,
    with the values every filter offers and where the origin serves."""
    try:
        ws = _workspace(workspace)
        every = artifacts.listing(workspace=ws)
        shown = artifacts.listing(project=project or None, kind=kind or None, tag=tag or None, pinned=pinned,
                                  workspace=ws)
    except (LookupError, ValueError) as error:
        return _refused(error)
    shown = [s for s in shown if _made_by(s, client=client, agent=agent, device=device)]
    shown, searched = _searched(shown, q.strip(), ws)
    names = _device_names()
    counts = _demo_counts(every)
    return {'workspace': ws, 'artifacts': [_card(s, ws, names, counts.get(s['uid'], 0)) for s in shown],
            'total': len(every),
            'search': searched, 'options': _options(every, names), 'origin': origin.status()}


def _searched(shown: list[dict], query: str, ws: str) -> tuple[list[dict], str]:
    """The filtered Artifacts that match ``query``, best first, and how they
    were found: by memory search (``ranked``), the Artifacts it ranks first
    and then those whose title, description, Project or tags hold the words;
    by those words alone (``text``) while search cannot run here, such as
    before the embedding model is on the device; ``''`` without a query."""
    if not query:
        return shown, ''
    worded = {s['id'] for s in artifacts.listing(text=query, workspace=ws)}
    texts = [s for s in shown if s['id'] in worded]
    try:
        ranked = [artifact for artifact, _ in search.rank(query, ws, limit=200)]
    except Exception as error:  # the words still find what they name
        log.info('The library searched Artifacts by their words only: %s', error)
        return texts, 'text'
    by_id = {s['id']: s for s in shown}
    found = [by_id[a] for a in ranked if a in by_id]
    seen = {s['id'] for s in found}
    return found + [s for s in texts if s['id'] not in seen], 'ranked'


@router.get("/origin")
def origin_status():
    """Where the Artifact origin serves, or why it does not."""
    return origin.status()


@router.get("/thumbnails")
def thumbnails_status():
    """What renders thumbnails on this device and how many Versions wait
    for one (ADR 0409)."""
    return thumbnails.RENDERER.status()


@router.post("/thumbnails/claim")
def claim_thumbnail():
    """The next Version for the desktop app to capture, held for it for a
    minute, and when to ask again: none while this server renders with a
    browser of its own (ADR 0409). The person's, like every write here."""
    return thumbnails.RENDERER.claim()


@router.post("/thumbnails/{lease}")
async def deliver_thumbnail(lease: str, request: Request):
    """The desktop app's capture of the Version it claimed, as a PNG body."""
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > thumbnails.MAX_CAPTURE_BYTES:
            return JSONResponse({"error": "A capture may hold at most 16 MB"}, status_code=413)
    try:
        return {"stored": await run_in_threadpool(thumbnails.RENDERER.deliver, lease, bytes(data))}
    except (LookupError, ValueError) as error:
        return _refused(error)


@router.post("/thumbnails/{lease}/failed")
async def thumbnail_failed(lease: str, request: Request):
    """The desktop app could not capture the Version it claimed."""
    try:
        body = await _body(request) if request.headers.get('content-length') not in (None, '0') else {}
        await run_in_threadpool(thumbnails.RENDERER.fail, lease, str(body.get('reason') or ''))
    except (LookupError, ValueError) as error:
        return _refused(error)
    return {"ok": True}


# ── Demos (ADR 0419): saved by the person alone, from the dashboard, with
# the batches it posted while presenting ──

@router.get("/demos/usage")
def demo_usage(bytes: int = 0, presented: int = 0):
    """How much of a Demo's limit ``bytes`` of recorded events use beside a
    presented Version of ``presented`` bytes, which the Demo carries: the
    presenter bar warns from ``warn_at`` and keeps no batch past ``limit``.
    Each event counts as its compact JSON line and the line's end in
    UTF-8."""
    try:
        return demos.usage(bytes, presented)
    except ValueError as error:
        return _refused(error)


@router.get("/{artifact}/demos")
def demos_of(artifact: str, workspace: str = ""):
    """The Demos that replay a Version of this Artifact, newest first, so
    the person can save a later Presentation into one of them."""
    try:
        ws = _workspace(workspace)
        return {'demos': demos.demos_of(artifacts.get(artifact, ws), ws)}
    except (LookupError, ValueError) as error:
        return _refused(error)


@router.post("/{artifact}/demos")
async def save_demo(artifact: str, request: Request, workspace: str = ""):
    """Save a Presentation of this Artifact as a Demo: ``batches`` as the
    dashboard posted them to ``present/frames`` (``{"key", "events"}``),
    with ``link`` (the Public link presented), and optionally ``version``
    (default: the first ``meta`` event's), ``title`` and ``demo`` (an
    existing Demo to add a Version to; a new Demo without it). Answers with
    the Demo and ``saved``: events kept, ``cut`` at the limit, ``dropped``
    as not in the contract's shape, ``redacted`` by kind, ``usage``, the
    presented files ``carried`` and the named ones ``left_out``."""
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > demos.MAX_REQUEST:
            return JSONResponse({"error": f"A Demo holds at most {demos.LIMIT:,} bytes of events"}, status_code=413)
    try:
        body = json.loads(bytes(data) or b'null')
        if not isinstance(body, dict):
            raise ValueError("A JSON object is required.")
        ws = _workspace(workspace or str(body.get('workspace') or ''))
        for key in ('link', 'version', 'title', 'demo'):
            if body.get(key) is not None and not isinstance(body[key], str):
                raise ValueError(f'{key} is text')
        saved = await run_in_threadpool(lambda: demos.save(
            artifact, body.get('batches'), link=body.get('link') or None, version=body.get('version') or None,
            title=body.get('title') or '', demo=body.get('demo') or None, actor=USER, workspace=ws))
    except (LookupError, ValueError, PermissionError, RuntimeError) as error:
        return _refused(error)  # a RuntimeError: the Privacy Filter could not run, so nothing was stored
    state = saved.pop('state')
    _follow_in_search(ws, state)
    return {**_detail(state, ws, _device_names()), 'saved': saved}


@router.get("/{artifact}")
def one(artifact: str, workspace: str = ""):
    """An Artifact with every Version, newest first, and its links."""
    try:
        ws = _workspace(workspace)
        state = artifacts.get(artifact, ws)
        if not state['versions']:
            raise LookupError(f'{state["id"]} has no Version on this device yet')
    except (LookupError, ValueError) as error:
        return _refused(error)
    return {**_detail(state, ws, _device_names()), 'origin': origin.status()}


def _version_files(artifact: str, version: str, workspace: str):
    ws = _workspace(workspace)
    state = artifacts.get(artifact, ws)
    found = artifacts.version_of(state, version)
    if found['pruned']:
        raise LookupError(f'v{found["number"]} of {state["id"]} was pruned: only its line in the history is left')
    return ws, state, found


@router.get("/{artifact}/versions/{version}/files/{path:path}")
def file(artifact: str, version: str, path: str, workspace: str = ""):
    """One file of a Version, to compare or save: text, SVG's included, as
    plain text, any other file as a download."""
    try:
        state, found, item, data = artifacts.read_file(artifact, version, F.clean_path(path), _workspace(workspace))
    except (LookupError, ValueError) as error:
        return _refused(error)
    if F.as_text(data) is not None and (item['type'] == 'image/svg+xml' or not item['type'].startswith('image/')):
        return Response(data, media_type='text/plain; charset=utf-8', headers=_INERT)
    name = PurePosixPath(item['path']).name
    return Response(data, media_type='application/octet-stream',
                    headers={**_INERT, 'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/{artifact}/versions/{version}/download")
def download(artifact: str, version: str, workspace: str = ""):
    """A Version to keep: its one file, or every file in a zip."""
    try:
        ws, state, found = _version_files(artifact, version, workspace)
        contents = [(f['path'], get_file(ws, f['sha256'])) for f in D.every_file(found)]
    except (LookupError, ValueError) as error:
        return _refused(error)
    if len(contents) == 1:
        name, data = PurePosixPath(contents[0][0]).name, contents[0][1]
    else:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path, data in contents:
                archive.writestr(path, data)
        name, data = f'{state["id"]}-v{found["number"]}.zip', buffer.getvalue()
    return Response(data, media_type='application/octet-stream',
                    headers={**_INERT, 'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/{artifact}/versions/{version}/thumbnail")
def thumbnail(artifact: str, version: str = "latest", workspace: str = ""):
    """A Version's thumbnail, a PNG (ADR 0409)."""
    try:
        ws = _workspace(workspace)
        found = artifacts.version_of(artifacts.get(artifact, ws), version)
        if not found['thumbnail']:
            raise LookupError(f'v{found["number"]} has no thumbnail yet')
        data = get_file(ws, found['thumbnail'])
    except (LookupError, ValueError) as error:
        return _refused(error)
    return Response(data, media_type='image/png', headers={**_INERT, 'Cache-Control': 'private, max-age=86400'})


async def _act(request: Request, change, workspace: str):
    try:
        body = await _body(request) if request.headers.get('content-length') not in (None, '0') else {}
        ws = _workspace(workspace or str(body.get('workspace') or ''))
        state = change(body, ws)
    except (LookupError, ValueError, PermissionError) as error:
        return _refused(error)
    _follow_in_search(ws, state)
    if state.get('deleted'):
        return {'deleted': state['id']}
    return _detail(state, ws, _device_names())


def _follow_in_search(ws: str, state: dict) -> None:
    """Memory search follows the person's change in the background: a
    deleted Artifact leaves it, any other change is indexed again (a title,
    description, Project or restored Version is part of what it holds).
    What cannot be done now, upkeep does (ADR 0406)."""
    if not state.get('deleted'):
        search.index_later(ws, state['id'])
        return

    def purge():
        try:
            search.purge(ws, state['id'])
        except Exception as error:
            log.warning('The deleted Artifact %s stays in search until upkeep removes it: %s', state['id'], error)
    threading.Thread(target=purge, name='artifact-purge', daemon=True).start()


@router.post("/{artifact}/delete")
async def delete(artifact: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.delete(artifact, actor=USER, workspace=ws), workspace)


@router.post("/{artifact}/versions/{version}/keep")
async def keep(artifact: str, version: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.keep(artifact, version, bool(body.get('kept', True)),
                                                               actor=USER, workspace=ws), workspace)


@router.post("/{artifact}/versions/{version}/restore")
async def restore(artifact: str, version: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.restore(artifact, version, actor=USER, workspace=ws),
                      workspace)


@router.post("/{artifact}/arrange")
async def arrange(artifact: str, request: Request, workspace: str = ""):
    try:
        body = await _body(request)
        ws = _workspace(workspace)
        state, skipped, saved = changes.arrange(artifact, base=body.get('base'), changes=body.get('changes'),
                                                actor=USER, workspace=ws)
    except (LookupError, ValueError, PermissionError) as error:
        return _refused(error)
    if saved:
        _follow_in_search(ws, state)
    return {'latest': state['latest'], 'number': state['number'], 'saved': saved, 'skipped': skipped}


@router.post("/{artifact}/rename")
async def rename(artifact: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.rename(artifact, str(body.get('title') or ''),
                                                                 actor=USER, workspace=ws), workspace)


@router.post("/{artifact}/describe")
async def describe(artifact: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.describe(artifact, str(body.get('description') or ''),
                                                                   actor=USER, workspace=ws), workspace)


@router.post("/{artifact}/tag")
async def tag(artifact: str, request: Request, workspace: str = ""):
    def change(body, ws):
        tags = body.get('tags')
        if not isinstance(tags, list):
            raise ValueError('tags must be a list')
        return artifacts.tag(artifact, tags, actor=USER, workspace=ws)
    return await _act(request, change, workspace)


@router.post("/{artifact}/pin")
async def pin(artifact: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.pin(artifact, bool(body.get('pinned', True)),
                                                              actor=USER, workspace=ws), workspace)


@router.post("/{artifact}/move")
async def move(artifact: str, request: Request, workspace: str = ""):
    return await _act(request, lambda body, ws: artifacts.move(artifact, body.get('project') or None,
                                                               actor=USER, workspace=ws), workspace)


# ── Comments (ADR 0417): read by anyone on this machine, as every read here;
# created, resolved, reopened and deleted by the person alone, every change a
# POST that the dashboard's secret guards (ADR 0320) ──

def _comment(comment: dict, names: dict[str, str]) -> dict:
    author = comment['author']
    return {
        'id': comment['id'], 'version': comment['version'], 'number': comment['number'], 'text': comment['text'],
        'author': {key: author[key] for key in ('kind', 'name', 'link') if key in author},
        'pin': comment['pin'], 'here': comment['here'], 'where': comment['where'], 'state': comment['state'],
        'at': comment['at'], 'by': _who(comment['by'], names),
        'resolved': comment['resolved'] and {**comment['resolved'], 'by': _who(comment['resolved']['by'], names)},
        'addressed': [{**item, 'by': _who(item['by'], names)} for item in comment['addressed']],
    }


def _comments(state: dict, ws: str, version: str | None) -> dict:
    """Every Comment of an Artifact with where it is on one Version (the
    latest by default): its own pin, its spot found again, or none."""
    shown = artifacts.version_of(state, version)
    placed = C.placed(state, shown, lambda v: C.surface_of(ws, v, state['title']))
    names = _device_names()
    return {'artifact': state['id'], 'version': shown['id'], 'number': shown['number'],
            'open': sum(1 for comment in placed if comment['state'] == 'open'),
            'comments': [_comment(comment, names) for comment in placed]}


@router.get("/{artifact}/comments")
def comments(artifact: str, version: str = "", workspace: str = ""):
    try:
        ws = _workspace(workspace)
        return _comments(artifacts.get(artifact, ws), ws, version or None)
    except (LookupError, ValueError) as error:
        return _refused(error)


async def _commented(request: Request, workspace: str, change):
    """Run the person's change to Comments in a worker thread (redaction may
    run a model) and answer with the Comments as the shown Version has them."""
    try:
        body = await _body(request) if request.headers.get('content-length') not in (None, '0') else {}
        ws = _workspace(workspace or str(body.get('workspace') or ''))
        shown = body.get('shown')
        if shown is not None and not isinstance(shown, str):
            raise ValueError('shown is a Version id')
        return await run_in_threadpool(lambda: change(body, ws, shown or None))
    except (LookupError, ValueError, PermissionError, RuntimeError) as error:
        return _refused(error)  # a RuntimeError: the Privacy Filter could not run, so nothing was stored


@router.post("/{artifact}/comments")
async def add_comment(artifact: str, request: Request, workspace: str = ""):
    """The person's Comment on ``version`` (the latest by default), pinned to
    ``pin`` or to the whole Artifact; ``shown`` is the Version the answer
    places the Comments on."""
    def change(body, ws, shown):
        text, pin, version = body.get('text'), body.get('pin'), body.get('version')
        if not isinstance(text, str):
            raise ValueError('text is the Comment\'s text')
        if version is not None and not isinstance(version, str):
            raise ValueError('version is a Version id')
        state, made = C.add(artifact, version or None, text, pin, actor=USER, workspace=ws)
        return {**_comments(state, ws, shown or made['version']), 'created': made['id']}
    return await _commented(request, workspace, change)


@router.post("/{artifact}/comments/{comment}/{action}")
async def comment_action(artifact: str, comment: str, action: str, request: Request, workspace: str = ""):
    """The person resolves, reopens or deletes a Comment."""
    acts = {'resolve': C.resolve, 'reopen': C.reopen, 'delete': C.delete}
    if action not in acts:
        return JSONResponse({"error": f"No action {action}: resolve, reopen or delete"}, status_code=404)

    def change(body, ws, shown):
        state = acts[action](artifact, comment, actor=USER, workspace=ws)
        return _comments(state, ws, shown)
    return await _commented(request, workspace, change)


# ── Public links (ADR 0412): the person's alone, every route a POST, so the
# dashboard's secret guards each one, and only these carry a link's address ──

@router.get("/links/share-host")
async def share_host(workspace: str = "", fresh: bool = False):
    """Whether this device can make Public links, and through which host."""
    try:
        host, why = await run_in_threadpool(L.share_host, _workspace(workspace), fresh=fresh)
    except ValueError as error:
        return _refused(error)
    mode = config.viewer_mode()
    return {'host': host, 'reason': why, 'default_hours': L.DEFAULT_HOURS, 'max_hours': L.MAX_HOURS,
            'viewer_mode': mode, 'viewer_host': config.viewer_host() if mode == 'external' else host}


async def _linked(request: Request, workspace: str, change):
    """Run a link change in a worker thread (asking the relay is a network
    call) and answer with the Artifact and every link's address."""
    try:
        body = await _body(request) if request.headers.get('content-length') not in (None, '0') else {}
        ws = _workspace(workspace or str(body.get('workspace') or ''))
        made = await run_in_threadpool(change, body, ws)
        state, shown = await run_in_threadpool(
            lambda: (artifacts.get(made['artifact'], ws), L.addresses(made['artifact'], actor=USER, workspace=ws)))
    except (LookupError, ValueError, PermissionError, L.Unavailable) as error:
        return _refused(error)
    names = _device_names()
    return {**_detail(state, ws, names), 'links': _links(state, names, shown), **made.get('answer', {})}


@router.post("/{artifact}/versions/{version}/share")
async def share(artifact: str, version: str, request: Request, workspace: str = ""):
    """Share one Version for ``hours`` (24 by default, 168 at most)."""
    def change(body, ws):
        created = L.create(artifact, version, body.get('hours', L.DEFAULT_HOURS), actor=USER, workspace=ws,
                           preview=body.get('preview'))
        return {'artifact': created['artifact'], 'answer': {'created': created}}
    return await _linked(request, workspace, change)


@router.post("/{artifact}/links")
async def link_addresses(artifact: str, request: Request, workspace: str = ""):
    """Every link of an Artifact with its address."""
    return await _linked(request, workspace, lambda body, ws: {'artifact': artifacts.get(artifact, ws)['id']})


@router.post("/{artifact}/links/{link}/revoke")
async def revoke(artifact: str, link: str, request: Request, workspace: str = ""):
    """Stop serving the link on this device now.

    Other devices stop when they receive the revocation through Artifact
    sync or the link expires.
    """
    def change(body, ws):
        return {'artifact': L.revoke(artifact, link, actor=USER, workspace=ws)['id']}
    return await _linked(request, workspace, change)
