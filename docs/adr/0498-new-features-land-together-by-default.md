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

The default change has not been tested.
The owner will run the two-device trial after shipping, including conflict handling and an interruption during publication.
