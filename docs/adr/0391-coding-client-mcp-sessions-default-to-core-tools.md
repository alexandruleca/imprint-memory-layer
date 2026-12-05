---
title: ADR 0391 — Coding-client MCP sessions default to core tools
description: New coding-client MCP sessions advertise ten compact tool schemas by default, with the full list available on the person's device.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [MCP tools](../mcp.md), [engineering agent pilot](../evaluation/agent-pilot.md#tool-exposure), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)

## Context

The T-ehbz5 agent pilot measured about 6,158 input tokens per request for full read-tool schemas and instructions. The four-tool pilot used about 2,757 tokens, cost 12% less and passed all 25 trials. The trials used search alone. Imprint also needs the Board, skill management and device context in ordinary interactive sessions. T-v2yeb records the resulting tool selection.

## Decision

New coding-client stdio MCP sessions default to the core profile. They expose `search`, `recall`, `get_memory`, `read_source`, `store`, `tasks`, `task_edit`, `device_context`, `skills` and `skill_edit`.
`store` is in core because the working agreement, the `imprint` skill and core memories (ADR 0143: agents record the person's preferences as `store` type `preference`) depend on agents writing decisions as they work; leaving it out would turn that write path off by default.
Core tool schemas keep validation types, bounds, choices and required fields with compact argument hints. Full schemas retain their longer descriptions.
The person may set `mcp.tools=full` or `IMPRINT_MCP_TOOLS=full` and reconnect to expose the full list. Dispatched sessions retain the full profile to support the tools named in their prompts.
Core sessions direct a person who needs to assign a workspace to the workspace CLI. Embedded applications using the underlying registry retain their existing tool selection. Profiles do not grant permissions.

## Rejected alternatives

- Client-deferred schemas saved listed tokens but cost 11% more over the pilot sessions, which made additional ToolSearch calls and cache writes. They are a client option.
- The four-tool research arm omitted the Board, skills and device context required by Imprint's interactive workflow.
- Nine tools without `store` (this record's first draft) kept core under the pilot's read-tool budget, but agents could no longer store decisions or the person's preferences without the full profile. The person chose the write path over those tokens at review.

## Consequences

The default list is smaller. Workflows using ingestion, graph tools or workspace assignment through MCP need the full profile.
Configuration is read at process start. Changing the setting takes effect after reconnecting.
Recall can still perform its documented internal evidence reads within either profile.

## Invalidation conditions

If representative Board-heavy or file-expansion trials show that the extra turns caused by core increase total cost or reduce task completion, re-evaluate the list and its argument hints.
If a Dispatched role is designed around the core profile, remove its full-profile exception only after verifying its prompt and tools together.

## Validation

On Linux, stdio tests list exactly ten core tools, refuse standalone calls to a hidden tool and verify the full and Dispatched lists. Tests also cover profile parsing and the core workspace notice.
A local tokenizer comparison used the Arctic Embed v2 tokenizer (SHA-256 prefix `f1cc44ad7faaeec4`), without truncation, padding or special tokens. It counted compact JSON from the stdio tool list and the negotiated instructions on a disposable data directory. Selecting the original pilot's eleven read-tool names from the full-list response gave 4,676 schema tokens and 5,355 total. The nine core tools used 4,609 schema tokens and 5,117 total. All 24 full tools used 13,719 schema tokens and 14,398 total. These are local serialization estimates rather than a repeat of billed Claude trials.
`store` was added after these counts were taken. On the same stdio listing its compact JSON is 1,045 of 11,081 schema characters and the instructions gain 174 characters; at the measured rate of 4,609 tokens for the nine tools' 10,036 characters, that is an estimated 480 schema and 80 instruction tokens. Core is then about 5,090 schema tokens and 5,680 in total: about 6% above the pilot read list's 5,355 and about 61% below the full list's 14,398. The estimate was not re-tokenized.
