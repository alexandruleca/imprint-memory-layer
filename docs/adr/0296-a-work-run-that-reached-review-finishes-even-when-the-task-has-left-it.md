---
title: ADR 0296 — A work run that reached Review finishes even when the Task has left it
description: A Dispatched work run whose session moved the Task to Review during the run is recorded with outcome review and has its branch pushed, even when the Task is Done or back in Ready by the time the run ends; a run whose claim was lost mid-run is recorded as lost even when the Dispatcher's periodic check never saw it, so a fast person move or a late sync cannot turn a finished or claim-lost run into a failure or leave the branch unpushed.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) — its end-of-run outcome for work: success is the session's move to Review during the run, not only the Task still being in Review when the run is recorded
  - [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) — its "While the session runs": a claim lost mid-run is recorded as `lost` when `finish` sees it, even if the periodic check never stopped the session first
  - [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) — its "the person … moved the Task to … Done: stopped" when that Done (or a move back to Ready) follows this run's own move to Review: the run is still finished as review; and a mid-run loss that the session noticed before the check still ends as `lost`
  - [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) — its "When a Dispatched work run ends with its Task in Review": push when the run's outcome is review, including after the Task has left Review
- Related: [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) (what counts toward the Task's failure limit), [ADR 0284](0284-a-dispatched-session-that-links-a-missing-blocker-and-stops-is-not-a-failure.md) (history during the run decides a stop)

## Context

On Northrend on 2026-12-01, a Cursor session Dispatched for T-9a4r5 moved the Task to Review at 07:55:57. Nine seconds later the person moved it to Done. When the run ended at 07:58, [`dispatched.finish`](../../imprint/dispatch/dispatched.py) treated only "the Task is in Review" as success:

- it recorded the run as `failed`, "ended (exit code 0) without moving the Task to Review", which counts toward `dispatch.failure_limit` and the per-Task hand-off ([ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md));
- it never pushed `task/9a4r5-…`, so the commit lived only in that device's worktree and no other device could land or review it.

The same hole exists if the person (or a reviewer) moves the Task back to Ready before the run is recorded. The session already finished its work; only the status at record time had changed.

A second case the same morning: a Claude Code session for T-72h6w started after this device claimed the Task, then saw that an earlier claim from another device had won (sync lag). The session stopped correctly, but `finish` only recorded `lost` when the Dispatcher's periodic claim check (`LOST_CHECK`) had already set `lost=` on the call. A session that exits on the Board's "you lost the claim" before that check runs was recorded `failed` and counted toward the limits.

## Decision

A Dispatched work run counts as finished, outcome `review`, when its own session moved the Task to Review during the run, whatever status the Task has when the run is recorded. `finish` reads the Task's history for that session's move (the same pattern as [ADR 0284](0284-a-dispatched-session-that-links-a-missing-blocker-and-stops-is-not-a-failure.md)'s Blocker link). On that outcome Imprint pushes the Task branch as [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) already does for a run that ends while the Task is still in Review.

Such a run counts toward neither `dispatch.failure_limit` nor the per-Task failure count. A run whose session never moved the Task to Review is classified as before: failed when it ends short of Review without a recognised stop.

When `finish` is called without `lost=` already set, the Task still exists, and the run did not reach Review, `finish` also asks [`claimcheck.standing`](../../imprint/dispatch/claimcheck.py) for the run's session. On `LOST`, it takes the same path as a check that saw the loss first: outcome `lost`, no failure count, the other claim untouched. Every role gets this check.

A Task that became a Feature still stops as [ADR 0250](0250-a-dispatched-run-whose-task-becomes-a-feature-is-stopped.md), even if it reached Review first: a Feature's status is never the run's decision.

## Rejected alternatives

- **Leaving success as "status is Review when the run ends".** That is today's behaviour and the bug: a person move within seconds of Review turns a finished run into a failure and skips the push.
- **Treating any Done or Ready status after the run started as success.** A person Done without this session's Review move must stay a stop ([ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md)); a hang that never reached Review must stay a failure.
- **Pushing on every work run that ends with a commit.** Push is tied to the review outcome so a failed or stopped run does not publish unfinished work as if it were ready for review.
- **Relying only on the periodic claim check for `lost`.** A session that notices the Board and exits within the check interval would still be counted as a failure.

## Consequences

- A fast person move to Done (land it) or Ready after Review no longer burns failure budgets or leaves the Task branch only on one device.
- A claim lost mid-run ends as `lost` whether the Dispatcher stopped the session or the session exited first.
- `finish` reads history on work ends that are not already "still in Review", as it already does for Questions and Blocker links, and reads standing before treating an unfinished end as a failure.
- Reviewers and Deploy still see the branch once Imprint has pushed it on the review outcome.

## Invalidation conditions

- If a session's move to Review is attributed to another Board session after a token takeover in a way this history check misses, broaden how "this run's sessions" are recognised, and amend this record.
- If pushing after the Task is already Done races Deploy on another device, require the push to finish before Deploy's check, and amend this record or [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md).
- If `standing` at end-of-run misclassifies a FINISHED or RELEASED claim as LOST (or the reverse) under sync lag, tighten the check and amend this record or [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md).

## Validation

T-6b0wy, 2026-12-01, `tests/test_dispatch_remote.py` `ReviewThenMovedTests` and `tests/test_dispatch_claims.py` (Linux):

- a fake client that commits, moves to Review and hangs, then the person moves to Done, ends as `review` with the branch pushed, and `failures_in_a_row` stays 0;
- the same with Ready instead of Done;
- a client that never reaches Review is still `failed` and pushes nothing;
- a session that ends after an earlier claim from another device arrived, before the periodic check runs, ends as `lost` with no failure count and the other claim untouched.

**Not run:** a real Dispatched client on another OS; a person Done that arrives only after the client has already exited (covered by the same history check in `finish`).
