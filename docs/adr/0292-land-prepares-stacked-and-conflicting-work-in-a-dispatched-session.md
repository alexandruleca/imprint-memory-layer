---
title: ADR 0292 — Land prepares stacked and conflicting work in a Dispatched session
description: Land integrates reviewed work on a fresh branch when the Task is stacked or conflicts with its base.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — a conflict starts a landing session
  - [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) — Land prepares a conflicted or stacked PR head in a session, and its "Deployed" note lets a land branch's merge count for the Tasks the landed Task blocks
  - [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) — Land can start a session as well as perform Git operations
- Amended by:
  - [ADR 0305](0305-the-merge-path-numbers-a-branchs-adrs-and-merges-their-index.md) — a conflict in the ADR index alone no longer starts a landing session
  - [ADR 0321](0321-land-integrates-adrs-before-publication.md) — number ADRs in selected stacked picks before the landing session checks them
  - [ADR 0461](0461-a-feature-branch-conflict-returns-the-task-to-review.md) — a resolution against a Feature branch goes back to Review before Land merges it
- Related: [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [the Board](../tasks.md)

## Context

T-q2w1z records two base conflicts that needed short Work runs on 2026-11-30 and nine stacked GDPR Tasks that had to be isolated by hand for PR #84. Land owns the reviewed work through integration. A full Work run can reopen the scope of a Task whose behavior already passed review.

## Decision

Land starts a Dispatched landing session when an eligible reviewed Task has a base conflict or carries another Task's unlanded work. The Dispatcher claims the Done Task and starts the Git operation in a fresh worktree at the fetched base. The client finishes any conflict resolution through its normal approvals. A conflict is resolved in a merge of the reviewed commit onto that base. A stack brings only commits naming the Task, in order, preserving the `-x` source line for each cherry-pick. A session checkpoints resolutions, runs project checks and asks a Question when the integration depends on a product decision.

Land validates the final checkpoint and Git history against the plan. It uses the prepared commit for the usual authorized direct merge or per-Task pull request. The pull request includes the integration checkpoints. The deployment note pairs the reviewed and landed commit IDs, so the Board and later Blockers can recognize an isolated landing without relying on the entire stack. The session uses the normal sandbox and claim exchange. Its runs count toward the normal session limits.

## Rejected alternatives

Returning conflicts to Ready spends another Work and Review cycle on reviewed behavior. Leaving stacked work for the person required isolating each Task manually in PR #84.

## Consequences

The reviewed checkpoint remains the Task's portable source. Landing checkpoints are tracked separately and the validated result stays on its device until published by Land. Base or review changes can require a fresh session. The Task stays Done while it waits for a decision or a slot. A landing Question keeps the Task available beyond its usual archive date until Land records the deployment. If a stack carries no commits naming the Task, the person identifies its work before Land can proceed.

## Invalidation conditions

If reviewed work routinely needs product changes to apply to its base, revisit which Tasks enter landing sessions and send those behavior changes through Work and Review. If Task naming no longer identifies commits reliably, revisit commit selection before automating further stacks.

## Validation

Local temporary repositories on WSL exercise conflict resolution, stacked cherry-picks, the PR body and a Question that stops and resumes landing using stub clients. Native Windows, macOS and live GitHub are unverified.
