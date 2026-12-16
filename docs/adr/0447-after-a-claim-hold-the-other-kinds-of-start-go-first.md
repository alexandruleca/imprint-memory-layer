---
title: ADR 0447 — After a claim hold, the other kinds of start go first
description: A pass still tries a mending, a landing session, a Review and Work in that order, but a kind whose claim did not reach a paired device lets the later ones go first, so that one slow device cannot keep every other Task from being tried.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — a mending's place in the pass after one that could not be claimed
- Related: [ADR 0352](0352-dispatch-waits-for-outbound-board-delivery.md) (the hold), [ADR 0446](0446-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md) (claims over the live link)

## Context

ADR 0311 puts a due mending before every other start. ADR 0352 holds a workspace for two minutes after a claim that did not reach a paired device.

On 2026-12-16 the two together stopped all other work on Northrend. The mending of one Task waited two minutes for a slow device, failed, and held the workspace; when the hold ended, the same mending went first again. From 09:13, when the person switched Work on, until at least 10:08 no Ready Task was tried.

## Decision

A mending, a landing session or a Review whose claim was not confirmed is left out of the workspace's next pass that is not held and has room to start something, together with the kinds that pass already left out. Work comes last, so once it has been tried the order starts again. A pass left without anything to try also ends the round.

## Rejected alternatives

- **Put mendings after Reviews and Work always.** ADR 0311 weighed this: a stuck flow is diagnosed before new work starts.
- **Give up on the mending after some failures.** The other device is what failed, not the mending, and the next Task tried would take its place in the same loop.
- **Let only Reviews and Work go before the next mending.** The first version did. A landing session that could not be claimed then took every pass, and the mending never came back.
- **Do not hold the workspace after a mending.** Every other Task would then claim, wait and release against the same slow device.

## Consequences

- With a slow device, the kinds of start take turns, one attempt every two to four minutes.
- Within a kind, the first Task is still the first one tried.
- Nothing changes while claims are confirmed.

## Invalidation conditions

- If holds stop being per workspace, this order is not needed and goes with them.

## Validation

- Linux (WSL Ubuntu 26.04, Python 3.12): with a device that never confirms, six passes tried a mending, a landing session and a Ready Task, twice. Without the change, all tried the mending. A mending kept its turn on every other pass while another workspace had steady work.
- Unverified: native Windows and macOS.
