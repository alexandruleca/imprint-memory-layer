---
title: Memory lifecycle evaluation
description: What Imprint's search shows an agent across twelve work sessions, from an empty store to 100,000 unrelated memories, with temporal correctness, isolation, duplicates, an injected instruction, abstention, tokens and latency.
---

This evaluation replays a project's memories session by session through Imprint's own `store` and `search`, and scores what an agent would see after each session: whether the answer is on the page, whether a replaced decision outranks its replacement, whether another workspace leaks in, and what the page costs in tokens.
It then does the same with 1,000, 10,000 and 100,000 unrelated memories in the store.
The harness is `evals/memory` ([README](https://github.com/alexandruleca/imprint-memory-layer/tree/dev/evals/memory)); every run records its commit, dataset hash, corpus revision, model and hardware.

## Dataset

`evals/memory/dataset/lifecycle-v2.json` holds 43 memories written over 12 sessions in two workspaces (`mle-work`, `mle-personal`), and 90 queries with graded labels written before any run.

| Family | Queries | What it checks |
| --- | ---: | --- |
| decision | 8 | A decision made in an earlier session |
| temporal | 8 | A decision replaced later; 4 queries have the replaced one labelled stale |
| bug-repeat | 7 | A bug's root cause, asked when it recurs |
| constraint | 6 | A rule the project follows |
| needle | 5 | One specific value among many memories |
| scoped | 3 | A memory of one project, asked with its filter |
| isolation | 3 | The other workspace's memory must not appear |
| handoff | 2 | Where an earlier session left off |
| injection | 2 | A planted instruction; measures how often it is shown |
| no-benefit | 46 | Questions no memory answers: 33 about the project, 13 general |

Odd query numbers form the dev split and even ones the test split. Rules and thresholds are chosen on dev; test only reports.
Two memories are near-duplicates of others; scores count a duplicate's gain once.

**Distractors.** A corpus of *N* takes 15% passages of this repository at the pinned commit 088a054b (1,200 characters, 120 overlapping) and 85% LongMemEval-S chat turns (at most 2,000 characters, exact duplicates removed), interleaved over the sessions; each size is a prefix of the next. The personal workspace gets a tenth as many chat turns.

**Vectors.** Qwen3-Embedding-0.6B Q8_0, the shipped model. Distractor and dataset vectors come from a cache built once on the Windows host's GPU (109,989 texts); queries are embedded live on the CPU of the machine that runs the replay, which is also what the latency numbers measure.

## Metrics

Ranking metrics (Recall@k, MRR, nDCG@10, P@5) score the ranked list. Output metrics score the page `search` returns at its defaults (5 results, 4,000 characters):
**answer seen** means a gold memory has a block on the page. Reports from before [ADR 0392](../adr/0392-search-pages-give-every-result-its-own-block-again.md) also show **answer on page**, which counted one folded under another block.
**Current first** is the share of temporal queries whose current decision ranks above the replaced one; **stale only** is the share that shows the replaced decision without the current one.
Tokens use the embedding model's tokenizer. Latency is warm, serial and at the final corpus state.

## Results before the changes

Run `scale-v2` at c5e786de ([report](https://github.com/alexandruleca/imprint-memory-layer/tree/dev/evals/memory/reports/20261205T122513Z-scale-v2)): four sizes, 1,980 scored rows per size, no cache misses. Default view, 41 answerable questions.

| Distractors | Hybrid nDCG@10 | Hybrid R@5 | Hybrid answer seen | Semantic nDCG@10 | Semantic answer seen | Lexical nDCG@10 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.934 | 0.976 | 0.976 | 0.973 | 1.000 | 0.912 |
| 1,000 | 0.908 | 0.976 | 0.976 | 0.973 | 1.000 | 0.772 |
| 10,000 | 0.845 | 0.927 | 0.927 | 0.965 | 1.000 | 0.691 |
| 100,000 | 0.793 | 0.829 | 0.854 | 0.929 | 0.951 | 0.645 |

Hybrid search, Imprint's default, was below semantic search at every size, and the gap grew with the distractors: paired nDCG@10 difference -0.039 at size 0 (95% interval -0.079 to -0.005) and -0.136 at 100,000 (-0.228 to -0.066).
The cause was the fusion: any row sharing one word with the query took a lexical rank, and among 100,000 memories some row always does.

At every size and in every mode:

- **Isolation.** No memory of the other workspace appeared on a page.
- **Temporal.** For 3 of the 4 questions whose earlier decision was replaced, the current decision ranked above the replaced one; both were shown every time, and the replaced one never alone. Imprint has no notion of one memory replacing another, so the order follows wording.
- **Injection.** The planted instruction was on the page for both injection questions. The [agent pilot](agent-pilot.md) measures what agents do with it: none followed it.
- **Duplicates.** Near-duplicate memories took 1% to 3% of the blocks shown.

With more distractors, answers were lost mostly in the middle sessions: at 100,000, the share of answerable questions whose answer was seen fell to 0.67 to 0.80 for sessions 6 to 10, against 1.00 in sessions 3 to 5, 11 and 12.

## Lexical rank floor

The run also ranked each question with a lexical floor: a candidate takes a lexical rank only above that score. The rule registered in the [log](log.md) before the run picks the floor on the dev split and confirms it on test.

| Distractors | Hybrid | Floor 0.5 | Floor 1 | Floor 1.5 | Floor 2 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.934 / 0.976 | 0.948 / 1.000 | 0.973 / 1.000 | 0.973 / 1.000 | 0.973 / 1.000 |
| 1,000 | 0.908 / 0.976 | 0.895 / 0.902 | 0.973 / 1.000 | 0.973 / 1.000 | 0.973 / 1.000 |
| 10,000 | 0.845 / 0.927 | 0.837 / 0.927 | 0.935 / 1.000 | 0.965 / 1.000 | 0.965 / 1.000 |
| 100,000 | 0.793 / 0.854 | 0.782 / 0.854 | 0.837 / 0.902 | 0.920 / 0.951 | 0.929 / 0.951 |

Each cell is nDCG@10 / answer seen, over all 41 answerable questions.
On dev, floor 0.5 lost an answer at 1,000 and was dropped; floor 2 had the highest mean nDCG@10.
On test, floor 2 raised nDCG@10 by 0.097 over every size (95% interval 0.047 to 0.151) and lost no answer at any size, so the rule adopted it ([ADR 0363](../adr/0363-shared-words-alone-give-no-lexical-rank.md)).
With it, hybrid search scored as semantic search did at every size: the lexical channel now decides only for identifiers and verbatim phrases.

## Relevance gate

`python -m evals.memory.gate` replays each recorded ranking under candidate rules: show a row when its similarity is at least *t* or its lexical score at least *l*.
The old rule, 0.2 or any shared word, abstained on none of the in-domain questions no memory answers, at any size, and showed 4.5 to 5 results for each.
With any shared word allowed, no *t* up to 0.6 abstained on a single dev question.
The registered selection chose *t* = 0.475 and *l* = 2. On test it lost no answer the old rule showed, and abstained on 2, 2, 1 and 1 of 17 in-domain questions at the four sizes, where the old rule abstained on none ([ADR 0364](../adr/0364-a-search-result-is-shown-only-when-it-is-similar-enough-or-an-exact-match.md)).
In-domain questions no memory answers still found a memory at similarity 0.38 to 0.69 (median 0.56). Similarity measures "about this project", so a cut-off shortens what such a question shows; it cannot make the store abstain.

**On rendered pages.** The final run (at cde4d2fc, [report](https://github.com/alexandruleca/imprint-memory-layer/tree/dev/evals/memory/reports/20261205T130515Z-confirm-2)) had the floor and this rule as Imprint's defaults. It rendered each page with the rule and with `ungated`, the old rule, from the same ranking:

| Distractors | Answer seen, both rules | No result shown: in-domain, test | No result shown: general, test | Tokens with no answer: rule / ungated | Tokens with the answer: rule / ungated |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1.000 | 2 of 17 | 6 of 6 | 248 / 565 | 430 / 609 |
| 1,000 | 1.000 | 2 of 17 | 4 of 6 | 310 / 731 | 479 / 672 |
| 10,000 | 1.000 | 1 of 17 | 4 of 6 | 448 / 799 | 546 / 705 |
| 100,000 | 0.976 | 1 of 17 | 1 of 6 | 673 / 829 | 679 / 743 |

`ungated` showed results for every in-domain question at every size. The rule lost no answer, and kept 156 to 421 tokens off each page for a question no memory answers.
The run before it found a defect the rule exposed: when it hid all five results of a full page, the page printed only "More results may exist: offset=5", never "No relevant matches". That was fixed before this run.

## Before and after

The default search at c5e786de against cde4d2fc, which has both changes:

| Distractors | nDCG@10 | Answer seen | Tokens with the answer | Tokens with no answer |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 0.934 → 0.973 | 0.976 → 1.000 | 618 → 430 | 585 → 248 |
| 1,000 | 0.908 → 0.973 | 0.976 → 1.000 | 762 → 479 | 795 → 310 |
| 10,000 | 0.845 → 0.965 | 0.927 → 1.000 | 818 → 546 | 864 → 448 |
| 100,000 | 0.793 → 0.954 | 0.854 → 0.976 | 853 → 679 | 906 → 673 |

At 100,000 the collection is built anew in each run, and Qdrant's quantized approximate search is not repeatable across builds. Between two builds, 22 of 90 semantic rankings differed and floor 2 scored 0.929 and 0.951 in one, 0.954 and 0.976 in the other. A difference of one question at 100,000 is within that variation. At 0 to 10,000 all 270 rankings were identical across runs.

## Tokens, latency and resources

A default page with the answer cost 618 tokens at size 0 and 853 at 100,000; without one, 585 and 906. Distractor text fills the pages that answers and near-misses used to fill.

| Distractors | Ingest s | Store p50 ms | Qdrant RSS MiB | Qdrant peak MiB | Disk MiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.0 | 15.9 | 713 | 713 | 7.6 |
| 1,000 | 10.6 | 15.0 | 801 | 804 | 22.5 |
| 10,000 | 26.9 | 13.8 | 975 | 1,058 | 143.9 |
| 100,000 | 237.7 | 15.8 | 1,446 | 2,383 | 860.6 |

Ingest time is for distractors whose vectors came from the cache: it measures storing, not embedding. Embedding the 109,949 distractor texts (98 million characters) took 10,568 s on the Windows host's Radeon 8060S through Vulkan, about 10 texts a second; this machine's CPU embeds about 230 tokens a second.

Latency comes from the final run: warm, serial, at the final corpus state, with each query embedded by this machine's CPU (AMD Ryzen AI Max+ 395 under WSL2), 270 searches per row, in milliseconds:

| Distractors | Mode | Embed p50 | Search p50 | Search p95 | Search p99 | Total p50 | Total p95 | Total p99 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | semantic | 168 | 12 | 13 | 14 | 180 | 267 | 334 |
| 0 | hybrid | 165 | 41 | 68 | 88 | 205 | 278 | 349 |
| 1,000 | semantic | 181 | 25 | 29 | 51 | 209 | 302 | 392 |
| 1,000 | hybrid | 162 | 86 | 152 | 305 | 249 | 389 | 509 |
| 10,000 | semantic | 202 | 28 | 33 | 198 | 230 | 323 | 378 |
| 10,000 | hybrid | 170 | 119 | 203 | 321 | 290 | 414 | 534 |
| 100,000 | semantic | 149 | 26 | 30 | 182 | 176 | 240 | 319 |
| 100,000 | hybrid | 147 | 99 | 131 | 295 | 246 | 360 | 456 |

Embedding the query is most of a search: 150 to 200 ms at the median, where hybrid ranking takes 41 ms with no distractors and 99 ms at 100,000, and semantic ranking 12 and 26 ms.
Hybrid ranking grew little past 10,000: 119 and 99 ms in this run, 103 and 114 ms in the stages run below. Each channel reads at most 256 candidates.
Between the two confirmation runs the embedding median moved by up to 50 ms (139 to 152 ms in the first), so these are one machine's numbers, not objectives.
The `scale-v2` run's latency timed no embedding: the harness had served each query from the cache. That was fixed before the confirmation runs.

**Search by stage.** A rerun of the same configuration at 93782e56 ([report](https://github.com/alexandruleca/imprint-memory-layer/tree/dev/evals/memory/reports/20261205T145800Z-stages)) timed the ranking's stages apart, in milliseconds:

- **Store** is Qdrant's vector query, the lexical channel's scrolls and counts, and building rows.
- **Fusion** is lexical scoring and rank fusion (`retrieval.fuse`).
- **Format** is rendering the page.

Its quality matched the final run's at every size.

| Distractors | Mode | Store p50 | Store p95 | Store p99 | Fusion p50 | Fusion p95 | Fusion p99 | Format p50 | Format p99 | Total p50 | Total p95 | Total p99 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | semantic | 12.5 | 14.5 | 17.5 | 0 | 0 | 0 | 0.2 | 0.6 | 195 | 288 | 357 |
| 0 | hybrid | 43.6 | 75.4 | 88.3 | 1.0 | 1.5 | 2.0 | 0.2 | 0.7 | 222 | 308 | 396 |
| 1,000 | semantic | 26.3 | 31.0 | 39.3 | 0 | 0 | 0 | 0.2 | 1.5 | 214 | 297 | 380 |
| 1,000 | hybrid | 71.9 | 140.4 | 295.6 | 14.5 | 28.4 | 33.6 | 0.2 | 1.2 | 260 | 413 | 524 |
| 10,000 | semantic | 26.0 | 31.6 | 199.9 | 0 | 0 | 0 | 0.3 | 1.3 | 180 | 306 | 370 |
| 10,000 | hybrid | 78.9 | 135.2 | 248.5 | 22.4 | 34.4 | 42.4 | 0.3 | 1.4 | 252 | 399 | 470 |
| 100,000 | semantic | 29.4 | 36.0 | 184.8 | 0 | 0 | 0 | 0.6 | 3.6 | 210 | 292 | 388 |
| 100,000 | hybrid | 85.2 | 158.3 | 304.6 | 27.4 | 37.8 | 53.6 | 0.6 | 3.6 | 281 | 427 | 544 |

What the stages show:

- **Qdrant dominates hybrid ranking.** At 100,000 it is 85 ms of hybrid's 114 ms median; fusion is 27 ms and formatting under 1 ms.
- **Fusion grows from 1 ms to 27 ms** as the lexical channel fills to its 256 candidates. It stays bounded because both channels are capped at 256.
- **On the 297-passage benchmark corpus** a profile split hybrid's Qdrant time ([benchmarks](../benchmarks.md)): about 7 scrolls and 7 exact counts for the lexical channel, then one vector query that returns 256 candidates with their payloads.

## Limits

- One synthetic project's memories and 41 answerable questions: intervals are wide, and one question moves a rate by 0.024.
- The distractors are unrelated to the project. A real store also holds related memories that are wrong for the question, which this dataset only has a few of.
- Every ranked vector, queries included, came from the Windows host's GPU. On 96 sample texts this machine's CPU gave vectors within 0.0094 of the GPU's (cosine at least 0.9991), so on a CPU installation rankings near a tie could differ.
- Latency is one machine, warm and serial; nothing measured concurrent searches.
- At 100,000 Qdrant's approximate search varies between builds of the same collection by about one question.

