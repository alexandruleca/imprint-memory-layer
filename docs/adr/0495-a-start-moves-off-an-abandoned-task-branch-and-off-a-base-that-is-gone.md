---
title: ADR 0495 — A start moves off an abandoned Task branch and off a base that is gone
description: Before a session starts, Istaryo moves a worktree left on another of the Task's branches to the one the Handoff names when nothing on it exists only here, and replaces a recorded Task-branch base that is neither here nor on the remote by the project's main branch.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) — which of a Task's branches a worktree made earlier continues
  - [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) — a Task begun on another Task's branch that is gone goes on from the project's main branch
- Related: [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md), [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md), [ADR 0279](0279-repeated-failed-starts-park-the-task.md), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md), [worktrees](../dispatcher/worktrees.md#a-start-that-finds-an-old-branch)

## Context

Two Tasks of one project waited for the person on 2026-12-16 although both had a good Handoff.

- **T-35t0p** had been taken further on another device, on a second Task branch. This device's worktree still stood on the first. The workspace file Istaryo writes into a project ([ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md)) was untracked there, so the worktree counted as edited and the Handoff's commit was never taken in. Two sessions worked on the old branch and ended without Review. Removing the worktree would not have helped: the next start continued the first local branch with the Task's prefix, the same one.
- **T-mefdy** had begun on another Task's branch, recorded as its base before [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md). That branch was squash-merged and deleted. Each start claimed the Task and then failed with `fatal: Needed a single revision`. Two failed starts give a Task to the person ([ADR 0279](0279-repeated-failed-starts-park-the-task.md)).

## Decision

The start of a work or review session checks both and puts them right itself.

**The branch.**
When the Task's worktree is on another of the Task's branches than its Handoff names, Istaryo switches it in place to the Handoff's branch, making that branch at the Handoff's commit when it is not here.
It does so only when the worktree has no edits, every commit of its branch is on a remote-tracking branch or in the Handoff's work, and `git switch` agrees.
Without a worktree, the Handoff's branch comes before an abandoned one by the same test.
Istaryo's own workspace file is not an edit, unless a commit to be taken in tracks it.
The old branch stays.

**The base.**
Before anything is claimed, Istaryo looks for a recorded base that is not here.
A branch only the remote has is fetched.
A Task branch the remote says it does not have gives way to the project's main branch.
Once the claim stands, the Board records that base in the form every release reads ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)), marked `base_gone`, and the session is told in a comment.
The mark means later starts ask nothing about which commit the work holds, as they do after the person's own `repoint-base`.
A missing base of any other kind, and a remote that does not answer, pass the Task over with the reason and claim nothing.

## Rejected alternatives

- **Two more repairs a mending asks for**, as T-26g3w first planned. Git answers both questions, so an agent session would have been spent on each, after the Task had already failed twice.
- **Removing the worktree and making it again.** It deletes what the repository ignores, such as installed packages, and on Windows a file another program holds open leaves half a worktree.
- **Merging the Handoff into the old branch**, as for a worktree that is only behind. The session would have carried the abandoned attempt into the result.
- **Moving a worktree with edits or commits of its own after saving them elsewhere.** Nobody would look for them there.
- **Replacing any missing base.** A branch the person chose may have been renamed, and work would land somewhere they did not choose.
- **Re-pointing a base whose local branch is here but gone from the remote.** The start can resolve it, and a branch never pushed looks the same.

## Consequences

- A branch counts as on the remote as of this device's last fetch. A commit the remote has dropped since stays on the old local branch.
- Work that began on a squash-merged branch can conflict with the main branch; the session resolves that merge as any base merge.
- A device on an earlier release reads the new base, but holds later work to the Handoff of that moment.

## Invalidation conditions

- If sessions keep reaching the person because their worktree holds leftovers of a stopped session, then decide what may be set aside, and where.
- If a Task branch is ever deleted from the remote before its work lands as a matter of routine, then absence no longer means it landed or was given up.

## Validation

- `tests/test_dispatch_start_repairs.py` rebuilds both cases with a remote and a second clone. Before the change the first session started on the abandoned branch, and the second start failed with the same message as on the Board.
- It also covers each refusal: edited and untracked files, a commit the remote lacks, a branch checked out elsewhere, a tracked workspace file, a remote that does not answer, and a base branch of the person's own.
