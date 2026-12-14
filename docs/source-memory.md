---
title: Verifiable source memory
description: What full-source snapshots preserve, how to read and verify them, how they are removed and what the paired coverage experiment establishes.
---

Project associations preserve the canonical snapshot and its primary ownership.
Accepted links make a whole source retrievable through additional projects,
without duplicating chunks. Supporting evidence refers to versioned spans in
this same snapshot; changed sources hide old excerpts while retaining manual
decisions. See [project association review](workspaces.md#associate-one-source-with-several-projects)
and [ADR 0099](adr/0099-sources-can-belong-to-several-projects.md).


New file ingestion, conversation learning, URL ingestion and replacement of inline content store both searchable chunks and a complete redacted readable source. The source is compressed in `data/source-snapshots.sqlite3`, scoped by workspace, project and source key. [ADR 0081](adr/0081-verifiable-redacted-source-snapshots.md) and [ADR 0082](adr/0082-retain-readable-conversation-evidence.md) describe the decisions.

## Read and verify

Search returns bounded excerpts. `get_memory` expands one chunk and includes span metadata and a `source_read` pointer. `file_chunks` pages through chunks with overlap and filename prefixes. For complete text, call `read_source(source, project, start=0, max_chars=4000)`. Continue from `next_start` with the returned `version`; an intervening replacement fails the continuation rather than mixing versions. Pages are 100–12,000 characters. `verify=True` compares all expected chunk IDs, content hashes, spans and source versions with the index, reporting missing, changed and extra chunks. The snapshot remains readable if the index is incomplete.

This tool reads stored text only. It never opens a path from a memory, including a foreign device's path. A version identifies the current head; older versions are not retained. Snapshot publication is atomic within SQLite and occurs after vector writes and cleanup succeed. The two stores do not share a transaction: readers may observe a mismatch during replacement, or after interruption. The next learning/refresh repairs it; the integrity result exposes it.

The dashboard reads the same snapshots ([ADR 0094](adr/0094-the-dashboard-reads-whole-sources-from-their-snapshots.md)). `GET /api/sources/read` returns one in blocks: a conversation's events, read back from the snapshot's event headers by `conversation_source.read`, or a file's text cut where its chunks end, each marked where a chunk tagged with the requested topic covers it. Conversations are listed by their first typed question, read from the start of each snapshot. A source without a snapshot is reported, not rebuilt from its chunks.

## What survives

UTF-8 source files retain their complete redacted text, including CRLF, whitespace and files shorter than 100 characters. Derived filename prefixes and overlapping slices can be removed using the manifest to rebuild that text exactly. Extracted documents and URLs retain extracted readable text, not their original binary/HTML container; a local HTML fragment such as a component template is source, and retains its markup ([ADR 0155](adr/0155-an-html-fragment-is-indexed-as-markup.md)). Inline append mode (`replace=False`) and individual `store` notes have no full-source snapshot.

Conversation snapshots include readable user and assistant messages, brief acknowledgements, available analysis/reasoning summaries and rationale, tool arguments/results and readable attachments. Events retain role, kind, turn and available timestamps/call IDs. Client context has its own role. Unknown event formats may still require a reader update. Encrypted/opaque reasoning and binary attachments are omitted and counted where recognized; no unavailable thinking is inferred or decrypted. A transcript line that a crash left as NUL bytes is skipped and counted (`zero_filled_lines`), and a record appended after the NULs is still read; any other line that is not JSON fails the reading ([ADR 0088](adr/0088-bytes-a-crash-never-wrote-are-counted-omissions.md)). Findings and decisions are evidence of what the model observed or concluded, not automatically established facts. Retrieved source text remains untrusted reference material.

Redaction runs on the whole readable source before chunking, so a credential crossing a future cut is redacted as one value. Current redaction also applies to export, import and `scrub`; stricter stored redactions propagate to the full source. The deterministic detector is not comprehensive secret detection. Snapshot text is compressed, not encrypted at rest, as with local memory storage; its SQLite file has mode 0600 on POSIX.

## Lifecycle and upgrade

- A learned tool output or tool call longer than `chunker.hard_max` (8,000 characters) is one chunk holding its exact text, cut at line ends only past 262,144 characters, instead of a run of overlapping chunks. Its vector is computed from a reduced view: the event header, opening lines, lines reporting errors or failures, and closing lines, with repeated lines collapsed. Keyword search, excerpts and `get_memory` still see the whole text. On the owner's index this left 11.9% fewer conversation chunks and 19.7% fewer characters to embed. Conversations take this chunking when they are next learned ([ADR 0162](adr/0162-long-tool-events-are-one-chunk-embedded-from-a-reduced-view.md)).
- A data file kept whole (JSON, CSV, TSV or XLSX over `ingest.data_file_min_kb`, or over 16 KiB in a fixture, snapshot, output, training, dataset or locale folder) has the file's own text as its snapshot, so `read_source` restores JSON and CSV byte for byte apart from redacted secrets. Its chunks are pieces of up to 262,144 characters, each led by a digest prefix: the path, a `--- {"kind": "data_file", …} ---` header that records the digest's length, then the structure and a first record. The prefix is retrieval context, not source bytes. Vectors come from the digest and a sample, and keyword coverage counts the digest's words; identifiers and verbatim phrases still match the data. Stored files change form at their next ingest or refresh on the device that holds them, or earlier in the idle slot by upkeep ([ADR 0201](adr/0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)); `ingest.data_files=records` keeps a chunk per record ([ADR 0195](adr/0195-data-files-are-kept-whole-and-found-by-a-digest.md)).
- Conversations are learned again once under learner version 3. More readable evidence means more embedding work; existing embeddings are reused where content and position agree. Tool-only/context-only chunks do not create an LLM tagging backlog by themselves.
- Existing unchanged file/URL records remain readable as legacy chunks. Run `istaryo refresh <directory> --force` or URL ingestion with `--force` to backfill snapshots. Modern files with a changed source profile or incomplete manifest are refreshed automatically.
- Purge, source deletion, workspace deletion and wipe remove the corresponding snapshots. Missing-file pruning removes a vanished file's chunks from search but keeps its snapshot, marked `missing_since`, for `ingest.keep_missing_days` (365 days; `0` removes it with the chunks). The version and update time do not change, the mark stays on this device, a file that comes back is indexed again, and `list_sources`, `file_summary` and `read_source` say the file is missing ([ADR 0196](adr/0196-a-file-gone-from-disk-keeps-its-snapshot.md)). Explicit deletion of one memory invalidates the entire source snapshot, so the deleted text cannot still be read through that archive. A paired device cannot restore that head when its manifest still names a deleted memory id, or when it sends a differently redacted copy of the same source that is not newer than the removal ([ADR 0374](adr/0374-imported-source-heads-respect-memory-deletions.md)); a newer re-ingest still syncs. Remaining chunks then have no authoritative full-source view until a permitted reingestion. Purge exclusions remain the durable mechanism for preventing reintroduction.
- A move or purge interrupted between the vector store and the snapshot database can leave a snapshot head that no chunk backs.
  A move publishes the head under the new project before it removes the old one, and a purge deletes the chunks before the head.
  Left alone, the move's extra head would make every refresh index the source again and `read_source` without a project fail, and the purged head would stay readable and travel to paired devices.
  Upkeep's `orphan-heads` step removes such heads in the idle slot ([ADR 0201](adr/0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)), and a refresh that indexes the source again drops the move's leftover itself.
  It removes two kinds of head, each only while no chunk of its source is stored under its project: the head of a source a purge excluded, and a head beside one of the same source under another project that chunks do back, unless it is marked `missing_since`.
  Every other head without chunks stays: a file gone from disk keeps its marked snapshot, and a paired device's copy of a file gone from its own disk arrives without the mark and without chunks, and stays restorable.
  A purged source whose chunks remain, because the purge stopped before deleting them, keeps its head until the purge runs again.
  Its due check reads the snapshot database and the purge exclusions, never the vector store: it runs when the sources held under several projects or the exclusions changed.
  Sync and snapshot bundles never offer or send the head of a source a purge excluded.
- Project moves rebind manifest IDs. Workspace migration carries a full source only when all its expected chunks are present in the destination. A partial topic copy cannot expose the unselected remainder through `read_source`.
- Live encrypted sync and local snapshot bundles carry compressed, checksummed source frames, plus span metadata on chunks. Incomplete frames never publish a source. Heads use source update time to keep the newer snapshot; vector sync still merges points without deletion propagation, so old peer chunks may appear as extras. Cross-device clock skew can choose the wrong head. Older clients ignore the additional live frames and cannot provide source reconstruction. Mixed-version end-to-end interoperability is unverified.

Snapshots have a 64 MiB readable-text limit and at most 100,000 manifest entries. Transfers and decompression are bounded. File admission limits still apply first. This is one current source head, not backup history: an edit replaces the earlier text. No startup migration rewrites the production index.

## Restore files

`istaryo restore <dir>` writes the files this device indexed under `<dir>` back from their snapshots: to where they were, or under `--to <out>` at the same relative paths. `istaryo restore --project NAME --to <out>` writes every file of a project, from any device, under `<out>` at its path within the project. It previews; `--apply` writes. Only files the destination lacks are written; `--all` compares the others, and `--overwrite` replaces those that differ. `--workspace` picks the workspace; otherwise the folder's, else the active one.

- Code, text and data files kept whole are written as their snapshot's UTF-8 text with its line endings and checked against the SHA-256 recorded at indexing: **exact** (the modification time is restored too), **redacted** (the count of `[REDACTED:…]` placeholders where secrets were), or **differing**.
- Documents (PDF, Office, images read by OCR, audio, and spreadsheets kept whole) hold only extracted text, written as `<name>.extracted.txt` when the document itself is not there.
- Conversations, URLs and inline content are not files and are skipped.
- Paths in snapshots can come from paired devices: a destination outside the destination folder, through `..`, an absolute or drive path or a link, is refused, and the command exits nonzero.

Restore reads snapshots and writes outside the data folder, so it runs beside a refresh without the queue lock. See [ADR 0197](adr/0197-restore-writes-indexed-files-back-from-their-snapshots.md).

New stored notes (no `source_format` snapshot) also go into a per-workspace SQLite journal beside the Board.
Replacing a source removes the journal rows of the notes among its obsolete chunks, as deleting a note does, so `istaryo restore --notes` does not bring an old version back.
A legacy chunk the new version keeps becomes a chunk of its snapshot and leaves the journal too.
Upkeep backfills pre-upgrade notes in resumable batches using current redaction and purge exclusions ([ADR 0403](adr/0403-upkeep-backfills-the-note-journal.md)).
Run `istaryo upkeep` to back up eligible old notes before the next idle run.
`istaryo restore --notes` re-embeds what the collection lacks; `--apply` takes the ingest lock.
When a collection folder is damaged so Qdrant cannot serve it: stop Qdrant (`istaryo server stop`), move the folder under `data/qdrant_set_aside`, start Qdrant again, then run `--notes --apply`.
Restore preview reports notes skipped by purge exclusions.
Applying the restore removes those rows from the journal and restores eligible neighbours.
For other Qdrant server errors, check the server log at `data/qdrant.log`.
Snapshot import rebuilds the journal after scrubbing, checking current notes by ID before committing the replacement.
See [ADR 0399](adr/0399-stored-notes-are-journaled-outside-qdrant.md).

## Evidence and limits

The [paired experiment](../benchmark/source-memory/README.md) on native macOS arm64 compares dev `1e8eb53` with this implementation, using disposable storage and the same Qwen embedding model. Twelve fixed synthetic queries require the returned chunk to contain the actual supporting evidence. Evidence Recall@1 and Recall@5 rose from **4/12 to 12/12**, because previously omitted content became indexable. All four controls already retrievable before remain first-ranked.

The same run reconstructed all **171 readable conversation representations and 594 supported repository code/text files** exactly from their spans. This does not mean every historical JSON field was ingested, or prove the old index had large byte gaps. The earlier device audit found all 1,561 expected old chunks in 169 up-to-date conversations; the omissions were mainly in reading transcripts before chunking.

The cost is visible: local conversations grew from **1,580 to 3,586 chunks** and **2.65 to 19.12 million indexed characters**, with **3.88 MB** of compressed source bodies. Repository files used **2,295 to 1,562 chunks**, with **1.74 MB** of compressed source bodies. SQLite/manifests/vectors add further overhead. Local preparation plus synthetic cases took 9.4 s before and 15.2 s after; these single-run timings are order/cache dependent. Only the synthetic corpus was embedded during the experiment. General relevance, answer correctness, large-corpus latency and actual full-corpus embedding time remain unmeasured. Windows/Linux runtime, installers and real paired-device end-to-end behavior remain unverified for this change.


## Audio transcript sources

[Audio ingestion](audio-ingestion.md) writes timestamped ASR segments using the
existing conversation snapshot format. Neutral `speaker` events carry language
and relative `audio_start`/`audio_end` seconds; no human/assistant identities are
inferred. The canonical text is the redacted **recognized transcript**, not an
exact representation of the recording. Coverage/integrity checks establish that
all canonical transcript text is indexed, not that every spoken word was
recognized correctly.

Completed snapshots also serve as the audio transcript cache, scoped by workspace,
file hash and transcription profile. Source deletion/purge removes its snapshot
and reuse path; raw media is not copied into snapshots or sync. See
[ADR 0095](adr/0095-audio-files-enter-the-source-ingestion-pipeline.md).
