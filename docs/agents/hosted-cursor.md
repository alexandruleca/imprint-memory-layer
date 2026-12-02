---
title: Hosted Cursor sessions
---

[`hosted_api.py`](../../imprint/hosted_api.py) serves `/api/agents/hosted` for the [ACP client](../../imprint/hosted/__init__.py).
The hosted process receives `IMPRINT_WORKSPACE` and `IMPRINT_HOSTED_SESSION`.
[`from_task.py`](../../imprint/hosted/from_task.py) starts the session from a Board Task.
The conversation panel checks the version of its redacted `data/hosted/<id>.jsonl` record every second during a turn.
**Stop and send now** uses `session/cancel`, and **Reopen** uses `session/load` in a new process.
The server stores `session/request_permission` and `cursor/ask_question` in the shared prompt store with a `hosted` marker and no expiry.
The next dashboard server start ends processes left by a crash.
- **New Cursor session**, above the cards, starts a Cursor CLI session that Imprint runs and you talk to here ([ADR 0278](../adr/0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md), [ADR 0283](../adr/0283-hosted-cursor-sessions-show-on-live-and-history-close-when-idle-and-reopen.md)).
  Choose a project this device knows a folder for (mapped, or where an agent session last worked), optionally a model from Cursor's own list (else your Cursor default) and a mode (**Agent**, **Plan** or **Ask**), and type the first message.
  Imprint starts Cursor's `cursor-agent acp` in the project's folder, inside its WSL distribution on Windows (a project with its folder on Windows itself is listed but cannot be chosen), natively on macOS and Linux, and its panel opens at once.
  The form says it runs only here: a terminal cannot continue it.
  - Cursor ignores its own sandbox in this mode, so Imprint starts the whole session inside **Cursor's sandbox helper**, `cursorsandbox`, beside Cursor's binary ([ADR 0322](../adr/0322-a-hosted-cursor-session-runs-inside-cursors-own-sandbox-helper.md)).
    A confined session writes only in the project, `/tmp`, `~/.cursor` and Cursor's sign-in folder; in `~/.cursor`, `mcp.json`, `hooks.json`, `rules/`, `skills/`, `agents/`, `commands/` and `imprint-wsl` stay read-only.
    Reads and the network stay open, Windows programs do not start from WSL, and Imprint's tools do not run inside.
    Even a command you allow fails to write anywhere else.
    Each start checks the sandbox first. Where it cannot confine (no helper, no Landlock, a test write that got through), the session runs without it.
    A session from **Work on this in Cursor** also runs without it, because it needs Imprint's tools to claim its Task.
    The panel says which: "Confined: …" or "No sandbox (<reason>): commands outside your allowlist ask you".
    Imprint never passes `--force`.
    A command, an edit, a read outside the project, a web request or an MCP tool (Imprint's own included) outside your Cursor allowlist asks first.
  - Its requests and questions wait where Claude Code's prompts do ([ADR 0281](../adr/0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)): on its Live card, in its panel, and in **Needs you** as "Cursor (hosted) in `<project>`"; they count toward the floating button's and the tray's number, and the first answer from any of them counts.
    A request offers **Allow once** and **Reject** when Cursor offers those choices.
    It also offers **Always allow `<entry>` (adds it to Cursor's allowlist for every session)** when the dashboard can show exactly what Cursor will write, such as `Shell(npm)` or `Write(<path>)`.
    For requests that omit the entry, such as an empty shell allowlist or an MCP request with only a display name, the dashboard explains why Always allow is unavailable.
    Always allow lets Cursor add the entry to `~/.cursor/cli-config.json` itself, so your terminal Cursor sessions stop asking for it too; Imprint never writes that file.
    A question Cursor asks (single or multiple choice) shows its options like Claude Code's, without a typed answer, which Cursor cannot take here, and with **Skip**, which leaves it unanswered.
    A request waits as long as its turn: stopping the turn or the session answers it as cancelled.
  - Its panel reads Imprint's own record of the conversation, since Cursor writes no transcript here: your messages, its replies streaming in, each tool call as one line that opens to its input and result, your answers to its requests, the end of each turn, and no thinking; everything redacted.
    It reads what changed every second while Cursor works.
  - A message you send while a turn runs waits below the conversation and goes when the turn ends; **Stop and send now** cancels the turn and sends it at once.
    You can keep typing while a send is pending, and your edits stay in the message box when the send finishes.
    **Stop session** ends Cursor and everything it started (its worker and language server too).
  - While it runs it is a **Live card** as Cursor (hosted): project, Board name and held Task when it named itself, and Working / Waiting for you / Idle from the stream.
    Cursor's Imprint MCP process is not shown as a separate terminal card.
    The session belongs to the dashboard server: closing or reloading the page leaves it running; stopping the server ends it.
    After two hours with no turn it is closed.
    When it ends it appears on **History**; **Open conversation** reads the panel from Imprint's record, and **Reopen** starts a new process that loads Cursor's ACP session so you can continue here.
    It is learned into memory as `conversation/<first 8 of its id>`.
  - A paired device sees the running session and its pending requests and questions under this device’s name on **Live**, when the pair shares the session’s workspace.
    **Conversation** reads Imprint’s record on the host over the live link ([ADR 0251](../adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
    The host’s **Let `<device>` answer my agents** switch enables the peer’s answer controls for that workspace.
    With the switch off, the peer can still read the requests and choices.
    The first accepted answer counts, whether it comes from the host or a paired device, and a remote answer names the device in the conversation ([ADR 0252](../adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)).
  - At most `agents.hosted_max` (4 by default) run at once on this device; the form says when that many run.
    Only you start one, from here: no agent tool can.
  - **Work on this in Cursor**, on a Board card's menu and in a Task's drawer, starts one on that Task ([ADR 0297](../adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)): see [**Board**](board.md).
