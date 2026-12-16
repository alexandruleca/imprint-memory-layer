---
title: ADR 0439 — A device keeps the other runtime's vector and forwards it to peers of that runtime
description: After upkeep re-embeds a synced memory, a peer with the original embedding identity can still receive the original vector at float16 precision.
---

- Status: Amended
- Date: 2026-12-15
- Scope: Full and delta sync between the shipped MLX Safetensors and llama.cpp Q8_0 GGUF runtimes with matching encoding settings
- Amends: [ADR 0437](0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md) — which vector a device keeps and forwards after upkeep re-embeds a memory
- Amended by: [ADR 0468](0468-re-embedding-received-vectors-stays-on-and-gives-way-after-each-embedding-call.md) — the saved copy stays whatever a comparison of the runtimes shows

## Context

T-bwfky describes a memory travelling from one Mac to another through a Linux device.
Under ADR 0437 the Linux device can forward the Mac's MLX vector until upkeep replaces it with a GGUF vector.
After that, the second Mac receives the GGUF vector provisionally and spends another embedding pass on a memory the first Mac already embedded with MLX.

## Decision

Upkeep saves a copy for forwarding only when it replaces a provisional vector from the other shipped runtime.
In one payload update per point, it saves the vector as base64 of little-endian float16 values in `received_vector`, copies the original `vector_identity` to `received_identity` and sets `vector_identity` to `re-embedding`.
It waits for Qdrant to confirm those updates before writing the local vectors, then removes the provisional markers only after confirmation of the vector write.
A retry keeps the saved copy because the searchable vector may already be local.
The collection-wide GGUF to MLX migration discards old vectors and saved copies as it rebuilds the embedding profile.
Forced reindexing and note restoration discard both fields.
Redaction that changes the text discards them too because the old vector may encode the secret.
The note journal omits both fields, including when it backfills a note from a redacted copy of its text.

Each device advertises its current `embedding_identity` as 64 hexadecimal digits in the encrypted greeting or grant.
Full and delta sync send the saved vector under its original identity when that identity matches the peer's current greeting.
Otherwise they send the searchable vector with its existing label, including `re-embedding` during replacement.
Each record carries one vector and neither local payload field.

## Rejected alternatives

- Sending both vectors to every peer doubles the vector data sent for these memories.
- A second named Qdrant vector would require rebuilding existing collections on the pinned [Qdrant 1.17.1 server](../../requirements/runtime-manifest.json).
  The [locked Python client](../../requirements/base.lock.txt) is 1.18.0 and exposes `create_vector_name`, but [in-place additions require server 1.18 or later](https://qdrant.tech/documentation/tutorials-operations/embedding-model-migration/#migrate-using-named-vectors).
- Discarding the received vector makes the second Mac re-embed the memory after the Linux device runs upkeep.

## Consequences

The second Mac can use the first Mac's vector at float16 precision without running its model.
For each such memory a 1,024-dimensional float16 vector occupies 2,048 bytes, or 2,732 bytes as base64, plus the identity and field names.
[Imprint creates collections](../../imprint/vectorstore.py) with `on_disk_payload=True`, so Qdrant keeps this unindexed payload on disk.
Local memories, same-profile imports and memories embedded on arrival incur no extra storage.
Earlier releases ignore unknown greeting fields, and a peer that omits its identity receives the searchable vector as before.
Vectors discarded by earlier upkeep runs cannot be recovered from the local embedding.

## Invalidation conditions

If T-6y1f8 shows that the two runtimes' vectors are interchangeable, stop re-embedding them and retire the saved copy and peer-specific selection.

## Validation

On Linux x86_64 with Python 3.12, `tests/test_sync_direction.py` exercised both export paths through in-memory stores with simulated runtimes and fake embeddings.
`tests/test_sync_pairs.py` verified through a local WebSocket relay that both directions use the current greeting even when a paired device changes or omits its identity.
`tests/test_upkeep.py` checked float16 storage, interrupted writes, retries and forced reindexing.
`tests/test_embedding_migration.py`, `tests/test_redaction.py` and `tests/test_note_journal.py` exercised cleanup.
An in-memory check with 1,024 dimensions confirmed both byte counts and vector selection for peers with the original identity, the local identity or no identity.
In a separate check, `qdrant-client` 1.18.0 added a second named vector to an existing in-memory collection and kept its point.
Native macOS and Windows execution, retrieval quality after float16 rounding and a running Qdrant server remain unverified.
