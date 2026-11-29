---
title: ADR 0261 — The Dispatcher hands new work to its clients in turn
description: Each device's Dispatcher rotates new work and reviews through the clients allowed where the project lives, skipping unavailable or busy ones, while a Task assigned to a client keeps going to it, and dispatch.default_client becomes the opt-out that sends every unassigned Task to one client.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (the default client is the person's choice or the first allowed, which this would amend), [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (a review uses another client than the work's, which this would amend), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI as a third client)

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

Not implemented yet.
