---
title: ADR 0300 — The Mend role starts mending sessions that diagnose symptoms
description: With Mend on, a due symptom starts a read-only Dispatched mending first in the pass, with limits, a diagnosis and a Mend log entry; repairs come later.
---

- Status: Accepted
- Date: 2026-12-01
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — Mend's sessions now start from due symptoms; the rest of that record (symptoms, display, rejected alternatives) stays
- Related: [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md), [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md), [ADR 0298](0298-each-dispatcher-role-may-pin-its-own-client.md), [the Board](../tasks.md)

## Context

[ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) recorded the Mend design and shipped symptoms that show whether or not Mend is on. Its Consequences left sessions, repairs, switch-off exemption and the digest to later Tasks. Mend 2 (T-9fsmn) makes the Role itself work: with Mend on, a due symptom starts a diagnosing session.

## Decision

**Mend** is a fifth Dispatcher Role in `store.ROLES`, off by default, switched per device and workspace like the others. It appears on the Board's Dispatcher strip, in Settings (limits and copy), and in `imprint tasks dispatch roles`. It may pin a client ([ADR 0298](0298-each-dispatcher-role-may-pin-its-own-client.md)).

With Mend on, a **due symptom** starts a **mending**: a Dispatched session on a throwaway read-only copy of the project (as Refine, [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md)), **first in the pass**, using the normal client choice. Limits:

- one mending at a time on this device;
- one mending per symptom id (facts unchanged) until that id leaves the set;
- `dispatch.mend.daily_limit` (default 6).

Mendings count toward `dispatch.concurrency` and `dispatch.daily_limit`. The prompt carries the symptom and its facts. The session diagnoses and writes it down; Imprint records a **Mend log** entry on this device. Systemic causes and lessons for agents become **Backlog** Tasks with evidence. The session never edits the repository. On a Task a live interactive session holds, it does not claim: it diagnoses and comments to the holder only. Device symptoms (no Board Task) use a scratch copy of an available project and leave `MEND: diagnosis — …` for the log.

The built-in `imprint-dispatch` skill gains a **Mending** section. Repairs, switch-off exemption, cross-device races, on-demand mend, the Agents log page and the daily digest remain later Tasks; this record does not change those parts of ADR 0299's design commitment.

## Rejected alternatives

- **Starting mendings after Review/Work.** The grill put health first in the pass; a stuck flow is diagnosed before new work starts.
- **Claiming a Task a live interactive session holds.** That would displace the person or agent who is mid-work; comment-only matches the design.
- **Ready for Tasks Mend files.** Already rejected in ADR 0299; an unattended Mend must not feed itself.

## Consequences

Devices that never switch Mend on still see symptoms (ADR 0299). Devices that switch it on get diagnosing sessions with the same concurrency and daily budget as other Dispatched work, plus Mend's own daily cap. The Mend log is device-local in `dispatch.sqlite3` for the Agents page later. Switch-off exemption and failure accounting for mendings are not in this change.

## Invalidation conditions

If a mending regularly displaces live interactive work or claims a Task it should only comment on, tighten the live-holder path before treating Mend as safe. If `dispatch.mend.daily_limit` and `dispatch.daily_limit` together starve Work on a busy night, revisit whether Mend should share the daily budget. If Alex chooses that mendings run after the flow roles, amend this record.

## Validation

Python tests cover the role off by default and on the strip/status; due symptoms when Mend is on; one mending per symptom until facts change; start first in the pass with the symptom in the prompt; diagnosis and Mend log entry; the live-holder comment-only path; Mend's daily limit and sharing of concurrency/daily limit; the built-in Mending section. `docs/tasks.md` describes mending.
