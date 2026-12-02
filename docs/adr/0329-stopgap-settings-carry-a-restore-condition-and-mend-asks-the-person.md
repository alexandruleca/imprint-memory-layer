---
title: ADR 0329 — Stopgap settings carry a restore condition, and Mend asks the person
description: Temporary setting and role changes record a restore condition on the device; when it holds, Mend asks a Question that always waits, and only the person's answer restores through the same write path.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — adds the `stopgap_due` device symptom
  - [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md) — one daily digest lists unconditioned settings unchanged for 14 days
- Related: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md), [the Board](../tasks.md), [configuration](../configuration.md)

## Context

On 2026-12-01, `dispatch.unlanded_limit` was set from 5 to 0 and Land was switched off on Northrend as workarounds for Landing bugs.
Each was to be restored once an installed release carried T-99bj7 and T-28cja.
That condition lived only in one session's notes.
[ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) and [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) keep role switches and settings the person's: Mend must not change them, only make the restore easy and timely.

## Decision

**A stopgap.** When the person changes a setting or switches a Dispatcher role, they may mark the change temporary with a restore condition: until the installed release carries named Task ids or commits, or until a date.
Settings take it from `imprint config set <key> <value> --until-tasks|--until-commits|--until-date` and from a row's "temporary stopgap" box in Settings.
Roles take it from `imprint tasks dispatch roles <roles> --until-…`, from the same box on the Board's strip, and from `until_*` beside `roles` in `PUT /api/tasks/dispatch`; each role that call switches gets its own stopgap.
A config setting has one active stopgap per device, and a role has one per device and workspace.
A replacement keeps the value from before the first temporary change and routes its Question to the workspace that recorded the replacement.
Secret settings are excluded from stopgaps and setting drift to keep their values out of the dashboard, synced Questions and Mend digests.
It lives in this device's Dispatcher store (`dispatch.sqlite3`, never synced) and is shown beside the setting or role.
When the person changes the value again by hand (a plain set, a reset, `reset --all`, or switching that role), the stopgap ends: nothing is left to restore.

**`stopgap_due`.** A device symptom when the condition holds here, or the date has passed.
For Tasks and commits, every named commit must be an ancestor of the installed build's commit; a Task's commit is the landing Land recorded, else its last checkpoint's commit.
The build commit comes from the installed binary's `imprint version`: a checkout build's `git describe` output carries it (`-gHASH`), and a release's bare tag (`v0.68.0-dev.2`) is resolved in the Imprint checkout with `git rev-parse refs/tags/<tag>^{commit}`.
The ancestry check runs in that checkout too, found through the project's folder on this device.
It is shown whether or not Mend is on, like the other symptoms ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)).

**The Question.** Its mending re-checks the condition.
When it still holds, Imprint asks one Question on a Backlog Task in category `access` (never assumed, [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)): "Restore \<setting\> to \<value\>" or "Keep it".
The device that holds the stopgap applies the answer through the same `set_value` / `set_roles` path as the person's own change.
An answer given on a paired device reaches this device with the Board, and the next symptom pass here applies it.
Mend changes nothing itself; no repair writes settings ([ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md)).

**Dispatched sessions.** With `IMPRINT_DISPATCH_RUN` set, `set_value`, `reset_value` and `reset_all` refuse, so does recording a role stopgap and answering a restore Question, and applying a synced answer is left to the Dispatcher's own pass.
No Dispatched path changes a stopgapped setting or role.
The dashboard's one other config write, `ui_mode.settle`, only writes `ui.mode` once when it is absent and keeps every other key.

**Also listed.** Settings changed without a stopgap, differing from the default and unchanged for over 14 days, are listed in the daily Mend digest ([ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md)), not asked.
They go on yesterday's digest, or on the next day's when the person has read yesterday's already.
That digest keeps them until the person reads it or it ages out, and no later digest lists them again until the setting changes.

## Rejected alternatives

- **Letting Mend restore the setting itself.** Rejected by ADRs 0229, 0312 and 0313: role switches and settings stay the person's.
- **A sixth checked repair that writes the setting.** Would break ADR 0313's "no repair changes settings" and still not wait for the person.
- **Syncing stopgaps across devices.** A stopgap is about this device's installed release and its own Dispatcher store; another device may not have the same workaround or version.
- **Assuming the restore after `dispatch.decision_wait_hours`.** A restore changes the person's chosen temporary value; category `access` always waits.
- **Marking drift listed the moment a digest is computed.** Needs you computes the digests on every read, before its dismissed filter, so the drift was gone after one response and never shown when yesterday's digest was already read (review of 4cbc20d).

## Consequences

Workarounds no longer live only in session notes.
Mend surfaces due restores as a Question the person answers in Needs you, on whichever device they use.
Unconditioned drift surfaces quietly in the digest.
Dispatched sessions that previously could call `imprint config set` or `imprint config reset` are refused.

## Invalidation conditions

- A device without the Imprint checkout (no folder for `imprint-memory-layer`) can neither resolve a release tag nor check ancestry, so its Task and commit stopgaps never come due; date stopgaps still do.
  If that becomes common, record the build commit in the release itself (a stamped `main.commit`) and check ancestry against the remote, superseding this record's tip lookup.
- If a release's tag is missing from the local checkout (not fetched), its stopgaps wait until it is.
- If Alex chooses that Mend may restore settings after a checked condition without asking, supersede this record together with ADR 0313's settings rule.

## Validation

`tests/test_dispatch_stopgaps.py` covers:

- recording from `set_value` and from `imprint tasks dispatch roles --until-tasks`;
- the installed tip from a release tag and from `git describe` against a temporary repository with no tip override;
- `stopgap_due` from a commit and from a Task's checkpoint commit;
- the `access` Question never assumed, and restore and keep answers through `set_value` and `set_roles`;
- an answer synced from another device applied on the origin device;
- refusal of every write path, of role stopgaps and of answering a restore Question under `IMPRINT_DISPATCH_RUN`;
- hand changes ending the stopgap;
- drift kept on one digest until it is read, and waiting for the next digest when yesterday's was read.

The Go CLI's `--until-*` flags were checked with `go build` and `go test ./cmd/`; the strip and Settings controls with the dashboard's type check and lint.
