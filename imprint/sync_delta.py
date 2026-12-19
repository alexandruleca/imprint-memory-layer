"""Paired devices send each other only what the other lacks, in chunks that
are stored as they arrive (ADR 0116).

Each side lists what sync can change, per record, without reading vectors:
its manifest. The devices swap manifests, and each sends the records the
other does not have or has an older version of. The records travel as
complete small streams, each stored and acknowledged before the next, so an
interrupted sync keeps what arrived and the next one sends only the rest.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import threading
import zlib

from . import config
from .sqlite_rows import fetch

# Advertised in the paired exchange; both devices must speak it.
VERSION = 1
# Memories (with their vectors, roughly 20 kB each) or facts per chunk.
CHUNK_RECORDS = 200
# How long either side waits for the other's next frame: while it builds its
# manifest, reads a chunk or stores one.
WAIT = 600
# Records the sender's Privacy Filter goes over between checks for a
# stopped session (ADR 0122): bounds how long a cancelled sync waits for it.
FILTER_SLICE = 25
DATASETS = ('memories', 'facts', 'sources', 'core', 'placements', 'organize', 'backlog', 'registry', 'recordings', 'tasks',
            'artifacts', 'notes', 'reminders')
# Datasets a device receives only when its handshake offers each: core
# memories (ADR 0129), placement rules and Organize's proposals (ADR 0134),
# the memories that wait for LLM tagging (ADR 0138), skills and personas
# (ADR 0168), meeting recordings, offered only when sync.recordings is on
# (ADR 0177), the workspace's Board of Tasks (ADR 0209), its Artifacts,
# offered while artifacts.sync is on (ADR 0408), the person's Notes,
# offered while sync.notes is on (ADR 0444), and reminders (ADR 0513).
EXTRAS = ('core', 'placements', 'organize', 'backlog', 'registry', 'recordings', 'tasks', 'artifacts', 'notes', 'reminders')
# What a satellite (ADR 0509) offers and takes: the person's small datasets,
# none that holds or places memories.
SATELLITE_EXTRAS = ('core', 'registry', 'recordings', 'tasks', 'artifacts', 'notes', 'reminders')
# Never sent to a satellite, nor taken from one: memories with their
# vectors, facts, source snapshots and the memories that wait for tagging.
MEMORY_DATASETS = ('memories', 'facts', 'sources', 'backlog')
# Skills and personas go in streams of at most this many bytes of files.
REGISTRY_CHUNK_BYTES = 4 * 1024 * 1024


def offered() -> int | None:
    """The version this device offers in the paired exchange."""
    return VERSION


def storing_offered() -> bool:
    """Whether this device, sending, takes ``storing`` frames while it waits
    for an acknowledgement. 0.36.0 refused them, so a device sends them only
    to one that offers this."""
    return True


def extras_offered() -> dict[str, bool]:
    """The extra datasets this device exchanges, as its handshake says them
    (``core``: ADR 0129). A device that does not offer one is sent none of
    it: its importer would refuse the dataset. ``core_tiers``: this device
    tells guidelines from recorded core memories (ADR 0143). ``deletions``:
    it swaps deletions after the manifests (ADR 0176). ``fact_ends``: it can
    update the end of a fact it already holds. ``satellites``: it sends a
    satellite only what a satellite takes (ADR 0509). ``satellite``, said only
    by a satellite: it takes no memories, facts or source snapshots."""
    from . import person_notes_sync, recording_sync, satellite
    from .artifacts import sync as artifact_sync
    small = satellite.enabled()
    offered = {**{dataset: not small or dataset in SATELLITE_EXTRAS for dataset in EXTRAS},
               'recordings': recording_sync.enabled(), 'artifacts': artifact_sync.enabled(),
               'notes': person_notes_sync.enabled(), 'core_tiers': True, 'deletions': True, 'fact_ends': True,
               'satellites': True}
    if small:
        offered['satellite'] = True
    return offered


def paired_datasets() -> frozenset:
    """The record datasets this device takes from a paired device: memories,
    facts and the extras its own handshake offers (``extras_offered``), and
    no others, whatever the other device sends. A satellite takes no
    memories or facts (ADR 0509)."""
    offered = extras_offered()
    taken = frozenset() if offered.get('satellite') else frozenset(('memories', 'facts'))
    return taken | {dataset for dataset in EXTRAS if offered.get(dataset)}


def extras_of(snapshot: dict) -> frozenset:
    """The extra datasets and capabilities a peer's handshake offers.
    Core memories go only to a peer that tells
    guidelines from records: an older one would hand every record to its
    sessions as an approved core memory (ADR 0143)."""
    offered = {dataset for dataset in EXTRAS if snapshot.get(dataset) is True}
    if snapshot.get('core_tiers') is not True:
        offered.discard('core')
    offered.update(feature for feature in ('deletions', 'fact_ends', 'satellites') if snapshot.get(feature) is True)
    # Only the name, never the subscription, travels with dataset flags.
    if isinstance(snapshot.get('web_push'), dict):
        offered.add('web_push')
    if snapshot.get('satellite') is True:
        # A satellite is sent only the small datasets, whatever else it lists.
        offered = {name for name in offered if name not in EXTRAS or name in SATELLITE_EXTRAS} | {'satellite'}
    return frozenset(offered)
MANIFEST_BYTES = 256 * 1024 * 1024


def _fact_key(row) -> str:
    return json.dumps([row['subject'], row['predicate'], row['object'], row['valid_from']], ensure_ascii=False)


def _source_key(meta: dict) -> str:
    return json.dumps([meta['project'], meta['source']], ensure_ascii=False)


def manifest(workspace: str) -> dict[str, dict[str, float]]:
    """Every record sync can change, by key, with the version the importer
    compares: a memory's classification stamp (ADR 0051), a snapshot's update
    time, or a fact's end time (zero while open). Fields the importer never
    overwrites are left out, so records that differ only in those are not
    sent again and again. Reads no vectors. A satellite lists only its
    small datasets, and reads neither Qdrant nor the graph (ADR 0509)."""
    from . import satellite
    if satellite.enabled():
        return small_manifest(workspace)
    from . import source_snapshots
    from . import vectorstore as vs

    memories: dict[str, float] = {}
    # Memories that wait for LLM tagging (ADR 0138): a device that tags takes them.
    backlog: dict[str, float] = {}
    for pl in vs._scroll_all(['_mid', 'tagged_at', 'tag_pending'], workspace=workspace):
        if pl.get('_mid'):
            memories[pl['_mid']] = float(pl.get('tagged_at') or 0)
            if pl.get('tag_pending') and not pl.get('tagged_at'):
                backlog[pl['_mid']] = 0.0
    facts: dict[str, float] = {}
    try:
        from . import imprint_graph as kg
    except Exception:
        kg = None
    if kg is not None:
        with kg._connection(workspace) as conn:
            for row in fetch(conn, 'SELECT subject, predicate, object, valid_from, ended FROM facts'):
                key = _fact_key(row)
                facts[key] = max(facts.get(key, 0.0), row['ended'] or 0.0)
    # A source a purge excluded is not offered, even while an interrupted
    # purge left its snapshot here (ADR 0015).
    sources = {_source_key(meta): float(meta['updated_at'])
               for meta in source_snapshots.shareable(source_snapshots.list_versions(workspace), workspace)}
    from . import organize, placement_sync
    return {'memories': memories, 'facts': facts, 'sources': sources, 'placements': placement_sync.manifest(workspace),
            'organize': organize.manifest(workspace), 'backlog': backlog, **_small_manifest(workspace)}


def small_manifest(workspace: str) -> dict[str, dict[str, float]]:
    """The manifest of a satellite, and the one a device lists for a
    satellite peer: its small datasets alone, so no key of a memory, fact or
    source snapshot reaches the satellite (ADR 0509)."""
    return {**{dataset: {} for dataset in DATASETS}, **_small_manifest(workspace)}


def _small_manifest(workspace: str) -> dict[str, dict[str, float]]:
    """The datasets a satellite holds too. Core memories, skills and personas
    belong to no workspace: every paired workspace carries them."""
    from . import core_memories, person_notes_sync, recording_sync, registry, schedule, tasks
    from .artifacts import sync as artifact_sync
    return {'core': core_memories.manifest(), 'registry': registry.manifest(), 'recordings': recording_sync.manifest(),
            'tasks': tasks.sync_manifest(workspace), 'artifacts': artifact_sync.manifest(workspace),
            'notes': person_notes_sync.manifest(workspace), 'reminders': schedule.manifest()}


def digest(local: dict, *, fact_ends: bool = False) -> str:
    """Hash the manifest and whether an existing fact's end can be updated."""
    h = hashlib.sha256()
    if fact_ends:
        # An upgrade can make an end transferable even when the keys and
        # versions are the same as in the previous exchange.
        h.update(b'fact_ends\x00')
    for dataset in DATASETS:
        entries = local.get(dataset, {})
        for key in sorted(entries):
            h.update(json.dumps([dataset, key, entries[key]]).encode())
    return h.hexdigest()


def wanted(local: dict, remote: dict) -> dict[str, list[str]]:
    """The keys to send: held here, and missing there or older there."""
    return {dataset: sorted(key for key, version in local.get(dataset, {}).items()
                            if key not in remote.get(dataset, {}) or version > remote[dataset][key])
            for dataset in DATASETS}


def satellite_recordings(keys: list[str], remote: dict[str, float]) -> list[str]:
    """The recording keys a satellite is sent: newer versions of the
    recordings it lists, such as the transcript of one it made, and never
    the audio of this device's own meetings (ADR 0517)."""
    held = {key.split('#', 1)[0] for key in remote}
    return [key for key in keys if key.split('#', 1)[0] in held]


def withhold(keys: dict[str, list[str]], withheld: dict) -> dict[str, list[str]]:
    """The keys to send without what the other device refused
    (``sync_deletions.withheld``, ADR 0365): a memory, and its wait for
    tagging; a recording, and its audio."""
    memories, recordings = withheld.get('memories') or set(), withheld.get('recordings') or set()
    if not memories and not recordings:
        return keys
    return {**keys, 'memories': [key for key in keys.get('memories', []) if key not in memories],
            'backlog': [key for key in keys.get('backlog', []) if key not in memories],
            'recordings': [key for key in keys.get('recordings', []) if key.split('#', 1)[0] not in recordings]}


def encode(local: dict) -> str:
    return base64.b64encode(zlib.compress(json.dumps(local, separators=(',', ':')).encode(), 6)).decode('ascii')


def decode(data: object) -> dict[str, dict[str, float]]:
    """A peer's manifest, or ValueError."""
    if not isinstance(data, str):
        raise ValueError('The other device sent a malformed manifest')
    inflate = zlib.decompressobj()
    try:
        raw = inflate.decompress(base64.b64decode(data, validate=True), MANIFEST_BYTES)
    except (ValueError, zlib.error):
        raise ValueError('The other device sent a malformed manifest') from None
    if inflate.unconsumed_tail:
        raise ValueError('The other device sent an oversized manifest')
    try:
        remote = json.loads(raw)
    except ValueError:
        raise ValueError('The other device sent a malformed manifest') from None
    if not isinstance(remote, dict) or not all(
            isinstance(remote.get(dataset, {}), dict)
            and all(isinstance(k, str) and type(v) in (int, float) for k, v in remote.get(dataset, {}).items())
            for dataset in DATASETS):
        raise ValueError('The other device sent a malformed manifest')
    return {dataset: remote.get(dataset, {}) for dataset in DATASETS}


def _stream(memories=(), facts=(), snapshot=(), **extras) -> list[str]:
    """A complete small stream, the format a full sync sends. The extra
    datasets (``EXTRAS``) only go to a device that offers them."""
    extras = {dataset: list(records) for dataset, records in extras.items() if records}
    datasets = {'memories': len(memories), 'facts': len(facts), **{d: len(r) for d, r in extras.items()}}
    frames = [{'kind': 'meta', 'datasets': datasets, 'vectors': True}]
    if memories:
        frames.append({'kind': 'batch', 'dataset': 'memories', 'seq': 1, 'records': list(memories)})
    if facts:
        frames.append({'kind': 'batch', 'dataset': 'facts', 'seq': 1, 'records': list(facts)})
    for dataset, records in extras.items():
        frames.append({'kind': 'batch', 'dataset': dataset, 'seq': 1, 'records': records})
    frames.extend(snapshot)
    frames.append({'kind': 'done'})
    return [json.dumps(frame, separators=(',', ':')) for frame in frames]


class Stopped(Exception):
    """The session ended while a chunk was being prepared."""


def export_chunks(workspace: str, keys: dict[str, list[str]], stop: threading.Event | None = None, *,
                  peer_identity: str | None = None):
    """The wanted records as small streams: memories and facts by
    ``CHUNK_RECORDS``, each source snapshot on its own. ``stop`` set ends
    the Privacy Filter's pass over a chunk at the next slice, raising
    :class:`Stopped`. Each dataset imports what it reads only when it has
    records to send, so a satellite never loads Qdrant's client (ADR 0509)."""
    # Rules first: the memories that follow are placed by them on arrival.
    for dataset in ('placements', 'organize'):
        if keys.get(dataset):
            from . import organize, placement_sync
            export = placement_sync.export if dataset == 'placements' else organize.export
            records = export(workspace, keys[dataset])
            for start in range(0, len(records), CHUNK_RECORDS):
                yield _stream(**{dataset: records[start:start + CHUNK_RECORDS]})

    # Notes before their searchable copies, so a project the person picked is known first.
    if keys.get('notes'):
        from . import person_notes_sync
        for records in person_notes_sync.export(workspace, keys['notes']):
            yield _stream(notes=records)

    mids = keys.get('memories', [])
    if mids:
        from . import sync_ws
        from . import vectorstore as vs
        from .device import TRANSFER_FIELDS
        identity = config.embedding_identity()
    for start in range(0, len(mids), CHUNK_RECORDS):
        records = [sync_ws.memory_record(pl, identity, peer_identity) for pl in vs.retrieve_payloads(
            mids[start:start + CHUNK_RECORDS], sync_ws.MEMORY_FIELDS + TRANSFER_FIELDS, workspace, with_vectors=True)]
        if records:
            # A GPU here runs the Privacy Filter for the other device (ADR 0122).
            filtered = []
            for at in range(0, len(records), FILTER_SLICE):
                if stop is not None and stop.is_set():
                    raise Stopped()
                filtered += vs.filtered_for_peer(records[at:at + FILTER_SLICE])
            yield _stream(memories=filtered)

    # After the memories, so the other device holds each one it is told waits.
    waiting = keys.get('backlog', [])
    for start in range(0, len(waiting), CHUNK_RECORDS * 8):
        yield _stream(backlog=[{'id': mid} for mid in waiting[start:start + CHUNK_RECORDS * 8]])

    wanted_facts = set(keys.get('facts', []))
    if wanted_facts:
        from . import imprint_graph as kg
        with kg._connection(workspace) as conn:
            rows = conn.execute('SELECT subject, predicate, object, valid_from, ended, source, recorded_device '
                                'FROM facts').fetchall()
        facts = [{'subject': r['subject'], 'predicate': r['predicate'], 'object': r['object'],
                  'valid_from': r['valid_from'], 'ended': r['ended'], 'source': r['source'] or '',
                  'recorded_device': json.loads(r['recorded_device'] or '{}')}
                 for r in rows if _fact_key(r) in wanted_facts]
        for start in range(0, len(facts), CHUNK_RECORDS):
            yield _stream(facts=facts[start:start + CHUNK_RECORDS])

    wanted_sources = set(keys.get('sources', []))
    if wanted_sources:
        from . import source_snapshots
    for meta in source_snapshots.list_metadata(workspace) if wanted_sources else ():
        if _source_key(meta) in wanted_sources:
            # Nothing, when a purge excluded the source after the manifests were swapped.
            parts = list(source_snapshots.export_parts(workspace, [meta]))
            if parts:
                yield _stream(snapshot=parts)

    if keys.get('core'):
        from . import core_memories
        records = core_memories.export(keys['core'])
        for start in range(0, len(records), CHUNK_RECORDS):
            yield _stream(core=records[start:start + CHUNK_RECORDS])

    # Reminders belong to no workspace, like core memories (ADR 0513).
    if keys.get('reminders'):
        from . import schedule
        records = schedule.export(keys['reminders'])
        for start in range(0, len(records), CHUNK_RECORDS):
            yield _stream(reminders=records[start:start + CHUNK_RECORDS])

    # Meeting recordings (ADR 0177): one piece of audio per stream, counted
    # in bytes, so a large recording on a slow link keeps showing progress.
    if keys.get('recordings'):
        from . import recording_sync
        for record in recording_sync.export(keys['recordings']):
            stream = _stream(recordings=[record])
            first = json.loads(stream[0])
            data = record['data']
            first['datasets']['recordings'] = len(data) // 4 * 3 - data[-2:].count('=') if data else 0
            stream[0] = json.dumps(first, separators=(',', ':'))
            yield stream

    # The Board (ADR 0209): events first, oldest first, then leases, settings and read marks.
    if keys.get('tasks'):
        from . import tasks
        records = tasks.sync_export(keys['tasks'], workspace)
        for start in range(0, len(records), CHUNK_RECORDS):
            yield _stream(tasks=records[start:start + CHUNK_RECORDS])

    # Artifacts (ADR 0408): the deletions together, the other events, then
    # the files' pieces, at most 1 MiB of them a stream.
    if keys.get('artifacts'):
        from .artifacts import sync as artifact_sync
        for records in artifact_sync.export(workspace, keys['artifacts'], CHUNK_RECORDS):
            yield _stream(artifacts=records)

    if keys.get('registry'):
        from . import registry
        batch, size = [], 0
        for record in registry.export(keys['registry']):
            weight = sum(len(text.encode('utf-8')) for text in record['files'].values())
            if batch and (size + weight > REGISTRY_CHUNK_BYTES or len(batch) >= CHUNK_RECORDS):
                yield _stream(registry=batch)
                batch, size = [], 0
            batch.append(record)
            size += weight
        if batch:
            yield _stream(registry=batch)


async def reconcile(channel, workspace: str, local: dict, *, provider: bool, provider_sends: bool,
                    consumer_sends: bool, cancel: asyncio.Event, result: dict, storing: bool = False,
                    extras: frozenset = frozenset(), pair: str = '', peer_identity: str | None = None):
    """Swap manifests, then send what the other device lacks: the provider's
    records first, then the consumer's. Yields ``progress`` events, and a
    ``storing`` status while either side stores a chunk; sets
    ``result['received']`` to what this side stored. ``storing``: the other
    device takes ``storing`` frames (``storing_offered``). ``extras``: the
    extra datasets it exchanges (``extras_of``); of the others none are sent.
    ``pair``: the pairing's id, under which this device keeps what it
    refuses from the other device (``sync_deletions.refuse``)."""
    if 'fact_ends' not in extras:
        # A previous release imports new facts but cannot update an existing
        # fact's end. Keep its membership-only comparison on both sides.
        local = {**local, 'facts': dict.fromkeys(local.get('facts', {}), 0.0)}
    if 'satellite' in extras:
        # A satellite is not shown what it may not take either: a manifest's
        # keys name facts and source snapshots (ADR 0509).
        local = {dataset: records if dataset in SATELLITE_EXTRAS else {} for dataset, records in local.items()}
    if provider:
        await channel.send({'kind': 'manifest', 'data': await asyncio.to_thread(encode, local)})
        remote = await asyncio.to_thread(decode, (await channel.recv(timeout=WAIT)).get('data'))
    else:
        remote = await asyncio.to_thread(decode, (await channel.recv(timeout=WAIT)).get('data'))
        await channel.send({'kind': 'manifest', 'data': await asyncio.to_thread(encode, local)})
    withheld: dict[str, set[str]] = {}
    if 'deletions' in extras:
        # ADR 0176: each device names, of the other's own manifest, what it
        # deleted, in the direction data may flow. Nothing it lacks is named.
        from . import sync_deletions
        sends, receives = (provider_sends, consumer_sends) if provider else (consumer_sends, provider_sends)
        mine = await asyncio.to_thread(sync_deletions.doomed, workspace, local, remote) if sends else {}
        # Beside them, when each deleted copy was recorded (ADR 0353). An older
        # release reads only ``data``, and sends no ``copies``: its deletions
        # are compared by their time, as before.
        copies = await asyncio.to_thread(sync_deletions.copies_of, workspace, mine) if mine else {}
        message = {'kind': 'deletions', 'data': encode(mine)}
        if any(copies.values()):
            message['copies'] = encode(copies)
        # What it receives and does not ask the other device to delete, it
        # names as refused: all its deletions when it only receives, else
        # those it keeps only as refusals. The other device keeps its copies
        # and stops offering them (ADR 0365). A deletion kept only as a
        # refusal never goes in ``data``: a device that applied it would
        # record it already expired, and take the memory back from another.
        refused: dict[str, dict[str, float]] = {}
        if receives:
            kept = await asyncio.to_thread(sync_deletions.doomed, workspace, local, remote, refusals=True)
            refused = {dataset: {key: when for key, when in keys.items() if key not in mine.get(dataset, {})}
                       for dataset, keys in kept.items()}
        refused_here = await asyncio.to_thread(sync_deletions.copies_of, workspace, refused,
                                               refusals=True) if refused else {}
        # Kept for the pairing while this device only receives; once it also
        # sends, its deletions reach the other device and nothing is kept.
        # Only the datasets both devices exchange are refreshed, and a key the
        # other device does not list now keeps its refusal (ADR 0385).
        refuses = receives and not sends
        if refuses:
            exchanged = [dataset for dataset in sync_deletions.DATASETS
                         if dataset not in sync_deletions.DEVICE_WIDE or dataset in extras]
            await asyncio.to_thread(sync_deletions.refuse, workspace, pair, refused, refused_here,
                                    datasets=exchanged, held=local)
        elif pair:
            await asyncio.to_thread(sync_deletions.stop_refusing, pair)
        if any(refused.values()):
            # An older sender reads neither field and keeps sending them.
            message['refused'] = encode(refused)
            if any(refused_here.values()):
                message['refused_copies'] = encode(refused_here)
        if provider:
            await channel.send(message)
            frame = await channel.recv(timeout=WAIT)
        else:
            frame = await channel.recv(timeout=WAIT)
            await channel.send(message)
        theirs = decode(frame.get('data'))
        their_copies = decode(frame['copies']) if frame.get('copies') is not None else {}
        their_refusals = decode(frame['refused']) if frame.get('refused') is not None else {}
        refused_copies = decode(frame['refused_copies']) if frame.get('refused_copies') is not None else {}
        # The other device deletes those, or sends them back when its copy is
        # newer; what this one refuses comes only when the other's copy is newer.
        named = {dataset: {**mine.get(dataset, {}), **refused.get(dataset, {})} for dataset in DATASETS}
        remote = {dataset: {key: version for key, version in remote.get(dataset, {}).items()
                            if key not in named[dataset]} for dataset in DATASETS}
        if receives and any(theirs.get(dataset) for dataset in sync_deletions.DATASETS):
            try:
                gone = await asyncio.to_thread(sync_deletions.apply, workspace, theirs, local, their_copies)
            except sync_deletions.MassDeletion as refused:
                result['deletions_refused'] = refused.asked
                yield {'type': 'deletions_refused', 'asked': refused.asked, 'message': str(refused)}
            else:
                if any(gone.values()):
                    local = {dataset: {key: version for key, version in local.get(dataset, {}).items()
                                       if key not in set(gone.get(dataset, ()))} for dataset in DATASETS}
                    result['deleted'] = {dataset: len(keys) for dataset, keys in gone.items() if keys}
                    yield {'type': 'deleted', 'stats': result['deleted']}
        if sends and any(their_refusals.get(dataset) for dataset in sync_deletions.DATASETS):
            withheld = await asyncio.to_thread(sync_deletions.withheld, workspace, their_refusals, local,
                                               refused_copies)
    for sender_is_provider, active in ((True, provider_sends), (False, consumer_sends)):
        if not active:
            continue
        if sender_is_provider == provider:
            keys = withhold(await asyncio.to_thread(wanted, local, remote), withheld)
            for dataset in EXTRAS:
                if dataset not in extras:
                    keys[dataset] = []
            if 'satellite' in extras:
                for dataset in MEMORY_DATASETS:
                    keys[dataset] = []
                keys['recordings'] = satellite_recordings(keys.get('recordings', []), remote.get('recordings', {}))
            if keys.get('recordings'):
                # From where each recording's audio goes, by what the other device holds.
                from . import recording_sync
                keys['recordings'] = await asyncio.to_thread(recording_sync.plan, keys['recordings'],
                                                             remote.get('recordings', {}))
            if keys.get('artifacts'):
                # The files the other device asks for, and those its new Versions bring.
                from .artifacts import sync as artifact_sync
                keys['artifacts'] = await asyncio.to_thread(artifact_sync.plan, workspace, keys['artifacts'],
                                                            remote.get('artifacts', {}))
            async for event in _send(channel, workspace, keys, cancel, peer_identity=peer_identity):
                yield event
        else:
            due = await asyncio.to_thread(wanted, remote, local)
            async for event in _receive(channel, workspace, due, cancel, result, storing, paired_datasets()):
                yield event


async def _send(channel, workspace: str, keys: dict, cancel: asyncio.Event, peer_identity: str | None = None):
    """Send the wanted records chunk by chunk, each acknowledged before the
    next. The next chunk is read and filtered in a thread while the other
    device stores the last one, at most one chunk ahead (ADR 0122); the
    frames and their order are those of a sender without it. When the send
    ends early, the chunk being prepared is dropped and its thread awaited."""
    from .sync_ws import _check_cancel, _printable
    totals = {dataset: len(keys[dataset]) for dataset in ('memories', 'facts')}
    if keys.get('recordings'):
        from . import recording_sync
        totals['recordings'] = await asyncio.to_thread(recording_sync.pending_bytes, keys['recordings'])
    if keys.get('artifacts'):
        from .artifacts import sync as artifact_sync
        totals['artifacts'] = await asyncio.to_thread(artifact_sync.pending, workspace, keys['artifacts'])
    sent = dict.fromkeys(totals, 0)
    stop = threading.Event()
    chunks = export_chunks(workspace, keys, stop=stop, peer_identity=peer_identity)
    prepare = lambda: asyncio.ensure_future(asyncio.to_thread(next, chunks, None))  # noqa: E731
    ahead = None
    seq = 0
    try:
        ahead = prepare()
        while True:
            _check_cancel(cancel)
            # Shielded: cancelling the send must not orphan the thread. A
            # cancelled session stops waiting for the chunk at once.
            cancelled = asyncio.ensure_future(cancel.wait())
            try:
                await asyncio.wait({ahead, cancelled}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                cancelled.cancel()
            _check_cancel(cancel)
            lines, ahead = ahead.result(), None
            if lines is None:
                break
            seq += 1
            for line in lines:
                await channel.send_line(line)
            ahead = prepare()
            # Storing a chunk can outlast WAIT (Privacy Filter runs on every
            # record); the other device says it is still at it.
            ack = await channel.recv(timeout=WAIT)
            while ack.get('kind') == 'storing' and ack.get('seq') == seq:
                yield {'type': 'status', 'status': 'storing'}
                ack = await channel.recv(timeout=WAIT)
            if ack.get('kind') != 'ack' or ack.get('seq') != seq or ack.get('error'):
                raise RuntimeError(f"The other device did not store the sync: {_printable(ack.get('error') or 'no acknowledgement')}")
            for dataset, count in json.loads(lines[0])['datasets'].items():
                if count and dataset in sent:
                    sent[dataset] += count
                    yield {'type': 'progress', 'phase': 'send', 'dataset': dataset, 'done': sent[dataset], 'total': totals[dataset]}
        await channel.send({'kind': 'end', 'chunks': seq})
    finally:
        stop.set()
        if ahead is not None:
            # The thread cannot be interrupted; it stops at the next slice.
            await asyncio.wait({ahead})
            if not ahead.cancelled():
                ahead.exception()  # Retrieved: the send already ended.
        close = getattr(chunks, 'close', None)
        if close is not None:
            close()


async def _receive(channel, workspace: str, keys: dict, cancel: asyncio.Event, result: dict, storing: bool = False,
                   takes: frozenset = frozenset(('memories', 'facts'))):
    from .sync_ws import _check_cancel, _printable, _receive_stream, _store, _temp_buffer
    totals = {dataset: len(keys[dataset]) for dataset in ('memories', 'facts')}
    stats = {'memories': {'inserted': 0, 'updated': 0, 'skipped': 0}, 'facts': {'inserted': 0, 'updated': 0, 'skipped': 0}}
    received = dict.fromkeys(totals, 0)
    seq = 0
    while True:
        _check_cancel(cancel)
        first = await channel.recv(timeout=WAIT)
        if first.get('kind') == 'end':
            if first.get('chunks') != seq:
                raise RuntimeError('The other device ended the sync before sending everything')
            break
        if first.get('kind') == 'error':
            raise RuntimeError(_printable(first.get('message', 'the other device could not export its memories')))
        seq += 1
        fd, path = _temp_buffer()
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                async for _ in _receive_stream(channel, out, 'receive', cancel, first=first, datasets=takes):
                    pass
            stored: dict = {}
            yield {'type': 'status', 'status': 'storing'}
            try:
                async for event in _store(path, workspace, 'store', cancel, stored, takes):
                    if event['type'] == 'status':
                        if storing:
                            await channel.send({'kind': 'storing', 'seq': seq})
                        yield event
            except asyncio.CancelledError:
                raise
            except Exception as e:
                await channel.send({'kind': 'ack', 'seq': seq, 'error': 'the other device could not store the sync'})
                raise RuntimeError(f'Storing failed: {e}') from None
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        for dataset, counts in stored['stats'].items():
            if dataset in stats:
                for key, value in counts.items():
                    stats[dataset][key] = stats[dataset].get(key, 0) + value
        if 'sources' in stored['stats']:
            stats['sources'] = {'imported': stats.get('sources', {}).get('imported', 0)
                                + stored['stats']['sources']['imported']}
        # Deletions of Artifacts refused as too many at once (ADR 0408), reported as memories' are.
        artifacts = stored['stats'].get('artifacts') or {}
        refused, kept = artifacts.pop('deletions_refused', 0), artifacts.pop('held', 0)
        for dataset in EXTRAS:
            if dataset in stored['stats']:
                held = stats.setdefault(dataset, {})
                for key, value in stored['stats'][dataset].items():
                    held[key] = held.get(key, 0) + value
        await channel.send({'kind': 'ack', 'seq': seq})
        if refused:
            from .artifacts import sync as artifact_sync
            result['deletions_refused'] = result.get('deletions_refused', 0) + refused
            yield {'type': 'deletions_refused', 'asked': refused, 'message': artifact_sync.refusal(refused, kept)}
        result['received'] = stats
        for dataset in totals:
            done = sum(stats[dataset].values())
            if done != received[dataset]:
                received[dataset] = done
                yield {'type': 'progress', 'phase': 'receive', 'dataset': dataset, 'done': done, 'total': totals[dataset]}
    result['received'] = stats
