---
title: Hosted sessions
---

A hosted session is an agent that Istaryo runs and you talk to on the dashboard, without a terminal.
**New session**, above the cards on **Live**, starts one in Cursor, Grok, OpenCode, Claude Code or Codex.
`istaryo rc start <client> [folder]` asks the dashboard to start one the same way, with remote control on, in the current folder or the folder you name.
Only your dashboard holds the secret that starts one ([ADR 0320](../adr/0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)), so on a usual install the command says to use **New session** instead; it starts one where the dashboard's secret is set in the terminal's environment, as in a container.
Only you start one: no agent tool can.

## Start one

1. Choose a project this device knows a folder for: one you mapped, or one where an agent session last worked.
2. Choose the agent. The form shows those installed where the project lives; with only one, it names it.
   One that cannot run there is switched off, with the reason.
3. Optionally choose a model from the agent's own list, else it uses your default, and a mode: **Agent**, **Plan** or **Ask** (OpenCode, Claude Code and Codex have no Ask).
4. Type the first message and choose **Start**. The panel opens at once.

The session works in the project's folder, inside its WSL distribution on Windows and natively on Linux; Cursor also on macOS, where Claude Code and Codex are unchecked.
A project with its folder on Windows itself is listed but cannot be chosen.
A session runs only here: a terminal cannot continue it.
The other way works for Claude Code: a conversation you had in a terminal can go on here ([below](#continue-a-terminal-conversation)).
At most `agents.hosted_max` (4 by default) run at once on this device; the form says when that many run.

On the [Board](board.md), **Work on this** offers the clients found for the Task's project ([ADR 0485](../adr/0485-hosted-task-sessions-use-linked-worktrees.md)).
Cursor works in the project folder.
Grok and OpenCode need a Git repository and access to Istaryo's Board tools.
Each works in its own linked checkout on the Task branch, which must be free when a new session starts.
At the end, Istaryo removes a clean checkout when the session made no commits or the remote Task branch contains its work.
If the checkout has local files, is locked or its publication cannot be verified, the session reports where to find it.
Reopening the session returns to that checkout or recreates it on the branch.

## What confines it

The form and the panel say what confines a session.
Claude Code and Codex run as they do in your terminal ([below](#claude-code-and-codex)).

| | Cursor | Grok and OpenCode |
| --- | --- | --- |
| Sandbox | Cursor's own helper, where it runs; else none, and the panel says why | Istaryo's, always: where it does not hold, the session does not start |
| Writes | the project, `/tmp`, `~/.cursor` and Cursor's sign-in folder | the project and a folder of the session's own |
| Commits | yes | only in a linked worktree on a branch with a slash in its name, such as `fix/rounding`: a main checkout's git folder is read-only, and a branch without a slash lies beside `main` |
| Your key files and sign-ins | can be read | hidden, except what the agent itself signs in with; API keys in environment variables can be read |
| Other files, network | can be read; open | can be read; open |
| Istaryo's tools | no, except in a session on a Task, which runs without a sandbox | yes |
| Your other MCP servers | yes, inside the sandbox | no |
| Your hooks and plugins | yes, inside the sandbox | Grok: no; OpenCode: its plugins, inside the sandbox |

### Cursor

Cursor ignores its own sandbox in this mode, so Istaryo starts the whole session inside Cursor's sandbox helper, `cursorsandbox`, beside Cursor's binary ([ADR 0322](../adr/0322-a-hosted-cursor-session-runs-inside-cursors-own-sandbox-helper.md)).
In `~/.cursor`, `mcp.json`, `hooks.json`, `rules/`, `skills/`, `agents/`, `commands/` and `imprint-wsl` stay read-only.
Windows programs do not start from WSL, and even a command you allow fails to write anywhere else.
Each start checks the sandbox first.
Where it cannot confine (no helper, no Landlock, a test write that got through), the session runs without it.
A session from **Work on this in Cursor** also runs without it, because it needs Istaryo's tools to claim its Task.
Istaryo never passes `--force`.
A command, an edit, a read outside the project, a web request or an MCP tool outside your Cursor allowlist asks first.

### Grok and OpenCode

Both run inside [Istaryo's sandbox](../adr/0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md), as their Dispatched sessions do, with copies of your settings in a folder of the session's own ([ADR 0477](../adr/0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)).
Preparing that takes some seconds, so **Start** takes longer than for Cursor.

- **Grok** works with the permission mode you set in its `config.toml`: it asks you (`default`), or its reviewer decides and asks you when unsure (`auto`, also where you set it to approve everything).
  It uses your sign-in without changing it.
  When that sign-in is about to end, the session is closed and says so: open Grok once, send a message, and reopen the session.
- **OpenCode** asks what your own permission rules have it ask.
  It uses the `model` in your `opencode.json`; without one, the form has you choose.
  Its own question tool is switched off, because OpenCode cannot show it here, so it asks in its reply instead.
  A session whose model uses a sign-in through a browser is closed shortly before that sign-in ends, as Grok's is; an API key has no such end.

Both have Istaryo's tools where Istaryo is connected to them (in WSL, `istaryo wsl setup --target grok` or `opencode`), and OpenCode asks before each one unless your rules allow it.

### Claude Code and Codex

Istaryo runs each through its adapter for the Agent Client Protocol, `claude-agent-acp` and `codex-acp` from npm at pinned versions, on your own `claude` or `codex` and its sign-in, a subscription included ([ADR 0512](../adr/0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
They need Node.js 22 or later where the project lives; the form says when it is missing.
The first start fetches the adapter through `npx`, which takes some seconds.

- **Claude Code** runs without a sandbox, as in your terminal, with your settings, hooks, MCP servers and permission rules, and the panel says so.
  Istaryo sets its **Default** mode, which asks before what your rules do not allow, or **Plan**.
- **Codex** runs in its own `workspace-write` sandbox: it writes in the project and asks before what needs more, such as the network.
  **Plan** is its plan collaboration mode.
- Neither runs in a mode that acts without asking you: Claude Code's `bypassPermissions`, `acceptEdits` and `auto`, and Codex's Auto review and full access.
  Istaryo never sets one, leaves out the choices that leave a plan for one, and ends a session that switches to one by itself.
- Istaryo's own hooks step aside in both, so a request waits only once, here.

## Its requests and questions

They wait where Claude Code's prompts do ([ADR 0281](../adr/0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)): on its Live card, in its panel, and in **Needs you** as, for example, "Cursor (hosted) in `<project>`".
They count toward the floating button's and the tray's number, and the first answer from any of them counts.

- A request offers **Allow once** and **Reject** when the agent offers those choices.
- **Always allow** differs by agent.
  - In Cursor it reads **Always allow `<entry>` (adds it to Cursor's allowlist for every session)**, such as `Shell(npm)` or `Write(<path>)`.
    Cursor adds the entry to `~/.cursor/cli-config.json` itself, so your terminal sessions stop asking for it too; Istaryo never writes that file.
    For requests that omit the entry, such as an empty shell allowlist or an MCP request with only a display name, the dashboard explains why it is unavailable.
  - In Grok and OpenCode it is named as the agent words it, and it ends with the session.
  - In Claude Code and Codex it is named as the agent words it too, such as **Yes, allow all edits during this session** or **Yes, and don't ask again for commands that start with …**.
- A question shows its options like Claude Code's, single or multiple choice, without a typed answer, and with **Skip**, which leaves it unanswered.
  Hosted Claude Code and Codex ask theirs the same way; Codex adds **None of the above**, and a form that needs a typed answer is refused, and the agent is told why.
- A plan Grok finished is shown in the conversation and asks what to do: **Start building**, **Change it** or **Drop it**.
- A request waits as long as its turn: stopping the turn or the session answers it as cancelled.
  In Codex, **No** also ends the turn, as it does in Codex's terminal.

## The panel

It reads Istaryo's own record of the conversation: your messages, the replies streaming in, each tool call as one line that opens to its input and result, your answers to its requests and the end of each turn.
Thinking is left out and everything is redacted.
It reads what changed every second while the agent works.

A message you send while a turn runs waits below the conversation and goes when the turn ends; **Stop and send now** cancels the turn and sends it at once.
You can keep typing while a send is pending, and your edits stay in the message box when the send finishes.
**Stop session** ends the agent and everything it started.

## While it runs, and after

While it runs it is a **Live card**, such as Cursor (hosted): project, Board name and held Task when it named itself, and Working / Waiting for you / Idle from the stream.
Its Istaryo MCP process is not shown as a separate terminal card.
The session belongs to the dashboard server: closing or reloading the page leaves it running; stopping the server ends it.
After two hours with no turn it is closed ([ADR 0283](../adr/0283-hosted-cursor-sessions-show-on-live-and-history-close-when-idle-and-reopen.md)).

When it ends it appears on **History**.
**Open conversation** reads the panel from Istaryo's record, and **Reopen** starts a new process that continues the conversation.
It is learned into memory as `conversation/<first 8 of its id>`.

When a Grok or OpenCode session ends, Istaryo empties its folder and keeps only what reopening needs, for 30 days; after that the conversation can still be read, but not reopened.
A reopened session asks again for what you had always allowed in it.

### Continue a terminal conversation

**Continue in a hosted session**, on the History row of a Claude Code conversation you had in a terminal, opens it again as a hosted Claude Code session in the folder it ran in, so it knows what was said there, and sends the message you write ([ADR 0512](../adr/0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
- The terminal session must have ended, and Istaryo must have found its transcript.
- It is not offered for a session that ran in a worktree Istaryo keeps for its agents, which may be gone or in use.
- The panel starts from there: the earlier turns stay in History under the terminal session.
- Resuming the same conversation in a terminal while it runs here would split it.
- A Codex conversation cannot continue this way yet.

## On a paired device

A paired device sees the running session and its pending requests and questions under this device's name on **Live**, when the pair shares the session's workspace.
**Conversation** reads Istaryo's record on the host over the live link ([ADR 0251](../adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
The host's **Let `<device>` answer my agents** switch enables the peer's answer controls for that workspace.
With the switch off, the peer can still read the requests and choices.
The first accepted answer counts, whether it comes from the host or a paired device, and a remote answer names the device in the conversation ([ADR 0252](../adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)).

## How it works

[`hosted_api.py`](../../imprint/hosted_api.py) serves `/api/agents/hosted` for the [ACP client](../../imprint/hosted/__init__.py).
What differs between agents is in [`clients.py`](../../imprint/hosted/clients.py) (Cursor), [`inside.py`](../../imprint/hosted/inside.py) (Grok and OpenCode) and [`adapters.py`](../../imprint/hosted/adapters.py) (Claude Code and Codex).
The hosted process receives `IMPRINT_WORKSPACE` and `IMPRINT_HOSTED_SESSION`.
[`from_task.py`](../../imprint/hosted/from_task.py) starts the session from a Board Task.
The conversation panel checks the version of its redacted `data/hosted/<id>.jsonl` record every second during a turn.
**Stop and send now** uses `session/cancel`, and **Reopen** and **Continue in a hosted session** use `session/load` in a new process.
Claude Code and Codex ask their questions as `elicitation/create` forms, which Istaryo offers in `initialize`.
The server stores `session/request_permission` and each agent's own questions in the shared prompt store with a `hosted` marker and no expiry.
The next dashboard server start ends processes left by a crash, and puts their folders away.
