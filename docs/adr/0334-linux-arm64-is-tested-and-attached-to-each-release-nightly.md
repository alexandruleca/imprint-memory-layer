---
title: ADR 0334 — Linux arm64 is tested and attached to each release nightly
description: CI and the release build no longer run Linux arm64 under qemu; each night the newest stable release and prerelease without a Linux arm64 archive get one, tested, built, smoked and attached with its checksum.
---

- Status: Amended
- Date: 2026-12-02
- Amends: [ADR 0112](0112-ci-runs-on-the-owners-machines.md) — Linux arm64 jobs no longer run for pull requests and pushes; they run nightly for releases
- Amended by: [ADR 0505](0505-linux-arm64-nightlies-run-the-full-python-suite-on-native-linux.md) — the full Python suite runs on native Linux x64 and the runtime and packaging tests also run under arm64 emulation
- Related: [ADR 0333](0333-the-python-suite-runs-in-parallel-workers-in-ci.md) (the parallel suite), [ADR 0335](0335-releases-start-only-by-hand.md) (releases start by hand)

## Context

Linux arm64 runs under qemu-user on bedrock ([ADR 0112](0112-ci-runs-on-the-owners-machines.md)), several times slower than native, on the same host and CPU as the Ubuntu and Windows jobs.
CI's arm64 job took 59 to 80 minutes on 2026-11-29 and had a 150-minute limit; a release waited for the arm64 smoke of its archive (up to 90 minutes) before it could publish.
The arm64 archive itself is cross-built on x64 in minutes; only its tests and smoke need arm64.
On 2026-12-02 Alex asked for arm64 to run nightly instead, for each release that has no arm64 build yet, attaching its package to that release.

## Decision

- `ci.yml` (pushes and pull requests) runs no Linux arm64 job.
- `build-release.yml` builds, smokes and publishes every platform except Linux arm64.
- [`arm64-nightly.yml`](../../.github/workflows/arm64-nightly.yml) runs each night at 01:17 UTC and by hand. It takes the newest published stable release and the newest prerelease, the two the update channels install, and keeps those without `imprint-linux-arm64.tar.gz`; a manual run can name one tag instead.
- For each, [`arm64-release.yml`](../../.github/workflows/arm64-release.yml) checks out the release's tag and, on `imprint-arm64`, runs `go vet`, `go test` (with T-4rcdd's 20-minute cap) and the Python suite; on x64 it builds the dashboard, the arm64 desktop app and the archive as the release builds the others; on `imprint-arm64` it bootstraps the archive and runs its embeddings smoke.
- Only when the tests and the smoke pass does it upload the archive to the release and rewrite `SHA256SUMS` with the archive's line. A failure leaves the release without it, and the next night tries again.

## Rejected alternatives

- **Keep arm64 in CI and the release, made faster by the parallel suite.** Workers under qemu still share bedrock's CPU with the Ubuntu and Windows jobs of the same run, and the release would still wait for the arm64 smoke.
- **Keep publishing the cross-built arm64 archive in the release and only test it nightly.** Releases would carry an archive no test had passed on arm64; Alex chose to attach it only once it has been built and checked.

## Consequences

- A CI run on `dev` no longer occupies a qemu slot, and a release publishes without waiting for qemu.
- A new release has no Linux arm64 archive until the next night's run passes. Meanwhile an arm64 install's update finds no asset for its platform (`release … has no asset named imprint-linux-arm64.tar.gz`) and `install.sh` cannot install it on arm64; both work once it is attached.
- Linux arm64 regressions show up the night after a release rather than on the push that made them.
- Each night costs up to two qemu test-and-smoke runs, only when a release lacks the archive.
- The Docker image's arm64 build ([`image.yml`](../../.github/workflows/image.yml)) is unchanged.

## Invalidation conditions

- If arm64 installs need a release the day it is published, then attach the cross-built archive with the release and keep the nightly tests (the second rejected alternative), or make the updater fall back to the newest release that has its asset.
- If a nightly failure leaves the newest release without arm64 for more than two nights, then the failure gets a Task rather than waiting for the next release.

## Validation

- The release query, run through `gh`'s jq against the repository's releases on 2026-12-02, returned no tags (every release has the archive) and, asked about an asset no release has, `v0.67.0` and `v0.68.0-dev.2`.
- `make -n` shows `make all`/`make package` with the three-platform `PLATFORMS` building and packaging only those, and `make package-local PLAT=linux/arm64` with `VERSION` building the arm64 binary at that version and packaging it.
- The workflows parse as YAML. The first nightly or manual run of `arm64-nightly.yml` has not happened yet.
