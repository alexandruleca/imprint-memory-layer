---
title: ADR 0335 — Releases start only by hand
description: The Release workflow runs only when someone starts it, on main for a stable release or on dev for a prerelease; a push to main no longer publishes.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0293](0293-dev-prereleases-are-published-on-demand.md) — `release.yml` no longer runs on pushes to `main`; stable releases are started by hand like dev prereleases
- Related: [ADR 0066](0066-dev-prereleases-from-the-dev-branch.md) (dev prereleases), [ADR 0332](0332-mend-offers-the-person-a-prerelease-when-landed-work-waits-for-a-release.md) (Mend starts a release at the person's yes), [ADR 0334](0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md) (arm64 is attached nightly)

## Context

After [ADR 0293](0293-dev-prereleases-are-published-on-demand.md), dev prereleases came from a manual run, but every push to `main` still published a stable release once CI passed, through a `ci` job that waited for CI on that commit.
On 2026-12-02 Alex asked for both to stay manual: a release is a decision to update every installation, not a side effect of merging.

## Decision

`release.yml` has one trigger, `workflow_dispatch`: `gh workflow run release.yml --ref main` publishes a stable release, `--ref dev` a prerelease of the next stable version, both through the same build.
The `ci` job that waited for CI on a pushed commit is removed; whoever starts a release checks that CI passed on the commit first, as for dev prereleases since [ADR 0293](0293-dev-prereleases-are-published-on-demand.md).
Versioning, the dev-commit-on-main skip and everything after `analyze` are unchanged.

## Rejected alternatives

- **Keep the CI wait for manual runs.** CI runs on `dev` are often cancelled by hand while newer commits wait, so a gate on the newest run of a commit would refuse commits whose CI passed in a rerun or never ran to the end; [ADR 0293](0293-dev-prereleases-are-published-on-demand.md) already left manual runs ungated (T-zqnmh).

## Consequences

- Merging to `main` publishes nothing; the Pages deploy and the Docker image, which follow a completed Release on `main`, run after a manual stable release as before.
- A stable release can be started on a commit whose CI failed; the person or agent who starts it must check CI first.
- Mend's offer to start a release ([ADR 0332](0332-mend-offers-the-person-a-prerelease-when-landed-work-waits-for-a-release.md)) already starts the workflow by hand.

## Invalidation conditions

- If a release goes out from a commit whose CI failed, then add a check to `analyze` that the commit's newest completed CI run passed.

## Validation

`release.yml` parses as YAML with `workflow_dispatch` as its only trigger and `analyze` as its first job. No release has been started from it yet.
