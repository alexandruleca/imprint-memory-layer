---
title: ADR 0308 — Land waits for the remote base's CI
description: Land checks the current GitHub base against its push CI before advancing it and holds known failures until that base passes.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — a base-changing push requires the base CI gate
  - [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) — CI deferral has its own recovery policy and Needs you entry
- Related: [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) (approved pull requests), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) (Land), [ADR 0293](0293-dev-prereleases-are-published-on-demand.md) (manual prereleases), [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) (CI concurrency), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) (Dispatcher symptoms)

## Context

On 2026-11-30, two consecutive automated updates to Imprint's `dev` cancelled the first update's in-progress CI after 23 minutes (T-8qh61). ADR 0294 subsequently protected running CI on `dev` and `main`, and ADR 0293 made dev prereleases manual. GitHub can still replace a pending run, and Land can add another merge before the current base passes or even after it fails. Land owns both reviewed-task and approved-PR pushes.

## Decision

Before advancing a supported GitHub base, Land checks the newest `.github/workflows/ci.yml` run for a `push` on that branch at the freshly fetched commit. A successful current-head run lets Land continue. A definite failure holds automated pushes to that base, even after a timeout or restart. Land polls for a successful rerun or a green successor, including when its queue is empty. The Git update must descend from the fetched head and uses an exact lease to reject a competing update.

The wait and failure episode are device-local Dispatcher state keyed by GitHub repository and base branch. Background probes are bounded and deduplicated. A green answer is reused for up to 30 seconds before Land asks again. A missing, pending or cancelled result starts or continues an unknown wait. If Land has seen no failure, `dispatch.ci_wait_minutes` permits progress after the wait, with one timeout report for that head. A non-GitHub destination, missing workflow file or missing `gh` uses normal landing permissions and reports the unsupported check in Dispatcher status. A failed API call is an unknown verdict. A known failure survives loss of access to the check.

Each failure episode has one Needs you entry with the failing SHA, run link and automated base updates since the last known green result. Recovery removes the entry. The CI hold is independent of task events, merge conflicts, Git failures, PR-head publication, and session failure limits.

## Rejected alternatives

Relying on ADR 0294 alone preserves started runs, but it does not prevent Land from advancing a failed or unverified base. PR checks can describe a different SHA or workflow, including when Land creates a merge commit. Waiting for the Release workflow would couple the merge queue to prerelease builds, which begin after CI and can run longer.

## Consequences

Each base gets time for its own CI result. Direct and approved-PR landing share the same gate. A different workflow filename needs an explicit policy extension. Restarts reuse the observed wait and failure episode. Checks are device-local, so GitHub branch protection remains the mechanism for enforcing policy across writers. CI concurrency and release triggers stay as specified in ADRs 0293 and 0294.

## Invalidation conditions

If repositories need different required workflow names or several workflows, revisit workflow selection before expanding support. If a red hold must follow the person between devices, move the verdict and notification policy to a shared authority.

## Validation

Disposable Git remotes and mocked GitHub CLI exercise both landing paths, exact merge SHAs, competing updates, pending and stale verdicts, restart, timeout, failure deduplication and recovery in Needs you. Linux verification is recorded on T-8qh61. Live GitHub Actions, macOS and Windows were outside this run's validation.
