---
title: ADR 0299 — Skills and personas reach the homes of registered WSL profiles
description: On a Windows runtime, each WSL profile a client is registered in counts as a connected client of its own, reading the same folders in that profile's home; the registry addresses them as \\wsl.localhost paths and performs reads and writes as that profile's registered Linux user, only while the distribution runs.
---

- Status: Accepted
- Date: 2026-12-01
- Scope: the person set the direction on Task T-269bp; checked with tests on Linux, not on a Windows runtime with a real distribution (the Task says no real-device check is needed)
- Amends: [ADR 0169](0169-skills-and-personas-are-written-into-the-folders-clients-read.md) — the folders written include those of the clients registered in WSL profiles, and a stopped distribution's folders wait until it runs
- Related: [ADR 0026](0026-windows-installer-wsl-client-bridge.md) (WSL profiles of a Windows runtime; probing starts a distribution), [ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md) (Cursor CLI inside WSL), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md) (the MCP route WSL sessions used until now), [ADR 0171](0171-personas-are-written-for-codex-and-cursor.md) (persona folders and formats), [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md) (background work asks which distributions run), [ADR 0298](0298-cursors-skills-go-into-its-own-folder.md) (Cursor's own folder), [skills](../skills.md), Task T-269bp

## Context

On a Windows runtime whose projects and clients live in WSL (the person's Northrend: Cursor CLI, Cursor IDE's WSL window, Claude Code and Codex in Ubuntu-26.04), `registry_files.apply` wrote skills and personas into the Windows home only, `C:\Users\<user>\.agents\skills` and `.claude\skills`. Inside the distribution, `~/.cursor/skills`, `~/.agents/skills` and `~/.claude/skills` were empty (Imprint memory 5c832ec465569650). Claude Code there still found the skills through the MCP handshake's list and the `skills` tool ([ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)); Cursor showed no sign of using that list, and the rule Imprint gives Cursor there tells it to load the `imprint` and `imprint-tasks` skills, which it could not find.

`imprint wsl setup` records each WSL profile it registers a client in (`.wsl-registrations.json`: distribution, user, the probed homes; [ADR 0026](0026-windows-installer-wsl-client-bridge.md)), and `imprint wsl remove` or `imprint disconnect` drops the record. Reading a file in a stopped distribution's `\\wsl.localhost` share starts it, which is why background work asks `wsl.exe --list --running` first ([ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)); the dashboard's skills pass runs every 5 minutes.

## Decision

**Where.** The client table gives each client, beside its skill and persona folders on this computer, the same folders in a WSL profile's homes: Claude Code its config folder's `skills` and `agents`; Cursor the same coverage list as on the host plus `require_skills` for `~/.cursor/skills`, and `~/.cursor/agents` and `~/.claude/agents` for personas; Codex `~/.agents/skills` and `$CODEX_HOME/agents` (TOML); Copilot `~/.agents/skills` and its home's `skills`. `imprint clients --json` reports, under each client's `wsl`, one entry per recorded registration with those folders as `\\wsl.localhost\<distribution>\…` paths, the registration's Linux `user` when set, and a label such as "Cursor in WSL Ubuntu-26.04 (bob)". An unreadable or malformed registrations journal fails `imprint clients` instead of listing empty WSL homes, so apply does not treat known WSL folders as disconnected.

**How.** The registry takes each entry as a connected client of its own and plans, writes, takes back and cleans its folders by [ADR 0169](0169-skills-and-personas-are-written-into-the-folders-clients-read.md)'s rules, unchanged: the same `.imprint-managed.json`, edits made there coming back, nothing Imprint did not write touched, what it finds there listed for adoption. A profile's folders are planned apart from Windows' and from other profiles', since they are other folders. Every trigger that writes local folders reaches them: a sync arrival, `skill_edit`, a change on the dashboard or CLI, the dashboard's pass, `imprint skills apply`, `imprint connect`/`disconnect`, and now `imprint wsl setup` and `remove`.

**As the registered user.** A Windows UNC path into a distribution runs as that distribution's default Linux user ([WSL file permissions](https://learn.microsoft.com/en-us/windows/wsl/file-permissions)). When the registration names another user (`imprint wsl setup --user`), the registry keeps the `\\wsl.localhost` path as the folder's identity and performs every read and write for it inside the distribution as that user (`wsl.exe --user`, the same identity `imprint wsl` and learn already use). The default-user registration keeps ordinary path I/O: UNC is that user. Known folders remember the user so a later cleanup still runs as them.

**Only while it runs.** Before reading any folder in a distribution, a pass asks which distributions run. A stopped one's folders, and every folder when WSL cannot say, are not read, written or removed: they are reported as waiting (`imprint skills apply`, the Skills page) and stay in `data/registry-folders.json` with their distribution (and user), so a pass after the distribution starts writes them, or cleans them when no registered client reads them any more. A pass with no folder in WSL does not ask.

## Rejected alternatives

- **Keep the MCP route alone for WSL sessions.** It works for Claude Code, but Cursor did not use the handshake's list, and its rule names skills it could not find.
- **List the WSL profiles as clients of their own in `imprint clients --json`.** The dashboard's Commands page offers that list as the clients to connect and disconnect; a profile is not one. They sit under their client instead.
- **Read the registrations file from Python.** The Go client table is the one place that knows where each client reads ([ADR 0053](0053-connect-clients-without-touching-the-runtime.md)); a second copy would drift.
- **Map paths with `wslpath -w`, as `imprint wsl setup` does, for the folder identity.** It runs a process in the distribution, which starts it; `\\wsl.localhost` paths name the folder without that. Identity-bound I/O still uses `wsl.exe --user` only while the distribution already runs.
- **Write every WSL folder through UNC alone.** Correct for the default user; wrong for a named `--user` whose home is private or whose files must be owned by them.
- **`chown` after a UNC write.** Still cannot read a private home, and needs rights the Windows runtime may not have inside the distribution.
- **Write regardless of whether the distribution runs.** The 5-minute pass would start a stopped distribution and keep it from shutting down.
- **Skip only writes to a stopped distribution and clean it anyway.** Cleaning reads its folders too, and a folder treated as no one's while unreadable could lose its record and leave Imprint's copies behind for good.

## Consequences

- Cursor, Claude Code, Codex and Copilot running in a registered WSL profile load the user's skills and personas from their own folders there, and the rule's `imprint` and `imprint-tasks` skills exist where it points.
- A change reaches a running distribution at once and a stopped one within a pass of it starting (5 minutes while the dashboard runs). `imprint skills apply` does not start a distribution either; it says which folders wait.
- A profile registered for a named user gets files that user owns and can edit; a private home for that user is reachable. The default-user registration is unchanged.
- WSL sessions still get the handshake's full list ([ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)), which repeats what their folders now hold; the index tells them a listed name is the same item.
- A Linux installation of Imprint inside the distribution that manages the same folders keeps them: a manifest from another runtime is left to it.

## Invalidation conditions

- If reading a stopped distribution's `\\wsl.localhost` share stops starting it, drop the running check.
- If Cursor and the other clients come to load skills through Imprint's MCP server, writing into WSL homes can be retired in favor of that route.
- If Windows clients and WSL clients come to share one home (a client reading the Windows profile from inside WSL), plan the two together instead of apart.

## Validation

- `tests/test_registry_files.py` (WSL, 2026-12-01; the distribution's homes simulated by folders and its running state by a stub): a profile's Cursor, Claude Code and Codex folders are written with manifests and recorded with their distribution; an edit made in its Cursor folder comes back to the registry and to every other folder; a skill of the user's there is left alone, reported and listed for adoption; with the distribution stopped, or WSL unable to say, nothing there is read, written or removed, even after the client is disconnected, and the folders are cleaned once it runs; a pass without a WSL folder never asks; a sync arrival's `apply_quietly` and `skill_edit` reach the profile through the CLI's listing; a private non-default user's `\\wsl.localhost` home is unreachable by ordinary path I/O and is written, taken back and listed for adoption as that user through `wsl_user_fs`, with `user` stored in the known-folders journal.
- `cmd/clients_test.go` (`go test ./cmd/`, Go 1.27.4 on Linux): recorded registrations give each client's folders in the profile as `\\wsl.localhost` paths, a duplicate record once, a custom user named and carried as `user`, two users in one distribution both listed, a home the probe did not find no folder, and clients without WSL folders none.
- Not run: a Windows runtime writing into a real distribution, or Cursor IDE and Cursor CLI in WSL loading the written skills.
