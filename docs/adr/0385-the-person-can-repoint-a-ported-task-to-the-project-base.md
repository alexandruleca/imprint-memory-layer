---
title: ADR 0385 — The person can re-point a ported Task to the project base
description: A verified checkpoint lets Dispatcher review and landing use the project base after the person publishes a ported Task branch.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) — a verified explicit base correction takes precedence over the Task's first Dispatcher checkpoint
- Related: [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (branch origins), [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (project base)

## Context

T-werqx records a review that kept merging a legacy Task branch even after the person ported and published the work on the project base. The first Dispatcher checkpoint still supplied the old target, and a newer local-only review checkpoint no longer named the published tip.

## Decision

The person may run `imprint tasks dispatch repoint-base <task> <published-tip>` on a Ready or Review Task whose recorded base is another Task's branch.
Imprint checks that the Task has no claim or run, fetches the project base and the Task branch, and verifies that the supplied full commit hash is still the published Task tip.
The Task tip must contain the fetched project base and exclude any prior base commit that is still outside it.
Imprint rechecks the Board under its write lock and records the corrected base, its commit and the verified Handoff commit in an existing system checkpoint.
Work, Review and Land resolve that explicit correction first. The historical branch origin stays in Board history.

## Rejected alternatives

- Automatically infer a correction from a remote branch disappearing. A deleted ref alone does not establish that the Task work was ported or that the remaining tip is the one the person wants reviewed.
- Trust an agent's checkpoint text as a base override. The correction would change the target of an eventual landing without the person's explicit instruction.

## Consequences

The command fetches refs and writes a Board checkpoint. Git worktree contents and remote branches stay as they were.
The old checkpoint remains available in history if someone needs work that was not published.
The checkpoint syncs through the existing Board event stream. Dispatcher devices must run a release that understands the correction before resuming the Task across devices.

## Invalidation conditions

If Task bases become explicit Board fields, preserve migration of these checkpoint corrections before removing the checkpoint reader.
If a repository cannot accurately verify the published ancestry from a complete clone, the correction must continue to be refused there.

## Validation

On Linux, disposable Git remotes and Board workspaces exercise the CLI, published tip and base checks, a live claim, a checkpoint changed during fetch, the landing target and sync import. Native Windows and macOS were not run.
