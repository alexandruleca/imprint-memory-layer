---
title: Production-readiness scorecard, 2026-12-05
description: Fifteen categories scored 0-10 against one rubric from measured evidence, readiness levels with their blockers, a prioritized findings register, the cost of carrying memory, and a roadmap.
---

This scorecard judges Imprint at `task/ehbz5-engineering-evaluation` (dev at 4e553347 merged in, plus the evaluation's fixes), on 2026-12-05.
Each score rests on a measurement in this folder or on a cited record; where nothing was measured, the score says so and stays low.
The evidence: the [baseline](baseline.md), the [memory lifecycle evaluation](memory-lifecycle.md), the [agent pilot](agent-pilot.md), [reliability under faults](reliability.md) and the [evaluation log](log.md).

## How scores are given

Every category uses the same anchors.

| Score | Meaning |
| --- | --- |
| 0-2 | Absent, or broken on the main path |
| 3-4 | Exists; unmeasured, or fails in common situations |
| 5-6 | Works on the main path; measured at small scale; known gaps without mitigation |
| 7-8 | Measured at realistic scale, gated in CI, failure modes handled or documented with recovery |
| 9-10 | Measured at production scale against stated objectives, monitored in use, independently checked |

## Scores

| Category | Score | Evidence | What would raise it |
| --- | ---: | --- | --- |
| Functional correctness | 6 | 3,078 tests pass; 80.6% branch coverage; CI on Linux, macOS and Windows. The audit (T-32wn6) filed 18 code-quality findings, none P0 or P1; 14 have landed (Board, 2026-12-05). This evaluation found and fixed three data-loss bugs (a collection replaced by an empty one, concurrent replacements of one source, a URL left half replaced). | The open sync findings fixed; tests for the error paths of `server.py` (53% covered) and `qdrant_runner.py` (58%) |
| Memory effectiveness | 6 | Agent pilot: with the fact only in memory, 20 of 20 trials passed with Imprint and 0 of 10 without; all 10 retry trials applied the current policy over the retired one. Lifecycle over 12 sessions with 0 to 100,000 unrelated memories: the default search showed the answer for 0.976 of questions at size 0 and 0.854 at 100,000; with ADR 0363's floor, 1.000 and 0.951. No other workspace's memory appeared. A replaced decision ranked above its replacement for 1 of 4 questions at every size; nothing marks one memory as replacing another. | An agent evaluation over real work, where memory can also mislead; replaced decisions marked as such |
| Retrieval efficiency | 6 | One CPU, warm and serial, at 100,000 memories: a hybrid search takes 246 ms at the median, 360 ms at p95 and 456 ms at p99. Embedding the question is about 150 ms of that; ranking takes 99 ms at the median and grows little past 10,000. Semantic search takes 176 ms. Of hybrid ranking at 100,000, Qdrant (the vector query and the lexical channel's scrolls and counts) is 85 ms at the median and fusion 27 ms; formatting is under 1 ms. Hybrid fusion scored each candidate several times (62% of search time at 100,000); fixed (F6). Semantic search fetches 256 candidates with their payloads to show 10. No objective is stated and nothing measured concurrent searches. | Latency objectives stated and gated at 100,000 |
| Token and inference efficiency | 5 | A default search page cost about 620 tokens with the answer and 590 without one (size 0) before ADR 0364, and 430 and 250 after it. Carrying Imprint added $0.004-0.013 (17-95%) per trial where memory was not needed, mostly tool schemas: the 15 read tools add 6,158 tokens to every request. Served as a core four they add 2,757 and cost 12% less, with nothing lost on the pilot's tasks; Claude Code's deferred schemas add 1,772 but cost 11% more in sessions of four to eight requests. Folding (ADR 0362) changed 4% of conversation pages and 6% of documentation pages and was removed (ADR 0392). The relevance rule (ADR 0364) cut a page for a question no memory answers from 565-829 tokens to 248-673, and a page with the answer by 64-193 tokens, losing no answer. | A smaller default tool list, shipped and measured on tasks that use more than `search`; an abstention gate that holds on the test split |
| Security | 5 | The audit's threat model covered every component. With the reviews that followed, the Board holds 21 security findings, none P0: 6 have landed, and 1 P1, 2 P2 and 12 P3 are open (2026-12-05). Credentials are redacted before any write or model call (ADR 0060); Qdrant needs a per-installation key (ADR 0345); the dashboard API needs its secret (ADR 0344). No independent review or penetration test. | The open findings fixed; an independent review |
| Data durability | 4 | No acknowledged write was lost to SIGKILL, a full disk or an interrupted start. In 4 of 7 index corruptions every note stored with `store` was lost: notes live only in Qdrant. Ingested files came back byte for byte from their snapshots in all 7. | Notes backed up outside Qdrant, with a tested restore |
| Distributed correctness | 4 | The Board's events merge by union with a hybrid logical clock (ADRs 0208, 0218). Two audit findings on clock skew were fixed (T-c5fyk, T-p1he3); its other sync and Board findings are open (E2). No experiment injects faults into sync. | Those findings fixed; sync and Board fault experiments between two devices |
| Scalability | 5 | Measured at 0, 1,000, 10,000 and 100,000 memories. Quality fell with size until ADR 0363 (hybrid nDCG@10 0.934 to 0.793; 0.973 to 0.929 with the floor). At 100,000: 861 MiB on disk, Qdrant 1.4 GiB resident and 2.4 GiB at peak. Nothing measured above 100,000 or under concurrent load. | A run at 1M memories, or a stated limit; concurrent searches |
| Reliability | 6 | Fault injection on isolated data folders (9 experiments). After the fixes, Qdrant killed under a running server, another installation on the port, malformed config, two writers and a stale PID file are all OK. A process stopped while it holds the start lock is named in 3 s. Qdrant that cannot start fails in 0.3 to 3.3 s, and offline without its binary in 32 s once, then at once. Journaled notes recovered after index corruption (ADR 0399). A Linux upgrade test recovered legacy notes after upkeep backed them up (ADR 0403). | Native Windows and macOS fault-injection runs |
| Observability | 5 | `imprint status`, `imprint doctor` (settings it skipped, unknown keys, free disk under 1 GiB, collections Qdrant skipped or cannot read), Qdrant's bounded log, the Agents page and the Dispatcher's run logs. Errors now name the full disk, the unloaded collection, the other installation and a stopped lock holder. There are no metrics, traces or alerts, and search does not record its latency in use. | Search and ingest timings recorded in use; a health endpoint a monitor can read |
| Maintainability | 5 | 350 ADRs whose structure and index are checked by tests. Average cyclomatic complexity is 6.2, but 67 functions exceed 30; the Dispatcher's `start` is 181. The read API lives in the MCP adapter (T-jk0vx). The chunker's Chonkie paths have no production caller (T-5w7fz). | The Dispatcher's largest functions split; the read API out of `server.py` |
| Test quality | 6 | The suite runs in 2.4 minutes on 8 workers. Retrieval quality now has a versioned dataset, PR-CI unit tests for its scoring, and weekly gates. Coverage is uneven: 29% of test functions are the Dispatcher's, while the chunker has 13%. The suite runs offline without the model: workers cannot reach the model hub (F14). | Coverage of the error paths named above |
| Installation and upgrade | 5 | Not exercised by this evaluation. CI builds and smoke-tests the runtime with a real Qdrant on three operating systems; Python dependencies are hash-locked; `imprint update` installs the way the install was set up (ADR 0023). | An upgrade from the previous release with data, tested in CI |
| Documentation accuracy | 6 | Tests keep the ADR index, its statuses and its links consistent. Drift found: `BENCHMARK.md` reported latency from the retired ONNX embedder; its retrieval section now cites a GGUF run with p99 (T-yaqx2), though the site's evidence page still shows the ONNX run. The chunker's documented Chonkie paths are unreachable, and pages linked to this folder's lifecycle page before it existed. | Published numbers regenerated from the harnesses; a link check over docs/ |
| Operational readiness | 4 | A personal tool. No objectives, alerts or runbook for a failed Qdrant. Files restore from snapshots (`imprint restore`); journaled notes restore through `imprint restore --notes` (ADR 0399). | A stated service objective for search latency |

## Readiness levels

| Level | Verdict | Blockers |
| --- | --- | --- |
| R0 Experimental personal | Met | None |
| R1 Reliable daily personal | Met for one person who can repair by hand, with these gaps | Notes have no backup outside Qdrant (4 of 7 corruptions lost them all) |
| R2 Small engineering team | Not met | Imprint serves one person's devices: there is no access control between people. Notes have no backup. Search was measured up to 100,000 memories and serially only |
| R3 Distributed multi-agent | Not met | Open sync and Board audit findings; no fault experiments between devices; the Dispatcher's largest functions are the least maintainable code |
| R4 Enterprise or security-sensitive | Not met | No independent security review, multi-tenant isolation, single sign-on, compliance work or service objectives |

## Findings register

Ordered by priority. Audit findings with security impact stay on the Board until they are fixed; this table counts them only.

| ID | Priority | Finding | Evidence | Status |
| --- | --- | --- | --- | --- |
| E1 | P1 | Stored notes live only in Qdrant: 4 of 7 index corruptions lost every one | [reliability](reliability.md#corrupted-index), ADR 0399 | Fixed: journaled notes recover, including eligible pre-upgrade notes after upkeep backfill (ADR 0403) |
| E2 | P2 | Open audit findings on the Board (2026-12-05): 15 security (1 P1, 2 P2, 12 P3) and 5 code quality (all P3) | T-32wn6 and its Tasks | Open |
| E3 | P2 | Carrying Imprint's 15 read tools adds 6,158 tokens to every request, needed or not. A four-tool list cut cost 12% with no loss on the pilot's tasks; deferred schemas cost 11% more | [agent pilot](agent-pilot.md#tool-exposure) | Measured; the default list is open |
| E4 | P2 | A stopped lock holder blocks other writers for 181 s | [reliability](reliability.md#start-interrupted) | Fixed: F11 |
| E5 | P2 | A row sharing one query word with the query took lexical rank 1 and doubled its fused score | [log](log.md), T-k89kq | Fixed: F8 |
| E6 | P2 | Cosine similarity cannot tell "answers this" from "about this project", so no similarity gate abstains in-domain | [log](log.md) | Measured; see the lifecycle page |
| E7 | P3 | A missing Qdrant binary offline takes 122 s to fail; the download has no deadline | [reliability](reliability.md#qdrant-cannot-start) | Fixed: F12 |
| E8 | P3 | Unknown keys in `config.json` are ignored silently | [reliability](reliability.md) | Fixed: F10 |
| E9 | P3 | Fifteen tests need the embedding model and fail offline | [log](log.md) | Fixed: F14 |
| E10 | P3 | Folding changed 4.0% of default pages on learned conversations and 6.3% on docs, under ADR 0362's 10% condition; one block per source lost the answer's words on 4 of 59 questions | [ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md), [log](log.md) | Fixed: folding removed, no limit (F15) |
| F1 | Fixed | Qdrant killed under a running server was never restarted; the first call after a restart failed | a312c65b, audit | Fixed |
| F2 | Fixed | A collection Qdrant did not load was replaced by an empty one; one cut short at creation was refused forever | c4bb23c0, ac6fcf27 | Fixed |
| F3 | Fixed | Two replacements of one source deleted each other's chunks | 4c4164f8 | Fixed |
| F4 | Fixed | A malformed `config.json` stopped every entry point or was overwritten | 73a5af09 | Fixed |
| F5 | Fixed | A URL left half replaced was never fetched again | db883bb7, T-q2fcw | Fixed |
| F6 | Fixed | Hybrid fusion scored each candidate several times (62% of search time at 100k) | 0317e030, b987f200 | Fixed |
| F7 | Superseded | Overlapping chunks and identical excerpts each took a block | ADR 0362, T-766mg | Landed (d2af7f73), removed by F15 |
| F8 | Fixed | A row sharing one word with the query took lexical rank 1, so hybrid search fell below semantic search at every size (nDCG@10 0.793 against 0.929 at 100,000) | [ADR 0363](../adr/0363-shared-words-alone-give-no-lexical-rank.md), T-k89kq | Landed (d2af7f73) |
| F9 | Fixed | Any shared word showed a result as evidence: an unrelated memory with similarity 0 was result [1] (audit A2), and no in-domain question went unanswered | [ADR 0364](../adr/0364-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md), T-k89kq | Landed (d2af7f73) |
| F10 | Fixed | A misspelled key in `config.json` did nothing, and nothing said so | f1435933 | Fixed |
| F11 | Fixed | A process stopped while it held Qdrant's start lock made every other process wait 181 s, then fail without a reason; now they fail in 3 s naming it | 0b807980 | Fixed |
| F12 | Fixed | Offline without Qdrant's binary, every call waited 122 s for the download; now the first waits 32 s and the next ones fail at once for five minutes, naming the cause | 0b31c2ad | Fixed |
| F13 | Fixed | `imprint doctor` said Qdrant was ready over a collection it had skipped or could not read | 2e4a7d08 | Fixed |
| F14 | Fixed | Fifteen tests loaded the embedding model to choose a batch size, so they failed offline and reached the model hub on CI; the runner now keeps workers offline | 90636d6c | Fixed |
| F15 | Fixed | Folding (F7) kept code that changed 4% of pages; every result has its own block again, and no per-source limit replaced it | [ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md), T-3yxfh | Fixed |

## What memory costs, and when it pays

The agent pilot gives one model's prices (claude-sonnet-5-5, medium effort).
Where a task did not need memory, carrying Imprint cost $0.0057 more per trial without the prompt sentence and $0.0103 more with it (means over three tasks).
Where the fact existed only in memory, trials without Imprint failed 10 of 10 at about the same cost as trials with it.

If a share *p* of sessions needs a fact that only memory holds, and a session that misses it costs *C* to notice and redo, memory pays when *p* × *C* is above the carrying cost.
At *C* = $5 (a few minutes of a person's attention), that is *p* above 0.1-0.2%; at *C* = $0.50 (the agent simply runs again), above 1-2%.
This is a model with assumed costs, not a measurement: the pilot measured neither *p* nor *C*.

Running Imprint locally costs CPU, memory and disk rather than money. At 100,000 memories the store took 861 MiB of disk and Qdrant 1.4 GiB of memory (2.4 GiB while ingesting). Embedding is the expensive part: this machine's CPU embeds about 230 tokens a second, so a 1,000-token note takes about 4 s, and 100,000 memories took 2.9 hours on its GPU. A search costs 150 to 200 ms of CPU to embed the question and 12 to 120 ms to rank.

## Roadmap

1. **Back up notes outside Qdrant** (E1): new writes recover (ADR 0399), and upkeep backs up pre-upgrade notes (ADR 0403).
2. **Fix the open audit findings** (E2), then run fault experiments between two devices. Needed for R3.
3. **Cut what every request carries** (E3): measured. A four-tool list cost 12% less than the full one with nothing lost; deferral cost more in short sessions. Next: decide which tools a smaller default list keeps, and measure tasks that use the others (the Board, `file_chunks`).
4. **Retrieval**: questions with rare plain words in the lifecycle dataset, the open risk of ADR 0363's floor; replaced decisions marked so they rank below their replacements; the same evaluation on a store of learned conversations.
5. **Folding decided** (E10): measured on learned conversations and docs, with a per-source limit beside it. Folding is removed and no limit is added ([ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md)). Open: an agent evaluation of what a page should show, which the probes cannot measure.
6. **Split the Dispatcher's largest functions** and move the read API out of the MCP adapter, so the code agents run unattended is the easiest to change.
