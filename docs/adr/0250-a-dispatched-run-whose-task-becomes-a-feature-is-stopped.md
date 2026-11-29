---
title: ADR 0250 — A Dispatched run whose Task becomes a Feature is stopped
description: When a Task a Dispatched run holds becomes a Feature, through a Task a paired device linked to it before the claim reached that device, the Dispatcher stops the run, or does not start its client, and records it as stopped, not failed, with the claim released.
---

- Status: Accepted
- Date: 2026-11-29
- Amends:
  - [ADR 0219](0219-agents-take-only-standalone-tasks-unasked.md) — its standalone rule, for a Task that stops being standalone while a Dispatched session works on it
  - [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) — when a running Dispatched session is stopped: also when its Task becomes a Feature, as stopped
- Related: [ADR 0242](0242-a-features-status-follows-its-tasks.md) (what a Feature is, and the refusal to make a held Task one, which this record backs up across devices), [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (the claim reaching the paired devices before the client starts), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (devices merge events by union), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (failures and stops)

## Context

T-e5zyz (2026-11-28): runeforge created T-8t6rp as Ready with the tag `feature`, then its Tasks. The Dispatcher claimed T-8t6rp at 18:02, before any Task named it as their Feature, and started a Claude Code session on it. [ADR 0219](0219-agents-take-only-standalone-tasks-unasked.md) rules that out. The Task named two gaps:

1. **Selection.** `takeable()`, and so the Dispatcher's candidates and reviews, knew a Feature only by its linked Tasks.
2. **The running session.** `Session._claim_ended` in [`dispatched.py`](../../imprint/dispatch/dispatched.py) stopped a run only when its claim ended or its Task was deleted. A Task that became a Feature during the run kept the run going.

[ADR 0242](0242-a-features-status-follows-its-tasks.md), merged on dev at 0cfd67a, closed the first gap. A Feature is created with `kind="feature"`. `_standalone()` in [`work.py`](../../imprint/tasks/work.py) leaves out every Task that is a Feature, with or without linked Tasks, and so do `reviews()` and `refinements()` in [`loop.py`](../../imprint/dispatch/loop.py). A Feature cannot be claimed or moved to Review. ADR 0242 rejected stopping the run, because the Board refuses to link a Task to one a live claim holds, or to edit a held Task into a Feature.

That refusal is checked only on the device that writes the link. Devices merge events by union ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)), so the second gap is still open in two cases. ADR 0242's own Consequences note the first:

- A paired device on an older release refuses nothing.
- A paired device on this release can link a Task to the held one before the claim reaches it. The Dispatcher's wait for its claim ([ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md)) covers only devices seen in the last ten minutes, and gives up after two minutes.

In either case the run keeps a Feature it can never finish, because a Feature's move to Review is refused. When its time runs out it is recorded as failed. That counts toward handing the Task to the person and toward `dispatch.failure_limit`, though the session did nothing wrong.

## Decision

The Dispatcher stops a Dispatched run whose Task is a Feature while the run holds its claim. This applies to work, review and refinement runs.

- **While it runs:** the check that already reads the claim every 10 seconds (`LOST_CHECK`) also reads whether the Task is a Feature. If it is, the session is stopped with "was stopped: the Task became a Feature, which is worked through its own Tasks".
- **Before its client starts:** if the exchange the Dispatcher waits for brings a Task that makes the run's Task a Feature, the client is not started. The run ends with "was not started: …", as for a claim the person released during the wait. The pass moves on to the next Task.

Both are recorded `stopped`, not `failed`, so neither counts toward the Task's two failures or `dispatch.failure_limit`. As for every stop, `finish()` releases the run's claim, posts Imprint's end-of-run note on the Feature and keeps the worktree. A lost claim still counts as lost: another session's claim is checked first.

A Feature is a Task with `kind="feature"` or with Tasks of its own ([ADR 0242](0242-a-features-status-follows-its-tasks.md)). The `feature` tag still means nothing to the Board.

## Rejected alternatives

- **Relying on the Board's refusal alone.** This is [ADR 0242](0242-a-features-status-follows-its-tasks.md)'s position. The refusal holds only where the link is written, and a link from a paired device arrives by union, as described above. Without a stop the run fails, which is the miscount [ADR 0243](0243-a-dispatched-session-that-releases-its-task-at-the-persons-word-ends-as-stopped.md) fixed for releases at the person's word.
- **The `feature` tag as the sign of a Feature.** Proposed in T-e5zyz and rejected by [ADR 0242](0242-a-features-status-follows-its-tasks.md): a tag is free text, and "feature" also marks ordinary feature requests. `kind` is the sign.
- **Recording the run as lost.** "Lost" means another session's claim won ([ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md)), and a lost run releases nothing. Here no other claim exists, the claim is still the run's, and Imprint must release it.
- **Leaving it to the session, whose skill says a Task that lists Tasks of its own is worked through them.** A session reads its Task only at the start, and a link that arrives later is noticed only if the session reads the Task again. Until then it works and is counted as described above. The Dispatcher already checks the claim every 10 seconds, so it can check the Task in the same read.

## Consequences

- A Task linked to a held one from another device ends that Dispatched run within about 10 seconds, without a failure, and the Feature's Tasks are taken through its frontier as [ADR 0219](0219-agents-take-only-standalone-tasks-unasked.md) says.
- What the session committed stays on its Task branch and in its worktree, which cleanup removes once the Feature is Done or Cancelled. Nothing carries that work over to the Feature's Tasks by itself.
- Releasing a Feature writes the status a released Task returns to (Ready, or Backlog without criteria) into the projection. A Feature's view ignores it, but it applies if the Feature is turned back into a Task.
- An interactive agent that holds a Task when it becomes a Feature this way is not stopped. Imprint starts and stops only Dispatched sessions. The agent learns of it when it next reads the Task, or when its move to Review is refused with the reason.
- Each check reads the Task once more, with the claim, every 10 seconds per running session.

## Invalidation conditions

- If paired devices ever refuse links on behalf of each other, for example a link that waits until the claim's holder agrees, a held Task can no longer become a Feature from another device. Then this stop is unneeded and this record is superseded.
- If a Feature ever gets work of its own that a session can finish, such as a review of the whole that [ADR 0242](0242-a-features-status-follows-its-tasks.md)'s invalidation conditions mention, a run may keep a Task that becomes a Feature, and this record is amended.
- If Dispatched sessions start reading their Task again after each tool call and end themselves when it becomes a Feature, the Dispatcher's check is redundant, and this record is amended.

## Validation

T-e5zyz, 2026-11-29, in WSL (Ubuntu, the repository's Linux venv, Python 3.12), on branch `task/e5zyz-dispatcher-takes-a-feature-created-ready`:

- `tests/test_dispatch_claims.py`:
  - `test_a_task_that_becomes_a_feature_stops_the_session_without_a_failure`: a fake client takes the claim over and keeps working, and a Task arrives by sync naming its Task as its Feature. The run ends `stopped` with the reason above, and its end-of-run tag says stopped. The failure count stays 0, the Task is a Feature with no holder and has its Task's status, the note says the claim is released, and the worktree is kept.
  - `test_a_task_that_became_a_feature_while_its_claim_travelled_starts_nothing`: the exchange brings that Task while the Dispatcher waits. The client never starts, and the run is `stopped` with "was not started: …". The failure count stays 0 and the claim is released.
  - `test_a_session_whose_task_stays_a_task_keeps_running`: another Task becoming a Feature does not stop the run.
- With the change to `dispatched.py` taken out, the first two tests fail ("the session was not stopped", "ClaimLost not raised").
- `tests/test_dispatch_loop.py` `test_a_ready_task_made_a_feature_before_its_tasks_exist_is_not_taken` and `tests/test_dispatch_reviews.py` `test_a_task_in_review_made_a_feature_is_not_reviewed`: a Feature without Tasks is neither a candidate nor reviewed, and nothing starts. This covers the selection side, which [ADR 0242](0242-a-features-status-follows-its-tasks.md) implemented. `tests/test_tasks.py` `test_agents_neither_claim_nor_take_a_feature_even_before_its_tasks_exist` covers `next` and `takeable()`.
- Not run: Windows and macOS, and two real paired devices.
