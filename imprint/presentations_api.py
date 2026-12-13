"""The dashboard's local API for Presentations (ADR 0418; the contract is
docs/public-link-channels.md, "The dashboard's local API").

The person's dashboard presents a live Public link here: it starts a
Presentation, posts plain batches of the page's events (at least every 10
seconds, an empty one when nothing changed), reads the relay's answers as an
event stream, and stops it. The server seals; the browser never holds a
link's key. Everything here is the person's: the POSTs need the dashboard's
secret through the API's middleware (``dashboard_auth``, ADR 0320), and so
does the event stream, which tells who follows and what visitors comment,
and who is present, where they point and where they are (ADR 0425). The
person asks every visitor who does not follow to follow with ``follow``.
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import dashboard_auth
from .artifacts import presentations

router = APIRouter(prefix="/api/artifacts")

# A key batch of a large page is a few MiB of events; a batch past this is
# refused rather than read.
BODY_LIMIT = 64 * 1024 * 1024
# A comment line keeps the stream open through anything that times idle
# connections out, and notices a dashboard that left.
KEEPALIVE = 15.0

_ROUTE = "/{artifact}/links/{link}/present"


def _refused(error: Exception) -> JSONResponse:
    status = 409 if isinstance(error, presentations.Refused) else 404 if isinstance(error, LookupError) else 400
    return JSONResponse({"error": str(error)}, status_code=status)


@router.post(_ROUTE)
async def present(artifact: str, link: str):
    """Start presenting a live link; its Presentation's session in hex."""
    try:
        return {"presentation": await presentations.start(artifact, link)}
    except (presentations.Refused, LookupError) as error:
        return _refused(error)


@router.post(_ROUTE + "/frames")
async def frames(artifact: str, link: str, request: Request):
    """One batch ``{"key": bool, "events": [...]}``; an empty one only keeps
    the Presentation alive."""
    try:
        if int(request.headers.get("content-length") or 0) > BODY_LIMIT:
            return JSONResponse({"error": "A batch is at most 64 MiB"}, status_code=413)
        body = await request.body()
        if len(body) > BODY_LIMIT:
            return JSONResponse({"error": "A batch is at most 64 MiB"}, status_code=413)
        batch = json.loads(body)
        if not isinstance(batch, dict) or not isinstance(batch.get("events"), list) \
                or not isinstance(batch.get("key", False), bool):
            raise ValueError('A batch is {"key": bool, "events": [...]}')
        await presentations.post(artifact, link, batch.get("key", False), batch["events"])
    except (presentations.Refused, LookupError, ValueError) as error:
        return _refused(error)
    return Response(status_code=204)


@router.post(_ROUTE + "/stop")
async def stop(artifact: str, link: str):
    presentations.stop(artifact, link)
    return Response(status_code=204)


@router.post(_ROUTE + "/follow")
async def follow(artifact: str, link: str):
    """Ask every visitor who does not follow to follow (ADR 0425): a
    ``follow`` event in the Presentation's stream; 429 within 5 seconds of
    the last time."""
    try:
        presentations.follow(artifact, link)
    except presentations.TooSoon as error:
        return JSONResponse({"error": str(error)}, status_code=429)
    except (presentations.Refused, LookupError) as error:
        return _refused(error)
    return Response(status_code=204)


@router.get(_ROUTE + "/events")
async def events(artifact: str, link: str, request: Request):
    """The Presentation's events as text/event-stream: snapshot, visitors,
    comment, presence, pointers, ping and, last, end. While it is open the
    Presentation does not end for want of posts; it starts or changes
    nothing, and only the dashboard may open it."""
    # Who follows and what they comment is the person's to read (ADR 0320):
    # the dashboard reads the stream with its secret, as it sends changes.
    if not dashboard_auth.authorized(request.headers, request.app.state.dashboard_secret):
        return JSONResponse({"detail": "Only the person's dashboard may do this"}, status_code=403)
    try:
        presentation, queue = presentations.listen(artifact, link)
    except (presentations.Refused, LookupError) as error:
        return _refused(error)

    async def stream():
        try:
            yield ": presenting\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), KEEPALIVE)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if event is None:
                    return
                yield f"data: {json.dumps(event, separators=(',', ':'))}\n\n"
        finally:
            presentations.unlisten(presentation, queue)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
