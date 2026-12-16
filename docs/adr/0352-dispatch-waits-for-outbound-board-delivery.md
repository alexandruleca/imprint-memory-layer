---
title: ADR 0352 — Dispatch waits for outbound Board delivery
description: A paired exchange confirms a Dispatched claim when outbound Board reconciliation completes after the claim was recorded.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) — which exchanges confirm delivery and how unconfirmed delivery holds startup
- Amended by: [ADR 0451](0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md) — what confirms delivery to a linked device, when its failed sync holds claims, and where a hold is kept
- Related: [Dispatcher sessions](../dispatcher/sessions.md), [the Board](../tasks.md)

## Context

The audit recorded in T-1896z found that the generic exchange timestamp could advance after a paused peer answered the control handshake or a receive-only exchange completed. In either case the local claim could still be absent on the peer when the Dispatcher started the client. Before the fix, the regression returned a held verdict for both cases.

## Decision

Record a separate local timestamp for the start of the most recent completed paired exchange that reconciled the Board in the outbound direction. An enabled active peer seen in the last ten minutes confirms a claim only with such an exchange begun at or after the claim was recorded. The Dispatcher requests the exchange at once and waits up to two minutes.

A local receive-only pairing, an authenticated peer pause, or a recent peer whose last exchange failed (`last_error` still set) holds all new claims in the workspace before a Task is claimed, so the Dispatcher does not claim, wait, release and retry on every pass while the peer's handshake keeps refreshing `last_seen`. If delivery fails after the claim was made, the run records the reason, releases its claim, and ends the pass; the workspace then holds further claims for one claim window before retrying. Dispatcher status gives one reason for the hold, and only while a Dispatcher role is on. The Dispatcher also checks that the claim still holds after waiting. Task mending, review and landing paths use the same delivery check.

## Rejected alternatives

- Keep using the generic exchange timestamp and filter local receive-only pairings. A remote pause can still advance that timestamp, as can a remote direction or protocol that prevents outbound Board reconciliation.
- Treat a timeout as a successful claim check. The peer may still hold an earlier claim that the local device has yet to receive.
- Continue taking Tasks after a delivery failure. The same workspace-level failure made each candidate acquire and release a claim on every pass.

## Consequences

The timestamp is stored in this device's pairing record. Paired devices use their existing reconciliation protocol. Until a recent peer can receive Board records again or ages out of the wait window, an unconfirmed run can be retried without starting its client. The Dispatcher cannot confirm delivery through an older peer that does not exchange the Board.

## Invalidation conditions

If paired sync starts acknowledging individual Board events, use the claim event's acknowledgement in place of the exchange timestamp. If routinely unreachable peers cause repeated holds during normal operation, revisit the recent-peer window using measured exchange delays.

## Validation

Linux regression tests exercise paused and receive-only exchanges, a recent peer with `last_error` that leaves Tasks untouched across repeated passes (including review and landing holds), claim-hold status hidden while roles are off, bounded retries after unexpected delivery failure, two active Dispatchers and the outgoing timestamp on two-way and one-way paired sync. Native Windows and macOS execution for this change remains unverified.
