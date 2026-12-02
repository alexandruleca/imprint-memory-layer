---
title: ADR 0329 — A Dispatched run's commits reach the remote however the run ends
description: When a Dispatched Work or Review run ends without reaching Review, by asking a Question, releasing, being stopped, timing out or failing, Imprint pushes its Task branch if the remote lacks the branch's last commit.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) — its push when a run ends with its Task in Review now also happens when a run ends any other way with commits the remote lacks
- Related: [ADR 0316](0316-unasked-takeovers-leave-a-quiet-local-holders-unpushed-work-to-the-person.md) (unpushed work waits for the person), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) (`repoint_handoff` points a Handoff at a pushed tip; it does not push), [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (a run that loses its claim keeps its commits here)

## Context

Dispatched sessions never push ([ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md)); Imprint pushes a run's Task branch when the run reaches Review ([ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)).
A run that ends any other way left its commits only in the device's worktree: reviewers, workers and Land on other devices fetch from the remote and could not see them, and the Handoff named a commit no remote had.
On 2026-12-02 a session on T-z4zy5 committed a fix in `~/.imprint/worktrees/imprint-memory-layer/T-z4zy5` and then asked the person a Question; the commit stayed there until an interactive session found and pushed it.

## Decision

When a Dispatched Work or Review run ends without reaching Review (it asked a Question, released the Task, linked a Blocker, was stopped, reached its time limit or failed), and when a review returns or passes, Imprint pushes the run's Task branch to the remote its base tracks if that remote lacks the branch's last commit.
The push is ADR 0238's: as Imprint, never forced, to the branch's own name, and a failure is said once on the Task.
Nothing is pushed for a branch with no commits beyond its base, for the base itself, for a read-only run (Refine, Mend, a hand-back review), for a landing session, which publishes through Land, or for a run that lost its claim to another device, which works under the same branch name.
When a push happens, the end-of-run note says so.

## Rejected alternatives

- **Letting the session push.** Sessions run in sandboxes that often cannot reach the remote, and [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) keeps publishing with Imprint.
- **Pushing after every checkpoint.** Checkpoints are the session's own calls and arrive mid-command; a push at the run's end covers every way it can stop with one network call.
- **Pushing for a run that lost its claim.** The device that won works on the same branch name, and a push from here could race its own.
- **Leaving it to the next device.** It cannot fetch what was never pushed; the commit would wait for the person ([ADR 0316](0316-unasked-takeovers-leave-a-quiet-local-holders-unpushed-work-to-the-person.md)).

## Consequences

- A Question, a stop or a failure no longer hides a run's work from other devices; the next holder continues from the pushed branch.
- Each such run end costs one `git ls-remote` and at most one push.
- A remote that cannot be asked at the run's end pushes nothing then; the push at Review still follows.

## Invalidation conditions

- If pushing at a run's end publishes work the person did not want shared (a secret committed by mistake), then the push waits for Review again and the end-of-run note names the local commit instead.
- If sessions gain a reliable way to push from their sandboxes, then this push can move to them.

## Validation

`tests/test_dispatch_remote.py` checks that a run that commits and then asks a Question, and a run that commits and then fails, leave the Task branch on the remote at their last commit, that the note says so, and that a run with no commits pushes nothing; with the change reverted, the first two fail.
