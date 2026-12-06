---
title: ADR 0401 — Coding-client MCP sessions default to the core tool profile
description: mcp.tools defaults to core once desktop apps pin full, Codex forwards Dispatched env vars, and every core-facing hint names only core tools.
---

- Status: Accepted
- Date: 2026-12-06
- Amends: [ADR 0393](0393-coding-client-mcp-sessions-can-use-a-core-tool-profile.md) — the default profile and the texts a core session receives
- Related: [MCP tools](../mcp.md), [ADR 0264](0264-cursors-imprint-entry-forwards-the-sessions-workspace-and-dispatcher-run.md)

## Context

ADR 0393 shipped the ten-tool core profile as an opt-in (`mcp.tools=core`) because a default core would have reached desktop apps that start the same `-m imprint` process, and because rules blocks, unknown-workspace replies and `detail="full"` follow-ups still named tools core hides.
Its invalidation condition for T-y91xj was: once no text a core session receives names a hidden tool and desktop apps keep the full list, make core the default.
Codex was also unverified: its stdio MCP launcher copies only a short default allowlist plus `env_vars`, so without naming `IMPRINT_DISPATCH_RUN` a Dispatched Codex run would get core even when the parent process carried the pin.

## Decision

`mcp.tools` defaults to `core`.
Claude Desktop and OpenClaw registrations set `IMPRINT_MCP_TOOLS=full` so those apps keep ingestion and graph tools.
ChatGPT Desktop shares Codex's entry: its optional Custom Instructions snippet names only core tools.
Codex's MCP entry (native and WSL) lists `IMPRINT_WORKSPACE`, `IMPRINT_DISPATCH_RUN` and `IMPRINT_DISPATCH_DEADLINE` in `env_vars`.
Generated rules (`ImprintBase`), the shipped `imprint` skill, unknown-workspace replies and core `detail="full"` follow-ups instruct only tools available in core (`get_memory`, `read_source`, `recall`, the Board and skill tools, and the workspace CLI).
Dispatched sessions keep the full profile through `IMPRINT_DISPATCH_RUN`, as ADR 0393 decided.

## Rejected alternatives

- Leaving `full` as the default forever: coding clients would keep paying the full schema cost ADR 0393 measured.
- Pinning every client including Codex to `full` so ChatGPT Desktop keeps graph tools without a core snippet: that would undo the coding-client token saving for Codex.
- Relying on Codex to inherit the parent environment for Dispatched pins: Codex's stdio launcher does not; `env_vars` is the supported whitelist.

## Consequences

New coding-client sessions list ten compact schemas unless the person chooses `full`.
People who already set `mcp.tools=core` see no change; people who relied on the previous default of `full` without setting it get core on the next reconnect and can set `full` explicitly.
Desktop Claude and OpenClaw keep their previous tool list through the registration pin; re-run setup to write the pin into an existing installation.
A Dispatched Codex run that predates this `env_vars` line still needs a reconnect or re-setup to forward the pin.

## Invalidation conditions

If a desktop workflow that Claude Desktop or OpenClaw cannot satisfy with the pinned full list appears, reopen which apps pin `full`.
If Codex stops honouring `env_vars` for local stdio, Dispatched Codex runs must gain another verified forward path before core stays the default.
If representative Board-heavy or file-expansion trials show that core increases total cost or reduces completion versus full, reopen the default.

## Validation

On Linux (WSL), stdio tests list core by default, full when `mcp.tools=full`, and full when `IMPRINT_DISPATCH_RUN` is set; a hidden-tool call returns an error containing `Unknown tool`; the core recall `plan` hint is pinned; workspace notices and unknown-workspace replies name the CLI, not `use_workspace`.
Go tests cover Claude Desktop's `IMPRINT_MCP_TOOLS=full` pin, Codex `env_vars` rendering through `tomlutil`, and that `ImprintBase` / the desktop snippet name no hidden tools.
Codex's allowlist behaviour was verified against its published stdio launcher source (default env allowlist plus `env_vars`); no live Dispatched Codex handshake was run in this change.
