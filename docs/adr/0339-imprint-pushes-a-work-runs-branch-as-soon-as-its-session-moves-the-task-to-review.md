---
title: ADR 0339 — Imprint pushes a work run's branch as soon as its session moves the Task to Review
description: While a Dispatched work run's session is still running, the Dispatcher pushes its Task branch once its claim check sees the session's own move to Review, instead of waiting for the session to exit; the push at the run's end stays.
---

- Status: Accepted
- Date: 2026-12-04
- Amends: [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) — its "Imprint pushes the Task's branch" now also happens while the run is still going, as soon as the session's move to Review is seen
- Related: [ADR 0340](0340-a-review-waits-for-a-tasks-branch-for-ten-minutes-after-it-entered-review.md) (the reviewing device waits for this push), [ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md) (the session's own move to Review counts), [ADR 0329](0329-a-dispatched-runs-commits-reach-the-remote-however-the-run-ends.md) (a push however a run ends), [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (the claim check)

## Context

A Dispatched session moves its Task to Review through Imprint's MCP tools.
The move is a Board event, and it reaches the paired devices within seconds.
Imprint pushed the Task's branch only in `finish`, after the session's process had exited ([`dispatched.py`](../../imprint/dispatch/dispatched.py), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)).
A session usually writes a summary after the move, and its client takes time to exit, so the push came minutes after the move.

T-38n0g shows the gap:
- At 07:48 Cursor on one device moved the Task to Review at `dccb1b3e`.
- At 07:50 a second device's review check fetched the branch, still found the old tip, and commented that the commit was not in its copy of the repository.
- At 07:52 a third device fetched `dccb1b3e` and started the review.

The person saw the comment on every device as a false alarm.

The run's claim check already notices the move.
Every ten seconds, `Session._claim_ended` asks `claimcheck.standing`, which answers `FINISHED` once the session has moved the Task on ([ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md)).

## Decision

When the claim check of a running work run answers `FINISHED`, and the run's session moved the Task to Review during the run (`moved_to_review_in_run`, [ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md)), the Dispatcher starts pushing the run's Task branch at once.
It does not wait for the session's process to exit.
The push is ADR 0238's: done by Imprint, never forced, to the remote the run's base tracks.

The network push runs on a thread of its own, not on the Dispatcher's watcher under its lock.
A stalled remote (up to the Git network timeout) must not stop other running sessions from getting claim and time-limit checks, and must not hold `Dispatcher.stop` behind that timeout.
Once the session has exited, the watcher records the run only after that thread has ended, so the push at the run's end does not race it.
It does not wait for the thread: while the early push runs, `Session.step` returns as if the session were still running, and a later step records the run.

The early push happens once per run.
A failure is only logged.
The push in `finish` stays as it was.
It sends whatever the session committed after its move, and a failure there still comments to the person once.
Review runs, read-only runs and landing sessions are not pushed early; ADR 0329 covers how they end.

## Rejected alternatives

- **Pushing from the MCP server when the session calls the move, before recording it.**
  The MCP server is a child of the session's client.
  It runs under that client's sandbox and network rules, such as Codex's loopback-only profile ([ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md)).
  The tool call would also wait on a network push.
  [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) and [ADR 0329](0329-a-dispatched-runs-commits-reach-the-remote-however-the-run-ends.md) keep publishing with the Dispatcher, outside the session.
- **Holding the move's sync until the push is done.**
  Board events sync as they are recorded.
  Holding back one kind of event would add a second path through sync for a problem the Dispatcher can solve on its own side.
- **Relying on the reviewer's wait alone ([ADR 0340](0340-a-review-waits-for-a-tasks-branch-for-ten-minutes-after-it-entered-review.md)).**
  Without the early push, a review would start only after the session exits, minutes later.
  A session that stays up after its move would keep the work off the remote until its time limit.
- **Pushing synchronously inside `Session.step` under the Dispatcher's lock.**
  The first implementation did this.
  A remote that stalls for the Git network timeout (120 seconds) then stopped every other watched session's claim and time-limit checks, and made `Dispatcher.stop` wait on that lock for the same time.
  The early push belongs off the watcher.
  Joining its thread when the session exits, as the second implementation did, put the same wait back on the lock for a session that exits while its push stalls, so the watcher waits for the thread on later steps instead.

## Consequences

- A run whose early push is still stalled when the dashboard server stops stays unrecorded; the next start's recovery records it and pushes again, as for any run nobody watched.
- The branch normally reaches the remote within about ten seconds of the move, plus the push's own time, while the session is still writing.
- While that push is in flight, the Dispatcher keeps stepping every other running session, and shutdown can take its lock.
- A work run that reaches Review makes one more `git push`.
  When nothing has changed since the early push, the push at the run's end finds the remote up to date.
- If a session rewrites a commit it has already pushed (an amend after its move), the push at the run's end is refused, because it never forces.
  The person is told once, as for any failed push.
  `imprint-dispatch` has sessions verify and checkpoint before the move, and end their run once the Task is in Review.

## Invalidation conditions

- If sessions often rewrite commits after moving their Task to Review, so that pushes at the run's end are refused, then the early push waits for the session to exit again, and [ADR 0340](0340-a-review-waits-for-a-tasks-branch-for-ten-minutes-after-it-entered-review.md)'s wait carries the gap alone.
- If sessions gain a reliable way to push from their sandboxes, then the push moves to the session's own move, as [ADR 0329](0329-a-dispatched-runs-commits-reach-the-remote-however-the-run-ends.md) also foresees.

## Validation

On Linux, `tests/test_dispatch_remote.py` (`EarlyPushTests`):
- a session that moves its Task to Review and stays up has its branch on the remote, at its Handoff commit, while it still runs;
- a refused early push leaves no comment and is tried once, and the push at the run's end is tried again and comments once;
- a review run is not pushed early;
- a stalled early push leaves another session's `step` free within a second, and leaves the Dispatcher's watch lock free for shutdown.

With the call to the early push removed, the first two fail; with the early push made loud, the second fails; with the early push made synchronous again under `step`, the stalled-push tests fail.
Not yet run: Windows and macOS, and two physical devices with a hosted remote.
