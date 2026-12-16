---
title: ADR 0437 — Synced memories of the other embedding runtime keep their vector until upkeep re-embeds them
description: A memory synced between the shipped MLX and llama.cpp runtimes can be searched on arrival and embedded locally during upkeep.
---

- Status: Amended
- Date: 2026-12-15
- Scope: New memories received through paired or one-time sync between the two shipped Qwen3-Embedding-0.6B runtimes
- Amends: [ADR 0421](0421-paired-devices-on-different-embedding-profiles-re-embed-what-they-receive.md) — when to re-embed a vector from the other shipped runtime
- Amended by:
  - [ADR 0439](0439-a-device-keeps-the-other-runtimes-vector-and-forwards-it-to-peers-of-that-runtime.md) — which vector a device keeps and forwards after upkeep re-embeds a memory
  - [ADR 0468](0468-re-embedding-received-vectors-stays-on-and-gives-way-after-each-embedding-call.md) — the re-embedding stays on without a comparison, in pieces of one embedding call
- Related: [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md), [ADR 0404](0404-apple-silicon-models-run-on-mlx.md), [ADR 0405](0405-reindex-apple-silicon-workspaces-in-place.md)

## Context

Apple Silicon Macs embed with MLX using Safetensors, while Windows and Linux devices run the Q8_0 GGUF with llama.cpp.
The checkpoints have different embedding identities even when both devices use the same dimensions, token cap, pooling and query instruction.
Under [ADR 0421](0421-paired-devices-on-different-embedding-profiles-re-embed-what-they-receive.md), each receiver embeds every new memory before acknowledging the chunk.
T-15ek7 reports sync timeouts during these exchanges.
Alex decided on 2026-12-15 to move this work out of sync while keeping the memories searchable on arrival, and to re-embed in the background only until a measurement shows it is unnecessary (Feature T-ys6a9).

## Decision

Keep the two identities distinct.
For a shipped checkpoint, compute the other runtime's identity with the receiver's encoding settings.
If a new memory names that identity and carries a finite vector of the right dimension, store it immediately with `vector_provisional: true` and the vector's original `vector_identity`.
When forwarding the memory, send that identity as `embedding_identity` and keep the provisional flag local.
A receiver with that identity stores the vector as its own.

Embed the redacted content on arrival if redaction changed it, the other runtime's vector is missing or unusable, or the identity is unrelated or absent.
Keep the existing checks for vectors claiming the receiver's identity and the existing rules for memories already held.
Snapshot recovery still requires matching collection identities.

Record each provisional import in a device-local workspace marker, even when `sync.reembed_received` is off.
With that setting on by default, the `provisional-vectors` upkeep step checks the marker against the ledger without opening Qdrant.
It replaces marked vectors in batches of 32 and removes both payload keys after each confirmed write.
Before it writes a vector, it sets the point's `vector_identity` to `re-embedding`, an identity no device has, so a copy forwarded between the writes, or after one failed, is embedded by its receiver rather than kept as either runtime's.
On interruption, the next pass finds the points still marked.
Only the marker seen at the start of a completed scan goes into the ledger, so a concurrent import stays due.

## Rejected alternatives

- **Embedding during sync** delays each acknowledgement while the receiver runs the model, the slow path reported in T-15ek7.
- **Giving the runtimes one identity** assumes the vectors are interchangeable for retrieval, which T-6y1f8 has yet to measure.
- **Always sending both vectors** doubles the vector data transferred for every memory.

## Consequences

Sync can acknowledge a chunk without waiting for local inference on the other runtime's usable vectors.
Search mixes vectors from both runtimes until upkeep catches up, or indefinitely while the switch is off.
The cosine difference between the two runtimes is unmeasured, so rankings may change when upkeep replaces a vector.
The device still pays the cost of local embedding during upkeep.
Qdrant updates the vector and removes the payload keys in separate writes.
A point left between them is forwarded as `re-embedding` until the next pass retries it, so its peers embed it themselves once instead of taking its vector.

## Invalidation conditions

- If T-6y1f8 shows that the two runtimes' vectors are interchangeable, default `sync.reembed_received` to off.
- If either runtime changes its model or encoding contract, stop accepting that pair provisionally until its compatibility has been evaluated.

## Validation

On Linux x86_64 with Python 3.12, `tests/test_models.py` checks both runtime identities in separate processes with mocked platform selection.
`tests/test_sync_direction.py` checks immediate semantic search, full and delta forwarding, and fallback embedding.
`tests/test_upkeep.py` covers the local due check, switch, dry run, interruption, retry, concurrent imports, forced reindexing after a retag, and that a point left between the vector and marker writes is forwarded as `re-embedding`.
`tests/test_redaction.py`, `tests/test_note_journal.py` and `tests/test_embedding_migration.py` cover marker removal on fresh embeddings.
The storage tests use in-memory Qdrant and fake embeddings.
Cosine differences, sync duration and native macOS and Windows behavior remain unverified.
