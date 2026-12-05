---
title: ADR 0375 — Times a paired device sends are held to a day past this device's clock
description: Where a time another device sent meets this device's clock, it counts as at most a day ahead of it. A deletion's own time is held to that bound as it arrives, a copy counts as recorded at most a day after it was first stored here, the Board's clock never moves past the bound for an imported event, and a lease's progress never passes its own stamp. Everything else stays as sent, so deletions still expire, later deletions still reach every copy and every timestamp keeps the digits peers read.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) — the deletion times a device keeps from another, and how a copy's time is compared with them
  - [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) — how far an imported event moves the Board's clock
  - [ADR 0360](0360-remote-claim-leases-are-judged-by-when-this-device-received-them.md) — a remote lease's progress is held to its renewal's own stamp
- Related: [ADR 0353](0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md) (a deletion covers the copy it deleted), [ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md) (refused deletions), [ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md) (a received memory's first-stored time is never later than now), [sync](../sync.md#automatic-sync-between-paired-devices), [threat model](../threat-model.md#what-storage-sync-and-the-board-guarantee)

## Context

Paired devices exchange times from their own clocks.
- A deletion carries when it was made and when the copy it deleted was recorded ([ADR 0353](0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md)).
- A memory carries `recorded_at`, and a recording its `started_at`.
- A Board event carries a hybrid logical clock timestamp, thirteen digits of milliseconds and a four-digit counter, and its `recorded_at` ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
- A claim's lease carries its version, `renewed_at`, its stamp and its holder's last progress ([ADR 0360](0360-remote-claim-leases-are-judged-by-when-this-device-received-them.md)).

A clock a little ahead is normal, and the rules already allow for it.
Until this record, a time any distance ahead was taken as sent wherever it met this device's clock: a deletion's retention, the comparison of a copy with a deletion's time, the Board clock's next timestamp, a lease's progress.
Only the first-stored time of a received memory was held to now ([ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md)).

Many of these times are also compared with each other, and those comparisons hold only while every device keeps the same value.
A copy's `recorded_at` matches the time a deletion recorded of the copy it deleted (ADR 0353).
A lease's version is what both devices' manifests compare.
An event's `recorded_at` is folded into a Task's state on every device.

## Decision

A time another device sends counts as at most **a day** past this device's clock where it meets that clock (`peer_clock.AHEAD`, [`peer_clock.py`](../../imprint/peer_clock.py)).
Times compared only with each other stay as their origin sent them.

- **A deletion's own time.** The time of a deletion another device names or refuses is lowered to the bound as it arrives ([`sync_deletions.py`](../../imprint/sync_deletions.py)), so it expires after its retention.
  A time that is not a positive finite number names no deletion.
  Deletion times kept before this record are lowered once in each process that opens the store.
- **A copy against a deletion's time.** A copy stored here counts as recorded at most a day after it was first stored here (its `timestamp`) when it is compared with a deletion's own time; a copy just received counts as at most a day past now.
  The copy's `recorded_at` is stored and sent as its origin recorded it, and the deletion's record of the copy it deleted stays that origin time, so the match of a deletion with the very copy it deleted holds on every device (ADR 0353).
- **Recordings** keep their `started_at` as sent: every device holds the same value for a recording, so a deletion always names it exactly.
- **Board events** are kept as sent.
  The Board's clock never moves past the bound for an imported event ([`tasks/merge.py`](../../imprint/tasks/merge.py)).
- **The Board's clock.** It keeps its order when this device's own clock is set back, as before: this device's clock once read that far, as its events' `recorded_at` show.
  A clock an import moved past the bound before this record, beyond anything this device's own clock ever read, goes back to the latest timestamp held here within the bound, even when this device has written events at the far value since. What it writes next still sorts after every event it holds within the bound.
  A timestamp that would need a fourteenth digit starts again from now, and timestamps not in the thirteen-and-four form are passed over ([`tasks/store.py`](../../imprint/tasks/store.py), `_tick`).
- **Leases** keep their version as sent, so both devices' manifests agree and a renewal is not sent or taken again.
  A remote lease is live from when it arrived (ADR 0360), so a version far ahead keeps nothing live.
  The holder's progress is held to the renewal's own stamp: it cannot have progressed after it.

## Rejected alternatives

- **Lower every time to the bound as it arrives, copies and lease versions included.**
  A copy's time lowered on one device no longer equals the same copy's time on its origin.
  A deletion made here would then record the lowered time, and the origin, whose copy keeps its own time, would not match it to that deletion: the copy would stay there and come back.
  A lease version lowered here no longer equals the sender's, so every sync sends it again and it is taken as just received, which keeps a claim whose holder has stopped looking live.
  An event's lowered `recorded_at` differs on every device, and so does the state folded from it.
  A first version of this change did this; its review showed all three.
- **Refuse a Board event or a renewal stamped past the bound until this clock reaches it.**
  The Board's clock keeps its order when a device's clock is set back ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
  So a device whose clock ran days ahead and was then corrected goes on stamping ahead.
  Its peers would refuse every change it makes, and every renewal of its claims, for as long as it had run ahead.
  The existing test of a peer whose clock is set back weeks between runs failed this way.
- **Rewrite an imported event's timestamp to the bound.**
  Events are immutable and keyed by id on every device; a device that changed one would order it differently from its peers.
- **A bound of minutes, as clock-synchronised systems use.**
  Personal devices are not always synchronised: a clock in the wrong time zone, or one not yet corrected after a sleep, runs hours off.
  A day leaves those working as before.

## Consequences

- A deletion another device dated far ahead is kept with a time at most a day ahead and expires 180 days after that, like any other.
- A copy dated far ahead is reached by deletions made more than a day after it was first stored here.
  A deletion of the copy itself reaches it on every device at once, as before.
- A Board event from a clock far ahead is kept and shown, and still sorts after this device's events until real time reaches it.
  This device's own timestamps never follow it, so its peers keep taking what it writes.
- A lease from a clock far ahead is kept once; it keeps its claim live only while new renewals arrive (ADR 0360).
- **Migration.** Deletion times kept past the bound are lowered once in each process that opens the store.
  Board clocks are corrected when next used.
  No format changes.
- **Rollback.** An earlier release reads the lowered deletion times as it reads any others.

## Invalidation conditions

- If paired devices come to agree on a common clock, for example by exchanging clock offsets during the handshake, then the bound can shrink to that agreement's precision.
- If a Board event ever needs a timestamp a day or more ahead of the device writing it, then this bound is reopened.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_sync_deletions.py`, `PeerClockTests`:
  - a deletion dated far ahead is applied, kept at the bound and expires after its retention;
  - one kept before the bound is lowered once, while the deleted copy's time stays;
  - a refusal dated far ahead is kept at the bound;
  - a copy stored far ahead of its arrival is reached by a deletion two days later, and a deletion applied from another device reaches a copy stored three days ago that its origin dated decades ahead;
  - a copy from a clock three days ahead, deleted here, is matched on its origin and kept out when sent back.
- `tests/test_tasks_sync.py`, `PeerClockTests`:
  - an event stamped near the end of the thirteen digits is kept as sent while this clock stays within the bound;
  - a clock an earlier import moved there starts again after every event held within the bound, also when this device wrote events at the far value since;
  - a clock this device set back keeps its order and never takes a fourteenth digit;
  - timestamps peers cannot read do not stop the clock;
  - a lease versioned far ahead is kept as sent, its progress at its stamp, and is not taken again when offered again.
- Eleven of the twelve tests fail on the code before this record. The twelfth, the copy from a clock three days ahead, guards the behaviour a first version of this change broke.
- The existing deletion, Board, lease and recording tests pass, among them the peer whose clock is set back weeks between runs.
