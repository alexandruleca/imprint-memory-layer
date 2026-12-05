---
title: ADR 0376 — Dispatch limits hold without a live watcher, and renamed Tasks keep their run
description: Concurrency is taken under the run store's write lock; session time stops claim renewals and overdue processes; former Task ids still resolve after a sync rename.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (Dispatcher limits), [ADR 0218](0218-imprint-renames-a-task-whose-id-another-device-gave-out.md) (id collisions rename), [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) (claim renewals), [tasks](../tasks.md)

## Context

`dispatch.concurrency` was checked, then a run started, in each of the CLI and the dashboard loop separately, so two processes could both pass and exceed the limit.
`dispatch.session_minutes` was enforced only by the watcher's step; a killed watcher left the client's MCP server renewing the claim past the limit.
A Task renamed by an id collision on sync kept its old id in `former_ids`, but `_uid` looked up only the current id, so a Dispatched run that still named the old id treated the Task as gone.

## Decision

- **Concurrency under one write lock.** Recording a session run (`work` / `review` / `refine` / `mend` / `shepherd`) counts unfinished session runs inside the same SQLite `BEGIN IMMEDIATE` as the insert and refuses when at `dispatch.concurrency`. Land stays outside that gate.
- **Deadline on the client.** Each Dispatched run's environment carries `IMPRINT_DISPATCH_DEADLINE`. The holder's MCP server renews no Dispatched claim past it. The dashboard loop also stops unfinished session processes whose started time plus `dispatch.session_minutes` has passed.
- **Former ids resolve.** `_uid` finds a Task by its current id or by an id listed in its `former_ids`, so a rename mid-run does not stop the run.

## Rejected alternatives

- **A separate flock beside the run store.** The store's write lock already serialises inserts across processes that share the data directory.
- **Only the loop stops overdue runs.** Without stopping renewals, a claim stays live after the process is killed until the lease ages out.

## Consequences

- The CLI and the dashboard cannot both start past the concurrency limit.
- A Dispatched session whose watcher died stops holding its claim at the session limit.
- A sync rename no longer ends an in-flight Dispatched run.

## Invalidation conditions

- If Dispatched MCP servers no longer inherit the run environment, the deadline must travel another way and the renew test fails.
- If Task ids stop being renamed into `former_ids` on collision, the former-id lookup is unused.

## Validation

On 2026-12-05, in WSL on Linux x64: `tests/test_dispatch_ytc4j.py` — concurrent `store.add(..., concurrency=1)` yields one ok and one refused; `renew` past `IMPRINT_DISPATCH_DEADLINE` renews nothing; `_uid` resolves a former id after a rename.

Not verified: native Windows and macOS; a live Dispatched client with a killed watcher end-to-end.
