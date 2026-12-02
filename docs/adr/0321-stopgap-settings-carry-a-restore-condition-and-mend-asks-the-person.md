---
title: ADR 0321 — Stopgap settings carry a restore condition, and Mend asks the person
description: Temporary setting and role changes record a restore condition on the device; when it holds, Mend asks a Question that always waits, and only the person's answer restores through the same write path.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — adds the `stopgap_due` device symptom
  - [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md) — the daily digest lists uncconditioned settings unchanged for 14 days once
- Related: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md), [the Board](../tasks.md), [configuration](../configuration.md)

## Context

On 2026-12-01, `dispatch.unlanded_limit` was set from 5 to 0 and Land was switched off on Northrend as workarounds for Landing bugs.
Each was to be restored once an installed release carried T-99bj7 and T-28cja.
That condition lived only in one session's notes.
[ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) and [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) keep role switches and settings the person's: Mend must not change them, only make the restore easy and timely.

## Decision

**A stopgap.** When the person changes a setting (`imprint config set`, Settings) or a Dispatcher role, they may mark it temporary with a restore condition: the earlier value, plus until the installed release carries named Task ids or commits, or until a date.
The record lives in this device's Dispatcher store (`dispatch.sqlite3`, never synced) and is shown beside the setting.

**`stopgap_due`.** A device symptom when the condition holds here: the installed version's build commit (from `git describe`'s `-gHASH`) is an ancestor of every named commit (each Task's landed commit counts), or the date has passed.
It is shown whether or not Mend is on, like the other symptoms ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)).

**The Question.** Its mending re-checks the condition.
When it still holds, Imprint asks one Question on a Backlog Task in category `access` (never assumed, [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)): "Restore \<setting\> to \<value\>" or "Keep it".
The person's answer applies the restore through the same `set_value` / `set_roles` path as their own change.
Mend changes nothing itself; no repair writes settings ([ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md)).

**Dispatched sessions.** `set_value` and `reset_value` refuse when `IMPRINT_DISPATCH_RUN` is set, so no Dispatched path changes a setting.

**Also listed.** Settings changed without a stopgap, differing from the default and unchanged for over 14 days, are listed once in the daily Mend digest ([ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md)), not asked.

## Rejected alternatives

- **Letting Mend restore the setting itself.** Rejected by ADRs 0229, 0312 and 0313: role switches and settings stay the person's.
- **A sixth checked repair that writes the setting.** Would break ADR 0313's "no repair changes settings" and still not wait for the person.
- **Syncing stopgaps across devices.** A stopgap is about this device's installed release and its own Dispatcher store; another device may not have the same workaround or version.
- **Assuming the restore after `dispatch.decision_wait_hours`.** A restore changes the person's chosen temporary value; category `access` always waits.

## Consequences

Workarounds no longer live only in session notes.
Mend surfaces due restores as a Question the person answers in Needs you.
Unconditioned drift surfaces quietly in the digest.
Dispatched sessions that previously could call `imprint config set` are refused.

## Invalidation conditions

- If the installed binary's version string never carries a build commit and no other tip is recorded, stopgaps that wait on Tasks or commits never become due until that tip is known; then record an install tip at update time or supersede the ancestry check.
- If Alex chooses that Mend may restore settings after a checked condition without asking, supersede this record together with ADR 0313's settings rule.

## Validation

Python tests cover recording a stopgap from `set_value`, `stopgap_due` when the tip contains the commits, the Question's `access` category never assumed, the person's restore answer writing through `set_value`, refusal of `set_value` under `IMPRINT_DISPATCH_RUN`, and digest listing of uncconditioned 14-day drift.
CLI `--until-tasks` / `--until-date` and the Settings stopgap badge are covered by the API and UI paths those surfaces call.
