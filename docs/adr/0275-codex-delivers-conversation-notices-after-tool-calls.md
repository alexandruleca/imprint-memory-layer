---
title: ADR 0275 — Codex delivers conversation notices after tool calls
description: Imprint uses the Codex session ID from MCP tool-call metadata to share a notice file with Codex's PostToolUse and UserPromptSubmit hooks.
---

- Status: Amended
- Date: 2026-11-30
- Scope: T-ja5sb, Codex stdio sessions and POSIX notice hooks
- Amends: [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md) — extends conversation-based notice delivery to Codex
- Amended by: [ADR 0475](0475-the-hook-after-a-tool-call-tells-what-waits-and-replies-stay-clean.md) — its scope: Codex on native Windows has the hook too, as a call of the session's Imprint server
- Related: [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) (delivery and the 100 ms budget)

## Context

ADR 0240 left Codex on Imprint tool replies and session-start delivery because the Codex MCP server lacked a conversation ID. In Codex 0.171.0-alpha.13.2, `tools/call` carries `_meta.sessionId` and `_meta.threadId`. The session ID is the root thread ID, shared with subagents and supplied to hooks as `session_id`. Codex can pass PostToolUse `additionalContext` to the model. See the Codex source for [MCP tool metadata](https://github.com/openai/codex/blob/rust-v0.171.0-alpha.13.2/codex-rs/core/src/mcp_tool_call.rs#L1543) and [PostToolUse](https://github.com/openai/codex/blob/rust-v0.171.0-alpha.13.2/codex-rs/hooks/src/events/post_tool_use.rs#L136).

## Decision

For a Codex connection, pin the first usable MCP session ID to the Imprint process before dispatching its call. Accept a thread ID as a fallback if the metadata lacks a usable session ID. Explicit client session environment variables retain precedence. Reuse the existing conversation notice directory, refresh loop, and read markers.

Register synchronous PostToolUse and UserPromptSubmit notice hooks in Codex's shell-based profiles, including profiles set up through the WSL bridge. PostToolUse has no matcher so it can deliver after any tool call Codex exposes to the event. The command runs the existing notice script in `sh`, and Codex applies its usual hook trust policy.

## Rejected alternatives

- The MCP server's environment lacks the Codex session ID available to tool shells. Waiting for Codex to provide it there would delay delivery.
- A hook querying a new local service would add an interface and a request on each tool call. The MCP metadata lets both sides use the existing notice files.

## Consequences

The hook can deliver a Board comment after a tool call once the Codex session's MCP server has learned its ID and prepared the notice. The existing refresh loop checks for comment pokes within roughly two seconds. Older Codex versions without usable metadata and native Windows profiles continue to have delivery on Imprint replies. The shell hook is installed on POSIX profiles, including Codex inside WSL. A thread-ID-only client can use the hook when that thread ID matches its hook session ID.

## Invalidation conditions

If supported Codex versions stop providing a matching ID or stop passing hook context to the model, fall back to Imprint replies until a replacement path is verified. If the hook costs 100 ms or more per call on supported configurations, revisit its registration before extending support.

## Validation

The Python notice tests exercise a Codex-shaped MCP request through Board middleware, verify that the claim uses the same ID as the hook, and run the shell hook against the resulting comment file. The Go tests cover registration, relocation, WSL bridge generation, and the hook command with a large payload.

On Ubuntu 26.04.1 under WSL2, 50 invocations per case used `/bin/bash -lc` with a 70 KB PostToolUse payload and Linux-local notice files. Median, p90, and maximum were 12.85, 15.65, and 16.47 ms with nothing pending, and 20.47, 23.98, and 60.91 ms with a notice pending. The measurement includes login-shell startup and the hook process.

On 2026-11-30 the same machine reran it through `/bin/sh -c`, as Codex starts command hooks: 8.02, 9.12 and 11.73 ms with nothing pending, and 16.80, 20.60 and 25.13 ms with a notice pending.

A live `codex exec` run on 2026-11-30 (Codex 0.171.0-alpha.13.2, WSL2) heard a comment mid-turn. The run was ephemeral, ignored the user's `config.toml`, and used a scratch Imprint server and Board. The notice hook was trusted for that invocation only, by its hash in the session flags' `hooks.state`. The session claimed a scratch Task and its server recorded the holder as `conversation:<Codex session id>`. The person's comment, posted while a `sleep 30` shell call ran, came back after that call. The notice file was marked consumed by `PostToolUse`, and the model quoted the comment verbatim. No Imprint tool reply carried it, since the session made no Imprint call after the claim. Native Windows, macOS and the Windows-backed WSL notice directory were untested.
