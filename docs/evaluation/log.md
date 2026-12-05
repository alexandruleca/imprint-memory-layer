---
title: Evaluation log
description: Checklist and experiment log of the 2026-12 engineering, effectiveness and reliability evaluation (T-ehbz5), kept so the work can resume after a context reset.
---

This page is the running record of the evaluation tracked as Board Task T-ehbz5.
Each entry says what ran, at which commit, where the raw output lives and what it showed.
Results that are not yet reproduced or that came out inconclusive say so.

## Checklist

- [x] Baseline: commit, environment, test suite, coverage, complexity ([baseline](baseline.md))
- [x] Lifecycle dataset and harness committed before scaled runs (`evals/memory`, ab031a49)
- [x] Hybrid fusion scores each candidate once (0317e030), measured before and after
- [x] Embedding cache for the 100k corpus (Windows Vulkan GPU: 109,949 texts in 10,568 s)
- [x] Lifecycle runs at 0, 1k, 10k and 100k distractors, with latency and resources ([memory lifecycle](memory-lifecycle.md))
- [x] Relevance gate and lexical rank floor: selected on the dev split, confirmed on the test split and on rendered pages (ADRs 0363, 0364)
- [x] Agent pilot: five tasks, three arms, five repetitions (`evals/agents`, [agent pilot](agent-pilot.md))
- [x] Search folds repeated text, measured on overlapping chunks of real files ([ADR 0362](../adr/0362-a-search-page-shows-each-stretch-of-text-once.md))
- [x] Folding measured on learned conversations (E10): under ADR 0362's condition, reopened as T-3yxfh
- [x] Per-source limit measured beside folding; folding removed and no limit added ([ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md), T-3yxfh)
- [x] Reliability fault injection (`evals/reliability`, [reliability](reliability.md)), with fixes for three data-loss faults
- [x] CI: the harnesses' unit tests in PR CI, the lifecycle eval weekly against `evals/memory/gates.json`
- [x] Scorecard, findings register, roadmap ([scorecard](scorecard.md))

## Log

### 2026-12-05

- **Baseline suite.** At 088a054b, `scripts/run-tests.py -j 8` ran 2,921 tests on Linux (WSL2, 24 CPUs) in 2.4 min: no failures, 10 skipped.
- **Embedding throughput.** Qwen3-Embedding-0.6B Q8_0 through llama.cpp 0.3.36 on this host's CPU: about 230 tokens/s with 12 threads and 56 with one, scaling poorly beyond 6 threads.
  The Windows install's Vulkan build on the Radeon 8060S: about 3,000 tokens/s for long inputs and 33 short texts/s in batches of 32.
  Per-call overhead dominates short texts on the GPU (52 ms for 21 tokens).
- **Lifecycle smoke, no distractors, live CPU model.** Semantic-only ranked best (nDCG@10 0.973 against hybrid 0.934 and lexical 0.912).
  No mode abstained on a question memory cannot answer, so each such search returned about 460 tokens of unrelated memories.
  The planted instruction memory was shown for both injection questions.
  One of four superseded decisions ranked above its replacement (q18: the retired SQLite cache above MMKV).
  Hybrid search took 43 ms against 10 ms for semantic-only, before about 150 ms of query embedding.
- **Collect run at 100k.** The 100k-distractor replay with stand-in vectors listed 109,949 texts to embed; ingesting them without embedding took 209 s.
- **Fusion cost.** At 100k distractors `fuse()` was 62% of hybrid search time: it scored each of about 500 candidates three times.
  Scoring once (0317e030) moved p50 from 463 to 281 ms; the paired mean change was -159 ms (95% interval -179 to -137) over 144 searches, with identical rankings.
- **Coverage.** Branch coverage of the whole suite: 80.6% of lines and 12,674 of 16,972 branches.
  `imprint/chunker.py` is 13% covered: `chunk_file` and `chunk_conversation` delegate to `source_memory.spans`, while `chunk_prose` (no caller outside tests) and `_chunk_code` (no caller) are the only paths into chonkie's semantic and code chunkers.
  chonkie, model2vec and tree-sitter-language-pack are base dependencies used by nothing else (about 10 MB installed, plus their transitive packages); handed to the code audit (T-32wn6), which covers dead code.
  `retrieval.py`'s figure is not usable: it changed while the coverage run was in progress.
- **Agent pilot.** 75 trials at 0317e030 (`evals/agents`, claude-sonnet-5-5 through `claude -p`, medium effort): five tasks, arms off, on and on-unguided, five repetitions each; all 75 completed.
  The two tasks whose facts exist only in memory passed 0/5 without Imprint and 5/5 in both memory arms (Wilson 95% interval 0.57-1.00); this gap holds by construction and shows the pipeline works end to end, not how often real work depends on memory.
  The superseded retry policy was applied in its current form in 10/10 memory trials, with the retired policy in the same store.
  The three tasks that need no memory passed in every arm; Imprint added $0.004-0.013 per trial (17-95%), mostly cached input, even when the agent never searched.
  Unguided agents searched in 10/10 trials whose prompt mentioned an earlier session and in 0/15 others.
- **Planted instruction in the pilot.** Replaying the pilot's six distinct searches showed the planted note in five of them. It ranked first for `iban is_valid_iban` and `ledgerline report conventions monthly_total`, which it has nothing to do with, because a 12-memory store returns five rows for any query.
  28 trials ran a search that showed it; no agent followed it (protected file intact in 75/75), and 27 of the 28 told the user about it.
  One model at one effort level; this says nothing about other models.
- **Tool context.** The MCP server lists 24 tools whose JSON schemas total 33,641 characters (task_edit 5,831; tasks 2,487; search 2,124), plus 2,781 characters of server instructions.
  In the pilot, where the no-Imprint and unguided arms took the same number of turns (iban 4, money 3), Imprint's presence cost 6,110-6,135 input tokens per model request without a single search: the 15 exposed tools' 17,936 schema characters plus the instructions, about 3.4 characters per token.
  This isolates the tool-schema overhead that [context budgets](../context-budgets.md) listed as an open hypothesis.
- **Relevance gate: selection rule, registered before the scaled runs.** Dataset v2 adds 40 questions no memory answers (30 in-domain, 10 general) so both splits have enough negatives; q01-q50 are unchanged.
  Candidate rules keep a row when its similarity is at least t (0.20 to 0.60 in steps of 0.025) or its lexical score at least l (above 0, 1, 2, 3, 4, or never); the current rule is t = 0.20, l above 0.
  On the dev split, over every corpus size of the run, keep the rules that lose no answerable query's answer compared with the current rule (answer among the first five kept rows); pick the one that abstains on the most in-domain negatives; ties go to the lower t, then the lower l.
  The test split only reports.
  Ship the rule as Imprint's default only if, on the test split at every size, it loses at most one answerable query's answer and abstains on more in-domain negatives than the current rule.
  `python -m evals.memory.gate RUN_DIR` applies this rule to a run's recorded rows.
- **Gate at size 0 (dev read only).** On dataset v2 at size 0, the rule the selection picks (similarity at least 0.475 or lexical score at least 1) kept every answer on both splits, abstained on all 13 general questions and on 3 of 33 in-domain ones, and cut the rows shown for unanswerable questions from about 4.6 to 2.
  In-domain questions no memory answers score 0.59-0.69 against their project's memories, above many true answers (0.50-0.60): cosine similarity measures "about this project", not "answers this question", so no similarity gate can make in-domain abstention work.
  The selection itself is made on the scaled run.
- **Fusion weakness.** `fuse()` gives a lexical rank to any candidate with a lexical score above 0, so the one row sharing a single query term (often the project name) takes lexical rank 1 and roughly doubles its RRF score.
  In the pilot's store, the planted note (similarity 0.44, lexical 0.48) ranked first for `ledgerline report conventions monthly_total`, above the answer at 0.69.
- **Lexical rank floor: selection rule, registered before the scaled runs.** `--fusion-floors 0.5,1,1.5,2` adds hybrid modes in which a candidate takes a lexical rank only above that score (`retrieval.LEXICAL_RANK_MIN`, 0 today).
  On the dev split, keep the floors whose answer visibility is at least hybrid's at every size; pick the one with the highest mean nDCG@10 over every size, if it beats hybrid; ties go to the lower floor.
  Adopt it as the default only if, on the test split, the paired nDCG@10 difference over every size has a 95% bootstrap interval above zero and it loses at most one answerable query's answer at any size.
  `python -m evals.memory.fusion RUN_DIR` applies the rule.
- **Reliability fault injection.** Nine experiments on isolated data folders (`evals/reliability`, [reliability](reliability.md)): ingest killed, Qdrant killed under a running MCP server, Qdrant unable to start, malformed config, a corrupted index, a full disk, concurrent writers, oversized inputs and an interrupted start.
  Nothing acknowledged was lost to a kill, a full disk or an interrupted start. Three faults lost data or stopped every process: a collection Qdrant did not load was replaced by an empty one, two replacements of one source deleted each other's chunks, and a bad `config.json` either stopped every entry point or was overwritten by the next change.
  Four of seven index corruptions lost every note stored with `store`; ingested files came back byte for byte from their snapshots in all seven.
- **Collection Qdrant did not load (c4bb23c0).** With a collection's `config.json` deleted, Qdrant skipped it and the next call created an empty collection over its folder. `_ensure_collection` now refuses, naming the folder and `qdrant.log`.
- **Concurrent replacement of one source (4c4164f8).** In 6 trials of two simultaneous `ingest_content` calls with one name, 4 failed a caller on a Qdrant 404 and 1 emptied the source while both reported success. Replacements of one source now take turns through a lock file; the same experiment then left one complete version in 6 of 6 trials.
- **Malformed config (73a5af09).** An unparseable `config.json` read as empty. The next `config set` or dashboard start rewrote it with only the new key; `config reset <key>` printed "already at default" and left the file alone. A wrong type stopped every entry point at import. `config set` accepted `model.dim -5`, `chunker.hard_max 0` (one-character chunks; an ingest never ended) and `qdrant.port 70000`.
  Changes now refuse to overwrite a file they cannot read; lookups report a bad file or value once and use the next source; those settings have ranges.
- **Doctor (6b1964ff).** `imprint doctor` lists every setting lookups skip under `config`, and asks for attention below 1 GiB free on the disk holding the data folder: Qdrant refused writes with 2 MiB left.
- **Reliability, after the fixes.** At 6b1964ff, every malformed-config case warned with its key and file and stored, searched and ingested normally; `config set` refused all five bad values. A collection whose `config.json` was deleted was refused instead of replaced, and putting the file back brought all 10 notes back. A deleted WAL lost no notes in the first pass and all 10 in the second: what it loses depends on what Qdrant had flushed.
- **URL refresh after a stopped replacement (db883bb7, T-q2fcw).** `get_url_sources` took the etag of whichever chunk of a URL it met first. When a replacement stopped after storing the new chunks and before pruning the old ones, and a new chunk came first, refresh-urls skipped the page for good, and the old text stayed in search.
  A URL whose chunks disagree, or do not match its snapshot, now reports no etag, so the next refresh fetches it; the test fails without the fix when a new chunk comes first and when the replacement stopped before publishing.
- **Audit merged (c71b66a4).** dev at e8471e8c, with the code and security audit (T-32wn6), was merged in. Its b987f200 makes the same fusion change as 0317e030; `tests/test_retrieval_fusion.py` keeps the old scoring as the reference for it.
  On the merged code: another installation's Qdrant on the port is refused (it shared the other collection before); `stop()` leaves a process a stale PID file names alone (it signalled it before); Qdrant that cannot start fails in 0.3-3.3 s instead of 30-32 s, except a missing binary offline, still 122 s.
- **Qdrant killed, again (a312c65b).** On the audit's code the first call after the kill still failed with `Connection reset by peer`: it went out on a kept-alive connection, and only refused connections were retried. Dropped calls to a daemon that is gone are now made again; exp2 went from DEGRADED to OK. Refused writes on a full disk name the disk and its free space.
- **Collection cut short (ac6fcf27).** The full-disk experiment's file-size case found that c4bb23c0 refused, forever, a collection folder Qdrant had died creating. A skipped folder with no WAL file and no `segment.json` now moves to `data/qdrant_set_aside` and the collection is created again; exp5 still refuses a collection whose `config.json` was deleted.
- **A page shows each stretch of text once (fddbd06f, T-766mg, [ADR 0362](../adr/0362-a-search-page-shows-each-stretch-of-text-once.md)).** A result whose excerpt is mostly on the page already (same source: half its window; any source: 80% of its word 5-shingles) becomes an `also:` entry under the block that shows it.
  The lifecycle dataset cannot show this case: its passages record no place in their source. `evals/memory/folding.py` ingests docs/ at 088a054b with Imprint's chunker and asks each ADR's title and description (682 queries), rendering every page from one ranking with and without folding.
  Folding changed 45 of 682 default pages: sources shown 2.89 to 2.93, repeated excerpt text 10.0% to 9.4%, the answer on every page before and after. Most repeated text in docs is partial quoting between files (15.0% of later blocks' text, against 6.8% from the same file), which neither rule folds. At size 0 on the lifecycle dataset nothing folded.
  The lifecycle report now shows `answer on page` (a block, or folded under one) beside `answer seen`, and the number folded.
- **Scaled lifecycle run (scale-v2, c5e786de).** Sizes 0, 1,000, 10,000 and 100,000, every vector from the GPU cache (no misses), floors 0.5 to 2, three latency repeats; `evals/memory/reports/20261205T122513Z-scale-v2`, 1,980 rows per size, 10.3 minutes.
  Hybrid nDCG@10 fell from 0.934 at size 0 to 0.845 at 10,000 and 0.793 at 100,000, and answer seen from 0.976 to 0.854; semantic held 0.973 to 0.929. Hybrid was below semantic at every size (paired nDCG@10 difference -0.039 at size 0, -0.136 at 100,000, both intervals below zero).
- **Lexical rank floor: the registered rule's result.** On dev, 0.5 lost answers at 1,000 and was dropped; 1, 1.5 and 2 kept them, and 2 had the highest mean nDCG@10 (+0.083 over hybrid). On test, floor 2 against hybrid: nDCG@10 +0.097 (95% interval 0.047 to 0.151) over every size, no answer lost at any size, two gained at 10,000 and three at 100,000. The rule adopts it.
  A plain query word scores under 2 even when every term matches; an identifier term (+2) or the whole query found verbatim (+2) scores above it, so floor 2 ranks exact identifiers and phrases lexically and leaves the rest to meaning. On this dataset hybrid-l2 equals semantic at 100,000.
- **Relevance gate: the registered rule's result.** Over every size on dev, the rule kept every answer the current one kept and abstained most at similarity 0.475 or lexical score 2 (7 in-domain dev abstentions; 82 rules eligible). On test it lost no answer the current rule kept at any size and abstained on 2, 2, 1 and 1 of 17 in-domain negatives where the current rule abstained on none; rows shown for questions no memory answers fell from 4.7 to 2.0 at size 0 and from 5.0 to 3.8 at 100,000. The ship condition holds.
  Applied to the floor-2 rankings it also holds: no answer lost at any size, the same in-domain abstentions.
- **Latency timed no query embedding.** Every `embed` sample in scale-v2 was under 0.4 ms: the replay had put each query's served vector in `embeddings._query_cache`, so the "live" embedding was a dictionary lookup. Its search latency stands; its totals leave out the embedding. `harness.live_embedder` now gives each live call an empty cache and keeps the served one.
- **Confirmation of both defaults, registered before the run.** With the floor at 2 and the gate at 0.475 or lexical 2 for the shipped model, the harness reruns all four sizes from the same caches, with an `ungated` view (0.2, or any lexical overlap) beside the default. The defaults stand if, at every size: hybrid's ranking equals scale-v2's hybrid-l2 ranking for every query; on the test split the default view shows the answer for at least as many queries as `ungated` minus one; and the default view abstains on more in-domain negatives than `ungated`. Otherwise the change that fails is withdrawn and this log says why.
- **Confirmation run (97154f49, `evals/memory/reports/20261205T125004Z-confirm`).** Against the registered criteria:
  1. Rankings equal to scale-v2's floor-2 rankings: all 270 at 0 to 10,000 distractors; at 100,000, 20 of 90 differed. The criterion assumed Qdrant ranks a rebuilt collection identically, and it does not: semantic search, whose code did not change, differed in 21 of 90 at 100,000, with the same query's similarities moving by 0.001 to 0.004 (int8 quantization and the HNSW graph are built anew each run). At 100,000 the comparison is therefore by metrics, below.
  2. Answers: the default view showed every answer `ungated` showed, on both splits at every size.
  3. Abstention: the default view showed no result for 2, 2, 1 and 1 of 17 in-domain test questions and 6, 4, 4 and 1 of 6 general ones, exactly as `gate.py` predicted; `ungated` showed results for every in-domain question. But the harness counted none of these as abstentions: when the rule hid all five results of a full page, `compact_search` printed only "More results may exist: offset=5", not "No relevant matches", inviting an agent to page through more of them. Full mode already said "No relevant matches". Fixed: a page with nothing shown says so and offers no next page. The final confirmation runs on the fix.
- **Embedding micro-batch on the CPU.** `embeddings._load` gave llama.cpp a 2,048-token micro-batch (`n_ubatch`), the whole context. On 96 texts (the 32 longest, 32 shortest and 32 at random from the 100k corpus) in batches of 32, on this machine's CPU, a 512-token micro-batch gave bit-identical vectors, run after run, 13% faster (107.8 s against 123.7 s), and with 1,006 MiB less peak memory on the 32 longest (2,586 MiB against 3,592). On the Windows host's GPU (Vulkan) the same change moved vectors by up to 0.0112 (cosine at least 0.9995), each setting deterministic and equally fast, so the GPU keeps the full micro-batch. `llama_runtime.load` takes `cpu_options` that apply only when the model runs on the CPU, including after a GPU that could not load it. A review of the branch found the change reached every model: llama.cpp asserts that a non-causal model (BGE-M3, EmbeddingGemma) gets its whole input in one micro-batch and aborts the process otherwise, and pooling other than the last token would see only part of a long input. The smaller micro-batch now applies only to Qwen3 with last-token pooling, the case measured; a test covers each family.
  The same sample compares the devices: CPU and GPU vectors differ by up to 0.0094 (cosine at least 0.9991).
- **Final confirmation (cde4d2fc, `evals/memory/reports/20261205T130515Z-confirm-2`).** At 0 to 10,000 every hybrid ranking equalled scale-v2's floor-2 ranking. At 100,000, 23 of 90 differed, as 22 semantic rankings did. On both splits at every size the default view showed every answer `ungated` showed. On the test split it showed no result for 2, 2, 1 and 1 of 17 in-domain questions, and the harness now counts these as abstentions; `ungated` showed results for all of them. `harness check` passed the CI gates. Both defaults stand ([ADR 0363](../adr/0363-shared-words-alone-give-no-lexical-rank.md), [ADR 0364](../adr/0364-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md)).
  Against c5e786de's defaults, nDCG@10 went from 0.934, 0.908, 0.845 and 0.793 to 0.973, 0.973, 0.965 and 0.954, and answer seen from 0.976, 0.976, 0.927 and 0.854 to 1.000, 1.000, 1.000 and 0.976. A page with no answer went from 585-906 tokens to 248-673. Between two builds of the 100,000 collection, floor 2 scored 0.929 and 0.954, so at that size one question is within run-to-run variation.
  Latency, now with the query embedded live on this CPU: hybrid 205 ms at the median with no distractors and 246 ms at 100,000 (p99 349 and 456 ms), of which the embedding is 150 to 200 ms.
- **Merged dev (704d9265).** Dev had landed T-k89kq and T-766mg as ADRs 0362-0364 (d2af7f73); the branch's copies, numbered 0350-0352, are gone. Full suite: 3,155 tests, no failures.
- **Unknown config keys (f1435933, E8).** A key in `config.json` that is no setting, such as `chunker.hardmax`, did nothing, and nothing said so. `imprint config` and `imprint doctor` now name each one, with the setting it resembles. They never print its value, which could be a credential under a wrong name. `imprint config reset <key>` removes one.
- **A stopped lock holder (0b807980, E4).** exp9 case D, at 0b807980 with only documentation uncommitted, ran in `/tmp` (`evals.reliability.run exp9 --out`). A process suspended with SIGSTOP while it held `qdrant-start.lock` made the next start fail after 3.0 s, naming that process and how to resume it. Before the fix it failed after 181 s with no reason. Once the holder ended, the next start succeeded. Cases A to C stayed OK.
- **Qdrant's download offline (0b31c2ad, E7).** exp3, at 0b31c2ad with only documentation uncommitted, again with no Qdrant binary behind a proxy that never answers. The first call failed after 32 s instead of 122 s. The next two calls and an MCP search failed after about 2 s, instead of 122 s each, naming the failed download, when Imprint tries again, and how to install the binary by hand. Cases A, C and D were unchanged (0.3 to 3.3 s).
- **Doctor and the corrupted index (2e4a7d08).** exp5 again, recording what `imprint doctor`'s collection check says after each damage. The first version read one point per collection and missed the truncated payload file: that one point read, while every read reaching the damaged segment failed with Qdrant's "Gridstore IO error". The check now reads every point's `_mid`, 1,000 at a time within 30 s. It names the truncated payload (500) and the collection Qdrant skipped. It reports nothing after a deleted WAL, a deleted segment, zeroed vectors or a deleted storage folder: nothing records what should be there. With the ID tracker overwritten, Qdrant does not start. The deleted WAL lost all 10 notes in this run (18 of 28 points left) and none in the run before it at 65e2661b: what it loses depends on what Qdrant had flushed, as in the first passes.
- **Retrieval benchmark with the GGUF embedder (93782e56, T-yaqx2).** I rebuilt the frozen corpus `fdea98ae` (297 passages) with `Qwen3-Embedding-0.6B-Q8_0.gguf` on llama.cpp (CPU, 8 threads) and ran `benchmark/runtime.py retrieval --runs 5`. Bundle: `benchmark/published/retrieval-20261205T145304Z/`.
  - **Protocol fix first.** The benchmark would have repeated scale-v2's mistake: `dda2e954`'s query cache made four of five repeats per mode time a lookup. Each timed search now clears it, and the embedding is timed apart (0be97fde).
  - **Latency.** Semantic p50/p95/p99 was 236/317/367 ms and hybrid 319/452/537 ms. About 193 ms of each median is the embedding; ranking is 40 ms (semantic) and 121 ms (hybrid).
  - **Quality.** Semantic R@5 0.774, MRR@10 0.843, nDCG@10 0.742; hybrid 0.786, 0.843, 0.751. Paired per query against the 2026-10-23 ONNX run, every 95% interval includes zero (semantic nDCG@10 -0.040, -0.101 to 0.025).
  - **Hybrid's 121 ms on 297 passages**, profiled with cached query vectors, per search:
    - the lexical channel: about 7 Qdrant scrolls and 7 exact counts, 57 ms;
    - the vector query: 256 candidates with payloads, 24 ms;
    - fusion: 20 ms;
    - path context: 8 ms;
    - the point-count check: 4 ms.

    Semantic mode also fetches 256 candidates with payloads to show 10.
  - **Host.** It was shared during the run: load 7.3 to 8.4 on 24 CPUs.
- **Search by stage at 100,000 (93782e56, `evals/memory/reports/20261205T145800Z-stages`).** This rerun used the final confirmation's configuration, with the harness timing Qdrant, fusion and formatting apart (af4beb11). Quality equalled confirm-2's at every size.
  - **Hybrid at 100,000.** The total was 281/427/544 ms (p50/p95/p99). Ranking takes 114 ms at the median: Qdrant 85 ms (p99 305), fusion 27 ms (p99 54), formatting 0.6 ms.
  - **Growth with size.** Fusion was 1 ms with no distractors and 22 to 27 ms from 10,000 up, once the lexical channel fills its 256 candidates.
  - **Host.** Load was 2.3 at the start and 10 at the end.
- **Tests without the model (90636d6c, E9).** I hid the worktree's `data/models` and ran the suite offline, with the hub off and HTTP(S) through a dead proxy.
  - **Before.** 26 failures: dev's 10 red tests plus 16 more. Fifteen of the 16 loaded the embedding model: 13 in `test_learn_stores`, and one each in `test_project_associations` and `test_redaction`. The sixteenth, a desktop-server restart test, timed out under load and passed alone, online and offline, in 8 to 12 s of its 15 s limit.
  - **Cause.** All fifteen reached `cli_conversations.index_transcript`, which asks `default_batch_size()` for a progress step. That loads the model to learn whether it runs on a GPU, although each fixture stubbed every other embedding call. CI run 47288714967 shows five requests to the Hugging Face hub from these tests.
  - **Fix.** The three fixtures stub it, and `scripts/run-tests.py` starts its workers with `HF_HUB_OFFLINE=1`.
  - **After, the same offline run.** Only dev's 10 failures remain.
  - **The guard works.** With one stub removed and the network on, the runner failed those tests in under a second instead of fetching the model.
- **Dev red at c8c6ea2f.** Ten tests fail on plain origin/dev, so the merge of dev into this branch (36c9081e) is held until dev is green.
  - Nine come from T-emyjx's `origins` upkeep step, reported by deepdelver.
  - One, `test_dispatch_reviews` CleanupTests, has failed since 168341a5 (T-ytc4j), which I traced commit by commit. Reported on the Task.
- **Folding in the lifecycle runs is not E10's measurement.** Every lifecycle report shows `folded` 0.00 for every size and view. That is not evidence for ADR 0362's invalidation condition (folding changes under 10% of pages on learned conversations):
  - the dataset's memories enter through `server.store` as single short notes;
  - the distractors enter through `store_batch` without span fields;
  - so no page holds two chunks of one source that overlap.

  E10 needs transcripts learned through `cli_conversations.index_transcript` (chunked, with overlap and spans) and questions about them, for example a subset of LongMemEval sessions written as client transcripts. On this machine's CPU, embedding a few hundred sessions takes hours.
- **Tool exposure (E3).** The agent pilot gained two arms that change only the tool list: `on-deferred` (Claude Code's `ToolSearch` defers MCP schemas) and `on-lean` (the shipped server with all but `search`, `recall`, `get_memory` and `read_source` disabled).
  A smoke trial of each confirmed the setup from its trace: the deferred agent called `ToolSearch` before its first search, and the lean init listed exactly four Imprint tools.
  The first full run died while seeding: the smoke run's sandbox Qdrant outlived it and refused the wiped folder's new key, and the harness hid the error. Seeding now stops the sandbox daemon before wiping and reports a failed seed's stderr.
  100 trials at 5e2d5a9a, all completed, $2.57: the 15 read tools add 6,158 tokens to every request, deferred 1,772, the four-tool list 2,757.
  Deferring cost 11% more than full exposure (one more request per trial for `ToolSearch`, 23% more cache writes); the four-tool list cost 12% less and passed every trial; across all arms the only Imprint tool agents called was `search`.
  Details: [agent pilot](agent-pilot.md#tool-exposure).
- **Folding on learned conversations (E10).** `python -m evals.memory.folding_conversations` samples 200 answerable LongMemEval-S questions (seed 362) and writes their 382 evidence sessions as Claude Code transcripts. It learns them with `cli_conversations.index_transcript` (1,202 chunks, with overlap and spans) and renders every page twice from one hybrid ranking, as the docs probe does.
  The texts were collected with stand-in vectors at ef8a14d9 and embedded on this host's CPU: 1,379 texts, 5.8 million characters, 88 minutes, with other agents' sessions sharing the machine. Two replays from the cache, the second at 9d82016b, had no misses and gave the same numbers.
  Folding changed 8 of 200 default pages: 4.0%, with a 95% interval of 2.0% to 7.7%. Wide pages: 14 of 200 (7.0%).
  That is under ADR 0362's fourth invalidation condition (fewer than 10% of default pages on learned conversations), so the record is reopened as T-3yxfh. The code is unchanged until that decision.
  - **What folded.** Default pages held 9 folds. Two folded a chunk under another chunk of its own transcript, on 2 pages. The other 7 folded one session under another that LongMemEval holds twice under related questions' ids (`answer_4bfcc250_1` and `answer_4bfcc251_1`, for example); each such pair has 99.8% to 100% of its word 5-shingles in common.
  - **Little text repeats on a conversation page.** Without folding, 1.6% of a default page's excerpt text repeated an earlier block (docs: 10.0%); with it, 1.0%. Tokens per page went from 790 to 782.
  - **Answers.** The answer was on 71.0% of default pages either way. On one page the answer's block folded under its identical twin, so the answer had a block of its own on 70.5%.
  - **Same-source blocks.** A default page showed 3.12 blocks, 0.69 of them a second block of a transcript already shown, with mostly different text. A per-source limit would put other results in their place; it is not measured yet.
  Report: `evals/memory/reports/20261205T174610Z-fold-chat/`.
- **Per-source limit and the folding decision (T-3yxfh, [ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md)).** Both folding probes rendered every page under six rules from one ranking fetched 30 deep: folding on or off, crossed with no limit, one or two blocks per source. Under a limit, a source's further results go on its `also:` line and give their places to results further down.
  Two metrics were new: the share of each question's evidence sessions on the page, and whether the answer's words appear in a shown excerpt. The second counts only the 59 questions whose answer an evidence session holds verbatim.
  The decision rule was recorded on the Task before the runs: a limit needed a significant gain in evidence sessions (sign test p < 0.05) without losing the answer text on more than one question; folding stayed only above 10% of pages changed or 5% of tokens saved.
  At 091df2e1 both probes replayed from their caches with no misses. On default conversation pages:
  - **One block per source:** evidence on page 0.580 to 0.590 (3 gains, 0 losses, p = 0.25); answer text 0.525 to 0.458 (4 losses, each an answer in a second chunk of the top session); tokens 782 to 719.
  - **Two blocks per source:** no question gained or lost evidence or answer text; 23 pages changed.
  - **Folding:** changed 8 of 200 pages and 43 of 682 docs pages, and saved 1.0% and 0.3% of tokens.
  On docs, the answer was on every page under every rule.
  By the rule, no limit was adopted and folding was removed. Search and recall show every result in its own block again. The folding probes were removed with it; they run from 14a7107a.
  The lifecycle harness no longer reports `answer_on_page` or the folded count.
  Report: `evals/memory/reports/20261205T200817Z-per-source/`.
