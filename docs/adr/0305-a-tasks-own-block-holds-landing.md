---
title: ADR 0305 — A Task’s own block holds landing
description: Land waits for a Task's own block to clear before merging reviewed work or an approved pull request.
---

- Status: Accepted
- Date: 2026-12-01
- Amends: [ADR 0282](0282-deploy-waits-for-a-tasks-blockers-to-land.md) — a Task’s own block also holds landing
- Related: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md)

## Context

A Task can acquire a Blocked mark or an open Question after passing review. Work and Review already respect the mark. On the base for T-r92wy, Land skipped blocked Tasks during selection but omitted their reason from the waiting list. An approved pull request selected before a block could still merge. The person confirmed that blocking a Task should hold its merge.

## Decision

Land holds a Task while it has a Blocked mark, including an open Question. The same rule applies to Deploy and the Shepherd’s approved pull requests, now both handled by Land. Selection checks the block before checking Blockers, earlier refusals, or pull requests. Land reads the current block again after fetching and before proceeding with the merge.

For a reviewed Done Task, the Dispatcher strip and `imprint tasks dispatch status` show `blocked: <reason>` under Waiting to land. The hold itself creates no run, comment, or Needs-you entry and consumes no failure budget.

## Rejected alternatives

Keeping the hold limited to linked Blockers would require moving a Task out of Done to stop its merge. Blocking a reviewed Task directly lets it keep the review outcome while it waits.

## Consequences

Clearing the mark or answering the Question makes the Task eligible on the next pass, subject to the existing landing checks. A Task already listed in Needs you under the existing Question or landing rules keeps that visibility.

## Invalidation conditions

If Land starts merging several Tasks together, it must check each Task’s own block before including its work in the merge.

## Validation

Five targeted Deploy and Shepherd regression tests passed on Linux with Python 3.12 and disposable git remotes. They cover plain blocks and Questions on reviewed Done Tasks and approved pull requests in Done and Review, the CLI wait text, and blocks set during fetch or approval refresh. The ADR checks, dashboard TypeScript check, and lint on the Dispatcher strip also passed.

Live GitHub merges and native Windows and macOS execution were not exercised.
