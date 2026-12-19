---
title: ADR 0512 — Istaryo hosts Claude Code and Codex, so every client can run remote-ready
description: A session started in a terminal is attached with what its client allows, while a remote-ready session that Istaryo hosts gets full control; Claude Code and Codex join Cursor, Grok and OpenCode as hosted clients by the route the Remote control 02 spike finds, `istaryo rc start <client>` starts one for every hosted client, and new `prompt` and `cancel` operations reach hosted sessions over the live link and `/_remote`.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (would amend it once accepted: the clients it hosts (Claude Code and Codex join), who starts a session (`istaryo rc start <client>` too, still no MCP tool), and who may prompt or cancel one (a paired device or a controller, over the live link and `/_remote`)), [ADR 0477](0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md) (hosted Grok and OpenCode), [ADR 0283](0283-hosted-cursor-sessions-show-on-live-and-history-close-when-idle-and-reopen.md) and [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md) (hosted sessions on Live and in the prompt store), [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md), [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md), [ADR 0275](0275-codex-delivers-conversation-notices-after-tool-calls.md), [ADR 0277](0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md) and [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (what terminal and Dispatched sessions allow), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (Dispatched sessions start none), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) and [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (the live link and its grant), [ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md), [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md), [ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md), [ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md), [hosted sessions](../agents/hosted-cursor.md), Feature T-cm4yh, Artifact A-h26zc

## Context

What a controller or paired device can do with a session depends on how the session runs.
A session started in a terminal is reached only through its client's hooks and its calls to Istaryo.
A-h26zc's matrix, read from the code and records on `dev` at 31ebc441:

| Started in a terminal | See the conversation | Prompt or message | Wake an idle agent | Answer permissions | Answer questions | Stop the turn |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | Yes | In its inbox, as a message from another session (ADR 0245) | Yes | Yes, through its `PermissionRequest` hook (ADR 0249) | Yes | No documented way |
| Codex | Yes | After its next tool call (ADR 0275) | No | Allow and Deny through Codex's hook, to be built (Task T-f4tyn) | No | No |
| Cursor CLI | Yes, without tool results | After its next tool call | No | Deny only, within 10 s (ADR 0277) | No | No |
| Grok, OpenCode | Yes | After their next Istaryo call | No | No | No, answered in the terminal | No |
| A Dispatched run, any client | Yes | In its inbox or after a tool call | Not applicable | Not applicable: it decides in its sandbox | Not applicable | Yes, Stop (ADR 0225) |

A session Istaryo hosts is different: Istaryo is its protocol client, sends real prompts, cancels turns and answers its permission requests and questions ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md), [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)).
Istaryo hosts Cursor, Grok and OpenCode today, over ACP, through a client-neutral layer (`imprint/hosted/`, with the clients in `clients.py` and `inside.py`; [ADR 0477](0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)).
ADR 0278 has only the person start a hosted session, from the dashboard: no MCP tool or CLI command starts one.

Paired devices answer a hosted session's requests over the live link ([ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)), but cannot prompt or cancel it.
The live link's operations are `watch`, `live`, `claim`, `trail`, `answer`, `message` and `stop` (`imprint/live_link.py`), and a device refuses an operation it does not know.

For Claude Code and Codex, A-h26zc names two routes, both to be verified:
- Claude Code through the ACP adapter built on the Claude Agent SDK (`claude-agent-acp`, formerly `@zed-industries/claude-code-acp`), which fits the existing ACP layer;
- Codex through `codex app-server`, a JSON-RPC protocol with `turn/start`, `turn/interrupt` and `item/*/requestApproval`, or through an ACP adapter for Codex if that is simpler.

Remote control 02 (Task T-wwn1c) is the spike that checks them.

The person decided on 2026-12-19 (decision 5) to have both modes: terminal sessions attached with what their client allows, and remote-ready sessions with full control, for all five clients.

## Decision

**Two modes.**
- A session started in a terminal is **attached**.
  A controller or paired device gets what its client allows, as in the matrix above, and the controls it cannot use show disabled with the reason, as Live already shows them.
- A **remote-ready** session is one Istaryo hosts.
  It gets full control: a prompt from elsewhere counts as the person's turn, wakes an idle agent and can stop a turn.

**Every client can run remote-ready.**
- Cursor, Grok and OpenCode are hosted already, so they are remote-ready today.
- Claude Code and Codex become hosted clients: two new entries in `imprint/hosted/clients.py`, their command lines checked by `runners.check` as the others' are.
- The route for each follows Remote control 02's finding: the ACP adapter or `codex app-server`.
  This record decides what is guaranteed, not the route.

**How Claude Code and Codex are hosted (Remote control 08, Task T-7w7p7).**
- Claude Code runs through `@agentclientprotocol/claude-agent-acp` and Codex through `@agentclientprotocol/codex-acp`, at pinned versions started with `npx`, on the person's own `claude` or `codex` (`CLAUDE_CODE_EXECUTABLE`, `CODEX_PATH`), checked by `runners.check`; both need Node.js 22 (`imprint/hosted/adapters.py`).
  Codex's adapter was chosen over `codex app-server` because it speaks ACP like every other hosted client, so the session code keeps one protocol.
  The cost: its presets have no `untrusted`, so in `workspace-write` Codex runs a command its sandbox allows without asking, where `codex app-server` could have every command ask.
- They run on the person's own sign-in, a subscription included: Istaryo adds no key.
- Confinement: Claude Code runs as in the person's terminal, without a sandbox, with their settings, hooks, MCP servers and permission rules, and the panel says so; Codex runs in its own `workspace-write` sandbox.
  [ADR 0477](0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)'s sandbox is not used: what confines them is that neither ever runs in a mode that acts without asking.
  Istaryo sets Claude Code's `default` (or `plan`) and Codex's `workspace-write`, asks Claude's adapter to leave `bypassPermissions` out of its modes, leaves out the plan-exit choices that switch to `bypassPermissions`, `auto` or `acceptEdits`, and ends a session whose client reports a switch to one of those or to Codex's `agent` or `agent-full-access`.
- Questions come as ACP `elicitation/create` forms, which Istaryo offers in `initialize`; without that offer Claude Code turns its question tool off.
  A form with choices waits in the prompt store like Cursor's questions ([ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)); one that needs a typed answer is refused with an error.
- Istaryo's own Claude Code and Codex hooks step aside in a hosted session (`IMPRINT_HOSTED_SESSION`), so a request waits once, in the prompt store, and the session's transcript is not learned twice.

**A terminal Claude Code conversation can continue as a hosted session.**
- History offers **Continue in a hosted session** on an ended terminal Claude Code session whose transcript Istaryo found, outside the worktrees agents keep.
  The person writes the next message; a new hosted session `session/load`s the conversation, named by its transcript's file, in the folder it ran in, and sends it.
- It is the person's action, through `POST /api/agents/hosted` as any start is.
  `istaryo rc take` from a terminal is left to a later Task.
- A Codex conversation does not continue this way: thread resume of a terminal conversation is unchecked.

**`istaryo rc start <client>` starts a remote-ready session.**
- It starts a new hosted session of that client in the current folder, with its remote-control switch on ([ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md)), as `claude remote-control` does for Claude Code.
- It works for every hosted client: for Cursor, Grok and OpenCode from Remote control 03 (Task T-cz49p), and for Claude Code and Codex from Remote control 08 (Task T-7w7p7).
- When no controller is paired yet, it shows the QR code to pair one ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
- Ctrl+C in that terminal stops the session.
- It is the person's command: it is refused inside a Dispatched session ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)), and still no MCP tool starts a hosted session.
- It counts against `agents.hosted_max` like any hosted session.

**`prompt` and `cancel` reach a hosted session from elsewhere.**
- `prompt` sends the person's turn.
  A prompt sent while a turn runs waits and goes as the next one, as a message typed in the panel does ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)).
- `cancel` stops the running turn, through the client's own call (ACP's `session/cancel`, or `turn/interrupt` for `codex app-server`).
- Both go on the live link, so the Android app and any paired laptop get them, under ADR 0252's grant as messages and stops are.
- Both go on `/_remote` for controllers, under their `write` and `stop` permissions ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md), [ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md)).
- The conversation names who sent each one.

## Rejected alternatives

- **Only hosted sessions** (decision 5). The person's terminal sessions would get nothing remotely. Both modes were chosen.
- **Claude Code's own Remote Control for Claude Code.** It covers one client, does not work with API keys, Bedrock, Vertex, Foundry or a gateway, and keeps the transcript on Anthropic's servers while connected. The Feature leaves it out of scope.

## Consequences

- All five clients get full control when started remote-ready; a terminal session keeps what its client allows.
- ADR 0278's "only the person starts one" now has two doors, the dashboard and `istaryo rc start`; both are the person's, and no agent tool is added.
- A paired device holding ADR 0252's grant can now also prompt and cancel a hosted session, not only answer and message it.
- A Claude Code conversation begun in a terminal can continue as a hosted session once the terminal session has ended; a Codex one cannot yet.
  Resuming it in the terminal while it runs hosted would split the conversation, which the dialog says.
- Hosted Claude Code and Codex run on the person's subscription sign-in as their terminals do.
- Hosted Claude Code has the person's whole terminal access, so a hosted session started from a phone can do what the person's terminal session can, asking first as its rules say.
  Grok and OpenCode keep [ADR 0477](0477-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md)'s sandbox.
- Their adapters come from npm at pinned versions, so a new version of either is taken in by a change to Istaryo.
- A-h26zc expects hosted Codex to answer questions only in part.

## Invalidation conditions

- If Remote control 02 finds that neither route gives prompt, cancel and permission answers for Claude Code or for Codex, the guarantee for that client reopens.
- If Claude Code or Codex gain a documented way to prompt and stop a terminal session from outside, attached sessions could get full control and hosting them becomes a choice rather than the only way.
- If an agent can start a hosted session through any tool Istaryo offers, [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) is breached and the tool is removed.

## Validation

Proposed.
The matrix and the live link's operations were read on `dev` at 31ebc441.
On 2026-12-19 Remote control 08 ran hosted Claude Code (2.1.352, adapter 0.118.1) and Codex (adapter 2.16.1) for real through Istaryo's hosted layer.
Each answered a prompt, asked before a write or a command and was allowed and denied, asked a question answered through the prompt store, had a turn cancelled, was learned and reopened with its conversation.
A Claude Code conversation begun with `claude -p` in a terminal continued as a hosted session and recalled a word from it.
`tests/test_hosted_adapters.py` covers starting, modes, forms, hooks and continuing against the fake ACP agent; macOS is unchecked.
Remote control 02 (Task T-wwn1c) checks both routes.
Remote control 03 (Task T-cz49p) builds `istaryo rc start` for Cursor, Grok and OpenCode, 08 (Task T-7w7p7) adds Claude Code and Codex, 09 (Task T-4e2et) builds `prompt` and `cancel`, and 04 (Task T-f4tyn) Codex's Allow and Deny in a terminal.
