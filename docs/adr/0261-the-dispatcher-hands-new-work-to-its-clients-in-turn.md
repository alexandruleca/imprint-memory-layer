---
title: ADR 0261 — The Dispatcher hands new work to its clients in turn
description: Each device's Dispatcher rotates new work and reviews through the clients allowed where the project lives, skipping unavailable or busy ones, while a Task assigned to a client keeps going to it, and dispatch.default_client becomes the opt-out that sends every unassigned Task to one client.
---

- Status: Amended
- Date: 2026-11-29
- Amends:
  - [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its default client: unassigned Tasks go to the allowed clients in turn, and `dispatch.default_client` becomes the opt-out
  - [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) — its reviewer: the next client in the Rotation that did not do the work
- Amended by: [ADR 0298](0298-each-dispatcher-role-may-pin-its-own-client.md) — an optional client pin per session-starting role sits between a Task's assignee and `dispatch.default_client` / the Rotation
- Related: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI as a third client)

## Context

A Task assigned to no client goes to `dispatch.default_client`, else to the first allowed client in the runners' order (`clients.default`). On Northrend that is always Claude Code: all 28 work runs in the default workspace up to 2026-11-29 went to it, and its 16 reviews went to Codex. Codex's only work runs were 3 in a smoke-test workspace, on Tasks assigned to it. The owner (2026-11-29): "tasks should be dispatched round robin to available clients not just default to 1 of them like it works now".

## Decision

**The rotation.** Each device's Dispatcher keeps a Rotation per workspace and per place: this system, or each WSL distribution. A Rotation runs through the clients allowed there, in the runners' order. Each new work run goes to the next client in turn, skipping any that is unavailable or at its concurrency limit. Unticked clients are not in it. The Rotation's position is kept on the device, in `data/dispatch.sqlite3`, and is not synced.

**What still decides the client:**

- A Task assigned to a client goes to that client.
- A Task's next round goes to whichever client is next, not to the one that worked it before. Each run starts fresh from the Checkpoints.

**Reviews.** A review takes the next client in the Rotation that is not the one that did the Task's last work. It falls back to that same client only when it is the only one allowed.

**`dispatch.default_client`** becomes an opt-out. When it is set, every unassigned Task goes to that client, and there is no Rotation.

## Rejected alternatives

- **The default client, as now.** One client did every piece of work.
- **A random client.** Runs would be spread unevenly over short stretches.
- **A Rotation shared across devices.** It would need syncing for little gain: each device's clients and limits differ.

## Consequences

- Work spreads over Claude Code, Codex and Cursor CLI wherever they are allowed, and each client's usage limits are spent more evenly.
- Successive rounds of a Task are done by different clients.

## Invalidation conditions

- If one client's work is returned by reviews far more often than the others', weight the Rotation or take that client out of it.

## Validation

- `tests/test_dispatch_clients.py` `RotationTests` covers:
  - the Rotation per workspace and place, in the runners' order, passing over a client that left the choices;
  - skipping a client that runs a session at that place while another is free;
  - a Task assigned to a client keeping it;
  - `dispatch.default_client` as the opt-out;
  - a reviewer taking the next client that did not do the work, also when the default client did it;
  - a started run moving the Rotation on, so the next candidate goes to the next client, and the strip's status naming it.
- `test_dispatch_*` passes on Linux.
- The dashboard's TypeScript checks and ESLint pass for the strip's "In turn" choice.
- **Seen on real devices, 2026-11-28 to 2026-12-01** (T-r86rp, T-g4kmb): Northrend's Dispatched starts went to Claude Code 147, Codex 142 and Cursor CLI 76 (Outland.local's 89 and bedrock's 66 used all three too). Its Work starts on 2026-12-01 took the clients in turn (Claude Code, Cursor CLI, Codex, …), and its Rotation record names the last client it started. Cursor CLI took reviews, e.g. T-z9c79's on 2026-11-30 at 23:10.
