---
title: ADR 0421 — Paired devices on different embedding profiles re-embed what they receive
description: A synced memory keeps its sender's vector only when both devices share an embedding profile; otherwise the receiver embeds it from its content.
---

- Status: Amended
- Date: 2026-12-13
- Scope: Memories received through paired and one-time sync; Qdrant snapshot imports are unchanged
- Amends: [ADR 0010](0010-qwen-defaults-and-explicit-reindex.md) — matching identity for precomputed sync imports
- Amended by: [ADR 0437](0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md) — when to re-embed a vector from the other shipped runtime
- Related: [ADR 0060](0060-redact-secrets-before-memories-are-stored.md), [ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md), [ADR 0120](0120-a-device-storing-a-chunk-says-so.md), [ADR 0404](0404-apple-silicon-models-run-on-mlx.md), [ADR 0405](0405-reindex-apple-silicon-workspaces-in-place.md)

## Context

[ADR 0404](0404-apple-silicon-models-run-on-mlx.md) moved Apple Silicon embeddings to MLX's Qwen3-Embedding-0.6B Safetensors. Linux and Windows keep Qwen's Q8_0 GGUF on llama.cpp. The two profiles have different embedding identities (`encoder` 3 and the Safetensors repo against `encoder` 2 and the GGUF repo, `config.embedding_identity`). [ADR 0405](0405-reindex-apple-silicon-workspaces-in-place.md) notes that their precomputed vectors are not compatible.

Sync sends each memory with its stored vector and the sender's identity. Following [ADR 0010](0010-qwen-defaults-and-explicit-reindex.md), `vectorstore.store_batch_precomputed` raised `Precomputed vector profile mismatch` for any record whose identity differed from the receiver's. Paired sync sends memories before facts, sources, core memories, recordings, the Board, skills and Artifacts (`sync_delta.export_chunks`). A refused chunk ends the round with `Storing failed`. So a migrated Mac and a llama.cpp device stopped exchanging anything, in both directions, on every retry. No stored memory was damaged; the devices only stopped syncing.

## Decision

A receiving device keeps a sender's vector only when the record's `embedding_identity` equals its own. A received memory with another identity, or with none, is embedded on the receiver from its redacted content, under the same validated logical ID. This is the path that already re-embeds a record that redaction changed ([ADR 0060](0060-redact-secrets-before-memories-are-stored.md)). Such a record's vector is neither checked nor stored, and the record may come without one. A memory the receiver already holds takes only a newer classification, as before, and is never embedded again. A record with the receiver's identity must still carry a vector of the configured dimension with finite values, or the batch fails before any write.

Qdrant snapshot imports (`imprint sync import`) restore a whole collection with its vectors. They still require the same identity.

## Rejected alternatives

- **Keep refusing mismatched vectors.** This is the behaviour described in the context: any Apple Silicon device that has migrated to MLX could no longer sync with Linux or Windows devices.
- **Skip the other profile's memories and let the round continue.** The Board, skills and facts would flow again, but the two devices' memories would diverge for good. Each manifest swap would offer the same skipped memories every minute ([ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md)).
- **Give MLX and GGUF vectors one identity.** [ADR 0010](0010-qwen-defaults-and-explicit-reindex.md) rejects mixing vectors of different encodings in one collection. No comparison between MLX and Q8_0 GGUF vectors for retrieval has been measured: [ADR 0404](0404-apple-silicon-models-run-on-mlx.md)'s validation ran MLX alone.
- **Have the sender omit or convert vectors for the other profile.** A sender cannot embed with the receiver's model: a Mac has no GGUF runtime, and Linux and Windows have no MLX. Omitting vectors saves bandwidth but changes the protocol: each device must tell the other its identity before data, and receivers on earlier releases refuse a memory without a vector. That is deferred. This record lets a receiver accept a vectorless memory of another profile, so a later sender-side change needs no receiver change.

## Consequences

- A Mac on MLX and Linux or Windows devices on llama.cpp sync again in both directions. Each collection still holds vectors of one profile, so search never mixes encodings.
- A receiver embeds every new memory it gets from a peer on another profile. A first sync of a large workspace between such devices costs as much as embedding that workspace on the receiver: slow on a CPU-only device. The work happens chunk by chunk (at most 200 memories) inside the store step. [ADR 0120](0120-a-device-storing-a-chunk-says-so.md)'s storing frames keep the session alive while it runs.
- Senders still send their vectors, which a receiver on another profile discards.
- A memory from a release before embedding identity existed is now embedded instead of refused.
- While an Apple Silicon device runs [ADR 0405](0405-reindex-apple-silicon-workspaces-in-place.md)'s migration, its collection is gated and its sync still fails until the migration ends.
- Moving memories between workspaces with `imprint migrate` and Qdrant snapshot imports keep vectors, so they still need the same profile.

## Invalidation conditions

- If a retrieval evaluation shows MLX and llama.cpp vectors of Qwen3-Embedding-0.6B interchangeable within measurement noise, then one shared identity can replace re-embedding and spare the receiver the work.
- If re-embedding received memories leaves a CPU-only device's sync further behind its peers each day, or keeps it storing for more than 10 minutes per chunk, then senders should omit vectors for peers on another profile, or receivers should embed in the background.
- If sync starts carrying vectors for another dataset, then that dataset follows the same rule or gets its own record.

## Validation

- Executed on Linux x86_64 with the repository's Python 3.12 venv:
  - `tests/test_indexing_retrieval.py` covers a mixed batch (this profile's vector, another profile's 768-dimension vector, no identity, no vector) stored under the expected IDs with local embeddings for all but the first. It also covers a same-profile vector of the wrong shape refused before any write, and a held memory of another profile taking only its classification.
  - `tests/test_sync_direction.py` sends another profile's memories, with and without vectors and with no identity, through the stream receiver as full and delta sync read it, then imports them: they are stored and the facts after them follow. A same-profile memory without a vector is still refused, by the stream receiver and by the importer.
  - Against the previous `vectorstore.py` and `sync_ws.py`, these tests fail. 254 tests across indexing, sync, redaction, upkeep, note journal and tagging pass.
- Not verified: a real sync between an Apple Silicon device on MLX and a llama.cpp device, and how long re-embedding takes on a CPU-only receiver.
