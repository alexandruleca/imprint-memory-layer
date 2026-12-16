---
title: ADR 0493 — What waits for the person wakes Mend in batches
description: With "Decides for you" on, Needs-you rows that have waited a while start one mending for up to ten rows of a project, each reserved on its Task; it settles them or leaves them with the person and says why.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — what waits for the person starts mendings too, after the due symptoms
  - [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) — one mending may hold reservations on several Tasks, whose results stand for good
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — what waits starts a mending, which decides only on the Tasks it was given and may leave one with the person
- Related: [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md), [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md), [the Board](../tasks.md#deciding-for-you)

## Context

Since [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) a mending may settle what waits for the person but does not need them.
Nothing started one for that: Mend woke on symptoms of the flow or when the person asked, so a Question with an obvious answer still waited for the person.
The person asked on 2026-12-16 that only what might need them waits for them.

A Needs-you list can hold dozens of entries, while a device starts six mendings a day by default, and each is an agent session that costs usage.
Reading the list takes a few hundred milliseconds on a large Board, and the Dispatcher passes over the Board every few seconds.

## Decision

**What is offered.**
With Mend and "Decides for you" on, each Needs-you row of kind question, assigned, review, fed, stale, blocker, merge, landing or comment is offered to a mending once it has waited `dispatch.mend.waiting_minutes` (30 by default, 0 never).
A row is identified by its id, which changes when its reason starts again, so each version is offered once.
A mending that failed is tried once more, and one that was stopped does not count.

Left out are rows no decision could end: a Feature's, those of a Task a live session holds or the person took, those of a Task waiting on a `security`, `data-loss` or `spending` Question, an answered Question still shown, a decision Mend made twice on that Task, a Task left to another device, and rows the person dismissed.
Permission prompts and workspace approvals are never offered.
A Task with a due symptom gets that symptom's mending first.

**Batches.**
One mending takes up to ten rows of one project.
The rows of the Tasks that hold up most open Tasks, directly or through others, come first, then by priority.
A Task's rows stay together.
Due symptoms go before waiting rows.

**One device for each Task.**
Each row is reserved on its Task, as [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) reserves a symptom, and the reservations reach the paired devices before the session starts.
A Task with a row a paired device reserved first is given back whole, and a Task with any mending under way is not offered.

**How a Task ends.**
The session settles each Task with a decision or a checked repair, or leaves it with `mend_decide(decision="leave_with_person")` and one sentence on what it needs from the person.
Leaving changes nothing on the Task. The sentence is kept with the reservation's result on the Board, so every paired device has it.
Istaryo refuses decisions on any Task the mending was not given or has already left.

**Reading in the background.**
A background thread reads the rows at most every five minutes, and a pass answers from what it last found.
Each row is checked again, on its own Task, just before a session starts.

## Rejected alternatives

- **A session for each row.** Six rows would use a whole day's mendings, and most rows need a minute of reading.
- **One batch over several projects.** A mending reads one project's copy; the rows of another would be judged without their code.
- **Rows as one more kind of symptom.** Symptoms are signs that the flow stopped, shown in Needs you themselves: every row would have been listed twice.
- **Reading the rows in the pass.** On a Board of 600 Tasks with 120 rows waiting a read took 0.7 s, against 0.26 s for everything else Mend checks in a pass.
- **Remembering in the device's own store what was looked at.** Two paired devices would each have looked at every row.
- **A comment on each Task left with the person.** A comment to the person is itself a row in Needs you, so the list would have grown.
- **Offering a row again after a week**, as for a symptom. The reason is the same, so the answer would be too, and the person has read it.

## Consequences

- What waits up to 30 minutes is the person's to answer first. A row can wait longer: a pass starts one mending at a time, within the device's daily limits.
- A row a mending neither settled nor left counts as looked at and stays with the person.
- A device whose sync does not answer holds these mendings back, as it does every claimed start.
- A Blocker cycle is not among the kinds offered, although `correct_blockers` could end one.
- A paired device on an earlier release ignores the reservations and starts no such mending.

## Invalidation conditions

- If more than half of the rows offered over a month are left with the person, then narrow the kinds offered or lengthen the wait.
- If a batch regularly ends at its time limit with rows untouched, then make the batch smaller.
- If reading the rows comes to take less than a tenth of a pass, then read them in the pass and drop the background look.

## Validation

- `tests/test_dispatch_waiting.py` offers every kind once for each version, with the wait, the switch, the batch, the order, what is left out, two devices that reserve at once, a Task split between them, leaving a Task, and whole mendings with a stand-in client.
- Measured on Linux (WSL 2) on a Board of 600 Tasks, 3600 comments and 120 waiting rows, medians: Mend's part of a pass took 259 ms with the switch off and 271 ms with it on; a Needs-you read took 346 ms and 338 ms, and 441 ms while a look ran beside it; a look took 713 ms, and the check just before a start 824 ms.
- The dashboard's browser tests cover "Left with you" in the Mend log.
- Not verified: a real mending of a real Board's rows. Task T-xyxbq tries it on a copy of one.
