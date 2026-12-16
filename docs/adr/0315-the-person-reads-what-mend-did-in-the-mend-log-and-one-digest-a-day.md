---
title: ADR 0315 — The person reads what Mend did in the Mend log and one digest a day
description: The Agents page's Mend tab pages this device's Mend log newest first, and Needs you shows one Mend digest per ended day until it is read.
---

- Status: Amended
- Date: 2026-12-02
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — what waits: one Mend digest for each ended day with Mend log entries
- Amended by: [ADR 0331](0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md) — unconditioned settings unchanged for 14 days are listed in one digest
  - [ADR 0497](0497-needs-you-says-why-an-entry-needs-the-person-and-lists-what-mend-settled.md) — the digest lists Mend's decisions apart from the other entries
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md), [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md), [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md), [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md), [ADR 0314](0314-the-person-asks-for-a-mending-of-a-task-on-this-device.md), [the Board](../tasks.md#mending)

## Context

ADR 0299 named Mend's output: a diagnosis comment on the Task, a Mend log, one Needs-you digest a day, and Backlog Tasks for systemic fixes.
ADR 0311 writes one Mend log entry per mending in `dispatch.sqlite3`, device-local, "for the Agents page later".
Mend 4 ([ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md)) writes each repair Imprint performed or refused as an entry too, with the outcome `performed` or `refused`.
Nothing showed the log, and nothing recorded which Tasks a mending filed.
Mend 5 (T-rjwwt) asks for the log on the Agents page, newest first and paged.
It also asks for one Needs-you digest a day that lists the day's mendings, repairs and filed Tasks and ends when read.

## Decision

**The Mend log.** The advanced dashboard's Agents page gains a **Mend** tab (`/agents/#mend`).
`GET /api/tasks/mend-log` gives the log of the workspace on show, newest first, 20 entries a page with `next` and `total`.
Each entry shows the following:

- when, and what started it: a symptom's kind, or **Asked by you**;
- its Task and title;
- its outcome (**Diagnosed**, **No diagnosis**, **Stopped**, **Repair performed** or **Repair refused**);
- the diagnosis, and the detail of an outcome other than a diagnosis;
- the Tasks the mending filed, with their status.

Older pages load as the list scrolls.

**Tasks a mending filed.** These are recorded on this device in a `mend_filed` table in two ways:

- the mending's own Imprint server records each Task it creates through `task_edit`, from `IMPRINT_DISPATCH_RUN`, when that run is a mending;
- when the mending ends, Imprint adds the Tasks created since it started by the sessions it acted as: the Dispatcher's session and its client's session.

**One digest a day.** Needs you shows one row of kind `digest` for each of the last seven local days that has ended and has Mend log entries.
Its id is `mend-digest:<device>:<day>`.
Its line counts that day's mendings (diagnosed or not), repairs performed and refused, and names the Tasks filed.
The entry lists the first eight entries, how many more there are, and the filed Tasks.
In the advanced dashboard, its title and **Open the Mend log** open the Mend tab in place.
Dismissing it is reading it: the read mark ends that day's digest, as for any Needs-you row (ADR 0265), and nothing brings it back.
A day's digest appears once that day has ended, so it lists the whole day.

The log, the filed Tasks and the digest are this device's, like `dispatch.sqlite3` (ADR 0220).

## Rejected alternatives

- **Showing today's digest while the day runs.** A digest read at noon would hide the afternoon's mendings, since a read row does not come back.
  The Mend tab shows the day's entries as they happen.
- **A Needs-you link that opens the log in a new tab.** Row links open in a new browser tab, which suits pull requests.
  Inside the dashboard the Mend tab opens in place instead.
- **Finding filed Tasks only by the sessions a mending acted as.** Codex and Cursor name their own sessions, which a comment-only mending never ties to its run (ADR 0311).
  The mending's Imprint server knows its run.
- **Showing the Mend tab in the simple dashboard.** The simple dashboard leaves session history out ([ADR 0217](0217-the-simple-dashboard-lists-the-board-as-tasks.md)), and the digest already lists the day's entries there.

## Consequences

The person sees what Mend did and what it filed without reading each Task.
A device with no mendings shows no digest, and an empty Mend tab says how to start one.
A Task filed by a mending whose server ran with another data folder, such as a WSL client of a Windows dashboard, is found only if its session is one the mending acted as.
Digests of days over a week old are left out of Needs you; the log keeps them.
An unread digest counts on the desktop app's orb and tray like any other Needs-you entry.

## Invalidation conditions

If paired devices' Mend logs need to be read together, sync the log or read it over the live link, and amend this record.
If the person wants the digest sooner than the day's end, show today's as a separate row that follows the day, and amend this record.
If repairs ([ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md)) take outcomes other than `performed` and `refused`, align the counts and labels.
If a digest counting on the orb and tray every morning proves a nuisance, leave it out of that count as Waiting-to-land rows under a day old are ([ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md)), and amend this record.

## Validation

`tests/test_dispatch_mend_asked.py` covers the following:

- the log paged newest first, with Task titles;
- repairs and refusals as entries;
- filed Tasks recorded for mendings only, through the MCP server's run and the mending's own session;
- one digest per ended day, newest first, its counts, lines and filed Tasks;
- today's and too-old entries left out, and a long day cut to its first lines;
- the digest in Needs you until dismissed, and a later entry not bringing it back;
- an unreadable log leaving the rest of the list.

`imprint/ui/tests/mend.spec.ts` covers the Mend tab and its paging, and the digest's lines, its reason filter, **Open the Mend log** and its dismissal, at 1280 and 390 pixels.
It also covers the simple dashboard without the tab.
The tests ran on WSL Ubuntu with Python 3.12 and Chromium; the digest was not observed on a real device.
