# Retrieval with the llama.cpp embedder, 2026-12-05

`retrieval-report.json` is the complete output of

```bash
python benchmark/run.py --prepare-only --revision fdea98ae --threads 8 --output OUT
python benchmark/runtime.py retrieval --state OUT/RUN/state.json --out retrieval-report.json --runs 5
```

`index.json` is the index manifest `prepare` wrote. The run used the frozen public corpus `fdea98ae` (297 passages of at most 1,800 characters, 180 overlap) and the queries in `benchmark/retrieval.json` (`datasetSha256` in the report).

- **Code.** Imprint at `4d772cac` on `task/ehbz5-engineering-evaluation`; `imprint/` did not change through `cbd4dec3`, the benchmark code that ran.
- **Embedder.** `Qwen/Qwen3-Embedding-0.6B-GGUF`, file `Qwen3-Embedding-0.6B-Q8_0.gguf` (revision `370f27d7`, sha256 `06507c7b…c3e439`), 1024 dimensions, llama-cpp-python 0.3.36 on the CPU, 8 threads. Qdrant ran as a server on loopback, with qdrant-client 1.18.0.
- **Host.** AMD Ryzen AI Max+ 395 (24 logical CPUs), 31 GiB, WSL2 (kernel 6.18), Python 3.12. Other sessions shared the host: the 1-minute load average was 7.3 at the start and 8.4 at the end.
- **Timing.** Each of the 46 queries (42 with gold sources) is searched 5 times per mode in a seeded random order: 230 timed searches per mode, serial, warm. Every timed search embeds its query anew: the query cache added in `dda2e954` is cleared first, as a new question would find it. `embedMs` is the embedding's share of each search's `durationMs`; the rest is ranking.

| Mode | Recall@5 | MRR@10 | nDCG@10 | p50 | p95 | p99 | Embedding p50 | Ranking p50 / p95 / p99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| semantic | 0.774 | 0.843 | 0.742 | 235.5 ms | 317.0 ms | 366.7 ms | 192.1 ms | 40.3 / 59.5 / 136.9 ms |
| hybrid | 0.786 | 0.843 | 0.751 | 319.0 ms | 451.6 ms | 537.2 ms | 193.7 ms | 121.4 / 207.6 / 249.3 ms |

All 30 boundary checks passed in both modes, and no workspace leak occurred in 460 searches. Repeats ranked identically. Loading the model and embedding the first query took 827 ms.

## Against the ONNX run of 2026-10-23

Bundle `20261023T140134777248Z-fdea98ae-s1729` measured the same corpus and queries with the ONNX embedder that ADR 0086 replaced (`onnx/model_quantized.onnx`, 2 threads, on an Intel i9-13900HX) and the search code of runtime `ee040e6`. Paired per query (42 queries, 2,000 bootstrap samples over queries, seed 1729), no difference is distinguishable from zero:

| Mode | Metric | Change | 95% interval | Worse / better |
| --- | --- | ---: | --- | ---: |
| semantic | nDCG@10 | -0.040 | -0.101 to 0.025 | 18 / 14 |
| semantic | Recall@5 | -0.028 | -0.107 to 0.048 | 7 / 5 |
| hybrid | nDCG@10 | -0.024 | -0.087 to 0.039 | 19 / 14 |
| hybrid | Recall@5 | -0.048 | -0.107 to 0.000 | 5 / 1 |
| hybrid | MRR@10 | +0.004 | -0.071 to 0.079 | 5 / 4 |

The October latencies (semantic p50 107.5 ms, hybrid 151.4 ms) came from a different host and runtime, so they are not compared.

## Where hybrid ranking spends its time

A separate profile on the same index timed 138 hybrid searches (46 queries × 3) with every query vector cached, so it times ranking alone. The median was 116 ms. Per search:

- **Lexical candidates: 57 ms.** About 7 `scroll` calls take 37 ms, and about 7 exact `count` calls take 19 ms.
- **Qdrant `query_points`: 24 ms.** It returns 256 candidates with their payloads.
- **Fusion: 20 ms** (`retrieval.fuse`).
- **Path context: 8 ms** for the rows shown.
- **Point-count check: 4 ms** (`get_collection`).

Semantic mode also asks for 256 candidates with their payloads to show 10.

## Limits

- The suite is fixed and public; source relevance does not establish answer correctness.
- The October run was on a different host, so its latencies are not comparable with these.
- The paired quality comparison changes the embedder and the search code at once, and does not attribute the difference to either.
