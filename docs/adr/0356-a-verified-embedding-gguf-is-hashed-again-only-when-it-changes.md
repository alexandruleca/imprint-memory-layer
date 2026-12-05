---
title: ADR 0356 — A verified embedding GGUF is hashed again only when it changes
description: The default embedding GGUF's SHA-256 check is recorded beside the file with its path, size, modification time and inode, and a process that finds the record matching the file skips the hash.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0010](0010-qwen-defaults-and-explicit-reindex.md) — when the default artifact's SHA256 is verified: once per unchanged file instead of at every load
- Related: [ADR 0354](0354-hybrid-search-ranks-the-lexical-channel-alone-when-the-query-cannot-be-embedded.md) (hybrid search without the model), [ADR 0355](0355-read-tools-never-download-the-embedding-model.md) (read tools never download the model), [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) (the GGUF this verifies), [embeddings](../embeddings.md)

## Context

ADR 0010 verifies the default embedding artifact's SHA256, and `embeddings._load` did so every time a process loaded the model.
Every process that embeds loads its own copy: each MCP server, the dashboard and each learner, so each paid for reading and hashing the 639 MB GGUF before its first embedding.

The audit of 2026-12-05 (T-32wn6, finding A10) measured SHA-256 over 639 MiB in memory at 293 ms, not counting the disk read.
On the machine this change was made on (AMD Ryzen AI MAX+ 395, Linux under WSL 2), `downloads.verify_archive` over a 639 MB file already in the page cache took 850 ms the first time and a median of 424 ms over five runs; a cold read adds the disk.

## Decision

- **A verification is recorded beside the file it verified.**
  `downloads.verify_once(path, expected)` keeps `<file>.verified.json` with the file's absolute path, size, `st_mtime_ns` and `st_ino` and the digest it matched.
  A process that finds the record equal to the file's current values and the expected digest skips the hash.
- **Anything else verifies again.**
  A missing, unparsable or different record means hashing the file.
  A mismatch raises as before and writes no record.
- **Only a file that held still is vouched for.**
  The record is written when the file's values after hashing equal those before it, through a temporary file in the same folder and `os.replace`.
  A record that cannot be written is skipped, and the next process hashes again.
- It applies where the GGUF is checked, the default embedding artifact; the local LLM and the other pinned downloads keep checking at every load.

## Rejected alternatives

- **Key the record by path, size and modification time only,** as the audit suggested.
  A file replaced through a rename, as downloads are moved into place, with the same size and a preserved modification time (`cp -p`, `rsync -t`) would pass; the inode differs.
  The test's `content, same size and mtime, replaced` case fails without it.
- **One record file for every model in the data directory.**
  Processes would then read, change and write a shared file and need a lock between them; a record per model is written whole by one `os.replace`.

## Consequences

- A process loading an unchanged, verified GGUF reads its `stat` and a small JSON file instead of 639 MB: 0.02 ms median over five runs on the machine above, against the 424 ms of hashing.
- A change that keeps size, modification time and inode, an in-place rewrite that sets the time back, passes unverified.
  Writing the GGUF takes the same access as writing its record, so the check still catches corrupt and wrong downloads, not someone who can already write the data directory.
- A filesystem with coarse timestamps or unstable inode numbers costs a hash, never a pass.
- huggingface_hub 2.2.0 copies a file its global cache already holds onto the model's path in place, so a process can hash a partial file: it fails the checksum and writes no record, and the next load verifies again.
  A copy that finishes while the file is hashed changes its size between the two `stat` calls, so no record is written for it either.
- One more small file sits beside the model.

## Invalidation conditions

- If the data directory can be written by someone the user does not trust, for example a shared or synced folder, then hash at every load again or authenticate the record.
- If a tool that keeps the data directory rewrites files in place while preserving size and modification time, then add the change time or a sampled content hash to the record.
- If llama.cpp or the hub client verifies a GGUF's digest on load, then drop this check in favor of theirs.

## Validation

- `tests/test_search_without_embeddings.py` (`VerifiedOnceTests`) on Linux (WSL 2): an unchanged file is hashed once over two calls and three model loads; a file changed in content at the same size with a later modification time, replaced at the same size and modification time, or changed in size is hashed again and fails; a missing, garbled, non-object or other-digest or other-path record verifies again and is rewritten; a failed check, a file changing during the hash, or a record that cannot be written leave no record and no temporary file.
- Each of these tests fails on `origin/dev` at `70778c9d`, where `verify_once` does not exist.
  Four mutations each fail at least one of them: the record never read, the inode left out, no comparison after the hash, and a record written after a mismatch.
- The timings above were measured once on one machine with `time.perf_counter`; the benchmark's `coldModelLoadAndFirstQueryMs` was not run.
- Windows (`st_ino` on NTFS) and macOS were not exercised.
