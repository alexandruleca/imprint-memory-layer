"""Presentations on the person's device (ADR 0418; the contract is
docs/public-link-channels.md).

The dashboard presents a live Public link through its own server: it posts
plain batches of the page's events, which this module seals under the
link's key (``present_seal``) and sends over the share provider's
``/_share`` connection that announced the link, and it reads the relay's
answers (a visitor waits for a key batch, how many follow) as an event
stream. A link has at most one Presentation; a new one replaces it.

A Presentation ends when the person stops it, when the dashboard is gone,
and when its link ends. The dashboard is there while it reads the event
stream, and for 30 seconds after the stream closes or after its last post
(it posts at least every 10 seconds, an empty batch when nothing changed):
a browser slows the timers of a tab hidden for minutes, such as while the
person shows their slides, so posts alone could miss the 30 seconds, but a
closed tab closes its stream at once. Its link ends at its expiry, when the
provider reads it revoked (it keeps answering a revoked link with 410 for a
day, so it does not withdraw it yet), when the provider withdraws it, or
when the relay says its operator took it down. Everything here runs on the
dashboard server's event loop, beside the share provider.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time

import websockets

from . import present_seal, visitor_comments
from .bundle import unb64

log = logging.getLogger(__name__)

# A Presentation ends this long after the dashboard's last sign: its last
# post, or its last event stream closing.
IDLE = 30.0
# What one listener of a Presentation's events may hold before it is let go.
LISTENER_QUEUE = 256

STOPPED, LINK_ENDED, PRESENTER_GONE = 'stopped', 'link-ended', 'presenter-gone'


class Refused(Exception):
    """The link cannot be presented now, or is not being presented: 409."""


_presentations: dict[str, 'Presentation'] = {}
_loop: asyncio.AbstractEventLoop | None = None
# Sends that outlive the call that started them; the loop keeps only weak
# references to tasks.
_background: set[asyncio.Task] = set()


def _later(coroutine) -> None:
    task = asyncio.ensure_future(coroutine)
    _background.add(task)
    task.add_done_callback(_background.discard)


class Presentation:
    """One link's Presentation: its sealing, the provider that carries it,
    and the dashboard's listeners."""

    def __init__(self, item: dict, provider):
        self.link, self.artifact, self.workspace = item['link'], item['artifact'], item['workspace']
        self.proof = item['proof']
        # Wall-clock time; a link's expiry never changes.
        self.expires = item.get('expires_at', math.inf)
        self.provider = provider
        self.sealer = present_seal.Sealer(unb64(item['key']), self.link)
        # The dashboard's last sign while no event stream is open: a post,
        # or its last stream closing (monotonic).
        self.seen = time.monotonic()
        # The event streams open now (listen/unlisten); while there is one,
        # the Presentation does not end for want of posts.
        self.streams: set[asyncio.Queue] = set()
        self._quiet = asyncio.Event()  # set when the last stream closes
        self.lock = asyncio.Lock()
        self.listeners: set[asyncio.Queue] = set()
        self.count: int | None = None
        self.ended: str | None = None
        # The connection the relay heard this Presentation's present on.
        self.socket = None
        self._idle: asyncio.Task | None = None
        self._checking = False

    @property
    def session(self) -> str:
        return self.sealer.session.hex()

    def emit(self, event: dict) -> None:
        """Hand an event to every listener; one that holds too many is let
        go, and the dashboard opens the stream again."""
        for queue in list(self.listeners):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self.listeners.discard(queue)
                with contextlib.suppress(asyncio.QueueFull):
                    queue.get_nowait()
                    queue.put_nowait(None)

    async def present(self) -> None:
        """Tell the relay over the provider's connection; the next batch
        the dashboard sends is a key batch, or a snapshot is asked for."""
        ws = self.provider._ws
        self.socket = ws
        if ws is None:
            return  # the provider's next connection presents it (connected)
        with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
            await self.provider._send({'type': 'present', 'link': self.link})

    async def send(self, key: bool, events: list) -> None:
        """Seal one batch and send its pieces in order. Pieces that cannot
        go out now are dropped: their counters are spent, so no nonce
        repeats, and the relay's visitors follow from the next key batch."""
        async with self.lock:
            if self.ended:
                return
            pieces = await asyncio.to_thread(
                lambda: self.sealer.seal_deflated(present_seal.deflate({'events': events})))
            ws = self.provider._ws
            if ws is None or ws is not self.socket:
                return
            for at, piece in enumerate(pieces):
                if self.ended or self.provider._ws is not ws:
                    return
                try:
                    await self.provider._send({'type': 'frame', 'link': self.link, 'key': key and at == 0,
                                               'more': at < len(pieces) - 1, 'data': piece})
                except (OSError, websockets.exceptions.WebSocketException):
                    return

    def end(self, reason: str, *, tell_relay: bool = True) -> None:
        """End the Presentation: its listeners get ``end`` and the relay a
        stop with the reason visitors are told."""
        if self.ended:
            return
        self.ended = reason
        if _presentations.get(self.link) is self:
            _presentations.pop(self.link)
        if self._idle is not None and self._idle is not asyncio.current_task():
            self._idle.cancel()
        self.emit({'type': 'end', 'reason': reason})
        for queue in list(self.listeners):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)
        self.listeners.clear()
        ws = self.provider._ws
        if tell_relay and ws is not None and ws is self.socket:
            _later(self._stop(ws, reason))

    async def _stop(self, ws, reason: str) -> None:
        # After a send still waiting for the lock, so the stop comes last.
        async with self.lock:
            if self.provider._ws is ws:
                with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
                    await self.provider._send({'type': 'stop', 'link': self.link, 'reason': reason})

    async def _watch(self) -> None:
        """End the Presentation at its link's expiry, or IDLE seconds after
        the dashboard's last sign while none of its event streams is open:
        its tab closed or lost this server."""
        while not self.ended:
            over = self.expires - time.time()
            if over <= 0:
                self.end(LINK_ENDED)
                return
            if self.streams:
                self._quiet.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._quiet.wait(), over)
                continue
            left = self.seen + IDLE - time.monotonic()
            if left <= 0:
                self.end(PRESENTER_GONE)
                return
            await asyncio.sleep(min(left, over))

    async def _check(self, item: dict) -> None:
        """End the Presentation when its link no longer shows its Version."""
        from . import share_provider
        if self._checking:
            return
        self._checking = True
        try:
            status, _, _ = await asyncio.to_thread(share_provider._shown, item)
        finally:
            self._checking = False
        if status != 200:
            self.end(LINK_ENDED)


# ── The dashboard's side (presentations_api) ──

def _announcing(link: str):
    from . import share_provider
    return share_provider.announcing(link)


async def start(artifact: str, link: str) -> str:
    """Present a live link that a relay connection announced; the session
    in hex. A Presentation of the link already running is replaced."""
    global _loop
    from . import demos, share_provider
    provider = _announcing(link)
    if provider is None:
        raise Refused('No relay connection announced this link')
    item = provider.links[link]
    if item['artifact'] != artifact:
        raise LookupError(f'{artifact} has no Public link {link}')
    status, state, shown = await asyncio.to_thread(share_provider._shown, item)
    if status != 200:
        raise Refused('This link has ended')
    version = next((version for version in state['versions'] if version['id'] == shown['version']), None)
    if version is not None and version.get('kind') == demos.KIND:
        # Its player replays at its own origin, which a presented page has not (ADR 0419).
        raise Refused('A Demo replays a Presentation; it is not presented itself')
    if _announcing(link) is not provider:
        raise Refused('No relay connection announced this link')
    _loop = asyncio.get_running_loop()
    old = _presentations.get(link)
    if old is not None:
        # The new present starts the relay's stream over: no stop between.
        old.end(STOPPED, tell_relay=False)
    presentation = Presentation(item, provider)
    _presentations[link] = presentation
    presentation._idle = asyncio.create_task(presentation._watch())
    await presentation.present()
    return presentation.session


def _running(artifact: str, link: str) -> Presentation:
    presentation = _presentations.get(link)
    if presentation is None or presentation.artifact != artifact:
        raise Refused('This link is not being presented')
    return presentation


async def post(artifact: str, link: str, key: bool, events: list) -> None:
    """Take one batch from the dashboard: sent sealed, or, empty, only a
    sign the dashboard is still there."""
    presentation = _running(artifact, link)
    presentation.seen = time.monotonic()
    if link not in presentation.provider.links:
        presentation.end(LINK_ENDED, tell_relay=False)
        raise Refused('This link has ended')
    if events:
        await presentation.send(key, events)


def stop(artifact: str, link: str) -> None:
    presentation = _presentations.get(link)
    if presentation is not None and presentation.artifact == artifact:
        presentation.end(STOPPED)


def listen(artifact: str, link: str) -> tuple[Presentation, asyncio.Queue]:
    """A queue of the Presentation's events for one reader of its stream,
    starting with the visitors' count when the relay gave one; None in it
    marks the end. Until unlisten, the Presentation does not end for want
    of posts."""
    presentation = _running(artifact, link)
    queue: asyncio.Queue = asyncio.Queue(LISTENER_QUEUE)
    if presentation.count is not None:
        queue.put_nowait({'type': 'visitors', 'count': presentation.count})
    presentation.listeners.add(queue)
    presentation.streams.add(queue)
    return presentation, queue


def unlisten(presentation: Presentation, queue: asyncio.Queue) -> None:
    """The stream reading ``queue`` closed; once none is left, the
    Presentation ends IDLE seconds later unless a post comes."""
    presentation.listeners.discard(queue)
    if queue in presentation.streams:
        presentation.streams.discard(queue)
        if not presentation.streams:
            presentation.seen = time.monotonic()
            presentation._quiet.set()


# ── The share provider's side ──

def relay_said(provider, frame: dict) -> bool:
    """Take the relay's snapshot, visitors or ended message for a link
    this provider presents; whether ``frame`` was one."""
    kind = frame.get('type')
    if kind not in ('snapshot', 'visitors', 'ended'):
        return False
    presentation = _presentations.get(frame.get('link'))
    if presentation is None or presentation.provider is not provider:
        return True
    if kind == 'snapshot':
        presentation.emit({'type': 'snapshot'})
    elif kind == 'visitors':
        count = frame.get('count')
        if type(count) is int and count >= 0:
            presentation.count = count
            presentation.emit({'type': 'visitors', 'count': count})
    else:
        presentation.end(LINK_ENDED)  # the operator took the link down
    return True


async def connected(provider) -> None:
    """The provider's new connection announced its links: present again
    what it presents, and ask the dashboard for a key batch."""
    for presentation in list(_presentations.values()):
        if presentation.provider is provider and presentation.link in provider.links:
            await presentation.present()
            presentation.emit({'type': 'snapshot'})


def links_read(provider) -> None:
    """The provider read its links again, as it does when one is revoked
    here and at least every TICK: end the Presentations of those that ended
    and are still announced, for the 410 their visitors get; the relay tells
    their followers the link ended. Those it no longer has are withdrawn
    next (withdrawing)."""
    for presentation in list(_presentations.values()):
        item = provider.links.get(presentation.link)
        if presentation.provider is provider and item is not None:
            _later(presentation._check(item))


def withdrawing(provider, proofs) -> None:
    """The provider is about to withdraw these proofs: their links ended.
    The relay ends their Presentations at the withdraw, and takes nothing
    more for them after it."""
    gone = set(proofs)
    for presentation in list(_presentations.values()):
        if presentation.provider is provider and presentation.proof in gone:
            presentation.end(LINK_ENDED, tell_relay=False)


def provider_gone(provider) -> None:
    """The provider stopped: no relay answers for its links here now."""
    for presentation in list(_presentations.values()):
        if presentation.provider is provider:
            presentation.end(LINK_ENDED, tell_relay=False)


def visitor_commented(link: str, comment: str) -> None:
    """A visitor Comment for a presented link was stored: the dashboard
    reads the Version's Comments again. Safe from any thread."""
    loop = _loop
    if loop is None:
        return

    def tell() -> None:
        presentation = _presentations.get(link)
        if presentation is not None:
            presentation.emit({'type': 'comment', 'id': comment})

    with contextlib.suppress(RuntimeError):  # the loop closed meanwhile
        loop.call_soon_threadsafe(tell)


# A visitor's Comment stored through a presented link shows on the
# presenter's dashboard at once (ADRs 0417 and 0418).
visitor_comments.on_stored(visitor_commented)


__all__ = ['IDLE', 'Refused', 'start', 'post', 'stop', 'listen', 'unlisten', 'relay_said', 'connected',
           'links_read', 'withdrawing', 'provider_gone', 'visitor_commented']
