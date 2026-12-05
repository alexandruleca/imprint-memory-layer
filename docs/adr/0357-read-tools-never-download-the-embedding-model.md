---
title: ADR 0357 — Read tools never download the embedding model
description: Search embeds a query only with a GGUF already on the device and otherwise raises ModelNotDownloaded, so no read tool downloads the embedding model; storing, ingest and learning still download it on first use.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0356](0356-hybrid-search-ranks-the-lexical-channel-alone-when-the-query-cannot-be-embedded.md) (hybrid search without the model), [ADR 0358](0358-a-verified-embedding-gguf-is-hashed-again-only-when-it-changes.md) (the model's checksum is verified once per unchanged file), [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md) (recall downloads no local LLM), [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) (the 639 MB model downloaded on first use), [embeddings](../embeddings.md)

## Context

`embeddings._load` resolved the model through `hf_hub_download` for every caller, so the first search of a process on a device without the GGUF fetched 639 MB inside the tool call.
A device holds memories without the model when they came from a paired device, since sync carries vectors, or when the model's folder was removed.
ADR 0058 already kept recall from downloading its local LLM ("A read-only tool does not download a model", `imprint/recall.py`); the embedding model had no such rule.

The audit of 2026-12-05 (T-32wn6, finding A10) recorded this by reading the code, at `088a054b`.
No earlier record decided which callers download the model: ADR 0086 states as a consequence that every installation downloads it on first use.

## Decision

- **The query path loads only a GGUF already on the device.**
  `embed_query` looks for the file at its place in `data/models/embeddings/<key>/` and never calls the hub client.
  A missing file raises `embeddings.ModelNotDownloaded`, whose message says that storing a memory, `imprint ingest` or `imprint learn` downloads it.
- **What a read tool does with that error.**
  Hybrid search answers from its lexical channel with a note ([ADR 0356](0356-hybrid-search-ranks-the-lexical-channel-alone-when-the-query-cannot-be-embedded.md)); the `search` tool returns `Error: …` in semantic mode, and the dashboard's semantic search answers 503.
- **Writers still download on first use.**
  Storing, ingest, learning, Organize, scrub and the tagger's label prototypes load the model through `hf_hub_download` as before.
- `embed_query` is the only embedding call on a read path: `neighbors` reads stored vectors, and the other MCP read tools embed nothing.

## Rejected alternatives

- **Ask the hub client for the local file only (`hf_hub_download(..., local_files_only=True)`).**
  When the file is there, huggingface_hub 2.2.0 returns the same `local_dir/<file>` the read path checks, through code that also handles download metadata and remote lookups; checking the path directly is simpler and keeps the read path off the hub client altogether.
  Neither way guarantees a complete file: the hub client moves a fresh download into place whole, but copies a file its global cache already holds onto that path in place (`shutil.copyfile` in `_hf_hub_download_to_local_dir`).
  A reader that meets such a copy midway fails the default model's checksum and records nothing (ADR 0358); the next search tries again.
- **Download in the read path, as before.**
  A search could block on 639 MB, with no progress or cancellation in an MCP tool call.

## Consequences

- The MCP tools never start a 639 MB download.
- A device with synced memories and no GGUF searches lexically until a writer downloads the model, such as the Stop hook's learner after a turn or `imprint ingest`.
- A read path can briefly meet a partial file while the hub client copies one from its global cache; the default model then fails its checksum for that search, and a custom model, which has no checksum, is left to llama.cpp's own checks of the file.

## Invalidation conditions

- If MCP read tools gain a bounded, consented way to download a model with progress and cancellation, then revisit refusing downloads in read tools.
- If huggingface_hub changes where `local_dir` downloads put the file, then change the path the read path checks with it.

## Validation

- `tests/test_search_without_embeddings.py`: with no GGUF on disk and `hf_hub_download` replaced by a mock that fails if called, `embed_query` raises `ModelNotDownloaded`, the semantic `search` tool returns the error and the dashboard's semantic search answers 503, hybrid search, `recall` and the dashboard return the lexical results with the note, and the mock is never called (`test_a_missing_gguf_is_an_error_in_read_tools_and_never_a_download`); `embed_document` still calls it (`test_writers_still_download_a_missing_gguf`); a GGUF already in place loads without it (`test_a_reader_loads_a_gguf_that_is_here_without_the_hub`).
- Each of these tests fails on `origin/dev` at `70778c9d`, where `ModelNotDownloaded` does not exist.
  Three mutations each fail at least one of them: the query path downloading, and the `search` tool or the dashboard not catching `ModelNotDownloaded`.
- The `copyfile` branch was read in huggingface_hub 2.2.0's source, not exercised.
  On Linux (WSL 2) only; a missing GGUF on a live installation was not exercised.
