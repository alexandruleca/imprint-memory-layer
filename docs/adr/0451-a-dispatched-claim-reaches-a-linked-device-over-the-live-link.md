---
title: ADR 0451 — A Dispatched claim reaches a linked device over the live link
description: The Dispatcher sends a claim's Task to a paired device over their live link and gets that device's record of it back, instead of waiting for a sync that compares every memory; devices without a link still use the sync.
---

- Status: Amended
- Date: 2026-12-16
- Amends:
  - [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) — how a claim reaches a paired device, and which devices are waited for
  - [ADR 0352](0352-dispatch-waits-for-outbound-board-delivery.md) — what confirms delivery to a linked device, when its failed sync holds claims, and where a hold is kept
- Amended by: [ADR 0508](0508-a-claim-made-in-a-terminal-goes-over-the-dashboard-servers-live-link.md) — which process carries a claim over the live link
- Related: [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (the order that decides between claims), [Dispatcher sessions](../dispatcher/sessions.md)

## Context

On 2026-12-16 the owner asked why the Dispatcher took no Ready Task. Every start on Northrend ended with "timed out confirming Board delivery to bedrock"; from 2026-12-13 to 12-15 the same peer had cost 68 starts.

A claim travelled with the next whole sync, which lists every memory, source and kept deletion on both devices before it sends anything. Measured on Northrend's data (259,882 memories, 76,860 sources, 195,121 kept deletions, 20,910 Board records):

- The whole comparison took 14 to 16 s in a process of its own. The Board's part took 0.02 s.
- Beside one busy Python thread, as in the dashboard server, the Board's part took 54 to 112 s, and the sources and the deletions were still being read after 90 s each. Python's `sqlite3` gives up the interpreter's lock for every row and waits about 5 ms to get it back.
- One sync took 135 s. Another made no progress for 10 minutes after both devices had their lists, which is where the deletions are read.

## Decision

Before it starts a client, the Dispatcher sends the Task's events and leases to each paired device with a live link, in a `claim` request. That device stores them as a sync would, then answers with its own records of the Task and of its Blockers, which the Dispatcher stores before it checks who holds the claim and whether the Task may still start. A claim made there earlier is in the answer; one made there later finds this device's claim.

The other device takes a `claim` only for a pair that is active, enabled and both ways in its own record at that moment, and only records of the one Task named. A device says in its hello that it answers `claim`.

A device without a link, an older one, and one whose answer fails or takes over 30 seconds get the claim by a sync, as ADR 0352 decided. A linked device is waited for even when no sync has seen it for 10 minutes, and its failed syncs no longer hold claims.

Before the Dispatcher takes a Stale Task over, it asks every linked device for that Task in the same way and judges again. Renewals of a claim travel only by sync, so while that fails a session at work on the other device looks Stale here. A device that neither answers nor syncs holds the takeover.

A hold after an unconfirmed claim is kept in `dispatch.sqlite3`, so every process of the device sees it.

## Rejected alternatives

- **Wait longer than two minutes.** The stalled sync ran into its own limit of 10 minutes, and every start would wait that long.
- **Send the Board first inside each sync.** A claim would still wait for a running sync to end, 135 s in the measured case.
- **Only make the sync's reads fast.** Needed as well (T-322kb), but listing the memories alone took 78 s beside one busy thread, and it grows with the workspace.
- **Start without confirmation when a device is slow.** Two devices could then work the same Task, which ADR 0224 exists to prevent.

- **Send each renewal over the link too.** Every device would send a request a minute for every claim it holds, for a question asked only before a takeover.

## Consequences

- A start waits for one request and its answer instead of a sync. The claim and the other device's record still cross before any client starts.
- The live link, which only showed agents, now also writes to the Board: one Task's records, which that pair's sync would bring anyway.
- Both devices need this release. Until then the sync carries the claim.
- What else changed on the other device since the last sync, such as a setting or a Task that is not a Blocker, no longer arrives before the client starts.
- A device heard on the link in the last 10 minutes is waited for after the link drops, as one a sync has seen is.
- A Task whose records exceed the link's 4 MiB frame goes by sync.
- `istaryo tasks dispatch run` in a terminal has no live link of its own and uses the sync.

## Invalidation conditions

- If claims fall back to the sync more than once a day while both devices are linked, find out why before anything else, and reconsider a Board-only sync.
- If two linked devices ever both start a client for one Task, withdraw this and return to ADR 0352's confirmation alone.

## Validation

- Linux (WSL Ubuntu 26.04, Python 3.12): two device processes over a local relay. With a sync that never ends, a claim was confirmed within seconds and refused a later claim on the other device; an earlier claim there won before anything started; records of another Task, settings, malformed requests and a pair paused on the other device were refused. A session renewing its claim there was not taken over after 16 minutes without a sync, and a Blocker made there stopped the start.
- The same claims timed on two copies of Northrend's Board (20,941 records), from asking to confirmed: 0.07 to 0.17 s on Linux and 0.10 to 0.14 s on native Windows 11 (Python 3.13). With a thread that never sleeps in both devices' processes: 8.4 to 9.3 s on Linux and 47 s on Windows, of which the link's part took 12.6 s and the rest went to this device's own reads of its Board. With the Board's reads from T-gb26b as well: 1.2 to 1.8 s on Linux and 5.8 to 11.3 s on Windows.
- Unverified: Northrend and bedrock on this release, and macOS.
