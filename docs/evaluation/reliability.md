---
title: Reliability under faults
description: What happens to stored memories and indexed files when Imprint or Qdrant is killed, Qdrant cannot start, config is malformed, the index is corrupted, the disk fills, writers race or inputs are oversized; measured on isolated data folders, with the fixes that followed.
---

These experiments ask one question per fault: does Imprint keep what it acknowledged, and does it say clearly what went wrong?
Each one runs on its own data folder and Qdrant port (17700-17799), never on an installation in use.
`evals/reliability` holds the harness: `python -m evals.reliability.run [exp1 … exp9]` writes `evals/reliability/results.json`, which stays local because it holds paths and device names.
Most experiments use fake embeddings, so they measure storage rather than model speed. The ingest-kill and large-input experiments use the real model on the CPU.
Every run was on Linux (WSL2) on 2026-12-05. The first pass measured the code before the fixes below; the malformed-config, corrupted-index and concurrent-writer experiments ran again after them, at 6b1964ff.
The code and security audit (T-32wn6) then landed on dev and was merged in (c71b66a4); the Qdrant experiments, the full disk and the corrupted index ran again on it and after the fixes that followed (a312c65b, ac6fcf27).

Verdicts: **OK** means nothing acknowledged was lost and any error was clear. **Degraded** means nothing was lost, but the error or the wait was poor. **Fail** means data was lost, or a process could not start.
Two findings went to the audit first and are described below now that its fixes have shipped: another installation's Qdrant on the same port, and a stale PID file.

## Summary

| Fault | Before | After |
| --- | --- | --- |
| Ingest killed (SIGKILL, random and three set points) | OK | |
| Qdrant killed under a running MCP server | Fail: never restarted | OK: the server starts it again and every call succeeds (audit, a312c65b) |
| Qdrant cannot start | Degraded: 30-122 s per call | Degraded: 0.3-3.3 s (audit); a missing binary offline 32 s for the first call, 2 s after it (0b31c2ad) |
| Another installation's Qdrant on the port | Fail: its notes went into the other installation's collection | OK: refused, with how to fix it (audit) |
| Malformed `config.json` | Fail | OK (73a5af09, f1435933) |
| Corrupted index | Fail in 4 of 7 corruptions | Journaled notes recovered in all seven cases (ADR 0399). An isolated upgrade test also recovered pre-upgrade notes after upkeep backfilled them (ADR 0403). File chunks restore from snapshots. |
| Disk full | Degraded: raw Qdrant errors | Degraded: refused writes name the disk and its free space (a312c65b); `imprint doctor` warns below 1 GiB free (6b1964ff); SQLite's errors unchanged |
| Two writers at once | Fail for one source | OK (4c4164f8) |
| Oversized inputs | OK; one 20,000-character note takes 18 s and 3.6 GB on the CPU | |
| Start interrupted | Fail: stopping signalled whatever process a stale PID file named; a stopped lock holder blocks others for 181 s | OK: stale PID (audit); a stopped lock holder is named in 3 s (0b807980) |

## Ingest killed

A corpus of 35 files (30 one-chunk notes and five 20 KB files, 50 chunks) was ingested with real embeddings and killed with SIGKILL.
After a kill at a random moment (81 s in, 8 points stored) the index held 8 chunks, no duplicates, and the queue lock was free for the next run.
Kills at three set points inside one source's replacement (after its chunks are stored, before its snapshot is published, before old chunks are pruned) each left that source marked for repair, and the next `ingest` completed it: 50 points, 50 distinct memories, no duplicates.
When a changed file was killed before pruning, old and new chunks coexisted (54 points, four positions doubled) and search returned both versions until the next run, which left exactly the new version.

## Qdrant killed under a running MCP server

With the MCP server up, the Qdrant daemon was killed.
Every tool then failed (`Connection reset by peer`, `Connection refused`) and the server did not start Qdrant again; it answered only after another process did.
Some read tools reported a missing memory or source instead of an unreachable store.
The audit made the server's client start a stopped daemon and make a refused call again, and made those reads raise.
On that code the first call after the kill still failed: it went out on a kept-alive connection, which is reset rather than refused.
A call whose connection dropped is now made again too when the daemon is no longer running (a312c65b). Every call after the kill then succeeded, the first in 1.6-1.9 s, and no note was lost.

## Qdrant cannot start

| Case | Wait per call | Message |
| --- | ---: | --- |
| Port held by another HTTP server | 30 s | Not ready within 30 s; names `qdrant.log` |
| Binary missing, offline | 122 s | `<urlopen error timed out>` |
| Binary corrupt | 2 s | `Exec format error` with the path |
| Binary exits at once | 32 s | Not ready within 30 s |

The waits came from polling a child that had already exited and from a download without a deadline.
With the audit's changes the port held by another server failed in 0.3 s and the binary that exits at once in 3.3 s, each naming `qdrant.log`. The corrupt binary still took 2 s. A missing binary offline still took 122 s per call: each call tried the download again, waiting 120 s for an answer.
Now the download gives up after 30 s without an answer, and for five minutes after a failure calls fail at once with its cause (0b31c2ad): the first call took 32 s and the next ones about 2 s. `imprint server start` still tries the download at once.

## Another installation's Qdrant on the port

A second data folder was given the port on which another data folder's Qdrant already ran, as a second installation, a test or an eval harness can be.
Before the audit it used that Qdrant: its note went into the other installation's collection, and its searches returned the other installation's notes.
With the per-installation key ([ADR 0345](../adr/0345-imprints-qdrant-requires-a-key-every-imprint-client-sends.md)) its calls are refused, naming the key file, the other server and how to give this one another port, and the other collection holds only its own note.

## Malformed config.json

Each case wrote `config.json` by hand, then imported the package, listed settings, stored, searched and ingested, and started the MCP server.

| config.json | Before | After |
| --- | --- | --- |
| Not valid JSON, or a list | Read as empty, silently; the next `config set` or dashboard start rewrote it with only the new key (`config reset <key>` said "already at default" and wrote nothing) | A warning names the file; defaults apply; changes refuse to overwrite it |
| `"abc"` or `null` for a number | Every entry point stopped at import, naming neither key nor file | A warning names the key and the file; the default applies |
| `"maybe"` for a switch | Read as off, silently | A warning names the key; the default applies |
| `chunker.hard_max` 0 | Every chunk one character; an ingest never ended | Out of range: a warning, and the default applies |
| `model.dim` -5 | Every Qdrant call failed with a 400 | Out of range: a warning, and the default applies |
| Misspelled keys | Ignored silently | Still ignored; `imprint config` and `imprint doctor` name each, with the setting it resembles, and `config reset <key>` removes it (f1435933) |
| `config set` with -5, 0 or 70000 | Accepted | Refused with the range |

`imprint doctor` lists everything lookups skip under `config`.

## Corrupted index

Ten notes were stored with `store` and twelve files ingested (18 chunks). Qdrant was stopped cleanly, a copy of the data folder was damaged in one way per case, and Qdrant was started on it.

| Damage | Points readable | Stored notes lost | Re-ingest | `imprint doctor` (2e4a7d08) |
| --- | ---: | ---: | --- | --- |
| WAL deleted | 28 of 28, then 18 of 28 | 0, then 10 | Nothing to restore: the files' chunks survived | Reports nothing: no record says what is missing |
| One segment deleted | 24 of 28, then 28 of 28 | 0 | Restores the files' chunks | Reports nothing |
| Vectors zeroed | 28 of 28 | 0 | Skips unchanged files, so search keeps ranking on zero vectors | Reports nothing |
| Payload file truncated | 0: reads fail with a 500 | 10 | Stops on the same 500 | Names the collection and the 500 |
| ID tracker overwritten | Qdrant does not start | 10 | Cannot run | Qdrant not running |
| Collection `config.json` deleted | 0 | 10 | Before: Imprint created an empty collection over the folder. After: Imprint refuses, names the folder and `qdrant.log`, and leaves it alone | Names the folder Qdrant skipped |
| Storage folder deleted | 0 | 10 | Restores the files' chunks | Reports nothing: no collection to check |

Where two figures are given, the two passes differed: what a deleted WAL or segment loses depends on what Qdrant had flushed by then.
With the collection's `config.json` put back after the fix, Qdrant loaded all 10 notes again.
`imprint restore` wrote all twelve files back byte for byte in every case, because source snapshots live outside Qdrant.
ADR 0399 keeps new note writes in a per-workspace SQLite journal beside the Board.
The isolated Linux upgrade test in `tests/test_upkeep.py` starts with legacy notes only in Qdrant, pauses and resumes the backfill, removes the disposable collection, and restores the eligible notes from the journal.
The backfill applies current redaction and purge exclusions ([ADR 0403](../adr/0403-upkeep-backfills-the-note-journal.md)).
`imprint restore --notes --apply` re-embeds what the collection lacks.
When the collection folder is damaged so Qdrant cannot serve it (truncated payload, overwritten ID tracker, missing `config.json`), the documented recovery is to stop Qdrant first (`imprint server stop`), move that folder under `data/qdrant_set_aside`, start Qdrant again, let Imprint create an empty collection, then run `--notes --apply`: all ten notes return. A damaged-collection error from `--notes` names those steps.
Before 2e4a7d08, `imprint doctor` reported only that Qdrant was ready. It now compares the collection folders with what Qdrant lists, and reads every point's payload: it names the two damages that leave something wrong to see. The journal is the record of which notes should be there (E1, T-fsmp5).

## Disk full

The data folder sat on a 400 MiB tmpfs that was then filled.
No acknowledged write was lost. Every refused write said so, but as Qdrant's raw response (`500 … No space left on device: WAL buffer size exceeds available disk space`), and at zero bytes free `status` and `kg_edit` failed with SQLite's `disk I/O error`.
Refused writes now name the disk that holds the storage and its free space (a312c65b); SQLite's errors are unchanged.
Search kept working while the disk was full. Once space was freed, a new process stored, searched and added a fact, and every SQLite database passed `integrity_check`.
Under a file-size limit (`ulimit -f`), the Qdrant that Imprint started inherited the limit and died on its first large write; the next process without the limit started it again.
Qdrant died while creating the collection, leaving a folder without `config.json` that it skipped on the next start. The guard of c4bb23c0 then refused every later write, where before the next process had created the collection and stored.
A skipped folder with no WAL file and no `segment.json` never held a point, since Qdrant logs a write before acknowledging it: such a folder now moves to `data/qdrant_set_aside` and the collection is created again (ac6fcf27). A folder with either is still refused.

## Two writers at once

| Case | Before | After |
| --- | --- | --- |
| Two processes store 20 notes each on a cold start (Qdrant not running) | 40 of 40 stored, one daemon, no corrupt WAL lines | |
| Both store the same 20 notes | Same IDs returned, no duplicates | |
| The same note four times, with whitespace and type changes | One memory | |
| Both replace one `ingest_content` source with different text, 6 trials | 4 failed a caller on a Qdrant 404; 1 emptied the source while both reported success | 6 of 6 left one complete version |

Replacements of one source now take turns through a lock file shared by this device's processes; a Qdrant that other devices write to directly is not covered.

## Oversized inputs

The limits hold in-process and over MCP: 20,000 characters for `store`, 4,000 for a query, 1,000,000 for `ingest_content`.
A 100 MB `ingest_content` argument was refused in 2.4 s, and the server's memory peaked at 532 MiB.
A 1,000,000-character `ingest_content` stored 203 chunks in 8.6 s with fake embeddings; storing it again under the same name stored none.
With real embeddings on the CPU, one 20,000-character note took 18 s and the process peaked at 3.6 GB.

## Start interrupted

A starter killed right after it spawned Qdrant left a daemon that the next start adopted in 0.02 s.
A starter and its daemon killed together, at three moments, left a stale PID file; each next start recovered in 2.5-5.8 s with every note present.
A process stopped with Ctrl-Z while it held the start lock made every other process wait 181 s and then fail with no reason.
Now the holder writes its PID into the lock file, and a waiter that finds it stopped fails after 3 s, naming it and how to resume it (0b807980). It cannot take the lock: a second Qdrant must not open the same storage.
With Qdrant not running and `qdrant.pid` naming an unrelated live process (a reused PID), `stop()` signalled that process before the audit; it now leaves it alone and returns False.

## Not covered

- Power loss, or a filesystem without `fsync` guarantees: SIGKILL keeps the page cache.
- Windows and macOS.
- Sync while either device fails, and the Board's databases under faults.
- Corruption of the SQLite databases themselves.
