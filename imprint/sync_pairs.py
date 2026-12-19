"""Local, workspace-scoped capabilities for explicitly paired sync devices.

The relay remains a ciphertext forwarder. Pair credentials never leave this
device except inside the initial PIN-authenticated channel. SQLite transactions
serialize CLI/dashboard changes; no secrets are returned by the public API.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import sqlite3
import re
import time
from contextlib import contextmanager

from . import config, private_store


# The phone supplies this from its own registration at startup and on
# rotation. It belongs only in the authenticated paired exchange (ADR 0511).
_local_push = None

# Installed by the Android host before any store is opened. Keep wrapping
# at the SQLite boundary so updates, retries and revocation use it too.
_secret_store = None


def set_secret_store(store) -> None:
    global _secret_store
    _secret_store = store


def set_push_subscription(value: dict | None) -> None:
    """Offer this device's Web Push subscription, or withdraw it at the next handshake."""
    global _local_push
    from . import web_push
    target = web_push.subscription(value)
    _local_push = (config.get_data_dir(), target) if target else None


@contextmanager
def _database():
    directory = config.get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    conn = private_store.connect(directory / 'sync-pairs.sqlite3', timeout=15)
    try:
        conn.execute('PRAGMA secure_delete = ON')
        conn.execute('CREATE TABLE IF NOT EXISTS pairs (id TEXT PRIMARY KEY, body TEXT NOT NULL)')
        with conn:
            yield conn
    finally:
        conn.close()


def _loaded(body, *, public=False):
    """A stored pairing as it applies now: a relay saved at a host the default
    relay has since moved from reads as the default relay where it is now
    (sync_ws.MOVED_RELAY_HOSTS), so the pairing syncs and shows through it.
    Nothing rewrites rows for it; a change to a pairing stores what it read."""
    from . import sync_ws
    record = json.loads(body)
    if public:
        # A dashboard status read never needs to open the device key.
        record.pop('wrapped_secret', None)
        record.pop('secret', None)
    elif 'wrapped_secret' in record:
        if _secret_store is None:
            raise ValueError('This pairing needs its device key')
        record['secret'] = _secret_store.unwrap(record['id'], record.pop('wrapped_secret'))
    elif _secret_store is not None:
        raise ValueError('Unprotected development pairing. Clear the spike app data and pair again.')
    if isinstance(record.get('relay'), str):
        with contextlib.suppress(ValueError):  # one it cannot read fails where it is used, as before
            record['relay'] = str(sync_ws.parse_relay(record['relay']))
    return record


def _all(conn):
    return [_loaded(row[0]) for row in conn.execute('SELECT body FROM pairs ORDER BY id')]


def pairs(*, public=False):
    if not public:
        with _database() as conn:
            return _all(conn)
    from . import sqlite_rows
    with _database() as conn:
        rows = sqlite_rows.fetch(conn, 'SELECT body FROM pairs ORDER BY id')
    return [{'lets_peer_answer': False,
             **{k: v for k, v in _loaded(row['body'], public=True).items()
                if k not in {'room', 'local_digest', 'remote_digest', 'peer_push'}}}
            for row in rows]


def get(pair_id):
    with _database() as conn:
        row = conn.execute('SELECT body FROM pairs WHERE id = ?', (pair_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown pairing')
    return _loaded(row[0])


def _put(conn, record):
    if _secret_store is not None:
        record = record.copy()
        record['wrapped_secret'] = _secret_store.wrap(record['id'], record.pop('secret'))
    conn.execute('INSERT OR REPLACE INTO pairs VALUES (?, ?)', (record['id'], json.dumps(record)))


def save(record):
    replaced = []
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for old in _all(conn):
            if (old['peer']['fingerprint'], old['workspace'], old['remote_workspace']) == (
                    record['peer']['fingerprint'], record['workspace'], record['remote_workspace']):
                conn.execute('DELETE FROM pairs WHERE id = ?', (old['id'],))
                replaced.append(old['id'])
        _put(conn, record)
    _forget_refusals(pair_id for pair_id in replaced if pair_id != record['id'])


def _forget_refusals(pair_ids):
    """What a removed pairing kept refusing goes with it (ADR 0365). A
    failure here never undoes the change to the pairings: the next sync of
    any pairing sweeps what is left (``sync_deletions.refuse`` and
    ``stop_refusing``)."""
    from . import sync_deletions
    try:
        sync_deletions.forget_pairs(list(pair_ids))
    except (OSError, sqlite3.Error) as error:
        logging.getLogger(__name__).warning('Could not drop what removed pairings refused: %s', error)


def update(pair_id, **changes):
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT body FROM pairs WHERE id = ?', (pair_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown pairing')
        record = _loaded(row[0])
        record.update(changes)
        _put(conn, record)
    return record


def offer(workspace, peer, policy, remote_workspace, relay):
    """An independent high-entropy capability, never the reusable share PIN."""
    return {'id': secrets.token_hex(16), 'room': 'paired_' + secrets.token_hex(16),
            'secret': secrets.token_hex(32), 'workspace': workspace, 'peer': peer,
            'remote_workspace': remote_workspace, 'relay': str(relay),
            'direction': 'both' if policy.send and policy.receive else 'send' if policy.send else 'receive',
            'enabled': True, 'state': 'active', 'created_at': time.time(),
            'last_seen': None, 'last_sync': None, 'last_error': ''}


async def accept_pair(channel, request, workspace, peer, policy, relay):
    from . import sync_ws
    remote_workspace = request.get('workspace')
    if (not isinstance(remote_workspace, str) or config.validate_workspace_name(remote_workspace)
            or type(request.get('pull')) is not bool or type(request.get('push')) is not bool
            or not (request['pull'] or request['push'])
            or request['pull'] and not policy.send or request['push'] and not policy.receive
            or peer['fingerprint'] == sync_ws.get_device_identity()['fingerprint']):
        raise ValueError('Invalid automatic sync scope')
    approved = sync_ws.SyncPolicy(send=request['pull'], receive=request['push'])
    record = offer(workspace, peer, approved, remote_workspace, relay)
    await channel.send({'status': 200, 'pair': {k: record[k] for k in ('id', 'room', 'secret', 'workspace')}})
    ack = await channel.recv(timeout=30)
    if ack.get('pair_ack') != record['id']:
        raise ValueError('Pairing acknowledgement missing')
    save(record)
    await channel.send({'paired': record['id']})
    return record['id']


async def request_pair(channel, workspace, peer, plan, relay):
    from . import sync_ws
    if peer['fingerprint'] == sync_ws.get_device_identity()['fingerprint']:
        raise ValueError('Cannot pair this device with itself')
    await channel.send({'path': '/sync/pair', 'workspace': workspace, 'pull': plan.pull, 'push': plan.push})
    response = await channel.recv(timeout=30)
    remote = response.get('pair')
    if (response.get('status') != 200 or not isinstance(remote, dict)
            or not re.fullmatch(r'[a-f0-9]{32}', str(remote.get('id', '')))
            or not re.fullmatch(r'paired_[a-f0-9]{32}', str(remote.get('room', '')))
            or not re.fullmatch(r'[a-f0-9]{64}', str(remote.get('secret', '')))
            or not isinstance(remote.get('workspace'), str)
            or config.validate_workspace_name(remote['workspace'])):
        raise ValueError('Invalid automatic sync offer')
    local = offer(workspace, peer, sync_ws.SyncPolicy(send=plan.push, receive=plan.pull), remote['workspace'], relay)
    local.update({key: remote[key] for key in ('id', 'room', 'secret')})
    # Persist before acknowledging so a disconnect cannot leave only the
    # provider holding the new capability. An incomplete handshake can be
    # explicitly forgotten/re-paired; it never grants a wider direction.
    save(local)
    await channel.send({'pair_ack': local['id']})
    if (await channel.recv(timeout=30)).get('paired') != local['id']:
        raise ValueError('Pairing was not confirmed by the other device')
    return local['id']


def set_enabled(pair_id, enabled):
    if type(enabled) is not bool:
        raise ValueError('enabled must be a boolean')
    record = get(pair_id)
    if record['state'] != 'active':
        raise ValueError('A forgotten device must be paired again with a new code')
    update(pair_id, enabled=enabled, last_error='')
    cancel_peer(record['peer']['fingerprint'])


def set_lets_peer_answer(pair_id, allowed):
    """Local consent, never part of pair negotiation or workspace sync."""
    if type(allowed) is not bool:
        raise ValueError('lets_peer_answer must be a boolean')
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT body FROM pairs WHERE id = ?', (pair_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown pairing')
        record = _loaded(row[0])
        if record['state'] != 'active':
            raise ValueError('A forgotten device must be paired again with a new code')
        record['lets_peer_answer'] = allowed
        _put(conn, record)
    from . import live_link
    live_link.recheck()


def _untrust(fingerprint):
    # This legacy file contains identifiers, not pair secrets. Remove its old
    # approval shortcut as well as the new automatic capability.
    from . import sync_ws
    trusted = sync_ws.load_trusted_devices()
    if fingerprint in trusted:
        trusted.pop(fingerprint)
        (config.get_data_dir() / 'trusted_devices.json').write_text(json.dumps(list(trusted.values()), indent=2), encoding='utf-8')


def forget(pair_id, *, confirmed=False):
    if confirmed is not True:
        raise ValueError('Explicit confirmation is required to forget this device on both sides')
    fingerprint = get(pair_id)['peer']['fingerprint']
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for record in _all(conn):
            if record['peer']['fingerprint'] == fingerprint:
                record.update(state='forget_pending', enabled=False, last_error='')
                _put(conn, record)
    _untrust(fingerprint)
    cancel_peer(fingerprint)


def end(pair_id, *, confirmed=False, here=False):
    """Stop syncing this pairing's workspace, here now and on the other device
    once both connect. The other workspaces paired with it go on syncing.
    ``here`` deletes this device's side without waiting for the other one."""
    if confirmed is not True:
        raise ValueError('Explicit confirmation is required to end this pairing on both devices')
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT body FROM pairs WHERE id = ?', (pair_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown pairing')
        record = _loaded(row[0])
        if record['state'] == 'forget_pending':
            raise ValueError('This device is being forgotten on both sides already, with all its workspaces')
        if not here:
            record.update(state='end_pending', enabled=False, last_error='')
            _put(conn, record)
    if here:
        _remove_one(pair_id)
    else:
        cancel_peer(record['peer']['fingerprint'])


def end_workspace(workspace):
    """End every pairing of a workspace that is being deleted; returns them."""
    ended = [record for record in pairs() if record['workspace'] == workspace and record['state'] == 'active']
    for record in ended:
        end(record['id'], confirmed=True)
    return ended


def _remove_one(pair_id):
    """Delete one ended pairing. With the last one, the device is as good as forgotten."""
    record = get(pair_id)
    fingerprint = record['peer']['fingerprint']
    if not any(other['id'] != pair_id and other['peer']['fingerprint'] == fingerprint for other in pairs()):
        remove_peer(fingerprint)
        return
    with _database() as conn:
        conn.execute('DELETE FROM pairs WHERE id = ?', (pair_id,))
    cancel_peer(fingerprint)
    _forget_refusals([pair_id])


def remove(pair_id, *, confirmed=False):
    """Delete this device's pairings with that peer now, without telling it.

    For a peer that will never acknowledge a forget (uninstalled, reset, lost).
    The peer keeps its own pairing; it no longer finds this device in the
    paired relay room, the same as when this device is offline.
    """
    if confirmed is not True:
        raise ValueError('Explicit confirmation is required to remove this pairing from this device')
    remove_peer(get(pair_id)['peer']['fingerprint'])


def remove_peer(fingerprint):
    # The one removal path, for an acknowledged forget and for remove():
    # records with their room, secret and digests (secure_delete overwrites
    # them), legacy trust and running sessions.
    removed = []
    with _database() as conn:
        conn.execute('BEGIN IMMEDIATE')
        for record in _all(conn):
            if record['peer']['fingerprint'] == fingerprint:
                conn.execute('DELETE FROM pairs WHERE id = ?', (record['id'],))
                removed.append(record['id'])
    _untrust(fingerprint)
    cancel_peer(fingerprint)
    _forget_refusals(removed)


async def exchange(channel, pair, peer, *, provider):
    """Authenticate identity and scope, exchange pause/revocation before data."""
    pair = get(pair['id'])  # Management changes override the worker's snapshot.
    if peer['fingerprint'] != pair['peer']['fingerprint']:
        raise ValueError('Paired device identity changed; pair again explicitly')
    active = pair['state'] == 'active' and pair['enabled']
    local = {'pair_id': pair['id'], 'state': pair['state'], 'enabled': active, 'workspace': pair['workspace'],
             'ends_one': True}  # this release can end one pairing and keep the device's others
    from . import satellite
    if satellite.enabled():
        # Said before anything else, so the other device never takes it for
        # a laptop to wait for, even when this handshake ends early (ADR 0509).
        local['satellite'] = True
    if provider:
        await channel.send(local)
        remote = await channel.recv(timeout=60)
    else:
        remote = await channel.recv(timeout=60)
        await channel.send(local)
    if remote.get('pair_id') != pair['id'] or remote.get('workspace') != pair['remote_workspace']:
        raise ValueError('Paired workspace or capability mismatch')
    if pair['state'] == 'forget_pending' or remote.get('state') == 'forget_pending':
        # Exchange an authenticated acknowledgement before deleting credentials.
        await channel.send({'forgotten': pair['id']})
        reply = await channel.recv(timeout=30)
        if reply.get('forgotten') != pair['id']:
            raise ValueError('Forget acknowledgement missing')
        remove_peer(peer['fingerprint'])
        return False
    if 'end_pending' in (pair['state'], remote.get('state')) and remote.get('ends_one') is True:
        await channel.send({'ended': pair['id']})
        reply = await channel.recv(timeout=30)
        if reply.get('ended') != pair['id']:
            raise ValueError('End acknowledgement missing')
        _remove_one(pair['id'])
        return False
    # A release that cannot end one pairing takes this for a pause: nothing
    # syncs, and the pairing ends once that device is updated.
    peer_paused = remote.get('enabled') is not True or remote.get('state') != 'active'
    # Whether the other device is a satellite is learned in the same update
    # that makes it a device seen now, which the Dispatcher would wait for.
    peer_satellite = remote.get('satellite') is True
    update(pair['id'], last_seen=time.time(), last_error='', peer_paused=peer_paused, peer_satellite=peer_satellite)
    pair['peer_satellite'] = peer_satellite
    if not active or peer_paused:
        return False
    # Revocation/pause must not depend on opening an index, compatible model
    # settings, or even the workspace still existing. Only inspect data once
    # both authenticated endpoints have agreed that transfer is enabled.
    if pair['workspace'] not in config.get_known_workspaces():
        raise ValueError('Paired workspace no longer exists; forget or explicitly pair a workspace again')
    from . import sync_delta
    # The manifest reads no vectors, so even a large workspace lists quickly;
    # the other device may still take a while, so wait as long as for data.
    # A satellite is listed only what it takes, and its digest then stays
    # the same while those datasets do (ADR 0509).
    manifest = await asyncio.to_thread(sync_delta.small_manifest if peer_satellite else sync_delta.manifest,
                                       pair['workspace'])
    from . import tag_backlog
    capabilities = sync_delta.extras_offered()
    digest = await asyncio.to_thread(sync_delta.digest, manifest, fact_ends=capabilities.get('fact_ends') is True)
    snapshot = {'digest': digest,
                'delta': sync_delta.offered(), 'storing': sync_delta.storing_offered(), **capabilities,
                # Whether this device tags; a peer that does not leaves its memories to it (ADR 0138).
                'tagging': tag_backlog.deferring() and not capabilities.get('satellite'),
                'last_local_digest': pair.get('local_digest'), 'last_remote_digest': pair.get('remote_digest')}
    own = _local_push
    if own and own[0] == config.get_data_dir() and pair['direction'] in ('both', 'receive'):
        from .config_schema import resolve
        if resolve('sync.push')[0]:
            snapshot['web_push'] = own[1]
    await channel.send(snapshot)
    remote_snapshot = await channel.recv(timeout=sync_delta.WAIT)
    local_digest = snapshot['digest']
    remote_digest = remote_snapshot.get('digest')
    if not isinstance(remote_digest, str) or len(remote_digest) != 64:
        raise ValueError('Malformed paired workspace digest')
    pair['_local_digest'], pair['_remote_digest'] = local_digest, remote_digest
    # Both devices send only what the other lacks; an older peer gets and
    # sends whole workspaces as before.
    pair['_manifest'] = manifest
    pair['_delta'] = sync_delta.offered() is not None and remote_snapshot.get('delta') == sync_delta.offered()
    pair['_storing'] = remote_snapshot.get('storing') is True
    pair['_extras'] = sync_delta.extras_of(remote_snapshot)
    # Rotation and withdrawal also matter on an otherwise idle exchange.
    peer_push = None
    if 'web_push' in pair['_extras'] and pair['direction'] in ('both', 'send'):
        from . import web_push
        peer_push = web_push.subscription(remote_snapshot['web_push'], paired=True)
    if pair.get('peer_push') != peer_push:
        update(pair['id'], peer_push=peer_push)
        pair['peer_push'] = peer_push
    # A satellite takes no memories, so nothing is left to it to tag.
    peer_tags = remote_snapshot.get('tagging') is True and 'satellite' not in pair['_extras']
    if pair.get('peer_tags') is not peer_tags:
        update(pair['id'], peer_tags=peer_tags)
        pair['peer_tags'] = peer_tags
    # A satellite (ADR 0509): said again in the capabilities, for the
    # Dispatcher, which neither waits for one nor sends it claims.
    peer_satellite = peer_satellite or 'satellite' in pair['_extras']
    if pair.get('peer_satellite') is not peer_satellite:
        update(pair['id'], peer_satellite=peer_satellite)
        pair['peer_satellite'] = peer_satellite
    # Whether the peer syncs recordings, so a device that leaves transcription
    # to it can name it (ADR 0512).
    peer_recordings = 'recordings' in pair['_extras']
    if pair.get('peer_recordings') is not peer_recordings:
        update(pair['id'], peer_recordings=peer_recordings)
        pair['peer_recordings'] = peer_recordings
        if peer_recordings:
            _name_waiting_recordings()
    if capabilities.get('satellite') and 'satellites' not in pair['_extras']:
        # An older release would send its memories, facts and snapshots anyway.
        name = peer.get('hostname') or 'The other device'
        raise ValueError(f'{name} runs an Istaryo release that cannot sync with a satellite; update it')
    # Both endpoints must make the SAME decision. One side may have failed to
    # store/acknowledge an earlier transfer even though the other checkpointed.
    changed = (local_digest != pair.get('local_digest') or remote_digest != pair.get('remote_digest')
               or remote_digest != remote_snapshot.get('last_local_digest') or local_digest != remote_snapshot.get('last_remote_digest'))
    return pair if changed else False


def _name_waiting_recordings() -> None:
    """A recording stopped before this pair's first handshake named no
    paired device to transcribe it; now one takes recordings, name it, and
    the next exchange carries it there (ADR 0512). A failure leaves it for
    the next start, as before, and never fails the sync."""
    from . import recordings
    try:
        recordings.assign_waiting()
    except (OSError, ValueError, sqlite3.Error) as error:
        logging.getLogger(__name__).warning('Could not name a paired device to transcribe waiting recordings: %s', error)


_running: dict[str, tuple[asyncio.Task, str]] = {}

# How long an automatic attempt may go without progress: waiting for the
# other device, or for its next chunk. A large sync runs as long as chunks
# keep arriving (ADR 0116).
ATTEMPT_LIMIT = 600

# Seconds between a pair's automatic attempts, counted from the end of the last one.
INTERVAL = 60

# How long the joining device (the higher device id) waits for the opening
# one to answer the key exchange. Longer than the opener's interval: an
# exchange asked for out of turn, as the Dispatcher asks for one to deliver
# its claim (ADR 0224), can start while the opener waits between attempts,
# and must still be in the room when the opener comes back (T-15ek7).
ANSWER_WAIT = INTERVAL + 30


class AttemptFailed(RuntimeError):
    """Why an automatic attempt failed, in words for the paired-device list."""


def _unanswered(pair):
    since = time.strftime('%Y-%m-%d %H:%M', time.localtime(pair['last_seen'] or pair['created_at']))
    return AttemptFailed(f"The other device hasn't answered since {since}; "
                         'it may be offline or have removed this pairing')


def cancel_peer(fingerprint):
    # API and watch each notice persisted changes. Cancel immediately in this
    # process too; other processes notice on their next management tick.
    try:
        current = asyncio.current_task()
    except RuntimeError:
        current = None
    for task, peer_id in list(_running.values()):
        if peer_id == fingerprint and task is not current:
            task.cancel()
    from . import live_link
    live_link.recheck()  # its live link closes now too (ADR 0251)


# What a running attempt is doing, by session event: the stage the paired-device
# list shows, with done/total while records move.
_STAGES = {'waiting': 'connecting', 'connected': 'connecting', 'handshake_sent': 'connecting',
           'comparing': 'comparing', 'reconciling': 'comparing', 'storing': 'storing'}
_PHASES = {'send': 'sending', 'push': 'sending', 'pull': 'receiving', 'receive': 'receiving', 'store': 'storing'}


class _Activity:
    """An attempt's progress, kept on its pair record so any process's
    dashboard can show it; written at most once a second unless the stage
    changes."""

    def __init__(self, pair_id):
        self.pair_id, self.started, self.written, self.stage = pair_id, time.time(), 0.0, ''
        self.sent: dict[str, int] = {}
        self.received: dict[str, int] = {}
        # Deleted here because the other device deleted them, and how many
        # such deletions were refused as too many at once (ADR 0176).
        self.deleted: dict[str, int] = {}
        self.refused = 0

    def event(self, event):
        kind = event['type']
        if kind == 'status' and event.get('status') in _STAGES:
            self.write(_STAGES[event['status']])
        elif kind == 'progress' and event.get('phase') in _PHASES:
            stage = _PHASES[event['phase']]
            if stage == 'sending':
                self.sent[event['dataset']] = event['done']
            self.write(stage, dataset=event['dataset'], done=event['done'], total=event['total'])
        elif kind == 'deleted' and isinstance(event.get('stats'), dict):
            for dataset, count in event['stats'].items():
                if isinstance(count, int):
                    self.deleted[dataset] = self.deleted.get(dataset, 0) + count
        elif kind == 'deletions_refused' and isinstance(event.get('asked'), int):
            self.refused += event['asked']
        elif kind in ('pull_complete', 'push_complete') and isinstance(event.get('stats'), dict):
            for dataset, counts in event['stats'].items():
                if isinstance(counts, dict):
                    self.received[dataset] = self.received.get(dataset, 0) + sum(
                        v for v in counts.values() if isinstance(v, int))

    def write(self, stage, **detail):
        now = time.time()
        if stage == self.stage and now - self.written < 1:
            return
        self.stage, self.written = stage, now
        with contextlib.suppress(ValueError):
            update(self.pair_id, activity={'stage': stage, 'since': self.started, 'at': now, **detail})


# How long a request to exchange now is honoured: a Dispatcher waits at most
# 2 minutes for its claim to reach the paired devices (ADR 0224), and a
# device that does not answer is not asked again in a loop.
EXCHANGE_NOW_SECONDS = 150


def request_exchange(pair_ids=None) -> float:
    """Ask the sync worker, in whichever process runs it, to exchange with
    these pairs (default: every pair) as soon as it can, rather than at its
    next periodic attempt (ADR 0224). Returns when it was asked."""
    now = time.time()
    for pair in pairs():
        if pair_ids is None or pair['id'] in pair_ids:
            with contextlib.suppress(ValueError):
                update(pair['id'], exchange_requested=now)
    return now


def _asked_now(record, now=None) -> bool:
    """Whether an exchange was asked for that has not begun yet, and is recent."""
    now = time.time() if now is None else now
    asked = record.get('exchange_requested') or 0
    return asked > (record.get('last_exchange_began') or 0) and now - asked < EXCHANGE_NOW_SECONDS


async def _attempt(pair):
    from . import sync_ws
    began = time.time()  # A claim recorded after this may miss the exchange's snapshot (ADR 0224).
    identity = sync_ws.get_device_identity()
    policy = sync_ws.SyncPolicy.parse(pair['direction'])
    relay = sync_ws.parse_relay(pair['relay'])
    if identity['fingerprint'] == pair['peer']['fingerprint']:
        raise ValueError('Cannot sync a device with itself')
    provider = identity['fingerprint'] < pair['peer']['fingerprint']
    session = (sync_ws.serve_session(pair['workspace'], policy, relay, pairing=pair) if provider else
               sync_ws.receive_session(relay, pair['room'], pair['secret'], pair['workspace'], policy, pairing=pair,
                                       answer_wait=ANSWER_WAIT))
    errors, unanswered = [], False
    loop = asyncio.get_running_loop()
    activity = _Activity(pair['id'])
    activity.write('connecting')
    try:
        async with asyncio.timeout(ATTEMPT_LIMIT) as limit:
            async for event in session:
                limit.reschedule(loop.time() + ATTEMPT_LIMIT)
                activity.event(event)
                if event['type'] == 'idle':
                    with contextlib.suppress(ValueError):
                        update(pair['id'], last_checked=time.time(), last_exchange_began=began)
                if event['type'] in ('error', 'warning'):
                    errors.append(event.get('message', 'Sync failed'))
                    # The joining side gives up on an unanswered key exchange.
                    unanswered = unanswered or event.get('no_answer') is True
                if event['type'] == 'done' and not errors:
                    fresh = get(pair['id'])
                    if fresh['state'] == 'active' and fresh['enabled']:
                        # Values captured BEFORE the transfer avoid hiding concurrent
                        # writes. Imports may cause one extra deduplicating next pass.
                        now = time.time()
                        delivered = {'last_board_exchange_began': began} if event.get('board_delivered') else {}
                        update(pair['id'], last_sync=now, last_checked=now, last_error='', last_exchange_began=began,
                               last_result={'received': activity.received, 'sent': activity.sent,
                                            **({'deleted': activity.deleted} if activity.deleted else {}),
                                            **({'deletions_refused': activity.refused} if activity.refused else {})},
                               local_digest=pair.get('_local_digest'), remote_digest=pair.get('_remote_digest'),
                               **delivered)
    except TimeoutError:
        # The authenticated exchange records last_seen. Before it, only the
        # opening side's wait for the other device to join has no bound of its own.
        if get(pair['id'])['last_seen'] == pair['last_seen']:
            raise _unanswered(pair) from None
        raise AttemptFailed(f'The sync made no progress for {ATTEMPT_LIMIT // 60} minutes; '
                            'it runs again shortly and continues where it stopped') from None
    finally:
        with contextlib.suppress(ValueError):
            update(pair['id'], activity=None)
    if unanswered:
        raise _unanswered(pair)
    if errors:
        raise AttemptFailed(errors[-1])


async def watch(*, interval=INTERVAL, tick=2):
    """Run while the dashboard/service is alive. No real client setup needed.

    A process-wide OS file lock prevents CLI and API workers in this data
    directory from occupying the same relay roles. Other processes still expose
    controls, and the owner picks them up from SQLite every management tick.
    """
    from . import sync_ws
    from .sync_pair_lock import owner
    with owner() as acquired:
        if not acquired:
            return
        for stale in pairs():
            if stale.get('activity'):
                with contextlib.suppress(ValueError):
                    update(stale['id'], activity=None)
        due, versions = {}, {}
        restarted = set()  # pairs whose last attempt the relay closed for a restart
        try:
            while True:
                records = {p['id']: p for p in pairs()}
                for pair_id, (task, _) in list(_running.items()):
                    record = records.get(pair_id)
                    version = None if record is None else (record['enabled'], record['state'])
                    if version != versions.get(pair_id):
                        task.cancel()
                    if task.done():
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            task.result()
                        _running.pop(pair_id, None)
                        # A relay that closed it for a restart (ADR 0416) takes the
                        # next attempt within seconds; any other end waits the interval.
                        wait = sync_ws.restart_delay() if pair_id in restarted else interval
                        restarted.discard(pair_id)
                        due[pair_id] = time.monotonic() + wait
                        if version != versions.get(pair_id) or (record and _asked_now(record)):
                            due[pair_id] = 0
                for pair_id, record in records.items():
                    if (record['enabled'], record['state']) != versions.get(pair_id) and pair_id not in _running:
                        due[pair_id] = 0
                    if _asked_now(record) and pair_id not in _running:
                        due[pair_id] = 0  # a Dispatcher waits for its claim to reach this device
                    if pair_id in _running or time.monotonic() < due.get(pair_id, 0):
                        continue
                    versions[pair_id] = (record['enabled'], record['state'])

                    async def run(record=record):
                        # A cancellation (pause, forget, remove, shutdown) ends
                        # the attempt quietly; a failure is kept for the user.
                        closed = sync_ws.watch_restarts()
                        try:
                            await _attempt(record)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            problem = str(exc) if isinstance(exc, AttemptFailed) else f'{type(exc).__name__}: {exc}'
                            with contextlib.suppress(ValueError):
                                update(record['id'], last_error=problem[:240])
                        finally:
                            if closed:
                                restarted.add(record['id'])

                    task = asyncio.create_task(run())
                    _running[pair_id] = (task, record['peer']['fingerprint'])
                await asyncio.sleep(tick)
        finally:
            tasks = [task for task, _ in _running.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            _running.clear()


async def run():
    """Take ownership when another dashboard/CLI owner exits."""
    while True:
        await watch()
        await asyncio.sleep(2)
