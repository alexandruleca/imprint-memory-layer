---
title: ADR 0468 — Manual Tasks record the fetched Feature base
description: The Board names the starting branch for manual work and verifies the shared tip before recording the first published Task checkpoint.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Manual Task sessions on a shared Feature branch
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) (branch policy), [ADR 0390](0390-the-person-can-repoint-a-ported-task-to-the-project-base.md) (system checkpoint format), [manual work](../dispatcher/worktrees.md#manual-work-on-a-feature)

## Context

A manual agent needs the same starting branch as a Dispatched worker (T-erzhb).
A Task can have a shared branch before it has a checkpoint.
A manual claim previously gave the agent no starting branch and its first Git checkpoint lacked the base needed to protect older paired devices.
The manual trial in `tests/test_task_branch_guidance.py` reproduced both failures.

## Decision

Show the starting and landing branch in the claim, Task detail and Handoff.
Keep it separate from the work branch the next holder resumes.
Use the recorded base first and otherwise apply the project’s Feature mode and branch naming rule.
Resolve ordinary project bases locally, using the Board’s project source if the repository is absent.
A claim or read never publishes Git work.

On the first manual Git checkpoint, require the Task branch’s published tip in the project remote’s local tracking refs to contain the fetched shared tip.
To register a new shared branch, its tip must equal the tracked project base.
Recheck the claim, project, Feature, mode and existing history under the Board lock.
Record the base in the system checkpoint format that older devices understand and the worker’s progress in the same transaction.
Leave an existing origin unchanged.

## Rejected alternatives

Creating a remote branch as a side effect of reading or claiming a Task would also publish branches for read-only work.
Taking the base from an agent’s checkpoint text would allow it to choose a different target from the one the Board assigned.

## Consequences

The agent fetches the shared branch and pushes the Task before the first Git checkpoint.
Local tracking refs can be stale.
The worker may need to fetch again, take in a sibling’s changes and retry.
Land separately checks the actual remote before publishing.

## Invalidation conditions

If a paired device treats a recorded shared origin as permission to land a Task directly on the project base, then stop accepting manual Feature starts until both devices agree on the target.
If the displayed branch and the Dispatcher’s destination diverge on the same recorded inputs, then move the two callers to a common resolver.

## Validation

Tests on Linux under WSL used disposable repositories and a scripted manual worker.
They exercised ordinary Tasks, opt-out, first branch creation, a sibling’s existing work, an incorrect starting point and the subsequent Handoff.
No live client profile, native macOS or Windows runtime was used.
