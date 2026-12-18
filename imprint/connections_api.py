"""The dashboard's routes for model connections (connections.py).

Every write, and the test, which uses a saved key, acts for the person and
needs the dashboard's per-launch secret (dashboard_auth). No answer holds a key.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import connections

router = APIRouter(prefix="/api/connections")
MAX_BODY = 8192


def _listed(**more) -> dict:
    return {**more, "connections": [connections.public(found) for found in connections.every()],
            "kinds": [{"id": id, "title": kind.title, "url": kind.url} for id, kind in connections.KINDS.items()],
            "defaults": {"context": connections.CONTEXT, "max_tokens": connections.MAX_TOKENS}}


async def _answer(request: Request | None, act):
    """Run a change off the event loop, with the request's JSON object, and word its refusals."""
    fields = {}
    if request is not None:
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return JSONResponse({"error": "That is too long for a connection"}, status_code=413)
        try:
            fields = await request.json()
        except ValueError:
            fields = None
        if not isinstance(fields, dict):
            return JSONResponse({"error": "expected a JSON object"}, status_code=400)
    try:
        return await asyncio.to_thread(act, fields)
    except KeyError as error:
        return JSONResponse({"error": str(error.args[0])}, status_code=404)
    except PermissionError as error:
        return JSONResponse({"error": str(error)}, status_code=403)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)


@router.get("")
async def listed():
    return await _answer(None, lambda _: _listed())


@router.post("")
async def add(request: Request):
    return await _answer(request, lambda fields: _listed(id=connections.save(fields).id))


# Before the routes with an id, which would take "test" for one.
@router.post("/test")
async def test(request: Request):
    return await _answer(request, lambda fields: connections.check(fields, fields.get("id") or None))


@router.put("/{id}")
async def change(id: str, request: Request):
    return await _answer(request, lambda fields: _listed(id=connections.save(fields, id).id))


@router.delete("/{id}")
async def remove(id: str):
    return await _answer(None, lambda _: _listed(stopped=connections.remove(id)))
