"""The dashboard's /api/remote: the controllers paired with this device and
the pairing of a new one, on the Devices page (ADR 0510). Every route acts
for the person and needs the dashboard's secret (ADR 0320); reading a
pairing too, since it shows the code to compare."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import config, remote_controllers

router = APIRouter(prefix="/api/remote")


def _refused(error: Exception) -> JSONResponse:
    status = 404 if isinstance(error, LookupError) else 403 if isinstance(error, PermissionError) else 400
    return JSONResponse({"error": str(error)}, status_code=status)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ValueError("A JSON object is required.")
    return body


def _with_qr(pairing: dict) -> dict:
    from . import qr
    return {**pairing, "qr": qr.svg(pairing["url"])}


@router.get("/controllers")
def controllers():
    """The controllers, and what a new one may be given."""
    return {"controllers": remote_controllers.controllers(), "permissions": list(remote_controllers.PERMISSIONS),
            "defaults": list(remote_controllers.DEFAULT_PERMISSIONS),
            "workspaces": config.get_known_workspaces(), "active": config.get_active_workspace()}


@router.post("/pairings")
async def start_pairing():
    """A new pairing: its QR (an SVG of the controller page's URL, whose
    fragment holds the one-time token) and when it expires."""
    try:
        pairing = await run_in_threadpool(remote_controllers.start_pairing, "dashboard")
        return {"pairing": _with_qr(pairing)}
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)


@router.get("/pairings/{pairing}")
def pairing_state(pairing: str):
    """``waiting`` for a browser, ``arrived`` with the code to compare,
    ``paired``, ``cancelled`` or ``expired``."""
    try:
        return {"pairing": remote_controllers.pairing_state(pairing)}
    except LookupError as error:
        return _refused(error)


@router.post("/pairings/{pairing}/confirm")
async def confirm(pairing: str, request: Request):
    """``{code, name, permissions?, workspaces?}``: the code both screens
    show, and the new controller's name, permissions and workspaces."""
    try:
        body = await _body(request)
        kwargs = {key: body[key] for key in ("permissions", "workspaces") if body.get(key) is not None}
        controller = await run_in_threadpool(remote_controllers.confirm, pairing, body.get("code"), body.get("name"),
                                             **kwargs)
        return {"controller": controller}
    except (ValueError, LookupError, PermissionError) as error:
        return _refused(error)


@router.post("/pairings/{pairing}/cancel")
async def cancel(pairing: str):
    try:
        return {"pairing": await run_in_threadpool(remote_controllers.cancel, pairing)}
    except LookupError as error:
        return _refused(error)


@router.patch("/controllers/{controller}")
async def change(controller: str, request: Request):
    """``{name?, permissions?, workspaces?}``."""
    try:
        body = await _body(request)
        changed = await run_in_threadpool(remote_controllers.change, controller, name=body.get("name"),
                                          permissions=body.get("permissions"), workspaces=body.get("workspaces"))
        return {"controller": changed}
    except (ValueError, LookupError) as error:
        return _refused(error)


@router.post("/controllers/{controller}/revoke")
async def revoke(controller: str):
    try:
        return {"controller": await run_in_threadpool(remote_controllers.revoke, controller)}
    except LookupError as error:
        return _refused(error)
