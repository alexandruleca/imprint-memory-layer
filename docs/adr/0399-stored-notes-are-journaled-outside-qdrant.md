---
title: ADR 0399 — Stored notes are journaled outside Qdrant
description: Every note written straight to the collection is also kept in a per-workspace SQLite journal beside the Board; deletes, scrubs and moves keep it in step; imprint restore --notes re-embeds what Qdrant lacks.
---

- Status: Amended
- Date: 2026-12-05
- Amended by: [ADR 0403](0403-upkeep-backfills-the-note-journal.md) — recovery coverage for pre-upgrade notes
- Related: [ADR 0081](0081-verifiable-redacted-source-snapshots.md), [ADR 0197](0197-restore-writes-indexed-files-back-from-their-snapshots.md), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md), [docs/evaluation/reliability.md](../evaluation/reliability.md#corrupted-index)

## Context

Notes stored with `store` (and anything else written straight to Qdrant without a `source_format` snapshot) lived only in the collection.
The corrupted-index experiment (`evals/reliability` exp5) damaged the storage seven ways: four of them lost every stored note, while `imprint restore` brought every ingested file back from source snapshots outside Qdrant.
A paired device's copy was the notes' only other copy.
`imprint doctor` can name some of the damage only when it has a record of what should be there.
Alex chose a per-workspace journal over scheduled Qdrant collection snapshots (T-fsmp5).

## Decision

Each workspace keeps a SQLite journal of its stored notes at `data/notes.sqlite3` (or `data/notes_<workspace>.sqlite3`), beside the Board.
A note is a point whose payload has no top-level `source_format`; file chunks keep using source snapshots (ADR 0081) and are not journaled.

- For a write, Qdrant accepts the note before the journal records its payload
  and embedding identity. If the journal write fails, the operation reports
  the failure. A repeated store or sync receives the existing Qdrant payload
  and repairs its journal row without embedding it again.
- Snapshot import rebuilds the journal from the imported collection after
  scrub. Journal rows that the snapshot replaced are removed.
- Delete, scrub, moves, purge, the retirement of a less redacted stored version and the pruning of a replaced source's obsolete chunks remove old journal rows before deleting the corresponding Qdrant points, so a failed deletion can be retried from the Qdrant metadata.
  Each holds the policy write guard across both, so a snapshot-import rebuild cannot journal the old note between them (T-91emv).
  Source replacement takes the guard for at most 256 points at a time, as purge does, because a store waits only 10 seconds for it (T-hqrzn).
  An operation that fails after the journal removal can temporarily leave the old point in Qdrant.
  SQLite overwrites removed record bytes and truncates its WAL.
  A busy truncate after COMMIT is retried briefly and then left for a later truncate, so overlapping forgets never raise after the journal row is gone and strand the Qdrant delete.
- Snapshot-import rebuild reads before it locks. Without a lock it notes when
  each journal row was written, lists the imported collection's note IDs and
  reads those notes in full by ID. It then takes the policy write guard, which
  stores, deletes, restore and migrate hold across their Qdrant and journal
  writes, and the journal's writer lock. Under both it asks Qdrant only which
  of those notes, and of the journal's, still exist and when each was last
  classified. It reads in full again the notes that are new since the first
  read, were classified since or whose journal row was written since. In one
  transaction, which a failed read rolls back, it deletes the rows of notes
  that are gone or purge-excluded and rewrites only rows whose payload or
  embedding identity differs. A store or delete that overlaps the import
  therefore finishes before that check or waits for it: a note deleted
  meanwhile is not journaled again, a note stored meanwhile keeps its row, and
  a classification made meanwhile is kept. Fields that writers change in
  Qdrant without the journal, such as tagging's pending marks, are copied as
  the first read saw them; the journal does not follow those fields at other
  times either. Stores and deletes wait only for that check and the rows it
  changes (T-f4jqh). Policy reads take no write lock, so they never wait for
  the guard.
- Classification updates (`set_classifications`, sync retag) patch the journaled payload so a restore does not revive stale tags.
- A received source snapshot that names a stored note as one of its chunks gives that point a `source_format`. The note's journal row is removed in the same guarded step (T-91emv).
  Indexing a file again does the same for a legacy chunk upkeep journaled that the new version keeps under the same ID: its row goes before the chunk gains the snapshot's fields, under the guard (T-hqrzn).
- Wipe and workspace delete remove the journal with the other per-workspace SQLite stores.
- The journal is local. Sync already carries notes as the `memories` dataset; a peer journals what it receives.
- `imprint restore --notes` (preview by default; `--apply` takes the ingest lock) re-embeds journal rows the collection lacks whose embedding identity matches this device. It applies the current redaction policy before embedding. It refuses when the collection folder is damaged and unloaded (`CollectionUnavailableError`), naming stopping Qdrant, setting the folder aside under `data/qdrant_set_aside`, and re-running `--notes --apply`. A Qdrant server error points to `data/qdrant.log` and an authentication error to `IMPRINT_QDRANT_API_KEY` and `data/qdrant.key`, never to setting the folder aside. It skips rows for a different embedding identity, and forgets purge-excluded journal rows, counted in its preview and its result, so eligible neighbours still restore.

## Rejected alternatives

- **Scheduled Qdrant collection snapshots (last N).** Restore would use Qdrant's snapshot recovery. Notes stored since the last snapshot would be lost, and disk would grow about the collection's size (861 MiB at 100k). Rejected: Alex chose no note lost, and the journal is far smaller than a full collection copy.
- **Both a journal and collection snapshots.** Extra disk and two restore paths for the same guarantee. Rejected until a measured need appears.
- **Neither: paired devices' copies are the backup, and the docs say so.** A device with no paired peer has no other copy, and in the corrupted-index experiment four of seven kinds of damage lost every note while ingested files came back from their snapshots. Rejected: Alex chose no note lost on the device itself.
- **Syncing the journal as its own dataset** (not among the options Alex was offered; weighed while designing). Sync already moves notes; a second copy would need its own delete/scrub rules. Rejected: journal locally after each write, including sync imports.

## Consequences

- After index damage that leaves or recreates an empty collection, `imprint restore --notes --apply` brings every journaled note back.
- A deleted or scrubbed note leaves no recoverable journal row; scrub keeps only the most-redacted version (ADR 0060).
- Notes already present at upgrade are only protected once written or journaled on retry.
  A resumable backfill is tracked in T-dsbs1.
- Disk grows with note payload text. File chunks stay on the snapshot path.
- Operators must run `--notes` separately from file restore; combining them would mix a read-only snapshot write with a Qdrant write under the ingest lock.

## Invalidation conditions

- If the journal and the collection diverge in production (notes present in one and not the other after ordinary writes), then the write hooks need a single transactional boundary or a repair command.
- If embedding identity changes require re-embedding the journal in place, then restore's skip-on-mismatch needs a documented migration.
- If disk for the journal approaches the collection's size for typical installs, then revisit compression or omitting large optional fields.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment,
at the merged commit `48b7ea6b`:

- Focused Python tests cover redaction before restore, strict sync replacements,
  write and delete retries, removal of journal bytes, rebuilding after snapshot
  scrub, a busy WAL truncate that does not strand a forget, rebuild preparing
  rows before the writer lock, restore skipping a purge-excluded note while
  restoring its neighbours, and damaged-collection recovery wording.
- The Go `cmd` suite passed, including a test that runs `wipe --all` against
  disposable journal files and SQLite sidecars.
- `python -m evals.reliability.run exp5` finished in 137.4 seconds. It reported
  **DEGRADED** because it detected index damage. In all seven cases,
  `stored_memories_lost_for_good` was **0** and
  `stored_memories_present_after_notes_restore` was **10** of 10.
  `payload_truncated`, `id_tracker_garbage` and `collection_config_deleted`
  needed the documented set-aside of the collection folder before
  `--notes` could fill an empty collection.
- Native Windows and macOS and upkeep against a large live store remain unverified.

On 2026-12-06, natively on Windows x64 against a local Qdrant server started
from the installed `qdrant.exe`, with synthetic notes of 800 characters, the
rebuild held the policy write guard for these times (T-f4jqh):

| Notes | Journal before the rebuild | Reading every payload under the guard | Checking which notes exist under it |
|---:|---|---:|---:|
| 20,000 | matches the collection | 2.52 s | 0.46 s |
| 20,000 | empty | 2.35 s | 0.58 s |
| 20,000 | differs in every row | 2.44 s | 0.62 s |
| 100,000 | matches the collection | 12.21 s | 2.52 s |
| 100,000 | empty | 11.66 s | 2.66 s |
| 100,000 | differs in every row | 12.32 s | 3.56 s |

Every row differs after an import from this same device, which marks every
point's paths as not local.

A store waits 10 seconds for the guard, so at 100,000 notes the earlier rebuild
made overlapping stores fail. Reading only `_mid` and `tagged_at` for 100,000
notes took 6.15 s at 256 IDs per request and 1.36 s at 4,096. Focused tests
cover a note deleted, stored, classified or changed in the journal between the
first read and the guard, a note the journal never held deleted meanwhile, a
purge exclusion added meanwhile, a row rewritten within one clock tick or after
the clock moved back, no full read under the guard, rows rewritten only when
they differ, and policy reads finishing while another thread holds the guard.
Further tests check that a move, a scrub and a purge hold the guard when they
forget and when they delete, with a rebuild run right after each forget
wherever one could run, and that a note a received snapshot turns into a chunk leaves
the journal (T-91emv).

On 2026-12-13, in WSL on Linux x64, focused tests showed that replacing a source left the journal rows of the notes among its obsolete chunks, both notes stored under the source's name and legacy chunks upkeep had journaled (T-hqrzn).
After the fix, they check that the replacement forgets those rows and deletes the points under the guard, a batch at a time, with a rebuild run right after each forget wherever one could run.
A further test showed that a legacy chunk the new version kept under its ID became a chunk while its journal row stayed; it now checks that the row goes under the guard.
