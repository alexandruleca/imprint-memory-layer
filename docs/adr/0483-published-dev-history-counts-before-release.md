---
title: ADR 0483 — Published dev history counts before release
description: A manual Task can land on the same remote’s dev branch while the registered checkout stays on main.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0287](0287-agent-checkpoints-record-local-git-observations.md) — exclude integrated dev history from stack warnings
  - [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — recognize a manual landing before release

## Context

For T-hachw the project checkout and the Board both named `main`.
Work had reached `dev` and was waiting for release.
Checkpoint warnings counted earlier integrated Tasks as dependencies, and the Board presented the release wait as a missing merge.

## Decision

When the inferred base is `main`, compare a manual `task/` or `dev` checkpoint with both the base and the same remote’s published `dev`.
A checkpoint uses the locally available remote-tracking ref and falls back to `origin` for an untracked main checkout.
A commit already in that history is outside the stack of unlanded work.
The Board accepts a checkpoint naming dev or a recorded landing for the revision when the published dev history contains it.
A Task branch alone cannot tell a release checkout from a project that switched its base to main.
Land confirms an already integrated revision against the remote before naming it in a deployment note.
The integration check never authorizes a push.
A recorded Task base, Feature target or explicit main checkpoint retains its own meaning.

## Rejected alternatives

- Prefer dev for every new branch or push whenever it exists. That changes the destination of unrelated work on main.
- Trust a local dev branch. It can contain unpublished work.

## Consequences

The Board can show a Task as landed while the release still waits.
This observation cannot satisfy a Blocker check that requires the work on main.
A reviewer checks older stacking warnings against current published work.

## Invalidation conditions

Revisit the rule if projects use dev for unrelated experiments or need a different integration branch alongside the release checkout.

## Validation

The Git fixtures in `test_tasks_tool`, `test_landing` and `test_dispatch_deploy` reproduce the warning, label and Land decision with a main checkout.
The tests distinguish a genuine dependency and check that main stays unchanged.
