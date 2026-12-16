"""The first requests of a stdio connection.

A client that speaks both MCP protocols asks ``server/discover`` first and
falls back to ``initialize`` when no answer comes in time (OpenCode 2 does).
The SDK settles the protocol on the first request it reads, so a server that
was still starting then answers the question nobody waits for and refuses the
``initialize`` behind it: the client is left without Istaryo. Here a connection
that has only been asked ``server/discover`` is still open to either protocol.
"""

from __future__ import annotations

import anyio
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCRequest

_PROBE = 'server/discover'


def accept_late_handshake(server) -> None:
    """Make ``server.run`` (the SDK's low-level server) start the connection
    afresh when ``initialize`` follows nothing but ``server/discover``."""
    serve = server.run

    async def run(read_stream, write_stream, *args, **kwargs) -> None:
        async with read_stream, write_stream:
            opening = None
            while True:
                feed, frames = anyio.create_memory_object_stream(0)
                relay = _Relay(read_stream, feed, opening)
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(relay.run)
                    await serve(frames, write_stream.clone(), *args, **kwargs)
                    tasks.cancel_scope.cancel()
                opening = relay.handshake
                if opening is None:
                    return

    server.run = run


class _Relay:
    """Passes the client's frames on to one run of the server. When the
    connection has to start again, the feed ends and ``handshake`` holds the
    frame the next run opens with."""

    def __init__(self, source, feed, opening) -> None:
        self.source, self.feed, self.opening = source, feed, opening
        self.handshake = None

    async def run(self) -> None:
        probed, settled = False, self.opening is not None
        try:
            async with self.feed:
                if self.opening is not None:
                    await self.feed.send(self.opening)
                async for item in self.source:
                    method = _request_method(item)
                    if method and not settled:
                        if method == 'initialize' and probed:
                            self.handshake = item
                            return
                        probed = method == _PROBE
                        settled = not probed
                    await self.feed.send(item)
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            return  # the run ended first


def _request_method(item) -> str | None:
    if isinstance(item, SessionMessage) and isinstance(item.message, JSONRPCRequest):
        return item.message.method
    return None
