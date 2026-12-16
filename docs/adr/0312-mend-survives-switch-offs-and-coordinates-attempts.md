---
title: ADR 0312 — Mend survives switch-offs and coordinates attempts
description: The Dispatcher keeps Mend on through a failure-limit switch-off and coordinates Task symptom reservations and retries through the Board.
---

- Status: Amended
- Date: 2026-12-02
- Amends:
  - [ADR 0309](0309-needs-you-shows-a-dispatcher-switch-off-once.md) — a switch-off clears when a role other than Mend is enabled
  - [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — switch-off priority, reservations and failure handling
- Amended by: [ADR 0493](0493-what-waits-for-the-person-wakes-mend-in-batches.md) — one mending may hold reservations on several Tasks, whose results stand for good
- Related: [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)

## Context

On 2026-11-30 three failed starts stopped the Dispatcher for hours.
T-dp32f implements the Mend 3 design in ADR 0299 so the switch-off can be diagnosed, devices avoid duplicate work, and a failed diagnosis can be tried once more.

## Decision

The failure limit switches off every enabled role except Mend, preserving Mend's existing setting.
Mend prioritizes a recorded switch-off across workspaces and leaves every role switch to the person.
A failed mending spends one of Mend's daily attempts, including when its client could not start, and leaves the Dispatcher's failure streak unchanged.
After two failed attempts at unchanged facts, the active symptom appears once in Needs you with both diagnoses.
The second attempt can start on another eligible device for a Task symptom.

A Task symptom uses dedicated reservation and result events in the Board's event stream, ordered by the Board's hybrid clock.
The reservation keys the symptom by kind and facts under the Task's stable identity.
Before starting, the Dispatcher exchanges events with recently seen peers as with ordinary claims, and checks its reservation again while running.
A stopped reservation is released and an abandoned reservation expires after the session limit plus ten minutes.
Results are kept eligible for deduplication for seven days, matching the previous attempt retention.
Device symptoms and their Mend logs stay on the affected device.

## Rejected alternatives

- Reuse the normal Task claim for Mend.
  ADR 0311 documents how a claim can alter a Stale Task and how its checkpoint can hide the existing Handoff.
- Keep attempts solely in the local Mend log.
  Another device would independently start a diagnosis and could not reuse the first failure when escalating.

## Consequences

The Board syncs reservations and redacted results without changing Task state or Handoff.
A recent pair can settle a race before either client starts.
A disconnected pair can briefly run twice and stops the losing mending when it sees the earlier reservation.
Older releases ignore the new events and can still run their local mendings independently.

## Invalidation conditions

If offline duplicate diagnoses become frequent, revisit when Mend should wait for a peer beyond the ordinary claim exchange window.

## Validation

Linux tests exercise two independent Board stores exchanging competing reservations, continued Mend after automatic switch-off, first diagnosis of the switch-off, device locality, and two failed starts with both diagnoses in Needs you.
A live paired-device run and native macOS and Windows runs remain unverified.
