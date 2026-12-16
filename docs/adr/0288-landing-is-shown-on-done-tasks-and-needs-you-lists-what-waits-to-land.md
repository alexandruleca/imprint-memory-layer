---
title: ADR 0288 — Landing is shown on Done Tasks, and Needs you lists what waits to land
description: Done keeps meaning review passed; each Done Task shows whether its work has landed on the project's base, with one reason when it has not, and Needs you gets a Waiting to land group that escalates after a day onto the orb and tray.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — what waits: a Done Task whose work has not landed is a reason of its own (Waiting to land), with age and escalation onto the orb and tray after a day
  - [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) — the list's reasons: Waiting to land is a filterable kind; escalated entries sort ahead of ordinary ones
- Amended by:
  - [ADR 0289](0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md) — not-landed Done counts also gate Work starting new Ready Tasks in that project
  - [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md) — how answers are kept: a landed answer stays for the same work, a read spends at most a second of git, and the rest refreshes in the background
  - [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) — nothing to land without a commit; unknown here without the work or a copy of the base fetched within a day; which device's synced answer stands
  - [ADR 0373](0373-land-pull-request-notes-travel-to-devices-without-the-checkout.md) — the open pull request link can travel without a checkout
  - [ADR 0483](0483-published-dev-history-counts-before-release.md) — recognize a manual landing before release
- Related: [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md) and [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) (a Done Task can wait for the person to merge), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (`landed` check), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy)

## Context

On 2026-11-30, finished work sat off its base unseen in several ways: ten reviewed gdpr-web-compliance Tasks waited for a hand merge for over a day with one comment each; T-byg45 was squash-merged and never recognised; T-gcx0k waited on it forever. Done meant "review passed" and said nothing about whether the commits had reached the project's base. Needs you's Ready to merge rows covered only Deploy refusals with a comment, not every not-landed Done Task, and the Board's cards showed no landing state.

Alex decided (2026-11-30, about 23:20): **"Needs you + badge"**. Done keeps its meaning. Landing is shown beside it. Rejected: making Done mean landed (it would change Done across Blocker rules and many ADRs), and a daily digest only.

## Decision

**Landed is a Board concept, computed per device.** A Done Task's work has **landed** when `guards.landed` says so against the project's base ([ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md)). The answer is never a Board event: each device computes it for the projects it has a folder for, caches it for a few minutes, and refreshes on Needs you, Board attach, Done-set growth and Deploy-role flips (a warm cache that still covers every Done Task early-returns without git). Age and the 24-hour escalation are recomputed when the answer is served, so crossing a day does not wait for TTL. A project this device has no folder for shows the last answer a paired device synced (a `landing:<task>` Board setting) or **unknown here**.

**One reason when not landed.** Exactly one of: waiting for Deploy (Deploy is on and may push to the base); waiting for your merge (Deploy may not, or is off; a PR or compare link when known); conflicts with the base; stacked on another Task's branch (Landing 4's checkpoint flags, or a recorded Task-branch base); not pushed; base CI red (once that check exists); no folder or remote. Each reason carries one next action.

**Shown beside Done.** The Board's card, the Task detail and `tasks(action="get")` show `landed` or `not landed: <reason>` on Done Tasks.

**Needs you: Waiting to land.** Every not-landed Done Task is one entry under that reason, with its next action, link where one exists, and age. Entries older than 24 hours are listed first and counted on the orb and tray as waiting for the person; fresher ones stay on the list and in `needs_you_listed` but do not inflate the orb. An entry ends by itself once the Task is landed. Review-status "Ready to merge" rows ([ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md)) stay for Tasks still in Review; Done Tasks wait here instead.

## Rejected alternatives

- **Making Done mean landed.** Would rewrite Blocker rules, Deploy candidates and years of Board meaning. The badge keeps Done as review passed.
- **A daily digest only.** Finished work would still pile up between digests; the night of 2026-11-30 showed why continuous visibility matters.
- **Storing landing as Board events.** Would race with Deploy, sync as noise, and freeze a stale answer. A computed cache stays current with the git tips this device has.

## Consequences

- Finished work that is not on its base cannot sit invisible: the Board and Needs you both show it.
- The orb and tray stay quiet for Tasks Deploy is about to merge, and escalate after a day.
- Board reads stay fast on a warm cache; a cold cache recomputes Done Tasks once, memoised per folder.
- Paired devices without a project's folder still show a peer's answer once sync carries the setting.

## Invalidation conditions

- If Waiting to land routinely holds Tasks the person cannot act on (for example, forever "waiting for Deploy" while Deploy is broken), narrow which reasons appear or which escalate.
- If `landed` gains a new signal (for example base CI, T-8qh61), that reason joins the list without changing this record's structure.
- If a dedicated sync dataset replaces the Board setting for peer answers, amend this record.

## Validation

T-8df1b, 2026-12-01:

- **Python:** `tests/test_landing.py` covers landed, not pushed, stacked, conflicts, waiting for Deploy, waiting for your merge (Deploy off / may not push), unknown here without a folder, Needs you's Waiting to land group, escalation onto the orb count, attach invalidation on Done-set growth and Deploy flip, serve-time escalation across the 24h boundary, and the peer setting shape.
- **Browser:** Playwright covers the Done badge on the Board card and drawer, and the Waiting to land Needs-you group with its link, at desktop and phone widths.
