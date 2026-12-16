---
title: ADR 0469 — Feature publications are recorded per repository
description: The Board retains the Tasks and commit of each published Feature branch when later work opens another branch.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Dispatched Features using shared branches
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) (Feature lifecycle), [ADR 0467](0467-features-land-one-at-a-time-on-the-tested-tree.md) (direct publication), [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) (per-Task pull requests)

## Context

A Feature can deliver its Tasks in one repository while work continues in another.
T-8n9kq also allows a person to merge a pull request or add Tasks after publication.
The current branch alone cannot tell a paired device which Tasks previously reached the base.
A squash merge may have removed the remote branch and left no parent pointing at the reviewed commit.

## Decision

Use the repository's system landing event as the record of which Tasks reached its base.
Rebuild the membership, branch, base and published commit from those events on existing Boards.
For a human merge, match the pull request URL, repository, branch, reviewed head and target, then verify the reported merge commit in the freshly fetched upstream history.
The same recording transaction covers direct and human merges.

When a new Task appears in that repository, derive an open state from the unpublished membership.
On first use, append the previous publication's short commit id to the managed branch name and start from the current upstream base.
Keep published Tasks out of the next combined review and landing.
Cancellation provides no publication evidence and leaves the branch in place.

## Rejected alternatives

Replacing the previous verdict without retaining its members would send old Tasks through review again.
Reusing the same branch name could pick up a surviving remote ref or the previous pull request.

## Consequences

Each device rebuilds the projections for Features with branch events once.
The recorded memberships also indicate when a Blocker in a different repository has reached its base.
An older device cannot distinguish successive publications, so upgrade devices running Land together.

## Invalidation conditions

If a repository can have several live branches for one Feature at once, give each publication its own identifier before allowing concurrent reviews.
If a forge stops reporting the merged head or commit, leave those merges unconfirmed until a replacement check establishes both.

## Validation

The lifecycle tests use disposable Git remotes on Linux under WSL and native Windows, with simulated GitHub responses.
They exercise cross-repository order, two successive publications, project opt-out, cancellation and a squash merge with the source branch removed.
Live GitHub and macOS were not exercised.
