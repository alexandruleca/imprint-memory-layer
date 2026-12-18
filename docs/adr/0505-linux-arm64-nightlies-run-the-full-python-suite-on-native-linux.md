---
title: ADR 0505 — Linux arm64 nightlies run the full Python suite on native Linux
description: Every Linux arm64 archive requires the full tagged Python suite on Linux x64 and Go, runtime, packaging and archive checks under arm64 emulation.
---

- Status: Accepted
- Date: 2026-12-18
- Amends: [ADR 0334](0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md) — where the release tag's Python tests run
- Related: [ADR 0333](0333-the-python-suite-runs-in-parallel-workers-in-ci.md), [ADR 0341](0341-bedrock-runs-one-ci-runner-per-lane.md), [CI runners](../ci-runners.md)

## Context

The Linux arm64 archives built and passed their smoke tests on [December 16](https://github.com/alexandruleca/istaryo/actions/runs/49796284376) and [December 17](https://github.com/alexandruleca/istaryo/actions/runs/49999692031), but neither night's releases received them.
On the four-CPU qemu runner, eight Python workers finished 4,204 tests in 82.9 minutes for `v0.78.0` and 5,015 in 119.1 minutes for `v0.79.0-dev.1`.
Both runs failed individual deadlines, including a 30-second subprocess import and a Live link request for a large transcript.
The workflow checks out the released tag, so changes to tests on a branch cannot repair these releases.

## Decision

For each selected tag, [`arm64-release.yml`](../../.github/workflows/arm64-release.yml) requires both entries of its test matrix and the separate archive smoke to pass before uploading the archive and checksum.

- Native Linux x64 runs the tag's complete Python suite, including its timing checks.
- Emulated Linux arm64 runs `go vet`, the full Go tests and focused Python tests for audio decoding and ingestion, downloads, llama.cpp, OCR, ONNX Runtime and release validation.
  Tags that have the platform profile and installer command tests run those too.
  Two Python workers share the four-CPU slot and leave room for their subprocesses.
- Both jobs build the CLI and install and check the tag's locked Python dependencies.
  Tags predating the parallel runner use `unittest` directly.
- The smoke still bootstraps the extracted archive and exercises the packaged runtime, including native Qdrant and semantic retrieval, on emulated arm64.

## Rejected alternatives

- **Extend the worker deadline again.** The 120-minute allowance already let every worker report on both tags.
  A worker deadline cannot extend a test's own subprocess or request timeout.
- **Reduce parallelism alone.** A single worker still hit the import deadline under local emulation.
- **Rely on earlier push CI for the full suite.** A release can be built by hand independently of CI, so the exact tag needs its own check.

## Consequences

Each missing archive uses one additional job on the shared Linux x64 runner.
Python tests outside the focused set can miss arm64-specific bugs even when they pass on native x64.
New platform-dependent runtime tests should join the arm64 set.

## Invalidation conditions

- If a native Linux arm64 runner becomes available, run the full tagged suite there and remove the extra x64 job.
- If an arm64 regression escapes the focused tests and smoke, extend those checks to reproduce it before the next release.

## Validation

On Linux x64, the large transcript test from `v0.79.0-dev.1` passed natively and reproduced the nightly's `LinkError` under qemu-user with half a CPU, the average share of eight busy workers on four CPUs.
The same emulated test passed with four CPUs available.
[`tests/test_ci_arm64.py`](../../tests/test_ci_arm64.py) runs the workflow's Python step against a disposable checkout, including a tag without the parallel runner, and checks that failures on either architecture propagate.

On Linux x64 in WSL, the full suites completed without failures for `v0.79.0` (5,046 tests in 10.5 minutes) and `v0.79.0-dev.1` (5,015 in 12.6 minutes), each with 35 skips.
Under local arm64 emulation with the release's Python base image, `v0.79.0` passed all 116 selected tests in 8.2 minutes.
The prerelease finished in 11.9 minutes with one skip, the installer test, which passed separately after adding `rsync` to the disposable environment.
The fallback for tags without the parallel runner passed 74 selected tests on `v0.67.0` using x64 Python.
The changed workflow has not run on bedrock or native Linux arm64 and no release assets were uploaded during local validation.
