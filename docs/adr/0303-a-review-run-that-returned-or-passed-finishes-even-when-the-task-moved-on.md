---
title: ADR 0303 — A review run that returned or passed finishes even when the Task moved on
description: A Dispatched review whose session moved the Task to Ready or Done during the run is recorded as returned or passed and writes the matching end-of-run note, even when another session has claimed or moved the Task before the run is recorded, so a fast claim after a return cannot turn a decided review into a failure or skip the round count.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) — its Pass and Fail: success is the review session's own move to Done or Ready during the run, not only the Task still being Done or Ready when the run is recorded
  - [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) — its "another session's claim: lost" when that claim follows this review run's own move to Ready or Done: the run is still finished as returned or passed, and the other claim is left alone; the same when the periodic check stops the session because the claim ended (ENDED) after that move, and when the session hits its time limit after that move before the next claim check
  - [ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md) — its "A returned review" note: written when the session moved the Task to Ready during the run, even if status has changed by record time; the person hand-off after enough rounds is skipped when Ready, no live holder, and this return still being the operative Ready placement do not all hold in the same write as the assignment
- Related: [ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md) (the same history pattern for work runs), [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) (what counts toward the Task's limits)

## Context

On Northrend on 2026-12-01, a Codex review of T-9chy8 (run `4a91f4b0874f`) moved the Task to Ready with findings at 12:40. At 12:41, before the run's end was recorded, the interactive session grimforge-z5222 claimed it again. [`dispatched.finish`](../../imprint/dispatch/dispatched.py) treated only "the Task is Done or Ready now" as a decided review:

- it recorded the run as `failed`, "ended (exit code 0) without deciding the review", which counted toward `dispatch.failure_limit` and the per-Task hand-off ([ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md));
- it never wrote the "sent this Task back to Ready" note, so the review-round count across paired devices ([ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md)) missed the round;
- that third failure assigned the Task to the person while grimforge-z5222 was still holding it.

The same hole exists if the person moves a passed Task off Done before the run is recorded. Work runs already read history for the session's own move to Review ([ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md)); review runs still used current status alone. After [ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md), a claim taken after a return can also hit the mid-run `lost` path before the review outcome is considered. A person Done after a return can also stop the still-alive reviewer through the periodic claim check's ENDED path, or through the session time limit when that fires before the next claim check (`stopped=False`), either of which used to skip the history decision and record `stopped` or `failed`. Checking Ready and no holder before the assignment, then assigning in a later write, still let a claim between those steps hand the Task to the person at the round limit. Checking only Ready and no holder inside the assignment write still handed the Task over when the person had moved it to Done and back to Ready before the late-recorded return: Ready and free again, but no longer at the reviewer's return.

## Decision

A Dispatched review run counts as decided when its own session moved the Task to Done (`passed`) or Ready (`returned`) during the run, whatever status the Task has when the run is recorded. `finish` reads the Task's history for that session's move (the same pattern as [ADR 0296](0296-a-work-run-that-reached-review-finishes-even-when-the-task-has-left-it.md) and [ADR 0284](0284-a-dispatched-session-that-links-a-missing-blocker-and-stops-is-not-a-failure.md)). The last such move by the run's sessions wins, so a person move off Done after a pass cannot turn the run into a return.

On that outcome Imprint writes the same notes as today (ready to merge, or sent back to Ready with the structured tag every device counts). It releases only a claim that is still this run's; a claim another session has taken is left alone. Such a run counts toward neither `dispatch.failure_limit` nor the per-Task failure count, and does not assign the Task to the person by itself.

Only the review run's own decision in history takes precedence over a finish-time stop or failure while the client is still alive: claim loss (`lost=`), a claim-ended stop (ENDED / RELEASED / FINISHED — the claim is no longer held), and a session time-limit failure (`reason` with `stopped=False`), without an explicit stop. A review without its own decision still records claim loss or timeout before falling back to the Task's current status. Hand-back runs use their separate verdict path and still check for claim loss. An explicit stop recorded on the run (`stop_reason`), and a shutdown or local interrupt that calls `Session.stop` while this run still holds the claim, still stop — even when the session already moved the Task to Ready or Done.

Releasing after a return uses `tasks.release(..., expected_session=…)` so a claim taken while the return note is written is left alone. `guards.after_review` still counts the returned round from that note, but assigns the person only when Ready, no live holder, and the event at the Task's current `status_at` still being a Ready move by this run during the run all hold inside the same write as the assignment (a same-status Ready move does not update `status_at`, so the hand-off matches that placement event, not the latest Ready move); the hand-off note is written only when that assignment occurs.

## Rejected alternatives

- **Leaving success as "status is Done or Ready when the run ends".** That is today's behaviour and the bug: a claim or person move within seconds of the decision turns a finished review into a failure and skips the round note.
- **Treating any Ready or Done status after the run started as a decision.** A person Ready without this session's return must not count as a returned review; a hang that never moved the Task must stay a failure.
- **Recording `lost` when another session claimed after a return, then counting the round separately.** A decided review is not a lost claim; the other holder must keep working without Imprint releasing their claim or burning failure budgets.
- **Checking Ready and no holder, then assigning in a later write.** A claim between those steps still hands the Task to the person at the round limit while another session holds it.
- **Checking only Ready and no holder inside the assignment write.** A Done-then-Ready cycle after the reviewer's return still looks Ready and free when the late return is recorded, and wrongly hands the Task to the person.
- **Matching `status_at` to this run's latest Ready move.** A same-status Ready→Ready move adds an event without updating `status_at`, so the latest Ready event is not the placement; the ordinary round-limit hand-off would be skipped after a repeated Ready move.
- **Clearing every finish-time `reason` when history shows a decision.** Dashboard shutdown and a local interrupt call `Session.stop` without `stop_reason`; clearing those would record `returned`/`passed` instead of `stopped` while the run still held the claim.

## Consequences

- A fast claim after a returned review no longer burns failure budgets, skips the round note, or assigns the Task to the person while another session holds it.
- A person move off Done after a pass no longer turns a passed review into a failure or a false return.
- A periodic claim check that sees another holder after this run's own pass or return no longer records `lost` instead of the decision.
- A periodic claim check that sees the claim ended (ENDED) after this run's own return or pass no longer records `stopped` instead of the decision.
- A session time limit that fires after this run's own return or pass, before the next claim check, no longer records `failed` instead of the decision.
- A claim taken during the return note's write is not released; the return still records and counts.
- Hitting `dispatch.review_rounds` on a late-recorded return does not hand the Task to the person when another session claims in the same moment as the hand-off write, when the Task has left Ready, or when Ready now comes from a later move than this return.
- A repeated Ready move by the same review run still leaves `status_at` on the first Ready placement, so the round-limit hand-off still fires when that placement was this run's.
- A dashboard shutdown or local interrupt after a return, while the run still holds the claim, still records `stopped` and does not write the returned note.
- `finish` reads history for ordinary reviews eligible to finish with a decision, including when the Task is already Done or Ready.
- An undecided review whose claim was taken by another session remains `lost` even if that session moved the Task to Done or Ready. It adds neither a review note nor a counted failure.
- An undecided review that hits its time limit remains `failed` with a counted failure and no review note.
- Review-round and failure guards keep using the same notes and tags; only when the round note is written, and when the person hand-off is skipped, change.

## Invalidation conditions

- If a review session's move to Ready or Done is attributed to another Board session after a token takeover in a way this history check misses, broaden how "this run's sessions" are recognised, and amend this record.
- If a review that both returned and later passed in one run needs a different last-move rule, record that rule and amend this record.

## Validation

T-86z9f, 2026-12-01, `tests/test_dispatch_reviews.py` `DecidedReviewThenMovedTests` (Linux):

- a fake reviewer that returns and hangs, then another session claims after the process ends, ends as `returned` with the "sent this Task back" note, `failures_in_a_row` stays 0, the other claim is held, and the person is not assigned;
- a fake reviewer that passes and hangs, then the person moves the Task to Ready, ends as `passed` with the ready-to-merge note and no failure count;
- a fake reviewer that passes and hangs, then the person moves to Ready and another agent claims while the process is still alive so the watcher's claim check sets `lost=`, still ends as `passed` with the ready-to-merge note and the other claim held;
- a fake reviewer that returns and hangs, then the person moves the Task to Done while the process is still alive so the watcher's claim check sees ENDED, still ends as `returned` with the matching note;
- a fake reviewer that returns and hangs, then the person moves the Task to Done and the session hits its time limit before the next claim check, still ends as `returned` with the matching note and no failure count;
- a return whose system note is interleaved with another agent's claim still ends as `returned` and leaves that claim held;
- a return at `dispatch.review_rounds` while another agent holds the Task still writes the structured return note and counts the round, but does not assign the person;
- a return at `dispatch.review_rounds` where another agent claims immediately before the assignment write still leaves that claim held and does not assign the person;
- a return at `dispatch.review_rounds` where the person moves Done then Ready before the run is recorded still writes the structured return note and counts the round, but does not assign the person;
- a return at `dispatch.review_rounds` that moves Ready a second time (same status) still assigns the person and writes the hand-off note;
- a dashboard-style `Session.stop` after a return while the claim is still held ends as `stopped` with no returned note;
- a reviewer that never moves the Task is still `failed` with a failure count of 1 when the Task stays in Review;
- a reviewer that never moves the Task and hits its time limit is still `failed` with a failure count of 1 and no review note;
- a reviewer that never moves the Task and whose Stale claim is taken by another session ends as `lost` after that session moves it to Ready or Done, with no review note or counted failure.

**Not run:** a real Dispatched client on another OS; a claim that arrives only by sync from another device (covered by the same history check and claim-left-alone path in `finish`).
