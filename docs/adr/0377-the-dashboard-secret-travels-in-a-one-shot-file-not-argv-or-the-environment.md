---
title: ADR 0377 — The dashboard secret travels in a one-shot file, not argv or the environment
description: Launchers hand the person-acting secret to the dashboard and the desktop app through a 0600 one-shot file whose path alone may appear in argv or the environment; the secret itself never does.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) — launcher hand-off channel
  - [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) — same hand-off for every person-acting route that secret guards
- Related: [docker.md](../docker.md)

## Context

[ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) delivered the person-acting secret to the dashboard server in `IMPRINT_DASHBOARD_SECRET` and to Electron on `--imprint-dashboard-secret=…`.
A same-user process can read another process's command line and its initial environment on Linux, Windows and macOS, so that hand-off left the secret visible after start.
ADR 0320's invalidation condition called for a channel that does not put the secret in argv or the environment.

## Decision

Launchers write the secret to a new file under the data directory with mode `0600` (best-effort on Windows), pass only that path (`IMPRINT_DASHBOARD_SECRET_FILE` or `--imprint-dashboard-secret-file=`), and the child reads then deletes the file.
The Go `ui serve` supervisor keeps the secret in memory and writes a fresh file for each Python start, including restarts.
Hosted and Dispatched child environments continue to drop both the file path variable and the legacy secret variable.
Containers that intentionally pin a secret across restarts may still set `IMPRINT_DASHBOARD_SECRET` in their environment ([docker.md](../docker.md)); that residual is the person's choice for a long-lived container secret, not the local launcher path.

## Rejected alternatives

- **Inherited pipe or anonymous FD alone.** Clean on Unix; Windows and Electron packaging need a second story. A one-shot file works the same on Linux, macOS and Windows.
- **Keep the secret in argv/env and clear it after read.** The kernel's initial environ and command line remain readable after the process mutates its copy.

## Consequences

- After a local dashboard or desktop start, the secret is not present in the process command line or initial environment.
- A same-user agent that can read the data directory during the brief window before the child deletes the file could still learn it; the window is one read at start.

## Invalidation conditions

- If launchers again place the secret value in argv or the environment, the Linux `/proc` check below fails.
- If a platform cannot create a user-only file, another exclusive channel is required and this record is amended.

## Validation

On 2026-12-05, in WSL on Linux x64: `tests/test_dashboard_auth.py` — one-shot file is preferred, deleted after read, and agent launchers drop both variables; a spawned Linux process after `consume_launch_secret` has the secret absent from `/proc/self/environ` and `/proc/self/cmdline`; Go `ui open` passes `--imprint-dashboard-secret-file=` and never the secret value; Electron service and main tests use the file path.

Native Windows and macOS use the same file hand-off; their process-list equivalents of `/proc` are not exercised in this suite (mocked unit paths cover the readers).
