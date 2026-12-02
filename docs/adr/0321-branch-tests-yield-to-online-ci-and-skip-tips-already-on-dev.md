---
title: ADR 0321 — Branch tests yield to CI on dev and main and skip tips already there
description: Branch tests skip when their tip is already on origin/dev or origin/main, or when a CI run for those branches is queued; a hosted canceler on each push to dev or main cancels those obsolete and queued runs so ci.yml can take a trusted runner.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) — Branch tests skip or cancel when the tip has landed or when CI for dev or main is queued
- Related: [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [CI runners](../ci-runners.md)

## Context

`branch-tests.yml` and the Linux jobs of `ci.yml` both use the trusted `[self-hosted, linux, x64]` runners.
Imprint pushes a Task branch at Review ([ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md)), which starts Branch tests; Land often merges that tip into `dev` before those tests finish or even start.
On 2026-12-01, four runners were busy with Branch tests of Task branches already on `dev`, and another Branch tests run was queued.
The CI run for `dev` at `a50bf57c` stayed queued from 22:31 UTC until a newer `dev` push replaced it at 23:04 UTC (33 minutes) without ever starting ([ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) keeps one running and one pending run per ref).
The manual `dev` prerelease waits for a green tip, so a tip that never gets a runner blocks release.

## Decision

**Skip when the tip has landed.**
The Branch tests job asks GitHub whether `HEAD` is an ancestor of `origin/dev` or `origin/main`.
If it is, the job skips the suite and succeeds.

**Yield when CI for dev or main is waiting.**
If a `ci.yml` run for `dev` or `main` is queued for a runner, the Branch tests job skips the suite so that runner can go to CI.

**Cancel from a hosted job on each push to dev or main.**
`free-runners-for-ci.yml` runs on `ubuntu-latest` for every push to `dev` or `main`.
A push to those branches always starts `ci.yml`, so the canceler clears every *queued* Branch tests run and every Branch tests run whose tip is already an ancestor of the pushed commit, without waiting for the CI run row to appear.
In-progress Branch tests whose tip is not yet on `dev` or `main` keep running.
The canceler never queues on the trusted pool it frees.

The logic lives in `scripts/ci_branch_tests.py`, with `scripts/test-ci-branch-tests.py` covering the pure decisions.

## Rejected alternatives

- **Reserve a trusted runner with a label only `ci.yml` uses.**
  That needs a Swarm stack split and a bedrock redeploy, and leaves a runner idle whenever CI for dev or main is quiet.
  Skipping and cancelling remove the observed waste without changing runner registration.
- **Cancel every in-progress Branch tests run when CI is queued.**
  That throws away suite work for tips that have not landed and still need a check.
  Only landed tips and queued runs (which have not started) are cancelled for yield.
- **Drop Branch tests entirely.**
  [ADR 0273](0273-branches-run-a-quick-python-test-and-the-full-ci-runs-on-dev-main-and-pull-requests.md) kept the quick Python suite on purpose; this record only stops it from holding runners after the tip is on dev or main or while that CI waits.

## Consequences

- A CI run for `dev` or `main` no longer waits behind Branch tests of tips already on those branches.
- Queued Branch tests give way on each push to `dev` or `main`; the next free trusted runner prefers CI.
- A Branch tests run that was cancelled while queued starts again on the next push to that Task branch.
- In-progress Branch tests for tips not yet on `dev` or `main` can still occupy every trusted runner until one finishes; the wait is then bounded by one quick suite, not by Land's merge rate.

## Invalidation conditions

- If CI for `dev` or `main` still waits more than a few minutes behind non-landed Branch tests often enough to miss prerelease tips, then reserve a trusted runner for `ci.yml` or shorten the Branch tests suite further.
- If GitHub adds workflow-wide job priority across workflows, prefer that to cancelling queued Branch tests.

## Validation

- `python3 scripts/test-ci-branch-tests.py` passes on this branch (landed / yield skip rules and which runs to cancel).
- Workflow YAML for `branch-tests.yml` and `free-runners-for-ci.yml` is in the tree; the first push to `dev` or `main` after merge exercises the canceler and gate against live GitHub APIs (not run in this session: no valid `gh` token in the sandbox).
