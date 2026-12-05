---
title: ADR 0374 — Imported source heads respect memory deletions
description: A sync import refuses a source snapshot whose manifest names a memory id this workspace has deleted; a newer re-ingest with new chunk ids still publishes.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) — imported source heads check deletion records
- Related: [ADR 0081](0081-verifiable-redacted-source-snapshots.md) (snapshots), [source memory](../source-memory.md)

## Context

Deleting a memory removes its chunks and drops the source snapshot head as a side effect.
Paired sync can still send a head the peer holds for that source.
Publishing that head would make the deleted text readable again through `read_source`, even when the chunks stay deleted.

## Decision

When `source_snapshots.publish(..., imported=True)` runs, the import is refused and the local head is left unchanged when:

- any manifest chunk id is among this workspace's held memory deletions, including retained refusals ([ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md), [ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md)); or
- this workspace removed that `(project, source)` head (a deleted memory invalidates the archive) and the imported head's `updated_at` is at or before the removal's, so a differently redacted copy of the same archive cannot return.

A newer version of the source (re-ingested after the removal, with a later `updated_at`) still publishes and clears the removal.

The removed-source marker is written in the same SQLite `BEGIN IMMEDIATE` transaction as the head delete, and an import reads that marker in the same write transaction as its head insert, so a concurrent remove cannot slip between the check and the publish.

## Rejected alternatives

- **Tombstone snapshot heads as their own sync dataset.**
  Memory deletions already name the chunk ids in the manifest; checking them at import is enough without a second dataset.
- **Read `removed` on a separate connection before the publish write.**
  A concurrent remove can land between the check and the insert; serializing both under one IMMEDIATE lock closes that gap.

## Consequences

- Deleted text stays unread through `read_source` after a peer sync.
- A legitimate re-ingest on the peer after the deletion still arrives.
- Concurrent import and local remove of the same source cannot restore a head that the remove already invalidated.

## Invalidation conditions

- If snapshot manifests stop carrying chunk ids that match memory logical ids, then the check needs another key and the test below fails.

## Validation

On 2026-12-05, in WSL on Linux x64: `tests/test_sync_delta.py`'s `SnapshotDeletionTests` — an imported head whose manifest id was deleted here is refused; a differently redacted copy of the same source at or before the removal is refused; a newer re-ingest publishes.

Not verified: native Windows and macOS; mixed-release peer sync end-to-end.
