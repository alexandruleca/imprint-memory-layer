---
title: ADR 0465 — Review and CI must pass on the same Feature commit
description: Land checks the full workflow on the published Feature branch and a single reviewer checks the combined change in a detached checkout before that revision can enter the queue.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Repositories in Feature branch mode with the Feature enabled for dispatch
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) (Feature branches), [ADR 0461](0461-a-feature-branch-conflict-returns-the-task-to-review.md) (Task integration), [landing](../dispatcher/landing.md#combined-review-and-ci)

## Context

A reviewer can approve two Tasks separately and miss an incompatible change between them.
A quick test of one Task branch says little about the combined change.
In this repository full CI runs on pushes to dev and main and on pull requests into those branches.
T-kqs6v requires a combined review and full CI on one revision before a Feature can enter the queue.

## Decision

Land identifies the shared branch from the Board and the remote from the tracked project base.
When the repository's remaining Tasks are Done and their Git changes are on the shared branch, it brings in the base.
Keep the full commit IDs of the base, the shared branch and the children's landings together with the review, round count and CI verdict in a single system-written verification field per repository.
A changed revision needs a fresh review and its own CI result.
A successful review can wait for CI.

Use the normal Review rotation, skipping the client that worked the most Tasks when another is available.
Use a deterministic Done Task's landing claim to coordinate the run across devices.
The reviewer gets a detached checkout at the shared commit, the Feature and its Tasks.
It reports findings with files and reasons.
The Dispatcher verifies the published commits again and writes the result and all findings together, preserving the child's handoff.
Findings become Ready Tasks in the Feature.
At the review limit they go into Backlog assigned to the person, which places them in Needs you.

Read the full CI workflow on that commit.
When only a pull request runs it, open one draft from the first merged Task and mark it ready after a passing review.
Only a successful full workflow on this commit, branch and event counts.
A repository without workflows states that no CI ran.
An unavailable or unrecognised workflow leaves the Feature waiting with a reason.

## Rejected alternatives

- Claiming the Feature itself conflicts with the Board rule that its status follows its Tasks.
- Recording a verdict in a child's checkpoint would replace the handoff Land uses to verify its revision.
- Addressing a comment to the person on a completed Feature would miss Needs you because that inbox filters ended work.
- Accepting a green rollup from the quick branch tests would miss failures in the full matrix.

## Consequences

The landing queue can check which revision the evidence covers.
Older devices ignore the new field.
The switch stays off by default.
Branches with conflicts, unfamiliar workflow filters or unavailable CI can need intervention.
This decision covers admission to the queue.
The later queue must verify the remote again before it merges.

## Invalidation conditions

If a repository uses a different full workflow or CI provider, add explicit identification and commit checks for that provider.
If the Board adds a shared reservation for a Feature repository, move coordination there and remove the child claim.

## Validation

The Linux tests in `tests/test_dispatch_feature_review.py` use local Git remotes and a simulated client.
They cover a changed base, a fresh review, findings, the round limit, reviewer choice and waiting for CI.
`tests/test_dispatch_feature_ci.py` exercises draft handling and stale or unreadable CI using simulated GitHub responses.
Live GitHub operations and native Windows and macOS runs remain unverified.
