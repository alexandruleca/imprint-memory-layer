"""The remote host: the device side of browser controllers (ADRs 0510, 0511).

While the dashboard server runs and this device has controllers, or a
pairing QR is valid, it keeps one WebSocket to ``/_remote`` on each relay
they use and announces their key hashes there (``remote_controllers.announced``).
When a browser joins, both send a clear hello, then every frame is sealed
(``remote_crypto``). The browser sends requests and gets answers, as on
the live link (ADR 0251)::

    controller → {"id": …, "op": …, "body": {…}}
    device     → {"id": …, "ok": true, "body": …} | {"id": …, "ok": false, "error": "…"}
               → {"push": "live", "body": report, "at": t}     while it watches
               → {"push": "paired", "controller": {…}}       the person confirmed the pairing
               → {"push": "ended", "reason": "…"}              just before the device ends the join

Right after the hellos the device sends a welcome: ``{"remote": 1, "device":
{name, key_hash}, "controller": {…} | null, "pairing": {id, expires_at} | null}``.

Before it acts on any request the host reads the controller again, so a
revoked or expired controller is refused at once, and checks the request's
permission (``OPS``), that the agent's remote-control switch is on and its
workspace in the controller's scope, and for Allow and Allow always a passkey
assertion over that prompt and that decision. Then it acts through the live
link's own code, naming the controller. The dashboard API stays on loopback:
a controller never reaches it.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import time
from typing import Callable

import websockets
from websockets.asyncio.client import connect as ws_connect

from . import live_link, remote_controllers, remote_crypto, sync_ws
from .sync_crypto import FrameError

log = logging.getLogger(__name__)

TICK = 5.0              # how often the store is read again, unless a change here wakes the host sooner
PAYLOAD_LIMIT = 1 << 20  # what the relay passes in one frame (ADR 0511)
REPLY_ROOM = PAYLOAD_LIMIT - 64 * 1024  # what an answer's body may take of a frame
HELLO_WAIT = 30.0
AT_ONCE = 4             # requests from one controller handled at the same time
RETRY_MAX = 60.0
SEEN_EVERY = 60.0       # how often a controller's last seen is written
# What each request needs of the controller's permissions. ``claim`` is a
# paired device's alone; prompt, cancel, start and push come with Remote
# control 08, 11 and 12.
OPS = {'watch': 'see', 'live': 'see', 'trail': 'see', 'message': 'write', 'answer': 'approve', 'stop': 'stop'}
# Decisions that let a command run: each needs the passkey (ADR 0510's decision 4).
ALLOWING = ('allow', 'allow_always')

_loop: asyncio.AbstractEventLoop | None = None
_wake: asyncio.Event | None = None
_hosts: dict[str, tuple['Host', asyncio.Task]] = {}


class Refused(Exception):
    """A request the host does not carry out, and why, for the controller."""


def wake() -> None:
    """Read the store again now: a pairing, a confirmation or a revocation
    happened in this process. Safe from any thread."""
    loop, event = _loop, _wake
    if loop is not None and event is not None:
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(event.set)


def remote_url(relay: str) -> str:
    return relay.rstrip('/') + '/_remote'


# ── What a controller sees ──────────────────────────────────────

def visible(report: dict, workspaces) -> dict:
    """The Live report as a controller sees it: the agents whose
    remote-control switch is on, in its workspaces, counted again. Fitted to
    one frame, saying how many more there are."""
    agents = [agent for agent in live_link._within(report.get('agents'), frozenset(workspaces))
              if (agent.get('remote_control') or {}).get('on')]
    out = {'now': report.get('now'), 'device': report.get('device'), 'agents': agents,
           'counts': live_link._counts(agents)}
    if len(live_link._compact(out)) > REPLY_ROOM:
        room = REPLY_ROOM - len(live_link._compact({**out, 'agents': [], 'truncated': len(agents)}))
        kept = []
        for agent in agents:
            room -= len(live_link._compact(agent)) + 1
            if room < 0:
                break
            kept.append(agent)
        out['agents'], out['truncated'] = kept, len(agents) - len(kept)
    return out


def _agent(report: dict, controller: dict, agent_id) -> dict:
    if not isinstance(agent_id, str) or not agent_id or len(agent_id) > 200:
        raise Refused('Malformed agent action')
    agent = next((a for a in visible(report, controller['workspaces'])['agents'] if a.get('id') == agent_id), None)
    if agent is None:
        raise Refused('That session is not open to remote control, or not in your workspaces')
    return agent


def _page(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Refused('Malformed trail request')
    return value


# ── One controller's join ───────────────────────────────────────

class Join:
    """One browser joined to this device through the relay: pairing until the
    person confirms it, then a controller."""

    def __init__(self, host: 'Host', conn: int, kind: str, record: str, key_hash: str):
        self.host, self.conn, self.kind, self.record, self.key_hash = host, conn, kind, record, key_hash
        self.session: remote_crypto.Session | None = None
        self.key: bytes | None = None
        self._nonce = remote_crypto.new_nonce()
        self._send_lock = asyncio.Lock()
        self._busy = asyncio.Semaphore(AT_ONCE)
        self._tasks: set[asyncio.Task] = set()
        self._watch: asyncio.Task | None = None
        self._seen = 0.0
        self._own = None
        self._gone = False   # its controller was revoked or expired: the join ends after the answer
        self.opened = time.monotonic()
        self.ended = False
        self._proved = False   # a pairing join, once a sealed frame showed the browser holds the token

    # The relay passes our frames to the browser in order: one lock keeps the
    # cipher's counter and the socket in step.
    async def _send_sealed(self, message: dict) -> None:
        data = json.dumps(message, separators=(',', ':')).encode('utf-8')
        async with self._send_lock:
            if self.ended:
                return
            frame = self.session.cipher.seal(data)
            if len(frame) > PAYLOAD_LIMIT:
                raise Refused('That answer is too large to send')
            await self.host.send_data(self.conn, frame)

    async def start(self) -> None:
        self._own = await asyncio.to_thread(remote_controllers.device_key)
        async with self._send_lock:
            await self.host.send_data(self.conn, remote_crypto.hello(remote_crypto.public_raw(self._own), self._nonce))

    async def received(self, payload: bytes) -> None:
        if self.ended:
            return
        if self.session is None:
            await self._hello(payload)
            return
        try:
            plain = self.session.cipher.open(payload)
        except FrameError:
            await self.end('a frame did not open')
            return
        if self.kind == 'pairing' and not self._proved:
            if not await self._prove():
                return
        try:
            message = json.loads(plain)
        except ValueError:
            return
        if not isinstance(message, dict) or not live_link._an_id(message.get('id')) or \
                not isinstance(message.get('op'), str) or not isinstance(message.get('body', {}), dict):
            return
        task = asyncio.create_task(self._handle(message['id'], message['op'], message.get('body') or {}))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _hello(self, payload: bytes) -> None:
        try:
            key, nonce = remote_crypto.read_hello(payload)
            remote_crypto.load_public(key)
        except remote_crypto.RemoteCryptoError:
            await self.end('the first frame was not a hello', sealed=False)
            return
        token = b''
        if self.kind == 'controller':
            # The relay joined it by the id of this controller's key hash; only that key may speak here.
            if remote_crypto.key_hash(key) != self.key_hash:
                await self.end('that key is not the controller this id names', sealed=False)
                return
        else:
            pairing = await asyncio.to_thread(remote_controllers.pairing_secret, self.key_hash)
            if pairing is None:
                await self.end('this pairing code was used or expired', sealed=False)
                return
            token = pairing['token']
        self.key = key
        self.session = remote_crypto.session(self._own, key, device=True, device_nonce=self._nonce,
                                             controller_nonce=nonce, token=token)
        welcome = {'remote': remote_crypto.VERSION, 'device': self.host.device(), 'controller': None, 'pairing': None}
        if self.kind == 'pairing':
            # The welcome is sealed with the token. The pairing is taken only
            # when a later frame opens, which a browser without the token cannot send.
            state = await asyncio.to_thread(remote_controllers.pairing_state, self.record)
            welcome['pairing'] = {'id': self.record, 'expires_at': state['expires_at']}
        else:
            controller = await asyncio.to_thread(remote_controllers.secret, self.record)
            if controller is None:
                await self.end('this controller was revoked or expired')
                return
            welcome['controller'] = _public(controller)
            await self._mark_seen()
        await self._send_sealed(welcome)

    async def _prove(self) -> bool:
        """Take the pairing now that a frame opened on the token's keys."""
        if not await asyncio.to_thread(remote_controllers.arrive, self.record, self.key, self.session.code):
            await self.end('another browser took this pairing code first')
            return False
        self._proved = True
        return True

    async def _mark_seen(self) -> None:
        if time.monotonic() - self._seen >= SEEN_EVERY:
            self._seen = time.monotonic()
            await asyncio.to_thread(remote_controllers.seen, self.record)

    async def check(self) -> None:
        """At each look at the store: a pairing the person confirmed makes
        this join its controller's; one that ended, or a controller revoked
        or expired, ends the join."""
        if self.ended or self.session is None:
            if self.session is None and time.monotonic() - self.opened > HELLO_WAIT:
                await self.end('no hello came', sealed=False)
            return
        if self.kind == 'pairing':
            state = await asyncio.to_thread(remote_controllers.pairing_state, self.record)
            if state['state'] == 'paired' and state['controller']:
                controller = await asyncio.to_thread(remote_controllers.secret, state['controller'])
                if controller is not None and controller['key'] == self.key:
                    self.kind, self.record = 'controller', state['controller']
                    await self._send_sealed({'push': 'paired', 'controller': _public(controller)})
                    return
            if state['state'] == 'waiting':
                if time.monotonic() - self.opened > HELLO_WAIT:
                    await self.end('the browser did not prove the pairing token')
                return
            if state['state'] == 'arrived' and self._proved:
                return
            await self.end(f"the pairing was {state['state'] if state['state'] != 'paired' else 'given to another browser'}")
            return
        if await asyncio.to_thread(remote_controllers.secret, self.record) is None:
            await self.end('this controller was revoked or expired')

    async def _handle(self, ask: str, op: str, body: dict) -> None:
        async with self._busy:
            try:
                answer = await self._answer(op, body)
            except Refused as error:
                await self._reply({'id': ask, 'ok': False, 'error': str(error)})
            except live_link.LinkError as error:
                await self._reply({'id': ask, 'ok': False, 'error': str(error)})
            except (LookupError, ValueError, PermissionError) as error:
                await self._reply({'id': ask, 'ok': False, 'error': str(error)})
            except Exception:
                log.exception('A remote request failed')
                await self._reply({'id': ask, 'ok': False, 'error': 'This device could not carry that out'})
            else:
                await self._reply({'id': ask, 'ok': True, 'body': answer})
        if self._gone:
            await self.end('this controller was revoked or expired')

    async def _reply(self, message: dict) -> None:
        try:
            await self._send_sealed(message)
        except Refused as error:
            await self._send_sealed({'id': message['id'], 'ok': False, 'error': str(error)})

    async def _controller(self, permission: str | None) -> dict:
        if self.kind != 'controller':
            raise Refused('Confirm the code on the device first')
        controller = await asyncio.to_thread(remote_controllers.secret, self.record)
        if controller is None:
            self._gone = True
            raise Refused('This controller was revoked or expired: pair it again')
        if permission and permission not in controller['permissions']:
            raise Refused(f"This controller may not {permission}: change its permissions on the device's Devices page")
        await self._mark_seen()
        return controller

    async def _answer(self, op: str, body: dict):
        if op == 'whoami':
            return _public(await self._controller(None))
        if op == 'passkey':
            controller = await self._controller(None)
            origin = controller['origin']
            passkey = remote_crypto.registered_passkey(body, controller_hash=controller['key_hash'],
                                                       rp_id=origin.split('://', 1)[1].split(':')[0], origin=origin)
            await asyncio.to_thread(remote_controllers.register_passkey, controller['id'], passkey)
            return {'passkey': True}
        if op not in OPS:
            raise Refused(f'This device does not serve {op[:40]!r} to a controller')
        controller = await self._controller(OPS[op])
        if op == 'watch':
            self._watching(body.get('on') is True)
            return {'watching': self._watch is not None, 'every': live_link.PUSH_EVERY}
        report = await asyncio.to_thread(live_link._report)
        if op == 'live':
            return visible(report, controller['workspaces'])
        agent = _agent(report, controller, body.get('agent'))
        if op == 'trail':
            return await live_link.read_trail(agent, _page(body.get('after')), _page(body.get('before')),
                                              room=REPLY_ROOM)
        if op == 'answer':
            await self._approve(controller, agent, body)
        acted = {key: value for key, value in body.items() if key != 'passkey'}
        return await asyncio.to_thread(live_link.act, agent, op, acted, remote_controllers.label(controller))

    async def _approve(self, controller: dict, agent: dict, body: dict) -> None:
        """Allow and Allow always need the passkey's signature over this
        prompt and this decision, verified against the passkey registered at
        pairing; Deny and answers to questions do not."""
        answer, prompt = body.get('answer'), body.get('prompt')
        decision = answer.get('decision') if isinstance(answer, dict) else None
        if decision not in ALLOWING:
            return
        if not isinstance(prompt, str) or not any(p.get('id') == prompt for p in agent.get('prompts') or []):
            raise Refused('That prompt is no longer waiting')
        passkey = controller['passkey_record']
        if passkey is None:
            raise Refused('This controller has no passkey, so it cannot allow: pair it again')
        challenge = remote_crypto.approval_challenge(self.host.device_hash, prompt, decision)
        try:
            count = remote_crypto.verify_assertion(passkey, body.get('passkey'), challenge)
        except remote_crypto.RemoteCryptoError as error:
            raise Refused(str(error)) from error
        if not await asyncio.to_thread(remote_controllers.passkey_used, controller['id'], count):
            raise Refused('The passkey signed with a count it used before: it may have been copied')

    def _watching(self, on: bool) -> None:
        if on and self._watch is None:
            self._watch = asyncio.create_task(self._push())
        elif not on and self._watch is not None:
            self._watch.cancel()
            self._watch = None

    async def _push(self) -> None:
        while not self.ended:
            controller = await asyncio.to_thread(remote_controllers.secret, self.record)
            if controller is None or 'see' not in controller['permissions']:
                self._watch = None
                if controller is None:
                    await self.end('this controller was revoked or expired')
                return
            report = await asyncio.to_thread(live_link._report)
            await self._send_sealed({'push': 'live', 'body': visible(report, controller['workspaces']),
                                     'at': time.time()})
            await asyncio.sleep(live_link.PUSH_EVERY)

    async def end(self, reason: str, *, sealed: bool = True) -> None:
        """Tell the browser why, when the join is sealed, then ask the relay to
        close it."""
        if self.ended:
            return
        if sealed and self.session is not None:
            with contextlib.suppress(Exception):
                await self._send_sealed({'push': 'ended', 'reason': reason})
        self.ended = True
        self.stop()
        await self.host.close(self.conn)

    def stop(self) -> None:
        self.ended = True
        current = asyncio.current_task()
        if self._watch is not None and self._watch is not current:
            self._watch.cancel()
        for task in list(self._tasks):
            if task is not current:  # the request that ends the join finishes ending it
                task.cancel()


def _public(controller: dict) -> dict:
    """What a controller is told about itself."""
    return {key: controller[key] for key in ('id', 'name', 'permissions', 'workspaces', 'passkey')}


# ── One relay ───────────────────────────────────────────────────

class Host:
    """One WebSocket to one relay's ``/_remote``, kept while some key hash
    must be announced there."""

    def __init__(self, relay: str, device_hash: str):
        self.relay, self.device_hash = relay, device_hash
        self.keys: dict[str, tuple[str, str]] = {}   # key hash → (kind, record)
        self._ids: dict[str, str] = {}                # relay id → key hash
        self._announced: set[str] = set()
        self._ws = None
        self._ws_lock = asyncio.Lock()
        self._sync = asyncio.Lock()
        self.joins: dict[int, Join] = {}
        self.retry = 1.0

    def device(self) -> dict:
        return {'name': socket.gethostname(), 'key_hash': self.device_hash}

    async def set_keys(self, keys: dict[str, tuple[str, str]]) -> None:
        self.keys = keys
        self._ids = {remote_crypto.relay_id(key): key for key in keys}
        await self._announce()
        for join in list(self.joins.values()):
            await join.check()

    async def _control(self, frame: dict) -> None:
        await self._ws.send(json.dumps(frame, separators=(',', ':')))

    async def _announce(self) -> None:
        """Bring what the relay knows in line with the store: withdraw the
        revoked, expired and used, announce the new."""
        async with self._sync:
            if self._ws is None:
                return
            want = set(self.keys)
            gone, new = sorted(self._announced - want), sorted(want - self._announced)
            try:
                async with self._ws_lock:
                    if gone:
                        await self._control({'op': 'withdraw', 'keys': gone})
                    if new:
                        await self._control({'op': 'announce', 'keys': new})
            except (OSError, websockets.exceptions.WebSocketException):
                return
            self._announced = want

    async def send_data(self, conn: int, payload: bytes) -> None:
        ws = self._ws
        if ws is None:
            raise ConnectionError('The relay connection ended')
        async with self._ws_lock:
            await ws.send(conn.to_bytes(4, 'big') + payload)

    async def close(self, conn: int) -> None:
        join = self.joins.pop(conn, None)
        if join is not None:
            join.stop()
        ws = self._ws
        if ws is not None:
            with contextlib.suppress(OSError, websockets.exceptions.WebSocketException):
                async with self._ws_lock:
                    await self._control({'op': 'close', 'conn': conn})

    async def _opened(self, conn, relay_id) -> None:
        key = self._ids.get(relay_id) if isinstance(relay_id, str) else None
        whose = self.keys.get(key) if key else None
        if not isinstance(conn, int) or whose is None:
            # Withdrawn while the browser was joining: nothing here answers for it now.
            if isinstance(conn, int):
                await self.close(conn)
            return
        join = Join(self, conn, whose[0], whose[1], key)
        self.joins[conn] = join
        try:
            await join.start()
        except (OSError, ConnectionError, websockets.exceptions.WebSocketException):
            self.joins.pop(conn, None)

    async def _relay_said(self, message: str) -> None:
        try:
            frame = json.loads(message)
        except ValueError:
            return
        if not isinstance(frame, dict):
            return
        if frame.get('op') == 'open':
            await self._opened(frame.get('conn'), frame.get('id'))
        elif frame.get('op') == 'closed':
            join = self.joins.pop(frame.get('conn'), None)
            if join is not None:
                join.stop()

    async def _data(self, message: bytes) -> None:
        if len(message) < 4:
            return
        join = self.joins.get(int.from_bytes(message[:4], 'big'))
        if join is not None:
            await join.received(message[4:])

    async def run(self) -> None:
        while True:
            socket_ = None
            try:
                # No Origin: the relay answers no web page for a device (ADR 0511). Sealed frames do not compress.
                async with ws_connect(remote_url(self.relay), max_size=PAYLOAD_LIMIT + 1024, max_queue=64,
                                      close_timeout=2, compression=None) as ws:
                    socket_ = ws
                    self._ws, self._announced = ws, set()
                    await self._announce()
                    self.retry = 1.0
                    async for message in ws:
                        if isinstance(message, str):
                            await self._relay_said(message)
                        else:
                            await self._data(message)
            except websockets.exceptions.InvalidStatus as error:
                log.info('The relay %s refused the remote connection: HTTP %s', self.relay,
                         error.response.status_code)
                if error.response.status_code == 404:
                    self.retry = RETRY_MAX  # a relay run with --no-remote
            except (OSError, websockets.exceptions.WebSocketException, TimeoutError) as error:
                log.info('The remote connection to %s ended: %s', self.relay, error)
            except Exception:  # a defect must not end remote control until the next restart
                log.exception('The remote connection to %s failed', self.relay)
            finally:
                self._ws = None
                for join in self.joins.values():
                    join.stop()
                self.joins.clear()
            if sync_ws.relay_restarted(socket_):
                await asyncio.sleep(sync_ws.restart_delay())
                continue
            await asyncio.sleep(self.retry)
            self.retry = min(self.retry * 2, RETRY_MAX)


# ── The hosts of this process ───────────────────────────────────

async def manage(*, tick: float = TICK, wanted: Callable[[], dict] = remote_controllers.announced) -> None:
    """Keep a host for each relay with something to announce, while this
    process owns the data directory's remote connections."""
    global _loop, _wake
    from .sync_pair_lock import owner
    with owner('remote-host.lock') as acquired:
        if not acquired:
            return
        _loop, _wake = asyncio.get_running_loop(), asyncio.Event()
        try:
            while True:
                _wake.clear()  # before reading, so a change during the read wakes the next one
                found = await asyncio.to_thread(_wanted, wanted)
                for relay in list(_hosts):
                    if relay in found:
                        continue
                    host, task = _hosts[relay]
                    if host.joins and not task.done():
                        # Nothing to announce, but a browser is still joined: one waiting
                        # for the person to confirm its code, or a controller just
                        # revoked, which hears why before its join ends.
                        await host.set_keys({})
                        continue
                    del _hosts[relay]
                    task.cancel()
                    for join in host.joins.values():
                        join.stop()
                if found:
                    device = await asyncio.to_thread(remote_controllers.device_hash)
                for relay, keys in found.items():
                    if relay not in _hosts or _hosts[relay][1].done():
                        host = Host(relay, device)
                        _hosts[relay] = (host, asyncio.create_task(host.run()))
                    await _hosts[relay][0].set_keys(keys)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(_wake.wait(), tick)
        finally:
            for host, task in _hosts.values():
                task.cancel()
                for join in host.joins.values():
                    join.stop()
            _hosts.clear()
            _loop = _wake = None


def _wanted(wanted: Callable[[], dict]) -> dict:
    # No store yet means no controller and no pairing: reading must not make one.
    if not remote_controllers.path().exists():
        return {}
    return wanted()


async def run() -> None:
    """Take the remote connections over when another owner of this data
    directory exits."""
    while True:
        try:
            await manage()
        except asyncio.CancelledError:
            raise
        except Exception:  # a defect here must not end remote control until the next restart
            log.exception('The remote host stopped; starting it again')
        await asyncio.sleep(5)
