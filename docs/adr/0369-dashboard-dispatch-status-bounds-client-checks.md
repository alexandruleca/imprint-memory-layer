---
title: ADR 0369 — Dashboard Dispatcher status bounds client checks
description: Dispatch status routes always use the 2 s client-check budget so the Board strip cannot wait on every CLI probe.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (Dispatcher), [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (which clients are dispatched), [ADR 0307](0307-the-dispatchers-status-answers-from-what-the-device-knows.md) (status from what the device knows), [ADR 0337](0337-a-dispatcher-switch-answers-with-the-switch-alone-off-the-event-loop.md) (switch answers fast), [ADR 0367](0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md) (client check is a POST)

## Context

The Board strip's first open calls `POST /api/tasks/dispatch/refresh` so client install state is fresh (ADR 0222, ADR 0367).
`status.status(..., refresh=True)` without `client_check_seconds` runs each place's CLI probes to their full timeout (about 15 s each).
On a device with several WSL places that can mean tens of seconds before the strip shows roles and clients, while `PUT` already answered fast (ADR 0337) and the Windows CLI path already passed a 2 s budget.
The budget and `client_checks_pending` already exist on `status.status`; the dashboard routes simply never used them.

## Decision

`GET /api/tasks/dispatch` and `POST /api/tasks/dispatch/refresh` always pass `client_check_seconds=CLI_CLIENT_CHECK_SECONDS` (2.0).
A partial listing may report `client_checks_pending` for places that did not finish; the next poll without refresh reuses what is known.

## Rejected alternatives

- **Skip the first-open refresh.** Avoids the worst wait, but then a first look after installing a client still shows a stale listing until the hourly refresh; the budget already lets refresh stay.
- **Raise the budget above 2 s for the dashboard.** Would reintroduce multi-second hangs on slow CLIs; 2 s matches the Windows CLI status path and ADR 0307's preference for answering from what is known.

## Consequences

- Opening the Dispatcher strip stays within about two seconds of client probing even on a busy multi-place device.
- A place whose check did not finish may show as unknown until a later status; the strip already refreshes every 5 s.

## Invalidation conditions

- If client detection can no longer finish usefully inside two seconds on supported platforms, raise the budget with a measured floor, or move detection fully off the request path.
- If the strip must show a complete fresh listing before any role switch, give that a separate explicit refresh action rather than blocking the default status.

## Validation

- A unit test of the dashboard routes asserts `client_check_seconds` is passed into `status.status` for both `refresh` values.
- Manual: open the Board strip on a device with WSL places; status returns without waiting for every CLI's full timeout.
