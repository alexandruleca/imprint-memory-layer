---
title: ADR 0375 — Times a paired device sends are held to a day past this device's clock
description: Every time another device sends, a deletion's, a copy's, a recording's, a Board event's or a lease's, is held to at most a day past this device's clock when it arrives, and the Board's clock never moves past that bound, so deletions still expire, later deletions still reach every copy, claims still age and every timestamp keeps the digits peers read.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) — the deletion and copy times a device keeps from another
  - [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) — how far an imported event moves the Board's clock
- Related: [ADR 0353](0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md) (a deletion covers the copy it deleted), [ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md) (refused deletions), [ADR 0360](0360-remote-claim-leases-are-judged-by-when-this-device-received-them.md) (leases judged by when they arrive), [ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md) (a received memory's first-stored time is never later than now), [sync](../sync.md#automatic-sync-between-paired-devices), [threat model](../threat-model.md#what-storage-sync-and-the-board-guarantee)

## Context

Paired devices exchange times from their own clocks.
- A deletion carries when it was made and when the copy it deleted was recorded ([ADR 0353](0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md)).
- A memory carries `recorded_at`, and a recording its `started_at`.
- A Board event carries a hybrid logical clock timestamp, thirteen digits of milliseconds and a four-digit counter, and its `recorded_at` ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
- A claim's lease carries its version, `renewed_at`, its stamp and its holder's last progress ([ADR 0360](0360-remote-claim-leases-are-judged-by-when-this-device-received-them.md)).

These rules compare such times with each other and with this device's clock.
A clock a little ahead is normal, and the rules already allow for it.
Until this record, a time any distance ahead was kept as sent.
Only the first-stored time of a received memory was held to now ([ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md)).
A deletion's retention, the reach of a later deletion, a claim's progress and the Board clock's thirteen digits all depend on those times being near this device's clock.

## Decision

A time another device sends is held to at most **a day** past this device's clock when it arrives (`peer_clock.AHEAD`, [`peer_clock.py`](../../imprint/peer_clock.py)).

- **Deletions.** The deletion time and the deleted copy's time in a deletion another device names or refuses are lowered to that bound before they are applied or kept ([`sync_deletions.py`](../../imprint/sync_deletions.py)).
  A time that is not a positive finite number names no deletion.
  Times kept before this record are held to the bound once a process, so they expire after their retention like any other.
- **Copies.** A received memory's `recorded_at` is lowered to the bound as it is stored ([`device.py`](../../imprint/device.py), `prepare`).
  When a deletion is compared with a copy stored here, the copy's time is also held to a day past its `timestamp`, when it was first stored here, which bounds copies stored before this record.
  A copy just received is held to the bound from now, since its `timestamp` is the sender's.
- **Recordings.** A received recording's `started_at` is lowered to the bound ([`recording_sync.py`](../../imprint/recording_sync.py)).
- **Board events.** An event is kept whatever its timestamp, so nothing a device writes is lost.
  Its `recorded_at` is lowered to the bound, and the Board's clock never moves past the bound for it ([`tasks/merge.py`](../../imprint/tasks/merge.py)).
- **The Board's clock.** It keeps its order when this device's own clock is set back, as before.
  A clock moved past the bound by an import before this record, past anything this device wrote, goes back to this device's own last timestamp.
  A timestamp that would need a fourteenth digit starts again from now ([`tasks/store.py`](../../imprint/tasks/store.py), `_tick`).
- **Leases.** A renewal's version is lowered to the bound, so a version from a clock far ahead cannot hold back the renewals after it.
  A version kept before this record past the bound gives way to the next renewal.
  The holder's progress is held to the renewal's own stamp.

## Rejected alternatives

- **Refuse a Board event or a renewal stamped past the bound until this clock reaches it.**
  The Board's clock keeps its order when a device's clock is set back ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
  So a device whose clock ran days ahead and was then corrected goes on stamping ahead.
  Its peers would refuse every change it makes, and every renewal of its claims, for as long as it had run ahead, and its claims would look abandoned.
  The test where a peer's clock is set back weeks between runs failed this way.
  Keeping the event while never following its clock loses nothing, and bounds what an import can do to this device's clock.
- **Rewrite an imported event's timestamp to the bound.**
  Events are immutable and keyed by id on every device.
  A device that changed one would order it differently from its peers, and the Board's state would differ between them.
- **A bound of minutes, as clock-synchronised systems use.**
  Personal devices are not always synchronised: a clock in the wrong time zone, or one not yet corrected after a sleep, runs hours off.
  A day leaves those working as before.
  The bound only has to stop times far ahead, which no device's own clock gives.
- **Lower stored times only when they are read.**
  A deletion kept far ahead would then never pass its retention.
  Writing the bound once into the stored rows lets it expire.

## Consequences

- A deletion another device dated far ahead is kept with a time at most a day ahead, and expires 180 days after that, like any other.
- A copy dated far ahead is reached by deletions made more than a day after it arrived.
- A Board event from a clock far ahead is kept and shown, and still sorts after this device's events until real time reaches it.
  This device's own timestamps never follow it, so its peers keep taking what it writes.
- A lease from a clock far ahead keeps the claim live while its renewals arrive, as before ([ADR 0360](0360-remote-claim-leases-are-judged-by-when-this-device-received-them.md)).
- **Migration.** Deletion, deleted-copy and refusal times kept past the bound are lowered to it once in each process that opens the store.
  Board clocks and leases are corrected when next used.
  No format changes.
- **Rollback.** An earlier release reads the lowered times as it reads any others.

## Invalidation conditions

- If paired devices come to agree on a common clock, for example by exchanging clock offsets during the handshake, then the bound can shrink to that agreement's precision.
- If a Board event ever needs a timestamp a day or more ahead of the device writing it, then this bound is reopened.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_sync_deletions.py`, `PeerClockTests`:
  - a deletion dated far ahead is applied, kept at the bound and expires after its retention;
  - one kept before the bound is lowered once;
  - a refusal dated far ahead is kept at the bound;
  - a copy dated far ahead, received or stored before this record, is reached by a deletion two days later;
  - a recording's `started_at` is held to the bound.
- `tests/test_tasks_sync.py`, `PeerClockTests`:
  - an event stamped near the end of the thirteen digits is kept, while this clock and the event's `recorded_at` stay within the bound;
  - a clock an earlier import moved there starts again;
  - a clock this device set back keeps its order and never takes a fourteenth digit;
  - a lease versioned far ahead is kept at the bound, its progress at its stamp, and the holder's later renewals are taken again.
- Each of the nine tests fails on the code before this record.
- The existing deletion, Board, lease and recording tests pass, among them the peer whose clock is set back weeks between runs.
