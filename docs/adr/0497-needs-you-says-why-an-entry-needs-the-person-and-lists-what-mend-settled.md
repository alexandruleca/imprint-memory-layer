---
title: ADR 0497 — Needs you says why an entry needs the person, and lists what Mend settled
description: With "Decides for you" on, each Needs-you entry says why it needs the person or that Mend looks at it first, which does not count as waiting yet; every decision of Mend's is listed from the Board's events with its reason, and the person can change it, also after the Task moved on.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — what Mend looks at first is marked and does not count on the orb or the tray; a Question Mend settled leaves the list
  - [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) — an Assumption of Mend's is corrected from the list of its decisions, not from Needs you
  - [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md) — the daily digest lists the decisions apart from the other entries
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — the person changes a decision in one step, and Mend then makes it on that Task no more
- Related: [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md), [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md), [ADR 0494](0494-what-waits-for-the-person-wakes-mend-in-batches.md), [ADR 0496](0496-mend-sends-a-task-that-needs-work-to-a-work-session.md), [the Board](../tasks.md#deciding-for-you)

## Context

With "Decides for you" on, what waits for the person goes to Mend first ([ADR 0494](0494-what-waits-for-the-person-wakes-mend-in-batches.md)), which settles it or leaves it with one sentence on what it needs.
Needs you showed neither: an entry Mend had examined and left looked like one it had not seen, and the orb and the tray counted both.
What Mend settled was readable on each Task and in the Mend log of the device that ran the mending, and changing it meant finding out by hand what had been replaced.
The person asked on 2026-12-16 that only what might need them waits for them.

## Decision

**Where Mend stands with an entry.**
Each row about a Task says one of three things while a device of the workspace has "Decides for you" on:

| Mark | When | The line it shows |
| --- | --- | --- |
| `left` | A mending looked and left it | Mend's own sentence |
| `yours` | The boundary of ADR 0491 refuses it whatever a mending says | Which rule keeps it, such as "Only you answer a question about spending." |
| `looking` | A mending will still look at it | None |

`left` stays also with the switch off, since the sentence still holds.
An entry is `looking` for at most a day from when its reason began; after that it waits for the person like any other.
Where no device decides, or the only one that does leaves the Task to another device, nothing is `looking`.

**The count.**
The orb, the tray and the tab count what waits for the person, without what is `looking`.
Home says how many more Mend looks at first.

**The list of decisions.**
Needs you lists every decision Mend made in the workspace, newest first, with its reason and what it changed.
It reads the `mend_decided` events on the Board, which keep both, so it is the same on every paired device.
A Question Mend settled is listed there and no longer among what waits; one that was assumed because its wait was over stays, as before.

**Changing one.**
Only the person changes a decision, and Istaryo offers the ways that still hold:

- **Another answer** to a Question, which reopens begun work or files a follow-up as for any Assumption.
- **Undo** puts back what Mend replaced: the text, the Blockers, the Blocked mark, or the comments. It is refused once someone changed the same thing again.
- **Give me the task** assigns it to the person and ends a session at work on it. What Mend sent to work from Review goes back to Review when nobody has begun.
- **What you want instead**, on a Task that is Done, files a Ready Task with it.

The change is an event on the Task.
Mend never makes that kind of decision on that Task again.

**The page.**
The Needs-you tab has three lists behind one switch: **For you**, **Mend looks first** and **Settled by Mend**.
While Mend has no part in the list, the tab is the one list it was.
The daily digest names up to twenty decisions and opens the third list.

## Rejected alternatives

- **Hiding what Mend looks at first.** The person could not answer such an entry at once, and would not know why something they expect is missing.
- **Listing decisions from the Mend log.** The log is the device's own and is pruned, so a decision made on one device could not be changed from another.
- **Reopening each decision as a Question to the person.** It asks for two steps where one does, and a Question needs options, which a corrected text or a Blocker does not have.
- **Taking back the read marks of settled comments.** Read marks only ever spread between paired devices, so the comments would return on one device alone. They come back as one new comment that quotes them.
- **Undoing over later changes.** It would discard what another agent or the person wrote since.
- **Letting Mend decide the same again after a change.** The person would undo it a second time; the limit of two decisions in ADR 0491 comes too late for that.

## Consequences

- With the switch on and the device asleep, an entry can wait up to a day before the orb counts it. It is on the page all that time.
- Undoing a correction or a Blocker does not stop work that has begun on it: the comment on the Task tells its holder.
- A decision made before this record shows its reason, without the line on what it changed.
- A paired device on an earlier release counts every entry and shows no list of decisions.

## Invalidation conditions

- If the person changes more than one in five decisions over a month, then narrow what Mend may decide rather than improve this list.
- If entries often pass a day without a mending, then the device's mending limits are too low for the Board, or the day is too long.

## Validation

- `tests/test_mend_settled.py` covers every way of changing each decision, also on a Task that moved on, is Done or is held by a session, each refusal, paging, and that Mend leaves a changed decision alone. `tests/test_dispatch_waiting.py` and `tests/test_tasks_api.py` cover the marks, the count and the digest.
- `imprint/ui/tests/mend-settled.spec.ts` covers the page at 1440×900 and 390 px wide, in light and dark.
- On a Board of 600 Tasks the marks add about 24 ms to a read of 350 ms, and a page of decisions takes 37 ms.
- Not tried with a real mending; T-xyxbq tries it on a copy of the real Board.
