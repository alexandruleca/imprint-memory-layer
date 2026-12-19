"""A Dispatched session's claim across paired devices (ADR 0224).

Of two claims two devices make on one Task before they sync, the earlier
one holds on every device. Before starting a client, the Dispatcher brings
its claim to every enabled pair of the Task's workspace that has a live link
now or was seen in the last ``SEEN_WITHIN`` seconds, and theirs to this
device; another pair is not waited for. A device with a live link answers
the claim itself, with its own record of the Task. For any other, and when
that fails, sync exchanges at once and the Dispatcher waits, at most
``WAIT_SECONDS``, until an exchange that began after its claim completed.
Then it starts the client only if its claim still holds. While
the session runs, the Dispatcher checks the claim and stops it when lost
to another session's claim, released, or ended by the person (ADR 0225).

Only the dashboard server holds the live links. A claim made in another
process of this device, ``istaryo tasks dispatch run`` in a terminal, goes
over the server's link through its loopback route ``/api/live-link/claims``
(ADR 0508).
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import sqlite3
import sys
import threading
import time

from .. import config, processes, tasks
from ..tasks import travel
from . import store

WAIT_SECONDS = 120.0
SEEN_WITHIN = 600.0
LINK_SECONDS = 30.0  # for a linked device to store a claim and answer it; a busy one took 13 s
SERVER_SECONDS = LINK_SECONDS + 10  # for the dashboard server to carry it: one deadline for the whole request
POLL = 1.0


CARRY_PATH = '/api/live-link/claims'


def _server_port() -> int | None:
    """The port of the dashboard server that serves this data directory,
    when it runs and is another process than this one."""
    try:
        registered = json.loads((config.get_data_dir() / 'imprint_ui.json').read_text(encoding='utf-8'))
        pid, port = int(registered['pid']), int(registered['port'])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if pid == os.getpid() or not 0 < port < 65536 or not processes.is_alive(pid):
        return None
    return port


def _linked(pair: dict) -> bool:
    """Whether a claim can go to ``pair``'s device over a live link now: this
    process's own or, in a process without links, the dashboard server's, as
    its last pass reported them (ADR 0508). That report is older than the
    pair's record, so a pause or a receive-only pairing recorded since wins."""
    from .. import live_link
    if live_link.runs_here():
        return live_link.takes_claims(pair['peer']['fingerprint'], pair['id'])
    return pair['id'] in store.linked_claims() and _blocked(pair) is None and _server_port() is not None


def peers(workspace: str, now: float | None = None) -> list[dict]:
    """The paired devices that sync ``workspace`` and are there to wait for:
    linked with this one now, or seen recently enough by a sync or the link.
    A satellite runs no agents and cannot hold a competing claim, so it is
    never waited for, held on or sent a claim (ADR 0509)."""
    from .. import live_link, satellite, sync_pairs
    now = time.time() if now is None else now

    def there(pair):
        seen = max(float(pair.get('last_seen') or 0), live_link.seen_at(pair['peer']['fingerprint']) or 0)
        return now - seen < SEEN_WITHIN or _linked(pair)
    return [pair for pair in sync_pairs.pairs()
            if pair.get('enabled') and pair.get('state') == 'active' and pair.get('workspace') == workspace
            and not satellite.paired_with(pair) and not live_link.peer_is_satellite(pair['peer']['fingerprint'])
            and there(pair)]


def _blocked(pair: dict) -> str | None:
    """What stops Board delivery to ``pair``'s device whatever carries it."""
    name = pair['peer'].get('hostname') or pair['id']
    if pair['direction'] == 'receive':
        return f'Board delivery to {name} is unavailable on a receive-only pairing'
    if pair.get('peer_paused'):
        return f'{name} paused the pairing, so it cannot receive Board changes'
    return None


def _peer_hold(pair: dict) -> str | None:
    if reason := _blocked(pair):
        return reason
    name = pair['peer'].get('hostname') or pair['id']
    # A recent peer whose last exchange failed keeps last_error until a later
    # attempt succeeds. Holding before claim stops claim/release churn while
    # last_seen stays fresh from the handshake (ADR 0352 / T-dam8y).
    error = (pair.get('last_error') or '').strip()
    if error:
        return f'Board delivery to {name} keeps failing: {error}'
    return None


def report_links() -> None:
    """Say which pairs this process, the dashboard server, has a link with
    for claims, so that the status in another process can tell."""
    from .. import sync_pairs
    store.claims_linked(sorted(pair['id'] for pair in sync_pairs.pairs() if _linked(pair)))


def hold_reason(workspace: str, *, server: bool = False) -> str | None:
    """One workspace-level hold before claiming, if paired delivery is unavailable.
    ``server``: as the dashboard server last saw its links, for a process with none."""
    waiting = peers(workspace)
    linked = set(store.linked_claims()) if server else set()
    for pair in waiting:
        # A sync that fails says nothing about a linked device: the link carries
        # the claim. A pause recorded since the server's last report still holds.
        if _linked(pair) or (pair['id'] in linked and _blocked(pair) is None):
            continue
        if reason := _peer_hold(pair):
            return reason
    held = store.claim_hold(workspace)
    # Never longer than one window: the clock may have been set back since.
    if held and waiting and 0 < held['until'] - time.time() <= WAIT_SECONDS:
        return held['reason']
    return None


def defer(workspace: str, reason: str) -> None:
    """Wait one claim window before another attempt after an unexpected hold."""
    store.hold_claims(workspace, time.time() + WAIT_SECONDS, reason)


HELD, LOST, FINISHED, RELEASED, ENDED = 'held', 'lost', 'finished', 'released', 'ended'
UNCONFIRMED = 'unconfirmed'
_MOVES = {'review': 'moved the Task to Review', 'done': 'moved the Task to Done', 'cancelled': 'cancelled the Task'}


def _who(event: dict) -> str:
    if event['actor'] == 'user':
        return 'the person'
    if event['actor'] == 'system':
        return 'Istaryo'
    return tasks.label({'name': event.get('agent'), 'client': event.get('client'), 'session': event['session']})


def holders(events: list[dict], session: str) -> set[str]:
    """The Board sessions that hold the claims ``session`` made, from a
    Task's ``events``: ``session`` and each session that took one of its
    claims over with the token (ADR 0224). A takeover of a Stale claim
    without the token is another agent's: it gets a token of its own."""
    ours, tokens = {session}, {}
    for event in events:
        if event['kind'] != 'claimed':
            continue
        data = event['data']
        replaced = data.get('replaces')
        if event['session'] == session or (replaced in tokens and data.get('token_hash') == tokens[replaced]):
            tokens[event['id']] = data.get('token_hash')
            ours.add(event['session'])
    return ours


def standing(task: str, workspace: str, session: str) -> tuple[str, str | None]:
    """How the claim the Dispatcher's ``session`` made for a run stands, held
    by it or by a session that took it over with the token (``holders``,
    ADR 0225):

    - (HELD, None): one of them holds it, live or Stale;
    - (LOST, winner): another session's claim holds or took the Task (ADR 0224);
    - (FINISHED, None): one of them ended it by moving the Task to Review, Done or Cancelled;
    - (RELEASED, None): one of them released it unfinished;
    - (ENDED, what happened): the person, Imprint or another agent released
      it, or moved the Task to Review, Done or Cancelled.

    Raises LookupError when the Task was deleted."""
    state = tasks.get(task, workspace=workspace)
    # Events only accumulate, so history read after the state holds every
    # takeover the state shows. Read the other way round, a takeover with the
    # token landing between the two reads looks like another agent's claim.
    events = tasks.history(task, workspace=workspace)
    sessions = holders(events, session)
    held = state.get('holder') or (state.get('previous_holder') if state.get('stale') else None)
    if held and held.get('session') in sessions:
        return HELD, None
    if held:
        return LOST, f"{tasks.label(held)} on {held.get('device') or 'another device'}"
    claims, ending = set(), None
    for event in events:
        kind, data = event['kind'], event['data']
        if kind == 'claimed' and event['session'] in sessions:
            claims.add(event['id'])
            ending = None
        elif not claims or ending is not None:
            continue
        elif kind == 'claimed' and data.get('replaces') in claims:
            ending = event  # another agent took it over, then let it go
        elif kind == 'released' and data.get('claim') in claims:
            ending = event
        elif kind == 'moved' and data.get('status') in _MOVES:
            ending = event
    if ending is None:
        return ENDED, 'its claim ended'
    if ending['kind'] == 'claimed':
        return LOST, f"{_who(ending)} on {ending.get('device') or 'another device'}"
    if ending['session'] in sessions and ending['actor'] == 'agent':
        return (RELEASED, None) if ending['kind'] == 'released' else (FINISHED, None)
    what = 'released its claim' if ending['kind'] == 'released' else _MOVES[ending['data']['status']]
    return ENDED, f'{_who(ending)} {what}'


def confirm(task: str, workspace: str, session: str, claimed_at: float, *, on_wait=None,
            wait: float = WAIT_SECONDS) -> tuple[str, str | None]:
    """Wait until the claim ``session`` made at ``claimed_at`` has reached
    the paired devices to wait for, then say how it stands (``standing``):
    (HELD, None) when the client may start."""
    reason = exchange(workspace, claimed_at, task=task, on_wait=on_wait, wait=wait)
    verdict = standing(task, workspace, session)
    return (UNCONFIRMED, reason) if reason and verdict[0] == HELD else verdict


def refresh(task: str, workspace: str, on_wait=None) -> str | None:
    """Before this device takes a Stale claim over: bring each linked
    device's record of ``task`` here, its holder's last renewal included.
    Renewals travel only by sync, so while that fails a session at work
    looks Stale here, and the link would confirm the takeover. Returns why
    the Task must not be taken over yet: a device neither answered nor syncs."""
    for pair in peers(workspace):
        if not (_linked(pair) and _carry(task, workspace, pair, on_wait)) and (reason := _peer_hold(pair)):
            return reason
    return None


def _carry(task: str, workspace: str, pair: dict, on_wait=None) -> bool:
    """Bring this device's record of ``task`` to a linked device and its
    record back, over the live link: this process's, or else the dashboard
    server's. False when either did not happen."""
    from .. import live_link
    try:
        if not live_link.runs_here():
            _carry_by_server(task, workspace, pair, on_wait)
            return True
        uid = travel.uid(task, workspace)
        answer = live_link.call(pair['peer']['fingerprint'], 'claim',
                                {'pair': pair['id'], 'task': uid, 'records': travel.records(uid, workspace)},
                                timeout=LINK_SECONDS, on_wait=on_wait)
        travel.store(uid, answer.get('records') if isinstance(answer, dict) else None, workspace, blockers=True)
        return True
    except (live_link.LinkError, LookupError, ValueError, TypeError, OSError, RuntimeError,
            sqlite3.Error) as error:  # nothing sent, answered or stored: the sync carries it instead
        name = pair['peer'].get('hostname') or pair['id']
        print(f'[imprint] dispatcher could not take the claim on {task} to {name} over the live link: {error}',
              file=sys.stderr, flush=True)
        return False


def carry_here(task: str, workspace: str, pair_id: str) -> bool:
    """In the dashboard server, for another process of this device: carry
    ``task`` to the device of ``pair_id`` over this process's live link, as
    ``_carry`` would there (ADR 0508). Only a pair of ``workspace`` that takes
    claims on its link now; False when nothing was carried."""
    from .. import live_link, sync_pairs
    if not live_link.runs_here():
        return False
    try:
        pair = sync_pairs.get(pair_id)
    except ValueError:
        return False
    if pair.get('workspace') != workspace or not _linked(pair):
        return False
    return _carry(task, workspace, pair)


def _carry_by_server(task: str, workspace: str, pair: dict, on_wait=None) -> None:
    """Ask the dashboard server to carry ``task`` over its live link with
    ``pair``'s device, within ``SERVER_SECONDS`` all told. Raises OSError or
    RuntimeError when it did not, and what ``on_wait`` raises; a request
    still pending is then cut off, and its thread never holds up an exit."""
    port = _server_port()
    if port is None:
        raise RuntimeError('the dashboard server, which holds the live links, is not running')
    body = json.dumps({'workspace': workspace, 'task': task, 'pair': pair['id']}).encode('utf-8')
    # Loopback and the server's own port: never through a proxy.
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=SERVER_SECONDS)
    outcome: dict = {}

    def ask() -> None:
        try:
            connection.request('POST', CARRY_PATH, body=body, headers={'Content-Type': 'application/json'})
            response = connection.getresponse()
            outcome['answer'] = (response.status, response.read())
        except BaseException as error:  # handed to the waiting thread, which decides
            outcome['error'] = error
    asking = threading.Thread(target=ask, name='imprint-claim-carry', daemon=True)
    deadline = time.monotonic() + SERVER_SECONDS
    asking.start()
    try:
        while True:
            left = deadline - time.monotonic()
            asking.join(max(0.0, min(POLL, left)))
            if not asking.is_alive():
                break
            if left <= 0:
                raise TimeoutError(f'the dashboard server did not answer within {SERVER_SECONDS:.0f} seconds')
            if on_wait:
                on_wait()  # what it raises ends the wait
    finally:
        _cut(connection)  # also wakes a thread still reading, which then ends
    error = outcome.get('error')
    if isinstance(error, http.client.HTTPException):  # an answer that broke off or made no sense
        raise RuntimeError(f'the dashboard server answered badly: {error!r}') from error
    if isinstance(error, OSError):
        raise error
    if error is not None:
        raise RuntimeError(f'asking the dashboard server failed: {error!r}') from error
    status, data = outcome['answer']
    if status != 200:
        raise RuntimeError(f'the dashboard server refused to carry it ({status})')
    answer = json.loads(data.decode('utf-8'))
    if not isinstance(answer, dict) or answer.get('carried') is not True:
        raise RuntimeError('the dashboard server could not carry it over its live link')


def _cut(connection: http.client.HTTPConnection) -> None:
    """Close ``connection``. A request still pending ends too: shutting its
    socket down wakes the thread blocked reading it."""
    sock = connection.sock
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    connection.close()


def exchange(workspace: str, claimed_at: float, *, task: str, on_wait=None, wait: float = WAIT_SECONDS) -> str | None:
    """Bring this device's claim on ``task`` to the paired devices to wait for
    and theirs here, over the live link or else by a sync. Returns why it
    could not be confirmed, or None when it was."""
    from .. import sync_pairs
    ids = {pair['id'] for pair in peers(workspace) if not (_linked(pair) and _carry(task, workspace, pair, on_wait))}
    if not ids:
        return None
    sync_pairs.request_exchange(ids)
    deadline = time.monotonic() + wait
    while True:
        pending = [pair for pair in sync_pairs.pairs() if pair['id'] in ids and pair['enabled']
                   and pair['state'] == 'active' and float(pair.get('last_board_exchange_began') or 0) < claimed_at]
        if not pending:
            return None
        for pair in pending:
            if reason := _peer_hold(pair):
                return reason
            name = pair['peer'].get('hostname') or pair['id']
            if float(pair.get('last_exchange_began') or 0) >= claimed_at:
                return f'sync with {name} ended without confirming Board delivery'
        if time.monotonic() >= deadline:
            names = ', '.join(pair['peer'].get('hostname') or pair['id'] for pair in pending)
            return f'timed out confirming Board delivery to {names}'
        if on_wait:
            on_wait()
        time.sleep(POLL)
