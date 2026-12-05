---
title: ADR 0351 — Only the live holder can move a claimed Task as an agent
description: Check session ownership before accepting an agent’s status change to a held Task.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) — authority to move a Task under a claim

## Context

The Board uses session-owned leases ([ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md)).
Status changes can end a claim, so the Board needs to check who may move a held Task.

## Decision

For a local status change, including cancellation, the Board checks ownership in the same write transaction that records the move.
Only the holding agent session can move a Task while its claim is live, subject to the existing review and landing rules.
A refusal names that holder; it does not tell a session that lost the claim earlier to claim it again while another session holds it.
Once no claim is live, a session recorded in `taken_over` or `lost_claims` may move the Task like any other non-holder (for example Done back to Ready, or a person-assigned Task), because claiming again is refused for those statuses.
The person and Imprint retain authority to move a held Task.

## Rejected alternatives

Claim IDs on synchronized move and checkpoint events would extend fencing to replay, but would require compatibility rules for older peers and a separate decision about moves accepted independently on offline devices.

## Consequences

Workers and reviewers take over their own dispatched claim before moving the Task.
Event formats and replay keep their existing behavior, including events already accepted on another device.

## Invalidation conditions

If the Board needs to reject events written by independently operating peers after claims diverge, then revisit the event contract and define how peers establish authority for those events.

## Validation

The Board tests cover status changes by the current holder, another agent, the person and Imprint, and check that a refused move preserves the current claim.
A lost session moving while another holder is live is refused by that holder's name; the same session can reopen a Done Task or move a person-assigned Task once no claim is live (T-j1q82).
The takeover regression failed on the audit baseline before the write-time check was applied.
