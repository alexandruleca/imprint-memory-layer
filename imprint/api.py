"""FastAPI backend for Imprint dashboard.

Exposes data endpoints for the Next.js UI.
Adds endpoints for CLI command execution and config management.

Usage:
    python -m imprint.api [--port 8420]
    # Or via uvicorn:
    uvicorn imprint.api:app --host 127.0.0.1 --port 8420 --no-proxy-headers
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config
from . import vectorstore as vs
from . import imprint_graph as kg
from . import chat as chat_mod
from . import chat_replies, chat_store
from . import commands
from . import queue as job_queue
from . import updates
from . import dashboard_auth
from .http_security import (NoFraming, from_another_site, local_origin, local_host, loopback_address,
                            opens_a_page, own_origin)
from .workspace_policy import workspace_name
from .processes import is_alive

from .cli_viz import (
    build_overview,
    build_project_detail,
    build_node_page,
    build_stats,
    build_cross_project_similarity,
    build_timeline,
    build_kg_data,
    build_source_lineage,
    build_topic_overview,
    build_topic_detail,
    build_source_read,
    get_graph_scope,
    get_neighbors,
    get_memory,
    data_fingerprint,
    reset_cache,
    _get_overview,
    _get_project_detail,
    _get_project_list,
    _build_global_filter,
)

app = FastAPI(title="Istaryo API", version="1.0.0")
app.state.container_bind = False
# Exact loopback origins of a dashboard development server, from `--dev-origin` (ADR 0355).
app.state.dev_origins = frozenset()
app.state.server = None  # The DashboardServer serving this app, if any.
app.state.dashboard_secret = dashboard_auth.consume_launch_secret()


@app.exception_handler(vs.EmbeddingProfileError)
async def embedding_profile_conflict(_request: Request, error: vs.EmbeddingProfileError):
    return JSONResponse({
        "error": "embedding_profile_conflict",
        "detail": str(error),
        "collection": error.collection,
    }, status_code=409)


class DevelopmentCORS(CORSMiddleware):
    """Cross-origin access only for the origins `--dev-origin` names (ADR 0355).
    The dashboard's own pages are same-origin and need none."""

    def is_allowed_origin(self, origin: str) -> bool:
        return origin in app.state.dev_origins


app.add_middleware(
    DevelopmentCORS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


@app.middleware("http")
async def reject_remote_origin(request: Request, call_next):
    # Host and Origin are attacker-controlled HTTP headers, not proof that a
    # connection came from this machine. Container NAT is an explicit exception;
    # its host-side port publication must enforce the loopback boundary.
    if not app.state.container_bind and (
        request.client is None or not loopback_address(request.client.host)
    ):
        return JSONResponse({"detail": "Only loopback connections are allowed"}, status_code=403)
    # CORS alone only controls reading responses; it does not prevent a
    # malicious website from submitting requests to the local command API.
    if not local_host(request.headers.get("host", "")):
        return JSONResponse({"detail": "The dashboard requires a loopback host"}, status_code=403)
    if _refused_as_another_site(request):
        return JSONResponse({"detail": "Requests from other sites are not allowed"}, status_code=403)
    if request.url.path.startswith('/api/browser/'):
        from .browser_api import boundary
        return await boundary(request, call_next)
    if request.headers.get('x-imprint-extension-id') is not None:
        return JSONResponse({'detail': 'Browser clients must use the capture API'}, status_code=403)
    # A page may call the API only from the dashboard's own origin, or from a
    # development origin the launcher was given (ADR 0355).
    origin = request.headers.get("origin")
    if origin is not None and not (own_origin(origin, request.headers.get("host", ""))
                                   or origin in app.state.dev_origins):
        return JSONResponse({"detail": "Only the dashboard's own origin is allowed"}, status_code=403)
    return await call_next(request)


def _refused_as_another_site(request: Request) -> bool:
    """A request a browser marks as made by a page of another site reaches no
    route, with or without an Origin (ADR 0367). Three exceptions: the
    development server `--dev-origin` names (ADR 0355); the browser extension on
    the capture API, whose own boundary then checks its origin and pairing
    (ADR 0185); and a link from elsewhere that opens one of the dashboard's
    pages, never an /api/ address."""
    if not from_another_site(request.headers):
        return False
    origin = request.headers.get("origin")
    if origin is not None and origin in app.state.dev_origins:
        return False
    path = request.url.path
    if path.startswith('/api/browser/'):
        # Only an extension sends either: a browser gives a page neither an
        # extension's Origin nor this header without a preflight.
        from .browser_capture import ORIGIN_SCHEMES
        return not (request.headers.get('x-imprint-extension-id') is not None
                    or (origin or '').startswith(ORIGIN_SCHEMES))
    return not opens_a_page(request.method, path, request.headers)


@app.middleware("http")
async def require_dashboard_secret(request: Request, call_next):
    # Person-acting writes need the per-launch secret the dashboard UI holds
    # (ADR 0320). Read-only routes and every other write stay as they are.
    if dashboard_auth.person_action(request.method, request.url.path):
        if not dashboard_auth.authorized(request.headers, app.state.dashboard_secret):
            return JSONResponse(
                {"detail": "Only the person's dashboard may do this"},
                status_code=403,
            )
    return await call_next(request)


from .browser_api import router as browser_router
app.include_router(browser_router)
from .voice_api import router as voice_router, sessions as voice_sessions
app.include_router(voice_router)
from .connections_api import router as connections_router  # noqa: E402
app.include_router(connections_router)
from .schedule_api import router as schedule_router
app.include_router(schedule_router)
from .person_notes_api import router as notes_router
app.include_router(notes_router)
from .tasks_api import router as tasks_router
app.include_router(tasks_router)
from .artifacts_api import router as artifacts_router
app.include_router(artifacts_router)
from .presentations_api import router as presentations_router
app.include_router(presentations_router)
from .hosted_api import router as hosted_router
app.include_router(hosted_router)
from .remote_api import router as remote_router
app.include_router(remote_router)


@app.middleware("http")
async def invalidate_summaries_after_writes(request: Request, call_next):
    # A dashboard write (move, purge, organize, sync import, …) can change
    # counts without growing the WAL; the Home summary is rebuilt after it
    # instead of waiting for its maximum age (ADR 0152).
    response = await call_next(request)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
        from . import shared_reads
        shared_reads.changed()
        if response.status_code < 400:
            from . import dashboard_summary
            dashboard_summary.invalidate()
    return response


# Added last, so it wraps every other middleware: their refusals carry it too (ADR 0359).
app.add_middleware(NoFraming)


def _scheduled_prompt(entry: dict) -> dict:
    """A scheduled question (ADR 0158): a new chat in the active workspace
    whose reply runs like any other (ADR 0145); the alert links to it.
    A question read-only voice scheduled stays read-only when it runs."""
    question = entry["payload"]["question"]
    workspace = config.get_active_workspace()
    read_only = entry.get("created_by") == "voice"
    sid = chat_store.create_session(title=entry["title"][:80] or "Scheduled question")
    chat_replies.start(sid, lambda cancel: _chat_events(sid, [], question, workspace, None, cancel,
                                                        read_only=read_only),
                       prepare=lambda: chat_store.append_message(sid, role="user", content=question),
                       waiting=_WAITING)
    return {"chat": sid}


@app.on_event("startup")
async def _start_queue_dispatcher():
    from . import workspace_removal
    try:
        workspace_removal.finish()  # files of a deleted workspace that were open then
    except OSError as error:
        print(f"[imprint] could not finish removing a workspace: {error}", file=sys.stderr)
    job_queue.recover_on_startup()
    from . import embedding_migration
    if embedding_migration.supported():
        async def schedule_reindex():
            try:
                await asyncio.to_thread(embedding_migration.schedule)
            except Exception as error:
                print(f"[imprint] could not schedule embedding reindex: {error}", file=sys.stderr)
        asyncio.create_task(schedule_reindex())
    # The first start with the two dashboards chooses one for this installation (ADR 0182).
    from . import ui_mode
    try:
        ui_mode.settle()
    except OSError as error:
        print(f"[imprint] could not record the dashboard mode: {error}", file=sys.stderr)
    from . import dictation
    dictation.install_if_chosen()  # a download the last stop cut short (ADR 0472)
    # Held on app.state: the event loop keeps only weak references to tasks.
    app.state.queue_dispatcher = asyncio.create_task(job_queue.dispatcher_loop(_after_job))
    app.state.queue_reaper = asyncio.create_task(job_queue.reaper_loop())
    from .sync_pairs import run
    app.state.sync_worker = asyncio.create_task(run())
    # A live link with each paired device, for its agents on the Agents page (ADR 0251).
    from . import live_link
    app.state.live_links = asyncio.create_task(live_link.run())
    # This device answers for the person's Public links through its relay (ADR 0412).
    from .artifacts import share_provider
    app.state.share_provider = asyncio.create_task(share_provider.run())
    # Browsers paired as controllers reach this device's agents through its relay (ADR 0510).
    from . import remote_host
    app.state.remote_host = asyncio.create_task(remote_host.run())
    # Reminders, timers and scheduled jobs fire from this process (ADR 0158).
    from . import schedule
    schedule.start(run_prompt=_scheduled_prompt)
    # The person's Notes are made searchable, titled and placed from this process.
    from . import person_notes
    person_notes.start()
    # The Dispatcher starts agent sessions for Tasks where the person switched it on (ADR 0220).
    from .dispatch import loop as dispatch_loop
    try:
        dispatch_loop.start()
    except Exception as error:  # The dashboard serves everything else without its Dispatcher.
        print(f"[imprint] the Dispatcher could not start: {error}", file=sys.stderr, flush=True)
    # This device's OS and architecture on each Board it holds, where it changed, for Tasks that need one (ADR 0438).
    from . import tasks as board
    app.state.platform_pass = asyncio.create_task(asyncio.to_thread(board.announce_platform_everywhere))
    # Hosted sessions an earlier server left running end now (ADR 0278).
    from . import hosted
    app.state.hosted_sweep = asyncio.create_task(asyncio.to_thread(hosted.sweep))
    # Skills and personas: written into the clients, edits there taken back (ADR 0169).
    from . import registry_files
    app.state.registry_pass = asyncio.create_task(registry_files.loop())
    # New releases install by themselves when nothing would be interrupted (ADR 0175).
    app.state.update_pass = asyncio.create_task(updates.auto_loop())
    # Recordings whose audio states no length get it, so players can show it and seek (ADR 0184).
    from . import recordings
    app.state.recordings_pass = asyncio.create_task(asyncio.to_thread(recordings.index_all))


@app.on_event('shutdown')
async def _stop_sync_worker():
    from .voice_api import shutdown
    await shutdown()
    from . import person_notes, schedule
    schedule.stop()
    await asyncio.to_thread(person_notes.stop)
    from .dispatch import loop as dispatch_loop
    await asyncio.to_thread(dispatch_loop.stop)
    # Hosted sessions belong to this server: they end with it, their process groups included (ADR 0278).
    from . import hosted
    await asyncio.to_thread(hosted.stop_all)
    chat_replies.stop_all()
    for name in ('sync_worker', 'live_links', 'share_provider', 'registry_pass'):
        task = getattr(app.state, name, None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


# ── Filter helpers ─────────────────────────────────────────────

def _parse_filters(
    type: list[str] | None = Query(None),
    lang: list[str] | None = Query(None),
    domain: list[str] | None = Query(None),
    layer: list[str] | None = Query(None),
) -> dict | None:
    f = {}
    if type:
        f["type"] = type
    if lang:
        f["lang"] = lang
    if domain:
        f["domain"] = domain
    if layer:
        f["layer"] = layer
    return f if f else None


# ── Data endpoints ─────────────────────────────────────────────

@app.get("/api/overview")
def api_overview(
    type: list[str] | None = Query(None),
    lang: list[str] | None = Query(None),
    domain: list[str] | None = Query(None),
    layer: list[str] | None = Query(None),
):
    filters = _parse_filters(type, lang, domain, layer)
    return _get_overview(filters)


@app.get("/api/projects")
def api_projects():
    """Every project of the active workspace with its memory count and colour,
    largest first, and the workspace's total. Cheaper than /api/overview,
    which also counts each project's types, domains and languages."""
    return _get_project_list()


@app.get("/api/project/{name:path}")
def api_project(name: str):
    return _get_project_detail(unquote(name))


@app.get("/api/nodes")
def api_nodes(
    project: str = "",
    type: str = "",
    domain: str = "",
    lang: str = "",
    limit: int = 500,
    offset: str = "",
):
    return build_node_page(
        project=project, type_=type, domain=domain,
        lang=lang, limit=limit, offset_id=offset,
    )


@app.get("/api/search")
def api_search(
    q: str = "",
    project: str = "",
    type: str = "",
    domain: str = "",
    limit: int = Query(30, ge=1, le=50),
    mode: str = Query("hybrid", pattern="^(hybrid|semantic)$"),
    workspace: str = "",
):
    if len(q) > 4000:
        return JSONResponse({"detail": "Search query exceeds 4000 characters"}, status_code=422)
    if not q.strip():
        return {"nodes": [], "total": 0}
    from .cli_viz import search_nodes
    try:
        scope = workspace_name(workspace) if workspace else None
    except ValueError as error:
        return JSONResponse({"detail": str(error)}, status_code=400)
    from .embeddings import ModelNotDownloaded
    try:
        return search_nodes(q, project=project, type_=type, domain=domain, limit=limit, mode=mode, workspace=scope)
    except ModelNotDownloaded as error:  # semantic mode (ADR 0357); hybrid answers without the model (ADR 0356)
        return JSONResponse({"detail": str(error)}, status_code=503)


@app.get("/api/neighbors")
def api_neighbors(id: str = "", k: int = 10):
    if not id:
        return {"source": "", "neighbors": []}
    return get_neighbors(id, k)


@app.get("/api/stats")
def api_stats():
    return build_stats()


@app.get("/api/dashboard")
def api_dashboard(fresh: bool = False):
    """The Home page's summary of the active workspace, from its snapshot
    (ADR 0152): answered at once, marked ``stale`` while a newer one is
    built. ``fresh`` waits for an up-to-date one."""
    from . import dashboard_summary
    return dashboard_summary.get(wait=None if fresh else dashboard_summary.WAIT)


@app.get("/api/version")
def api_version():
    """Return the version of this installation's Istaryo CLI.

    Shells out to ``istaryo version`` and caches the answer for the process.
    A failed call reports ``"unknown"`` without caching it, so the next call
    tries again.
    """
    global _CACHED_VERSION
    if _CACHED_VERSION is None:
        try:
            out = subprocess.check_output(
                [job_queue.find_imprint_binary(), "version"],
                stderr=subprocess.STDOUT, timeout=5, text=True, encoding="utf-8", errors="replace",
            ).strip()
        except Exception:
            return {"version": "unknown"}
        # Output is "imprint <version>"; strip the prefix if present.
        _CACHED_VERSION = out.split(" ", 1)[1] if out.startswith("imprint ") else out
    return {"version": _CACHED_VERSION}


_CACHED_VERSION: str | None = None


@app.get("/api/update")
def api_update(refresh: bool = False):
    """Latest release, how this installation updates, update progress, and
    whether updates install by themselves (ADR 0175)."""
    try:
        report = updates.check(refresh)
    except Exception as error:
        return {**updates.status(), **updates.auto_status(), "error": str(error)}
    return {**report, **updates.status(), **updates.auto_status()}


@app.post("/api/update")
def api_update_start():
    """Start updating to the latest release (ADR 0023)."""
    try:
        report = updates.check()
    except Exception as error:
        return JSONResponse({"error": f"Could not check for updates: {error}"}, status_code=502)
    if report.get("unsupported"):
        return JSONResponse({"error": report["unsupported"]}, status_code=400)
    if not report.get("update_available"):
        return JSONResponse({"error": f"Already on {report.get('current')}"}, status_code=400)
    try:
        updates.start()
    except updates.UpdateConflict as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    return {"started": True, "target": report["latest"]}


@app.post("/api/restart")
def api_restart():
    """Restart this server so it serves the installed code (ADR 0050).

    It stops serving once in-flight requests finish and exits with
    ``RESTART_EXIT_CODE``; the desktop app or ``istaryo ui`` that started it
    starts it again.
    """
    server = app.state.server
    if server is None:
        return JSONResponse({"error": "This server was not started by Istaryo"}, status_code=409)
    server.restart()
    return {"restarting": True}


@app.get("/api/cross-project")
def api_cross_project():
    return build_cross_project_similarity()


@app.get("/api/memory/{mid:path}")
def api_memory(mid: str, workspace: str = ""):
    try:
        scope = workspace_name(workspace) if workspace else None
    except ValueError as error:
        return JSONResponse({"detail": str(error)}, status_code=400)
    data = get_memory(unquote(mid), workspace=scope)
    return JSONResponse(data, status_code=404) if data.get("error") else data


@app.get("/api/timeline")
def api_timeline(project: str = "", limit: int = 500):
    return build_timeline(project=project, limit=limit)


# ── Knowledge graph ────────────────────────────────────────────

@app.get("/api/kg")
def api_kg(subject: str = "", limit: int = 200):
    return build_kg_data(subject=subject, limit=limit)


@app.get("/api/kg/entity/{entity:path}")
def api_kg_entity(entity: str):
    return build_kg_data(subject=unquote(entity), limit=50)


# ── Sources ───────────────────────────────────────────────────

@app.get("/api/sources")
def api_sources(
    project: str = "",
    lang: str = "",
    layer: str = "",
    limit: int = 100,
):
    """List all indexed source files with chunk counts; conversations carry
    the first question as their title, and each source its snapshot's kind
    and time ("" and 0 without one)."""
    from . import source_snapshots
    sources = vs.list_sources(
        project=project, lang=lang, layer=layer, limit=limit,
    )
    titles = source_snapshots.conversation_titles()
    from .project_associations import accepted
    memberships = accepted()
    # One pass over the heads: the dashboard lists every source (ADR 0139).
    heads: dict[str, list[dict]] = {}
    for head in source_snapshots.list_heads():
        heads.setdefault(head['source'], []).append(head)
    def entry(source, count):
        owners = [head for head in heads.get(source, ()) if
                  not project or project == head['project'] or
                  project in memberships.get((head['origin'], source), [])]
        canonical = owners[0]['project'] if len(owners) == 1 else None
        return {'source': source, 'chunks': count, 'title': titles.get(source, ''),
                'project': canonical, 'linked': bool(project and canonical is not None and canonical != project),
                'kind': owners[0]['kind'] if owners else '',
                'updated': max((head['updated_at'] for head in owners), default=0)}
    return {
        "sources": [entry(s, c) for s, c in sources],
        "total": len(sources),
    }


@app.get("/api/sources/read")
def api_source_read(source: str, project: str | None = None, topic: str = "", workspace: str = ""):
    """A source's full redacted snapshot in readable blocks, marked where
    ``topic`` applies. A source in several projects needs ``project``."""
    try:
        scope = workspace_name(workspace) if workspace else None
        data = build_source_read(source, project, topic, workspace=scope)
    except ValueError as error:
        return JSONResponse({"error": str(error), "source": source}, status_code=409)
    return data if data["available"] else JSONResponse({
        **data, "error": "This source has no full snapshot. Learn the conversation again or refresh the file with --force to keep one.",
    }, status_code=404)


@app.get("/api/sources/summary/{source_key:path}")
def api_source_summary(source_key: str, project: str = ""):
    """Summary metadata for a single source file."""
    summary = vs.get_source_summary(unquote(source_key), project=project)
    if summary is None:
        return {"error": "source not found", "source": source_key}
    return summary


@app.get("/api/source/{source_key:path}")
def api_source(source_key: str):
    return build_source_lineage(unquote(source_key))


# ── Topics ─────────────────────────────────────────────────────

@app.get("/api/topics")
def api_topics(
    type: list[str] | None = Query(None),
    lang: list[str] | None = Query(None),
    domain: list[str] | None = Query(None),
    layer: list[str] | None = Query(None),
    q: str = Query("", max_length=200),
    sort: str = Query("count", pattern="^(count|name)$"),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    """One page of topics, searched by name and sorted (ADR 0150)."""
    filters = _parse_filters(type, lang, domain, layer)
    return build_topic_overview(filters, q=q, sort=sort, offset=offset, limit=limit)


@app.get("/api/topic/{name:path}")
def api_topic(name: str, project: str | None = None, offset: int = Query(0, ge=0),
              limit: int | None = Query(None, ge=1, le=200), q: str = Query("", max_length=200)):
    """A topic's memories by source; ``limit`` pages the sources (ADR 0150)."""
    return build_topic_detail(unquote(name), project, offset=offset, limit=limit, q=q)


@app.get("/api/graph")
def api_graph(scope: str = "root", depth: int = 1, lens: str = Query("", pattern="^(|topics)$")):
    # lens=topics: the root as topics alone, linked and grouped (ADR 0199).
    data = get_graph_scope(unquote(scope), max(1, min(int(depth or 1), 3)), lens)
    return {**data, "lens": lens} if lens else data


# ── Workspaces ─────────────────────────────────────────────────

@app.get('/api/device')
def api_device():
    from .device import current
    return {'device': current(), 'working_directory': os.getcwd(), 'workspace': config.get_active_workspace()}

@app.get("/api/workspaces")
def api_workspaces():
    return {
        "active": config.get_active_workspace(),
        "workspaces": config.get_known_workspaces(),
    }


@app.post("/api/workspace/switch")
async def api_workspace_switch(request: Request):
    body = await request.json()
    name = body.get("workspace", "")
    if not name:
        return JSONResponse({"error": "workspace name required"}, status_code=400)
    err = config.validate_workspace_name(name)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    config.switch_workspace(name)
    vs._client = None
    _reset_after_wipe()
    return {"ok": True, "active": config.get_active_workspace()}


@app.post("/api/workspace/create")
async def api_workspace_create(request: Request):
    body = await request.json()
    name = (body.get("name") or body.get("workspace") or "").strip()
    if not name:
        return JSONResponse({"error": "workspace name required"}, status_code=400)
    err = config.validate_workspace_name(name)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    created = config.register_workspace(name)
    return {
        "ok": True,
        "created": created,
        "active": config.get_active_workspace(),
        "workspaces": config.get_known_workspaces(),
    }


@app.get('/api/workspace/roots')
def api_workspace_roots(workspace: str = ''):
    from . import workspace_policy as policy
    try:
        ws = policy.workspace_name(workspace)
        return {'workspace': ws, 'roots': policy.roots(ws), 'exclusions': policy.exclusions(ws)}
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/workspace/roots')
async def api_workspace_root_change(request: Request):
    from . import workspace_policy as policy
    body = await request.json()
    try:
        ws = policy.workspace_name(body.get('workspace'))
        action = body.get('action', 'add')
        if action == 'add':
            if not isinstance(body.get('allow_overlap', False), bool):
                raise ValueError('allow_overlap must be a boolean confirmation')
            return policy.add_root(body.get('path'), ws, allow_overlap=body.get('allow_overlap', False))
        if action == 'remove':
            return policy.remove_root(body.get('path'), ws)
        if action == 'restore':
            kind = body.get('kind', 'path')
            if kind not in ('path', 'source'):
                raise ValueError('kind must be path or source')
            policy.restore(body.get('path'), kind, ws)
            return {'workspace': ws, 'roots': policy.roots(ws), 'exclusions': policy.exclusions(ws)}
        raise ValueError('action must be add, remove or restore')
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/workspace/requests/{request_id}/{decision}')
async def api_workspace_request_answer(request_id: str, decision: str, request: Request):
    """The person's answer to an agent's use_workspace request (ADR 0386),
    from Needs you: ``approve`` runs what ``istaryo workspace use`` runs for
    its folder (``allow_overlap`` confirms the sharing the list showed),
    ``decline`` forgets it. 404 once it is gone."""
    from . import workspace_policy as policy
    try:
        body = await request.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    try:
        if decision == 'approve':
            allow_overlap = body.get('allow_overlap', False)
            if not isinstance(allow_overlap, bool):
                raise ValueError('allow_overlap must be a boolean confirmation')
            return await asyncio.to_thread(policy.approve_request, request_id, allow_overlap=allow_overlap)
        if decision == 'decline':
            return await asyncio.to_thread(policy.decline_request, request_id)
        return JSONResponse({'error': 'decision must be approve or decline'}, status_code=404)
    except LookupError as error:
        return JSONResponse({'error': str(error)}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/sources/purge')
async def api_sources_purge(request: Request):
    from .purge import run_purge
    body = await request.json()
    try:
        if not isinstance(body.get('apply', False), bool) or not isinstance(body.get('recursive', False), bool):
            raise ValueError('apply and recursive must be booleans')
        if body.get('apply') and not body.get('workspace'):
            raise ValueError('Apply requires the explicit workspace returned by preview')
        result = await asyncio.to_thread(run_purge, body.get('target'), workspace=body.get('workspace'),
                                        kind=body.get('kind', 'path'), recursive=body.get('recursive', False),
                                        apply=body.get('apply', False))
        if result['applied']:
            _reset_after_wipe()
        return result
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/projects/move')
async def api_projects_move(request: Request):
    """Preview, or apply, moving a project's memories to another project (ADR 0036).

    ``sources`` lists the source keys to move; without it the whole project
    moves (a merge when the target exists). Apply needs the workspace the
    preview returned, like purge.
    """
    from .projects import run_move
    body = await request.json()
    try:
        if not isinstance(body.get('apply', False), bool):
            raise ValueError('apply must be a boolean')
        if body.get('apply') and not body.get('workspace'):
            raise ValueError('Apply requires the explicit workspace returned by preview')
        sources = body.get('sources')
        if sources is not None and not isinstance(sources, list):
            raise ValueError('sources must be a list of source keys, or left out to move the whole project')
        return await asyncio.to_thread(run_move, body.get('project'), body.get('target'), sources,
                                       workspace=body.get('workspace'), apply=body.get('apply', False))
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/migrate/preview')
async def api_migrate_preview(request: Request):
    """How many memories copying or moving projects, topics or sources to
    another workspace would take, and how many the target already holds.
    Changes nothing; the migrate command applies (ADR 0150)."""
    from .cli_migrate import preview
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A preview object is required')
        return await asyncio.to_thread(preview, body.get('from'), body.get('to'), body.get('mode'), body.get('values'))
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.get('/api/projects/associations')
def api_project_associations(source: str | None = None, project: str | None = None,
                             limit: int = Query(200, ge=1, le=1000)):
    from .project_associations import review
    return review(source=source, project=project, limit=limit)


@app.post('/api/projects/associations')
async def api_decide_project_association(request: Request):
    from .project_associations import decide
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A project-association object is required')
        if not body.get('workspace'):
            raise ValueError('An explicit workspace from the association review is required')
        if not isinstance(body.get('source'), str) or not isinstance(body.get('project'), str):
            raise ValueError('source and canonical project are required')
        result = await asyncio.to_thread(decide, body['source'], body['project'], body.get('target'),
                                         body.get('status'), body['workspace'])
        reset_cache()
        return result
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


# ── Recordings (ADR 0131) ──────────────────────────────────────

def _transcribe_recording(recording_id: str, workspace: str | None = None) -> dict:
    """Queue a recording's transcription (the queue's lock keeps it to one heavy job)."""
    return job_queue.submit('transcribe-recording', {'id': recording_id, **({'workspace': workspace} if workspace else {})})


@app.get('/api/recordings')
def api_recordings():
    from . import recordings
    return {'recordings': recordings.list_all(), 'default_project': recordings.DEFAULT_PROJECT}


@app.post('/api/recordings')
async def api_start_recording(request: Request):
    """Start a recording; its audio follows in pieces."""
    from . import recordings
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A recording object is required')
        if voice_sessions.dictating:
            return JSONResponse({'error': 'Stop dictation before starting a recording'}, status_code=409)
        voice_sessions.recording_starts += 1
        try:
            meta = await asyncio.to_thread(recordings.start, body.get('title', ''), body.get('project') or recordings.DEFAULT_PROJECT,
                                           bool(body.get('others', True)), body.get('consent') is True,
                                           workspace=body.get('workspace'))
            voice_sessions.recording_pieces[meta['id']] = time.monotonic()
            return meta
        finally:
            voice_sessions.recording_starts -= 1
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/recordings/{recording_id}/audio')
async def api_recording_audio(recording_id: str, request: Request):
    """The next piece of a recording's audio, as raw bytes."""
    from . import recordings
    data = await request.body()
    try:
        result = await asyncio.to_thread(recordings.append, recording_id, data)
        voice_sessions.recording_pieces[recording_id] = time.monotonic()
        return result
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=409)


@app.post('/api/recordings/{recording_id}/stop')
async def api_stop_recording(recording_id: str, request: Request):
    """Stop a recording and queue its transcription."""
    from . import recordings
    body = {}
    if request.headers.get('content-type', '').startswith('application/json'):
        body = await request.json()
    try:
        duration = body.get('duration') if isinstance(body, dict) else None
        meta = await asyncio.to_thread(recordings.stop, recording_id, duration if isinstance(duration, (int, float)) else None)
        voice_sessions.recording_pieces.pop(recording_id, None)
        if not meta['audio_bytes']:
            return {**meta, 'job': None}
        return {**meta, 'job': _transcribe_recording(recording_id, meta.get('workspace'))}
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/recordings/{recording_id}/transcribe')
def api_transcribe_recording(recording_id: str):
    from . import recordings
    try:
        meta = recordings.get(recording_id)
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    if meta['status'] == 'recording' or not meta['audio_bytes']:
        return JSONResponse({'error': 'Stop the recording first; it needs audio to transcribe'}, status_code=409)
    try:
        return {'job': _transcribe_recording(recording_id, meta.get('workspace'))}
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.get('/api/recordings/{recording_id}/transcript')
def api_recording_transcript(recording_id: str):
    """The transcript, and its speakers by key when they can be renamed (ADR 0180)."""
    from . import recordings
    try:
        path = recordings._folder(recording_id) / 'transcript.md'
        text = path.read_text(encoding='utf-8')
        meta = recordings.get(recording_id)
    except (KeyError, FileNotFoundError):
        return JSONResponse({'error': 'no transcript'}, status_code=404)
    renamable = (recordings._folder(recording_id) / 'segments.json').exists()
    return {'text': text, 'speakers': (meta.get('speakers') or {}) if renamable else {}}


@app.patch('/api/recordings/{recording_id}/speakers')
async def api_recording_speakers(recording_id: str, request: Request):
    """Rename a recording's speakers: ``{"speakers": {key: name}}``. The
    transcript and its memories are written again, not transcribed again."""
    from . import recordings
    body = await request.json()
    changes = body.get('speakers') if isinstance(body, dict) else None
    if not isinstance(changes, dict) or not changes:
        return JSONResponse({'error': 'speakers must map speaker keys to names'}, status_code=400)
    try:
        meta = await asyncio.to_thread(recordings.rename_speakers, recording_id, changes)
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)
    return {**meta, 'speakers': meta.get('speakers') or {}}


@app.get('/api/recordings/{recording_id}/audio')
def api_recording_file(recording_id: str, download: bool = False):
    """The recording's audio, to play or, with ``download``, to save as a
    file named after its title."""
    import re
    from fastapi.responses import FileResponse
    from . import recordings
    try:
        path = recordings._folder(recording_id) / 'audio.webm'
        title = recordings.get(recording_id)['title'] if download else ''
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    if not path.exists():
        return JSONResponse({'error': 'no audio'}, status_code=404)
    if not download:
        return FileResponse(path, media_type='audio/webm')
    # Characters Windows does not allow in a file name, such as the title's "09:58".
    name = ' '.join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title).split()).strip(' .') or 'recording'
    return FileResponse(path, media_type='audio/webm', filename=f'{name}.webm')


@app.delete('/api/recordings/{recording_id}/audio')
def api_recording_remove_audio(recording_id: str):
    from . import recordings
    try:
        return recordings.remove_audio(recording_id)
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=409)


@app.delete('/api/recordings/{recording_id}')
async def api_delete_recording(recording_id: str):
    from . import recordings
    try:
        await asyncio.to_thread(recordings.delete, recording_id)
        reset_cache()
        return {'deleted': True}
    except KeyError:
        return JSONResponse({'error': 'recording not found'}, status_code=404)


# ── Organize (ADR 0130) ────────────────────────────────────────

@app.get('/api/organize')
def api_organize(workspace: str | None = None):
    """Project profiles, placement proposals and the last organize run."""
    from . import organize
    return organize.review(workspace)


@app.post('/api/organize/decide')
async def api_organize_decide(request: Request):
    """Accept (move with a placement rule) or reject placement proposals."""
    from . import organize
    try:
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get('items'), list) or not isinstance(body.get('accept'), bool):
            raise ValueError('items (origin and source of each proposal) and accept are required')
        if not body.get('workspace'):
            raise ValueError('The workspace the review returned is required')
        result = await asyncio.to_thread(organize.decide, body['workspace'], body['items'], body['accept'])
        reset_cache()
        return result
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/organize/undo')
async def api_organize_undo(request: Request):
    """Move sources Organize moved by itself back, and keep them there (ADR 0133)."""
    from . import organize
    try:
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get('items'), list) or not body.get('workspace'):
            raise ValueError('The workspace and items (origin and source of each move) are required')
        result = await asyncio.to_thread(organize.undo, body['workspace'], body['items'])
        reset_cache()
        return result
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/organize/reopen')
async def api_organize_reopen(request: Request):
    """Return moved or kept proposals to review; a move is taken back first (ADR 0136)."""
    from . import organize
    try:
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get('items'), list) or not body.get('workspace'):
            raise ValueError('The workspace and items (origin and source of each proposal) are required')
        result = await asyncio.to_thread(organize.reopen, body['workspace'], body['items'])
        reset_cache()
        return result
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


# ── Core memories (ADR 0129, ADR 0143) ─────────────────────────

@app.get('/api/core')
def api_core_memories():
    """Every core memory, guidelines and records, and how many of a
    session's estimated tokens the guidelines for every project take."""
    from . import core_memories
    return {'memories': core_memories.list_all(), 'budget': core_memories.SESSION_BUDGET,
            'used': core_memories.used_budget(), 'kinds': list(core_memories.KINDS),
            'max_text': core_memories.MAX_TEXT}


@app.post('/api/core')
async def api_add_core_memory(request: Request):
    """A guideline the user wrote, active at once; ``covers`` names the
    recorded core memories it was made from."""
    from . import core_memories
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A core memory object is required')
        covers = body.get('covers') or []
        if not isinstance(covers, list):
            raise ValueError('covers is a list of recorded core memory ids')
        return await asyncio.to_thread(core_memories.add, body.get('text'), body.get('kind', 'preference'),
                                       body.get('scope', core_memories.EVERYWHERE), covers)
    except (ValueError, RuntimeError) as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.patch('/api/core/{memory_id}')
async def api_change_core_memory(memory_id: str, request: Request):
    """Edit, approve (state ``active``), retire or restore a core memory, or
    return a proposal to ``proposed`` (an undo, ADR 0136). ``updated_at``,
    the version the change was decided on, makes it apply to that version
    only: 409 with the version held once it has changed (ADR 0382)."""
    from . import core_memories
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A change object is required')
        changes = {key: body[key] for key in ('text', 'kind', 'scope', 'state') if key in body}
        version = body.get('updated_at')
        if version is not None and (type(version) not in (int, float) or version != version):
            raise ValueError('updated_at is the version the change was decided on, a number')
        return await asyncio.to_thread(core_memories.update, memory_id, **changes, version=version)
    except core_memories.Changed as changed:
        return JSONResponse({'error': str(changed), 'code': 'changed', 'memory': changed.current}, status_code=409)
    except KeyError:
        return JSONResponse({'error': 'core memory not found'}, status_code=404)
    except (ValueError, RuntimeError) as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/core/{memory_id}/resolve')
async def api_resolve_core_conflict(memory_id: str, request: Request):
    """Settle a newer recorded core memory's conflicts with older ones:
    ``{keep: newer | older | both}``, or ``open`` to undo (ADR 0143).
    Returns ``{changed: [...]}``, every core memory it changed."""
    from . import core_memories
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A resolution object is required')
        return {'changed': await asyncio.to_thread(core_memories.resolve, memory_id, body.get('keep'))}
    except KeyError:
        return JSONResponse({'error': 'core memory not found'}, status_code=404)
    except (ValueError, RuntimeError) as error:
        return JSONResponse({'error': str(error)}, status_code=400)


# ── Skills and personas (ADRs 0168, 0169), built-in skills (ADR 0213) ──

def _registry_limits() -> dict:
    from . import registry
    return {'kinds': list(registry.KINDS), 'main': registry.MAIN, 'max_name': registry.MAX_NAME,
            'max_description': registry.MAX_DESCRIPTION, 'max_file': registry.MAX_FILE,
            'max_total': registry.MAX_TOTAL}


def _registry_applied() -> dict:
    """Write every change into the clients' folders; a failure is reported
    with the change, which is kept either way."""
    from . import registry_files
    try:
        return registry_files.apply()
    except Exception as error:  # noqa: BLE001 - the change is stored; the page shows why it did not reach the clients
        return {'error': f'Saved, but not written to the clients: {error}'}


@app.get('/api/skills')
def api_skills():
    """Every skill and persona without their files, the clients' folders
    and what the last write into them reported."""
    from . import registry, registry_files
    return {'items': registry.list_all(), 'report': registry_files.last_report(), **_registry_limits()}


@app.post('/api/skills/apply')
async def api_apply_skills():
    """Write the registry into the clients' folders now, taking back edits
    made there, and list what the clients' folders hold that Istaryo does
    not keep (``found``)."""
    from . import registry, registry_files

    def run():
        report = _registry_applied()
        try:
            found = registry_files.found()
        except Exception as error:  # noqa: BLE001 - shown on the page
            found, report = [], {**report, 'error': report.get('error') or f'Could not list the clients: {error}'}
        return {'items': registry.list_all(), 'report': report, 'found': found}

    return await asyncio.to_thread(run)


@app.get('/api/skills/{item_id}')
def api_skill(item_id: str):
    """One item with its files and this device's history of it; a fork
    also with its ``difference`` from the release's built-in, as a unified
    diff (empty for anything else)."""
    from . import registry
    item = registry.get(item_id)
    if item is None:
        return JSONResponse({'error': 'skill or persona not found'}, status_code=404)
    return {**item, 'history': [{k: v for k, v in version.items() if k != 'files'} | {'paths': list(version['files'])}
                                for version in registry.history(item_id)],
            'difference': registry.difference(item_id) if item['fork_of'] else ''}


@app.post('/api/skills/{item_id}/fork')
async def api_fork_skill(item_id: str):
    """Fork a built-in skill: the user's own copy, which replaces it in
    every client and on every paired device."""
    from . import registry
    item = registry.get(item_id)
    if item is None or item['origin'] != registry.BUILTIN:
        return JSONResponse({'error': 'built-in skill not found'}, status_code=404)
    try:
        fork = await asyncio.to_thread(registry.fork, item['name'], item['kind'])
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)
    return {**fork, 'report': await asyncio.to_thread(_registry_applied)}


@app.post('/api/skills/{item_id}/reset')
async def api_reset_skill(item_id: str):
    """Reset to built-in: remove the fork, here and on every paired device,
    so the built-in returns. ``item_id`` is the fork's or the built-in's."""
    from . import registry
    item = registry.get(item_id)
    if item is None or not (item['origin'] == registry.BUILTIN or item['fork_of']):
        return JSONResponse({'error': 'built-in skill or fork not found'}, status_code=404)
    try:
        builtin = await asyncio.to_thread(registry.reset, item['name'], item['kind'])
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)
    return {**builtin, 'report': await asyncio.to_thread(_registry_applied)}


@app.post('/api/skills')
async def api_add_skill(request: Request):
    """A new skill or persona: ``{kind, files}``, or ``{kind, name,
    description, instructions}`` from the dashboard's form."""
    from . import registry
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A skill or persona object is required')
        kind = body.get('kind')
        if kind not in registry.KINDS:
            raise ValueError(f'kind must be one of {", ".join(registry.KINDS)}')
        files = body.get('files')
        if files is None:
            files = registry.compose(kind, body.get('name', ''), body.get('description', ''), body.get('instructions', ''))
        item = await asyncio.to_thread(registry.create, kind, files)
        return {**item, 'report': await asyncio.to_thread(_registry_applied)}
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.patch('/api/skills/{item_id}')
async def api_change_skill(item_id: str, request: Request):
    """Edit an item's files (``files``), or enable, disable or remove it
    (``state``: active, disabled, retired); ``restore`` names a version from
    this device's history to make current."""
    from . import registry
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('A change object is required')
        if body.get('restore'):
            item = await asyncio.to_thread(registry.restore, item_id, str(body['restore']))
        else:
            item = await asyncio.to_thread(registry.update, item_id, files=body.get('files'), state=body.get('state'))
        return {**item, 'report': await asyncio.to_thread(_registry_applied)}
    except KeyError:
        return JSONResponse({'error': 'skill, persona or version not found'}, status_code=404)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


@app.post('/api/skills/adopt')
async def api_adopt_skill(request: Request):
    """Keep a skill or persona found in a client's folder: ``{path, kind}``
    as ``POST /api/skills/apply`` listed it."""
    from . import registry_files
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('An adopt object is required')
        return await asyncio.to_thread(registry_files.adopt, str(body.get('path') or ''), str(body.get('kind') or ''))
    except KeyError:
        return JSONResponse({'error': 'Not found in a connected client: refresh the page'}, status_code=404)
    except (ValueError, RuntimeError, OSError) as error:
        return JSONResponse({'error': str(error)}, status_code=400)


# ── Chat ───────────────────────────────────────────────────────

@app.get("/api/chat/status")
def api_chat_status():
    return chat_mod.status()


@app.get("/api/chat/sessions")
def api_chat_sessions():
    return {"sessions": [{**session, "replying": chat_replies.current(session["id"]) is not None}
                         for session in chat_store.list_sessions()]}


@app.post("/api/chat/sessions")
def api_chat_create_session():
    sid = chat_store.create_session()
    sess = chat_store.get_session(sid)
    return sess or {"id": sid}


@app.get("/api/chat/sessions/{sid}")
def api_chat_get_session(sid: str):
    sess = chat_store.get_session(unquote(sid))
    if not sess:
        return JSONResponse({"error": "not found"}, status_code=404)
    sess["messages"] = chat_store.get_messages(unquote(sid))
    sess["summary"] = chat_store.get_summary(unquote(sid))
    # A reply still being written is watched from /reply (ADR 0145), with
    # the question it waits on, if any (ADR 0159).
    reply = chat_replies.current(unquote(sid))
    sess["replying"] = reply is not None
    question = reply.pending() if reply is not None else None
    sess["question"] = question.event if question is not None else None
    return sess


@app.get("/api/chat/sessions/{sid}/reply")
async def api_chat_reply(sid: str):
    """The reply being written in this chat, from its first event: a page that
    comes back sees everything so far, then the rest as it comes (ADR 0145)."""
    reply = chat_replies.current(unquote(sid))
    if reply is None:
        return JSONResponse({"error": "no reply is being written"}, status_code=404)
    return StreamingResponse(_watch(reply), media_type="text/event-stream")


@app.post("/api/chat/sessions/{sid}/stop")
def api_chat_stop(sid: str):
    """The user's stop: the only thing that cancels a reply (ADR 0145)."""
    return {"ok": chat_replies.stop(unquote(sid))}


@app.post("/api/chat/sessions/{sid}/answer")
async def api_chat_answer(sid: str, request: Request):
    """The user's answer to the question the reply in this chat waits on:
    ``{id, answer}`` (ADR 0159). Any window may answer, not only the one
    that saw the question."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "id and answer required"}, status_code=400)
    try:
        chat_replies.answer(unquote(sid), body.get("id"), body.get("answer"))
    except chat_replies.Rejected as error:
        return JSONResponse({"error": str(error)}, status_code=error.status)
    return {"ok": True}


@app.post("/api/chat/sessions/{sid}/rename")
async def api_chat_rename(sid: str, request: Request):
    body = await request.json()
    title = (body.get("title") or "").strip() or "New chat"
    ok = chat_store.rename_session(unquote(sid), title)
    return {"ok": ok}


@app.delete("/api/chat/sessions/{sid}")
def api_chat_delete(sid: str):
    ok = chat_store.delete_session(unquote(sid))
    return {"ok": ok}


@app.post("/api/chat")
async def api_chat(request: Request):
    body = await request.json()
    sid = body.get("session_id", "")
    user_msg = body.get("message", "")
    if not sid or not user_msg.strip():
        return JSONResponse({"error": "session_id and message required"}, status_code=400)

    sess = chat_store.get_session(sid)
    if not sess:
        return JSONResponse({"error": "session not found"}, status_code=404)

    if chat_replies.current(sid) is not None:
        return JSONResponse({"error": "A reply is still being written in this chat. Stop it or wait for it."}, status_code=409)
    prior = chat_store.get_messages(sid)
    summary = chat_store.get_summary(sid)
    workspace = config.get_active_workspace()
    try:
        # The reply runs on its own thread: the request only watches it, so a
        # closed tab or another chat never stops it (ADR 0145).
        # The reply can ask the user and wait for the answer (ADR 0159); it is
        # registered under its chat until it ends, so the lookup finds it.
        reply = chat_replies.start(sid, lambda cancel: _chat_events(sid, prior, user_msg, workspace, summary, cancel,
                                                                    ask=lambda event: chat_replies.current(sid).ask(event)),
                                   prepare=lambda: chat_store.append_message(sid, role="user", content=user_msg),
                                   waiting=_WAITING)
    except chat_replies.Busy:
        return JSONResponse({"error": "A reply is still being written in this chat. Stop it or wait for it."}, status_code=409)
    return StreamingResponse(_watch(reply), media_type="text/event-stream")


_WAITING = f"data: {json.dumps({'type': 'analysis', 'text': 'Waiting for the reply in another chat to finish…'})}\n\n"


async def _watch(reply: chat_replies.Reply):
    """Every event of a reply from the first, as SSE, until it ends. Leaving
    stops only the watching; a keep-alive lets a closed connection notice."""
    seen = 0
    while True:
        batch, finished = await asyncio.to_thread(reply.wait, seen, 1.0)
        seen += len(batch)
        for event in batch:
            yield event
        if finished and seen >= len(reply.events):
            return
        if not batch:
            yield ": keep-alive\n\n"


def _chat_events(sid: str, prior: list[dict], user_msg: str, workspace: str, summary: dict | None = None,
                 cancel: threading.Event | None = None, ask=None, read_only: bool = False):
    """Stream one reply as SSE and record it in the session, with the
    running summary it updates (ADR 0141). A question the reply asks and its
    answer are recorded as its ask_user tool exchange (ADR 0159)."""
    pending_tool = None
    # The reply as streamed so far. When the user stops the reply (or this
    # generator is closed), what was already shown stays in the conversation.
    partial, answered, note = [], False, None
    options = {"cancel_event": cancel} if cancel is not None else {}
    if ask is not None:
        options["ask"] = ask
    if read_only:
        # Written in a chat, not spoken, but with voice's tools.
        options.update(read_only=True, spoken=False)
    try:
        for ev in chat_mod.stream_reply(prior, user_msg, workspace=workspace, summary=summary, **options):
            etype = ev.get("type")
            if etype == "summary":
                chat_store.set_summary(sid, ev.get("text", ""), ev.get("covers", 0), ev.get("retry_after", 0))
            elif etype == "fallback":
                note = ev.get("text")
            elif etype == "token":
                partial.append(ev.get("text", ""))
            elif etype == "tool_call":
                partial.append("\n")
                pending_tool = ev
            elif etype == "tool_result" and pending_tool:
                chat_store.append_message(
                    sid, role="tool", content=ev.get("result", ""),
                    tool_name=pending_tool.get("name"),
                    tool_args=pending_tool.get("args"),
                )
                pending_tool = None
            elif etype == "assistant_message":
                answered = True
                chat_store.append_message(
                    sid, role="assistant", content=ev.get("text", ""), **({"note": note} if note else {}),
                )
            yield f"data: {json.dumps(ev)}\n\n"
    except Exception as e:
        yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"
    finally:
        text = "".join(partial).strip()
        if not answered and text:
            chat_store.append_message(sid, role="assistant", content=text, **({"note": note} if note else {}))


# ── SSE live updates ───────────────────────────────────────────

_shutdown_event = threading.Event()


@app.get("/api/stream")
async def api_stream():
    """An ``update`` event whenever the active workspace's data changes.

    Pages refetch on it; their reads are fresh either way (cli_viz checks
    the data fingerprint on every cached read). The heartbeat lets a closed
    connection end its stream instead of waiting for the next change.
    """
    async def event_stream():
        seen, version = await asyncio.to_thread(data_fingerprint), 0
        while not _shutdown_event.is_set():
            await asyncio.sleep(2)
            current = await asyncio.to_thread(data_fingerprint)
            if current != seen:
                seen, version = current, version + 1
                yield f"event: update\ndata: {json.dumps({'version': version})}\n\n"
            else:
                yield ": heartbeat\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ── UI heartbeat / auto-shutdown ──────────────────────────────

_last_ui_ping: float = 0.0
_auto_shutdown = False
_SHUTDOWN_GRACE = 15  # seconds without ping before shutdown


@app.get("/api/ping")
async def api_ping():
    """Whether the service answers. Run on the event loop, not in the thread
    pool: a pool full of slow requests is a busy service, not a stopped one."""
    global _last_ui_ping
    _last_ui_ping = time.time()
    return {"ok": True}


def _auto_shutdown_watcher():
    """Background thread: shuts down server when UI disconnects."""
    while not _shutdown_event.is_set():
        _shutdown_event.wait(5)
        from . import hosted
        from .dispatch import loop as dispatch_loop
        # A Dispatched session this server watches keeps it up until the session ends (ADR 0220), as a hosted one does (ADR 0278).
        if (_last_ui_ping and time.time() - _last_ui_ping > _SHUTDOWN_GRACE and not dispatch_loop.busy()
                and not hosted.busy()):
            _shutdown_event.set()
            os.kill(os.getpid(), signal.SIGINT)
            break


# ── Jobs (ingestion progress + queue) ─────────────────────────

def _merge_progress(job: dict, progress: dict) -> dict:
    elapsed = time.time() - progress["started_at"]
    total = progress["total"]
    processed = progress["processed"]
    pct = processed / total if total > 0 else 0
    eta = None
    if 0 < pct < 1:
        eta = elapsed / pct * (1 - pct)
    return {
        **job,
        "phase": progress.get("phase"),
        "processed": processed,
        "total": total,
        "unit": progress.get("unit", "files"),
        "stored": progress.get("stored", 0),
        "skipped": progress.get("skipped", 0),
        "projects": progress.get("projects", []),
        "elapsed": round(elapsed, 1),
        "percent": round(pct * 100, 1),
        "eta_seconds": round(eta, 1) if eta is not None else None,
    }


def _attach_progress(job: dict | None) -> dict | None:
    """Enrich a running-job row with the live progress-file fields.

    The DB row stores the Go subprocess pid; the progress file is written
    by the Python grandchild, so the pids don't match. Because only one
    job runs at a time we just merge any live progress into the active
    row.
    """
    if job is None:
        return None
    from .progress import read_progress
    progress = read_progress()
    if progress is None:
        return job
    # The background job's progress belongs to its own row only.
    if (progress.get("command") == job_queue.BACKGROUND) != (job.get("command") == job_queue.BACKGROUND):
        return job
    return _merge_progress(job, progress)


def _active_from_any_source() -> dict | None:
    """Return the currently running job — DB row or synthesized from the
    queue lock. CLI-launched jobs don't have a DB row (they only hold the
    flock), so we reconstruct one from lock metadata + progress file.

    The progress file's PID is the Python subprocess, while the lock
    holder's PID is the Go binary that spawned it — so we don't require
    them to match. If a progress file exists and its PID is alive, we
    merge it in.
    """
    db_active = job_queue.active_job()
    if db_active is not None:
        return _attach_progress(db_active)

    from . import queue_lock
    from .progress import read_progress
    holder = queue_lock.read_holder()
    progress = read_progress()
    # Background tagging is reported apart (`background` in /api/queue).
    if holder is not None and holder.get("preemptible"):
        holder = None
    if progress is not None and progress.get("command") == job_queue.BACKGROUND:
        progress = None
    if holder is None and progress is None:
        return None

    if holder is not None:
        synthetic = {
            "id": holder.get("job_id") or f"cli-{holder.get('pid')}",
            "command": holder.get("command", "unknown"),
            "body": {},
            "status": "running",
            "pid": holder.get("pid"),
            "pgid": None,
            "exit_code": None,
            "error": None,
            "created_at": holder.get("started_at"),
            "started_at": holder.get("started_at"),
            "ended_at": None,
            "source": "cli",
        }
    else:
        # Progress file says a job is live but the lock was already released
        # (e.g. the Go CLI exited but the Python progress writer lags by a
        # tick). Show the python process as active.
        synthetic = {
            "id": f"cli-{progress.get('pid')}",
            "command": progress.get("command", "unknown"),
            "body": {},
            "status": "running",
            "pid": progress.get("pid"),
            "pgid": None,
            "exit_code": None,
            "error": None,
            "created_at": progress.get("started_at"),
            "started_at": progress.get("started_at"),
            "ended_at": None,
            "source": "cli",
        }

    if progress is not None:
        synthetic = _merge_progress(synthetic, progress)
    return synthetic


@app.get("/api/jobs")
def api_jobs():
    """Back-compat endpoint — returns the currently running job (if any) in the
    legacy ``{"jobs": [...]}`` shape. New clients should prefer ``/api/queue``.
    """
    active = _active_from_any_source()
    return {"jobs": [active] if active else []}


def _described(job: dict | None) -> dict | None:
    """A job with the names the dashboard shows for it (commands.describe)."""
    return job and {**job, **commands.describe(job.get("command", ""), job.get("body"))}


@app.get("/api/queue")
def api_queue(recent_limit: int = 20):
    data = job_queue.list_queue(recent_limit=recent_limit)
    background = _background_state()
    from . import learning_health
    return {
        "learning": learning_health.repeated(),
        "active": _described(_active_from_any_source()),
        "queued": [_described(job) for job in data["queued"]],
        "recent": [_described(job) for job in data["recent"]],
        "background": {**background, "job": _described(background["job"])},
    }


@app.get("/api/queue/history")
def api_queue_history(limit: int = 25, before: str | None = None, bounds: str = "", status: str | None = None):
    """Jobs that ended, newest first, a page at a time: ``next`` is the
    ``before`` of the following page. ``bounds``, comma-separated period
    starts in epoch seconds, newest first, adds ``counts`` per period and
    for everything older (the Queue page's Today, Yesterday and so on).
    ``status`` (done, failed or cancelled) keeps the jobs that ended so."""
    try:
        starts = [float(value) for value in bounds.split(",") if value.strip()]
        history = job_queue.list_history(limit=limit, before=before, bounds=starts, status=status)
    except ValueError as error:
        return JSONResponse({"error": f"Invalid history request: {error}"}, status_code=400)
    return {**history, "jobs": [_described(job) for job in history["jobs"]]}


@app.get("/api/agents")
def api_agents(limit: int = 50, before: str | None = None, client: str | None = None, q: str | None = None,
               project: str | None = None, agent: str | None = None, substantial: bool = False):
    """The agents that used this Istaryo's MCP server (ADR 0117): the
    connected sessions (``running``, first page only), one page of the
    others by last activity (``sessions``, ``next`` cursor for ``before``,
    ``total``; ADR 0151), optionally of one ``client``, ``project`` or
    ``agent`` or matching ``q``, every session totalled by client
    (``clients``), and what the project and agent filters offer
    (``options``). Each session carries its project, the Tasks it claimed,
    a Dispatched run's outcome, its model and tokens, and its learned
    conversation (ADR 0233). ``substantial`` leaves out brief sessions that
    called nothing."""
    from . import agent_activity, agents_live, live_stores
    if before is None:
        live_stores.settle()  # OpenCode conversations that ended while nobody looked at Live
    try:
        page = agent_activity.page_sessions(limit, before, client=client, query=q, project=project, agent=agent,
                                            substantial=substantial)
    except ValueError:
        return JSONResponse({"error": "Invalid cursor"}, status_code=400)
    agents_live.history([*page["running"], *page["sessions"]])
    return {**page, "clients": agent_activity.client_totals(), "options": agent_activity.options()}


@app.get("/api/agents/live")
def api_agents_live():
    """This device's running agents and what each is doing, paired devices'
    Board holders, counts and today's tokens (ADR 0233). Read from session
    records, the Board, the Dispatcher and the clients' transcripts; no model.
    ``devices``: each linked device's agents as its last push carried them
    (ADR 0251). Only the Agents page asks for this, so each request asks the
    linked devices to push for the next WATCH_LEASE seconds: they stop within
    seconds of the page closing."""
    from . import agents_live, live_link, shared_reads
    live_link.want(live_link.WATCH_LEASE)
    return agents_live.with_devices(shared_reads.shared("live", agents_live.live))


@app.get("/api/agents/remote-control")
def api_remote_control(folder: str):
    """Local sessions in the given folder with their remote-control switches (ADR 0509)."""
    from . import remote_control
    try:
        return {"sessions": remote_control.sessions(folder)}
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)


@app.post("/api/agents/remote-control")
def api_set_remote_control(body: dict):
    """Set one switch as the person, naming a session when the folder has several."""
    from . import remote_control
    if body.get("action") not in ("on", "off") or body.keys() - {"action", "folder", "id"}:
        return JSONResponse({"error": "Give a folder, action on or off, and optionally a session id"}, status_code=400)
    try:
        return {"session": remote_control.set_for_person(body.get("folder"), body["action"], body.get("id"))}
    except remote_control.SelectionError as error:
        return JSONResponse({"error": str(error), "sessions": error.sessions}, status_code=409)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)


@app.post("/api/agents/{session_id}/messages")
async def api_agent_message(session_id: str, request: Request):
    """The person's message to a running agent session on this device
    (ADR 0245): kept with the session and told on its next Istaryo call."""
    from . import agent_messages
    try:
        body = await request.json()
    except ValueError:
        body = {}
    board_session = agent_messages.board_session_of(session_id)
    if board_session is None:
        return JSONResponse({"error": "That agent's session has ended on this device, so it can no longer be told anything"},
                            status_code=409)
    try:
        message = agent_messages.send(board_session, str((body or {}).get("text") or ""))
    except LookupError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return {"message": message}


@app.get("/api/agents/{session_id}/messages")
def api_agent_messages(session_id: str):
    """The person's messages to a session, oldest first, with their states."""
    from . import agent_messages
    board_session = agent_messages.board_session_of(session_id, running=False)
    return {"messages": agent_messages.messages(board_session) if board_session else []}


@app.get("/api/agents/{session_id}/conversation")
def api_agent_conversation(session_id: str, after: int | None = None, before: int | None = None):
    """A running session's conversation from its transcript on this device,
    redacted, without its thinking (ADR 0244): the end of it, an earlier
    part (``before``), or what was written since ``after``; with the
    person's messages to it and their states. A Cursor transcript records
    no tool results, where its messages would show, so none is marked seen
    (ADR 0276)."""
    from . import agents_live
    try:
        return agents_live.conversation(session_id, after=after, before=before)
    except OSError as error:
        return JSONResponse({"error": f"Its transcript could not be read: {error}"}, status_code=409)


@app.get("/api/agents/remote/{fingerprint}/{session_id}/conversation")
def api_remote_agent_conversation(fingerprint: str, session_id: str,
                                  after: int | None = None, before: int | None = None):
    """A linked device's agent's conversation through the live link (ADR 0251):
    the agent's own device reads and redacts it as its own panel does. The panel
    polls while open; an offline device is 503 with ``offline: true`` so what
    was already loaded stays. An agent that device does not share, or an
    unknown one, is refused."""
    from . import live_link
    peer = next((p for p in live_link.peers() if p.get("fingerprint") == fingerprint), None)
    if peer is None or not peer.get("online"):
        name = (peer or {}).get("name") or "That device"
        return JSONResponse({"error": f"{name} is offline", "offline": True}, status_code=503)
    body: dict = {"agent": session_id}
    if after is not None:
        body["after"] = after
    if before is not None:
        body["before"] = before
    try:
        return live_link.call(fingerprint, "trail", body)
    except live_link.Refused as error:  # that device answered: its reason, never "offline"
        text = str(error)
        return JSONResponse({"error": text}, status_code=404 if "not shared" in text.lower() else 502)
    except live_link.LinkError as error:
        text = str(error)
        lowered = text.lower()
        if "offline" in lowered or "closed" in lowered or "no live link" in lowered:
            return JSONResponse({"error": text, "offline": True}, status_code=503)
        return JSONResponse({"error": text}, status_code=502)


@app.post("/api/agents/remote/{fingerprint}/{session_id}/actions/{action}")
async def api_remote_agent_action(fingerprint: str, session_id: str, action: str, request: Request):
    """Forward an action. Only the agent's device can authorize it (ADR 0252)."""
    from . import live_link
    if action not in {"answer", "message", "stop"}:
        return JSONResponse({"error": "Unknown agent action"}, status_code=404)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "JSON object body required"}, status_code=400)
    try:
        return await live_link.request(fingerprint, action, {**body, "agent": session_id})
    except live_link.Refused as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except live_link.LinkError as error:
        return JSONResponse({"error": str(error)}, status_code=503)


@app.get("/api/agents/prompts")
def api_agent_prompts():
    """Claude Code's permission prompts and questions waiting on this
    device, which the dashboard can answer (ADR 0249), with Cursor CLI's
    calls (ADR 0277) and the requests and questions of hosted sessions (ADR 0281)."""
    from . import agents_live
    return {"prompts": [{key: p.get(key) for key in (*agents_live.PROMPT_FIELDS, "session", "cwd")}
                        for p in agents_live.prompts()]}


@app.post("/api/agents/prompts/{prompt_id}/answer")
async def api_agent_prompt_answer(prompt_id: str, request: Request):
    """The person's answer to a pending prompt (ADR 0249): allow, allow
    always (Claude Code's suggestion), deny with a reason, or a question's
    options and typed answers. Its hook gives it to Claude Code; the reply
    says whether the hook took this submission (``delivered``) or will on
    its next look (``sent``); 409 when another answer already won or the
    terminal answered first, even while this answer was being written. A
    hosted session's request takes allow, allow_always or deny as its client
    offers them, and a question its options or ``skip`` (ADR 0281)."""
    from . import config, permission_prompts
    try:
        body = await request.json()
    except ValueError:
        body = None
    try:
        result = await asyncio.to_thread(permission_prompts.answer, config.get_data_dir(), prompt_id, body)
    except LookupError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return result


@app.get("/api/agents/waiting")
def api_agents_waiting():
    """The agents on this device waiting for you, for the desktop app's orb
    and tray (ADR 0232): Live's rules, no model; with ``needs_you``, the
    Needs-you entries beyond those agents, so the orb counts both (ADR 0241),
    one per Task as the dashboard groups them (ADR 0248); with
    ``needs_you_listed``, every entry the Needs-you tab shows, an asking
    agent's too, so a count leads there whenever the tab holds something."""
    from . import shared_reads
    return shared_reads.shared("waiting", _agents_waiting)


def _agents_waiting() -> dict:
    from . import agents_live, needs_you
    report = agents_live.live(tokens=False)  # read once for both: Live's rules and Needs you's answers
    found = agents_live.waiting(report=report)
    try:
        rows = needs_you.rows(live=report)['rows']
    except (ValueError, LookupError, OSError) as error:  # the agents still count without the list
        print(f'[imprint] needs-you count failed: {error}', file=sys.stderr, flush=True)
        rows = []
    return {**found, 'needs_you': needs_you.entries(needs_you.beyond(rows, (a['id'] for a in found['agents']))),
            'needs_you_listed': needs_you.entries(rows)}


@app.get("/api/agents/search-first")
def api_agents_search_first():
    """For each client that got the short rules block (ADR 0214): its
    sessions and the share that searched Istaryo Imprint first, before and after,
    and the decision once upkeep made it."""
    from . import search_first
    return {"clients": search_first.comparison(), "min_sessions": search_first.MIN_SESSIONS,
            "max_drop": search_first.MAX_DROP}


@app.post("/api/agents/{session_id}/name")
async def api_agent_name(session_id: str, request: Request):
    """Rename an agent session on its workspace's Board (ADR 0216)."""
    from . import agent_activity, tasks
    body = await request.json()
    session = agent_activity.get_session(session_id)
    if session is None:
        return JSONResponse({"error": "No such agent session"}, status_code=404)
    if not session.get("board_session"):
        return JSONResponse({"error": "This session has not used the Board"}, status_code=400)
    try:
        name = tasks.choose_name(session["board_session"], str(body.get("name") or ""), client=session.get("client"),
                                 pid=session.get("pid"), workspace=session.get("workspace") or None)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    agent_activity.rename(session["board_session"], name)
    return {"name": name}


@app.get("/api/agents/{session_id}/calls")
def api_agent_calls(session_id: str, limit: int = 200, before: int | None = None):
    """One session's tool calls, newest first; ``before`` pages back."""
    from . import agent_activity
    session = agent_activity.get_session(session_id)
    if session is None:
        return JSONResponse({"error": "No such agent session"}, status_code=404)
    return {"session": session, "calls": agent_activity.session_calls(session_id, limit, before)}


def _background_state() -> dict:
    """Background tagging (ADR 0067): its state, the memories waiting for
    LLM tagging and its running or latest run, with live progress."""
    state = job_queue.background_state()
    if state["job"] and state["job"]["status"] == "running":
        state["job"] = _attach_progress(state["job"])
    return state


@app.post("/api/queue/background/resume")
def api_background_resume():
    """Start background tagging again after a cancel or a failure, as soon
    as no other job runs or waits."""
    job_queue.backlog_changed()
    return _background_state()


@app.get("/api/jobs/{job_id}")
def api_job_detail(job_id: str):
    job = job_queue.get_job(job_id)
    if not job:
        return JSONResponse({"error": "not found"}, status_code=404)
    if job.get("status") == "running":
        job = _attach_progress(job)
    return _described(job)


@app.get("/api/jobs/{job_id}/stream")
async def api_job_stream(job_id: str):
    job = job_queue.get_job(job_id)
    if not job:
        return JSONResponse({"error": "not found"}, status_code=404)

    async def gen():
        try:
            async for line in job_queue.tail_output(job_id):
                yield f"data: {json.dumps({'type': 'output', 'text': line})}\n\n"
            final = job_queue.get_job(job_id) or {}
            done_payload = {
                "type": "done",
                "exit_code": final.get("exit_code"),
                "status": final.get("status"),
            }
            yield f"data: {json.dumps(done_payload)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


def _refuse_command_for_person(request: Request, command: str, args: list[str]) -> JSONResponse | None:
    """403 for a queued command that acts for the person, unless the request
    carries the dashboard's secret. The same gate as the person's routes
    (ADRs 0320, 0344): a queued job runs in the dashboard's environment, so
    settings, pairing and the dialogs' destructive commands must not be
    reachable around them, by a new job or a past one queued again."""
    if dashboard_auth.command_acts_for_person(command, args) and \
            not dashboard_auth.authorized(request.headers, app.state.dashboard_secret):
        return JSONResponse({"detail": "Only the person's dashboard may do this"}, status_code=403)
    return None


@app.post("/api/jobs/{job_id}/retry")
def api_job_retry(job_id: str, request: Request):
    """Queue a finished job again with the same command, arguments and
    workspace. Replies like ``POST /api/commands/{command}`` plus
    ``retry_of``; an identical waiting job absorbs it (ADR 0068). 404 for an
    unknown job, 409 for one still waiting or running, or whose folder is no
    longer an approved root (``code: root_not_approved``); 403 without the
    dashboard's secret for a command only the person queues."""
    job = job_queue.get_job(job_id)
    if job is not None and job["command"] != job_queue.BACKGROUND:
        try:
            args = job_queue.build_command_args(job["command"], job["body"])
        except (TypeError, ValueError) as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        if refused := _refuse_command_for_person(request, job["command"], args):
            return refused
    try:
        submitted = job_queue.resubmit(job_id, first_root=_from_person(request))
    except LookupError:
        return JSONResponse({"error": "not found"}, status_code=404)
    except job_queue.NotRetryable as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except job_queue.RootNotApproved as error:
        return JSONResponse({'error': str(error), 'code': 'root_not_approved', 'workspace': error.workspace,
                             'root': error.root, 'overlaps': error.overlaps}, status_code=409)
    except job_queue.FirstRootNotConfirmed as error:
        return JSONResponse({'error': str(error), 'code': 'first_root_not_confirmed',
                             'workspace': error.workspace}, status_code=403)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return _queued(submitted)


@app.post("/api/jobs/{job_id}/cancel")
def api_job_cancel(job_id: str):
    # First try the SQLite queue (UI-launched jobs).
    result = job_queue.cancel(job_id)
    if result.get("ok"):
        return result
    # Fall back: maybe this is a CLI-launched job represented only by the
    # lock file + progress file.
    from . import queue_lock
    from .progress import read_progress

    holder = queue_lock.read_holder()
    progress = read_progress()
    if holder is None and progress is None:
        return result

    # Match the synthetic id the UI sent.
    candidate_ids = set()
    if holder:
        candidate_ids.add(holder.get("job_id") or f"cli-{holder.get('pid')}")
        candidate_ids.add(f"cli-{holder.get('pid')}")
    if progress:
        candidate_ids.add(f"cli-{progress.get('pid')}")
    if job_id not in candidate_ids:
        return result

    # Kill the Python subprocess (does the actual work) first — its in-process
    # httpx / llama-cpp threads die with it. If we only have the Go binary
    # PID (holder.pid), kill that too so its cmd.Wait() returns and it
    # releases the flock cleanly.
    targets: list[int] = []
    if progress and progress.get("pid"):
        targets.append(int(progress["pid"]))
    if holder and holder.get("pid") and holder["pid"] not in targets:
        targets.append(int(holder["pid"]))

    killed_any = False
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
            killed_any = True
        except ProcessLookupError:
            pass

    if not killed_any:
        return {"ok": False, "error": "process already gone"}

    def _escalate(pids: list[int]):
        import time as _t
        _t.sleep(3.0)
        for p in pids:
            if not is_alive(p):
                continue
            try:
                os.kill(p, getattr(signal, "SIGKILL", signal.SIGTERM))
            except ProcessLookupError:
                pass

    threading.Thread(target=_escalate, args=(targets,), daemon=True).start()
    return {"ok": True, "was_running": True, "source": "cli", "pids": targets}


# ── Config ─────────────────────────────────────────────────────

@app.get("/api/ui")
def api_ui():
    """The dashboard's mode and whether tutorials start by themselves (ADRs 0182, 0183).

    The per-launch person-acting secret is never on this API: the desktop app
    and ``istaryo ui open`` hand it to the page out-of-band (ADR 0320).
    """
    from . import ui_mode
    return ui_mode.state()


@app.get("/api/config")
def api_config():
    # Secret values never leave the process; display_value masks them.
    from dataclasses import asdict
    from .config_schema import SETTINGS, display_value, resolve
    from .config_help import HELP
    from .dispatch import stopgaps
    by_key = {entry['key']: entry for entry in stopgaps.active()
              if entry['kind'] == stopgaps.KIND_SETTING}
    settings = []
    for s in SETTINGS:
        val, source = resolve(s.key)
        explained = HELP.get(s.key, {})
        row = {
            "key": s.key,
            "value": display_value(s, val),
            "source": source,
            "default": s.default,
            "type": "int" if isinstance(s.default, int) and not isinstance(s.default, bool) else s.type.__name__,
            "env": s.env,
            "desc": s.desc,
            "help": explained.get("help", ""),
            "example": explained.get("example", ""),
            "secret": s.secret,
            "choices": [asdict(c) for c in s.options()],
            "custom": s.custom,
        }
        entry = by_key.get(s.key)
        if entry:
            row["stopgap"] = {
                "id": entry["id"], "previous": entry["previous"], "current": entry["current"],
                "until_kind": entry["until_kind"], "until_value": entry["until_value"],
                "condition": stopgaps.condition_text(entry),
            }
        settings.append(row)
    return {"settings": settings}


@app.get("/api/settings/simple")
def api_settings_simple():
    """The simple dashboard's settings: plain choices over the same keys (ADR 0182)."""
    from . import config_simple
    return {"groups": config_simple.catalog()}


@app.put("/api/settings/simple/{item}")
async def api_settings_simple_set(item: str, request: Request):
    """Apply one choice: ``{"on": bool}`` for a switch, ``{"option": n}`` for a choice."""
    from . import config_simple
    from .config_schema import resolve
    body = await request.json()
    try:
        # A Forge change can stop processes and update WSL client folders.
        keys = await asyncio.to_thread(config_simple.apply, item, on=body.get("on"), option=body.get("option"))
    except KeyError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    for key in keys:
        _tagging_settings_changed(key)
        _optional_tool_changed(key, resolve(key)[0])
    return {"ok": True, "keys": keys, "groups": config_simple.catalog()}


@app.get("/api/config/{key:path}")
def api_config_get(key: str):
    """One setting's value and where it comes from; the desktop app reads
    `desktop.floating_orb` this way (ADR 0174). Secrets stay masked."""
    from .config_schema import SETTINGS_BY_KEY, display_value, resolve
    setting = SETTINGS_BY_KEY.get(key)
    if setting is None:
        return JSONResponse({"error": f"unknown setting: {key}"}, status_code=404)
    value, source = resolve(key)
    return {"key": key, "value": display_value(setting, value), "source": source}


@app.put("/api/config/{key:path}")
async def api_config_set(key: str, request: Request):
    body = await request.json()
    value = body.get("value")
    if value is None:
        return JSONResponse({"error": "value required"}, status_code=400)
    from .config_schema import SETTINGS_BY_KEY, display_value, set_value
    from .dispatch import stopgaps
    try:
        val = await asyncio.to_thread(
            set_value,
            key, str(value),
            until_tasks=body.get("until_tasks") or body.get("untilTasks"),
            until_commits=body.get("until_commits") or body.get("untilCommits"),
            until_date=body.get("until_date") or body.get("untilDate"),
            workspace=workspace_name(body.get("workspace")),
        )
    except KeyError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    _tagging_settings_changed(key)
    _optional_tool_changed(key, val)
    active = stopgaps.active(key=key)
    payload = {"ok": True, "value": display_value(SETTINGS_BY_KEY[key], val)}
    if active:
        entry = active[-1]
        payload["stopgap"] = {
            "id": entry["id"], "previous": entry["previous"], "current": entry["current"],
            "until_kind": entry["until_kind"], "until_value": entry["until_value"],
            "condition": stopgaps.condition_text(entry),
        }
    return payload


@app.delete("/api/config/{key:path}")
def api_config_reset(key: str):
    """Remove the config.json override, like `istaryo config reset <key>`."""
    from .config_schema import reset_value
    try:
        removed = reset_value(key)
    except KeyError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:  # a config.json it cannot read, left as it is
        return JSONResponse({"error": str(e)}, status_code=400)
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    _tagging_settings_changed(key)
    return {"ok": True, "removed": removed}


def _tagging_settings_changed(key: str) -> None:
    """Turning LLM tagging, background Organize or upkeep on, or fixing the
    provider, lets the background job start or retry at once (ADR 0067,
    0132, 0201)."""
    if key.startswith(("tagger.", "organize.", "upkeep.", "ingest.data_file")) or key == "sync.reembed_received":
        job_queue.backlog_changed()


def _optional_tool_changed(key: str, value) -> None:
    """Turning on kreuzberg or obscura installs it in the background; the
    setting's On choice reports progress and failure (ADR 0121). Choosing Eek
    Whisper downloads it the same way, and a new Hugging Face token tries a
    refused download again (ADR 0472)."""
    from . import dictation, optional_tools
    if key in (*dictation.SETTINGS, "huggingface.token"):
        dictation.install_if_chosen()
    for tool, setting in optional_tools.SETTINGS.items():
        if key == setting and value is True:
            optional_tools.start_background(tool)


# ── CLI command execution ──────────────────────────────────────


def _after_job(command: str, status: str) -> None:
    """Refresh this server after a queued job changed what it serves."""
    from . import dashboard_summary
    dashboard_summary.invalidate()  # Even a failed job may have stored some.
    if status != "done":
        return
    if command in ("wipe", "migrate", "workspace", "retag", "scrub"):
        _reset_after_wipe()  # They mutate collections.


def _reset_after_wipe():
    """Clear all in-memory caches after a wipe so the dashboard reflects empty state."""
    # Reset vectorstore client (Qdrant was restarted, old connection is stale)
    vs._client = None
    # Reset knowledge graph connections (stale after DB files deleted)
    kg._close_all()
    # The wiped store restarts its WAL and point count, so forget cached views
    reset_cache()
    from . import dashboard_summary
    dashboard_summary.reset()


@app.get("/api/commands")
def api_commands():
    """The Commands page's catalog and the clients its client fields offer.

    The clients come from ``istaryo clients --json``; when the CLI cannot
    run, no queued command could either, so the failure is the answer.
    """
    try:
        return commands.catalog()
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as error:
        return JSONResponse({"error": f"Could not list clients: {error}"}, status_code=502)


@app.post("/api/wsl")
def api_wsl():
    """WSL distributions, their client profiles and which are enrolled.

    Probing can start a stopped distribution, so it is a POST, which no GET
    reaches (ADR 0367), and the dashboard asks only when the person checks.
    Enroll and remove are queued ``wsl`` commands.
    """
    try:
        return commands.wsl_profiles()
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as error:
        return JSONResponse({"error": f"Could not list WSL profiles: {error}"}, status_code=502)


@app.post("/api/commands/{command}")
async def api_run_command(command: str, request: Request):
    """Enqueue a CLI command.

    Returns ``{job_id, position, merged}`` immediately. ``merged`` is true
    when an identical job was already waiting: its ID is returned and no
    second job is queued (ADR 0068). Clients should open
    ``GET /api/jobs/{job_id}/stream`` for live output and call
    ``POST /api/jobs/{job_id}/cancel`` to abort. An ingest or refresh whose
    ``dir`` lies outside the workspace's roots is refused with 409 and
    ``code: root_not_approved``, naming the root to approve.
    """
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except Exception:
            pass

    if command not in commands.ALLOWED:
        return JSONResponse({"error": f"unknown command '{command}'"}, status_code=404)
    try:
        effective = job_queue.build_command_args(command, body if isinstance(body, dict) else {})
    except (TypeError, ValueError) as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    if refused := _refuse_command_for_person(request, command, effective):
        return refused

    try:
        # The person's dashboard may give a workspace its first root, as a terminal does (ADR 0386).
        submitted = job_queue.submit(command, body, first_root=_from_person(request))
    except job_queue.RootNotApproved as error:
        # The dashboard asks to approve the root, then submits the job again.
        return JSONResponse({'error': str(error), 'code': 'root_not_approved', 'workspace': error.workspace,
                             'root': error.root, 'overlaps': error.overlaps}, status_code=409)
    except job_queue.FirstRootNotConfirmed as error:
        return JSONResponse({'error': str(error), 'code': 'first_root_not_confirmed',
                             'workspace': error.workspace}, status_code=403)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)
    return _queued(submitted)


def _from_person(request: Request) -> bool:
    """Whether the request carries the person's dashboard secret (ADR 0320)."""
    return dashboard_auth.authorized(request.headers, app.state.dashboard_secret)


def _queued(submitted: dict) -> dict:
    """A submission's reply: its job, its place in the queue (0 when it
    runs next or now) and whether it joined an identical waiting job."""
    job_id = submitted["job_id"]
    snapshot = job_queue.list_queue(recent_limit=0)
    position = 0
    if snapshot["active"] and snapshot["active"]["id"] != job_id:
        position = 1 + next(
            (i for i, j in enumerate(snapshot["queued"]) if j["id"] == job_id),
            len(snapshot["queued"]),
        )
    return {**submitted, "position": position}


# ── Sync ───────────────────────────────────────────────────────

@app.post("/api/sync/export")
async def api_sync_export(request: Request):
    body = await request.json() if request.headers.get("content-type") == "application/json" else {}
    from .cli_sync import export_snapshot
    workspace = body.get("workspace")
    output_dir = Path(body["output"]) if body.get("output") else None
    try:
        # A snapshot of the collection takes long: off the event loop, which
        # serves every other request and runs the queue.
        bundle = await asyncio.to_thread(export_snapshot, output_dir=output_dir, workspace=workspace)
        return {"ok": True, "path": str(bundle)}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


class _QueueBusy(Exception):
    """The queue lock is held by another job."""


def _import_bundle(bundle: Path, workspace: str | None = None) -> None:
    """Restore a bundle holding the queue lock, as ``imprint sync import``
    does (ADR 0060): no ingest, learn or tagging run writes into the
    collection while it is replaced and scrubbed. A job holding the lock
    makes it refuse rather than wait; background tagging is stopped, as any
    other lock taker stops it."""
    from . import queue_lock
    from .cli_sync import import_snapshot
    fd = queue_lock.acquire("sync-import", "", block=False)
    if fd is None:
        holder = queue_lock.read_holder() or {}
        raise _QueueBusy(f"{holder.get('command') or 'Another job'} is running; import the bundle when it ends")
    try:
        import_snapshot(bundle_path=bundle, workspace=workspace)
    finally:
        queue_lock.release(fd)


@app.post("/api/sync/import")
async def api_sync_import(request: Request):
    body = await request.json()
    bundle_path = body.get("path")
    if not bundle_path:
        return JSONResponse({"error": "path required"}, status_code=400)
    workspace = body.get("workspace")
    try:
        await asyncio.to_thread(_import_bundle, Path(bundle_path), workspace)
        return {"ok": True}
    except _QueueBusy as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


# ── Sync: file download / upload ──────────────────────────────

def _zipped_export() -> tuple[str, str]:
    """A bundle of the active workspace as a zip file of its own, and its
    download name. The bundle is made in a temporary folder and removed once
    zipped, so no copy of the memories stays in the data folder, beyond the
    reach of scrub, purge and delete."""
    from .cli_sync import export_snapshot
    workdir = Path(tempfile.mkdtemp(prefix="imprint-export-"))
    try:
        bundle = export_snapshot(output_dir=workdir)
        handle, zip_path = tempfile.mkstemp(suffix=".zip")
        try:
            with os.fdopen(handle, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in bundle.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(bundle.parent))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(zip_path)
            raise
        return zip_path, bundle.name + ".zip"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@app.post("/api/sync/export/download")
async def api_sync_export_download():
    """Create snapshot bundle, zip it, and stream it as a download.

    The whole active workspace leaves in the answer, so this runs only as a
    POST with the dashboard secret (ADR 0367); the dashboard fetches it and
    saves the answer."""
    try:
        zip_path, filename = await asyncio.to_thread(_zipped_export)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

    def _iter_zip():
        try:
            with open(zip_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk
        finally:
            try:
                os.unlink(zip_path)
            except OSError:
                pass

    return StreamingResponse(
        _iter_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/sync/import/upload")
async def api_sync_import_upload(file: UploadFile = File(...)):
    """Accept a zip upload, extract, and restore the snapshot bundle."""
    workdir = Path(tempfile.mkdtemp(prefix="imprint-import-"))
    try:
        tmp_zip = workdir / "upload.zip"
        with open(tmp_zip, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)

        extract_dir = workdir / "bundle"
        with zipfile.ZipFile(tmp_zip) as zf:
            zf.extractall(extract_dir)
        tmp_zip.unlink()

        # Find the bundle dir (contains manifest.json)
        bundle = None
        for root, _dirs, files in os.walk(extract_dir):
            if "manifest.json" in files:
                bundle = Path(root)
                break
        if bundle is None:
            return JSONResponse({"error": "No manifest.json found in archive"}, status_code=400)

        await asyncio.to_thread(_import_bundle, bundle)
        return {"ok": True}
    except _QueueBusy as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ── Sync: live relay sessions (SSE) ──────────────────────────

@app.post("/api/sync/serve")
async def api_sync_serve(request: Request):
    """SSE stream for provider (serve) mode. Connects to relay, yields events.

    Body (all optional): ``workspace`` (an existing one; default: active,
    captured now), ``direction`` = ``both`` | ``send`` | ``receive`` and
    ``relay`` (default: the public relay). A POST with a JSON body, so a
    cross-site page cannot start a session.
    """
    from .sync_ws import SyncPolicy, parse_relay, serve_session, sync_workspace

    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "JSON object body required"}, status_code=400)
    try:
        policy = SyncPolicy.parse(body.get("direction", "both"))
        if type(body.get('remember', False)) is not bool:
            raise ValueError('remember must be a boolean')
        relay = body.get("relay") or ""
        if not isinstance(relay, str):
            raise ValueError("relay must be a string")
        endpoint = parse_relay(relay)
        ws, exists = sync_workspace(body.get("workspace"))
        if not exists:
            raise ValueError(f"workspace {ws!r} does not exist")
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    async def event_stream():
        async for event in serve_session(ws, policy, endpoint, remember=body.get('remember', False)):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/sync/receive")
async def api_sync_receive(request: Request):
    """SSE stream for consumer (receive) mode. Needs ``code``: what the
    serving side shows (``<room>-<pin>``, on its own or behind
    ``<host>/`` or ``wss://<host>/``).

    Optional ``workspace`` (default: active; a new name is created once the
    peer's data arrives) and ``direction`` = ``receive`` (default) |
    ``both`` | ``send``. Before a push the stream emits ``confirm_push``
    and waits for ``/api/sync/approve``.
    """
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("code"), str):
        return JSONResponse({"error": "code required"}, status_code=400)

    from .sync_ws import SyncPolicy, parse_code, receive_session, sync_workspace

    try:
        endpoint, room, pin = parse_code(body["code"])
        policy = SyncPolicy.parse(body.get("direction", "receive"))
        if type(body.get('remember', False)) is not bool:
            raise ValueError('remember must be a boolean')
        ws, exists = sync_workspace(body.get("workspace"))
        if not exists and not policy.receive:
            raise ValueError(f"workspace {ws!r} does not exist, so a send-only sync has nothing to send")
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    async def event_stream():
        async for event in receive_session(endpoint, room, pin, ws, policy, remember=body.get('remember', False)):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get('/api/sync/peers')
async def api_sync_peers():
    import sqlite3
    from .sync_pairs import pairs
    try:
        return {'peers': pairs(public=True)}
    except sqlite3.DatabaseError as error:
        return JSONResponse({'error': f'Could not read paired devices: {error}'}, status_code=500)


@app.post('/api/sync/peers/{pair_id}')
async def api_sync_peer_control(pair_id: str, request: Request):
    from .sync_pairs import end, forget, remove, set_enabled, set_lets_peer_answer, pairs
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('JSON object body required')
        if body.get('action') == 'forget':
            forget(pair_id, confirmed=body.get('confirm') is True)
        elif body.get('action') in ('end', 'end_here'):
            end(pair_id, confirmed=body.get('confirm') is True, here=body['action'] == 'end_here')
        elif body.get('action') == 'remove':
            remove(pair_id, confirmed=body.get('confirm') is True)
        elif body.get('action') == 'enabled':
            set_enabled(pair_id, body.get('enabled'))
        elif body.get('action') == 'lets_peer_answer':
            set_lets_peer_answer(pair_id, body.get('enabled'))
        else:
            raise ValueError('action must be enabled, lets_peer_answer, end, end_here, forget or remove')
        return {'peers': pairs(public=True)}
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=400)


@app.post("/api/sync/cancel")
async def api_sync_cancel(request: Request):
    """Cancel an active sync session by session_id."""
    body = await request.json()
    session_id = body.get("session_id", "")
    if not session_id:
        return JSONResponse({"error": "session_id required"}, status_code=400)

    from .sync_ws import cancel_session
    cancel_session(session_id)
    return {"ok": True}


@app.post("/api/live-link/claims")
async def api_live_link_claim(request: Request):
    """Carry a claim another process of this device made, ``istaryo tasks
    dispatch run`` in a terminal, to one paired device over this server's live
    link, and that device's record of the Task back (ADR 0508). It sends only
    records of one Task that the pair's sync would carry anyway and makes no
    Board change as the person, so it needs no person-acting secret."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    fields = [body.get(name) if isinstance(body, dict) else None for name in ("workspace", "task", "pair")]
    if not all(isinstance(value, str) and 0 < len(value) <= 200 for value in fields):
        return JSONResponse({"error": "workspace, task and pair required"}, status_code=400)
    workspace, task, pair = fields
    if workspace not in config.get_known_workspaces():
        return JSONResponse({"error": "Unknown workspace"}, status_code=404)
    from .dispatch import claimcheck
    return {"carried": await asyncio.to_thread(claimcheck.carry_here, task, workspace, pair)}


@app.get("/api/desktop-learn/history")
def api_desktop_learn_history():
    """Return the tracker of previously-indexed desktop-export zips.

    Shape: ``{"seen": {<sha>: {path, origin, indexed_at, chunks}}, "count": N}``.
    Used by the dashboard's Sync page to show which Claude / ChatGPT
    Desktop exports have been ingested.
    """
    from .cli_desktop_learn import load_history
    return load_history()


@app.post("/api/desktop-learn/scan")
async def api_desktop_learn_scan(request: Request):
    """Run a one-shot Downloads scan for Claude / ChatGPT Desktop exports.

    Body (all optional): ``{"paths": ["/extra/dir", ...]}``. The scanner's
    default roots (``~/Downloads`` + WSL Windows-side Downloads) are
    always included.

    Returns the structured scan result:

        {
          "roots": [...],
          "scanned": int,
          "skipped_seen": int,
          "indexed_zips": int,
          "inserted_chunks": int,
          "indexed": [{path, origin, chunks, indexed_at}, ...]
        }

    Blocking — typical cost is a few ms when no new exports exist; one
    new export takes as long as chunking + embedding its
    ``conversations.json`` (seconds to minutes depending on size).
    """
    body: dict = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except Exception:
            pass
    paths = body.get("paths") or []
    if not isinstance(paths, list):
        return JSONResponse({"error": "paths must be an array"}, status_code=400)

    from .cli_desktop_learn import scan_once_api
    try:
        result = await asyncio.to_thread(scan_once_api, [str(p) for p in paths])
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    return result


@app.post("/api/sync/approve")
async def api_sync_approve(request: Request):
    """Resolve a pending sync decision.

    Serving: an ``approval_required`` event on ``/api/sync/serve`` (a
    device that is not paired passed the key exchange) takes ``accept`` or
    ``reject``; ``trust`` from earlier dashboards accepts too. Joining: a
    ``confirm_push`` event on ``/api/sync/receive`` takes ``accept`` (send
    this workspace to the named device) or ``reject`` (skip the push).
    """
    body = await request.json()
    session_id = body.get("session_id", "")
    decision = (body.get("decision") or "").lower()
    if not session_id:
        return JSONResponse({"error": "session_id required"}, status_code=400)
    # "trust", from dashboards of earlier releases, accepts this session only (ADR 0366).
    if decision not in ("accept", "trust", "reject"):
        return JSONResponse(
            {"error": "decision must be 'accept' or 'reject'"},
            status_code=400,
        )

    from .sync_ws import submit_approval
    if not submit_approval(session_id, decision):
        return JSONResponse(
            {"error": "no pending approval for this session (already decided, cancelled, or expired)"},
            status_code=404,
        )
    return {"ok": True, "decision": decision}


# ── Filesystem browser ────────────────────────────────────────

def _is_wsl() -> bool:
    try:
        with open("/proc/version", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


@app.get("/api/fs/roots")
def api_fs_roots():
    """Return starting points the server can see (server-side paths)."""
    import platform as _plat

    roots: list[dict[str, str]] = [
        {"label": "Home", "path": str(Path.home())},
        {"label": "Working dir", "path": os.getcwd()},
    ]
    system = _plat.system()
    if system == "Linux":
        if _is_wsl() and os.path.isdir("/mnt"):
            try:
                for name in sorted(os.listdir("/mnt")):
                    p = f"/mnt/{name}"
                    if os.path.isdir(p):
                        roots.append({"label": f"Windows {name.upper()}:", "path": p})
            except OSError:
                pass
        roots.append({"label": "/", "path": "/"})
    elif system == "Darwin":
        roots.append({"label": "/", "path": "/"})
        if os.path.isdir("/Volumes"):
            roots.append({"label": "/Volumes", "path": "/Volumes"})
    elif system == "Windows":
        import string
        from .wsl_paths import distributions, linux_to_windows
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.isdir(drive):
                roots.append({"label": f"{letter}:", "path": drive})
        # \\wsl.localhost itself cannot be listed, so each distribution is a
        # root, in the namespace the WSL client bridge uses (ADR 0026).
        for name in distributions():
            roots.append({"label": f"WSL {name}", "path": linux_to_windows("/", name)})
    return {"roots": roots, "platform": system, "wsl": system == "Linux" and _is_wsl()}


def _crumbs(path: Path) -> list[dict[str, str]]:
    """Each step from the filesystem anchor (/, C:\\ or \\\\server\\share\\) down to ``path``."""
    return [{"label": step.name or step.anchor.rstrip("\\/") or step.anchor, "path": str(step)}
            for step in (*reversed(path.parents), path)]


@app.get("/api/fs/list")
def api_fs_list(path: str = "", show_hidden: bool = False):
    """List directory entries with absolute paths (resolved server-side).

    Browser file inputs never expose absolute paths; this endpoint lets the UI
    render a server-side picker that returns real paths the server can read.
    """
    target = path.strip() or str(Path.home())
    try:
        p = Path(target).expanduser()
        # Only resolve if it exists — avoid resolving to cwd-relative garbage.
        if p.exists():
            p = p.resolve()
    except (OSError, RuntimeError) as e:
        return JSONResponse({"error": f"invalid path: {e}"}, status_code=400)

    if not p.exists():
        return JSONResponse({"error": f"path does not exist: {p}"}, status_code=404)

    parent = str(p.parent) if p.parent != p else None

    if p.is_file():
        return {
            "path": str(p),
            "parent": parent,
            "is_file": True,
            "entries": [],
            "crumbs": _crumbs(p),
        }

    entries: list[dict[str, Any]] = []
    try:
        children = list(p.iterdir())
    except PermissionError:
        return JSONResponse({"error": f"permission denied: {p}"}, status_code=403)
    except OSError as e:
        return JSONResponse({"error": f"read failed: {e}"}, status_code=400)

    for child in children:
        name = child.name
        if not show_hidden and name.startswith("."):
            continue
        try:
            is_dir = child.is_dir()
        except OSError:
            continue
        entries.append({
            "name": name,
            "is_dir": is_dir,
            "abs_path": str(child),
        })

    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))

    return {
        "path": str(p),
        "parent": parent,
        "is_file": False,
        "entries": entries,
        "crumbs": _crumbs(p),
    }


# ── Static file serving ───────────────────────────────────────

_UI_DIR = Path(__file__).parent / "ui" / "out"


def mount_static():
    """Mount Next.js static export if available."""
    if _UI_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(_UI_DIR), html=True), name="ui")


# ── Browser launcher ──────────────────────────────────────────

def _launch_browser(url: str):
    """Open browser in app/kiosk mode (Chrome preferred) or fallback."""
    import webbrowser
    from . import browsers

    chrome_flags = [
        f"--app={url}",
        "--window-size=1400,900",
        "--disable-extensions",
        "--disable-default-apps",
        "--no-first-run",
    ]

    for candidate in browsers.candidates():
        chrome = browsers.locate(candidate)
        if chrome:
            try:
                subprocess.Popen(
                    [chrome] + chrome_flags,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                continue

    webbrowser.open(url)


# ── Serving (ADR 0050) ────────────────────────────────────────

# A server exits with this status when asked to restart, and whoever started
# it (the desktop app, `imprint ui`) starts it again with the installed code.
# EX_TEMPFAIL from sysexits.h: a temporary condition, try again.
RESTART_EXIT_CODE = 75

# Stopping waits this long for in-flight requests, then closes the rest. On
# Windows a client that resets its socket can make asyncio skip
# connection_lost, so uvicorn would wait for that connection forever.
GRACEFUL_SHUTDOWN_SECONDS = 5


def registration_path() -> Path:
    """``data/imprint_ui.json``: the process serving the dashboard and its port."""
    return config.get_data_dir() / "imprint_ui.json"


def _without_note_searches(record: logging.LogRecord) -> bool:
    """Keep what the person looks for in their Notes out of the server's log:
    a Note is where a password is written down, and looked up (ADR 0441)."""
    args = record.args
    if isinstance(args, tuple) and len(args) == 5 and str(args[2]).startswith("/api/notes?"):
        record.args = (*args[:2], "/api/notes", *args[3:])
    return True


class DashboardServer(uvicorn.Server):
    """The dashboard's server, registered while it serves.

    Every launcher (the desktop app, ``imprint ui``) runs this, so the
    registration names the real server whoever started it, and the CLI and
    ``imprint update`` stop, report and restart that server.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8420):
        # NoFraming outside the app too: the error page Starlette writes for an
        # unhandled exception comes from outside its middleware (ADR 0359).
        super().__init__(uvicorn.Config(
            NoFraming(app), host=host, port=port, log_level="info", proxy_headers=False,
            ws_max_size=2_000_000, timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
        ))
        logging.getLogger("uvicorn.access").addFilter(_without_note_searches)
        self.restart_requested = False
        app.state.server = self

    async def startup(self, sockets=None):
        await super().startup(sockets)  # Exits when the port cannot be bound.
        from . import thread_switching
        thread_switching.answer_sooner()
        # The Artifact origin (ADR 0407): a port another program holds is
        # reported, and the dashboard serves on without Artifacts' views.
        from .artifacts import origin as artifact_origin
        artifacts = await asyncio.to_thread(artifact_origin.start, self.config.port,
                                            getattr(app.state, "dev_origins", ()),
                                            container=bool(getattr(app.state, "container_bind", False)))
        # Versions without a thumbnail get one in the background (ADR 0409).
        from .artifacts import thumbnails
        thumbnails.start()
        path = registration_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        staged.write_text(json.dumps({"pid": os.getpid(), "port": self.config.port,
                                      "artifacts": {"port": artifacts["port"], "error": artifacts["error"]}}),
                          encoding="utf-8")
        os.replace(staged, path)

    async def shutdown(self, sockets=None):
        path = registration_path()
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                path.unlink()
        except (OSError, ValueError):
            pass  # Already removed, or another server registered since.
        _shutdown_event.set()  # Unblock streaming responses.
        from .artifacts import origin as artifact_origin, thumbnails
        await asyncio.to_thread(thumbnails.stop)
        await asyncio.to_thread(artifact_origin.stop)
        from .dispatch import loop as dispatch_loop
        try:
            await asyncio.to_thread(dispatch_loop.begin_shutdown)
        except Exception as error:
            print(f'[imprint] dispatcher could not record dashboard shutdown: {error}', file=sys.stderr, flush=True)
        await super().shutdown(sockets)

    def restart(self):
        """Stop serving, then exit with ``RESTART_EXIT_CODE``."""
        self.restart_requested = True
        self.should_exit = True

    def run(self, sockets=None):
        super().run(sockets)
        if self.restart_requested:
            sys.exit(RESTART_EXIT_CODE)


# ── Entry point ───────────────────────────────────────────────

def main():
    global _auto_shutdown, _last_ui_ping

    if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    import argparse
    parser = argparse.ArgumentParser(description="Istaryo API server")
    parser.add_argument("--port", type=int, default=8420, help="Port to listen on")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind to")
    parser.add_argument("--container-bind", action="store_true",
                        help="Allow 0.0.0.0 inside a container; publish its port on host loopback only")
    parser.add_argument("--dev", action="store_true", help="Development mode (no static mount)")
    parser.add_argument("--dev-origin", action="append", default=[], metavar="ORIGIN",
                        help="With --dev: also accept this exact loopback origin, the dashboard's "
                             "development server (e.g. http://localhost:3000); repeatable")
    parser.add_argument("--no-browser", action="store_true", help="Don't open browser")
    parser.add_argument("--auto-shutdown", action="store_true",
                        help="Shut down when the UI disconnects (used by `istaryo ui`)")
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost", "::1"} and not (args.container_bind and args.host == "0.0.0.0"):
        parser.error("The dashboard supports loopback access only; authenticated remote mode is not implemented")
    app.state.container_bind = args.container_bind and args.host == "0.0.0.0"
    if args.dev_origin and not args.dev:
        parser.error("--dev-origin is for development with --dev")
    # A browser's Origin has no path and a lower-case host.
    dev_origins = {origin.rstrip("/").lower() for origin in args.dev_origin}
    for origin in dev_origins:
        if not local_origin(origin):
            parser.error(f"--dev-origin must be an http origin on loopback, such as http://localhost:3000: {origin}")
    app.state.dev_origins = frozenset(dev_origins)

    if not args.dev:
        mount_static()

    url = f"http://{args.host}:{args.port}"
    print(f"\n  \033[0;33m\u2726 Istaryo Dashboard at {url}\033[0m")
    if app.state.container_bind:
        # No launcher hands a browser the person's secret in a container: this
        # address carries it, for the published port (ADRs 0320, 0344).
        mine = dashboard_auth.open_url(f"http://localhost:{args.port}/", app.state.dashboard_secret)
        print(f"  To act as yourself (settings, the Board, sync), open {mine}")
    print(f"  \033[2mPress Ctrl+C to stop\033[0m\n")

    if args.auto_shutdown:
        _auto_shutdown = True
        _last_ui_ping = time.time()  # grace period for initial page load
        t = threading.Thread(target=_auto_shutdown_watcher, daemon=True)
        t.start()

    if not args.no_browser:
        threading.Timer(0.8, lambda: _launch_browser(url)).start()

    DashboardServer(host=args.host, port=args.port).run()


if __name__ == "__main__":
    main()
