# Hybrid search candidate reads (T-ef54f)

Before is `9bb12287722ab3a288c5a7553b6df366d38b390f`.
After is `0240e3cf2e345bf163ebb88d07cb7b8e7c9801fb`.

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
| 0 | Semantic control | 13.92 / 17.49 / 24.74 | 0.00 / 0.00 / 0.00 | 0.27 / 0.71 / 0.95 | 270 |
| 0 | Hybrid before | 53.98 / 100.27 / 143.47 | 1.42 / 2.22 / 2.84 | 0.26 / 0.72 / 0.95 | 270 |
| 0 | Hybrid after | 51.04 / 98.23 / 130.76 | 1.45 / 2.16 / 2.65 | 0.27 / 0.68 / 0.97 | 270 |
| 10,000 | Semantic control | 36.97 / 61.76 / 68.51 | 0.00 / 0.00 / 0.00 | 0.53 / 1.92 / 2.59 | 270 |
| 10,000 | Hybrid before | 124.38 / 228.58 / 375.95 | 40.65 / 75.40 / 89.80 | 0.54 / 2.21 / 3.44 | 270 |
| 10,000 | Hybrid after | 118.88 / 310.84 / 469.38 | 42.21 / 76.36 / 91.99 | 0.54 / 1.85 / 4.20 | 270 |
| 100,000 | Semantic control | 38.85 / 63.84 / 250.75 | 0.00 / 0.00 / 0.00 | 0.80 / 2.92 / 6.01 | 270 |
| 100,000 | Hybrid before | 120.89 / 274.93 / 466.42 | 43.22 / 76.72 / 86.32 | 0.89 / 2.94 / 5.93 | 270 |
| 100,000 | Hybrid after | 112.48 / 201.18 / 452.90 | 43.79 / 75.12 / 102.49 | 0.90 / 2.89 / 5.41 | 270 |

At 100,000 distractors, hybrid store p50 moved from 120.89 ms to 112.48 ms (-6.9%).
At 10,000 distractors, store p95 rose from 228.58 ms to 310.84 ms in this run.

## Lifecycle retrieval quality

| Distractors | nDCG@10 before → after | Answer seen before → after | Queries with changes in either metric |
| ---: | ---: | ---: | ---: |
| 0 | 0.9732 → 0.9732 | 1.0000 → 1.0000 | 0 |
| 10,000 | 0.9651 → 0.9651 | 1.0000 → 1.0000 | 0 |
| 100,000 | 0.9293 → 0.9293 | 0.9512 → 0.9512 | 0 |

## Fixed retrieval benchmark

The 297-passage index stayed fixed across five repeats for each of 46
queries in each search mode. The comparison pairs each query, mode and repeat.

| Mode | Paired searches | Changes in ranked sources or projects | Changes in relevance scores or boundary results |
| --- | ---: | ---: | ---: |
| semantic | 230 | 0 | 0 |
| hybrid | 230 | 0 | 0 |

Focused regression tests cover two Qdrant calls for a one-term hybrid search
and the exact read limits and exclusion filter when filling the lexical
candidate list. Both exercise search through the Qdrant Python client.
