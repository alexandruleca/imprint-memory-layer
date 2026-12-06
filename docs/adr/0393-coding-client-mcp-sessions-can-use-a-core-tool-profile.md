---
title: ADR 0393 — Coding-client MCP sessions can use a core tool profile
description: A core MCP tool profile advertises ten compact tool schemas when the person chooses it; the full list stays the default until desktop apps and every hint fit core.
---

- Status: Amended
- Date: 2026-12-05
- Amended by: [ADR 0401](0401-coding-client-mcp-sessions-default-to-the-core-tool-profile.md) — core becomes the default once desktop apps pin full and core-facing hints fit
- Related: [MCP tools](../mcp.md), [engineering agent pilot](../evaluation/agent-pilot.md#tool-exposure), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)

## Context

The T-ehbz5 agent pilot measured about 6,158 input tokens per request for full read-tool schemas and instructions. The four-tool pilot used about 2,757 tokens, cost 12% less and passed all 25 trials. The trials used search alone. Imprint also needs the Board, skill management and device context in ordinary interactive sessions. T-v2yeb records the resulting tool selection.

## Decision

Imprint's stdio MCP server offers a core profile beside the full one. Core exposes `search`, `recall`, `get_memory`, `read_source`, `store`, `tasks`, `task_edit`, `device_context`, `skills` and `skill_edit`.
The person chooses it with `mcp.tools=core` or `IMPRINT_MCP_TOOLS=core` and a reconnect; `full` stays the default for now (see Rejected alternatives).
`store` is in core because the working agreement, the `imprint` skill and core memories (ADR 0143: agents record the person's preferences as `store` type `preference`) depend on agents writing decisions as they work; leaving it out would turn that write path off for anyone who chooses core.
Core tool schemas keep validation types, bounds, choices and required fields with compact argument hints. Full schemas retain their longer descriptions.
Dispatched sessions keep the full profile, whatever the setting, to support the tools named in their prompts.
Core sessions direct a person who needs to assign a workspace to the workspace CLI. Embedded applications using the underlying registry retain their existing tool selection. Profiles do not grant permissions.

## Rejected alternatives

- Client-deferred schemas saved listed tokens but cost 11% more over the pilot sessions, which made additional ToolSearch calls and cache writes. They are a client option.
- The four-tool research arm omitted the Board, skills and device context required by Imprint's interactive workflow.
- Core as the default for every new session (this record's first decision). Its review found that the server cannot tell coding clients from desktop apps, which start the same `-m imprint` process and whose instructions name `file_chunks`, `neighbors`, `graph_scope` and `ingest_content`; that the rules blocks Imprint still writes for some clients, and some replies a core session receives (the unknown-workspace notice, `detail="full"` follow-ups), name tools core hides; and that a default switch would change every connected client at once on its next start. Core becomes the default once T-y91xj settles those.
- Nine tools without `store` (this record's draft before that) kept core under the pilot's read-tool budget, but agents could no longer store decisions or the person's preferences without the full profile. The person chose the write path over those tokens at review.

## Consequences

Nothing changes for a person who leaves the setting alone. A person who chooses core gets a smaller list on every client this device connects, desktop apps included; workflows using ingestion, graph tools or workspace assignment through MCP need the full profile, and a few texts a core session receives still name hidden tools until T-y91xj.
Configuration is read at process start. Changing the setting takes effect after reconnecting.
Recall can still perform its documented internal evidence reads within either profile.

## Invalidation conditions

Once no text a core session receives names a hidden tool and desktop apps keep the full list, make core the default (T-y91xj) and amend this record.
If representative Board-heavy or file-expansion trials show that the extra turns caused by core increase total cost or reduce task completion, re-evaluate the list and its argument hints.
If a Dispatched role is designed around the core profile, remove its full-profile exception only after verifying its prompt and tools together.

## Validation

On Linux, stdio tests list the full tools by default and exactly ten with `mcp.tools=core`, refuse standalone calls to a hidden tool and verify that Dispatched sessions keep the full list. Tests also cover profile parsing and the core workspace notice.
A local tokenizer comparison used the Arctic Embed v2 tokenizer (SHA-256 prefix `f1cc44ad7faaeec4`), without truncation, padding or special tokens. It counted compact JSON from the stdio tool list and the negotiated instructions on a disposable data directory. Selecting the original pilot's eleven read-tool names from the full-list response gave 4,676 schema tokens and 5,355 total. The nine core tools used 4,609 schema tokens and 5,117 total. All 24 full tools used 13,719 schema tokens and 14,398 total. These are local serialization estimates rather than a repeat of billed Claude trials.
`store` was added after these counts were taken. On the same stdio listing its compact JSON is 1,045 of 11,081 schema characters and the instructions gain 174 characters; at the measured rate of 4,609 tokens for the nine tools' 10,036 characters, that is an estimated 480 schema and 80 instruction tokens. Core is then about 5,090 schema tokens and 5,680 in total: about 6% above the pilot read list's 5,355 and about 61% below the full list's 14,398. The estimate was not re-tokenized.
