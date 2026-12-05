---
title: ADR 0350 — Remote claim leases are judged by when this device received them
description: A claim lease written on another device is Stale by this device's clock from the moment the latest renewal arrived here, not by the peer's renewed_at or the claim event's recorded_at.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) — its "Stalling and Stale": how a lease from another device is timed
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (events keep the writer's `recorded_at`), [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (claims across devices), [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (a Stale takeover stops the previous Dispatched run)

## Context

Lease expiry compared `now` on this device with `max(holder.since, lease.renewed_at)`, both taken from the holder's wall clock ([`view.py`](../../imprint/tasks/view.py) `_judge`, [`state.py`](../../imprint/tasks/state.py) claim folding, [`merge.py`](../../imprint/tasks/merge.py) lease import). A peer whose clock ran 15 minutes or more behind (common after a host sleep under WSL2) had every live claim read as Stale here the moment the lease arrived: `next` and a Dispatcher with Work on took them over, and ADR 0225 could stop the original Dispatched session and remove its worktree. A peer whose clock ran ahead kept a dead holder's claim unstealable for as long as it was ahead. ADR 0210 fixed the lease lengths but not which clock measures a remote renewal. The audit Task T-c5fyk (register F4/E4) reproduced both directions.

## Decision

Each lease row stores a device-local `received_at`: when this device last wrote or imported that claim's lease. Local renewals set it to the same local `now` as `renewed_at`. Imports of a newer remote lease set it to this device's `time.time()`; the synced record still carries only `renewed_at`, `active_at` and `device`.

When judging a claim whose lease was last written by another device, Stalling and Stale use `received_at` for both the renewal clock and the progress clock. Local leases keep using `holder.since` / `renewed_at` and `progress_at` / `active_at` as ADR 0210 described. A `claimed` event that arrives before its lease still gets a lease stub with `received_at` set on import, so the remote `recorded_at` is never used as a lease clock here.

## Rejected alternatives

- **Exchange clock offsets in the sync handshake and apply them to `renewed_at`.** Needs a trusted offset per pair, a bound, and a policy when the offset exceeds the lease; more moving parts than a local receive stamp, and a wrong offset still mis-judges.
- **Trust remote `renewed_at` with a skew grace of several minutes.** A peer 20 minutes behind still looks Stale; a peer hours ahead still looks forever live within any fixed grace.

## Consequences

- A live holder on a skewed peer stays live here for `tasks.lease_minutes` after each renewal this device actually receives.
- Silence from a peer (no renewal arriving) turns the claim Stale here on this device's clock, whether the peer's clock is behind or ahead.
- Existing lease rows gain `received_at = renewed_at` once on upgrade; the next remote import corrects remote ones.
- Far-future peer timestamps as a separate abuse case stay under T-3jjss; this record only changes which clock measures a normal remote lease.

## Invalidation conditions

- If paired devices commonly go longer than `tasks.lease_minutes` without a successful Board exchange while both are up, remote claims will look Stale while the holder is still working; then raise the lease, or require exchanges more often, rather than trusting the peer clock again.
- If a receive stamp is shown to be rewritten without a real peer renewal (a bug in import), fix the writer; do not fall back to `renewed_at` for remote leases.

## Validation

- `tests/test_tasks_sync.py`: `test_a_peer_lease_is_judged_by_when_this_device_received_it` — peer 20 minutes behind stays live on receive, turns Stale after `tasks.lease_minutes` with no further receive, and a peer clock hours ahead cannot keep the claim fresh.
- Existing claim and sync lease tests in `tests/test_tasks.py` and `tests/test_tasks_sync.py` still pass on Linux.
- Not run: two real devices with deliberately skewed clocks.
