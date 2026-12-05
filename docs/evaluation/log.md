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
