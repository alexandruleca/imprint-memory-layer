---
title: ADR 0309 — Needs you shows a Dispatcher switch-off once
description: Needs you shows a recorded automatic Dispatcher switch-off in the Symptoms group.
---

- Status: Amended
- Date: 2026-12-01
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — the automatic switch-off reason moves into Symptoms
- Amended by: [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md) — a switch-off clears when a role other than Mend is enabled
- Related: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) (Dispatcher symptoms and recorded switch-offs)

## Context

T-7816v found that Needs you could show two entries for one automatic switch-off. ADR 0241's Dispatcher row inferred a switch-off from roles being off and a device-wide failure streak. That inference also caught manually disabled and never-enabled workspaces. ADR 0299's symptom reads the automatic switch-off recorded for the workspace.

## Decision

Show the recorded automatic switch-off as one entry in the Symptoms group. Remove the older Dispatcher row. The entry clears when a role is enabled again.

## Rejected alternatives

Keeping the older row and making it read the recorded switch-off would still produce two entries for one event. Both entries would count on the orb and tray.

## Consequences

Setting `dispatch.mend.switch_off` to false hides the switch-off in Needs you. The comment on the last failed Task still appears, and the Board strip still shows that roles are off. Switch-offs on older versions without a record have no Symptoms entry.

## Invalidation conditions

If operators need switch-offs surfaced in Needs you even when this symptom is disabled, revisit the setting and verify that each switch-off still produces one entry.

## Validation

On Linux (WSL), the Needs-you tests passed for the recorded switch-off, entry and orb counts, role re-enabling, manual off, never-enabled workspaces, and the setting that hides the symptom while retaining the Task comment. The Dispatcher symptom, guard and Work paused suites and the ADR record checks passed on the same host.
