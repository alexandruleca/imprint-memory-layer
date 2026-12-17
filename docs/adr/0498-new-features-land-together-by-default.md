---
title: ADR 0498 — New Features land together by default
description: New Features use a shared branch per repository unless the person opts out.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: First start on devices without an explicit setting
- Amends: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) — the default and timing of rollout

## Context

T-xm481 originally put a live two-device trial before the default change.
The owner chose to perform the live checks after shipping.
The Board already distinguishes work that started before the first branch decision from new work.

## Decision

Default `dispatch.feature_branches` to true.
Keep the existing first-start rule, explicit opt-outs and per-project exceptions.
The person still chooses whether to dispatch a Feature.
Combined review, CI and publication rules stay in force.

## Rejected alternatives

Waiting for the trial would prevent the owner using the shipped build for that trial.
Changing the mode of an existing Feature could strand Tasks whose checkpoints name the project base.

## Consequences

New Features need a shared upstream for automated work.
Older work keeps landing per Task and standalone Tasks keep their original workflow.
A device with an explicit false setting keeps it.

## Invalidation conditions

If an upgrade changes the base of work already started, then revert the default until that transition is safe.

## Validation

The two-device trial ran on 2026-12-17 with real sessions, git and GitHub CI, on v0.79.0-dev.1 and a throwaway repository (T-xm481).
Five Features and two standalone Tasks landed, and the project's 45 tests pass on the base.
In a second round, with three of the fixes below installed, two overlapping Features and a standalone Task landed without anyone stepping in.
A conflict reached the person after two refused repairs, and one that only the person can decide came as a Question.
Killing the publishing device just before and just after its push left the base without the Feature and with all of it, and the other device finished both landings.

The trial found five faults, all fixed since: the base's CI could not be read with an older GitHub CLI, a landing session's only checkpoint was refused, a combined review overtaken by its base counted as a failure, a verdict with its reasons around it was not read, and a Task branch another device had removed was reported as kept.
One device ran every session.
Pull requests, a Feature across two repositories and macOS were not part of the trial.
