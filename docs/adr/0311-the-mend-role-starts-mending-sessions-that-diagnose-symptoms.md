---
title: ADR 0311 — The Mend role starts mending sessions that diagnose symptoms
description: With Mend on, a due symptom starts a read-only Dispatched mending first in the pass, with limits, a diagnosis and a Mend log entry; repairs come later.
---

- Status: Amended
- Date: 2026-12-01
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — Mend's sessions now start from due symptoms; the rest of that record (symptoms, display, rejected alternatives) stays
- Amended by:
  - [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) — switch-off priority, reservations and failure handling
  - [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) — a mending may ask for one of five checked repairs through `mend_repair`
  - [ADR 0327](0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md) — a `base_flake` mending files one Task, and its landing reruns the runs that waited
  - [ADR 0452](0452-after-a-claim-hold-the-other-kinds-of-start-go-first.md) — a mending's place in the pass after one that could not be claimed
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — a mending's writes on a Task may be decisions, not comments alone
  - [ADR 0494](0494-what-waits-for-the-person-wakes-mend-in-batches.md) — what waits for the person starts mendings too, after the due symptoms
- Related: [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md), [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [ADR 0272](0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md), [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md), [ADR 0298](0298-each-dispatcher-role-may-pin-its-own-client.md), [ADR 0304](0304-a-review-run-that-returned-or-passed-finishes-even-when-the-task-moved-on.md), [the Board](../tasks.md)

## Context

[ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) recorded the Mend design and shipped symptoms that show whether or not Mend is on. Its Consequences left sessions, repairs, switch-off exemption and the digest to later Tasks. Mend 2 (T-9fsmn) makes the Role itself work: with Mend on, a due symptom starts a diagnosing session.

## Decision

**Mend** is a fifth Dispatcher Role in `store.ROLES`, off by default, switched per device and workspace like the others. It appears on the Board's Dispatcher strip, in Settings (limits and copy), and in `imprint tasks dispatch roles`. It may pin a client ([ADR 0298](0298-each-dispatcher-role-may-pin-its-own-client.md)).

With Mend on, a **due symptom** starts a **mending**: a Dispatched session on a throwaway read-only copy of the project (as Refine, [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md)), **first among session starts** in the pass, using the normal client choice. Land still runs before the session concurrency and daily-limit gate ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)): it starts no ordinary session, and `_start_landing` checks those limits itself. Limits:

- one mending at a time on this device;
- one mending per kind + Task (or device) + facts until those facts change (not per symptom id's embedded `since`, which moves when a pass-over is re-recorded); attempts expire by age (7 days) within their workspace, never because the symptom is briefly absent (a running mending makes Work forget that pass-over; status polls and later passes must not forget the attempt). A failed start remembers the attempt too. Tasks that already have an unfinished Dispatched session on this device are not lined up, nor Tasks another device should take, as for every other role: Keep to this device ([ADR 0272](0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md)) and a Task assigned to another device. Imprint checks the Task again when the mending starts, since sync can bring either while it is lined up, and remembers no attempt for it;
- `dispatch.mend.daily_limit` (default 6).

Mendings count toward `dispatch.concurrency` and `dispatch.daily_limit`. The prompt carries the symptom and its facts. The session diagnoses and writes it down; Imprint records a **Mend log** entry on this device. A diagnosis comes only from the session's own comment (the client session Imprint gave it, which is Claude Code's `--session-id`) or the `MEND: diagnosis — …` line every mending ends its last message with, never from another session's comment such as a live holder's own note; a nonzero client exit, or no diagnosis, is `failed`. Systemic causes and lessons for agents become **Backlog** Tasks with evidence. The session never edits the repository. **Every Task mending is comment-only**: it never claims and never checkpoints. A claim checkpoint with no branch or commit would empty the Task's Handoff, so the next Work or Review would restart from the base without earlier work; claiming a Stale Task would take over the quiet holder's claim and release it to Ready, which a mending must not do ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)). On a Task a live interactive session holds, it diagnoses and comments to that holder only. A Task symptom reads a copy of its own Task's project only, and waits while this device has no folder for it. Device symptoms (no Board Task) use a scratch copy of the first available project and leave `MEND: diagnosis — …` for the log. A mending neither counts nor ends `failures_in_a_row` (as Land runs do, [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md)), so diagnosing does not reset the failure switch-off streak, and a failed mending never trips the switch-off itself, even when the streak already meets the limit (a device mending has no Task to comment on); the `failures` symptom reads its streak by the same rule, so a mending of that symptom does not change its facts and start another.

The built-in `imprint-dispatch` skill gains a **Mending** section. Checked repairs are in [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md). Switch-off exemption, cross-device races, on-demand mend, the Agents log page and the daily digest remain later Tasks.

## Rejected alternatives

- **Starting mendings after Review/Work.** The grill put health first in the pass; a stuck flow is diagnosed before new work starts.
- **Claiming any Task for mending (Ready, Review, Stale, or live-held).** A review on 2026-12-02 reproduced two defects of a claimed mending: its start checkpoint sets branch and commit to none, so `tasks.handoff` loses the earlier work and the next session restarts from the base; and a Stale claim is taken over then released to Ready, which moves status and skips Work's Stale-takeover guards. Comment-only on every Task mending avoids both. Claiming only a live interactive holder, or only Done / person-assigned Tasks, was not enough.
- **Carrying the prior Handoff's branch and commit on a claimed mending's checkpoint.** That would keep Work's start tip, but a claimed mending would still take over Stale claims and still invite the session to checkpoint again without a branch. Comment-only is simpler and matches Refine.
- **Any open project's copy for a Task symptom whose project has no folder here.** A review on 2026-12-02 reproduced a Task symptom reading an unrelated checkout, which diagnoses the wrong code. Only a device symptom, which has no project of its own, takes the first available one.
- **Mending a Task whatever device it belongs to.** A review on 2026-12-02 reproduced Mend lining up a Task made on a paired device that keeps to itself; ADR 0272 promises paired devices leave such Tasks alone, and the other roles already do.
- **Ready for Tasks Mend files.** Already rejected in ADR 0299; an unattended Mend must not feed itself.

## Consequences

Devices that never switch Mend on still see symptoms (ADR 0299). Devices that switch it on get diagnosing sessions with the same concurrency and daily budget as other Dispatched work, plus Mend's own daily cap. The Mend log is device-local in `dispatch.sqlite3` for the Agents page later. Switch-off exemption for the Mend role itself remains a later Task; skipping mend runs in the failure streak keeps the existing switch-off working while Mend is on.

## Invalidation conditions

If a mending must one day hold a claim (for example to gate a checked repair), amend this record and keep the Handoff's branch and commit across its checkpoints. If `dispatch.mend.daily_limit` and `dispatch.daily_limit` together starve Work on a busy night, revisit whether Mend should share the daily budget. If Alex chooses that mendings run after the flow roles, amend this record.

## Validation

Python tests cover the role off by default and on the strip/status; due symptoms when Mend is on; one mending per kind+facts until facts change (including after a pass during the mending forgets the pass-over, a pass after it, a new pass-over with a new `since`, and a second workspace's `due` not deleting the attempt); a failed start remembered once; Tasks under way skipped in `due`; Tasks kept to another device, assigned to another device, or kept away when the mending starts left alone without an attempt; a Task symptom reading only its own project, a device symptom the first open one; start first among session starts with the symptom in the prompt; Land still called while concurrency is full; diagnosis and Mend log entry; failed client exit; every Task mending comment-only (Ready, Done/`not_landed`, live holder, Stale), so an earlier Handoff survives for the next Work session and a Stale claim keeps its status and previous holder; mend runs skipped in `failures_in_a_row`; a failed device mending at the failure limit leaving the watch loop and every role running, and no run outside the row tripping the switch-off; a `failures` streak mended once end to end, its facts unchanged by mend and deploy runs; only the mending's own sessions giving its diagnosis; Mend's daily limit and sharing of concurrency/daily limit; `dispatch.mend.daily_limit` in config help; the built-in Mending section. `docs/tasks.md` describes mending.
