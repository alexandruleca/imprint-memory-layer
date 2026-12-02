---
title: ADR 0293 — Dev prereleases are published on demand
description: The Release workflow runs on pushes to main only; a dev prerelease comes from a manual run on dev once CI has passed there.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0066](0066-dev-prereleases-from-the-dev-branch.md) — dev pushes no longer publish prereleases by themselves
- Amended by:
  - [ADR 0335](0335-releases-start-only-by-hand.md) — `release.yml` no longer runs on pushes to `main`; stable releases are started by hand like dev prereleases
- Related: [ADR 0014](0014-main-only-release-packaging.md), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [building and releases](../building.md#release-workflow), [installation](../installation.md#install-a-specific-version-or-channel)

## Context

[ADR 0066](0066-dev-prereleases-from-the-dev-branch.md) made every releasable push to `dev` publish a `vX.Y.Z-dev.N` prerelease. Each run waits for CI on its commit, then builds every platform's installers on the owner's runners.

Since the Dispatcher's Deploy role merges reviewed Tasks into `dev` ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)), `dev` takes a push every few minutes. On 2026-11-30 and 12-01, both CI and Release cancelled their own runs on every new dev push (`cancel-in-progress` on dev). Release runs queued behind CI and took runner time from it, and `dev` had no finished Release for hours. On 2026-12-01 the owner asked to "remove auto releases for dev and move them to being manually run to speed things up".

## Decision

`release.yml` runs on pushes to `main` only. `main` keeps publishing a stable release on every releasable push.

A dev prerelease comes from the workflow's manual dispatch on the dev ref: `gh workflow run release.yml --ref dev`, or Actions → Release → Run workflow on `dev`. It goes through the same jobs, version selection (`vX.Y.Z-dev.N`), packaging, native checks and publication as before, with the optional `bump` input. Run it once CI has passed on that dev commit: a manual dispatch is not gated on CI, as before. A newer manual dev run still supersedes a dev build in progress.

## Rejected alternatives

- **Keep automatic dev releases and batch them** (for example a nightly schedule). That still spends runner time when nobody installs the build, and schedules release commits nobody chose.
- **Gate dev releases on Deploy being idle.** That ties the release pipeline to the Dispatcher's state and still builds commits nobody asked for.
- **Stop cancelling dev Release runs.** Every dev push would then build a full release, which costs more runner time, not less.

## Consequences

- Runner time on `dev` goes to CI. A dev prerelease exists only when the owner asks for one, so `imprint update --dev` and the dashboard's dev channel see a new build only after a manual run.
- The Dispatcher and the dev channel no longer meet automatically: tonight's fixes reach a device only after a manual dev release and an update on that device.
- `main` is unchanged, and so are Image and Pages, which follow main's releases only.

## Invalidation conditions

Revisit if `dev` pushes become rare again (no Deploy role in use), so that automatic prereleases cost little. Revisit too if a device needs every dev commit as an installable build, for example an automated test fleet on the dev channel.

## Validation

- `release.yml`'s `on.push.branches` is `[main]`, and its `workflow_dispatch` (with the `bump` input) is unchanged.
- `docs/building.md`, `docs/installation.md` and `README.md` describe dev prereleases as built on demand, with the command.
- `tests/test_adr_records.py` passes with this record and the index.
