---
title: ADR 0264 — Cursor's Imprint entry forwards the session's workspace and Dispatcher run
description: Imprint's Cursor MCP entries, native and in a WSL profile, forward IMPRINT_WORKSPACE and IMPRINT_DISPATCH_RUN from the session through ${env:…} references, and Imprint's server treats a reference Cursor left unexpanded, or an empty value, as unset.
---

- Status: Accepted
- Date: 2026-11-28
- Amends:
  - [ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md) — the WSL profile's `imprint` entry: its `env` forwards the two variables instead of being empty
- Related: [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (the `IMPRINT_WORKSPACE` pin), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher marks the sessions it starts), [ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md) (what a Dispatched session's Tasks may not do), [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) (Cursor's hooks)

## Context

The Dispatcher starts each session with two variables in its environment ([`imprint/dispatch/dispatched.py`](../../imprint/dispatch/dispatched.py), `_env`): `IMPRINT_WORKSPACE`, the Task's workspace, and `IMPRINT_DISPATCH_RUN`, the run's id. The session's Imprint server reads both:

- `IMPRINT_WORKSPACE` pins its workspace whatever its folder says ([ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md); `workspace_policy.resolve`).
- `IMPRINT_DISPATCH_RUN` tells `tasks_tool._dispatched` that it serves a Dispatched session, so a Task it creates as Ready starts in Backlog ([ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md)).

Task T-gep6e built the Dispatcher's Cursor CLI runner. A real run there showed that Cursor CLI 2026.11.22 starts stdio MCP servers with a reduced environment. The Imprint server had only USER, HOME, LOGNAME, TERM, PATH, SHELL, NODE_DISABLE_COMPILE_CACHE and PWD (read from `/proc/<pid>/environ`). Shell commands get the full environment.

- **Windows runtime, project in WSL** (the owner's setup). The server is a Windows process started through WSL interop. It took its Windows environment from the `wsl.exe` that started the session, so both variables still reached it.
- **Native Linux runtime.** Neither variable reaches the server. It has no workspace pin. The Dispatched check falls back to the Board's history, which marks the session only once it has taken the claim over.

Cursor expands `${env:NAME}` and `${NAME}` in `mcpServers` entries, and an entry's `env` values reach the server. Task T-kh600 checked with a real run what Cursor does with an unset variable. A stub server, started by `agent mcp list-tools` from a project's `.cursor/mcp.json`, got these values:

- a set variable: its value (`KH600_SET=present`);
- an unset one: the literal text, `IMPRINT_WORKSPACE=${env:IMPRINT_WORKSPACE}`.

The same run gave the same environment to the server of this change's base commit. Every tool call failed with `Invalid or unknown pinned workspace: ${env:IMPRINT_WORKSPACE}`. A literal `IMPRINT_DISPATCH_RUN` would also mark every interactive session as Dispatched.

## Decision

Imprint's Cursor MCP entries forward both variables from the session:

- the native entry that Cursor's setup writes on Windows, macOS and Linux ([`cmd/setup_cursor.go`](../../cmd/setup_cursor.go)), beside `PYTHONPATH` and `IMPRINT_DATA_DIR`;
- the WSL profile's entry ([ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md)), whose `env` was empty.

Each entry gets `"IMPRINT_WORKSPACE": "${env:IMPRINT_WORKSPACE}"` and `"IMPRINT_DISPATCH_RUN": "${env:IMPRINT_DISPATCH_RUN}"`. Setup merges them into an existing entry, like every key it owns, and keeps the user's own variables.

Imprint's server (`python -m imprint`) removes either variable from its environment when the value is empty or a whole `${env:NAME}` or `${NAME}` reference ([`imprint/session_env.py`](../../imprint/session_env.py)). It does so before anything reads the environment. A server in an interactive Cursor session therefore behaves as it did without the variables, and its child processes do not inherit the literal.

This record covers Cursor's entries only.

## Rejected alternatives

- **Leave the entries as they were.** A Dispatched session passes `workspace=` on each call, as its prompt says, and the Board's history marks it once it has taken the claim over. The Task started from this state. On a native Linux runtime, though, the server's own default workspace is then its folder's. Until the claim is taken over, the server also does not know that it serves a Dispatched session.
- **Check for the literal wherever a variable is read.** The server reads them in `workspace_policy.resolve`, `config.get_active_workspace`, `tasks_tool._dispatched` and the Agents page's session record, and a child it starts, such as the shared Qdrant daemon, inherits its environment. One removal when the server starts covers them all, and the literal never reaches a child.

## Consequences

- On a native Linux runtime, a Dispatched Cursor session's server pins the Task's workspace and knows it is Dispatched from its first call.
- A variable set in the shell that starts Cursor now reaches Imprint's server, as it does for clients that pass their whole environment. An `IMPRINT_WORKSPACE` exported there pins Cursor's sessions to it.
- In a WSL profile, the entry gives the values to the Linux launcher. A Windows process started through interop receives a Linux variable only when `WSLENV` names it, and Cursor's reduced environment has no `WSLENV`. So the Windows server keeps taking both variables from the `wsl.exe` that started the session, as before. The entry matches the native one, and the server discards a literal in either place.
- Cursor ties a project `.cursor/mcp.json` server's approval to its expanded entry. The stub needed a new approval once the variables' values changed. A user `~/.cursor/mcp.json` entry needs no approval: Imprint's started without one. So a run id that changes with every run asks for nothing.
- Not checked: the Cursor app, and Cursor on Windows or macOS. If they expand an unset variable to an empty value, the server treats that as unset too.

## Invalidation conditions

- If Cursor passes the session's whole environment to stdio MCP servers, then the forwarding is redundant and the entries may drop it.
- If Cursor resolves an unset reference to something other than an empty value or the reference's own text, or refuses to start the server, then the entries must stop forwarding or handle that value.
- If Cursor starts tying user `mcp.json` approvals to the expanded entry, then every Dispatched run would ask for approval, and the forwarding must change.
- If a real value of either variable can look like `${NAME}`, then the server's removal is wrong. Today it cannot: workspace names are lowercase letters, digits and hyphens, and the Dispatcher generates run ids.

## Validation

On the owner's device (WSL Ubuntu-26.04 as a Linux computer, Cursor CLI 2026.11.22-e9042b2), 2026-11-28:

- **Unset references.** The stub server described above showed that a set variable is expanded and an unset reference arrives as its text. The run used a project `.cursor/mcp.json` in a scratch git repository.
- **Native Linux runtime.** This change's `SetupCursor` wrote a scratch home's `~/.cursor/mcp.json`. The entry pointed at this tree's server, the project's Linux virtual environment and a scratch data folder, with Qdrant on an unused port. Cursor took its sign-in through `XDG_CONFIG_HOME`.
  - `agent mcp list-tools imprint` started the server without asking for approval and listed its 23 tools.
  - With the variables set, the server's `/proc` environment held `IMPRINT_WORKSPACE=kh600` and `IMPRINT_DISPATCH_RUN=kh600-run-1`. Without them, it held the literal references.
- **What the server does with them.** A client script, not Cursor's agent, started the server with each captured environment.
  - Variables set: `device_context` reported workspace `kh600` with the reason `IMPRINT_WORKSPACE`. A Task created as Ready went to Backlog ("A Dispatched session's Tasks start in Backlog").
  - Literal references: the server resolved workspace `default` by itself, and the Task stayed in Ready.
  - The base commit's server failed both calls on the literal references.
- **Not run:**
  - a Cursor agent session calling `device_context`: the print run (`agent -p --force`) was refused by the working session's safety check;
  - a Dispatcher-launched Cursor session: the Cursor runner (T-gep6e) is not on this branch;
  - the Cursor app, and Cursor on Windows and macOS.
- **Tests.** `go test ./...` (Go 1.27.4, Linux) passes. It covers both entries, the merge into an earlier entry that keeps the user's variable, and a second setup that changes nothing. `tests/test_session_env.py` covers the removal and checks that the server performs it before anything else.
