---
title: ADR 0255 — Four review rounds before the person, and failures that are not the Task's do not count
description: A Task goes to the person after four returned reviews instead of two, or earlier when a review finds an earlier finding still unfixed, and runs that failed for reasons outside the Task (no sign-in, a client that does not start, a crash before the Board was touched) neither count toward its limit nor keep the client available.
---

- Status: Amended
- Date: 2026-11-29
- Amends:
  - [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) — its "Second failed review": `dispatch.review_rounds` (4) returned reviews hand a Task to the person, sooner for an unfixed earlier finding
  - [ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md) — what counts: a failure outside the Task is tagged `counted: false` and not counted
- Amended by:
  - [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) — what counts toward handing a Task to the person: only runs that ended after the person last took themselves off it
  - [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) — what the review-round limit's hand-off means: with the Shepherd on, it is judged before it waits for the person
- Related: [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md) (a failed start ends the pass)

## Context

`imprint/dispatch/guards.py` hands a Task to the person after `REVIEW_ROUNDS = 2` returned reviews, or after `TASK_FAILURES = 2` failed sessions. On Northrend on 2026-11-29:

- 12 reviews returned their Task and 3 passed.
- T-xrrmd, T-942kz, T-2jctz and T-e5zyz were each handed to the person after two rounds, although every round found different, real defects (two races in T-xrrmd, three transcript matching bugs in T-942kz, bulk-dismiss limits in T-2jctz, a P1 and then only ADR numbering in T-e5zyz). The rounds were converging.
- T-ja5sb's run ended with "Not logged in · Please run /login" after 0.8 s and counted as one of its two failures.

## Decision

**Rounds.** A Task goes to the person after `dispatch.review_rounds` returned reviews, default 4, counted across paired devices as ADR 0234 counts them.

**Earlier, for a repeated finding.** A reviewer that finds an earlier round's finding still unfixed hands the Task to the person with that finding, instead of returning it for another round. This is the reviewer's judgement, by instruction in the built-in `imprint-dispatch` skill; Imprint does not compare the findings' text.

**What counts as a failure.** A session counts toward the Task's failure limit only when it ran and ended, by itself, without moving the Task to Review. These do not count:

- the client was not signed in;
- the client did not start (ADR 0228 already ends the pass);
- the client ended with an error before the session touched the Board (a claim takeover, a Checkpoint or a Comment).

**A client that is not signed in.** Its run's log ending in the client's sign-in error also marks that client unavailable on that device, with the reason. The strip shows it, and the client becomes available again when the next check finds it signed in.

## Rejected alternatives

- **Keeping two rounds.** The four Tasks above went to the person while their reviews were still finding new defects.
- **No limit.** A finding the worker cannot fix would loop until the daily limit, every day.
- **Matching findings by text.** Reviewers word the same finding differently each round, and different findings can share words.

## Consequences

- A Task can take up to four review rounds, and their cost, before the person sees it.
- A run that fails for a reason outside the Task no longer moves the Task toward the person.

## Invalidation conditions

- If, over a month of runs, Tasks returned three times rarely pass their fourth review, lower the default.
- If reviewers hand Tasks over for findings that were in fact fixed, require the reviewer to cite the unchanged lines.

## Validation

- `tests/test_dispatch_guards.py` `OutsideTheTaskTests`:
  - four returned reviews, two of them from another paired device, hand the Task over, and three do not;
  - two runs that print Claude Code's "Not logged in · Please run /login" (T-ja5sb's ending) and exit 1 count no failure, their note is tagged `counted: false` and names `claude auth login`, and the client's next check finds it signed out and unavailable, then available again once it is signed in;
  - two runs that exit with an error before taking the claim over count no failure, while notes from an earlier release without the flag still count.
- The existing tests that a session which took the claim and gave up still counts (`TaskFailingTwiceTests`) and that another device's rounds count (`PairedDevicesCountTests`, at `dispatch.review_rounds` 2) pass.
- The sign-in status commands were checked by hand in Ubuntu-26.04 on 2026-11-29: `claude auth status` prints `"loggedIn": true`, `codex login status` prints "Logged in using ChatGPT", and `cursor-agent status` prints "✓ Logged in as …", each exiting 0.
- **Not run:** a real client signed out on a device, and the reviewer's handing over of a repeated finding, which rests on the skill's instruction.
