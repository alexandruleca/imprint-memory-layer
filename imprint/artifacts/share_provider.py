"""Public links' share provider (ADR 0412): the device side of the relay's
share mode.

While this device holds a live link's Version whole and the relay it syncs
the workspace through serves Public links, the dashboard server keeps one
WebSocket to that relay's ``/_share``, announces the links' proofs and
answers each visitor's ``get`` with a bundle sealed afresh under the link's
key. Expired links are recorded as ended, as Imprint, and the bundles this
device served become its ``share_views`` count at most every ten minutes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import time

import websockets
from websockets.asyncio.client import connect as ws_connect

from .. import config
from . import bundle, links
from .view import get as artifact_state

log = logging.getLogger(__name__)

# How often the links to announce are read again, unless a share or a
# revocation here wakes the provider sooner.
TICK = 30.0
# share_views at most this often (ADR 0412).
VIEWS_EVERY = 600.0
# The payload of one binary frame after its 4-byte request number.
FRAME = 64 * 1024
# A relay takes at most this many links a connection.
MAX_LINKS = 1000
# The relay's frames are small JSON objects.
SOCKET_LIMIT = 64 * 1024
# A packed Version is kept this long for further requests of its link, so
# a page and its reloads seal from one read of its files.
PACKED_FOR = 60.0
PACKED_KEEP = 4
RETRY_MAX = 60.0

_loop: asyncio.AbstractEventLoop | None = None
_wake: asyncio.Event | None = None


def wake() -> None:
    """Read the links again now: a link was made or ended here. Safe from
    any thread; nothing happens when no provider runs in this process."""
    loop, event = _loop, _wake
    if loop is not None and event is not None:
        with contextlib.suppress(RuntimeError):  # the loop closed meanwhile
            loop.call_soon_threadsafe(event.set)


# ── What to answer ──

def wanted(now: float | None = None) -> dict[tuple, dict[str, dict]]:
    """The links this device answers for, by (relay, share host): every
    workspace's live links whose Version it holds whole, made for the host
    the relay it syncs that workspace through serves. Links past their
    expiry are recorded as ended first."""
    now = time.time() if now is None else now
    found: dict[tuple, dict[str, dict]] = {}
    for workspace in config.get_known_workspaces():
        try:
            links.end_expired(workspace, now)
            held = links.answerable(workspace, None, now)
            if not held:
                continue  # no relay is asked while there is nothing to answer for
            relay, host, _ = links.share_relay(workspace)
        except (OSError, sqlite3.Error, ValueError, LookupError) as error:
            log.warning('Public links of workspace %s are not answered now: %s', workspace, error)
            continue
        if relay is None:
            continue
        mine = found.setdefault((relay, host), {})
        for item in held:
            if item['host'] == host and len(mine) < MAX_LINKS:
                mine[item['link']] = item
    return found


def _shown(item: dict, now: float | None = None) -> tuple[int, dict | None, dict | None]:
    """Whether a link still shows its Version now: 200 with the Artifact's
    state and the link, 410 once it was revoked or expired, 404 when this
    device no longer knows it."""
    now = time.time() if now is None else now
    try:
        state = artifact_state(item['artifact'], item['workspace'])
    except LookupError:
        return 404, None, None
    link = next((link for link in state.get('links') or [] if link['link'] == item['link']), None)
    if link is None:
        return 404, None, None
    if link['ended'] is not None or link['expires_at'] <= now:
        return 410, None, None
    return 200, state, link


def answer(item: dict, now: float | None = None) -> tuple[int, bytes | None]:
    """The status and packed bytes for a request of one link; 404 too when
    this device no longer holds its Version whole."""
    status, state, link = _shown(item, now)
    if status != 200:
        return status, None
    version = next((version for version in state['versions'] if version['id'] == link['version']), None)
    if version is None:
        return 404, None
    try:
        return 200, bundle.pack(state, version, item['workspace'], link['expires_at'])
    except LookupError:
        return 404, None


# ── One relay ──

class Provider:
    """One WebSocket to one relay's ``/_share``, kept while it has links."""

    def __init__(self, relay, host: str, served: dict[tuple, int]):
        self.relay, self.host = relay, host
        self.links: dict[str, dict] = {}
        self.served = served  # (workspace, artifact, link) → bundles served since last recorded
        self._ws = None
        self._announced: set[str] = set()
        self._answers: dict[int, asyncio.Task] = {}
        self._cancelled: set[int] = set()
        self._packed: dict[str, tuple[float, bytes]] = {}
        self._sync = asyncio.Lock()

    @property
    def url(self) -> str:
        return f'{self.relay.scheme}://{self.relay.host}/_share'

    async def set_links(self, found: dict[str, dict]) -> None:
        self.links = found
        for link in list(self._packed):
            if link not in found:
                self._packed.pop(link)
        await self._announce()

    async def _send(self, frame: dict) -> None:
        await self._ws.send(json.dumps(frame, separators=(',', ':')))

    async def _announce(self) -> None:
        """Bring what the relay knows in line with the links: withdraw the
        ended, announce the new."""
        async with self._sync:
            if self._ws is None:
                return
            want = {item['proof'] for item in self.links.values()}
            gone, new = sorted(self._announced - want), sorted(want - self._announced)
            if gone:
                await self._send({'type': 'withdraw', 'proofs': gone})
            if new:
                await self._send({'type': 'announce', 'proofs': new})
            self._announced = want

    async def run(self) -> None:
        delay = 1.0
        while True:
            try:
                # No Origin: the relay refuses one, so no web page can answer for a link.
                # Sealed bundles do not compress.
                async with ws_connect(self.url, max_size=SOCKET_LIMIT, max_queue=32, close_timeout=2,
                                      compression=None) as ws:
                    self._ws, self._announced = ws, set()
                    await self._announce()
                    delay = 1.0
                    async for message in ws:
                        if isinstance(message, str):
                            self._handle(message)
            except (OSError, websockets.exceptions.WebSocketException, TimeoutError) as error:
                log.info('The share connection to %s ended: %s', self.relay, error)
            finally:
                self._ws = None
                for task in self._answers.values():
                    task.cancel()
                self._answers.clear()
                self._cancelled.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)

    def _handle(self, message: str) -> None:
        try:
            frame = json.loads(message)
        except ValueError:
            return
        if not isinstance(frame, dict) or type(frame.get('req')) is not int or not 0 <= frame['req'] < 2 ** 32:
            return
        req = frame['req']
        if frame.get('type') == 'get' and isinstance(frame.get('link'), str) and req not in self._answers:
            task = asyncio.create_task(self._answer(req, frame['link']))
            self._answers[req] = task
            task.add_done_callback(lambda _, req=req: (self._answers.pop(req, None), self._cancelled.discard(req)))
        elif frame.get('type') == 'cancel' and req in self._answers:
            self._cancelled.add(req)

    async def _packed_of(self, item: dict) -> tuple[int, bytes | None]:
        now = time.monotonic()
        kept = self._packed.get(item['link'])
        if kept is not None and now - kept[0] < PACKED_FOR:
            # Kept bytes never outlive an end: whether the link still shows is asked again.
            status, _, _ = await asyncio.to_thread(_shown, item)
            return (200, kept[1]) if status == 200 else (status, None)
        status, plain = await asyncio.to_thread(answer, item)
        if plain is not None:
            self._packed[item['link']] = (now, plain)
            while len(self._packed) > PACKED_KEEP:
                self._packed.pop(min(self._packed, key=lambda link: self._packed[link][0]))
        return status, plain

    async def _answer(self, req: int, link: str) -> None:
        ws = self._ws
        if ws is None:
            return
        item = self.links.get(link)
        status, plain = (404, None) if item is None else await self._packed_of(item)
        try:
            if plain is None:
                await self._send({'type': 'head', 'req': req, 'status': status, 'size': 0})
                return
            await self._send({'type': 'head', 'req': req, 'status': 200, 'size': bundle.sealed_size(len(plain))})
            number = req.to_bytes(4, 'big')
            for piece in bundle.iter_sealed(plain, bundle.unb64(item['key'])):
                for start in range(0, len(piece), FRAME):
                    if req in self._cancelled:
                        return
                    await ws.send(number + piece[start:start + FRAME])
            counted = (item['workspace'], item['artifact'], link)
            self.served[counted] = self.served.get(counted, 0) + 1
        finally:
            if self._ws is ws:
                with contextlib.suppress(websockets.exceptions.WebSocketException, OSError):
                    await self._send({'type': 'end', 'req': req})


# ── The dashboard server's loop ──

def record_views(served: dict[tuple, int]) -> None:
    """Write the bundles served since the last time as this device's
    ``share_views``; what cannot be written now waits for the next time."""
    for counted, count in list(served.items()):
        workspace, artifact, link = counted
        try:
            links.record_views(workspace, artifact, link, count)
        except LookupError:
            pass  # the Artifact was deleted: its views go with it
        except (OSError, sqlite3.Error) as error:
            log.warning('Views of Public link %s wait: %s', link, error)
            continue
        served[counted] -= count
        if served[counted] <= 0:
            served.pop(counted)


async def manage(*, tick: float = TICK, views_every: float = VIEWS_EVERY) -> None:
    """Keep a provider for each relay that has links to answer for while this
    process owns the data directory's share connections."""
    global _loop, _wake
    from ..sync_pair_lock import owner
    with owner('share-provider.lock') as acquired:
        if not acquired:
            return
        _loop, _wake = asyncio.get_running_loop(), asyncio.Event()
        providers: dict[tuple, tuple[Provider, asyncio.Task]] = {}
        served: dict[tuple, int] = {}
        recorded = time.monotonic()
        try:
            while True:
                found = await asyncio.to_thread(wanted)
                for key in list(providers):
                    if key not in found:
                        providers.pop(key)[1].cancel()
                for key, items in found.items():
                    if key not in providers:
                        provider = Provider(key[0], key[1], served)
                        providers[key] = (provider, asyncio.create_task(provider.run()))
                    await providers[key][0].set_links(items)
                if served and time.monotonic() - recorded >= views_every:
                    await asyncio.to_thread(record_views, served)
                    recorded = time.monotonic()
                _wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(_wake.wait(), tick)
        finally:
            for _, task in providers.values():
                task.cancel()
            if served:
                with contextlib.suppress(Exception):
                    record_views(served)
            _loop = _wake = None


async def run() -> None:
    """Take the share connections over when another owner of this data
    directory exits."""
    while True:
        try:
            await manage()
        except asyncio.CancelledError:
            raise
        except Exception:  # a defect here must not end Public links until the next restart
            log.exception('The share provider stopped; starting it again')
        await asyncio.sleep(5)
