---
title: ADR 0316 — Unasked takeovers leave a quiet local holder's unpushed work to the person
description: Neither the Dispatcher nor tasks(action="next") takes over a Stale Task whose holder still runs on this device while its work is on no remote-tracking branch; the Task gets one comment to the person and a Needs-you row instead.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) — its "Stale" claims: a Stale claim of a holder still running here, on work that exists only here, is not released to agents taking work unasked
  - [ADR 0211](0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md) — which Stale Tasks an agent and the Dispatcher take unasked
- Related: [ADR 0317](0317-a-session-hears-that-its-stale-claim-was-taken-over.md) (the replaced holder is told), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (takeovers only where the work exists), [ADR 0285](0285-the-dispatcher-passes-over-occupied-task-branches.md) (occupied Task branches), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you), [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (Ready for pickup), [the Board](../tasks.md)

## Context

On 2026-11-30 an interactive Claude Code session (Board name mergesmith, VS Code, still running) claimed T-z9c79 at 16:00, and a worker subagent built it by 16:54.
Its last checkpoint, at 17:07, said the branch was local and not pushed "while dev's prerelease builds", with the next step "push the branch, merge into dev, move to Review".
The session then went idle, waiting for its person.
Its server kept renewing the lease, but nothing happened for `tasks.stale_minutes` (120), so the claim went Stale at about 19:07, and the Dispatcher took the Task over at 19:09 as abandoned work, although:

- the holder's process was alive on this device;
- the holder had said it was waiting on an outside event;
- the work existed only on this device: the branch was not pushed, and it was checked out in the holder's locked subagent worktree.

`guards.takeover` ([ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md)) refuses only when the Handoff's commit is not on this device; here commit 88e51f8 was, so nothing held the Dispatcher back.
[ADR 0285](0285-the-dispatcher-passes-over-occupied-task-branches.md) passes over a branch checked out in another worktree, which covers this incident's branch, but not a local unpushed branch checked out nowhere, nor `tasks(action="next")`, and it tells nobody.
mergesmith checkpointed T-z9c79 at 22:38, after losing its claim at 19:09.
That is the condition [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) gave for reopening its defaults: "If Tasks are taken over from holders that were still working (the previous holder checkpoints after losing its claim), raise the defaults".

## Decision

Agents that take work unasked, the Dispatcher's Work role and `tasks(action="next")`, pass over a Stale Task when both hold:

- its holder's lease was last renewed on this device by a process that is still alive (`processes.is_alive`, as the Stale check itself asks);
- its work is on no remote-tracking branch of the project's repository: the Handoff's last commit, or, when no commit is recorded, the tip of the Handoff's branch if that branch exists here.

git answers in the project's folder, inside its WSL distribution where the project lives there, from local refs only, without a fetch (`guards.quiet_work`).
No claim is made, no run starts and no failed run is recorded.
The Task gets one comment to the person for each Stale claim, saying who holds it, that its work (branch @ commit) exists only here, and that agents take it once that session pushes or releases it, or once the person marks it Ready for pickup.
Needs you shows it as a "stale" row next to the existing "Stale, and its last commit is on another device" row, until the claim is live again, the Task is picked up, released or ended, or the row is dismissed.

Everything else stays as it was:

- The claim still goes Stale after `tasks.stale_minutes`; the defaults do not change.
- An agent the person asks can still claim the Task with `task_edit(action="claim")`.
- Ready for pickup releases the Stale claim, and the Dispatcher then takes the Task as a Ready one.
- A Stale Task whose holder's process ended or whose lease lapsed, whose work is on a remote-tracking branch, that has neither a commit nor a local branch, or that is held on another device is taken over as before; on another device `guards.takeover`'s rule applies.
- When nobody took the Task over, the holder gets its claim back by working again: the Stale check reads the lease's activity, which its next Imprint call renews, and its own `task_edit(action="claim")` renews it at once ([ADR 0317](0317-a-session-hears-that-its-stale-claim-was-taken-over.md)).

A project whose branch tracks no remote has all of its work only on this device, so its quiet holders still running here always go to the person.

This is the answer to ADR 0210's invalidation condition: the takeover of 2026-11-30 came after 5 h 26 min of idle time, which no raised default would have covered, so the defaults stay and unasked takeovers hold back instead.

## Rejected alternatives

- **A live holder here waits longer.** Idle time alone would make a live local holder's claim Stalling, not Stale, until the lease lapsed, the process ended, or a longer `tasks.stale_minutes_live` passed. ADR 0210 rejected "An alive but idle session keeps its claims indefinitely": the owner chose that a session waiting 120 minutes for input releases its claim. A VS Code session can stay open for days, so a live process alone is no evidence of work.
- **A waiting checkpoint.** A checkpoint would say the holder waits on something outside the session, with an expected time, and extend the Stale clock once. The imprint-tasks skill already has the Waiting rule (push and checkpoint before waiting on anything outside the session, then release or keep checkpointing hourly). A session waiting for its person is idle and cannot checkpoint; mergesmith was idle from 17:07 to 22:33, so a one-time extension would still have lapsed. A new checkpoint field would also have to sync to peers on older releases.
- **Raise `tasks.stale_minutes`.** ADR 0210's own remedy. It would not have covered 5 h 26 min, and every abandoned Task would wait longer.

## Consequences

- A quiet session's local-only work is no longer copied into a second worktree by an unasked takeover; the person decides.
- A Task whose holder forgot to push waits for the person, even when that holder will never return to it; the comment and the Needs-you row say how to hand it on.
- Each unasked pass over a Stale Task held here costs a handoff read and up to two local git calls; Tasks held on other devices or by ended processes cost nothing more.
- A holder that pushes its branch makes the Task takeable again at the next pass, without anything from the person.

## Invalidation conditions

- If Tasks wait on Needs you for a quiet holder that never comes back more often than they are saved by it (dismissed or Ready-for-pickup rows on the owner's Boards outnumbering holders that revive their claim), take over after a longer, separate idle limit for this case instead of holding indefinitely.
- If a client lets Imprint know that its session is waiting for its person rather than working, use that instead of the git check.
- If [ADR 0285](0285-the-dispatcher-passes-over-occupied-task-branches.md)'s check for a checked-out branch, or another rule, comes to pass over every Task this one holds, including a local branch checked out nowhere and `next`'s offers, drop the git check here.

## Validation

- `tests/test_dispatch_takeover.py`, `QuietHolderTests`: 2026-11-30 reproduced with a real temporary git repository, a live holder lease on this device, a checkpoint naming a local unpushed commit and 121 minutes of idle time. A Dispatcher pass and `next` pass the Task over, two passes post one comment to the person, no run is recorded, and Needs you shows one row; the holder's own claim revives the Task and the row goes. With no commit the local branch's tip counts. The Task is taken as before with its commit pushed to a remote-tracking branch, with the holder's process ended, with neither a commit nor a local branch, after Ready for pickup, and by an agent asked to claim it.
- The same tests fail with the hold removed from `tasks.takeable` (three of seven).
- Linux (Ubuntu, Python 3.12, the installed runtime's venv): `tests.test_dispatch_takeover`, `test_tasks`, `test_tasks_tool`, `test_prompt_notices` and the other dispatch and Needs-you suites, `test_adr_records`, `test_docs_tables` and `test_config_help` were run; see the Task's checkpoint for the results. Windows and WSL projects were not exercised.
