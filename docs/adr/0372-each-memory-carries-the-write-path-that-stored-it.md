---
title: ADR 0372 — Each memory carries the write-path that stored it
description: Every memory write stamps an origin field from how Imprint stored it; search and recall show that origin; trust bands are derived at read time; upkeep backfills legacy rows.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0021](0021-budgeted-mcp-evidence-and-selective-expansion.md) (result headers), [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md) (upkeep), [ADR 0051](0051-synced-tags-follow-the-latest-retag.md) (sync payload fields)

## Context

Search and recall show a memory's project, type and source, but not which Imprint path wrote it.
An MCP `store` note and a learned conversation chunk can share a source shape, so a reader cannot tell agent-authored text from learned transcript text by the header alone.
Consumers need a stable, non-spoofable marker of the write path to weigh evidence.

## Decision

- **Stamp `origin` at write time.**
  [`vectorstore.store`](../../imprint/vectorstore.py) stamps a write-path `origin` the caller of that helper names (MCP and chat keep `agent-store`); batch ingest derives it from `source_type` via [`origin.for_write`](../../imprint/origin.py).
  No MCP or API argument sets it.
  Values: `agent-store`, `agent-ingest`, `learned`, `indexed`, `captured`, `export`, `model-summary`, `recording`, `sync-legacy`.
- **Sync keeps it.**
  `origin` is in `device.TRANSFER_FIELDS`.
  An import that carries a known value keeps it; otherwise the import stamps `sync-legacy`.
- **Show it on read.**
  `memory_meta` adds `origin:<value>` to each result header.
  Trust bands T0–T4 are derived by `origin.trust` at read time and are not stored.
- **Upkeep backfills.**
  The `origins` step stamps memories that lack a known `origin`, deriving from their existing fields.
  It is due only where the workspace's write log records a memory write, which it judges without reaching Qdrant, as [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md) requires.
  The due check also recognizes successful migrations and snapshot imports in the target workspace's write log, or a head in its local source-snapshot database.
  A fresh store has nothing due. A store written to since this release may run the step once, find nothing and settle. A workspace without a collection settles without one being created.
  Its writes go in requests of at most `_WRITE` points and step aside between them, as the timestamps step's do.

## Rejected alternatives

- **Infer trust only at read time from `source_type`.**
  MCP `store` leaves `source_type` empty and can reuse conversation-shaped sources, so read-time inference alone cannot tell agent-store from learned.
- **Let callers pass `origin`.**
  An agent could claim a higher-trust write path.

## Consequences

- New memories always carry `origin`; older ones get it from upkeep or from a capable peer.
- Result headers grow by one short field.
- Scrub, move and restore keep `origin` with the rest of the payload.

## Invalidation conditions

- If a new write path stores memories without going through `vectorstore.store`, `_store_redacted` or `store_batch_precomputed`, then that path must stamp `origin` or the tests below fail.
- If search stops using `memory_meta`, then another surface must show `origin`.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_memory_origin.py`: MCP-shaped `store` with type `decision` and a `conversation/<id>` source stamps `agent-store` and shows it in `memory_meta`; a learned conversation source_type stamps `learned`; a caller cannot set `origin` on `store`; sync import without origin becomes `sync-legacy`.
- `tests/test_upkeep.py::OriginStepTests`: legacy points are stamped after migration and snapshot import. The due check uses the write log or a snapshot head, with Qdrant access forbidden by the test.
- `tests/test_mcp_output.py` and `tests/test_adr_records.py`.

Not verified: native Windows and macOS; a full upkeep pass against a large live store.
