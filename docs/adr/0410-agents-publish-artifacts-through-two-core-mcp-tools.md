---
title: ADR 0410 — Agents publish Artifacts through two core MCP tools
description: The core profile gains artifacts to read and artifact_edit to publish; text arrives inline, other files by path from the project folder or the temp folder, and a file that holds a credential refuses the publish.
---

- Status: Amended
- Date: 2026-12-12
- Amended by:
  - [ADR 0456](0456-a-publish-reads-the-file-it-checked.md) — how a file given by path is read
  - [ADR 0470](0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md) — canvas publication checks every screen and get lists the screens
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0393](0393-coding-client-mcp-sessions-can-use-a-core-tool-profile.md), [ADR 0401](0401-coding-client-mcp-sessions-default-to-the-core-tool-profile.md), [ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md)

## Context

Agents reach Imprint through its stdio MCP server, whose core profile of ten tools is the default for coding clients ([ADR 0401](0401-coding-client-mcp-sessions-default-to-the-core-tool-profile.md)) and costs about 5.7k tokens of schemas and instructions.
The owner wants Imprint's Artifacts to be agents' first pick, which they can only be when the tools are in the list agents see.
The Board and skills each use a read tool and a write tool (`tasks`/`task_edit`, `skills`/`skill_edit`).
Text files fit in a tool call; an image or screenshot sent as base64 costs about a token per three bytes of the model's output.
Every memory write redacts credentials ([ADR 0060](0060-redact-secrets-before-memories-are-stored.md)), but skills refuse a file holding one instead, since a redacted script no longer works ([ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md)); an Artifact is shown and synced, and may later get a Public link.

## Decision

The core profile gains two tools, and the full profile has them too:

- `artifacts` reads: list (by Project, Kind, tag and text), get one with its Versions, read a file of a Version, and the links to an Artifact and to a Version;
- `artifact_edit` writes: create, publish (whole files), edit (find-and-replace on one file, making a new Version), rename, describe, tag, pin and move to a Project.

Publish and edit name the Version they are made from ([ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md)).
A text file arrives inline in the call.
Any other file arrives as a path the MCP server reads: inside the session's project folder (its repository, or the folder of its `.imprint/workspace.json`, not merely the folder the client started the server in) or the temp folder (the system's, and `/tmp`), never in a hidden folder or a file whose name marks it as holding secrets (such as `.env`, `*.pem`, `id_*`). A filesystem or drive root, a home folder or a folder holding the home folder is never a root: a desktop app starts its servers in `/`, and a repository at the home folder would open every file of the person's.
A file may hold 25 MB, a Version 50 MB, and a Version up to 200 files.
A publish whose text holds what Imprint's redaction rules take for a credential is refused, naming the file and the kind of credential; nothing is stored.
Each result gives the Artifact's dashboard link and the new Version's own link.
The dashboard's chat does not get `artifact_edit`, as it gets no other write tool.

## Rejected alternatives

- **The full profile only.** Coding clients default to core, so agents would not see the tools and could not prefer them.
- **One tool for reads and writes.** The Board and skills split them, and a read-only tool lets clients that ask before writes run reads unasked.
- **Binary files as base64 in the call.** A 300 KB screenshot would cost about 100k output tokens.
- **Paths anywhere on the device.** An agent misled by a prompt in a page it read could publish `~/.ssh/id_ed25519` and then sync it to every device, or later share it by Public link.
- **Redacting credentials, as memory writes do.** A page with `[REDACTED:…]` in place of a key no longer works, and the agent would not learn why.

## Consequences

Core grows from ten tools to twelve; the token cost is measured when the tools land and recorded in this record's Validation.
Agents in clients whose own files live elsewhere, such as a WSL session reaching a Windows server, give paths the server maps through `device_context`, or fail with the path they gave.
A page that must hold a key, such as a demo calling a public API, cannot be published; the refusal says so.

## Invalidation conditions

- If the core profile's measured cost rises by more than 1.5k tokens with these tools, reopen whether reads fold into one tool.
- If a client starts passing files to MCP servers itself (MCP resources or uploads), take files that way rather than by path.

## Validation

On Linux (WSL, Python 3.12), `tests/test_artifacts.py` passed for files by path inside and outside the allowed roots, hidden folders, secret-named files, a symbolic link out of the root, the file and Version limits, a credential refusing a publish with nothing stored, and results that give both links and the session's held Task; the MCP contract, core-guidance, recall and chat-coverage tests passed with the two tools in both profiles and out of the dashboard's chat.
Listed in-process with the core profile, the tools' schemas and Imprint's instructions grew from 11,303 to 13,928 characters (the two tools 827 and 1,794), about 770 tokens at the pilot's 3.4 characters per token.
A review of the first implementation found that the roots came from the client's start folder and that `base="latest"` passed the stale-base check; both are fixed and tested: the tool reads from the resolved project folder, a root, home or a folder above it is refused, `/tmp` counts on every POSIX system (macOS's temp folder is elsewhere), `latest` is refused as a base, a text file is scanned for credentials whatever its name, before the store is locked, and `imprint workspace delete` and `imprint wipe` remove a workspace's Artifacts (Go `cmd/tasks_test.go`).
Paths given by a WSL client to a Windows server, and Windows and macOS runs, are not verified yet.
