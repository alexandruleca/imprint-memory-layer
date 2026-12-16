---
title: ADR 0447 — An ended OpenCode session reaches the learner from WSL too
description: Istaryo's OpenCode plugin has one default export that both major versions load and hands over a session when its turn ends; the plugin can be registered inside WSL, and the Windows runtime reads that session from a local copy of OpenCode's database and its write-ahead log.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0124](0124-opencode-sessions-are-exported-from-its-database.md) — the plugin's format and events, where the database is opened, and its rejected "A WSL registration target"
- Related: [ADR 0026](0026-windows-installer-wsl-client-bridge.md) (the WSL bridge), [ADR 0077](0077-stop-hook-hands-turns-to-one-waiting-learner.md) (the detached learner), [ADR 0446](0446-grok-is-a-client-of-its-own-and-acts-once-beside-claude-code-and-cursor.md) (Grok inside WSL)

## Context

ADR 0124 left a WSL registration for when someone uses OpenCode there, and was not run against a live OpenCode.
The owner uses OpenCode 2.5.1 in WSL Ubuntu-26.04 with Istaryo on Windows.
Running it on 2026-12-16 showed two failures.

**The plugin did not load.** OpenCode 2.5.1 logged `failed to load plugin`, "Plugin must export a default definition with an id and an effect or setup function".
No session was handed over, in WSL or anywhere else.
In a plugin it does load, no `session.idle` or `session.status` arrived in two runs: the end of a turn was `session.execution.succeeded`, with the session's id and no folder.
Every plugin instance, one per project folder, received the events of every session of the server.

**The database could not be read from Windows.** OpenCode keeps `opencode.db` in write-ahead mode.
Opened over `\\wsl.localhost` with Python's `sqlite3` on Windows:

| Opened as | Result |
| --- | --- |
| the file's `as_uri()` | `invalid uri authority` |
| `file:////wsl.localhost/…?mode=ro` | `database is locked` |
| the same with `immutable=1` | opens, without what is still in the log |
| a local copy of the database and its `-wal` file | opens with everything |

## Decision

**The plugin.** `plugins/imprint.js` has one default export in the shape OpenCode's migration guide gives for serving both versions: `id` and `setup()` for version 2, `server()` for version 1.
- Version 2: it follows `session.execution.succeeded`, `failed` and `interrupted`, asks OpenCode for the session, and hands it over only in the instance of the session's own folder.
- Version 1: it follows `session.idle` and an idle `session.status`, as before.

**Inside WSL.** `istaryo wsl setup --target opencode` writes the launcher, the server entry, the instructions file and the plugin into the profile's OpenCode folder.
The plugin runs the launcher's `hook opencode-idle`.
The launcher passes the profile's registered OpenCode data directory (probe's `OpenCodeData`, which follows that home's `XDG_DATA_HOME`) so the idle export opens the same store `istaryo learn` uses.

**Reading the database.** A database on a Windows share is copied with its `-wal` file to a temporary folder and read there.
It is taken again when the database file or its log's header changed meanwhile, which is what a checkpoint does, or when the log went away, which is what quitting OpenCode does.
After five tries it is given up, and the learner's log says that the database "kept changing while it was copied".
Commits in between only append to the log and do no harm.
A database on a local disk is opened read-only in place, as before.

## Rejected alternatives

- **Open the database over the share.** Each way failed or missed messages (Context).
- **Export the session inside the distribution and send it through the bridge.** The bridge needs no Linux Python, and an export there would need one, or a second exporter in another language.
- **`opencode session export`.** OpenCode 2.5.1 has it, and ADR 0124 says such a command replaces reading the database if it gives the same content. From Windows it means entering the distribution and reaching OpenCode's background server for every session, and OpenCode 1's sessions would still need the reader. Its output was not compared with the export, so ADR 0124's condition stays open.
- **Keep the former named export beside the new one.** OpenCode 1 before 1.18.29 calls every export as a function, so the default object would fail there either way.
- **Hand over from every instance and let the learner drop the copies.** Each instance knows only its own folder, so a session would be offered with another project's folder, which decides its workspace.

## Consequences

- OpenCode sessions are learned about a minute after a turn ends, here and from WSL.
- OpenCode 1 before 1.18.29 does not load the plugin. `istaryo learn` still reads its sessions on this computer.
- A registered WSL profile's OpenCode data folder is also one of `istaryo learn`'s stores, so sessions from before the registration are learned by it.
- A copy needs room for the whole database for the time of one export.
- OpenCode reads `~/.claude/CLAUDE.md` when it has no `AGENTS.md` of its own. With Claude Code connected too, Istaryo's block is then in an OpenCode prompt twice, as it was before this record.

## Invalidation conditions

- If OpenCode changes the plugin's shape or the names of the `session.execution` events, then sessions stop being handed over and the plugin must follow.
- If the learner's log shows a database that "kept changing while it was copied", then reading needs SQLite's own backup inside the distribution.
- If OpenCode offers its sessions over an API of its running server, then asking it replaces the copy.

## Validation

On the owner's Windows device and its WSL Ubuntu-26.04, 2026-12-16, with OpenCode 2.5.1 in a scratch home, a scripted model on loopback and a scratch data folder:

- The former plugin failed to load. The new one loaded, and two sessions in two folders were each exported once by the Windows runtime, with their own folder, messages and tool calls. `istaryo learn`'s export read all 11 sessions of that store from Windows; the learning after it, which is the same for every store, was not run there.
- `opencode mcp list` showed `imprint` connected, and a session's own catalog listed Istaryo's 12 tools and called `device_context`.
- `istaryo wsl remove` and `istaryo disconnect opencode` left `opencode.json` with the person's provider alone.
- `cmd/setup_opencode_test.go` runs the plugin in Node as each version would. `tests/test_opencode_sessions.py` covers the copy, a checkpoint and OpenCode quitting during the copy, what the learner's log says when it is given up, and a database on a local disk.

Not verified: OpenCode 1 with the new plugin in a live run, a session on OpenCode's own models, and an OpenCode on native Windows or macOS.
