---
title: ADR 0461 — A Feature branch conflict returns the Task to Review
description: After a landing session resolves a conflict with a shared Feature branch, Istaryo publishes the merge on the Task branch and requires approval of that revision.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Tasks whose recorded base is their Feature’s shared branch
- Amends: [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) — a resolution against a Feature branch goes back to Review before Land merges it
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md), [Land](../dispatcher/landing.md#tasks-on-a-feature-branch)

## Context

A sibling Task can change a shared branch after a Task passes review.
Resolving the resulting conflict can change the behavior that the reviewer approved.
T-yfmrx requires another review of the resolution before siblings build on it.
The normal landing session keeps its checkpoints separate from the Task’s handoff, so a reviewer on a second device would still see the old revision.

## Decision

Use the existing landing session and its isolated worktree to resolve the conflict and validate both merge parents.
Istaryo checks that the remote Task branch still names the reviewed revision, then publishes the merge as a fast-forward on that branch.
In one Board transaction it checks the landing claim, records the new Task checkpoint and moves the Task to Review.
The Feature branch stays unchanged until another review succeeds or the person moves the Task to Done.
After merging, Land deletes the remote Task branch only if it still points at the reviewed commit.

## Rejected alternatives

- Publishing the prepared resolution directly on the Feature branch would let siblings start from a revision whose conflict resolution had never been reviewed.
- Keeping the resolution on a local landing branch would leave a reviewer on another device without the new tip.

## Consequences

The extra review uses a session and may have to wait for a slot.
A changed remote Task branch prevents automatic publication of the resolution.
The ordinary landing path for a Task on a project base stays as described in ADR 0292.

## Invalidation conditions

If a reviewer can approve the validated resolution in place and every device can verify that approval for the same parents, revisit the additional Task review.

## Validation

On Linux under WSL, `tests/test_dispatch_feature_landing.py` exercised a real conflict on a bare remote with a simulated client.
It checked that the resolution was published on the Task branch and the Feature tip stayed unchanged until a second review passed.
A separate test pushed a newer commit after approval and verified that it survived cleanup.
