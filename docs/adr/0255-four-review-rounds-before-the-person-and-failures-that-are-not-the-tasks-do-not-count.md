---
title: ADR 0255 — Four review rounds before the person, and failures that are not the Task's do not count
description: A Task goes to the person after four returned reviews instead of two, or earlier when a review finds an earlier finding still unfixed, and runs that failed for reasons outside the Task (no sign-in, a client that does not start, a crash before the Board was touched) neither count toward its limit nor keep the client available.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (a Task returned by two reviews goes to the person, which this would amend), [ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md) (rounds and failures are counted across paired devices, which this would amend), [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md) (a failed start ends the pass)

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

Not implemented yet.
