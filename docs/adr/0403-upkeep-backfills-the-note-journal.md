---
title: ADR 0403 — Upkeep backfills the note journal
description: A resumable upkeep pass backs up pre-upgrade notes from the live collection without embedding them.
---

- Status: Accepted
- Date: 2026-12-06
- Amends: [ADR 0399](0399-stored-notes-are-journaled-outside-qdrant.md) — recovery coverage for pre-upgrade notes
- Related: [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md)

## Context

ADR 0399 protects new writes and notes written again after upgrading.
A note that remains only in the pre-upgrade collection can still be lost when that collection is damaged (T-dsbs1, evaluation E1).

## Decision

A versioned upkeep step scans each workspace in pages of at most 200 points and saves the cursor in the existing upkeep ledger.
Local collection folders and write history identify existing managed stores without starting Qdrant on a fresh install.
An explicitly external Qdrant server is also eligible.
It adds missing journal rows for live notes and leaves the collection and its vectors alone.
Before inserting, it applies the current redaction policy, re-reads the candidates under the workspace write guard and journal transaction, and checks current purge exclusions.
A note deleted or replaced between discovery and the guarded read cannot be journaled from the earlier payload.
When redaction changes a note's content, the journal retains the original ID as its lookup key and records the redacted content's ID in the payload for restore.
A collection folder Qdrant did not load fails the step, and the run reports it, unless the folder never held a point.
A folder whose creation stopped that early has no note to back up, so the step is done there, and the next write sets the folder aside.

## Rejected alternatives

- **Wait for each note to be written again.** Old notes can remain unprotected indefinitely.
- **Rewrite and embed the collection on upgrade.** The recovery journal needs only the payload, and the existing upkeep slot can backfill it without rewriting vectors.

## Consequences

Pre-upgrade notes are protected once their page completes.
The next idle run resumes after the last committed page, and repeating a write leaves existing journal rows in place.
`imprint upkeep` can run the pass immediately, and `--dry-run` leaves the journal and cursor alone.
An unhealthy collection cannot be backfilled until Qdrant can serve it.

## Invalidation conditions

If upgrade testing shows that a deleted or superseded note reappears after recovery, reopen the guarded revalidation and ID policy.
If the backfill regularly outlasts idle windows on large workspaces, revisit the page size and redaction cost.

## Validation

On Linux, the isolated upgrade regression pauses and resumes upkeep with embedding calls disabled, deletes the disposable collection, and restores eligible notes from the journal.
A second regression deletes one note and runs scrub on another between redaction and journaling.
Native Windows and macOS and throughput against a large live collection remain unverified.
