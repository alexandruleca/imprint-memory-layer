---
title: ADR 0405 — Reindex Apple Silicon workspaces in place
description: Use a resumable queue job to replace compatibility-matched GGUF vectors without rebuilding memories from sources.
---

- Status: Accepted
- Date: 2026-12-11
- Scope: Managed local Qdrant collections with a matching versioned Qwen GGUF profile on Apple Silicon
- Amends: [ADR 0010](0010-qwen-defaults-and-explicit-reindex.md) — the Apple Silicon MLX upgrade path
- Related: [ADR 0404](0404-apple-silicon-models-run-on-mlx.md)

## Context

MLX's Qwen Safetensors produce a different embedding profile.
A workspace can contain manually stored memories and memories whose original sources are gone.
Re-ingesting source files alone would miss those records.

## Decision

The dashboard schedules one visible queue job per eligible workspace.
The job holds the queue lock, gates the collection under a migration identity, reads stored content and replaces only the named dense vector.
It persists the scroll cursor after each acknowledged batch and publishes the new embedding identity after the last batch.
The same workspace, point IDs and payloads survive the upgrade.

## Rejected alternatives

Rebuilding into a new workspace from the original sources risks omitting memories that no longer have an accessible source and requires replacing the workspace.

## Consequences

Semantic access to an affected collection pauses until its migration finishes.
Queue retry and the next dashboard startup resume a stopped migration from its saved cursor.
Qdrant payloads, and data in the workspace's other stores, stay in place.
Custom, unversioned, and externally managed collections stay outside automatic migration.
Old and new embeddings have different compatibility identities for precomputed vectors and snapshots.

## Invalidation conditions

If a supported workspace can change outside the queue while reindexing, or the database can no longer checkpoint acknowledged writes, reopen the migration design before enabling migration for that workspace.

## Validation

The regression test and a disposable Linux Qdrant v1.17.1 run interrupted migration after an acknowledged batch and verified that retry preserved IDs and payloads.
Native macOS execution remains unverified.
