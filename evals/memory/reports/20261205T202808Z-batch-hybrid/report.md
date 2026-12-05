# Hybrid search candidate reads (T-ef54f)

Before is `9bb12287722ab3a288c5a7553b6df366d38b390f`.
After is `38692380c0531ab3ffaac6ce918f42856f785e15`.

The lifecycle harness replayed 12 sessions at each of 0, 10,000 and 100,000
distractors in the work workspace. Both implementations ran each query against the
same Qdrant collection during the replay. The harness served the same cached
Qwen3 query vectors to both variants. Each latency sample used the final
collection for its corpus size. The harness shuffled the query order and
interleaved variants in random order within each query, with seed 1729 and
three repeats. This comparison measures Qdrant plus row construction,
fusion and output formatting. Query vectors were loaded before timing. A separate
before/after replay with live embeddings encountered a Qdrant timeout under
host contention, so its independent timings are excluded.

- Lifecycle dataset SHA-256 `67d92d5a4b7d80d32ee49293a0de6ed56270975404777dbbfc2b83c91f5df7f3`,
  engineering corpus revision `088a054b`.
- CPU AMD RYZEN AI MAX+ 395 w/ Radeon 8060S, Linux under WSL2. Store and
  formatting times include local process scheduling.
- Cache misses across all sizes 0.

## Search stages

Times are in milliseconds. Each stage cell shows p50 / p95 / p99.

| Distractors | Mode | Store | Fusion | Format | Searches |
| ---: | --- | ---: | ---: | ---: | ---: |
| 0 | Semantic control | 9.23 / 11.91 / 13.34 | 0.00 / 0.00 / 0.00 | 0.19 / 0.52 / 0.73 | 270 |
| 0 | Hybrid before | 35.87 / 62.43 / 77.05 | 0.93 / 1.42 / 1.86 | 0.20 / 0.47 / 0.61 | 270 |
| 0 | Hybrid after | 34.49 / 62.61 / 70.84 | 0.93 / 1.46 / 1.87 | 0.20 / 0.48 / 0.69 | 270 |
| 10,000 | Semantic control | 25.02 / 32.30 / 189.65 | 0.00 / 0.00 / 0.00 | 0.33 / 1.01 / 1.53 | 270 |
| 10,000 | Hybrid before | 82.67 / 163.57 / 298.55 | 24.99 / 33.57 / 38.01 | 0.35 / 1.09 / 1.84 | 270 |
| 10,000 | Hybrid after | 80.64 / 123.00 / 254.02 | 24.96 / 33.36 / 41.18 | 0.36 / 0.98 / 1.88 | 270 |
| 100,000 | Semantic control | 28.87 / 36.25 / 194.11 | 0.00 / 0.00 / 0.00 | 0.61 / 1.69 / 3.30 | 270 |
| 100,000 | Hybrid before | 88.86 / 134.78 / 308.33 | 30.05 / 40.75 / 45.13 | 0.62 / 1.83 / 3.44 | 270 |
| 100,000 | Hybrid after | 87.48 / 136.20 / 295.92 | 29.99 / 40.64 / 50.63 | 0.64 / 2.01 / 3.29 | 270 |

At 100,000 distractors, hybrid store p50 fell from 88.86 ms to 87.48 ms (1.6%).
Store p95 rose from 134.78 ms to 136.20 ms and p99 fell from 308.33 ms to
295.92 ms in this run.

## Lifecycle retrieval quality

| Distractors | nDCG@10 before → after | Answer seen before → after | Queries with changes in either metric |
| ---: | ---: | ---: | ---: |
| 0 | 0.9732 → 0.9732 | 1.0000 → 1.0000 | 0 |
| 10,000 | 0.9651 → 0.9651 | 1.0000 → 1.0000 | 0 |
| 100,000 | 0.9536 → 0.9536 | 0.9756 → 0.9756 | 0 |

## Fixed retrieval benchmark

The 297-passage index stayed fixed across five repeats for each of 46
queries in each search mode. The comparison pairs each query, mode and repeat.

| Mode | Paired searches | Changes in ranked sources or projects | Changes in relevance scores or boundary results |
| --- | ---: | ---: | ---: |
| semantic | 230 | 0 | 0 |
| hybrid | 230 | 0 | 0 |

## Why the per-term scroll stays unchanged

The first candidate (`0240e3cf`) excluded previously collected point IDs and limited
each fallback scroll to the remaining slots. That raised the 10,000-distractor
store p95 from 109.33 to 207.65 ms on a fresh replay with five paired repeats.
A separate ablation ran five repeats against the same final collection, with
450 samples per variant. All ranked rows matched.

| Variant | Store p50 (ms) | Store p95 (ms) | Store p99 (ms) |
| --- | ---: | ---: | ---: |
| Before | 78.09 | 121.55 | 258.48 |
| Batched first read | 76.51 | 119.70 | 247.07 |
| Batched first read plus capped fallback payloads | 70.91 | 190.09 | 251.00 |

The final version keeps the batched first read and the existing per-term
scroll. Focused tests pin the two Qdrant calls for a one-term hybrid search
and the exact candidate order when rare terms fill the lexical list.
