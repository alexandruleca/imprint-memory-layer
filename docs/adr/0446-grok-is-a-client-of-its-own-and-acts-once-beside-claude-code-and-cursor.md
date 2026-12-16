---
title: ADR 0446 — Grok is a client of its own, and acts once beside Claude Code and Cursor
description: Istaryo registers in Grok's own files under its own client name, here and inside WSL; because Grok also reads Claude Code's and Cursor's files, the server is one entry by name, each hook event is answered once, and the rules are written for Grok only where Claude Code's do not reach it.
---

- Status: Amended
- Date: 2026-12-16
- Amends:
  - [ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md) — where Cursor's rule is: `rules/imprint/imprint.mdc`, a folder Cursor reads and Grok does not, in WSL profiles and on every other system
  - [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) — its "One hook per event": Grok's payloads claim events as Cursor's do, and the read reminder is created once per session
- Amended by: [ADR 0478](0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md) — its known gap: Grok's stored sessions are learned, and its card shows its steps
- Related: [ADR 0026](0026-windows-installer-wsl-client-bridge.md) (the WSL bridge), [ADR 0214](0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md) (the short rules block), [ADR 0264](0264-cursors-imprint-entry-forwards-the-sessions-workspace-and-dispatcher-run.md) (session variables through an entry's `env`), [ADR 0440](0440-cursor-cli-is-told-from-other-programs-that-take-its-name.md) (Grok under Cursor CLI's names), [ADR 0447](0447-an-ended-opencode-session-reaches-the-learner-from-wsl-too.md) (OpenCode inside WSL)

## Context

Grok's CLI was not in the client table.
Where Claude Code or Cursor was connected, a Grok session still reached Istaryo, because Grok reads those clients' files, and it was recorded as Cursor's.
The person could not connect Grok alone, and connecting it beside the others risked every reminder and rule twice.

The facts below were measured on 2026-12-16 with Grok 2.0.15 in WSL Ubuntu-26.04, in scratch homes, against a scripted model on loopback and, where marked, in signed-in sessions.

**MCP servers.** Grok merges `~/.grok/config.toml`, `~/.claude.json` and `~/.cursor/mcp.json` by server name, its own file first, so only one `imprint` starts.
- The server's environment holds only what the entry's `env` names. `${NAME}` is expanded when the session has the variable and passed on as written when it has not.
- The handshake names the client `Cursor`, version `1.0.0`.
- No session id reaches the server, neither in the environment nor in `_meta`.

**Hooks.** Grok runs its own `~/.grok/hooks/*.json` and Claude Code's `settings.json`.
- The same command with the same arguments and environment runs once per event, whatever files name it. Different commands all run.
- Claude Code's SessionStart matcher `startup|resume` matches no Grok session: its sources are `new` and `load`.
- Cursor's `hooks.json` entries did not run.
- A payload names `hook_event_name`, `session_id`, `cwd` and, on a prompt and the end of its turn, `promptId`. `transcript_path` comes with the tool, stop and session end events, not with the session's start.
- A SessionStart hook's context does not reach the model. A PreToolUse hook's `additionalContext` does.

**Rules.** Grok loads `~/.grok/rules/*.md`, `~/.claude/CLAUDE.md`, and the files directly in `~/.claude/rules` and `~/.cursor/rules`, with no check for duplicates and no way to leave one file out.
It does not read subfolders of `~/.cursor/rules`; its manual says so and the run confirmed it.

**Skills.** Grok reads `~/.grok/skills`, `~/.agents/skills`, `~/.claude/skills` and `~/.cursor/skills`, and lists a name once.

## Decision

`grok` is a client in the client table, with `istaryo setup grok`, `connect grok`, `disconnect grok` and, from Windows, `istaryo wsl setup --target grok`.
Everything it writes is in Grok's own folder (`GROK_HOME`, else `~/.grok`), beside what the person wrote there:

| File | What Istaryo puts there |
| --- | --- |
| `config.toml` | `[mcp_servers.imprint]`, whose `env` names the client (`IMPRINT_CLIENT = "grok"`) and forwards `IMPRINT_WORKSPACE` and `IMPRINT_DISPATCH_RUN` |
| `hooks/imprint.json` | SessionStart, Stop, PreToolUse on `Read\|Grep\|Glob` and PostToolUse on Istaryo's search; a file Istaryo owns |
| `rules/imprint.md` | the managed rules block, only while Claude Code's does not reach Grok |

Skills go to `~/.agents/skills` or `~/.grok/skills`, by the fewest-folders plan.

**The person's compatibility settings stay as they are.** Istaryo does not write `[compat.claude]` or `[compat.cursor]`.

**The client's name.** The server takes the client's name from `IMPRINT_CLIENT` where the entry gives one, before the handshake's, and records no version then, since the handshake's is not Grok's.
A hook tells Grok from its payload, whose `workspaceRoot` and `hookEventName` no other client sends together.

**One server.** Grok's own entry wins by name over Claude Code's and Cursor's.

**Each hook event once.** Two rules cover every case:
- Outside WSL, Grok's commands are byte for byte Claude Code's, so Grok runs them once.
- Inside WSL, each client has a launcher of its own and both commands run. The first one claims the event, as ADR 0236 decided for Cursor, with Grok's `promptId` in the place of Cursor's generation. The read reminder's marker is created exclusively, so one of two hooks reminds.

**The rules once.** Claude Code's block reaches Grok through `~/.claude/CLAUDE.md`.
After every connect and disconnect, here and for each WSL profile, Istaryo looks whether that file holds its block and whether Grok's `[compat.claude]` setting still lets Grok read it, and writes or removes Grok's own block to match.
Cursor's rule moves from `~/.cursor/rules/imprint.mdc` to `~/.cursor/rules/imprint/imprint.mdc`: Cursor reads the folder's subfolders and Grok does not.
Setup deletes the file an earlier release wrote only when it holds the text this release writes, the full rule or the short one.
Any other text there becomes a backup beside it, `imprint.mdc.imprint-<timestamp>.bak`, and setup says so: both clients read only `*.mdc` and `*.md` files, and the person may have changed the rule.

## Rejected alternatives

- **Turn off Grok's compatibility with Claude Code or Cursor when connecting it.** It removes every duplicate at once, and with them the person's own skills, rules and hooks that Grok takes from those folders.
- **Connect nothing, and let Grok use what it finds in the other clients' files.** A person with Grok alone gets nothing, the session is recorded as Cursor's, and SessionStart never runs, because Claude Code's matcher does not match Grok's sources.
- **Write Grok's rules file always.** Grok loads each rules file whole, so with Claude Code connected the same block would be in every session's prompt twice, and with Cursor's rule in its former place three times.
- **Never write Grok's rules file, since the handshake's instructions reach the model.** With Grok alone the search-first line would be missing from the rules, which is what ADR 0214 measures for the other clients.
- **Move Claude Code's block into a subfolder of `~/.claude/rules`.** Grok would not read it there, but the block would leave the file every existing installation has it in, for the sake of another client.
- **Keep Cursor's rule where it was and mark it in its front matter.** Grok's manual names `environments` and `disabledEnvironments`, which keep a rule away from local sessions. They are Cursor's own fields, so they would keep it away from Cursor's local sessions too.
- **Tell Grok from the handshake's `clientInfo`.** It says `Cursor`, as Cursor CLI's does.
- **Tell Grok from the server's environment.** Nothing of the session's environment arrives but what the entry names.

## Consequences

- A Grok session is recorded under `grok` on the Agents page, in the activity log and as a Task's holder, with no client version.
- The server has no session id from Grok, so its Board session is the server process's own. Notices keyed by conversation do not reach Grok yet; a hook's payload has the id, and PreToolUse and PostToolUse context reaches the model.
- SessionStart's context reaches no Grok model. The handshake's instructions and the rules carry the same guidance.
- Signed-in Grok started the server twice in succession in both signed-in runs, the first for under a second and without a call, so the activity log holds two rows for such a session. The scripted runs started it once. The cause was not found.
- The Cursor app and Cursor CLI read Istaryo's rule from its new folder. A person who linked to the old path has to follow it.
- A former rule whose text differs from this release's, an earlier release's included, leaves one backup in `~/.cursor/rules`.
- `istaryo learn` does not read Grok's stored sessions, and its Live card shows no steps; both are the Board's Task T-9mb7s. The Stop hook already hands the learner each transcript.

## Invalidation conditions

- If Grok starts reading subfolders of `~/.cursor/rules`, or Cursor stops, then Cursor's rule and Grok's appear twice or not at all, and the rule needs another place.
- If Grok stops running a command once when two files name it, then the claims have to cover PostToolUse and PreToolUse outside WSL as well.
- If Grok names itself in the handshake, then `IMPRINT_CLIENT` is no longer needed for it and the version can be recorded.
- If Grok gives its MCP servers the session's id, then the Board session and notices can use it.
- If Grok gains a setting that leaves one rule file out, then that replaces looking for Claude Code's block after each connect.

## Validation

On the owner's Windows device and its WSL Ubuntu-26.04, 2026-12-16, in scratch homes with a scratch data folder:

- **Beside Claude Code and Cursor, signed in.** One session on Grok's own model called `device_context` through Istaryo's server. SessionStart, the turn's Stop and the session's end each acted once, and the session and its transcript were recorded as `grok`.
- **Beside Claude Code and Cursor, scripted.** One server ran; Istaryo's block, the person's Claude Code text, Cursor rule and Grok rule were each in the prompt once; the read reminder arrived once.
- **Inside WSL, through a Windows runtime.** `istaryo wsl setup` registered Claude Code, Grok and OpenCode, and `istaryo clients` showed Grok and OpenCode as connected there. Both launchers ran for each Stop; one acted and the other was silent. A signed-in session listed Istaryo's 12 tools.
- **Disconnect.** Disconnecting Claude Code gave Grok its own block. Disconnecting Grok left `config.toml`, the person's rules and the other files as they were before, here and in WSL.
- **A configuration kept as links.** With `config.toml` and the `rules` folder of a scratch WSL home linked into a dotfiles folder, setup, a second setup and removal changed the linked files, kept their permissions and left the links ([platform validation](../platform-validation.md#linked-configuration-in-wsl-2026-12-16)).
- `cmd/setup_cursor_test.go` covers which former rules are deleted and which are kept. `cmd/setup_grok_test.go` covers connect, reconnect and disconnect, the rules in each order of connecting, and the WSL profile. `tests/test_hooks.py`, `tests/test_session_env.py` and `tests/test_agent_activity.py` cover the claims and the client's name.

Not verified: Cursor loading its rule from the subfolder in a live session (its manual and the bundle of Cursor CLI 2026.12.14 say it reads `.cursor/rules` recursively), Grok on native Windows and on macOS, and `GROK_HOME` in another place than the home.
