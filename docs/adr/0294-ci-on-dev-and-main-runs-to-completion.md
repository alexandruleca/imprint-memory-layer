---
title: ADR 0294 — CI on dev and main runs to completion
description: A push to dev or main no longer cancels the CI run in progress; GitHub's one-pending rule keeps the queue at one, and a pull request's newer push still cancels its older run.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) — pushes to dev and main no longer cancel a CI run in progress
- Related: [ADR 0293](0293-dev-prereleases-are-published-on-demand.md), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [building and releases](../building.md)

## Context

`ci.yml` used `cancel-in-progress: true` for every group, so each push to `dev` cancelled the run in progress. A full run takes about 25 minutes on the owner's runners. With the Dispatcher's Deploy merging into `dev` every few minutes, almost every run was cancelled before it finished. On 2026-11-30 and 12-01, `dev` went hours without a finished CI verdict, and a broken merge would have gone unseen.

With [ADR 0293](0293-dev-prereleases-are-published-on-demand.md), dev pushes no longer start Release builds, which frees runner time. On 2026-12-01 the owner asked to make CI on `dev` stop cancelling itself rather than wait for it.

## Decision

The CI concurrency group stays per branch, and `cancel-in-progress` is true only for `pull_request` events. Pushes to `dev` and `main`, and a manual `workflow_dispatch`, never cancel the run in progress; a pull request's newer push still cancels its older run.

That protects a run after it has started. GitHub still keeps at most one running and one pending run per concurrency group, and a newer push replaces the pending run. So on `dev` the run in progress finishes, and the next run tests the newest commit. Each finished run is a verdict on everything merged up to its commit. The queue never grows beyond one waiting run.

## Rejected alternatives

- **Keep cancelling and have Deploy wait for CI between merges** (T-8qh61's design). This still helps as a brake on a red base, but without finished runs there is nothing to wait for. Finishing runs comes first.
- **Never cancel anywhere.** A pull request's superseded runs would then use the runners for nothing.
- **Run CI only on a schedule for dev.** Verdicts would come hours after a merge, too late for the next one.

## Consequences

- `dev` gets a finished CI verdict about every run's length, covering the merges since the previous one. A failure names a range of merges, not a single commit, so finding the culprit may need a bisect.
- Commits whose pending run was replaced get no run of their own. That is accepted: the next finished run covers them.
- Main's release gate (`release.yml` waits for CI on the pushed commit) no longer fails because a newer main push cancelled a *started* CI run for that commit. A pending CI run can still be replaced: with A running, B pending and C arriving, B's run is cancelled, and release for B fails on that cancelled conclusion until CI is rerun for B.
- Runner use on `dev` rises from cancelled fragments to one full run at a time.

## Invalidation conditions

Revisit if runner capacity no longer absorbs one full run at a time on `dev` alongside pull requests, or if `dev` merges become rare enough that cancelling costs nothing.

## Validation

- `ci.yml`'s `concurrency.cancel-in-progress` is true only for `pull_request` events (`github.event_name == 'pull_request'`), so a push to `dev` or `main` never cancels the run in progress.
- `docs/building.md` explains the one-running, one-pending behaviour.
- `tests/test_ci_concurrency.py` parses the workflow and checks that expression; `tests/test_adr_records.py` passes with this record and the index.
