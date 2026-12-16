---
title: ADR 0447 — After a claim hold, reviews and work go before the next mending
description: A mending still goes first in a pass, except right after a mending whose claim did not reach a paired device, so that one slow device cannot keep every other Task from being tried.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — a mending's place in the pass after one that could not be claimed
- Related: [ADR 0352](0352-dispatch-waits-for-outbound-board-delivery.md) (the hold), [ADR 0446](0446-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md) (claims over the live link)

## Context

ADR 0311 puts a due mending before every other start. ADR 0352 holds a workspace for two minutes after a claim that did not reach a paired device.

On 2026-12-16 the two together stopped all other work on Northrend. The mending of one Task waited two minutes for a slow device, failed, and held the workspace; when the hold ended, the same mending went first again. From 09:13, when the person switched Work on, until at least 10:08 no Ready Task was tried.

## Decision

After a mending whose claim was not confirmed, the workspace's Reviews and Work go first in the next pass that is not held. The pass after that tries mendings first again.

## Rejected alternatives

- **Put mendings after Reviews and Work always.** ADR 0311 weighed this: a stuck flow is diagnosed before new work starts.
- **Give up on the mending after some failures.** The other device is what failed, not the mending, and the next Task tried would take its place in the same loop.
- **Do not hold the workspace after a mending.** Every other Task would then claim, wait and release against the same slow device.

## Consequences

- With a slow device, mendings and other Tasks take turns, one attempt every two to four minutes.
- Nothing changes while claims are confirmed.

## Invalidation conditions

- If holds stop being per workspace, this order is not needed and goes with them.

## Validation

- Linux (WSL Ubuntu 26.04, Python 3.12): with a device that never confirms, three unheld passes tried a mending, a Ready Task, and a mending. Without the change, all three tried the mending.
- Unverified: native Windows and macOS.
