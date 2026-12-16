---
title: ADR 0291 — Work, Review and Land are the Dispatcher's flow
description: Land owns reviewed work through landing and Review judges hand-backs from the review-round limit.
---

- Status: Amended
- Date: 2026-11-30
- Supersedes: [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) — the role list only
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — Land owns the merge and push pass
  - [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) — Land also takes approved pull requests
  - [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) — Review owns the read-only judgment
- Amended by:
  - [ADR 0295](0295-the-persons-done-means-land-it.md) — Land's candidates: the person's move to Done is an approval
  - [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) — Dispatched landing sessions
  - [ADR 0496](0496-mend-sends-a-task-that-needs-work-to-a-work-session.md) — a Task Mend sent to work is worked while the Work role is off
- Related: [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md), [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md), [the Board](../tasks.md)

## Context

Deploy merged work passed by Dispatched reviewers. The Shepherd merged approved pull requests and judged whether tasks stopped by the review-round limit needed the person. On 2026-11-30, ten reviewed tasks in gdpr-web-compliance waited off main for more than a day. Alex chose a single owner for landing in T-d7jag.

## Decision

The four per-device, per-workspace roles are Refine, Work, Review and Land. Each is off by default. The flow for a Task is Work → Review → Land. Land merges and pushes reviewed work where authorized, opens or updates the Task's pull request where direct landing is unavailable, and takes approved pull requests with no failing checks. An approved pull request must match the target base and the commit being merged. The remote's default branch requires explicit listing in `dispatch.deploy_branches`. With no known remote default, an explicit listing is also required. Land retains landing evidence, blocker checks and the failure behavior of the earlier pass.

Review includes the read-only hand-back judgment before refinement, preserving the verdicts, pending Question guard and lifetime limit of two hand-backs per Task. Its verdict restarts review rounds through Ready for pickup as before.

## Rejected alternatives

Extending Deploy while keeping Shepherd would leave ownership of landing split. Adding a sixth role would add another role to understand without unifying ownership.

## Consequences

Migration enables Land if Deploy or Shepherd was enabled and keeps the old switches readable by the preceding release. A Shepherd-only workspace uses approved pull requests into non-default branches and enables Review's hand-back judgment. If regular Review was off, the migrated Review switch initially covers judgment only. Turning Review off and on, or using `dispatch on`, enables ordinary branch reviews. Deploy without Shepherd keeps hand-back judgment disabled. The CLI accepts `deploy` and `shepherd` aliases for one release and reports the mapping. The old verdict format and history records are still understood.

Landing sessions and base CI sequencing are separate decisions.

## Invalidation conditions

If migration broadens a device's authority to land into a protected branch or loses one of the previous release's switches, correct the migration before shipping. If approved pull requests can no longer be tied to the exact commit and intended base, suspend automated landing through that route until those checks can be restored.

## Validation

WSL2 x86-64 exercised the legacy SQLite switch combinations, CLI aliases, hand-back verdicts and cap, and landing against local Git remotes with a stub GitHub CLI. Tests cover a renamed default branch, a pull request approved for the exact base and head, and approval revoked before landing. The ADR checks and dashboard TypeScript check passed. The sandbox blocked the npm registry during the dashboard build, which left browser execution unverified. Native Windows, macOS and a live GitHub repository were not exercised.
