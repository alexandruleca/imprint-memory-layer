"""Deletions that reach paired devices (ADR 0176).

A device records each memory it deleted on purpose, by key and time, per
workspace, for ``RETENTION``. When two paired devices sync, after they swap
manifests, each tells the other which of the other's memories it deleted:
only keys from the other device's own manifest, so no device learns the ID
of a memory it never held (an ID hashes its content, ADR 0060). The other
device deletes its copy when that copy is older than the deletion, and
records the deletion in turn, with its original time, so it travels on to
the devices beyond. A device never imports a memory older than a deletion it
holds, so one that was away cannot bring it back.

A copy is older when it was recorded before the deletion, by the deleting
device's clock, or at or before the copy the deletion deleted (ADR 0353): a
deletion also records when that copy was recorded at its origin (a memory's
``recorded_at``, a recording's ``started_at``), which every copy synced from
it carries too, so a deletion made on a device whose clock lags still covers
them.

A device that receives from another and never sends to it cannot ask it to
delete anything. It names its deletions to it as refused instead (ADR 0365):
the other device keeps its copies and stops offering those the refusal
covers, and this device keeps each refused deletion, without expiry, for as
long as that device still holds the key and the pairing lasts. A deletion
kept only that way keeps memories out here and is named only as refused,
never asked of another device: one that applied it would record it already
expired.

Which deletions are recorded is decided where they happen: the user's own
deletions of any memory, and the chunks this device recorded that a newer
version of their source replaced. Not a file gone from disk, a scrub (it
would keep a hash of what it removed), a move, a wipe or a migration.
"""
from __future__ import annotations

import math
import sqlite3
import time
from contextlib import contextmanager

from . import config, peer_clock
from .sqlite_rows import fetch

# Datasets whose deletions travel. Recordings belong to the device, not to a
# workspace: their deletions are kept once and every paired workspace carries them.
DATASETS = ('memories', 'recordings', 'reminders')
DEVICE_WIDE = ('recordings', 'reminders')
# Datasets whose manifest lists only what is finished: a key it leaves out may
# still be held, so it does not end a refusal (ADR 0385).
LISTED_WHEN_FINISHED = ('recordings',)
# How long a deletion is kept: a device away longer can bring the memory back.
RETENTION = 180 * 24 * 3600
# One sync never deletes more than this share of a workspace's memories, nor
# fewer than MASS_MIN at most: a larger request is refused and reported, in
# case the other device is broken rather than its user thorough.
MASS_SHARE = 0.5
MASS_MIN = 200


class MassDeletion(Exception):
    """The other device asked to delete more than one sync may."""

    def __init__(self, asked: int, held: int):
        self.asked, self.held = asked, held
        super().__init__(f'The other device asked to delete {asked:,} of the {held:,} memories here; '
                         f'one sync deletes at most half of a workspace, so they were kept')


@contextmanager
def _db():
    directory = config.get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(directory / 'sync-deletions.sqlite3', timeout=10)
    try:
        conn.execute('CREATE TABLE IF NOT EXISTS deletions (workspace TEXT NOT NULL, dataset TEXT NOT NULL, '
                     'key TEXT NOT NULL, deleted_at REAL NOT NULL, PRIMARY KEY (workspace, dataset, key))')
        # What each deletion deleted, by its origin's time (ADR 0353). A table
        # of its own, so an older release still writes ``deletions`` as it did.
        conn.execute('CREATE TABLE IF NOT EXISTS deleted_copies (workspace TEXT NOT NULL, dataset TEXT NOT NULL, '
                     'key TEXT NOT NULL, deleted_at REAL NOT NULL, recorded_at REAL NOT NULL, '
                     'PRIMARY KEY (workspace, dataset, key))')
        # The deletions kept for each pairing whose device sends to this one
        # and is never told of them, while it holds the key (ADR 0365);
        # ``recorded_at`` is the copy deleted, where known. A table of its own,
        # which an older release ignores.
        conn.execute('CREATE TABLE IF NOT EXISTS refusals (workspace TEXT NOT NULL, dataset TEXT NOT NULL, '
                     'pair TEXT NOT NULL, key TEXT NOT NULL, deleted_at REAL NOT NULL, recorded_at REAL, '
                     'PRIMARY KEY (workspace, dataset, pair, key))')
        if str(directory) not in _bounded:
            _bound_kept(conn)
            _bounded.add(str(directory))
        yield conn
        conn.commit()
    finally:
        conn.close()


_bounded: set[str] = set()


def _bound_kept(conn) -> None:
    """Hold the deletion times kept before ADR 0384 to the latest a peer may
    send, once a process: a deletion kept from a time far ahead then expires
    as any other. The copies' times stay as their origins recorded them."""
    latest = peer_clock.latest()
    for table in ('deletions', 'deleted_copies', 'refusals'):
        conn.execute(f'UPDATE {table} SET deleted_at = ? WHERE deleted_at > ?', (latest, latest))


def _workspace(workspace: str | None, dataset: str = 'memories') -> str:
    return '*' if dataset in DEVICE_WIDE else workspace or config.get_active_workspace()


def stamp(value) -> float | None:
    """A time as a positive finite number of seconds, or None."""
    if type(value) in (int, float) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def copy_time(payload: dict) -> float:
    """When a copy was recorded at its origin: its ``recorded_at``, else its
    ``timestamp``, else 0."""
    return stamp(payload.get('recorded_at')) or stamp(payload.get('timestamp')) or 0.0


def copy_latest(payload: dict, *, received: bool = False) -> float:
    """The latest a copy counts as recorded against a deletion's own time
    (ADR 0384): a day past when it was first stored here (its ``timestamp``),
    and never past the latest time a peer may send. A copy just ``received``
    carries the sender's ``timestamp``, so only now's bound holds."""
    latest = peer_clock.latest()
    first = stamp(payload.get('timestamp'))
    if first is not None and not received:
        latest = min(latest, first + peer_clock.AHEAD)
    return latest


def covers(deleted_at: float, deleted_copy: float | None, recorded: float, latest: float = math.inf) -> bool:
    """Whether a deletion covers a copy recorded at ``recorded`` by its
    origin's clock: before the deletion's own time (ADR 0176), with the copy
    counted at ``latest`` at the most (ADR 0384), or at or before the copy it
    deleted, when the deletion says which (ADR 0353): both are its origin's
    times, so that match holds whatever that clock said."""
    return min(recorded, latest) < deleted_at or (deleted_copy is not None and recorded <= deleted_copy)


def record(workspace: str | None, keys, dataset: str = 'memories', at: float | None = None,
           copies: dict | None = None) -> None:
    """Remember that these were deleted here (``at``, default now). A key
    deleted again keeps the later time. ``copies``: when each deleted copy
    was recorded at its origin, where known; the later one is kept."""
    times = keys if isinstance(keys, dict) else dict.fromkeys(keys, at or time.time())
    space = _workspace(workspace, dataset)
    rows = [(space, dataset, key, float(when)) for key, when in times.items() if isinstance(key, str) and key]
    if not rows:
        return
    deleted = [(space, dataset, key, when, stamp((copies or {}).get(key))) for _, _, key, when in rows]
    cutoff = time.time() - RETENTION
    with _db() as conn:
        conn.executemany('INSERT INTO deletions VALUES (?, ?, ?, ?) ON CONFLICT (workspace, dataset, key) '
                         'DO UPDATE SET deleted_at = max(deleted_at, excluded.deleted_at)', rows)
        conn.executemany('INSERT INTO deleted_copies VALUES (?, ?, ?, ?, ?) ON CONFLICT (workspace, dataset, key) '
                         'DO UPDATE SET deleted_at = max(deleted_at, excluded.deleted_at), '
                         'recorded_at = max(recorded_at, excluded.recorded_at)',
                         [row for row in deleted if row[4] is not None])
        conn.execute('DELETE FROM deletions WHERE deleted_at < ?', (cutoff,))
        conn.execute('DELETE FROM deleted_copies WHERE deleted_at < ?', (cutoff,))


def _kept(conn, table: str, column: str, workspace: str, dataset: str, refusals: bool) -> dict[str, float]:
    """``column`` of the kept deletions, by key: ``table``'s within
    ``RETENTION``, with the refusals kept without expiry when asked, the
    latest of each key."""
    query = (f'SELECT key, {column} FROM {table} WHERE workspace = ? AND dataset = ? AND deleted_at >= ? '
             f'AND {column} IS NOT NULL')
    params = [workspace, dataset, time.time() - RETENTION]
    if refusals:
        query += f' UNION ALL SELECT key, {column} FROM refusals WHERE workspace = ? AND dataset = ? ' \
                 f'AND {column} IS NOT NULL'
        params += [workspace, dataset]
    return {row['key']: row['latest'] for row in fetch(
        conn, f'SELECT key, max({column}) AS latest FROM ({query}) GROUP BY key', params)}


def held(workspace: str | None, dataset: str = 'memories', *, refusals: bool = False) -> dict[str, float]:
    """The deletions kept for a workspace, by key: those within ``RETENTION``,
    and with ``refusals`` those kept for a pairing whose device still holds
    them (``refuse``)."""
    with _db() as conn:
        return _kept(conn, 'deletions', 'deleted_at', _workspace(workspace, dataset), dataset, refusals)


def deleted_copies(workspace: str | None, dataset: str = 'memories', *, refusals: bool = False) -> dict[str, float]:
    """When the latest copy the kept deletions deleted was recorded, by key,
    for the deletions that say so; ``refusals`` as for ``held``."""
    with _db() as conn:
        return _kept(conn, 'deleted_copies', 'recorded_at', _workspace(workspace, dataset), dataset, refusals)


def refuse(workspace: str | None, pair: str, refused: dict, copies: dict | None = None, *,
           datasets=DATASETS, held: dict | None = None) -> None:
    """Keep what this device refuses from the device of ``pair``, which
    sends to it and is never told of its deletions (ADR 0365): the deletions
    ``doomed`` named of that device's manifest, with ``copies`` (when each
    copy deleted was recorded). They are kept without expiry and replace
    what was kept for ``pair``, so each lasts until a sync of that pairing
    no longer names it (the other device no longer holds the key, or this
    one holds it again) or the pairing is removed (``forget_pairs``).

    Only ``datasets``, those both devices exchange, are refreshed. A
    recording the other device does not list stays refused, since its
    manifest lists finished recordings only, until this device holds it
    again (``held``, this device's manifest) or the pairing ends (ADR 0385).
    Rows of pairings that no longer exist are swept."""
    with _db() as conn:
        _sweep(conn)
        for dataset in datasets:
            if dataset not in DATASETS:
                continue
            space = _workspace(workspace, dataset)
            said = (copies or {}).get(dataset) or {}
            # A deletion's own time is held to the latest a peer may send (ADR 0384).
            named = {key: when for key, value in ((refused or {}).get(dataset) or {}).items()
                     if (when := _peer_time(value)) is not None}
            if dataset in LISTED_WHEN_FINISHED:
                again = [key for key in ((held or {}).get(dataset) or {}) if isinstance(key, str)]
                conn.executemany('DELETE FROM refusals WHERE workspace = ? AND dataset = ? AND pair = ? AND key = ?',
                                 [(space, dataset, pair, key) for key in again])
            else:
                conn.execute('DELETE FROM refusals WHERE workspace = ? AND dataset = ? AND pair = ?',
                             (space, dataset, pair))
            conn.executemany('INSERT INTO refusals VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (workspace, dataset, pair, key) '
                             'DO UPDATE SET deleted_at = max(deleted_at, excluded.deleted_at), '
                             'recorded_at = max(coalesce(recorded_at, 0), coalesce(excluded.recorded_at, 0))',
                             [(space, dataset, pair, key, when, stamp(said.get(key)))
                              for key, when in named.items()])


def stop_refusing(pair: str) -> None:
    """Drop what was kept for ``pair``: its device is now told of this one's
    deletions, so they reach it as deletions (ADR 0365). What pairings that
    no longer exist kept goes too (ADR 0385)."""
    with _db() as conn:
        _sweep(conn)
        conn.execute('DELETE FROM refusals WHERE pair = ?', (pair,))


def _sweep(conn) -> None:
    """Drop what is kept for pairings that no longer exist: a sync that was
    under way while its pairing was removed, or a removal whose clean-up did
    not finish, leaves nothing behind for long."""
    from . import sync_pairs
    try:
        known = {record['id'] for record in sync_pairs.pairs()}
    except (OSError, sqlite3.Error, ValueError):
        return  # without the list of pairings, nothing is swept this time
    rows = conn.execute('SELECT DISTINCT pair FROM refusals').fetchall()
    gone = [(pair,) for (pair,) in rows if pair not in known]
    if gone:
        conn.executemany('DELETE FROM refusals WHERE pair = ?', gone)


def forget_pairs(pairs) -> None:
    """Drop what was kept for these pairings, which no longer exist."""
    pairs = list(pairs)
    if pairs:
        with _db() as conn:
            conn.executemany('DELETE FROM refusals WHERE pair = ?', [(pair,) for pair in pairs])


def doomed(workspace: str, local: dict, remote: dict, *, refusals: bool = False) -> dict[str, dict[str, float]]:
    """What to ask the other device to delete: of its own manifest, the keys
    deleted here and not held here again. With ``refusals``, also those kept
    only as refusals: what to name as refused, never to ask it to delete."""
    asked: dict[str, dict[str, float]] = {}
    for dataset in DATASETS:
        theirs, here = remote.get(dataset, {}), local.get(dataset, {})
        mine = held(workspace, dataset, refusals=refusals)
        asked[dataset] = {key: when for key, when in mine.items() if key in theirs and key not in here}
    return asked


def copies_of(workspace: str, asked: dict, *, refusals: bool = False) -> dict[str, dict[str, float]]:
    """Of the deletions ``doomed`` names, when each deleted copy was
    recorded, where the deletion says so: sent beside them (ADR 0353)."""
    named: dict[str, dict[str, float]] = {}
    for dataset in DATASETS:
        keys = asked.get(dataset) or {}
        if keys:
            known = deleted_copies(workspace, dataset, refusals=refusals)
            named[dataset] = {key: known[key] for key in keys if key in known}
    return named


def blocked(workspace: str, records: list[dict]) -> set[str]:
    """The incoming memories older than a deletion this device holds, or a
    refusal it keeps: they are not stored again."""
    deleted = held(workspace, refusals=True)
    if not deleted:
        return set()
    copies = deleted_copies(workspace, refusals=True)
    return {record['id'] for record in records if record.get('id') in deleted
            and covers(deleted[record['id']], copies.get(record['id']), copy_time(record),
                       copy_latest(record, received=True))}


def _peer_time(value) -> float | None:
    """A deletion's time another device sent, held to the latest a peer's
    time may be (ADR 0384); None when it is no time."""
    when = stamp(value)
    return None if when is None else peer_clock.bounded(when)


def _named(requested: dict, local: dict, copies: dict | None) -> tuple[dict, dict]:
    """Of the deletions another device named, by dataset, those of keys held
    here with a valid time; and the times it sent of the copies they deleted.
    A deletion's time is held to the latest a peer's time may be (ADR 0384);
    a copy's time stays as its origin recorded it."""
    asked = {dataset: {key: when for key, value in (requested.get(dataset) or {}).items()
                       if key in local.get(dataset, {}) and (when := _peer_time(value)) is not None}
             for dataset in DATASETS}
    said = {dataset: {key: stamp(value) for key, value in ((copies or {}).get(dataset) or {}).items()
                      if key in asked[dataset] and stamp(value) is not None} for dataset in DATASETS}
    return asked, said


def _covered(workspace: str, asked: dict, said: dict) -> dict[str, dict[str, float]]:
    """The copies held here that the deletions asked cover (``covers``), with
    when each was recorded at its origin."""
    found: dict[str, dict[str, float]] = {dataset: {} for dataset in DATASETS}
    if asked['memories']:
        from . import vectorstore as vs
        payloads = vs.retrieve_payloads(list(asked['memories']), ['_mid', 'recorded_at', 'timestamp'], workspace,
                                        with_vectors=False)
        for pl in payloads:
            mid = pl.get('_mid')
            if mid in asked['memories'] and covers(asked['memories'][mid], said['memories'].get(mid), copy_time(pl),
                                                   copy_latest(pl)):
                found['memories'][mid] = copy_time(pl)
    if asked['recordings']:
        from . import recordings
        for rid, when in asked['recordings'].items():
            try:
                started = float(recordings.get(rid).get('started_at') or 0)
            except (KeyError, TypeError, ValueError):
                continue
            if covers(when, said['recordings'].get(rid), started):
                found['recordings'][rid] = started
    if asked.get('reminders'):
        from . import schedule
        for key, when in asked['reminders'].items():
            stamp = schedule.copy_changed_at(key)
            if stamp is None:
                continue
            if covers(when, said['reminders'].get(key), stamp):
                found['reminders'][key] = stamp
    return found


def apply(workspace: str, requested: dict, local: dict, copies: dict | None = None) -> dict[str, list[str]]:
    """Delete what the other device deleted, of what this device holds, when
    the deletion covers this copy (``covers``; ``copies``: when each copy it
    deleted was recorded, as the other device sent them); record each
    deletion so it travels on. Returns the keys deleted, per dataset. Raises
    :class:`MassDeletion`, deleting nothing, when a request is too large."""
    asked, said = _named(requested, local, copies)
    for dataset, keys in asked.items():
        count = len([key for key in local.get(dataset, {}) if '#' not in key])
        if len(keys) > max(MASS_MIN, MASS_SHARE * count):
            raise MassDeletion(len(keys), count)
    # When each copy deleted here was recorded: the deletion travels on with
    # it, so devices beyond compare origin times too.
    deleted = _covered(workspace, asked, said)
    if deleted['memories']:
        from . import vectorstore as vs
        vs.delete_memories(list(deleted['memories']), workspace)
    if deleted['recordings']:
        from . import recording_sync
        for rid in deleted['recordings']:
            recording_sync.delete_local(rid)
    if deleted.get('reminders'):
        from . import schedule
        for key in deleted['reminders']:
            schedule.delete_local(key)
    for dataset, found in deleted.items():
        record(workspace, {key: asked[dataset][key] for key in found}, dataset=dataset,
               copies={key: max(said[dataset].get(key) or 0.0, found[key]) for key in found})
    return {dataset: list(found) for dataset, found in deleted.items() if found}


def withheld(workspace: str, refused: dict, local: dict, copies: dict | None = None) -> dict[str, set[str]]:
    """What not to send a device that refused it (ADR 0365): of the keys it
    named, by their deletions' times and ``copies``, those held here whose
    copy the refusal covers. A copy recorded later is still sent. Nothing is
    deleted or recorded here: on a one-way pairing the receiving device's
    deletions never change the sender's data."""
    asked, said = _named(refused, local, copies)
    return {dataset: set(found) for dataset, found in _covered(workspace, asked, said).items() if found}
