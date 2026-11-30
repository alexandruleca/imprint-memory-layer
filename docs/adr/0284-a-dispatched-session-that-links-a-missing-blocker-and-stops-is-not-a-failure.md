---
title: ADR 0284 — A Dispatched session that links a missing Blocker and stops is not a failure
description: When a Dispatched work session links an open Blocker during its run and ends without moving the Task to Review, the Dispatcher records the run as stopped rather than failed, so waiting on missing work never counts toward handing the Task over or switching the Dispatcher off.
---

- Status: Accepted
- Date: 2026-11-30
- Amends: [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) — its "the session released it unfinished: failed", for a release or end after this run's session linked an open Blocker
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (failures and stops), [ADR 0243](0243-a-dispatched-session-that-releases-its-task-at-the-persons-word-ends-as-stopped.md) (a release at the person's word is a stop), [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) (a Blocker counts once its work is in the base), [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) (what counts toward the Task's failure limit), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) (ending on a Question is a stop)

## Context

On Northrend on 2026-11-30, a Codex session Dispatched for T-b5fja found that the work it needed was not on `dev` yet. As the built-in skills tell agents ([ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)), it linked T-z9c79 as a Blocker, checkpointed, commented to the person and ended with exit code 0. The Dispatcher recorded the run as `failed` ("ended (exit code 0) without moving the Task to Review").

[`dispatched.finish`](../../imprint/dispatch/dispatched.py) treated only two endings without Review as a legitimate stop: a release at the person's word ([ADR 0243](0243-a-dispatched-session-that-releases-its-task-at-the-persons-word-ends-as-stopped.md)), and a Question the session asked ([ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)). Linking a Blocker was not among them, so the session counted toward `dispatch.failure_limit` and toward the per-Task failure hand-off ([ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md)) for doing what the skill asks.

## Decision

A Dispatched work run whose session linked a Blocker to its Task during the run, which is still open when the run ends, without moving the Task to Review, is recorded `stopped` with the detail "linked T-… as a Blocker; the Task waits for it", whether the claim was released by the session or by Imprint when the client ended. A stopped run counts toward neither the Task's two failures nor `dispatch.failure_limit`.

Only a Blocker this run's own session added counts. A Blocker linked before the run started, or by someone else during the run, leaves the end a failure as today. A Blocker this session linked that is already Done when the run ends is also a failure: the Task is not waiting on it.

The Task is offered again by the existing rule of [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) once the Blocker is Done and its work has reached the base. The `imprint-dispatch` skill says that linking a missing Blocker and ending is a legitimate stop.

## Rejected alternatives

- **Leaving the end as failed.** The skill tells the session to link and stop; counting that as a failure hands the Task to the person and can switch every role off after three such waits.
- **Any open Blocker on the Task makes the end a stop.** A Blocker linked before the run, or by the person during it, would then hide a session that crashed or ran out of time.
- **Treating a Done Blocker the session linked as a stop.** The Task is not waiting on it; the session should have continued or failed for another reason.

## Consequences

- Sessions that correctly wait on missing work no longer burn the Task's failure budget or the device's failure streak.
- The end-of-run note names the Blocker, so the person can see what the Task waits on.

## Invalidation conditions

- If sessions link unrelated Blockers to end without counting as failures, require the Blocker's project or Feature to match the Task's, and amend this record.
- If a Blocker linked by a paired device's sync of this session's own event is not seen as this run's, broaden how "this session" is recognised, and amend this record.

## Validation

T-bwr6n, 2026-11-30, `tests/test_dispatch_comments.py` `BlockerStopTests`:

- a fake client that links an open Blocker and ends is recorded `stopped` with the Blocker in the detail, and `failures_in_a_row` stays 0;
- a Blocker the person links while the session hangs, then the client is killed, is still `failed`;
- a Blocker linked before the run starts, then a failing client, is still `failed`;
- a client that links a Done Blocker and ends is still `failed`.

**Not run:** a real Dispatched client on another OS; the existing ADR 0254 offer-again path once the Blocker lands.
