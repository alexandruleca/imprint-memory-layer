---
title: ADR 0285 — The Dispatcher passes over occupied Task branches
description: The Dispatcher checks for an existing checkout of the Task branch before it claims work or a review.
---

- Status: Accepted
- Date: 2026-11-30
- Amends: [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) — the Dispatcher passes over a Task whose branch is checked out elsewhere
- Related: [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [ADR 0279](0279-repeated-failed-starts-park-the-task.md), [The Board](../tasks.md)

## Context

The Dispatcher tried to resume T-z9c79 while an interactive agent held its branch in a locked worktree. Git refused the checkout after the Dispatcher had claimed the Task, and each attempt recorded a failed start. A review can encounter the same conflict because it checks out the same branch.

## Decision

Before claiming work, a review or a Stale takeover, ask Git for the repository's worktrees, inside the project's WSL distribution when applicable. Reuse the Dispatcher's own worktree as before when it is on one of the Task's branches; its path alone, detached or on another branch, does not hide a checkout of the branch elsewhere. If the branch the Dispatcher would use is checked out elsewhere, pass over the Task before recording a run or a claim. Show the path and lock state in Dispatcher status, including Git's lock reason when given. Tell the person once on the Task. A later pass can take the Task as soon as the branch is free.

An unlocked, Git-prunable entry whose directory is missing can be cleared with a targeted, non-forced Git removal. Leave existing checkouts and locked entries alone. Status only reads Git's state.

## Rejected alternatives

Creating a second branch from the same tip would fork the Task's history. A later Handoff or Deploy could choose the wrong branch.

## Consequences

The pass can start another Task, including one in the same project. An occupied branch consumes no run or failure budget. The preflight is a snapshot. Git still arbitrates a checkout that races with the later worktree preparation.

## Invalidation conditions

If Git no longer requires exclusive checkout of a Task branch across worktrees, revisit whether the Dispatcher still needs to pass over occupied branches.

## Validation

Eight real-Git regression tests passed on Ubuntu WSL with Python 3.12. They cover clean and locked worktrees, status and deduplication, retry after release, targeted pruning, an existing directory marked prunable, worktree reuse, the Dispatcher's own path off the Task's branch while the branch is locked elsewhere, Review and Stale takeover. The Windows-host-to-WSL path uses the existing Git runner. Native Windows and macOS execution were not exercised.
