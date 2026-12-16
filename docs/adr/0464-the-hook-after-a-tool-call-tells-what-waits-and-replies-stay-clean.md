---
title: ADR 0464 — The hook after a tool call tells what waits, and replies stay clean
description: In Claude Code, Codex, Cursor CLI, Grok and OpenCode a hook after each tool call tells the session its comments and messages mid-turn; Istaryo's tool replies carry them only in a session whose hook is not seen to run.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: T-0d3c1. Cursor and Grok on Linux, in WSL and on macOS; Claude Code, Codex and OpenCode 2 on native Windows too. macOS was not tried.
- Amends:
  - [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) — its "Delivery": a tool reply carries a notice only where no hook runs
  - [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md) — its hook: also in Cursor, Grok and OpenCode, also after a failed call, and it leaves a stamp that the server reads
  - [ADR 0275](0275-codex-delivers-conversation-notices-after-tool-calls.md) — its scope: Codex on native Windows has the hook too, as a call of the session's Istaryo server
- Related: [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md) (messages from the dashboard), [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) and [ADR 0446](0446-grok-is-a-client-of-its-own-and-acts-once-beside-claude-code-and-cursor.md) (Cursor and Grok run Claude Code's hooks), [ADR 0447](0447-an-ended-opencode-session-reaches-the-learner-from-wsl-too.md) (OpenCode's plugin), [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) (sessions hold claims)

## Context

The person asked for a mid-session inbox in every client, "that way we could not polute the context on every imprint call with the recent board things comments".
Claude Code, and Codex outside native Windows, had the hook of [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md).
Cursor, Grok, OpenCode and Codex on Windows heard only in the next Istaryo reply, and in every client a reply could carry a notice that the hook would have told a moment later.

Two things were missing: the server has to know which conversation calls it, and a reply has to know whether the hook will do the telling.
What each client offers was tried on 2026-12-16:

- Claude Code names the conversation in the server's environment, Codex in each call's `_meta`.
- OpenCode 2 names it in each call's `_meta` too, under `ai.opencode/sessionID`, and one server serves every session of a folder.
- Cursor CLI and Grok tell their MCP servers nothing. Their hooks get the conversation, and the hook and the server have the client's process as a common ancestor.
- Cursor shows the agent a `postToolUse` hook's `additional_context`. After a call it refused it runs `postToolUseFailure` and drops the text, and nothing in the payload tells a refusal from a failure.
- Claude Code and Grok report a failed call apart from a successful one (`PostToolUseFailure`), and Claude Code's plain `PostToolUse` hook then does not run.
- Codex 0.172.0 on native Windows runs a command hook as `powershell.exe -NoProfile -Command`. PowerShell took 560 to 580 ms to start there, and it cannot run a command that starts with a quoted path, which is the form Istaryo's `SessionStart` and `Stop` hooks had.
- The same Codex can call a tool of a connected MCP server as a hook (`mcp_tool`), which starts no process.

## Decision

**The hook tells, the reply only without one.**
Each run of a notice hook leaves a stamp, `data/prompt-notices/<conversation>.hook`.
When a call of Istaryo's tools begins, its server compares the stamp with the one it saw when the last call began.
A new one means that the hook runs: the reply carries nothing, the server prepares the notice file, and the hook after that very call tells it.
An unchanged one means that it does not, and the reply carries what waits, as before.
On a session's first call a stamp from at most ten minutes before the server started counts, or the announcement below.
Stamps are compared with each other and never with the clock.

**Whose call it is** ([`client_session.py`](../../imprint/client_session.py)).
The environment comes first, then the call's `_meta`.
For Cursor and Grok a second hook, before a call of one of Istaryo's tools, announces the conversation.
The server leaves `client-<process>` in the notice folder, named after the process that started it; the hook walks up its own ancestors until it finds that file, and writes the tool's name beside it under the conversation's id.
In a WSL profile with Istaryo on Windows, the launcher passes the client's process id on, and the file's name starts with the distribution.
When two conversations of one process announce the same tool within two seconds, the call goes to the one that called last, if it is among them, and otherwise to neither: its reply then carries what waits for the process.
One server now keeps leases, activity and notice files for each conversation it has seen in the last day.

**How each client tells it.**
Claude Code, Cursor, Grok and Codex outside native Windows run one shell script, [`prompt_notices.sh`](../../imprint/prompt_notices.sh), which answers in each client's form.
OpenCode's plugin does the same inside OpenCode, around every tool call.
Codex on native Windows calls `tasks` of the session's own server with `action: "hook"`.
The server answers that before anything else sees it, so it is no activity of the agent's, and the tool's description does not offer it to agents.
There Istaryo's `SessionStart` and `Stop` hooks now use PowerShell's call operator.

**A notice is not spent where the client would drop it.**
The script takes nothing on Cursor's failed calls, on Cursor's and Grok's prompts, whose hooks' text they drop, or on a call the person interrupted.
The notice then waits for the next call or reply.

The reply to a claim still brings the person's unread comments on that Task ([ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md)): they are part of taking the work over.

## Rejected alternatives

- **Keep notices in the replies as well.** The agent would read each one twice or the reply would still grow, which is what the person asked to end.
- **A setting that says the hook is installed.** Installed is not running: Codex waits for the person's trust, hooks can be switched off, and an older profile may lack them. The stamp says what happened.
- **Compare the stamp's time with the server's clock.** File times and the clock differ by enough on Windows to have broken the poke check before.
- **The newest conversation in the folder, for Cursor and Grok.** Two sessions in one folder would get each other's comments.
- **A command hook for Codex on Windows.** It was built first, as a subcommand of `istaryo` that took 27 ms. Codex starts it through PowerShell, which makes it about 600 ms after every tool call.
- **A background hook for Codex on Windows** (`async`). The agent would not wait, but each tool call would still start a PowerShell.
- **`postToolUseFailure` for Cursor.** A first version used it and lost a comment after a refused call.

## Consequences

An agent in any of the five clients hears a comment or a message after its next tool call, and Istaryo's replies hold only what was asked for.

The time a hook adds to a tool call while nothing waits, in ms:

| Where | Median | Slowest |
| --- | --- | --- |
| Claude Code, Cursor, Grok in WSL | 5 to 11 | 18 |
| Codex in WSL | 12 | 16 |
| Any of the four in WSL with Istaryo on Windows | 32 to 37 | 48 |
| OpenCode's plugin in WSL | 0.4 | 1.2 |
| OpenCode's plugin in WSL with Istaryo on Windows | 12 | 23 |
| Claude Code on Windows, in Git Bash | 69 to 71 | 90 |
| Codex on Windows | 5 | 25 |
| OpenCode's plugin on Windows | 0.7 | 11 |

Nearly all of Git Bash's share is its own start.

These stay on Istaryo's replies:

- Cursor and Grok on native Windows, and Claude Code there without Git Bash, since PowerShell alone takes longer than the budget;
- OpenCode 1, whose plugin only learns;
- Dispatched Grok and OpenCode sessions, which run without the person's hooks and without Istaryo's data folder;
- a Codex older than `mcp_tool` hooks on Windows.

Codex asks once more to trust its hooks on Windows, since their text changed.
In OpenCode, Istaryo's tools run inside its Code Mode, so the text is added to the result of that outer call.
The Agents page has one row for each server, so of several OpenCode sessions in one folder it shows the one that called last.

## Invalidation conditions

- If Cursor or Grok names its conversation in an MCP call, then the announcing hook and the walk through ancestors go.
- If Cursor tells a refused call from a failed one, or keeps the hook's text for both, then its failed calls can tell notices too.
- If a client reports a hook's text as delivered, then that replaces the stamp.
- If Codex stops calling MCP tools from hooks, or asks for approval each time, then Codex on Windows goes back to replies.
- If a hook adds 100 ms or more to a tool call in a client with nothing waiting, then that client loses it, as in [ADR 0212](0212-agents-talk-through-comments-on-tasks.md).

## Validation

Real sessions on 2026-12-16 against this branch's server with scratch data: one comment came during a 7-second shell command, one at the moment of an Istaryo call.
Claude Code 2.1.348, Codex (0.172.0 on Windows) and Cursor CLI 2026.12.15 used their own models, Grok 2.0.21 and OpenCode 2.5.1 (2.4.3 on Windows) a scripted one.

- **In WSL**, all five clients, two sessions at once in one folder: each heard its own two comments once, after the shell command and after the Istaryo call, and no reply carried one.
- **In WSL with Istaryo on Windows**, all five, two sessions at once: the same.
- **On native Windows**, Claude Code, Codex and OpenCode, alone and two at once: the same.
- **Without the hook**, each client in WSL, Grok in WSL with Istaryo on Windows, and the three on native Windows: each comment came once, in the next Istaryo reply.
- **During a command that fails**, Claude Code, Codex, Grok and OpenCode in WSL: the comment came after that call. In Cursor it came after the next one that succeeded.

OpenCode needed `"protocol": "legacy"` in its entry for Istaryo in the runs on Windows and in WSL with Istaryo on Windows. The server took about 7 seconds to start there; OpenCode had given up on the newer handshake by then, and the server refuses the older one after answering the newer. That is a defect of the connection, not of the notices, and is not solved here.

Not run: macOS; a Codex on Windows without `mcp_tool` hooks; the Cursor app; a Codex window rather than `codex exec` on Windows; a call the person interrupts, which only unit tests cover; a Dispatched Cursor session, whose own settings folder may leave the hooks out, so that it hears in replies.
