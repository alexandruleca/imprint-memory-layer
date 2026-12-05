---
title: ADR 0391 — Coding-client MCP sessions default to core tools
description: New coding-client MCP sessions advertise nine compact tool schemas by default, with the full list available on the person's device.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [MCP tools](../mcp.md), [engineering agent pilot](../evaluation/agent-pilot.md#tool-exposure), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)

## Context

The T-ehbz5 agent pilot measured about 6,158 input tokens per request for full read-tool schemas and instructions. The four-tool pilot used about 2,757 tokens, cost 12% less and passed all 25 trials. The trials used search alone. Imprint also needs the Board, skill management and device context in ordinary interactive sessions. T-v2yeb records the resulting tool selection.

## Decision

New coding-client stdio MCP sessions default to the core profile. They expose `search`, `recall`, `get_memory`, `read_source`, `tasks`, `task_edit`, `device_context`, `skills` and `skill_edit`.
Core tool schemas keep validation types, bounds, choices and required fields with compact argument hints. Full schemas retain their longer descriptions.
The person may set `mcp.tools=full` or `IMPRINT_MCP_TOOLS=full` and reconnect to expose the full list. Dispatched sessions retain the full profile to support the tools named in their prompts.
Core sessions direct a person who needs to assign a workspace to the workspace CLI. Embedded applications using the underlying registry retain their existing tool selection. Profiles do not grant permissions.

## Rejected alternatives

- Client-deferred schemas saved listed tokens but cost 11% more over the pilot sessions, which made additional ToolSearch calls and cache writes. They are a client option.
- The four-tool research arm omitted the Board, skills and device context required by Imprint's interactive workflow.

## Consequences

The default list is smaller. Workflows using standalone storage, ingestion, graph tools or workspace assignment through MCP need the full profile.
Configuration is read at process start. Changing the setting takes effect after reconnecting.
Recall can still perform its documented internal evidence reads within either profile.

## Invalidation conditions

If representative Board-heavy or file-expansion trials show that the extra turns caused by core increase total cost or reduce task completion, re-evaluate the list and its argument hints.
If a Dispatched role is designed around the core profile, remove its full-profile exception only after verifying its prompt and tools together.

## Validation

On Linux, stdio tests list exactly nine core tools, refuse standalone calls to a hidden tool and verify the full and Dispatched lists. Tests also cover profile parsing and the core workspace notice.
A local tokenizer comparison used the Arctic Embed v2 tokenizer (SHA-256 prefix `f1cc44ad7faaeec4`), without truncation, padding or special tokens. It counted compact JSON from the stdio tool list and the negotiated instructions on a disposable data directory. Selecting the original pilot's eleven read-tool names from the full-list response gave 4,676 schema tokens and 5,355 total. The nine core tools used 4,609 schema tokens and 5,117 total. All 24 full tools used 13,719 schema tokens and 14,398 total. These are local serialization estimates rather than a repeat of billed Claude trials.
