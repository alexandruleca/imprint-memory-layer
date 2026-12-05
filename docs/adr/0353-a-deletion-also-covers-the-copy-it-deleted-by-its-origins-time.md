---
title: ADR 0353 — A deletion also covers the copy it deleted, by its origin's time
description: A deletion records when the copy it deleted was recorded at its origin and sends that time beside it; a copy recorded at or before it is covered, as is a copy recorded before the deletion's own time, so a device whose clock lags no longer loses its deletions to the next sync.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) — which copies a deletion covers, and what the deletion swap carries
- Related: [ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md) (a synced memory keeps its origin's `recorded_at`), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (deleted recordings), [ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md) (the exchange), [sync](../sync.md)

## Context

ADR 0176 stamps a deletion with the deleting device's clock.
The device that receives it deletes its copy when the copy's `recorded_at` is earlier than that stamp, and no device imports a copy older than a deletion it holds.
`recorded_at` comes from the clock of the device that recorded the memory, so the rule compares two devices' clocks.

The audit of 2026-12-05 (T-32wn6, finding E3) reproduced the consequence: on a device whose clock runs 5 minutes behind, deleting a memory that another device recorded a minute earlier does not stick.
The other device keeps its copy as newer than the deletion, its next sync sends the copy back, and the deleting device stores it again.
WSL 2 is one such device: its clock can fall behind the host's after the host sleeps.

Every copy of a memory that came through sync carries the same `recorded_at`, the time its origin recorded it ([ADR 0200](0200-synced-memories-keep-the-time-they-were-first-stored.md)).
Copies made independently do not: the same file indexed on two devices gives the same memory ids, each with the time its own device indexed it.

## Decision

- **A deletion records the copy it deleted.**
  With each key, a device also records when the copy it deleted was recorded at its origin: a memory's `recorded_at` (else its `timestamp`), a recording's `started_at`.
  The time goes in a table of its own in `data/sync-deletions.sqlite3` (`deleted_copies`), kept as long as the deletion, and a key deleted again keeps the later time.
- **The deletion swap carries it.**
  Beside the deletions it names (`data`, unchanged), a device sends those times as `copies` in the same frame, when it has any.
- **A deletion covers a copy recorded before the deletion's own time, as before, or at or before the copy it deleted.**
  The receiver deletes the copies a deletion covers, and records the deletion with the time of the copy it deleted, so the devices beyond compare by origin time too.
  No device imports a copy a deletion it holds covers.
  A copy stored again after the deletion stays and syncs when its `recorded_at` is no earlier than the deletion's time and later than the copy deleted.

The rule applies to memories and to recordings (`sync_deletions.covers`).

## Rejected alternatives

- **Compare only the copy's time, never the deletion's own** (the audit's first suggestion).
  A copy indexed independently on another device, after the deleted copy and before the deletion, would no longer be deleted.
  It would also be imported back on the deleting device, since its `recorded_at` is later than the copy deleted.
  The test `test_a_copy_recorded_on_its_own_before_the_deletion_still_goes_by_the_deletions_time` covers that case.
- **Correct the deleting device's clock by the offset seen in the exchange.**
  The exchange carries no trustworthy time, and every other rule that compares clocks would still disagree with this one.
- **Raise the exchange's version, or add a handshake flag.**
  An older release reads only `data` and ignores the new field.
  A newer release that receives no `copies` compares by the deletion's time.
  Both directions keep the older behaviour without a negotiation.
- **Add the time to the `deletions` table.**
  An older release writes that table with four values, and after a rollback every deletion it recorded would fail.

## Consequences

- A deletion made on a device whose clock lags now deletes the copies that came from the deleted one and keeps them out, on every device the deletion reaches.
- A copy stored again later on the device that recorded it stays, as ADR 0176 intended.
- This rule deletes and refuses only copies the old rule kept, never fewer.
  It can delete a copy stored again on a device whose clock is behind the origin's, the deleting device included, if that copy's time is not after the one deleted.
  That copy is not imported where the deletion is held, until the person stores it again or the deletion expires.
- A copy indexed independently within the clock lag before the deletion still comes back, as it did before this change.
- An older release compares by the deletion's time, as before, and a pair with one keeps applying deletions both ways.
  Deletions recorded before this change have no copy time and are compared as before.
- Rollback: an earlier release ignores `deleted_copies` and the `copies` field.
  After an update, the table resumes with the rows it held.

## Invalidation conditions

- If copies of one memory stop sharing their origin's `recorded_at` through sync, the copy rule covers only the copy deleted, and nothing more.
- If the times a peer sends come to be checked further on arrival, check a copy's time the same way: it comes from the peer like the deletion's time.
- If devices' clocks come to be compared against one trusted source, both halves of the rule can use it.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_sync_deletions.py`'s `ClockSkewTests`:
  - with the deleting device's clock 300 s behind, the other device deletes the copy, both refuse it on import, and the deletion travels on with the copy's time;
  - a copy stored again after the deletion stays and is imported;
  - an independently recorded copy older than the deletion still goes by the deletion's time;
  - a deletion without a copy time compares by its own time;
  - odd and expired times are ignored.
  The first test fails when `covers` compares only the deletion's time.
- `LocalDeletionTests`: the person's deletions, a purge and a new version of a source record each copy's time. `ApplyTests`: a deletion applied here travels on with the deleted copy's time.
- `tests/test_recording_sync.py`: a recording deleted on a device whose clock lags is deleted on the other device and refused on import.
- `tests/test_sync_pairs.py`, two devices through a relay: the copy's time travels beside the deletion; a deletion without one goes without, and the other device applies it by time.

Not verified: two real installations with a skewed clock, an older release paired with this one, native Windows and macOS.
