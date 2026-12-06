---
title: ADR 0340 — A review waits for a Task's branch for ten minutes after it entered Review
description: When a device's review check finds that a Task's last commit is missing even after fetching, it passes the Task over quietly for ten minutes after the Task entered Review, and only then comments that the work is not there; a base with no upstream comments at once.
---

- Status: Accepted
- Date: 2026-12-04
- Amends: [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) — the missing-work comment of a review check waits ten minutes after the Task entered Review
- Related: [ADR 0339](0339-imprint-pushes-a-work-runs-branch-as-soon-as-its-session-moves-the-task-to-review.md) (the worker pushes as soon as it sees the move), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (takeovers only where the work exists), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) (passed-over reasons and Mend's symptoms)

## Context

Before reviewing a Task, a device fetches the Task's branch and checks for its Handoff commit ([`guards.py`](../../imprint/dispatch/guards.py), `takeover`; [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)).
When the commit is not there, it comments once on the Task and leaves it.

A Task's move to Review reaches the paired devices before the work does.
The move syncs within seconds, while the device that did the work pushes afterwards.
Before [ADR 0339](0339-imprint-pushes-a-work-runs-branch-as-soon-as-its-session-moves-the-task-to-review.md), that push came only when the session exited.
Even with ADR 0339, there are a few seconds between the move and the push.
An interactive session that pushes just after its move leaves the same gap.

On T-38n0g, one device's check fell into that gap and commented at 07:50.
Another device reviewed the same commit at 07:52.

## Decision

A review check whose Handoff commit is still missing after its fetch passes the Task over without commenting while the Task entered Review less than ten minutes ago (`PUSH_WAIT`, by the Task's `status_at`).
It fetches again on a later pass, at most once a minute ([ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)), and starts the review once the commit is there.
After ten minutes, the comment is posted once, as before.

The wait applies only to reviews.
A Stale takeover keeps commenting at once: its work was due long ago.
A reviewing device whose base tracks no remote comments at once too, since no push could ever reach it.

The passed-over reason stays "`<commit>` is not in this device's copy of the repository" ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)).
It is true during the wait, and Mend's pass-over clock keeps running from the first pass.

## Rejected alternatives

- **Commenting at once, as before.** That is the false alarm the person reported on T-38n0g.
- **Never commenting for a review.**
  A branch that never arrives, such as a refused push or a device without push access, would then go unseen.
  ADR 0238's comment is how the person learns of it.
- **Waiting until the worker's run has ended, by a Board signal.**
  No such signal exists.
  A work run that reaches Review leaves no end-of-run note (T-38n0g's history has none), and an interactive session has no run.
  Adding one would be a larger change to every device's end of run.
- **A separate passed-over reason for the wait.**
  When the wait ended, the reason would change, which restarts Mend's pass-over clock (`dispatch.mend.pass_over_minutes`).
  The existing reason is true throughout.

## Consequences

- A Task whose work arrives within ten minutes of its move to Review is reviewed with no comment.
- A branch that never arrives is commented on ten minutes later than before.
- The wait is measured against the time recorded on the device that moved the Task.
  If that device's clock is ahead of the reviewer's, the reviewer waits longer.
  If it is behind by more than ten minutes, the reviewer comments at once, as before.

## Invalidation conditions

- If Imprint's end-of-run note starts to record the commit a run pushed, then the wait keys on that note instead of on time.
- If reviews are still commented on after ten minutes for work that arrived later, then the wait is too short for real pushes and syncs, and `PUSH_WAIT` is raised.

## Validation

On Linux, `tests/test_dispatch_remote.py` (`PushWaitTests`, `PushMayFollowTests`), on two clones of one bare remote, with the worker's push held back:
- a Task that entered Review just now is passed over with no comment, and is reviewable once the push arrives and the next pass fetches;
- once the wait is over, the missing work is said once;
- a reviewing base with no upstream says so at once;
- the Dispatcher's own review check waits, while a Stale takeover comments at once.

Removing the wait fails two of these tests.
Waiting even without an upstream fails one, and so does a Dispatcher whose review check does not ask to wait.
Not yet run: Windows and macOS, and two physical devices with a hosted remote.
