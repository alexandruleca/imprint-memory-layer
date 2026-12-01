---
title: ADR 0307 — The Dispatcher's status answers from what the device knows
description: The Board's strip and `imprint tasks dispatch status` ask git nothing about Done Tasks, serving the landing answers the device has and leaving the rest to the background refresh, take a project's folder resolution and worktree listing up to 30 seconds old, and reuse a session folder's project for ten minutes; the dispatch store skips its schema checks for a file this process already prepared.
---

- Status: Accepted
- Date: 2026-12-01
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the status), [ADR 0289](0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md) (the pause it shows), [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md) (a read's landing budget), [ADR 0305](0305-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) (landing answers)

## Context

On 2026-12-01 about 21:20, Northrend's `GET /api/tasks/dispatch?workspace=default` did not answer within 40 s, and `imprint tasks dispatch status` hung for over a minute. Northrend runs the Windows runtime with its projects in WSL Ubuntu-26.04 and has about 200 Done Tasks. At 21:38, two warm calls took 7.3 s and 6.3 s.

A profile on the live data, with the dev code under the installed runtime's Windows Python, timed each piece on the request thread. The landing settings writes were patched out. A warm call took 7.1-7.6 s:

| Piece | Warm cost |
|---|---|
| `folders.resolve` | 4.6-4.8 s for 4 calls |
| of which naming the projects of recent session folders (`_session_project` over `\\wsl.localhost`) | 3.0-3.1 s |
| of which `git rev-parse` through `wsl.exe` | about 0.4 s a call |
| `loop.candidates` (mostly its folder resolutions) | 2.7 s |
| `symptoms.compute` | 0.8-1.0 s |
| `worktrees.listing` | 0.6-0.7 s for 2 calls |
| dispatch store (`store._connect`, a dozen statements per connection) | about 7 ms each, 37 for the candidates and 48 for symptoms |

Landing's own read was cheap when warm (0.07 s). Cold, it spent up to its one-second budget on git (ADR 0302), and the background refresh's git ran alongside the request through WSL. The first call in a fresh process also spent 13-42 s detecting the clients in each WSL distribution.

## Decision

- **No git about Done Tasks.** The status, including the Work candidates and the pause it lists, reads landing with no git budget (`landing.cached_only`). It serves the answers this device has: in memory, stored, or **unknown here**. The rest are left to the background refresh. The Dispatcher's own pass still reads landing within ADR 0302's budget before it starts work.
- **Young folder answers.** Unless asked to refresh, the status takes a project's folder resolution and its worktree listing when either is at most 30 s old (`folders.reuse`, `REUSE_FOR`), from any caller, the Dispatcher's passes included. A start always resolves afresh. The project a session folder is named after is kept for ten minutes (`SESSION_PROJECT_TTL`).
- **A prepared store opens plainly.** A dispatch store file this process already put in WAL mode and brought up to date is opened without checking it again. Its identity is the path, inode and creation time, so a new file is prepared again. The migration of earlier releases' Deploy and Shepherd roles still runs on every connection.

## Rejected alternatives

- **Caching the whole status for a few seconds.** The strip polls every five seconds and starts, stops and role switches must show at once. Caching only the slow lookups keeps those fresh.
- **A longer read budget for landing.** The status would still wait on WSL's git while the background refresh competes for it, and Land's and Work's own decisions do not depend on what the strip shows.
- **Resolving folders once per process.** A person checks out another branch or maps a project while the server runs; 30 s bounds how long the strip can be behind.
- **A pooled connection per thread for the dispatch store.** A process-wide connection shared across threads crashed in CI (T-qp55m); skipping already-done checks needs no shared connection.

## Consequences

- On Northrend's live data with this code, a warm status took 1.1-1.65 s, from 7.1-7.6 s. Most of what is left is the Board reads and symptoms' per-Task history.
- After a restart, or for Tasks new to Done, the strip can show no pause, or a smaller one, until the background refresh has answered. The Dispatcher's pass still gates Work by ADR 0289 from its own read.
- The strip's "next" list and its skipped, occupied Tasks can lag a checkout or a new worktree by up to 30 s. The strip's refresh, and `imprint tasks dispatch status`, which always refreshes, resolve them afresh; both still take landing from what the device keeps, its stored answers in a new CLI process.
- A session folder whose project changes, for a new manifest or a rename, is named the old way for up to ten minutes.
- The first status in a fresh process still detects the clients in every WSL distribution, which took 13-42 s on Northrend.

## Invalidation conditions

- If the strip's pause or "next" list lagging the Dispatcher's own decision confuses people, have the pass store what it decided and let the strip show that.
- If folder resolution becomes cheap (a mapping for every project, or git outside `wsl.exe`), drop `folders.reuse`.
- If the dispatch store gains migrations that must run while another release writes the same file, run them on every connection as the legacy role migration is.

## Validation

T-r2w21, 2026-12-01:

- `tests/test_dispatch_unlanded.py` `test_the_status_asks_git_nothing_about_done_tasks`: with three Done Tasks and no answers, the status computes none on the request and starts the background refresh. It fails without `landing.cached_only`.
- `tests/test_dispatch_folders.py` `ReuseTests`: a resolution asks git once within `reuse` and every time outside it, an answer older than allowed is asked again, and a session folder's project is named once while young.
- `tests/test_dispatch_roles.py` `test_a_store_this_process_prepared_is_opened_without_checking_it_again`. `test_legacy_landing_modes_are_migrated_per_workspace_and_survive_downgrade` still passes.
- On Northrend, read-only against the live data with the installed runtime's Python. Each piece of `status.status('default', projects=False)` was timed on the request thread over four calls in one process:
  - Before: 22.7 s first, then 7.1, 7.4 and 7.6 s.
  - After: 26-46 s first, almost all of it client detection, then 1.65, 1.14 and 1.38 s, while a background landing refresh ran.
