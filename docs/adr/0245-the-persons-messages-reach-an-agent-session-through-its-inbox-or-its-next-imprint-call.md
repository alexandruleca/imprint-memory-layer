---
title: ADR 0245 — The person's messages reach an agent session through its inbox or its next Imprint call
description: The person messages any running agent session on this device from Live; the message is kept with the session, written into Claude Code's inbox where there is one and confirmed by the transcript, and otherwise told once on the session's next Imprint call; a session holding a Task gets a copy on it, already told.
---

- Status: Accepted
- Date: 2026-11-28
- Amends:
  - [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) — its "Delivery": the person messages any running session, with or without a Task, and a message to a session holding a Task is copied there as a comment
  - [ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md) — its notice registry gains a `msg:` source, and Claude Code's cross-session inbox, which it rejected for comments, carries the person's messages first
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (Dispatched sessions' flags, unchanged), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the trail that shows the messages)

## Context

On Live, Message wrote a comment on the agent's Task. An agent without a Task could not be messaged at all, and nothing showed whether a message arrived. The owner called it "sending a message into the void" (2026-11-28).

Comments reach the Task's holder through the notice registry ([ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md)): on its next Imprint tool reply, and in Claude Code after its next tool call or on its next prompt. A session idle at its prompt hears nothing until someone types there.

Claude Code binds a cross-session inbox for every session: a Unix socket, a named pipe on native Windows. It passes the address and a token to its children in `CLAUDE_CODE_MESSAGING_SOCKET` and `CLAUDE_CODE_MESSAGING_TOKEN`. Its documentation describes the auth line (`{"type":"auth","token":…}`, required only on native Windows). The message line was read from Claude Code 2.1.332: `msgV` 1, a user message, priority `next`. On this device, a message written there:
- reached a session mid-turn (recorded as `absorbed_mid_turn`);
- was recorded in the transcript as a queue operation and a `queued_command` attachment with origin `peer`;
- was shown to the agent as "Another Claude session sent a message… not typed by your user".

## Decision

Decided with the owner in two grill rounds and a follow-up (2026-11-28):

- **Any running session on this device** can be messaged from Live, with or without a Task. The message is redacted and kept with the session in `agent_activity.sqlite3` (`agent_messages`), never synced ([`agent_messages.py`](../../imprint/agent_messages.py)).
- **Claude Code's inbox first.** The session's own Imprint server writes each new message into the session's inbox ([`claude_inbox.py`](../../imprint/claude_inbox.py)), prefixed "From the user, via Imprint's dashboard:", within two seconds of a poke.
  - **Where it is sent from.** Natively it goes over the socket or the named pipe. A Windows server serving a WSL session relays it through the distribution's `python3`, with the token on standard input. Imprint's WSL launcher passes both variables through `WSLENV`.
  - **The token** stays in the server's environment: it is never stored, logged or passed as an argument.
  - **Delivered.** A message counts as delivered by `inbox` once the session's transcript shows Claude Code queued it.
  - **Held or failed.** One the transcript has not shown after 30 seconds is `held`: Claude Code may hold it for approval or refuse it, and the two cannot be told apart. One that could not be written is `failed`. Both go to the notice path.
  - **Settings are never changed.** Imprint does not edit Claude Code's settings or pass flags to force delivery.
- **The notice path for everything else.** A `msg:` provider and settler in the notice registry tell a message once:
  - on the next Imprint tool reply, in every client;
  - in Claude Code, also after its next tool call or on its next prompt.
  It leaves alone a message that has been out in the inbox for less than 30 seconds.
- **A copy on the Task.** When the session holds a Task, the message lands on it as the person's comment to its holder, already marked told to that session, so the Task's history and paired devices see it and the agent hears it once.
- **The states the trail shows:** waiting, in the inbox, delivered (with how and when), held, failed, and seen ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)).
- **Dispatched sessions.** They run with the Dispatcher's flags unchanged ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)): Claude Code's default already accepts inbox messages in an auto-mode `-p` run. Dispatched Codex runs hear messages on their next Imprint call.

## Rejected alternatives

- **Comments on a Task only (as before).** An agent without a Task could not be reached, and an idle one heard nothing.
- **Reading Claude Code's receipts to learn held or refused.** Their format is internal and undocumented, and the sender would need a listening socket of its own. The transcript shows acceptance, which is enough to settle a message or fall back.
- **The inbox only while a session is idle.** It was planned this way. On this device Claude Code took a message mid-turn within milliseconds, so the inbox is used whenever the session has one.
- **`--settings '{"crossSessionInbound":"accept"}'` on Dispatched runs.** The Dispatcher session asked for this to be weighed. A run without it accepted a peer's message on this device, so the flag would only override a person's own hold or refuse.
- **Claude Code channels.** A session must be started with a development flag that shows a warning every time.

## Consequences

- An idle Claude Code session that offers its inbox, and whose transcript Imprint finds to confirm by, wakes on the person's message. Every other client, and a Claude Code session without an inbox, a transcript to confirm by or a message it took in, hears it on its next Imprint call, tool call or prompt: when idle, only once someone types there.
- Claude Code frames the message as another session's, so the agent treats it as a teammate's instruction or information. It does not treat it as the person's approval of a permission prompt, which the person gives in the terminal ([ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)).
- If a held message is approved in the session after the notice path told it, the agent hears it twice.
- The inbox is Claude Code's internal format. If a release changes it, sends fail or are never queued, and messages fall back to the notice path within 30 seconds.
- Without a transcript recorded by the session's hooks, nothing is sent to the inbox: there would be nothing to confirm it by.
- By Claude Code's default, any local Claude session can message an unattended auto-mode Dispatched run. Imprint does not widen this. A person who wants it closed sets `crossSessionInbound` to `hold` or `refuse`, and Imprint's messages then arrive by the notice path.
- In `-p` mode, Claude Code's stream-json init event names the run's inbox (`messaging_socket_path`).

## Invalidation conditions

- If Claude Code publishes a supported way for a local process to message a session, or its receipts, then `claude_inbox` should move to it.
- If Claude Code starts presenting own-child messages as the user's, the prefix and the consequences about approval need revisiting.
- If people need to message sessions on paired devices, messages need to sync, and the token question reopens.

## Validation

- `tests/test_agent_messages.py`:
  - storing and redaction, an ended session refused, delivery on a reply, on Codex and by the hook after a tool call, and the Task copy told once;
  - InboxTests: sent and confirmed from the transcript, held after 30 seconds and then told on a reply, a failed send, no transcript, no inbox.
- `tests/test_claude_inbox.py`: the auth line and the message line, a real Unix socket, the named pipe, the WSL relay with the token on standard input only, and no inbox.
- `cmd/wsl_test.go`: the launcher exports both variables through `WSLENV`.
- On this device (Claude Code 2.1.332):
  - a message through `claude_inbox` reached this session natively;
  - end to end, a Windows server relayed a message through the WSL distribution into a running Claude Code session, and settled it from that session's real transcript;
  - two `claude -p --permission-mode auto` runs, with and without `crossSessionInbound: accept`, each took a peer's message mid-run.
- Windows 11 (Python 3.13): 93 tests OK across the inbox, message, conversation, notice, Board tool and Live suites.
- Not checked: native macOS and native Windows Claude Code sessions, and a held message in a session that holds.
