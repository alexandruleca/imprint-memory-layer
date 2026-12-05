---
title: ADR 0370 — Assignment time lives on the Task projection
description: Needs-you versions an assigned row from projected user_assigned_at instead of walking every event on each read.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md) — where the assigned-row version comes from
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (projection), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you)

## Context

Needs you versions an "Assigned to you" row by the last time `user` was added as an assignee, so a dismissal stays until that assignment happens again (ADR 0265).
Each Needs-you read called `tasks.history` for every assigned Task and scanned every event.
On a Board with many Tasks assigned to the person that walked the full event log per row on every Home, Board and Agents poll.

## Decision

The Task projection stores `user_assigned_at`: set on create when `user` is among the initial assignees, updated whenever an `assigned` event adds `user`, and cleared when `user` leaves the assignees.
Needs you reads that field for the row version.
A projection written before this field still walks history once so dismissal keys stay correct; the next write that projects the Task fills the field.

## Rejected alternatives

- **Approximate with `status_at` or `updated_at`.** Cheaper, but a comment or claim would change the version and bring a dismissed row back, which ADR 0265 forbids.
- **Cache assigned-at in the Needs-you API process.** Helps one process only; paired devices and restarts would still scan, and the projection already folds every assign event.

## Consequences

- Needs-you assigned rows no longer scale with event-log length on each poll once Tasks have been projected under this rule.
- Older Boards keep correct dismissal keys via the history fallback until each Task is next written.

## Invalidation conditions

- If assignees can change without an `assigned` or `created` event that this fold sees, restore a read-time scan or another authoritative source for the version.
- If the history fallback on cold projections becomes the common path again (for example a bulk import that writes projections without folding), reproject those Tasks in upkeep instead of scanning on every Needs-you read.

## Validation

- Unit tests: create with `user`, add/remove `user`, and Needs-you row ids use `user_assigned_at` without calling `history` when the field is present.
- A projection lacking the field still matches the previous history-derived version.
