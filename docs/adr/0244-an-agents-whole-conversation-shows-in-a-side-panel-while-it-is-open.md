---
title: ADR 0244 — An agent's whole conversation shows in a side panel while it is open
description: Live opens a side panel on a running Claude Code or Codex session with its whole conversation, read from the client's transcript on this device only while the panel is open, redacted, without thinking, with the person's messages and how far each got.
---

- Status: Amended
- Date: 2026-11-28
- Amends: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) — its "Decision" that Live reads only transcript tails and keeps no message text: an open panel reads a session's whole conversation
- Amended by:
  - [ADR 0276](0276-the-conversation-panel-reads-cursor-cli-sessions-without-tool-results-or-seen-marks.md) — its clients (Claude Code and Codex) and its seen rule: Cursor CLI sessions have the panel too, and their messages are never marked seen
  - [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — where the panel reads: a hosted session's conversation comes from the record Imprint keeps of it
  - [ADR 0467](0467-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md) — its clients: both have the panel, which starts over when a session goes on with another conversation
- Related: [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md) (the messages the panel shows), [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (what Live says an agent asks)

## Context

The owner asked (2026-11-28): "the agent ui should be better for messaging and i should see the entire trail conversation if possible so i can see iuf i need to answerr something or anything not just send a message into the void".

Live ([ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)) reads only the tail of each transcript, shows the current activity and the last three tool calls, and keeps no message text. A message the person sent from the dashboard went onto the agent's Task as a comment, and nothing on the page showed what the agent did with it or what it had said.

Learning already renders whole conversations ([`conversation_source.py`](../../imprint/conversation_source.py)). It needs complete records, so a line still being written makes it fail, and it reads a whole file at once.

## Decision

Each running Claude Code or Codex session on Live opens a side panel with its conversation, from its client's own transcript on this device. In a grill round on 2026-11-28 the owner accepted each part:

- **What shows.**
  - The person's prompts and the agent's replies in full.
  - Each tool call as one line (its label and detail) that opens to its input and result.
  - What the client added to the conversation (other sessions' messages, injected context), folded and named as such.
  - Thinking is left out.
  - Everything is redacted, and a tool's input or result is cut at 2,000 characters.
- **When it is read.** Only while the panel is open, through `GET /api/agents/{id}/conversation` ([`agent_conversation.py`](../../imprint/agent_conversation.py)):
  - the end of the transcript first (2 MB);
  - earlier parts when the person asks ("Load earlier");
  - every 2.5 seconds, only the complete lines written since the last read. A line still being written waits.
- **The person's messages** show in the trail where they were sent, with their state ([ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)). A delivered message is marked seen once its text appears in the transcript, in a tool result, a hook's context or the inbox. A box at the bottom sends a new one.
- **Where.** This device only. Nothing read is stored, synced or sent to a model.

## Rejected alternatives

- **Reusing learning's renderer (`conversation_source.prepare`).** It reads the whole file and fails on a half-written line, which a running session always risks.
- **A page per conversation instead of a panel.** The owner chose a side panel in the grill, so Live stays in view behind it.
- **Showing thinking.** Rejected in the grill: it is the client's working, often encrypted, and long.

## Consequences

- The dashboard reads message text from transcripts while a panel is open, which ADR 0233 avoided. It keeps none of it beyond the panel's own memory.
- A transcript format change in either client can hide entries until the reader learns it. The panel then shows less, and fails nothing.
- Cursor CLI sessions are not on Live yet, so they have no panel (Backlog T-942kz).

## Invalidation conditions

- If Claude Code or Codex offer a supported way to read a running session's conversation, the panel should use it instead of the transcript files.
- If people need a session's trail after it ends, History needs the panel too, and its reading rules belong in this record.

## Validation

- `tests/test_agent_conversation.py`:
  - Claude Code and Codex entries, thinking left out, and redaction;
  - only complete new lines, and a half-written line waits;
  - the end first and earlier parts after it, each line once;
  - seen detection;
  - the API reading a running session's conversation and marking its message seen.
- `imprint/ui/tests/live.spec.ts`: the panel from a Live card, a folded tool row opening to its result, a message's states, lines written since the panel opened, and sending; in the advanced dashboard at 1,280 px and in the simple one at 390 px, with no sideways scroll.
- Windows 11 (the installed runtime's Python 3.13, from a native copy): 45 tests OK across the conversation, message and Live suites. Browser: 49 passed on a fresh build.
- Not checked: the panel on a real running session; this device's dashboard runs the installed release.
