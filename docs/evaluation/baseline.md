---
title: Engineering baseline, 2026-12-05
description: Reproducible state of the code, tests, coverage, complexity, dependencies and resource costs before the 2026-12 evaluation's changes.
---

This baseline describes origin/dev at `088a054b` (2026-12-05), before the evaluation's own changes.
Numbers come from commands you can rerun; the [evaluation log](log.md) records when each ran.

## Environment

| Item | Value |
| --- | --- |
| Host | AMD Ryzen AI MAX+ 395 (24 logical CPUs), 31.3 GiB, Radeon 8060S (Vulkan on Windows), GTX 1060 6 GB present |
| OS | WSL2 Ubuntu, kernel 6.18.58.1-microsoft-standard-WSL2; Windows 11 host for the GPU runs |
| Python | 3.12.16 (uv-managed venv from the hashed locks) |
| Key Python pins | fastmcp 4.1.3, mcp 2.3.0, qdrant-client 1.18.0, llama-cpp-python 0.3.36, fastapi 0.161.1, numpy 2.5.4, chonkie 1.7.0 |
| Vector store | Qdrant v1.17.1 (`qdrant.version`), a local daemon |
| Embeddings | Qwen3-Embedding-0.6B Q8_0 GGUF, 1,024 dimensions, 2,048-token context |
| Go | 1.25 (`go.mod`); no Go toolchain on this host, so Go tests were not run here (CI runs them) |

## Size

| Part | Lines |
| --- | ---: |
| Python package `imprint/` | 79,850 |
| Python tests `tests/` | 53,424 |
| Go CLI `cmd/`, `internal/` | 19,686 |
| Dashboard TypeScript `imprint/ui/src` | 37,876 |

## Tests

`python scripts/run-tests.py -j 8` ran 2,921 tests in 2.4 minutes (15.9 minutes of module time): no failures, no errors, 10 skipped.
CI runs the same suite on Linux for pull requests, and on Linux, macOS and Windows for `dev` and `main` (`.github/workflows/ci.yml`), plus `go test ./...`, the Electron and extension tests, a runtime smoke with a real Qdrant and the Playwright dashboard suite.

The suite's weight is uneven.
Dispatcher tests are 859 of 2,924 test functions (29%), the Board's 192 and sync's 120.
Retrieval quality had one measured suite (`benchmark/retrieval.json`, 2026-10-23) and a LongMemEval harness that had only run on 1 and 10 questions.

## Coverage

Branch coverage over the whole suite (coverage 7.13, `branch = True`, `imprint/` without the dashboard): 80.6% of 47,293 statements and 12,674 of 16,972 branches.

| Module | Lines | Branches | Note |
| --- | ---: | ---: | --- |
| `redaction.py` | 99% | 44/46 | |
| `sync_crypto.py` | 97% | 5/6 | |
| `workspace_policy.py` | 95% | 90/98 | |
| `imprint_graph.py` | 95% | 11/12 | |
| `tasks/merge.py` | 93% | 59/64 | |
| `recall.py` | 93% | 87/96 | |
| `sync_delta.py` | 93% | 137/152 | |
| `dispatch/dispatched.py` | 88% | 456/538 | |
| `sync_ws.py` | 88% | 238/286 | |
| `vectorstore.py` | 83% | 246/324 | |
| `queue.py` | 82% | 238/312 | |
| `config_schema.py` | 77% | 89/124 | |
| `queue_lock.py` | 72% | 26/36 | |
| `qdrant_runner.py` | 58% | 32/74 | Daemon start, adoption and recovery paths |
| `server.py` | 53% | 163/424 | The MCP tools' error and `detail="full"` paths |
| `chunker.py` | 13% | 0/88 | Its chonkie-backed paths have no production caller ([log](log.md)) |

## Complexity

Radon 6.0.1 over `imprint/`: 3,736 functions, average cyclomatic complexity 6.2.
67 functions rank E or F (complexity above 30).
The highest are where unattended work happens:

| Function | Complexity | Lines |
| --- | ---: | ---: |
| `dispatch/dispatched.py` `start` | 181 | 350 |
| `dispatch/deploy.py` `deploy` | 126 | 220 |
| `dispatch/dispatched.py` `finish` | 119 | 215 |
| `chat.py` `stream_reply` | 102 | 479 |
| `organize.py` `propose_guidelines` | 98 | 161 |
| `agents_live.py` `_live_report` | 96 | 119 |
| `server.py` `search` | 55 | 178 |
| `sync_ws.py` `serve_session` | 55 | 205 |

## Resource costs measured for the baseline

- **Embedding on the CPU.** llama.cpp runs Qwen3-Embedding-0.6B at about 230 tokens/s with 12 threads on this host (56 with one thread; more than 6 threads add little).
  A query takes about 140-150 ms to embed; a 1,800-character chunk about 2 s of CPU.
- **Embedding on the GPU.** The Windows install's Vulkan build: about 3,000 tokens/s for long inputs, 13 times the CPU.
- **Ingest without embedding.** Storing 110k records through `store_batch` with precomputed vectors took 209 s (about 525 records/s).
- **Search at 100k memories, before changes.** Hybrid search averaged 334 ms before query embedding, under some load, against 47 ms for semantic-only.
  Fusion was 62% of it; see the [log](log.md) for the fix and its measurement.

## Reproduce

```bash
# Tests and coverage (coverage installed outside the project venv, e.g. uv pip install --target)
python scripts/run-tests.py -j 8
PYTHONPATH=<coverage dir> COVERAGE_PROCESS_START=<rc with parallel = True> python scripts/run-tests.py -j 8
python -m coverage combine && python -m coverage report

# Complexity
python -m radon cc imprint -s -n E

# Retrieval and lifecycle measurements
python -m evals.memory.harness run --sizes 0,1000 --chat-dataset evals/longmemeval/datasets/longmemeval_s.json
```
