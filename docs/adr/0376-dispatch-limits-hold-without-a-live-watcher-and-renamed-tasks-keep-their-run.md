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
- **Deadline on the client.** Each Dispatched run's environment carries `IMPRINT_DISPATCH_DEADLINE`. The holder's MCP server renews no Dispatched claim past it. On that same renew path, once the deadline has passed, it also `request_stop`s its `IMPRINT_DISPATCH_RUN`, so the session ends with no watcher and no dashboard. The dashboard loop's `stop_past_deadline` remains a backup when the MCP server is gone too.
- **Stable Task identity on the run.** Each session run stores the Board Task's `task_uid`. Resolution prefers that uid, then updates `run.task` to the current public id when a sync collision renamed it. `_uid` still finds a Task by current id or `former_ids` for ordinary Board lookups; alone it is not enough when the older colliding Task kept the original public id (ADR 0218). Cleanup removes the worktree path recorded on the run, not a path rebuilt from the (possibly renamed) public id.
- **Deadline without a watcher.** The MCP renew path is the primary stop when the watcher is dead; `stop_past_deadline` stays available for the dashboard tick as a backup.

## Rejected alternatives

- **A separate flock beside the run store.** The store's write lock already serialises inserts across processes that share the data directory.
- **Only the loop stops overdue runs.** Without stopping renewals, a claim stays live after the process is killed until the lease ages out.
- **Prefer `former_ids` over the current id in `_uid` when both match.** When the local Task was older and kept the id, that would retarget ordinary lookups to the renamed peer.

## Consequences

- The CLI and the dashboard cannot both start past the concurrency limit.
- A Dispatched session whose watcher died stops holding its claim at the session limit, and overdue processes can be stopped without a live watcher.
- A sync id collision no longer ends an in-flight Dispatched run or retargets it to the competing Task.

## Invalidation conditions

- If Dispatched MCP servers no longer inherit the run environment, the deadline must travel another way and the renew test fails.
- If runs stop recording `task_uid`, collision resolution falls back to the public id and the collision test fails.

## Validation

On 2026-12-05, in WSL on Linux x64: `tests/test_dispatch_ytc4j.py` — concurrent `store.add(..., concurrency=1)` yields one ok and one refused; `renew` past `IMPRINT_DISPATCH_DEADLINE` leaves a held claim unrenewed; `tasks_tool.renew_now` past the deadline `request_stop`s the run with no dashboard; cleanup of a renamed run calls `remove_recorded` on the path stored at start; a real sync collision keeps the run on its `task_uid` while the older Task keeps the public id.

Not verified: native Windows and macOS; a live Dispatched client with a killed watcher end-to-end.
