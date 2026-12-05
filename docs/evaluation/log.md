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
- [ ] Embedding cache for the 100k corpus (Windows Vulkan GPU)
- [ ] Lifecycle runs at 0, 1k, 10k and 100k distractors, with latency and resources
- [ ] Relevance gate: calibrate on the dev split, confirm on the test split
- [ ] Agent pilot: five tasks, three arms, five repetitions (`evals/agents`)
- [ ] Reliability fault injection (`evals/reliability`)
- [ ] CI: fast checks in PR CI, the lifecycle eval on a schedule
- [ ] Scorecard, findings register, roadmap ([scorecard](scorecard.md))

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
  `imprint/chunker.py` is 13% covered because about 350 of its 429 lines (the chonkie semantic and code chunkers) have no caller left; live chunking is `source_memory.spans`.
  `retrieval.py`'s figure is not usable: it changed while the coverage run was in progress.
