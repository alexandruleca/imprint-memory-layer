---
title: ADR 0471 — Re-embedding received vectors stays on and gives way after each embedding call
description: Upkeep keeps replacing the other runtime's vectors whatever a comparison would show, and no search, store or queued job waits for a batch of them.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: The `provisional-vectors` upkeep step, between the shipped MLX and llama.cpp runtimes of Qwen3-Embedding-0.6B.
- Amends:
  - [ADR 0437](0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md) — how much upkeep embeds at a time, and that the step no longer waits for a comparison to end it
  - [ADR 0439](0439-a-device-keeps-the-other-runtimes-vector-and-forwards-it-to-peers-of-that-runtime.md) — the saved copy stays for the same reason
- Related: [ADR 0067](0067-background-llm-tagging-that-yields-to-every-job.md) (background work yields to queued jobs), [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md) (upkeep)

## Context

ADR 0437 re-embeds a received memory in the background until T-6y1f8 has compared the vectors of the two runtimes, which needs a Mac.
On 2026-12-16 Alex decided not to wait for that comparison: the re-embedding may stay on, as long as it never blocks access to memory.

Upkeep runs in a process of its own with its own copy of the model, and shares no lock with search or store.
It does share the GPU, the processor and Qdrant with them, and nobody had measured the effect.
It also holds the queue's slot, and looked for a waiting job only between batches of 32 memories.

## Decision

Keep `sync.reembed_received` on by default, whatever the cosine or ranking difference between the runtimes is.
Keep the saved copy of ADR 0439 too.

Replace one embedding call's worth of vectors at a time: 8 memories on a GPU and 1 on the CPU, or `model.batch_size`.
After each piece upkeep writes the vectors, looks for a queued job and for the setting, and rests as long as the piece took.

## Rejected alternatives

- **Turning the re-embedding off by default.** Search would rank vectors of two runtimes against each other for good, with an effect nobody has measured.
- **Comparing the runtimes first.** It needs a Mac and would only decide whether idle time could be saved.
- **Batches of 32.** On a busy PC without a GPU one had not finished after four minutes, and a queued job waited for it.

## Consequences

- With a GPU, a job queued during upkeep starts within seconds.
  On a busy PC without one it can still wait most of a minute, where it waited for 32 memories before.
- A stopped run keeps every finished piece, so a device whose runs are often cut short still gets through its backlog.
- Upkeep writes to Qdrant more often, with fewer points each time.

## Invalidation conditions

- If search or store becomes noticeably slower while upkeep runs, for example on a GPU with less memory, reduce the piece or rest longer.
- If either runtime changes its model or encoding contract, ADR 0437's condition applies.

## Validation

On 2026-12-16, on Windows x64 with a Radeon 8060S, each run used the real model and a Qdrant server with a data folder of its own.
It held 4,000 local memories and 32 to 160 received ones.
One MCP server searched for an exact received memory three times for each note it stored.
The processor was 51 to 97% busy, mostly with other work.

Times are medians, with the slowest in brackets. "Quiet" is before and after the upkeep run.

| Run | One piece | Search, quiet | Search, during a piece | Store, quiet | Store, during a piece |
| --- | --- | --- | --- | --- | --- |
| Radeon, pieces of 32 | 19 s (45 s) | 553 and 339 ms (796 ms) | 476 ms (1,011 ms) | 210 and 162 ms (228 ms) | 217 ms (554 ms) |
| Radeon, pieces of 32, `istaryo upkeep` without rests | 6.0 s (8.9 s) | 410 and 424 ms (597 ms) | 562 ms (931 ms) | 156 and 172 ms (225 ms) | 250 ms (301 ms) |
| Radeon, pieces of 8 | 3.3 s (5.2 s) | 505 and 315 ms (794 ms) | 412 ms (750 ms) | 186 and 167 ms (215 ms) | 190 ms (330 ms) |
| CPU, pieces of 32 | none done in 240 s | 863 and 379 ms (1,233 ms) | 370 ms (897 ms) | 706 and 378 ms (1,409 ms) | 408 ms (1,061 ms) |
| CPU, pieces of 1 | 42 s (51 s) | 708 and 355 ms (1,064 ms) | 395 ms (716 ms) | 472 and 440 ms (706 ms) | 1,148 ms (2,877 ms) |

The two CPU runs disagree on stores, and the other work on the PC varied too much to say why.
One memory takes 42 s there because background priority leaves upkeep little of a busy processor; at normal priority the same model took 1.4 s each.

Every search in these runs found its memory, before, during and after its vector was replaced.

`tests/test_upkeep.py` checks that search and store finish while a batch is still embedding, and that a queued job waits for one embedding call.
The first fails when the batch holds the store's lock.

Not verified: an idle PC, an NVIDIA GPU, macOS, Linux with the real model, and the difference between the runtimes' vectors.
The received vectors in these runs came from the same runtime, labelled as the other's.
