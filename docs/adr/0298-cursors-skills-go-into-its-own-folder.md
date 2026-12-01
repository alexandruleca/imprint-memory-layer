---
title: ADR 0298 — Cursor's skills go into its own folder
description: Imprint counts only on ~/.cursor/skills to reach Cursor, so wherever Cursor is connected every active skill is written there too, beside the folders other clients get, instead of counting on Cursor reading ~/.agents/skills or ~/.claude/skills.
---

- Status: Accepted
- Date: 2026-12-01
- Scope: the person set the direction on Task T-269bp; no Cursor surface was checked after the change (the Task says none is needed)
- Amends: [ADR 0169](0169-skills-and-personas-are-written-into-the-folders-clients-read.md) — Cursor's only skill folder in the client table is `~/.cursor/skills`, so it is always chosen where Cursor is connected
- Related: [ADR 0171](0171-personas-are-written-for-codex-and-cursor.md) (Cursor's personas, unchanged), [ADR 0299](0299-skills-and-personas-reach-the-homes-of-registered-wsl-profiles.md) (the same folder inside WSL profiles), [skills](../skills.md), Task T-269bp

## Context

[ADR 0169](0169-skills-and-personas-are-written-into-the-folders-clients-read.md) listed Cursor's skill folders as `~/.agents/skills`, `~/.cursor/skills`, `~/.claude/skills` and `~/.codex/skills`, and wrote into the fewest folders that reach every connected client. With Claude Code connected, Cursor got nothing of its own: Imprint counted on it reading `~/.claude/skills`; alone it got `~/.agents/skills`.

The person found on 2026-12-01 that Cursor IDE and Cursor CLI never used their Imprint skills, on a native MacBook and in WSL (Imprint memory 5c832ec465569650, Task T-269bp). On the Mac, `imprint skills apply` reported `~/.claude/skills` and `~/.agents/skills` only. What Cursor reads, checked that day with Cursor CLI 2026.12.01-2cce722:

- Its code lists user skill folders `.cursor/skills`, `.agents/skills` and, marked third-party, `.claude/skills`, `.codex/skills` and `.grok/skills`.
- A skill in `~/.claude/skills` and one in `~/.agents/skills` both appeared in the CLI's list.
- One name in `~/.cursor/skills`, `~/.agents/skills` and `~/.claude/skills` appeared once, with the `~/.cursor/skills` copy's description: Cursor collapses duplicates and prefers its own folder.
- Not checked: Cursor IDE, whose third-party setting may leave out `~/.claude/skills`, and which Cursor version on the Mac reads `~/.agents/skills`.

## Decision

The client table lists one skill folder for Cursor, its own `~/.cursor/skills` (`platform.CursorSkillsDirs`). Since a client whose folders include none already chosen adds its own, every pass where Cursor is connected writes each active skill into `~/.cursor/skills` as well as the folders the other connected clients get. That folder keeps its `.imprint-managed.json`, edits made there come back, a skill Imprint did not write there is left alone and listed for adoption, and a name taken by one is reported as before.

Cursor's persona folders stay as [ADR 0171](0171-personas-are-written-for-codex-and-cursor.md) chose them.

## Rejected alternatives

- **Keep counting on `~/.agents/skills` or `~/.claude/skills`.** It holds for the CLI checked, but not on every surface or setting: the IDE's third-party switch can leave out `~/.claude/skills`, and the Mac's Cursor showed no Imprint skill while both folders held them.
- **Always choose every client's preferred folder.** It would put Cursor's skills where this record does, but would also move Cursor's personas into `~/.cursor/agents` where Claude Code's folder already reaches it, which nothing showed to be needed.
- **Only `~/.cursor/skills` for every client.** Claude Code and Codex do not read it.

## Consequences

- Cursor gets the skills on every surface, from the folder it prefers. With Claude Code or Codex connected too, Cursor may also find a copy in their folders; it lists the name once (checked above).
- A device with Cursor connected writes one more folder each pass.
- Skills the user keeps in `~/.cursor/skills` show up on the Skills page and in `imprint skills found` for adoption; one with the name of an Imprint skill is reported and left alone. Skills in `~/.agents/skills` are found for adoption only where Codex, Copilot or OpenCode is connected.
- A device where Cursor was the only client that read `~/.agents/skills` has Imprint's skills taken out of that folder, while they still hold what Imprint wrote, by ADR 0169's rule for a folder no connected client reads.

## Invalidation conditions

- If Cursor stops reading `~/.cursor/skills`, or reads it but not first, list the folder it then prefers.
- If Cursor stops collapsing a name found in several folders and shows each copy, reconsider writing a skill into a folder of Cursor's beside folders it also reads.

## Validation

- `tests/test_registry_files.py` (WSL, 2026-12-01): the plan gives Cursor `~/.cursor/skills` alone and beside Claude Code's and Codex's folders; apply writes it with a manifest; a skill of the user's in it is left alone and listed for adoption, one with an Imprint skill's name is reported; an edit made there comes back to the registry and the other folders.
- `cmd/clients_test.go` (`go test ./cmd/`, Go 1.27.4 on Linux): the client table lists `~/.cursor/skills` as Cursor's skill folder.
- Not run: Cursor IDE or Cursor CLI on the Mac, or a native Windows run.
