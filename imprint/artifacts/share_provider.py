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

from .. import config, sync_ws
from . import bundle, links, presentations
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
# The running providers by (relay, share host), while manage() runs.
_providers: dict[tuple, tuple['Provider', asyncio.Task]] = {}


def wake() -> None:
    """Read the links again now: a link was made or ended here. Safe from
    any thread; nothing happens when no provider runs in this process."""
    loop, event = _loop, _wake
    if loop is not None and event is not None:
        with contextlib.suppress(RuntimeError):  # the loop closed meanwhile
            loop.call_soon_threadsafe(event.set)


def announcing(link: str) -> 'Provider | None':
    """The provider whose connection announced ``link`` now, if any: the
    one a Presentation of it goes through (ADR 0418)."""
    for provider, _ in _providers.values():
        item = provider.links.get(link)
        if item is not None and provider._ws is not None and item['proof'] in provider._announced:
            return provider
    return None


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
            # A different relay may report the same share host. Resolve each
            # pinned origin once, even when pair order or viewer settings change.
            routes = {}
            for item in held:
                key = (item.get('relay_origin'), item.get('viewer_host'))
                if key not in routes:
                    routes[key] = links.share_relay(workspace, answering=True, pinned=key[0], viewer=key[1])
                relay, host, _ = routes[key]
                if relay is None or item['host'] != host:
                    continue
                mine = found.setdefault((relay, host), {})
                if len(mine) < MAX_LINKS:
                    mine[item['link']] = item
        except (OSError, sqlite3.Error, ValueError, LookupError) as error:
            log.warning('Public links of workspace %s are not answered now: %s', workspace, error)
            continue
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
        # link → (when packing started, the shared packing): requests of one
        # link while it packs, and for PACKED_FOR after, share one read.
        self._packed: dict[str, tuple[float, asyncio.Future]] = {}
        self._sync = asyncio.Lock()
        # Seconds until the next connection after one ends or fails.
        self.retry = 1.0

    @property
    def url(self) -> str:
        return links.share_url(self.relay)

    async def set_links(self, found: dict[str, dict]) -> None:
        self.links = found
        self._forget(time.monotonic())
        presentations.links_read(self)
        await self._announce()

    def _forget(self, now: float) -> None:
        """Drop packed Versions of links that ended or that nobody asked for
        in PACKED_FOR, so a week-long link holds no bytes between visits."""
        for link, (at, packing) in list(self._packed.items()):
            if link not in self.links or (packing.done() and now - at >= PACKED_FOR):
                self._packed.pop(link)

    async def _send(self, frame: dict) -> None:
        await self._ws.send(json.dumps(frame, separators=(',', ':')))

    async def _announce(self) -> None:
        """Bring what the relay knows in line with the links: withdraw the
        ended, announce the new. A connection closing meanwhile is left to
        run(), whose next connection announces them all."""
        async with self._sync:
            if self._ws is None:
                return
            want = {item['proof'] for item in self.links.values()}
            gone, new = sorted(self._announced - want), sorted(want - self._announced)
            try:
                if gone:
                    presentations.withdrawing(self, gone)  # before the relay takes nothing more for them
                    await self._send({'type': 'withdraw', 'proofs': gone})
                if new:
                    await self._send({'type': 'announce', 'proofs': new})
            except (OSError, websockets.exceptions.WebSocketException):
                return
            self._announced = want

    async def run(self) -> None:
        while True:
            # Read at each connection, so a token set in the dashboard applies
            # at the next one; only the relay that issued it gets it (ADR 0413).
            token = links.token_for(self.relay)
            socket = None
            try:
                # No Origin: the relay refuses one, so no web page can answer for a link.
                # Sealed bundles do not compress.
                async with ws_connect(self.url, additional_headers=links.share_headers(token), max_size=SOCKET_LIMIT,
                                      max_queue=32, close_timeout=2, compression=None,
                                      logger=links.SOCKET_LOG) as ws:
                    socket = ws
                    links.token_verdict(self.relay, token, True)
                    self._ws, self._announced = ws, set()
                    await self._announce()
                    await presentations.connected(self)
                    self.retry = 1.0
                    async for message in ws:
                        if isinstance(message, str):
                            self._handle(message)
            except websockets.exceptions.InvalidStatus as error:
                if error.response.status_code != 401:
                    log.info('The relay %s refused the share connection: HTTP %s', self.relay,
                             error.response.status_code)
                else:
                    # The dashboard's Share says why; asking again soon would not change the answer.
                    if token:
                        links.token_verdict(self.relay, token, False)
                    else:
                        # It asks for a token since it last said what it serves: ask again.
                        links.forget_relay(self.relay)
                    log.warning('The relay %s %s; Public links wait for a token it lists', self.relay,
                                'refused this device\'s share token' if token else 'asks for a share token')
                    self.retry = RETRY_MAX
            except (OSError, websockets.exceptions.WebSocketException, TimeoutError) as error:
                log.info('The share connection to %s ended: %s', self.relay, error)
            except Exception:  # a defect must not end this relay's answers until the next restart
                log.exception('The share connection to %s failed', self.relay)
            finally:
                self._ws = None
                for task in self._answers.values():
                    task.cancel()
                self._answers.clear()
                self._cancelled.clear()
            if sync_ws.relay_restarted(socket):
                # The relay restarts (ADR 0416): another instance takes the links now.
                await asyncio.sleep(sync_ws.restart_delay())
                continue
            await asyncio.sleep(self.retry)
            self.retry = min(self.retry * 2, RETRY_MAX)

    def _handle(self, message: str) -> None:
        try:
            frame = json.loads(message)
        except ValueError:
            return
        if isinstance(frame, dict) and presentations.relay_said(self, frame):
            return  # a Presentation's: snapshot, visitors, ended, and visitors' presence and gone (ADR 0425)
        if not isinstance(frame, dict) or type(frame.get('req')) is not int or not 0 <= frame['req'] < 2 ** 32:
            return
        req = frame['req']
        if frame.get('type') == 'get' and isinstance(frame.get('link'), str) and req not in self._answers:
            task = asyncio.create_task(self._answer(req, frame['link']))
            self._answers[req] = task
            task.add_done_callback(lambda _, req=req: (self._answers.pop(req, None), self._cancelled.discard(req)))
        elif frame.get('type') == 'cancel' and req in self._answers:
            self._cancelled.add(req)
        elif frame.get('type') == 'comment':
            # A visitor's Comment (ADR 0417): opened, checked, stored and answered there.
            from . import visitor_comments
            visitor_comments.receive(self, frame)

    async def _packed_of(self, item: dict) -> tuple[int, bytes | None]:
        now = time.monotonic()
        self._forget(now)
        link = item['link']
        kept = self._packed.get(link)
        if kept is None:
            kept = self._packed[link] = (now, asyncio.ensure_future(asyncio.to_thread(answer, item)))
            reused = False
        else:
            reused = kept[1].done()
        try:
            status, plain = await asyncio.shield(kept[1])
        except Exception:
            if self._packed.get(link) is kept:
                self._packed.pop(link)
            raise
        if plain is None:
            if self._packed.get(link) is kept:
                self._packed.pop(link)
            return status, None
        if reused:
            # Kept bytes never outlive an end: whether the link still shows is asked again.
            status, _, _ = await asyncio.to_thread(_shown, item)
            if status != 200:
                return status, None
        while len(self._packed) > PACKED_KEEP:
            oldest = min(self._packed, key=lambda key: self._packed[key][0])
            self._packed.pop(oldest)
        return 200, plain

    async def _answer(self, req: int, link: str) -> None:
        ws = self._ws
        if ws is None:
            return
        item = self.links.get(link)
        headed = False
        try:
            try:
                status, plain = (404, None) if item is None else await self._packed_of(item)
            except Exception:
                log.exception('Public link %s could not be answered', link)
                status, plain = 404, None
            if plain is None:
                headed = True
                await self._send({'type': 'head', 'req': req, 'status': status, 'size': 0})
                return
            headed = True
            await self._send({'type': 'head', 'req': req, 'status': 200, 'size': bundle.sealed_size(len(plain))})
            number = req.to_bytes(4, 'big')
            for piece in bundle.iter_sealed(plain, bundle.unb64(item['key'])):
                for start in range(0, len(piece), FRAME):
                    if req in self._cancelled:
                        return
                    await ws.send(number + piece[start:start + FRAME])
            counted = (item['workspace'], item['artifact'], link)
            self.served[counted] = self.served.get(counted, 0) + 1
        except (OSError, websockets.exceptions.WebSocketException):
            return  # the connection went; run() makes the next one
        except Exception:
            log.exception('Public link %s failed while it was sent', link)
            if not headed:
                with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
                    await self._send({'type': 'head', 'req': req, 'status': 404, 'size': 0})
        finally:
            if self._ws is ws:
                with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
                    await self._send({'type': 'end', 'req': req})


# ── The dashboard server's loop ──

def record_views(batch: dict[tuple, int]) -> dict[tuple, int]:
    """Write bundles served as this device's ``share_views``; the counts that
    cannot be written now, to try again next time."""
    unwritten: dict[tuple, int] = {}
    for counted, count in batch.items():
        workspace, artifact, link = counted
        try:
            links.record_views(workspace, artifact, link, count)
        except (LookupError, ValueError):
            pass  # the Artifact or its workspace was deleted: its views go with it
        except (OSError, sqlite3.Error) as error:
            log.warning('Views of Public link %s wait: %s', link, error)
            unwritten[counted] = count
    return unwritten


def _take(served: dict[tuple, int]) -> dict[tuple, int]:
    """What was served so far, taken out on the event loop, where providers
    count, so nothing counted meanwhile is lost."""
    batch = dict(served)
    served.clear()
    return batch


def _give_back(served: dict[tuple, int], unwritten: dict[tuple, int]) -> None:
    for counted, count in unwritten.items():
        served[counted] = served.get(counted, 0) + count


async def manage(*, tick: float = TICK, views_every: float = VIEWS_EVERY) -> None:
    """Keep a provider for each relay that has links to answer for while this
    process owns the data directory's share connections."""
    global _loop, _wake
    from ..sync_pair_lock import owner
    with owner('share-provider.lock') as acquired:
        if not acquired:
            return
        _loop, _wake = asyncio.get_running_loop(), asyncio.Event()
        providers = _providers
        served: dict[tuple, int] = {}
        recorded = time.monotonic()
        try:
            while True:
                _wake.clear()  # before reading, so a link made during the read wakes the next one
                found = await asyncio.to_thread(wanted)
                for key in list(providers):
                    if key not in found:
                        provider, task = providers.pop(key)
                        presentations.provider_gone(provider)
                        task.cancel()
                for key, items in found.items():
                    if key not in providers or providers[key][1].done():
                        if key in providers:
                            presentations.provider_gone(providers[key][0])
                        provider = Provider(key[0], key[1], served)
                        providers[key] = (provider, asyncio.create_task(provider.run()))
                    await providers[key][0].set_links(items)
                if served and time.monotonic() - recorded >= views_every:
                    batch = _take(served)
                    _give_back(served, await asyncio.to_thread(record_views, batch))
                    recorded = time.monotonic()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(_wake.wait(), tick)
        finally:
            for provider, task in providers.values():
                presentations.provider_gone(provider)
                task.cancel()
            providers.clear()
            _loop = _wake = None
            if served:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(record_views, _take(served))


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
