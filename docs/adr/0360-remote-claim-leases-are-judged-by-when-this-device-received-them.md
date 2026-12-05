---
title: ADR 0360 — Remote claim leases are judged by when this device received them
description: A claim lease written on another device is live here for tasks.lease_minutes after its latest renewal arrived, by this device's clock; the holder's progress is moved onto this clock by the gap between the renewal's own stamp and its arrival, and every renewal raises the lease's sync version, even on a clock set back.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) — its "Stalling and Stale": which clock measures a lease, and the progress, of a claim held on another device
- Amended by: [ADR 0375](0375-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md) — a remote lease's progress is held to its renewal's own stamp
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (events keep the writer's `recorded_at`), [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (claims across devices), [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (a Stale takeover stops the previous Dispatched run)

## Context

[ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) times a claim by its lease: Stale once the lease goes `tasks.lease_minutes` (15) without renewal, Stalling after `tasks.stalling_minutes` (60) without progress and Stale after `tasks.stale_minutes` (120) without progress.
Every device judged every claim by comparing its own `now` with `max(holder.since, lease.renewed_at)` and `max(holder.progress_at, lease.active_at)` ([`view.py`](../../imprint/tasks/view.py) `_judge`).
For a claim held on another device, all four times come from the holder's wall clock: the claim and progress events keep the writer's `recorded_at` ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)), and the synced lease carries the holder's `renewed_at` and `active_at` ([`merge.py`](../../imprint/tasks/merge.py)).

So a peer whose clock ran 15 minutes or more behind, plausible after a host sleeps under WSL2, had every live claim read as Stale here as soon as its lease arrived.
`next` and a Dispatcher with Work on then took those Tasks over, and [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) stopped the holder's Dispatched run.
A peer whose clock ran ahead kept a dead holder's claim from turning Stale for as long as it was ahead.

The lease's `renewed_at` is also its sync version: a device sends a lease only when its version is greater than the other device's.
The holder kept `renewed_at` at the greatest value it ever wrote, so after its clock was set back, its renewals no longer changed the version and stopped reaching its peers.

## Decision

**A lease from another device is live for `tasks.lease_minutes` after its latest renewal arrived here.**
Each lease row keeps `received_at`, this device's clock when the row was last written: the renewal time for a local lease, the arrival time for an imported one.
A lease last written by another device is judged from its `received_at`, so a skewed peer clock changes nothing, and a peer that stops renewing turns Stale here on this device's clock.
A `claimed` event that arrives before its lease creates a lease row stamped with its arrival, so the claim is judged the same way until its lease comes.

**The holder's progress is moved onto this clock.**
Each renewal also records `stamped_at`, the holder's clock when it renewed, and carries it to peers with the lease.
The holder's progress times (`progress_at` from its events, `active_at` from its lease) are on the same clock as `stamped_at`, so this device adds the gap between the renewal's stamp and its arrival to them, the skew and the sync delay together, and never counts progress later than the arrival.
Stalling and idle-Stale then follow the holder's progress on every device, while its server keeps renewing the lease of an idle agent.

**Every renewal raises the lease's version.**
A renewal sets `renewed_at` to the holder's clock, or to one millisecond past the previous value when the clock was set back below it, so each renewal reaches the peers.
`stamped_at` keeps the holder's real clock for the progress shift.

**Local leases and leases this device never held keep [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md)'s rule.**
A lease written on this device is judged by `renewed_at` and `active_at`, as before.
A remote claim with no lease row on this device, which only a store from before this record can hold, is judged by its holder's times as before, rather than never turning Stale.

## Rejected alternatives

- **Exchange clock offsets in the sync handshake and apply them to the peer's times.**
  It needs an offset measured per pair, a bound, and a rule for when the offset exceeds the lease; a wrong offset still misjudges.
  The arrival time needs no agreement between devices.
- **Trust the peer's `renewed_at` within a few minutes of grace.**
  A peer 20 minutes behind still looks Stale, and one hours ahead still looks live for hours.
- **Time a remote claim's progress by its lease's arrival too.**
  Built first (T-c5fyk's first version): the holder's server renews an idle agent's lease every minute, so the claim never turned Stalling or idle-Stale on any other device, and their `next` and Dispatchers never took it over.
- **Send a lease whenever its version differs, rather than when it is greater.**
  It changes the rule for every synced dataset, which earlier releases also apply; a version that only grows keeps their rule and reaches them as well.

## Consequences

- A live holder on a skewed peer stays live here for `tasks.lease_minutes` after each renewal this device receives; a peer that goes silent turns Stale here, whichever way its clock is wrong.
- A remote holder turns Stalling and idle-Stale here when it does on its own device, within the sync delay.
- A peer whose clock ran ahead and was set back keeps reaching this device with its renewals.
  Its own progress stamps from while it ran ahead stay in the future on its clock, so the claim reads as having made progress until the clock catches up, on every device, as before.
- A jump in this device's own clock now moves every remote claim with it, as it already moved this device's own claims.
  A clock corrected forward by more than `tasks.lease_minutes` makes live remote claims read Stale until their next renewal arrives, usually within two minutes.
  A clock corrected back keeps a claim whose holder died meanwhile live for as long as the clock was ahead.
- A renewal that arrives late, such as the first exchange after a device comes back online, keeps its claim live for `tasks.lease_minutes` after it arrives, however long ago it was written.
- A lease whose stamp is later than its own version, or not a finite number, is refused: a renewal never stamps after it versions.
- Stores gain `received_at` and `stamped_at`.
  A lease stored before them has `received_at` 0 and is judged by its holder's times, as before, until its next renewal arrives.
  Earlier releases ignore the new `stamped_at` field of a synced lease; a lease from them has none, and its `renewed_at` serves as the stamp, which is their clock.
- Far-future times sent by a peer are handled separately (T-3jjss); this record only changes which clock measures an ordinary remote lease.

## Invalidation conditions

- If paired devices commonly go longer than `tasks.lease_minutes` between Board exchanges while both are up, remote claims will look Stale while their holders work; then raise the lease or exchange more often, rather than trusting the peer's clock again.
- If jumps in a device's own clock turn out to misjudge claims in practice, then measure the time since each arrival with the server's monotonic clock as well.
- If the Board exchange stops carrying leases on their own (for example, only with events), the arrival time no longer follows renewals, and this rule must be revisited.

## Validation

`tests/test_tasks_sync.py`:

- `test_a_peer_lease_is_judged_by_when_this_device_received_it`: a peer 20 minutes behind stays live on arrival, turns Stale after `tasks.lease_minutes` with no renewal, and a peer clock hours ahead cannot keep the claim fresh.
- `test_each_renewal_received_keeps_a_remote_claim_live`: renewals that keep arriving keep the claim live past `tasks.lease_minutes` after it first arrived.
- `test_a_remote_idle_holder_turns_stalling_and_stale_here_as_on_its_device`: with the clocks agreeing and 20 minutes apart, an idle remote holder turns Stalling at 60 minutes and idle-Stale at 120 here, as on its own device.
- `test_renewals_after_the_holders_clock_is_set_back_still_arrive`: a peer that ran ten hours ahead and was set back stays live here while it renews.
- `test_a_remote_claim_without_a_lease_row_still_turns_stale`: a store from before this record judges such a claim by the holder's times.
- `test_a_lease_from_an_earlier_release_has_no_stamp_and_its_renewal_is_its_clock`: a lease without a stamp, from a holder an hour behind, reads Stalling after 70 idle minutes, not idle-Stale.
- `test_the_stamp_a_renewal_carries_moves_the_holders_progress_onto_this_clock`: a lease versioned ahead of its stamp after a set-back clock is judged by the stamp.
- `test_a_stamp_later_than_its_renewal_is_refused`: infinite stamps and stamps past the lease's version are skipped.
- `test_a_claim_that_arrives_before_its_lease_is_timed_from_its_arrival`: a claim event alone is live on arrival and Stale `tasks.lease_minutes` later.
- `test_a_store_from_before_the_receive_time_judges_its_leases_as_before_until_one_arrives`: a store without the new columns gains them, and the next renewal received makes its remote claim live.

The criteria's first test failed on the code before this record.
The without-lease-row, idle-holder, set-back and earlier-release tests failed on this record's first version.
The stamp, stub-lease and refused-stamp tests each fail when the code they cover is removed.
Not run: two real devices with deliberately skewed clocks.
