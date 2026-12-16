---
title: ADR 0299 — Mend symptoms are detected and shown, whether or not Mend is on
description: The Dispatcher computes six deterministic symptoms from state it already keeps and shows them on the strip, in status and in Needs you, independent of the Mend role.
---

- Status: Amended
- Date: 2026-12-01
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — Needs you gains a Symptoms group for Dispatcher flow-health signs
- Amended by: [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — Mend's diagnosing sessions start from due symptoms
  - [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) — the five checked repairs
  - [ADR 0326](0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md) — the base CI check is optional polling the GitHub gate may hold
  - [ADR 0327](0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md) — `pr_ci_failed` and `base_flake`, read from Task pull requests
  - [ADR 0331](0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md) — adds the `stopgap_due` device symptom
  - [ADR 0332](0332-mend-offers-the-person-a-prerelease-when-landed-work-waits-for-a-release.md) — `release_due`, landed work that waits for a release
  - [ADR 0373](0373-land-pull-request-notes-travel-to-devices-without-the-checkout.md) — only confirmed landing waits count, and local unknown answers appear last on the strip
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — a mending may settle what waits for the person
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md), [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md), [the Board](../tasks.md)

## Context

On 2026-11-30/12-01 an interactive session had to diagnose a failure-limit switch-off by hand and free Tasks the Dispatcher had passed over for hours: stale Blockers whose work had squash-landed, a handoff naming a commit only another device had, a stale base. Alex and a Dispatched session designed **Mend**, a fifth Dispatcher Role, in a grill on 2026-12-01. Alex accepted every recommendation. This record covers the symptoms that wake Mend and that the person sees even when Mend is off; Mend's sessions and repairs are later Tasks.

## Decision

**Mend** is a Role, off by default, switched per device and workspace. Its job is the health of the flow. It wakes on **symptoms** or on the person's request, never on a schedule.

**Symptoms** are deterministic signs the Dispatcher computes without an agent, each with a `dispatch.mend.*` setting:

- the same pass-over reason for one Task for `dispatch.mend.pass_over_minutes` (30);
- `dispatch.mend.failures_in_a_row` (2) failed runs in a row on the device;
- a failure-limit switch-off (`dispatch.mend.switch_off`): recorded when the Dispatcher switches a workspace off itself, over once a role is switched on there again, so the person's own off is never one;
- Done but not landed for `dispatch.mend.not_landed_hours` (2);
- `dispatch.mend.deploy_conflicts` (2) conflicts within `dispatch.mend.deploy_conflict_hours` (24) on one Done Task that has not landed: under [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) a conflict starts a landing session and the Task stays Done, so each landing session that began with Git stopped on conflicts is one. This device's runs record the files; the end-of-run note carries them (`conflicts` on its dispatch tag), so a paired device's landings count too, each run once;
- a finished CI run on the base that failed (`dispatch.mend.ci_failed`), when `gh` is available.

Each symptom names its Task or device and its facts. They show on the Board's Dispatcher strip, in `imprint tasks dispatch status`, and in one Needs-you **Symptoms** group with facts and age, whether or not Mend is on. Each disappears when its cause clears.

Computing them reuses the Dispatcher's pass-over reasons (with the time a reason started and what gave it, kept in `data/dispatch.sqlite3` on this device), run records, and landing state, and caches the CI check so a pass is not noticeably slower. A pass keeps its order: overdue Questions are assumed before it lines up Tasks, so a Task an assumption frees starts in that pass. A pass held by full concurrency or a limit starts nothing, but looks again at each Task it passed over: one its role no longer lists is forgotten, and one whose reason came from a check made before any start (its project's folder, or the work a review or takeover needs) has that check made again, so the symptom ends when the cause does. A reason only a start attempt can give waits for the next start. The CI check runs at most every five minutes: `imprint tasks dispatch status` waits for it, the Board's strip starts it in the background and shows the last answer, and Needs you shows what it last found and never runs `gh` or git for it, since Needs you must answer in about a second.

The rest of the Mend design this record commits to for later work: a mending is a Dispatched session on a throwaway read-only copy, first in a pass, one at a time per device, one mending per symptom and Task until its facts change, with `dispatch.mend.daily_limit` (6), counting toward concurrency and the daily limit. The session diagnoses and asks; Imprint's own code re-checks and performs only five repairs (remove a Blocker proven landed, repoint a handoff to the pushed tip, release a Stale claim whose process is gone, re-run a CI job once, comment instructions). Anything else becomes a Question ([ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)) or a Backlog Task. A mending never merges or pushes code, deletes, moves statuses, changes settings, edits skills, or touches the person's checkout. On a Task a live interactive session holds, it comments only. It keeps running when the failure limit switches the other Roles off, never re-enables them ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)), and its own failures do not count toward the limit. Two failed mendings on one symptom go to the person. Task symptoms go to whichever device claims first; device symptoms are mended only on that device. "Mend this Task" is person-only. Output is a diagnosis comment, a Mend log, one Needs-you digest a day, and Backlog Tasks for systemic fixes and skill lessons.

## Rejected alternatives

- **A periodic sweep.** Costs a session when nothing is wrong; symptoms wake Mend only when something is.
- **Folding Mend into Review or Land.** Its job cuts across both; a fifth Role keeps the flow Work → Review → Land and adds health separately.
- **Letting the session change Board links and claims itself.** Repairs must rest on Imprint's own checks, and Codex's sandbox has loopback-only network ([ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md)).
- **Ready for the Tasks Mend files.** An unattended Mend could feed itself; Backlog waits for the person.
- **Counting Tasks sent back to Ready for deploy conflicts.** Since [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) a conflict starts a landing session and the Task stays Done, so nothing records such a return; a review of this Task's first version found the symptom could never appear.
- **Any roles-off state after a failure streak as a switch-off.** The failure streak is device-wide, so a workspace never switched on, or one the person switched off by hand after failures, showed as switched off itself; only the Dispatcher's own recorded switch-off counts.
- **Lining up every role's Tasks before the hold check.** It made a held pass read every list each tick and ran the overdue-Question assumption after the lists were built, so a Task it freed waited a pass; the pass keeps its old order and a held pass reads only the lists that hold a pass-over.

## Consequences

Symptoms appear even on devices that never switch Mend on, so a stuck Task is visible without waiting for a mending. Thresholds are configurable per device. Pass-over reasons and their start times live in `data/dispatch.sqlite3` on this device, so `imprint tasks dispatch status` and Needs you show them outside the dashboard process, and a restart keeps the streak until the cause clears. The Dispatcher prunes departed pass-overs on every tick, including when concurrency is full or the daily limit holds it, and re-checks folder and takeover reasons then. CI checks need `gh` and are skipped quietly when it is missing. Mend's diagnosing sessions are in [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md); checked repairs are in [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md). Switch-off exemption and digest are not in this change.

## Invalidation conditions

If computing symptoms makes a Dispatcher pass noticeably slower on a typical Board, narrow what is checked per pass or lengthen the CI cache before shipping. If a symptom cannot clear when its cause ends, fix that before treating Mend as reliable. If Alex chooses that symptoms should appear only when Mend is on, amend this record.

## Validation

Python tests cover each of the six symptoms appearing and clearing: a held pass that clears a still-eligible Task's folder or takeover reason and keeps one that holds, a Task an assumed Question frees starting in the same pass, a recorded switch-off against a manual off and a workspace never switched on, Land's landing conflicts from this device and a paired device's note (each run once) and an end-to-end Land case in `tests/test_dispatch_deploy.py` that meets two conflicts and clears once the Task lands, the CLI's age, and Needs you never asking `gh` or git. A Playwright test covers the Needs-you Symptoms group at phone and desktop widths.

2026-12-01, Northrend (Windows runtime, Python 3.13 venv), on a snapshot of its live data (all four roles on for `default`; 3 work candidates), median of nine: an unheld pass reads its lists in 688 ms against 691 ms on the base, and a held pass takes 6.0 ms against 4.9 ms. A held pass with a pass-over recorded in every role re-reads all four lists in 695 ms, as an unheld pass does. `symptoms.compute` without CI takes 65 ms and Needs you's rows 63 ms; the CI check, through `gh` and git via `wsl.exe`, took 5.3 s once, which is why only the CLI waits for it. Landing (`landing.paused`, `unlanded_counts`, `work_gated`, `refresh`) was stubbed in both revisions: dev's landing state recomputes every Done Task with about 13 git calls each through `wsl.exe` (one Needs-you read took 630 s on this data), which would swamp Mend's own cost and is fixed in T-9chy8. Sessions, deploys and Board writes were stubbed too, so nothing ran against the live data.
