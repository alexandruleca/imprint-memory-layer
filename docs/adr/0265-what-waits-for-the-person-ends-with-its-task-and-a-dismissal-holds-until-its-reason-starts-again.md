---
title: ADR 0265 — What waits for the person ends with its Task, and a dismissal holds until its reason starts again
description: Needs you, the Board's comment chip, the toasts and the Task drawer count every unread comment to the person but none on a Done or Cancelled Task, a dismissed row comes back only when its own reason starts again, and dismissals reach paired devices.
---

- Status: Amended
- Date: 2026-11-30
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — what waits (nothing of an ended Task; every unread comment, not the newest twenty) and when a dismissed row returns (when its reason starts again, not when its Task changes); dismissals reach paired devices
- Amended by:
  - [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) — what waits: a Done Task waiting for the person to merge it is a reason of its own, as its invalidation condition foresaw
  - [ADR 0369](0369-assignment-time-lives-on-the-task-projection.md) — assigned-row version from projected `user_assigned_at`
- Related: [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) (one entry per Task, the Needs-you tab), [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) (comments and the agents' inbox, which keeps its twenty), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (the Board merges between devices; the user's read marks add up), [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (Ready for pickup)

## Context

On 2026-11-30 the owner reported that comments for him could not be cleared in any way, that Done Tasks still showed under comments for him and on Needs you, and that sync seemed to keep restoring them. The live Windows Board (copied read-only to a scratch folder) showed why:

- `user_inbox` returned only the 20 newest unread comments, the agents' inbox limit (`INBOX` in [`comments.py`](../../imprint/tasks/comments.py)). The person had 62 unread, so each batch of 20 he read or dismissed was replaced by 20 older ones. The toasts' memory of what they had told keeps only comments still in that window, so a comment pushed out and brought back was toasted again.
- 33 of the 62 were on Done Tasks. Review passes, "cannot deploy" notes and failed-review summaries are addressed to the person and stay unread after the Task ends.
- A non-comment row's dismissal was keyed by its Task's `updated_at` ([`needs_you.py`](../../imprint/needs_you.py)). Any event moves that time: an agent's comment, a claim, a checkpoint, or an event arriving by sync. So "Assigned to you." came back after every such change, though ADR 0241 says a dismissed row returns when its *reason* changes.
- The sync importer took only 32-hex comment ids as read marks ([`merge.py`](../../imprint/tasks/merge.py)), so `read:dismissed:` marks were refused on the paired device, though ADR 0241 says they reach it. The live store held 77 read marks and no dismissal at all.

## Decision

**Nothing of an ended Task waits.** A comment to the person on a Done or Cancelled Task is not unread for any list: Needs you, the Board's "comments for you" chip (built from Needs you), the toasts and the Task drawer's read-on-open (both from `/api/tasks/inbox`). The other kinds already counted only open Tasks. If the Task is reopened, its unread comments wait again. An agent waiting for an answer is the agent's, not its Task's, and stays.

**Every unread comment counts.** The person's list has no window: reading or dismissing comments never brings older ones in. The agents' inbox keeps its newest twenty, since it is told on each reply. When more than three new comments arrive at once, the toasts tell them in one summary that leads to the Needs-you tab, instead of one toast each.

**A dismissal holds until its reason starts again.** A row's dismissal is keyed by the version of its own reason:

| Row | Its version |
| --- | --- |
| Assigned to you | when the person was last assigned the Task |
| To review (no device reviews) | when the Task entered Review |
| Your move (dispatched work fed it) | when the Task last changed status |
| Stale, work elsewhere | when the Stale claim was taken |

A comment, a tag, a claim or a synced event no longer brings a dismissed row back. Being assigned again, or reaching Review again, does.

**Dismissals reach paired devices.** The importer takes `dismissed:<kind>:<row>` read marks as well as comment ids, checked against one pattern. The user's read marks are only ever added, so a sync in either direction can make nothing the person read or dismissed wait again.

## Rejected alternatives

- **Raise the comment window from 20 to a larger number.** Any window refills from older comments as the person clears it, which is the reported fault. The list must hold every unread comment. Dismissing all of them is already one call ([ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md)), so the window bought nothing.
- **A "read everything before now" watermark per person.** It would clear old comments in one step and hide comments that arrive late by sync with an old time. Without the window and without ended Tasks, the live list fell from 62 comments to 29, and "Dismiss all" clears those. A watermark would also hide a late comment that still matters, with no way back.
- **Keep comments of Done Tasks, folded or marked.** The owner asked for them to be gone "in any way". A Done Task's note can still be read in its history.

## Consequences

- The list, the chip and the toasts agree. A comment read or dismissed on one device stays read on every device, and so does a dismissal.
- Dismissals made before this change were keyed by `updated_at`, so they no longer match: those rows show once more and need one more dismissal. The live store held none.
- A first load after the update can find many unread comments the window hid. The burst toast tells them once.
- An older paired device still refuses `dismissed:` marks (it skips them, as before). It shows dismissed rows until it updates.
- The assigned row's version comes from the Task's history, which the list already reads for each open Task.

## Invalidation conditions

- If the person's unread comments routinely run to many hundreds, so that the list or its single "Dismiss all" call becomes slow, then page or cap the list server-side, with a count of what is beyond it rather than a refilling window.
- If an ended Task's comment turns out to need the person (for example a deploy failure noted after the Task was marked Done), then move that note to a reason of its own that ends when it is dealt with, rather than counting comments of ended Tasks again.
- If a row kind is added whose reason has no stable start time, then give it an explicit version before it can be dismissed.

## Validation

- `tests/test_needs_you.py`:
  - a dismissed assignment stays dismissed through a comment and a tag, and returns when the person is assigned again;
  - a dismissed review returns only when the Task reaches Review again;
  - nothing of a Done or Cancelled Task waits, and a reopened Task's comments wait again;
  - 25 unread comments show as 25 rows, and dismissing 20 brings back none.
- `tests/test_tasks_sync.py`: a dismissal and a comment read on two devices hold through syncs in both directions, and malformed marks are skipped.
- Dashboard: the Playwright specs `needs-you.spec.ts`, `needs-you-prompts.spec.ts`, `home-simple.spec.ts` and `board.spec.ts` pass against a production build (Chromium on WSL).
- The live Board was only read, not changed. The burst toast was not tested in a browser. Neither the desktop app nor macOS was exercised.
