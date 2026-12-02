---
title: ADR 0321 — Branch tests yield to CI on dev and main and skip tips already there
description: Branch tests skip when their tip is already on origin/dev or origin/main, or when a CI run for those branches is queued; a hosted canceler on each push to dev or main cancels every active Branch tests run so ci.yml can take a trusted runner within minutes.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) — Branch tests skip or cancel when the tip has landed or when CI for `dev` or `main` is queued
- Related: [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [CI runners](../ci-runners.md)

## Context

`branch-tests.yml` and the Linux jobs of `ci.yml` both use the trusted `[self-hosted, linux, x64]` runners.
Imprint pushes a Task branch at Review ([ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)), which starts Branch tests; Land often merges that tip into `dev` before those tests finish or even start.
On 2026-12-01, four runners were busy with Branch tests of Task branches already on `dev`, and another Branch tests run was queued.
The CI run for `dev` at `a50bf57c` stayed queued from 22:31 UTC until a newer `dev` push replaced it at 23:04 UTC (33 minutes) without ever starting ([ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) keeps one running and one pending run per ref).
The manual `dev` prerelease waits for a green tip, so a tip that never gets a runner blocks release.
Leaving only landed and queued Branch tests cancelled still fails when every trusted runner is mid-suite on tips that have not landed: those jobs may run up to the Branch tests timeout (30 minutes), so CI can wait far longer than minutes.

## Decision

**Skip when the tip has landed.**
The Branch tests job asks GitHub whether `HEAD` is an ancestor of `origin/dev` or `origin/main`.
If it is, the job skips the suite and succeeds.

**Yield when CI for dev or main is waiting.**
If a `ci.yml` run for `dev` or `main` is queued for a runner, the Branch tests job skips the suite so that runner can go to CI.

**Cancel every active Branch tests run from a hosted job on each push to dev or main.**
`free-runners-for-ci.yml` runs on `ubuntu-latest` for every push to `dev` or `main`.
A push to those branches always starts `ci.yml`, so the canceler clears every queued and in-progress Branch tests run (and any whose tip is already an ancestor of the pushed commit), without waiting for the CI run row to appear.
Tips that still need a check re-run on their next branch push.
The canceler never queues on the trusted pool it frees.

The logic lives in `scripts/ci_branch_tests.py`, with `scripts/test-ci-branch-tests.py` covering the pure decisions, including the all-runners-busy case.

## Rejected alternatives

- **Reserve a trusted runner with a label only `ci.yml` uses.**
  That needs a Swarm stack split and a bedrock redeploy, and leaves a runner idle whenever CI for `dev` or `main` is quiet.
  Cancelling active Branch tests removes the observed waste without changing runner registration.
- **Cancel only landed tips and queued Branch tests; leave non-landed in-progress alone.**
  That keeps useful suite work for tips that have not landed, but when every trusted runner is busy on those suites CI still waits up to the Branch tests timeout, which violates the minutes bound that motivated this record.
- **Drop Branch tests entirely.**
  [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) kept the quick Python suite on purpose; this record only stops it from holding runners after the tip is on `dev` or `main` or while that CI waits.

## Consequences

- A CI run for `dev` or `main` no longer waits behind Branch tests of tips already on those branches, nor behind in-progress Branch tests of tips that have not landed.
- On each push to `dev` or `main`, every active Branch tests run yields; the next free trusted runner prefers CI.
- A Branch tests run that was cancelled starts again on the next push to that Task branch.
- The wait for CI on dev and main under Branch tests contention is bounded by the hosted canceler job and GitHub's cancel propagation, not by the Branch tests suite duration or Land's merge rate.

## Invalidation conditions

- If CI for `dev` or `main` still waits more than a few minutes behind Branch tests after cancels often enough to miss prerelease tips, then reserve a trusted runner for `ci.yml` or shorten the canceler path further.
- If cancelling in-progress Branch tests too often leaves Task branches without a finished suite before Review lands, then re-queue a single Branch tests run after CI on dev or main starts, or reserve capacity after all.
- If GitHub adds workflow-wide job priority across workflows, prefer that to cancelling Branch tests.

## Validation

- `python3 scripts/test-ci-branch-tests.py` passes on this branch (landed / yield skip rules, which runs to cancel, and the all-runners-busy case).
- Workflow YAML for `branch-tests.yml` and `free-runners-for-ci.yml` is in the tree; the first push to `dev` or `main` after merge exercises the canceler and gate against live GitHub APIs.
