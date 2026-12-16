---
title: ADR 0295 — The person's Done means land it
description: Land treats a Task the person moved to Done like one a Dispatched review passed, using the same merge, pull-request and landing-session paths.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "What it deploys": a Done Task the person moved to Done after its last move waits for Land the same way a Dispatched review's pass does
  - [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) — Land's candidates: the person's move to Done is an approval, not only a review pass
- Amended by:
  - [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) — for a Feature in branch mode, Done on a Task means land it onto the Feature branch; Done on the Feature means land the Feature onto the project base
- Related: [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (already in), [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) (PR per Task), [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) (landing sessions), [the Board](../tasks.md)

## Context

Land ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md)) took only Done Tasks whose latest Dispatched review passed after the last move to Done (`waiting()`). A Task the person moved to Done themselves had no such pass, so its branch never entered Land's candidates and sat Done off its base.

On 2026-12-01 Alex moved T-ps0dz (test-only work whose reviews could not run a macOS criterion) to Done. It stayed off `dev` until someone merged it by hand. Asked whether Done should land the work, Alex chose (2026-12-01) **"my done should mean land it"**.

## Decision

**The person's move to Done is an approval.** After a Task's last move to Done, Land treats it as waiting when either a Dispatched review passed it (as today) or the person (`actor` user) made that move, and no Land/Deploy note has landed it since. The last move decides: move away from Done and back, and the new move's actor (or a review pass after it) applies again. A Dispatched review's pass still counts.

**Same paths as a reviewed Task.** Once waiting, Land merges where it may push, opens one pull request where it may not ([ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md)), notes "already in" when the work is on the base ([ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md)), and starts a landing session for stacked or conflicting work ([ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md)).

**Nothing to land stays quiet.** A person-Done Task with no branch or checkpoint commit, a Feature, or one kept away by keep-to-device rules is left out of Land's candidates with no comment. The landing badge still shows why other Done work has not landed.

## Rejected alternatives

- **A one-click "Land" button in Needs you as the only path.** Weighed with the person: one more step, and Done would stay ambiguous about whether the work should merge.
- **Leaving person-Done off Land and relying on hand merges.** That is what left T-ps0dz off `dev` until someone noticed.

## Consequences

- Moving a Task to Done on the Board (or CLI) is enough for Land to take its branch on the next pass when Land is on.
- Agents and docs treat the person's Done as "approved to land", not only "review finished".
- Features and empty Done Tasks do not spam Needs you or Land's pass.

## Invalidation conditions

- If the person needs a Done that deliberately stays off the base (a park, a note, a cancelled merge), Land needs an explicit opt-out and this record is amended.
- If "the person" must include an agent acting on their instruction without `actor` user, the approval rule widens in a new record.

## Validation

WSL2 x86-64: `tests/test_dispatch_deploy.py` (person-Done merged, already in, nothing to land, last-move rule) and `tests/test_dispatch_pull_requests.py` (person-Done opens a PR on a protected base) against a bare remote; existing Land/Deploy/Shepherd suites. Native Windows, macOS and a live GitHub repository were not exercised.
