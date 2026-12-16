---
title: ADR 0287 — Agent checkpoints record local Git observations
description: An agent checkpoint records bounded local Git observations and warns its holder about unpublished or stacked work.
---

- Status: Amended
- Date: 2026-11-30
- Amended by:
  - [ADR 0361](0361-checkpoints-identify-missing-commits.md) — local commit resolution, warnings and evidence for Landing
  - [ADR 0483](0483-published-dev-history-counts-before-release.md) — exclude integrated dev history from stack warnings
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)

## Context

A checkpoint can refer to work that the next session cannot fetch or that depends on a separate unlanded Task. T-3bgrp asks for the worker to see that problem while it can still act, and for subsequent Board views to use the observation without running Git again.

## Decision

When the MCP checkpoint names a branch and commit, check the project repository on this device using the Dispatcher’s folder, Git and base resolution rules. Use cached remote-tracking refs for publication; leave publication unknown when the repository has no remotes. For stacking, take the named branch's commits outside the base and ask `for-each-ref` which Task refs contain any of them, so the number of Git calls stays fixed as the repository grows Task branches. Skip the publication check for Dispatched sessions because the Dispatcher publishes their work at Review.

Record checked results as optional fields in the existing checkpoint event. Keep the Git check outside the Board write transaction and within a shared three-second Git budget. Keep any fields already observed when a later Git call fails or the budget expires. Save the checkpoint on missing or failed Git evidence, and warn the holder in the checkpoint reply when the check finds a problem.

## Rejected alternatives

- Fetch on every checkpoint. The last fetch already supplies local evidence, and a network operation would add latency and introduce credential and connectivity dependencies.

## Consequences

The warning reflects what this device could see at checkpoint time. Stale refs can miss a push or an updated base. Stacking is inferred from shared Git history and the Task branches this device knows about. Older events lack these observations and require no migration. The existing immutable checkpoint event carries the results to paired devices.

## Invalidation conditions

If cached refs produce recurring false publication warnings after successful pushes, revisit whether to spend part of the checkpoint budget on a remote check. If shared history repeatedly misidentifies the direction of a dependency, revisit what branch provenance the Board records.

## Validation

The Linux MCP tests use a temporary Git repository to exercise publication ancestry, a stacked Dispatched checkpoint, missing folders, a repository with no remotes, a stacking timeout that keeps the push result, many Task branches with a bounded Git call count, and Git errors. A mocked Windows invocation verifies that WSL Git receives the local-only environment and shares the deadline across calls. Native Windows and macOS execution remain unverified for this change.
