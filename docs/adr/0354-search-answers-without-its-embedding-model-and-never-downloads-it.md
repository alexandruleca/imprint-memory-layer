---
title: ADR 0354 — Search answers without its embedding model and never downloads it
description: When the query cannot be embedded, hybrid search ranks the lexical channel alone and says so in a one-line note, semantic search still fails, and no read tool downloads a missing embedding model.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0005](0005-source-lifecycle-and-hybrid-retrieval.md) — a failed embedding model no longer fails hybrid search
- Related: [ADR 0355](0355-a-verified-embedding-gguf-is-hashed-again-only-when-it-changes.md) (the model's checksum is verified once per unchanged file), [ADR 0058](0058-recall-batched-reads-with-optional-local-planning.md) (recall's searches), [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) (the embedding runtime), [embeddings](../embeddings.md), [indexing and retrieval](../indexing-retrieval.md)

## Context

ADR 0005 kept the embedding model in the path of every hybrid search: "A failed embedding model still fails hybrid search; lexical-only degraded service is future work."
`vectorstore.search` embedded the query before either channel ran, so any exception from `embeddings.embed_query` failed the `search` tool, `recall` and the dashboard's search, although the lexical channel needs no model.
The runtime fails in ways that have nothing to do with the stored memories: Windows Smart App Control blocking llama.cpp's library (`WinError 4551`), a GPU driver fault, a missing or corrupt GGUF.

The query path also downloaded the model.
`embeddings._load` called `hf_hub_download`, so the first search of a process on a device without the GGUF fetched 639 MB inside the tool call.
A device holds memories without the model when they came from a paired device, since sync carries vectors, or when the model's folder was removed.
`recall` already refused this for its local LLM ("A read-only tool does not download a model", `imprint/recall.py`).

The audit of 2026-12-05 (T-32wn6, finding A10) recorded both by reading the code, at `088a054b`.

## Decision

- **Hybrid search without a query vector ranks the lexical channel alone.**
  When `embed_query` raises, `vectorstore.search` fuses the lexical candidates with an empty semantic list and adds one note to the caller's `notes`: `Semantic channel unavailable: <reason>. Results are exact-term matches only.`
  The reason is the error's first line, at most 200 characters, with credentials replaced by the deterministic redaction rules; no stack trace.
  The `search` tool shows the note under its header (compact) or before the results (full), `recall` at the head of its evidence, once however many of its steps searched, and the dashboard's `/api/search` returns it as `notes`.
- **Semantic search still fails.**
  `mode="semantic"` has no channel to fall back on and raises the error as before.
- **Read tools never download the embedding model.**
  The query path loads only a GGUF already at its place in `data/models/embeddings/<key>/`; a missing one raises `embeddings.ModelNotDownloaded`, whose message says that storing a memory, `imprint ingest` or `imprint learn` downloads it.
  The `search` tool returns it as `Error: …` in semantic mode, and the dashboard's semantic search answers 503.
  Writers (storing, ingest, learning, Organize, scrub and the tagger's label prototypes) still download a missing model on first use.
- Nothing remembers a failure: the next search of the process tries the model again.

## Rejected alternatives

- **Keep failing hybrid search,** ADR 0005's choice.
  A fault in the embedding runtime takes all of search down, although the lexical channel can still return the exact identifiers, paths and phrases it was built for.
- **Fall back only for callers that collect notes, and raise for the others.**
  `vectorstore.search` would then behave differently depending on an output argument; every caller in the repository passes `notes`, so the rule would only hide a future caller's choice.
- **Ask the hub client for the local file only (`hf_hub_download(..., local_files_only=True)`).**
  huggingface_hub 2.2.0 places a finished download at `local_dir/<file>` and nowhere else before it is complete, so checking that path is equivalent, and keeps the hub client out of the read path altogether.
- **Remember a failed load for the rest of the process.**
  A model a writer downloads later, or a library the user unblocks, would stay unused until the process restarts.
  A missing file costs a `stat` per search and a blocked library an import error; a load that fails slowly would repeat per search, which was not measured.

## Consequences

- Search keeps answering when the embedding model cannot run, with exact-term matches only (`match_type` `lexical`) and a note saying why meaning-based matches are missing.
- A device with synced memories and no GGUF searches lexically until a writer downloads the model, such as the Stop hook's learner after a turn or `imprint ingest`.
- The MCP tools never start a 639 MB download.
- The dashboard returns `notes` but its search page does not show them yet.
- A runtime that fails slowly repeats that cost on every search of the process.

## Invalidation conditions

- If ranking comes to depend on the query vector beyond the semantic channel, for example a learned reranker over both channels, then revisit what hybrid search returns without one.
- If MCP read tools gain a bounded, consented way to download a model with progress and cancellation, then revisit refusing downloads in read tools.
- If a failing embedding load is measured to cost seconds per search, then remember the failure for a bounded time.

## Validation

- `tests/test_search_without_embeddings.py` (`SearchWithoutEmbeddingsTests`), against an in-memory Qdrant: with `embed_query` raising an `OSError` that carries a stack trace and an API key, hybrid search returns the two memories holding the query's identifier, all `lexical`, and one redacted single-line note; semantic search raises; the `search` tool (compact and full), `recall` (with and without a plan of two searches) and the dashboard's search carry the note.
  With no GGUF on disk and `hf_hub_download` replaced by a failing mock, `embed_query` raises `ModelNotDownloaded`, the semantic `search` tool returns the error and the dashboard's semantic search answers 503, hybrid search, `recall` and the dashboard return the lexical results with the note, and the mock is never called; `embed_document` still calls it, and a GGUF already in place loads without it.
- Each of these tests fails on `origin/dev` at `70778c9d`, where neither `notes` nor `ModelNotDownloaded` exists.
  Eleven mutations of the change each fail at least one of them: the fallback re-raising, the query path downloading, the note dropped by compact output, full output, recall's search or its plan steps, recall repeating the note per step, the redaction or the first-line cut removed, and the `search` tool or the dashboard not catching `ModelNotDownloaded`.
- On Linux (WSL 2) only. A real llama.cpp failure on Windows, a missing GGUF on a live installation and the dashboard page were not exercised.
