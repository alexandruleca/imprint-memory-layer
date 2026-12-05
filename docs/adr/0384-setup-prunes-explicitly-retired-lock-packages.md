---
title: ADR 0384 — Setup prunes explicitly retired lock packages
description: Setup uses a release-maintained list and installed metadata to remove retired packages from Imprint's runtime while preserving requirements and extras.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0354](0354-the-legacy-chonkie-chunking-helpers-are-removed.md) — upgrades remove the retired chunker packages when they are unused
- Related: [ADR 0084](0084-setup-frees-the-runtime-before-replacing-its-files.md) (runtime lock), [installation](../installation.md)

## Context

Setup installs requirements into the existing virtual environment, so removing a dependency from a lock affects fresh installs but leaves previous copies installed.
[ADR 0354](0354-the-legacy-chonkie-chunking-helpers-are-removed.md) removed the old chunking dependencies from the base lock, and T-hwb0j records that they still occupy space after an upgrade.

## Decision

After provisioning the core runtime and enabled tools, setup finds installed distributions listed as retired by a release.
The initial list comprises the distributions removed from the base lock by ADR 0354.
Setup preserves any candidate named by a shipped requirements file or required, directly or indirectly, by a retained distribution. Dependencies declared for extras count because installed metadata does not record which extras were selected.
Setup passes the remainder to its existing runtime-locked package removal and install-local cache cleanup.

## Rejected alternatives

- Synchronizing the entire environment to the locks would also remove optional tools and packages installed independently of the locks.
- Keeping the retired packages uses disk space indefinitely on upgrades.

## Consequences

The list makes each retirement explicit. New dependencies do not become removal candidates merely because a lock changed.
Shared dependencies such as Jinja2 stay while any shipped requirement names them.
If another installed distribution declares an optional dependency on a retired package, setup preserves it even when the extra is inactive.
Rolling back can reinstall packages from that release's requirements.

## Invalidation conditions

If setup gains a complete inventory of all installation-owned packages and optional tool requirements, reconsider an explicit retirement list in favor of reconciling that inventory.
If supported tools need a candidate that they do not declare, remove it from the retirement list or add it to the relevant requirements before enabling removal.

## Validation

On Linux x64, the metadata fixtures in `tests/test_onnx_runtime.py` cover removing retired packages, preserving shipped and optional dependencies, and an already-clean environment. The Go command package tests pass. A disposable Linux venv verified that the retirement command selects an unused distribution for pip removal, excludes one required by an extra, and returns no candidates on a repeat.
Native Windows and macOS setup and full release upgrades were not run.
