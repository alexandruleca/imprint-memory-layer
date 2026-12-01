---
title: ADR 0289 — Work starts no new Task in a project while its reviewed Tasks wait to land
description: When a project has dispatch.unlanded_limit or more Done Tasks that have not landed, the Work role starts no new Ready Task there; Reviews, Deploy, Shepherd, landing rework and other projects continue, and the strip, status and Needs you say why until the count drops.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) — its Limits: Work skips new Ready Tasks in a project while too many of its reviewed Tasks wait to land (`dispatch.unlanded_limit`)
  - [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — Landing 2's not-landed Done state is also the input to the Work gate and its pause notice
- Related: [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) (Work role), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy conflict → Ready is landing rework)

## Context

On 2026-11-30, ten reviewed gdpr-web-compliance Tasks sat off main for over a day while the Work role kept starting new Tasks in the same project, adding to the pile. Landing 2 ([ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md)) made the backlog visible; visibility alone did not stop Work from growing it.

Alex decided (2026-11-30, about 23:30): **"Gate at 5 per project"**. Rejected: a warning only, and no gate.

## Decision

**`dispatch.unlanded_limit` (default 5; 0 off).** When a project has that many or more Done Tasks that have not landed (Landing 2's computed state), Work starts no new Ready Task in that project. The limit lives with the other Dispatcher limits in Settings (advanced and simple).

**Still allowed while the gate holds:** Stale takeovers; landing rework (a Ready Task that was previously Done — Deploy conflict returns, and later Land sessions); Reviews; Deploy and Shepherd; Refine; Tasks of other projects.

**Shown, then lifted.** The Board's Dispatcher strip, `imprint tasks dispatch status` and Needs you say `Work paused in <project>: N reviewed Tasks wait to land`, with a link to Waiting to land, while Work is on and the count is at or above the limit. The note goes once the count drops below N.

## Rejected alternatives

- **A warning only.** Work would keep adding to the pile; the night of 2026-11-30 showed why a hard gate is needed.
- **No gate.** Same failure mode as a warning.
- **Gating Reviews or Deploy.** Clearing the pile needs reviews and merges; only new Ready work grows it.

## Consequences

- A project that already has five reviewed Tasks waiting to land stops receiving new Work until some land.
- Landing rework can still run so a conflicted Done Task can return to Review and land.
- Devices with Work off show no pause notice; the gate is a Work behaviour, not a Board lock.

## Invalidation conditions

- If Landing 5/6 introduce a Land role that starts sessions for stacked or conflicting Done work under a different role than Work, that role stays ungated by design; amend this record only if Land candidates are wrongly filtered as Work.
- If "landing rework" needs a narrower signal than "was once Done" (for example only Deploy conflict outcomes), amend the detection without changing the gate's threshold.

## Validation

T-3md6r, 2026-12-01:

- **Python:** `tests/test_dispatch_unlanded.py` covers the gate closing at N, exceptions (review, deploy/land path, landing rework, other projects), lifting when the count drops, pause notices on status and Needs you, and `0` switching the gate off.
- **Settings:** `dispatch.unlanded_limit` in the schema, simple catalog and `docs/configuration.md`.
