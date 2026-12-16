---
title: ADR 0466 — A process frees the embedding model when it stops embedding
description: A process that embedded nothing for model.idle_seconds (120 by default) frees its copy of the embedding model and loads it again for the next call, instead of keeping it for life or sharing one embedding process.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) — how long a process keeps its copy of the model
- Related: [ADR 0063](0063-auto-spawned-local-qdrant-server.md), [ADR 0357](0357-read-tools-never-download-the-embedding-model.md), [ADR 0358](0358-a-verified-embedding-gguf-is-hashed-again-only-when-it-changes.md)

## Context

The user runs up to eight coding agents at once and asked why the PC was short of memory. Every open agent chat has an MCP server of its own. Each one loaded the embedding model at its first search or store and kept it until the chat closed (ADR 0086).

One MCP server's process, measured on 2026-12-16 on the user's desktop (Windows 11 x64, Radeon 8060S, v0.78.0, processor 59% busy):

| State | RAM, model on the CPU | RAM, model on the Radeon |
| --- | --- | --- |
| Server without the model | 0.13 GB | 0.13 GB |
| After the first query | 1.21 GB | 1.03 GB |
| After one document of 7,000 characters | 2.37 GB | 2.05 GB |
| Model closed | 0.20 GB | 0.24 GB |

On the Radeon the process also held about 2.4 GB of the GPU's own memory. The next query after closing, with the load, took 1.0 s on the CPU and 1.3 s on the Radeon.

Agents embed seldom. In the 80 Claude Code and Codex sessions in WSL on that desktop from 2026-12-02 to 2026-12-16, 699 tool calls could embed, and the median gap between two calls of a session was 492 s. Replaying their times gives:

| The model is freed | Most copies at once | Average copies while any is loaded | Loads |
| --- | --- | --- | --- |
| When the session makes its last call | 5 | 1.4 | 80 |
| After 600 s idle | 4 | 1.15 | 368 |
| After 300 s idle | 3 | 1.08 | 433 |
| After 120 s idle | 2 | 1.03 | 479 |
| After 120 s idle, one copy shared by all | 1 | 1 | 454 |

## Decision

A process frees the embedding model once it has embedded nothing for `model.idle_seconds`, and loads it again for the next call. The default is 120 seconds; 0 keeps the model for the life of the process. This holds for every process that embeds: MCP servers, the dashboard, learners and commands.

## Rejected alternatives

- **One process embeds for all the others.** In the replay it saves 25 of 479 loads and at most one copy. It needs a server to start, authenticate, match to each caller's settings, and stop on setup, update and disable, plus a way to embed when it cannot start.
- **The dashboard server embeds for the agents.** It does not always run, so every MCP server would still need a model of its own.
- **A longer idle time.** 600 s saves 111 of 479 loads, each one to three seconds, and doubles the most copies held at once.

## Consequences

- An open agent chat that is not searching or storing costs about 0.2 GB instead of 1 to 2 GB, and almost no GPU memory.
- In the replay, 69% of the calls load the model, against 11% before. Each of them takes one to three seconds longer. The same applies to the dashboard's search and Echo's first question after a pause.
- Agents that embed within the same two minutes still hold a copy each.
- A GPU that was full when a process first embedded is tried again at each load.

## Invalidation conditions

- If agents come to embed often enough that several copies are loaded most of the time, reconsider one shared process.
- If a load takes several seconds on a supported device, for example with a larger model, raise the default there or share one process.

## Validation

On 2026-12-16, on the same desktop, four MCP servers ran over stdio with a data folder of their own and no dashboard server. Each stored a note of 7,000 characters, found it again and searched four more times. They then waited 135 s. The processor was 60 to 80% busy with other work.

| Four servers together | Radeon, v0.78.0 | Radeon, this change | CPU, v0.78.0 | CPU, this change |
| --- | --- | --- | --- | --- |
| RAM after use | 7.65 GB | 7.66 GB | 9.56 GB | 9.57 GB |
| RAM after the wait | 7.65 GB | 0.83 GB | 9.56 GB | 0.83 GB |
| GPU memory after the wait | 9.81 GB | 0.23 GB | 2.15 GB | 0.24 GB |
| Search, median | 208 ms | 215 ms | 393 ms | 392 ms |
| First search after the wait | 218–249 ms | 1.3–2.1 s | 413–470 ms | 1.9–3.0 s |

A store after the wait worked in every run. `tests/test_embedding_idle.py` covers the idle time, a call in progress, a timer left from an earlier model, 0 and the MLX close, and fails when a guard is removed.

Not verified: Apple Silicon with the real model, Linux with the real model, an idle machine, and a long day of real agent use.
