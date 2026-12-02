---
title: ADR 0273 — Branches run a quick Python test, and the full CI runs on dev, main and pull requests
description: A push to any branch but dev and main runs only the Python suite once on a trusted Linux runner, with no dashboard build, native matrix, installers or smoke; ci.yml's full matrix runs for pushes to dev and main and for pull requests into them.
---

- Status: Amended
- Date: 2026-11-30
- Amended by:
  - [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) — pushes to dev and main no longer cancel a CI run in progress
  - [ADR 0323](0323-branch-tests-yield-to-ci-on-dev-and-main-and-skip-landed-tips.md) — Branch tests skip or cancel when the tip has landed or when CI for `dev` or `main` needs a runner, including in-progress runs
- Related: [ADR 0112](0112-ci-runs-on-the-owners-machines.md) (CI runs on the owner's machines), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Imprint pushes Task branches), [ADR 0115](0115-apple-silicon-jobs-run-in-disposable-tart-vms.md) (the macOS jobs)

## Context

`ci.yml` ran on every push to any branch. Since [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), Imprint pushes each Task's branch when it reaches Review, and the Dispatcher's sessions produce many of them. Each push started the whole matrix:

- the dashboard build;
- native jobs on Linux x64, Linux arm64 under emulation, Windows and the macOS laptop;
- the frontend and workflow checks.

On 2026-11-30 the owner cancelled every running workflow and asked: "we shouldn't run CI for branches, we should have a shorter simpler test no builds".

## Decision

**Branches get the quick test.** A push to any branch but dev and main runs `branch-tests.yml`. It installs the locked dependencies and runs the Python suite once, on the trusted `self-hosted, linux, x64` runners. It has no dashboard build, no Go build, no native matrix, no installers and no smoke. Only people with write access push branches to the repository, so the trusted runners may take it ([ADR 0112](0112-ci-runs-on-the-owners-machines.md)).

**The full CI runs where work lands.** `ci.yml` runs for pushes to dev and main, for pull requests into them, and on demand. The Release workflow already ran only for dev and main.

## Rejected alternatives

- **No CI at all for branches.** The owner first said not to run CI for branches, then asked for "a shorter simpler test". The Python suite is the check that catches most regressions in a Task's work, at a fraction of the matrix's cost.
- **Keep the matrix, but path-filter it.** Most Task branches touch Python under `imprint/`, which the native jobs test anyway, so a path filter would rarely skip them.

## Consequences

- A Task branch costs one Linux job instead of the matrix. Windows, macOS, arm64 and dashboard problems surface when the work reaches dev, or a pull request.
- Go code and the Electron and extension tests are not checked on branches.

## Invalidation conditions

- If dev's CI often fails on platform problems that a branch could have caught, then add the failing platform's job to `branch-tests.yml`.
- If Task branches start touching Go or the dashboard often, then add `go test` or a TypeScript check to the quick test.

## Validation

- Both workflow files parse as YAML with the intended triggers: `ci.yml` on push to main and dev, pull requests into them and manual runs; `branch-tests.yml` on push to any other branch.
- Not yet run on GitHub. The next branch push is its first run.
