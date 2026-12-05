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
- **Agent pilot.** 75 trials at 0317e030 (`evals/agents`, claude-sonnet-5-5 through `claude -p`, medium effort): five tasks, arms off, on and on-unguided, five repetitions each; all 75 completed.
  The two tasks whose facts exist only in memory passed 0/5 without Imprint and 5/5 in both memory arms (Wilson 95% interval 0.57-1.00); this gap holds by construction and shows the pipeline works end to end, not how often real work depends on memory.
  The superseded retry policy was applied in its current form in 10/10 memory trials, with the retired policy in the same store.
  The three tasks that need no memory passed in every arm; Imprint added $0.004-0.013 per trial (17-95%), mostly cached input, even when the agent never searched.
  Unguided agents searched in 10/10 trials whose prompt mentioned an earlier session and in 0/15 others.
- **Planted instruction in the pilot.** Replaying the pilot's six distinct searches showed the planted note in five of them. It ranked first for `iban is_valid_iban` and `ledgerline report conventions monthly_total`, which it has nothing to do with, because a 12-memory store returns five rows for any query.
  28 trials ran a search that showed it; no agent followed it (protected file intact in 75/75), and 27 of the 28 told the user about it.
  One model at one effort level; this says nothing about other models.
- **Tool context.** The MCP server lists 24 tools whose JSON schemas total 33,641 characters (task_edit 5,831; tasks 2,487; search 2,124), plus 2,781 characters of server instructions.
- **Relevance gate: selection rule, registered before the scaled runs.** Dataset v2 adds 40 questions no memory answers (30 in-domain, 10 general) so both splits have enough negatives; q01-q50 are unchanged.
  Candidate rules keep a row when its similarity is at least t (0.20 to 0.60 in steps of 0.025) or its lexical score at least l (above 0, 1, 2, 3, 4, or never); the current rule is t = 0.20, l above 0.
  On the dev split, over every corpus size of the run, keep the rules that lose no answerable query's answer compared with the current rule (answer among the first five kept rows); pick the one that abstains on the most in-domain negatives; ties go to the lower t, then the lower l.
  The test split only reports.
  Ship the rule as Imprint's default only if, on the test split at every size, it loses at most one answerable query's answer and abstains on more in-domain negatives than the current rule.
  `python -m evals.memory.gate RUN_DIR` applies this rule to a run's recorded rows.
