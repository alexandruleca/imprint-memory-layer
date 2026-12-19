"""A live link between paired devices (ADR 0251).

The dashboard server keeps one encrypted relay room open with each paired
device it both sends to and receives from. Over it a device pushes its Live
report every 3 seconds while the other one watches, and answers requests
(``live``, ``watch``, ``trail`` for an agent's conversation, ``claim`` for a
Dispatched session's claim, and the work of a satellite in ADR 0510).
Nothing of a report is stored: links, reports and their state live in this process.

The room and the key come from the pair: the room id is an HMAC of the
pair's room keyed by its secret, and the sync handshake (``sync_ws._accept``
and ``_join``) runs on the secret as its PIN, the lower fingerprint
providing. After it, sealed JSON frames::

    provider → {"live": V, "min": M, "name": …, "pairs": P, "claims": true, "device": {fingerprint, …}}
    consumer → {"live": V, "min": M, "name": …, "pairs": P, "claims": true}
               or  {"refused": "version", "live": V, "min": M}
    either   → {"id": …, "op": …, "body": {…}}                  a request
             → {"id": …, "ok": true, "body": …}                 its answer
             → {"id": …, "ok": true, "more": true, "body": …}   one part of a Chat reply
             → {"cancel": …}                                    stop writing that reply
             → {"id": …, "ok": false, "error": "…"}             its refusal
             → {"push": "live", "body": report, "at": t}        while watched
             → {"pairs": P}                                     its pairs changed
             → {"refused": "…"}                                 a frame it would not read

``claims`` says the device answers ``claim``; an older release leaves it out.
A satellite adds ``satellite: true``; a home device names its ops in ``serves``.

``P`` is ``{"sends": [pair id, …], "receives": [pair id, …]}``: the active,
enabled pairs with the other device that send from this one and that bring
to it. A device shows the agents of a workspace only through a pair it
sends by that the other one receives by, and keeps only those of a
workspace it receives by a pair the other one sends by, so a pause on
either device hides that pair's workspace on both (ADR 0251).

A frame over ``FRAME_LIMIT`` is opened (each direction counts its frames)
and refused; the link stays. One over ``SOCKET_LIMIT`` closes it. A frame
this device cannot read is refused too and the link stays: not a JSON
object, a request or answer without an id of 1 to 64 characters, an answer
whose ``ok`` is not a boolean, malformed pairs, an unknown kind. A frame
that fails to open (altered, dropped or replayed) ends the link.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import hashlib
import hmac
import json
import random
import secrets
import socket
import sqlite3
import sys
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import websockets
from websockets.asyncio.client import connect as ws_connect

from . import chat_replies, satellite, sync_ws
from .sync_crypto import FrameError

VERSION = 1              # the live protocol this release speaks
MIN_VERSION = 1          # the oldest one it still speaks
PUSH_EVERY = 3.0         # seconds between Live reports while the other device watches
FRAME_LIMIT = 4 << 20    # what one frame may carry; a larger one is refused and the link stays
SOCKET_LIMIT = 2 * FRAME_LIMIT + 4096  # past this the WebSocket closes the link
REQUEST_TIMEOUT = 10.0
HELLO_WAIT = 30.0        # for the other device's live hello, once the key exchange is done
AT_ONCE = 8              # requests from one device handled at the same time
STREAMS = 2              # Chat replies have their own slots
HOME_OPS = ('search', 'recall', 'chat', 'ingest', 'notes_assist')
BACKOFF = (1, 2, 5, 10, 30, 60)
OUTDATED_WAIT = 600.0    # before trying a device that speaks no common version again
TICK = 2.0               # how often the pairs are read again
PAIRS_LIMIT = 256        # pair ids one side may name in a hello or a pairs frame
WATCH_LEASE = 15.0       # how long one want() keeps the other devices watched
_STATES = ('needs_answer', 'waiting', 'working', 'idle')


class LinkError(Exception):
    """A request that got no answer, or the other device's refusal, in words."""


class Outdated(sync_ws.HandshakeError):
    """The two devices speak no common live protocol version."""


class FrameTooLarge(LinkError):
    pass


class Refused(LinkError):
    """The other device answered, refusing or failing what was asked: its
    reason, not a link that is down."""


# ── Which devices get a link ─────────────────────────────────────

@dataclass(frozen=True)
class Plan:
    """Where and how to meet one paired device. A change restarts its link."""

    fingerprint: str
    room: str
    secret: str
    relay: str
    provider: bool
    hostname: str


@dataclass(frozen=True)
class Scope:
    """This device's active, enabled pairs with one device: by pair id, the
    workspace each sends from here and the one each brings from there. A
    change is told to the other device; the link stays."""

    sends: tuple[tuple[str, str], ...] = ()     # (pair id, this device's workspace)
    receives: tuple[tuple[str, str], ...] = ()  # (pair id, the other device's workspace)
    answers: frozenset[str] = frozenset()      # local grants on sending pairs
    receive_only: tuple[tuple[str, str], ...] = ()  # local names absent from sends, never advertised

    def told(self) -> dict:
        """What the other device hears of it: the ids only."""
        return {'sends': sorted(pair for pair, _ in self.sends), 'receives': sorted(pair for pair, _ in self.receives),
                'answers': sorted(self.answers)}


def _their_pairs(value) -> dict | None:
    """The other device's ``P``, or None when it is malformed."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key in ('sends', 'receives', 'answers'):
        ids = value.get(key, [] if key == 'answers' else None)
        if (not isinstance(ids, list) or len(ids) > PAIRS_LIMIT
                or not all(isinstance(pair, str) and 0 < len(pair) <= 64 for pair in ids)):
            return None
        out[key] = frozenset(ids)
    return out


def room_for(pair: dict) -> str:
    """The live room of a pair: unrelated to its sync room for the relay."""
    digest = hmac.new(pair['secret'].encode(), b'imprint-live/1 ' + pair['room'].encode(), hashlib.sha256)
    return 'live_' + digest.hexdigest()[:32]


def plans(records: list[dict], me: str) -> dict[str, tuple[Plan, Scope]]:
    """The links this device keeps, by the peer's fingerprint, each with its
    active, enabled pairs with that device.

    The room is the lowest-id active pair's with that device, so both devices
    pick the same one whatever either paused. A link needs this device to
    send to that device and receive from it through active, enabled pairs:
    the other device then wants one too. A device paired only one way, paused
    or forgotten gets none. What crosses it is narrowed further to the pairs
    the other device has on as well (``Link.workspaces``).
    """
    by_peer: dict[str, list[dict]] = {}
    for record in records:
        by_peer.setdefault(record['peer']['fingerprint'], []).append(record)
    found = {}
    for fingerprint, records_ in by_peer.items():
        if fingerprint == me:
            continue
        active = sorted((r for r in records_ if r.get('state') == 'active'), key=lambda r: r['id'])
        enabled = [(r, sync_ws.SyncPolicy.parse(r['direction'])) for r in active if r.get('enabled') is True]
        scope = Scope(tuple((r['id'], r['workspace']) for r, policy in enabled if policy.send),
                      tuple((r['id'], r['remote_workspace']) for r, policy in enabled if policy.receive),
                      frozenset(r['id'] for r, policy in enabled if policy.send and r.get('lets_peer_answer') is True),
                      tuple((r['id'], r['workspace']) for r, policy in enabled if policy.receive and not policy.send))
        if not scope.sends or not scope.receives:
            continue
        first = active[0]
        found[fingerprint] = (Plan(fingerprint, room_for(first), first['secret'], first['relay'], me < fingerprint,
                                   sync_ws._printable(first['peer'].get('hostname') or fingerprint, 128)), scope)
    return found


def shared(report: dict, workspaces: frozenset) -> dict:
    """What this device's Live report shows a paired device: the agents in
    the workspaces it shares with it, counted again. Never the Board holders
    of other devices, prompts of sessions Live does not show, or today's
    totals, which count every workspace."""
    agents = _within(report.get('agents'), workspaces)
    out = {'now': report.get('now'), 'device': report.get('device'), 'agents': agents, 'counts': _counts(agents)}
    # Hundreds of agents may outgrow a frame: show the first ones and say how many more.
    if len(_compact(out)) > FRAME_LIMIT - 1024:
        room = FRAME_LIMIT - 1024 - len(_compact({**out, 'agents': [], 'truncated': len(agents)}))
        kept = []
        for one in agents:
            room -= len(_compact(one)) + 1
            if room < 0:
                break
            kept.append(one)
        out['agents'], out['truncated'] = kept, len(agents) - len(kept)
    return out


def _within(agents, workspaces: frozenset) -> list:
    return [a for a in agents or [] if isinstance(a, dict) and isinstance(a.get('workspace'), str)
            and a['workspace'] in workspaces]


def _an_id(value) -> bool:
    """A request's or an answer's id as the other device may send it."""
    return isinstance(value, str) and 0 < len(value) <= 64


def _counts(agents: list) -> dict:
    return {state: sum(1 for a in agents if a.get('state') == state) for state in _STATES}


def _compact(value) -> str:
    return json.dumps(value, separators=(',', ':'))


def _report() -> dict:
    from . import agents_live
    return agents_live.live()


# ── Requests ─────────────────────────────────────────────────────

Handler = Callable[['Link', dict], Awaitable[object]]
HANDLERS: dict[str, Handler] = {}


def handler(op: str):
    """Register what this device answers to ``op`` from a linked device."""
    def register(fn: Handler) -> Handler:
        HANDLERS[op] = fn
        return fn
    return register


@handler('watch')
async def _watch(link: 'Link', body: dict):
    """``{on}``: push this device's report every PUSH_EVERY seconds, or stop."""
    link.watched_on(body.get('on') is True)
    return {'watching': link.watched, 'every': PUSH_EVERY}


@handler('live')
async def _live(link: 'Link', body: dict):
    """This device's report now, as a push would carry it."""
    return await link._read_report()


@handler('claim')
async def _claim(link: 'Link', body: dict):
    """``{pair, task, records}``: the other device claimed a Task for a
    Dispatched session. Store its records of that Task, then answer with this
    device's: a claim made here before is among them, and one made here
    afterwards finds the other device's. With them come those of its Blockers."""
    return await asyncio.to_thread(_take_claim, link, body)


def _remember_satellite(fingerprint: str, is_satellite: bool) -> None:
    """Write what a live hello said, satellite or not, into this device's
    records of every pair with that device, as a paired handshake would, so
    the Dispatcher in any process leaves a satellite out before its first
    sync completes (ADR 0509)."""
    from . import sync_pairs
    try:
        for record in sync_pairs.pairs():
            if record['peer']['fingerprint'] == fingerprint and record.get('peer_satellite', False) is not is_satellite:
                sync_pairs.update(record['id'], peer_satellite=is_satellite)
    except (sqlite3.Error, OSError, ValueError) as error:  # the link still knows; the next hello or sync writes it
        print(f'[imprint] live link could not record whether {fingerprint[:8]} is a satellite: {error}',
              file=sys.stderr, flush=True)


def _take_claim(link: 'Link', body: dict) -> dict:
    from . import config
    from .tasks import travel
    if satellite.enabled():  # it runs no agents, so it holds no claim to weigh (ADR 0509)
        raise LinkError('A satellite takes no claims')
    record = _claim_pair(link, body.get('pair'))
    if record is None:
        raise LinkError('That pairing is no longer active')
    workspace, task = record['workspace'], body.get('task')
    if workspace not in config.get_known_workspaces():
        raise LinkError('That workspace no longer exists')
    try:
        travel.store(task, body.get('records'), workspace)
    except ValueError as error:
        raise LinkError(str(error)) from error
    records = travel.records(task, workspace, blockers=True)
    if _claim_pair(link, body.get('pair')) is None:  # paused while this was stored and read
        raise LinkError('That pairing is no longer active')
    return {'records': records}


def _claim_pair(link: 'Link', pair_id) -> dict | None:
    """This device's record of a pair that carries claims on ``link`` now:
    active, enabled and both ways on both devices. Read again at the point of
    use: a pause here counts before the link has told the other device."""
    from . import sync_pairs
    theirs = link.theirs
    if theirs is None or not isinstance(pair_id, str) or pair_id not in theirs['sends'] & theirs['receives']:
        return None
    try:
        record = sync_pairs.get(pair_id)
    except ValueError:
        return None
    policy = sync_ws.SyncPolicy.parse(record['direction'])
    if (record['state'] == 'active' and record.get('enabled') is True and policy.send and policy.receive
            and record['peer']['fingerprint'] == link.plan.fingerprint):
        return record
    return None


def _trail_page(value) -> int | None:
    """A conversation page offset from a trail request, or None when absent."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise LinkError('malformed trail request')
    return value


# Carried on a trail answer until ``_send_scoped`` checks it under the send lock,
# then stripped before the frame is written (never on the wire).
_TRAIL_WORKSPACE = '_workspace'


@handler('trail')
async def _trail(link: 'Link', body: dict):
    """``{agent, after?, before?}``: one page of an agent's conversation on this
    device, as its own panel reads it (ADR 0244), only when the agent is shared
    with the other device (ADR 0251). A hosted session uses this device's
    hosted record reader (ADR 0278), not a terminal transcript."""
    from . import agent_activity, agents_live
    agent_id = body.get('agent')
    if not isinstance(agent_id, str) or not agent_id or len(agent_id) > 200:
        raise LinkError('malformed trail request')
    after, before = _trail_page(body.get('after')), _trail_page(body.get('before'))
    report = await link._read_report()
    agents = report.get('agents') if isinstance(report, dict) else None
    agent = next((a for a in agents or [] if isinstance(a, dict) and a.get('id') == agent_id), None)
    if agent is None or not link.shares(agent):
        raise LinkError('That agent is not shared with this device')
    try:
        if agent_activity.is_hosted(agent):
            page = await asyncio.to_thread(_hosted_trail, agent_id, after, before)
        else:
            page = await asyncio.to_thread(agents_live.conversation, agent_id, after=after, before=before)
            page = _fitted(page, polling=after is not None)
    except OSError as error:
        raise LinkError(f'Its transcript could not be read: {error}') from error
    except LookupError as error:
        raise LinkError('That agent is not shared with this device') from error
    return {_TRAIL_WORKSPACE: agent.get('workspace'), **page}


@handler('search')
async def _search(link: 'Link', body: dict):
    from . import live_home
    return await asyncio.to_thread(live_home.search, body)


@handler('recall')
async def _recall(link: 'Link', body: dict):
    from . import live_home
    return await asyncio.to_thread(live_home.recall, body)


@handler('notes_assist')
async def _notes_assist(link: 'Link', body: dict):
    from . import live_home
    return await asyncio.to_thread(live_home.notes_assist, body)


@handler('ingest')
async def _ingest(link: 'Link', body: dict):
    from . import live_home
    channel, workspace = link._channel, body['workspace']

    def check():
        # A link can send and receive through two different one-way pairs.
        # A write needs one pair still active both ways, as a claim does.
        for pair, here in link.scope.sends:
            if here == workspace and any(p == pair for p, _ in link.scope.receives):
                record = _claim_pair(link, pair)
                if record and record['workspace'] == workspace and link.online and link._channel is channel:
                    return
        raise LinkError('Ingest needs an active two-way pair for this workspace')

    return await asyncio.to_thread(live_home.ingest, body, check)


@handler('chat')
async def _chat(link: 'Link', body: dict):
    from . import live_home
    return live_home.chat(body)


def _chat_parts(part: dict):
    """Bound even a single large model delta after JSON escapes non-ASCII text."""
    text = part.get('text')
    # One Unicode character can take two six-byte escapes. Leave room for
    # the envelope and keep long writes short enough for interleaved Live.
    size = min(65536, max(1, (FRAME_LIMIT - 1024) // 12))
    if not text or len(text) <= size:
        yield part
    else:
        for start in range(0, len(text), size):
            yield {**part, 'text': text[start:start + size]}


def _act(link: 'Link', channel, agent: dict, op: str, body: dict) -> dict:
    from . import agent_messages, config, permission_prompts, sync_pairs

    # Scope is advertised asynchronously. Re-read the local records at the
    # point of use so an in-flight request cannot rely on stale local consent.
    current = plans(sync_pairs.pairs(), link.identity['fingerprint']).get(link.plan.fingerprint)
    theirs = link.theirs
    if not link.online or link._channel is not channel or theirs is None or current is None or current[0] != link.plan:
        raise LinkError('That pairing is no longer active')
    scope = current[1]
    workspace = agent['workspace']
    if not any(pair in theirs['receives'] and pair in scope.answers and here == workspace for pair, here in scope.sends):
        raise LinkError(f"{socket.gethostname()} doesn't let {link.plan.hostname} answer its agents in this workspace")

    source = link.plan.hostname
    agent_id = agent['id']
    if op == 'answer':
        prompt = body.get('prompt')
        if not isinstance(prompt, str) or not any(p['id'] == prompt for p in agent.get('prompts', [])):
            raise LinkError('That prompt is no longer pending for this shared agent')
        return permission_prompts.answer(config.get_data_dir(), prompt, body.get('answer'),
                                         remote_device=source, remote_agent=agent_id)
    if op == 'message':
        text = body.get('text')
        if not isinstance(text, str):
            raise LinkError('Write a message first')
        if agent.get('hosted'):
            from . import hosted
            session = hosted.get(agent_id)
            if session.workspace != workspace:
                raise LinkError('That agent is not shared with this device')
            message = session.send(text, remote_device=source)
            task = agent_messages.copy_to_task(agent['board_session'], workspace, message['text'])
            return {'message': {**message, 'state': 'waiting' if message['state'] == 'waiting' else 'delivered',
                                'via': None, 'delivered_at': None, 'note': None, 'task': task}}
        board_session = agent_messages.board_session_of(agent_id)
        if board_session is None:
            raise LinkError("That agent's session has ended on this device")
        return {'message': agent_messages.send(board_session, text, remote_device=source, expected_workspace=workspace)}

    from .dispatch import dispatched, store
    run_id = (agent.get('dispatched') or {}).get('run')
    if not run_id or body.get('run') != run_id:
        raise LinkError('That Dispatched run does not belong to this shared agent')
    run = store.get(run_id)
    if run is None or run['workspace'] != workspace:
        raise LinkError('That Dispatched run is not shared with this device')
    dispatched.request_stop(run_id, reason=store.REMOTE_STOP_PREFIX + source)
    return {'stopped': True}


@handler('answer')
async def _answer(link: 'Link', body: dict):
    return await _remote_action(link, 'answer', body)


@handler('message')
async def _message(link: 'Link', body: dict):
    return await _remote_action(link, 'message', body)


@handler('stop')
async def _stop(link: 'Link', body: dict):
    return await _remote_action(link, 'stop', body)


async def _remote_action(link: 'Link', op: str, body: dict):
    channel = link._channel
    agent_id = body.get('agent')
    if not isinstance(agent_id, str) or not agent_id or len(agent_id) > 200:
        raise LinkError('Malformed agent action')
    report = await link._read_report()
    agent = next((a for a in report.get('agents') or [] if a.get('id') == agent_id), None)
    if agent is None or not link.shares(agent):
        raise LinkError('That agent is not shared with this device')
    try:
        return await asyncio.to_thread(_act, link, channel, agent, op, body)
    except (LookupError, ValueError) as error:
        raise LinkError(str(error)) from error


def _hosted_trail(agent_id: str, after: int | None, before: int | None) -> dict:
    """One page of a hosted session's record in the trail panel's shape."""
    from . import hosted
    if before is not None:
        # Hosted records have no earlier-page walk; the panel only polls forward.
        return {'client': 'cursor', 'entries': [], 'start': before, 'next': before,
                'size': before, 'more_before': False, 'messages': [], 'transcript': True}
    part = hosted.conversation(agent_id, after=after or 0)
    version = int(part.get('version') or 0)
    page = {'client': 'cursor', 'entries': list(part.get('entries') or []),
            'start': after or 0, 'next': version, 'size': version, 'more_before': False,
            'messages': [], 'transcript': True}
    return _fitted(page, polling=True, versions=True)


TRAIL_ROOM = FRAME_LIMIT - 64 * 1024  # what one trail page may take of its answer's frame


def _trail_mark(entry: dict) -> int:
    """Where a trail entry sits for paging: a transcript line's byte offset, or
    a hosted entry's version (then its order ``n``)."""
    entry_id = entry.get('id') if isinstance(entry, dict) else None
    if isinstance(entry_id, str) and ':' in entry_id:
        try:
            return int(entry_id.split(':', 1)[0])
        except ValueError:
            pass
    for key in ('v', 'n'):
        value = entry.get(key) if isinstance(entry, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return 0


def _fitted(page: dict, *, polling: bool, room: int | None = None, versions: bool = False) -> dict:
    """A trail page that fits one frame. The reader takes up to 4 MiB of
    transcript and a frame escapes what is not ASCII, so a page of long
    non-ASCII prose can outgrow it. A poll then keeps its first lines and
    ``next`` points at the rest, which the next poll reads; the tail or an
    earlier part keeps its last lines and ``start`` points before them, so
    loading earlier reaches the rest. A line's entries stay together.

    ``versions``: a hosted record's page (ADR 0278), polled for what changed
    after a version. Its entries come in conversation order, but an entry
    rewritten in place (a reply being written, a tool call that ends) keeps
    its place and takes a new version, so versions do not follow that order.
    The page keeps its lowest versions that fit and ``next`` is the last
    version kept: the next poll gets every version after it.

    The person's messages to the agent come first, held to a quarter of the
    room (``_messages_fitted``), so the entries always have the rest."""
    room = TRAIL_ROOM if room is None else room
    page = _messages_fitted(page, room // MESSAGES_SHARE)
    entries = page.get('entries') or []
    sizes = [len(_compact(entry)) + 1 for entry in entries]
    used = len(_compact({**page, 'entries': []}))
    if used + sum(sizes) <= room or not entries:
        return page
    if versions:
        for over in sorted(range(len(entries)), key=lambda i: _trail_mark(entries[i])):
            used += sizes[over]
            if used > room:
                break
        cut = _trail_mark(entries[over])  # the lowest version left out
        kept = [entry for entry in entries if _trail_mark(entry) < cut]
        if kept:
            return {**page, 'entries': kept, 'next': cut - 1}
        # One entry alone outgrows the frame: it comes shortened, and the next poll goes on after it.
        return {**page, 'entries': _shortened(page, [entries[over]], room), 'next': cut}
    for over in range(len(entries)) if polling else range(len(entries) - 1, -1, -1):
        used += sizes[over]
        if used > room:
            break
    cut = _trail_mark(entries[over])  # the first line left out
    line = [entry for entry in entries if _trail_mark(entry) == cut]
    if polling:
        if cut > page['start']:
            return {**page, 'entries': [entry for entry in entries if _trail_mark(entry) < cut], 'next': cut}
        # The first line alone outgrows the frame: it comes shortened, and the next poll reads from the line after it.
        after = min((mark for mark in map(_trail_mark, entries) if mark > cut), default=page['next'])
        return {**page, 'entries': _shortened(page, line, room), 'next': after}
    kept = [entry for entry in entries if _trail_mark(entry) > cut]
    if kept:
        return {**page, 'entries': kept, 'start': _trail_mark(kept[0]), 'more_before': True}
    # The newest line alone outgrows the frame: it comes shortened, and loading earlier ends where it begins.
    return {**page, 'entries': _shortened(page, line, room), 'start': cut,
            'more_before': bool(page.get('more_before')) or len(line) < len(entries)}


MESSAGES_SHARE = 4  # the person's messages take at most a quarter of a trail page's room


def _messages_fitted(page: dict, room: int) -> dict:
    """``page`` with the person's newest messages to the agent that fit
    ``room``, and how many older ones were left out in ``messages_left_out``.
    Its device keeps up to 200 messages of up to 4,000 characters each, which
    can outgrow a frame on their own once escaped; ordinary ones (about 4 KB
    each) all fit. The same messages are left out on every poll, so the panel
    shows a steady list, and its own device's panel shows them all."""
    sent = page.get('messages') or []
    used, kept = 0, 0
    for message in reversed(sent):
        used += len(_compact(message)) + 1
        if used > room:
            break
        kept += 1
    if kept == len(sent):
        return page
    return {**page, 'messages': sent[len(sent) - kept:], 'messages_left_out': len(sent) - kept}


CUT_NOTE = '\n\n… (cut here: too long to send over the live link)'


def _shortened(page: dict, entries: list[dict], room: int) -> list[dict]:
    """``entries`` (one transcript line's, or one hosted entry) with their
    longest texts cut, each marked where it was cut, until ``page`` holding
    only them fits ``room``. A line too long for one frame on its own is the
    rare case of many long, non-ASCII blocks written at once; cutting it
    keeps the panel's paging moving, where sending it whole would fail on
    every poll. The agent's own device shows it whole."""
    entries = [dict(entry) for entry in entries]
    sizes = [len(_compact(entry)) + 1 for entry in entries]
    used = len(_compact({**page, 'entries': []}))
    while used + sum(sizes) > room:
        longest = max(((len(entry[key]), i, key) for i, entry in enumerate(entries) for key in ('text', 'input')
                       if isinstance(entry.get(key), str)), default=None)
        if longest is None or longest[0] <= 2 * len(CUT_NOTE):
            break  # nothing long is left to cut: the page goes as it is, to fail as too large
        length, i, key = longest
        text = entries[i][key]
        if text.endswith(CUT_NOTE):
            text = text[:-len(CUT_NOTE)]
        entries[i][key] = text[:len(text) // 2] + CUT_NOTE
        sizes[i] = len(_compact(entries[i])) + 1
    return entries


# ── One link ─────────────────────────────────────────────────────

class Link:
    """The live link with one paired device: connects, reconnects with
    backoff and keeps what the other device last reported."""

    speaks = (VERSION, MIN_VERSION)  # tests stand in for an older release

    def __init__(self, plan: Plan, scope: Scope, identity: dict, *, report: Callable[[], dict] = _report):
        self.plan, self.scope, self.identity, self._report = plan, scope, identity, report
        self.theirs: dict | None = None  # the other device's pairs, from its hello and later frames
        self.name = plan.hostname
        self.online = False
        self.since = self.seen_at = self.report_at = None
        self.report: dict | None = None
        self.version: int | None = None
        self.claims = False      # the other device answers ``claim``
        self.peer_satellite = False
        self.serves: frozenset[str] = frozenset()  # ops the other device offers
        self._offered: tuple[str, ...] = ()
        self.error = ''
        self.refusals = 0        # frames the other device would not read
        self.watched = False     # the other device watches this one
        self.watching: bool | None = False  # acknowledged watch; None after an ambiguous failure
        self._want = False
        self._channel: sync_ws._Channel | None = None
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        self._handlers: set[asyncio.Task] = set()
        self._streams: dict[str, asyncio.Task] = {}  # replies we are writing
        self._listening: dict[str, asyncio.Queue] = {}  # replies we asked for
        self._pusher: asyncio.Task | None = None
        self._watch_change: asyncio.Task | None = None
        self._told: dict | None = None   # the pairs the other device last heard of
        self._telling: asyncio.Task | None = None
        self._socket = None  # the last connection to the relay, closed once a session ends

    def state(self) -> dict:
        return {'fingerprint': self.plan.fingerprint, 'name': self.name, 'online': self.online,
                'since': self.since, 'seen_at': self.seen_at, 'report': self.report, 'report_at': self.report_at,
                'watched': self.watched, 'version': self.version, 'error': self.error,
                'answer_workspaces': sorted(self.answer_workspaces)}

    @property
    def answer_workspaces(self) -> frozenset:
        theirs = self.theirs
        if not self.online or not theirs:
            return frozenset()
        allowed = theirs['answers'] & theirs['sends']
        return frozenset(workspace for pair, workspace in self.scope.receives if pair in allowed)

    @property
    def workspaces(self) -> frozenset:
        """What this device shows the other one: the workspaces of its pairs
        that send there and that the other device receives by; none while
        the link is down."""
        theirs = self.theirs['receives'] if self.theirs else frozenset()
        return frozenset(workspace for pair, workspace in self.scope.sends if pair in theirs)

    @property
    def received(self) -> frozenset:
        """The other device's workspaces this device takes: those of its pairs
        that receive and that the other device sends by."""
        theirs = self.theirs['sends'] if self.theirs else frozenset()
        return frozenset(workspace for pair, workspace in self.scope.receives if pair in theirs)

    def shares(self, agent: dict) -> bool:
        """Whether this device shows ``agent`` (a Live agent) to the other one."""
        return isinstance(agent, dict) and agent.get('workspace') in self.workspaces

    async def _read_report(self) -> dict:
        """Read locally; the wire path scopes it when the frame is sent."""
        return await asyncio.to_thread(self._report)

    def set_scope(self, scope: Scope) -> None:
        """This device's pairs with the other one changed (a pause, a resume):
        drop what it no longer takes and tell the other device."""
        if scope != self.scope:
            self.scope = scope
            self._narrow()
            self._announce()

    def _taken(self, report: dict) -> dict:
        """What this device keeps of the other one's report: its agents in
        the workspaces this device receives from it now, counted again. A
        pause on either device hides them here at once, whatever the other
        device sent before it heard of the pause."""
        agents = _within(report.get('agents'), self.received)
        return {**report, 'agents': agents, 'counts': _counts(agents)}

    def _narrow(self) -> None:
        if self.report is not None:
            self.report = self._taken(self.report)

    # The connection ────────────────────────────────────────────

    async def run(self) -> None:
        """Until cancelled: meet the other device, keep the link, meet again."""
        failures = 0
        while True:
            wait = None
            try:
                await self._session()
                self.error = ''
            except asyncio.CancelledError:
                raise
            except Outdated as error:
                self.error, wait = str(error), OUTDATED_WAIT
            except Exception as error:
                self.error = _describe(error)
            finally:
                self._down()
            restarted, self._socket = sync_ws.relay_restarted(self._socket), None
            failures = 0 if self.version is not None and wait is None else failures + 1
            self.version = None
            if restarted and wait is None:
                # The relay restarts (ADR 0416): another instance takes the link now.
                delay = sync_ws.restart_delay()
            else:
                delay = wait or BACKOFF[min(failures, len(BACKOFF) - 1)] * random.uniform(0.8, 1.2)
            await asyncio.sleep(delay)

    def _capabilities(self) -> dict:
        if satellite.enabled():
            return {'satellite': True}
        return {'serves': [op for op in HOME_OPS if op in HANDLERS]}

    async def _session(self) -> None:
        plan = self.plan
        relay = sync_ws.parse_relay(plan.relay)
        role = 'provider' if plan.provider else 'consumer'
        async with ws_connect(relay.url(plan.room, role), max_size=SOCKET_LIMIT, max_queue=4, close_timeout=2) as ws:
            self._socket = ws
            told = self.scope.told()
            hello = {'live': self.speaks[0], 'min': self.speaks[1], 'name': socket.gethostname(), 'pairs': told,
                     'claims': not satellite.enabled(), **self._capabilities()}
            if plan.provider:
                channel, peer = await sync_ws._accept(ws, plan.room, plan.secret)
                self._check_identity(peer)
                await channel.send({**hello, 'device': self.identity})
                theirs = await self._hello(channel)
                if theirs.get('refused') == 'version':
                    raise self._outdated(theirs)
            else:
                channel = await sync_ws._join(ws, plan.room, plan.secret, self.identity, wait=None)
                theirs = await self._hello(channel)
                self._check_identity(sync_ws._peer_info(theirs.get('device')))
            try:
                version = self._agree(theirs)
            except Outdated:
                await channel.send({'refused': 'version', 'live': self.speaks[0], 'min': self.speaks[1]})
                raise
            pairs = _their_pairs(theirs.get('pairs'))
            if pairs is None:
                raise sync_ws.HandshakeError('The other device sent a malformed live hello')
            if not plan.provider:
                await channel.send(hello)
            self._channel, self.version, self.theirs, self._told = channel, version, pairs, told
            self.peer_satellite = theirs.get('satellite') is True
            self.claims = theirs.get('claims') is True and not self.peer_satellite
            await asyncio.to_thread(_remember_satellite, plan.fingerprint, self.peer_satellite)
            serves = theirs.get('serves')
            self.serves = frozenset(op for op in HOME_OPS if isinstance(serves, list) and op in serves)
            self._offered = tuple(hello.get('serves', ()))
            self.name = sync_ws._printable(theirs.get('name') or self.name, 128)
            self.online, self.since, self.seen_at, self.error = True, time.time(), time.time(), ''
            self._sync_watch()
            self._announce()  # the pairs may have changed since the hello
            await self._read(ws, channel)

    @staticmethod
    async def _hello(channel) -> dict:
        try:
            return await channel.recv(timeout=HELLO_WAIT)
        except TimeoutError:
            raise sync_ws.HandshakeError('The other device did not finish the live hello') from None

    def _check_identity(self, peer: dict) -> None:
        if peer['fingerprint'] != self.plan.fingerprint:
            raise sync_ws.HandshakeError('Another device answered in the live room; pair again explicitly')

    def _agree(self, theirs: dict) -> int:
        version, oldest = theirs.get('live'), theirs.get('min', theirs.get('live'))
        if type(version) is not int or type(oldest) is not int:
            raise sync_ws.HandshakeError('The other device sent a malformed live hello')
        agreed = min(self.speaks[0], version)
        if agreed < max(self.speaks[1], oldest):
            raise self._outdated(theirs)
        return agreed

    def _outdated(self, theirs: dict) -> Outdated:
        version = theirs.get('live')
        if type(version) is int and version < self.speaks[1]:
            return Outdated(f'{self.name} runs an older Istaryo; update it to see its agents')
        return Outdated(f'{self.name} runs a newer Istaryo; update this device to see its agents')

    async def _read(self, ws, channel) -> None:
        while True:
            frame = await ws.recv()  # the client's pings notice a relay that went away
            self.seen_at = time.time()
            if isinstance(frame, str):
                raise sync_ws.PeerNotice(sync_ws._notice(frame))
            plain = channel.cipher.open(frame)  # FrameError: altered, dropped or replayed; the link ends
            if len(plain) > FRAME_LIMIT:
                await self._refuse('frame too large')
                continue
            try:
                message = json.loads(plain)
            except (ValueError, RecursionError):  # not JSON, or nested past what Python reads
                message = None
            if not isinstance(message, dict):
                await self._refuse('malformed frame')
                continue
            await self._dispatch(message)

    async def _dispatch(self, message: dict) -> None:
        if 'op' in message:
            ask = message.get('id')
            if not _an_id(ask):
                await self._refuse('malformed request')
                return
            op, body = message.get('op'), message.get('body', {})
            fn = HANDLERS.get(op) if isinstance(op, str) else None
            if fn is None or (op in HOME_OPS and op not in self._offered):
                await self._send({'id': ask, 'ok': False, 'error': f'unknown op {sync_ws._printable(op, 40)!r}'})
            elif not isinstance(body, dict):
                await self._send({'id': ask, 'ok': False, 'error': 'malformed request body'})
            elif op in HOME_OPS and not self.peer_satellite:
                await self._send({'id': ask, 'ok': False, 'error': 'Only a satellite may ask for this'})
            elif op == 'chat':
                if ask in self._streams or len(self._streams) >= STREAMS:
                    await self._send({'id': ask, 'ok': False, 'error': 'busy'})
                else:
                    task = self._streams[ask] = self._spawn(self._handle(ask, op, fn, body))
                    task.add_done_callback(lambda _: self._streams.pop(ask, None))
            elif len(self._handlers) >= AT_ONCE:
                await self._send({'id': ask, 'ok': False, 'error': 'busy'})
            else:
                task = self._spawn(self._handle(ask, op, fn, body))
                self._handlers.add(task)
                task.add_done_callback(self._handlers.discard)
        elif 'cancel' in message:
            ask = message['cancel']
            if not _an_id(ask):
                await self._refuse('malformed cancellation')
            elif ask in self._streams:
                self._streams[ask].cancel()
        elif 'ok' in message:
            ask = message.get('id')
            if not _an_id(ask) or not isinstance(message.get('ok'), bool):
                await self._refuse('malformed answer')
                return
            if ask in self._listening:
                self._deliver(ask, message)
                return
            waiting = self._pending.get(ask)  # none when the request ended at its timeout
            if waiting is not None and not waiting.done():
                waiting.set_result(message)
        elif message.get('push') == 'live':
            report = message.get('body')
            if isinstance(report, dict) and isinstance(report.get('agents'), list) and self._want:
                self.report, self.report_at = self._taken(report), time.time()
        elif 'pairs' in message:  # frames come in order: what follows is sent knowing of it
            pairs = _their_pairs(message.get('pairs'))
            if pairs is None:
                await self._refuse('malformed pairs')
            else:
                self.theirs = pairs
                self._narrow()
        elif 'refused' in message:
            self.refusals += 1
        else:
            await self._refuse('unknown frame')

    async def _handle(self, ask: str, op: str, fn: Handler, body: dict) -> None:
        try:
            if op in HOME_OPS:
                await self._serve_home(ask, op, fn, body)
                return
            reply = {'id': ask, 'ok': True, 'body': await fn(self, body)}
        except FrameTooLarge:
            reply = {'id': ask, 'ok': False, 'error': 'the answer is too large for a frame'}
        except LinkError as error:
            reply = {'id': ask, 'ok': False, 'error': str(error)}
        except Exception as error:  # the other device gets a reason, this link keeps going
            reason = f'{op} failed on this device' if op in HOME_OPS else f'{type(error).__name__}: {error}'[:240]
            reply = {'id': ask, 'ok': False, 'error': reason}
        with contextlib.suppress(LinkError):  # a link that closed meanwhile answers nobody
            try:
                if op == 'live' and reply['ok']:
                    await self._send_report(reply)
                elif op == 'trail' and reply['ok']:
                    workspace = reply['body'].pop(_TRAIL_WORKSPACE, None)
                    await self._send_scoped(reply, workspace, 'That agent is not shared with this device')
                elif op in HOME_OPS and isinstance(body.get('workspace'), str) and body['workspace']:
                    await self._send_scoped(reply, body['workspace'])
                else:
                    await self._send(reply)
            except FrameTooLarge:
                await self._send({'id': ask, 'ok': False, 'error': 'the answer is too large for a frame'})

    async def _serve_home(self, ask: str, op: str, fn: Handler, body: dict) -> None:
        from . import live_home
        workspace = body.get('workspace')
        shared = self.workspaces
        if workspace in (None, '') and len(shared) == 1:
            workspace = next(iter(shared))
        if not isinstance(workspace, str) or not workspace or workspace not in shared:
            raise LinkError('That workspace is not shared with this device')
        body['workspace'] = workspace
        await asyncio.to_thread(live_home.record, op, workspace, self.plan.hostname)
        if workspace not in self.workspaces:
            raise LinkError('That workspace is not shared with this device')
        answer = await fn(self, body)
        if op == 'chat':
            # Closing the iterator stops Chat on a cancel, a pause or a disconnect.
            try:
                async with contextlib.aclosing(answer), asyncio.timeout(REQUEST_TIMEOUT) as budget:
                    async for part in answer:
                        for piece in _chat_parts(part):
                            frame = {'id': ask, 'ok': True, 'more': True, 'body': piece}
                            if not await self._send_scoped(frame, workspace):
                                return
                            budget.reschedule(asyncio.get_running_loop().time() + chat_replies.TURN_TIMEOUT)
                            # A writable socket can send a whole batch without yielding.
                            await asyncio.sleep(0)
            except TimeoutError:
                raise LinkError('Chat did not answer in time') from None
            answer = None
        await self._send_scoped({'id': ask, 'ok': True, 'body': answer}, workspace)

    async def _refuse(self, reason: str) -> None:
        await self._send({'refused': reason})

    async def _send(self, message: dict) -> None:
        await self._send_bytes(_compact(message).encode())

    async def _send_report(self, message: dict) -> None:
        async with self._send_lock:
            # A pair may be paused while this report waits behind another frame.
            # Scope, serialize and seal without yielding before the socket write.
            report = shared(message['body'], self.workspaces)
            await self._write_bytes(_compact({**message, 'body': report}).encode())

    async def _send_scoped(self, message: dict, workspace: str,
                           refusal: str = 'That workspace is not shared with this device') -> bool:
        """A pause during a read or behind another write revokes even a queued answer."""
        async with self._send_lock:
            if workspace not in self.workspaces:
                await self._write_bytes(_compact({'id': message['id'], 'ok': False, 'error': refusal}).encode())
                return False
            await self._write_bytes(_compact(message).encode())
            return True

    async def _send_bytes(self, data: bytes, *, checked: bool = True) -> None:
        async with self._send_lock:  # sealing counts frames: seal and send in one order
            await self._write_bytes(data, checked=checked)

    async def _write_bytes(self, data: bytes, *, checked: bool = True) -> None:
        """Write a frame while the caller holds the send lock."""
        if checked and len(data) > FRAME_LIMIT:
            raise FrameTooLarge(f'a frame of {len(data)} bytes is over the limit of {FRAME_LIMIT}')
        channel = self._channel
        if channel is None:
            raise LinkError(f'{self.name} is offline')
        try:
            await channel.ws.send(channel.cipher.seal(data))
        except websockets.exceptions.ConnectionClosed:
            raise LinkError(f'The link with {self.name} closed') from None

    def _spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _down(self) -> None:
        self._channel, self.online, self.report, self.report_at = None, False, None, None
        self.watched = self.watching = False
        self.theirs = self._told = None
        self.claims = False
        # peer_satellite stays, as seen_at does: the device is a satellite
        # still while it sleeps, and the Dispatcher must not wait for it when
        # the hello's write to its pairs failed. The next hello replaces it.
        self.serves, self._offered = frozenset(), ()
        for task in list(self._tasks):
            task.cancel()
        self._pusher = self._watch_change = self._telling = None
        for waiting in self._pending.values():
            if not waiting.done():
                waiting.set_exception(LinkError(f'The link with {self.name} closed'))
        for ask in list(self._listening):
            self._deliver(ask, LinkError(f'The link with {self.name} closed'))
        self._listening.clear()

    # Requests and watching ─────────────────────────────────────

    def _deliver(self, ask: str, message: dict | LinkError) -> None:
        """A stalled reader must never hold up this link's other requests."""
        parts = self._listening[ask]
        if parts.full():
            self._listening.pop(ask)
            if self.online:
                self._spawn(self._cancel_chat(ask))
            while not parts.empty():
                parts.get_nowait()
            message = LinkError('Chat reader fell behind')
        parts.put_nowait(message)

    async def _cancel_chat(self, ask: str) -> None:
        """A blocked send must not extend the first-part deadline. Like all
        link tasks, this ends when this particular connection goes down."""
        with contextlib.suppress(LinkError, TimeoutError):
            async with asyncio.timeout(REQUEST_TIMEOUT):
                await self._send({'cancel': ask})

    async def chat(self, body: dict, timeout: float = REQUEST_TIMEOUT):
        """Yield one turn's events. Closing or cancelling the iterator stops generation."""
        if not self.online:
            raise LinkError(f'{self.name} is offline')
        if len(self._listening) >= STREAMS:
            raise LinkError('busy')
        ask = secrets.token_hex(8)
        parts = self._listening[ask] = asyncio.Queue(maxsize=256)
        finished = False
        try:
            async with asyncio.timeout(timeout):
                await self._send({'id': ask, 'op': 'chat', 'body': body})
                reply = await parts.get()
            while True:
                if isinstance(reply, LinkError):
                    raise reply
                if not reply['ok']:
                    finished = True
                    raise Refused(sync_ws._printable(reply.get('error') or 'refused', 240))
                if reply.get('more') is not True:
                    finished = True
                    return
                yield reply['body']
                async with asyncio.timeout(chat_replies.TURN_TIMEOUT):
                    reply = await parts.get()
        except TimeoutError:
            raise LinkError(f'{self.name} did not answer in time') from None
        finally:
            if self._listening.pop(ask, None) is not None and not finished and self.online:
                self._spawn(self._cancel_chat(ask))

    async def request(self, op: str, body: dict | None = None, timeout: float = REQUEST_TIMEOUT):
        if op == 'chat':
            return [part async for part in self.chat(body or {}, timeout)]
        if not self.online:
            raise LinkError(f'{self.name} is offline')
        ask = secrets.token_hex(8)
        waiting = asyncio.get_running_loop().create_future()
        self._pending[ask] = waiting
        try:
            # One deadline for sending and the answer: a send may wait behind
            # other frames or for room in the socket. Cancelling it keeps the
            # frames in order: websockets writes a frame whole as send() starts
            # and only then waits, and the send lock is left in order.
            async with asyncio.timeout(timeout):
                await self._send({'id': ask, 'op': op, 'body': body or {}})
                reply = await waiting
        except TimeoutError:
            raise LinkError(f'{self.name} did not answer in time') from None
        finally:
            self._pending.pop(ask, None)
        if reply.get('ok') is not True:
            raise Refused(sync_ws._printable(reply.get('error') or 'refused', 240))
        answer = reply.get('body')
        if op == 'live' and isinstance(answer, dict) and isinstance(answer.get('agents'), list):
            answer = self._taken(answer)  # as a push is kept
        return answer

    def want_watch(self, on: bool) -> None:
        """Whether this device wants the other one's reports; asked over the link."""
        self._want = on
        self._sync_watch()

    def _sync_watch(self) -> None:
        if self.online and self._want != self.watching and (self._watch_change is None or self._watch_change.done()):
            self._watch_change = self._spawn(self._ask_watch(self._want))

    async def _ask_watch(self, on: bool) -> None:
        try:
            await self.request('watch', {'on': on})
        except LinkError as error:
            self.error = str(error)
            # The peer may have applied the request before its answer was lost.
            # Reconcile even if the wish went back to the last acknowledged state.
            self.watching = None
            await asyncio.sleep(TICK)
        else:
            self.watching = on
            if not on:
                self.report = self.report_at = None
        self._watch_change = None
        self._sync_watch()  # the wish may have changed meanwhile

    def _announce(self) -> None:
        if (self.online and self._told != self.scope.told()
                and (self._telling is None or self._telling.done())):
            self._telling = self._spawn(self._tell())

    async def _tell(self) -> None:
        while self.online and self._told != (told := self.scope.told()):
            try:
                await self._send({'pairs': told})
            except LinkError:
                return
            self._told = told

    def watched_on(self, on: bool) -> None:
        self.watched = on
        if on and (self._pusher is None or self._pusher.done()):
            self._pusher = self._spawn(self._push())
        elif not on and self._pusher is not None:
            self._pusher.cancel()
            self._pusher = None

    async def _push(self) -> None:
        loop = asyncio.get_running_loop()
        while self.watched and self.online:
            began = loop.time()
            try:
                report = await self._read_report()
                await self._send_report({'push': 'live', 'body': report, 'at': time.time()})
            except LinkError:
                return
            except Exception as error:  # one report that failed to read; the next one may not
                self.error = _describe(error)
            await asyncio.sleep(max(0.0, PUSH_EVERY - (loop.time() - began)))


def _describe(error: Exception) -> str:
    if isinstance(error, websockets.exceptions.ConnectionClosed):
        return 'The link closed'
    if isinstance(error, FrameError):
        return 'A frame failed authentication; the link closed'
    if isinstance(error, (sync_ws.HandshakeError, sync_ws.PeerNotice, LinkError)):
        return str(error)
    if isinstance(error, OSError):  # TimeoutError too: the relay did not open the connection in time
        return f'Cannot reach the relay: {error or type(error).__name__}'[:240]
    return f'{type(error).__name__}: {error}'[:240]


# ── Every link of this process ───────────────────────────────────

_links: dict[str, Link] = {}
_loop: asyncio.AbstractEventLoop | None = None
_wake: asyncio.Event | None = None
_wanted_until = 0.0


def _poke() -> None:
    loop, wake = _loop, _wake
    if loop is not None and wake is not None:
        with contextlib.suppress(RuntimeError):  # the loop closed meanwhile
            loop.call_soon_threadsafe(wake.set)


def recheck() -> None:
    """Read the pairs again now (a pause, forget or remove), from any thread."""
    _poke()


def runs_here() -> bool:
    """Whether this process holds the links of its data directory: the
    dashboard server once ``manage`` owns them, never a terminal command."""
    return _loop is not None


def want(seconds: float = WATCH_LEASE) -> None:
    """Ask every linked device to push its report for the next ``seconds``,
    from any thread; the dashboard calls it while its Agents page polls."""
    global _wanted_until
    now = time.monotonic()
    starting = now >= _wanted_until
    _wanted_until = max(_wanted_until, now + seconds)
    if starting:  # a lease that runs on needs no wake-up: the next tick reads it
        _poke()


def peers() -> list[dict]:
    """Each linked device: online, name, last report and when, from any thread."""
    return [link.state() for link in list(_links.values())]


def seen_at(fingerprint: str) -> float | None:
    """When that device was last heard on its live link, up or not."""
    link = _links.get(fingerprint)
    return link.seen_at if link is not None else None


def peer_is_satellite(fingerprint: str) -> bool:
    """Whether that device said in its last live hello that it is a
    satellite, up or not (ADR 0509)."""
    link = _links.get(fingerprint)
    return link is not None and link.peer_satellite


def takes_claims(fingerprint: str, pair_id: str) -> bool:
    """Whether a claim can go to that device over its live link now, for the
    workspace of that pair; from any thread."""
    link = _links.get(fingerprint)
    return (link is not None and link.online and link.claims and not link.peer_satellite
            and _claim_pair(link, pair_id) is not None)


def _home(op: str, workspace: str) -> tuple[Link, str]:
    """Choose once, translating the satellite's workspace through the same pair."""
    from . import config
    from .config_schema import resolve
    preferred = resolve('sync.home_device')[0]
    workspace = workspace or config.get_active_workspace()
    candidates = []
    for link in list(_links.values()):
        scope, theirs = link.scope, link.theirs
        if not link.online or op not in link.serves or not theirs:
            continue
        local = dict(scope.sends)
        if op != 'ingest':
            local.update(scope.receive_only)
        for pair, remote in scope.receives:
            if local.get(pair) != workspace or pair not in theirs['sends']:
                continue
            if op == 'ingest' and pair not in theirs['receives']:
                continue
            candidates.append((link, remote))
            break
    if not candidates:
        raise LinkError(f'No linked device serves {op} for this workspace')
    return max(candidates, key=lambda item: (item[0].plan.fingerprint == preferred, item[0].seen_at or 0))


def home_device(op: str, workspace: str = '') -> str:
    """The fingerprint this satellite would ask now, or LinkError when offline."""
    return _home(op, workspace)[0].plan.fingerprint


async def home_request(op: str, body: dict):
    """Ask one home device. Even on a timeout, never repeat a capture elsewhere."""
    if op not in HOME_OPS or op == 'chat':
        raise LinkError('Use home_request for search, recall, ingest or notes_assist')
    link, workspace = _home(op, body.get('workspace', ''))
    return await request(link.plan.fingerprint, op, {**body, 'workspace': workspace})


async def home_chat(body: dict):
    """On the live-links loop, yield Chat events. Use aclose() to stop between parts."""
    link, workspace = _home('chat', body.get('workspace', ''))
    async with contextlib.aclosing(link.chat({**body, 'workspace': workspace})) as parts:
        async for part in parts:
            yield part


async def request(fingerprint: str, op: str, body: dict | None = None, timeout: float = REQUEST_TIMEOUT):
    """Ask a linked device; raises LinkError when it is offline, refuses or
    does not answer within ``timeout``. Any event loop may await it."""
    loop = _loop
    if loop is None:
        raise LinkError('No live links run in this process')
    if asyncio.get_running_loop() is not loop:
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            request(fingerprint, op, body, timeout), loop))
    link = _links.get(fingerprint)
    if link is None:
        raise LinkError('That device has no live link with this one')
    return await link.request(op, body, timeout)


def call(fingerprint: str, op: str, body: dict | None = None, timeout: float = REQUEST_TIMEOUT, *,
         on_wait: Callable[[], None] | None = None):
    """``request`` for code outside the event loop (a worker thread).
    ``on_wait`` runs every second until the answer is there; what it raises
    ends the wait."""
    loop = _loop
    if loop is None:
        raise LinkError('No live links run in this process')
    asked = asyncio.run_coroutine_threadsafe(request(fingerprint, op, body, timeout), loop)
    end = time.monotonic() + timeout + 5
    try:
        while True:
            try:
                return asked.result(min(1.0, max(0.0, end - time.monotonic())) if on_wait else timeout + 5)
            except TimeoutError:
                if asked.done() or time.monotonic() >= end or not on_wait:
                    raise
            on_wait()
    except concurrent.futures.CancelledError:
        raise LinkError('The live links of this process are closing') from None
    finally:
        asked.cancel()  # nothing once it has answered


async def manage(*, tick: float = TICK, report: Callable[[], dict] = _report) -> None:
    """Keep a link with each device ``plans`` names while this process owns
    the links of its data directory; read the pairs every ``tick``."""
    global _loop, _wake
    from . import sync_pairs
    from .sync_pair_lock import owner
    with owner('sync-live.lock') as acquired:
        if not acquired:
            return
        _loop, _wake = asyncio.get_running_loop(), asyncio.Event()
        tasks: dict[str, asyncio.Task] = {}
        stopping: set[asyncio.Task] = set()
        try:
            while True:
                try:
                    identity = sync_ws.get_device_identity()
                    wanted = plans(await asyncio.to_thread(sync_pairs.pairs), identity['fingerprint'])
                except (OSError, ValueError, sqlite3.Error):  # a busy database: keep the links, read again
                    _wake.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(_wake.wait(), tick)
                    continue
                for fingerprint in list(_links):
                    if fingerprint not in wanted or wanted[fingerprint][0] != _links[fingerprint].plan:
                        _links.pop(fingerprint)
                        task = tasks.pop(fingerprint)
                        task.cancel()
                        stopping.add(task)
                watch = time.monotonic() < _wanted_until
                for fingerprint, (plan, scope) in wanted.items():
                    link = _links.get(fingerprint)
                    if link is None:
                        link = _links[fingerprint] = Link(plan, scope, identity, report=report)
                        tasks[fingerprint] = asyncio.create_task(link.run())
                    link.set_scope(scope)
                    link.want_watch(watch)
                stopping = {task for task in stopping if not task.done()}
                _wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(_wake.wait(), tick)
        finally:
            running = [*tasks.values(), *stopping]
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            _links.clear()
            _loop = _wake = None


async def run(*, report: Callable[[], dict] = _report) -> None:
    """Take the links over when another owner of this data directory exits."""
    while True:
        await manage(report=report)
        await asyncio.sleep(2)
