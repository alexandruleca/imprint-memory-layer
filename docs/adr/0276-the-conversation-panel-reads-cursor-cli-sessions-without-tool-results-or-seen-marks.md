---
title: ADR 0276 — The conversation panel reads Cursor CLI sessions, without tool results or seen marks
description: A running Cursor CLI session on Live opens the same conversation panel as Claude Code and Codex, showing the person's words from Cursor's user_query, its replies in full, tool rows that say Cursor records no results, and the end of each turn; only prompts and lines read while the panel is open have a time, and no message to a Cursor session is marked seen.
---

- Status: Accepted
- Date: 2026-11-30
- Amends:
  - [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) — its clients (Claude Code and Codex) and its seen rule: Cursor CLI sessions have the panel too, and their messages are never marked seen
  - [ADR 0262](0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md) — its "Cursor's conversation panel stays empty": the panel reads the transcript Live found
- Related: [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md) (how a message reaches a session), Task T-nyctm, Feature T-ner81

## Context

The conversation panel ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)) read only Claude Code and Codex transcripts. Live finds a running Cursor CLI session's transcript ([ADR 0262](0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md)), but the panel said its transcript was not found. When Live was refined (Task T-942kz, 2026-11-28), the owner chose to add Cursor to the panel afterwards, in this Task. Its criteria:
- the person's prompts without Cursor's `<timestamp>` and other wrappers;
- the replies in full, and tool calls as folded rows that say Cursor records no results;
- turn ends with an error status shown;
- the person's messages with their states, marked seen only where the transcript can show it.

**Cursor's transcripts on this device (2026-11-30).** There are seven, from Cursor CLI 2026.11.22: five Dispatched runs that day and two test runs on 2026-11-28 and 29. A script printed only their keys, block types, tool names and input keys:
- `{"role": "user" | "assistant", "message": {"content": [...]}}`, with `text` and `tool_use` blocks. A `tool_use` has `name` and `input` and no `id`. The tools are `Shell`, `Read`, `Grep`, `Glob`, `CallDynamicTool` and `GetDynamicTools`.
- `{"type": "turn_ended", "status": "success"}`. No other status was seen.
- No tool results, no times, no thinking and no model.
- A user record's text is `<timestamp>…</timestamp>` followed by `<user_query>…</user_query>`.
- One run's background command ended after its turn. Cursor then wrote a user record holding only a `<timestamp>`, and a second one whose `<user_query>` it wrote itself, asking the agent to report the result.

A message reaches a Cursor session in its next Imprint tool reply ([ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)). That reply is a `CallDynamicTool` result, and Cursor never writes results. Its `postToolUse` hook for `Read` and `Grep` adds a reminder, not messages, and no transcript holds hook context.

## Decision

A Cursor CLI session on Live opens the same panel as Claude Code and Codex. `agents_live.transcript_for` names its reader `cursor`, and [`agent_conversation.py`](../../imprint/agent_conversation.py) reads its records:

1. **The person's words.** A user record's `<user_query>` text is the prompt. Any other text beside it is folded as context its client added. A record with only a `<timestamp>` shows nothing.
2. **Replies and tool calls.** Each text block is a reply, in full.
   - Each `tool_use` is a tool row labelled by Live's rules. A `CallDynamicTool` call shows as `mcp__<namespace>__<toolName>` with its arguments ([ADR 0262](0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md)).
   - The row carries `no_result`. It is never shown as running, and when opened it says Cursor records no tool results.
3. **Turn ends.** `turn_ended` is a `turn` entry: a line reading "Turn ended", or "Turn ended: `<status>`" in red for any status other than `success`.
4. **Times.** Times come from three places:
   - a prompt is timed by its `<timestamp>`, to the minute;
   - lines a poll reads as new while the panel is open are timed by the file's last write, no later than now, as Live times Cursor's records;
   - everything else has no time and shows none.

   The panel keeps entries in the order written. An entry without a time takes the time of the one before it, and no entry sorts before an earlier one. Each message goes after the last entry timed before it was sent.
5. **Messages.** The person's messages show with their states, as for the other clients. A message to a Cursor session is never marked seen: its transcript cannot show that the agent received it.

## Rejected alternatives

- **Timing every record of a first read by the file's last write, as Live does.** Every reply and tool row of a long conversation would show the same time, the last write, and every message sent during it would sort before all of them.
- **Marking seen when the message's text appears anywhere in the transcript, as for Claude Code and Codex.** In Cursor's transcript the text can appear only in the agent's own words, a reply or a command. The agent may write those words without having been told, and a short message's first line matches unrelated text.
- **Keeping tool rows as running until their result arrives.** In Cursor no result ever arrives, so every row would stay running.

## Consequences

- The person sees what a Cursor agent ran, never what came back.
- Times are partial.
  - A message sent during a turn sorts among the steps read while the panel is open.
  - Opened later, the same steps have no time of their own, so the message shows after that turn's steps and before the next prompt.
- A query Cursor writes itself, such as the report it asked for after a background command, shows as a prompt: the transcript does not tell it apart from the person's.
- A message to a Cursor session stops at its delivered state.

## Invalidation conditions

- If Cursor writes tool results, show them as results and drop `no_result`.
- If Cursor writes a time on each record, use it instead of the read time.
- If Cursor records what a tool reply or a hook told the agent, mark messages seen from it.
- If Cursor marks the queries it writes itself, fold them as context its client added.
- If Cursor changes its `<user_query>` or `<timestamp>` wrappers or `turn_ended`, update the reader.

## Validation

- [`tests/test_agent_conversation.py`](../../tests/test_agent_conversation.py):
  - a Cursor transcript built from the shapes above: the query without wrappers and redacted, timed by its `<timestamp>`; replies; tool rows with `no_result`, `CallDynamicTool` named by its server's tool; a timestamp-only record showing nothing; context beside a query; turn ends with `success` and `error`;
  - lines a poll reads as new timed by the file's last write, while an earlier part has no times;
  - the API reading a Cursor session's conversation, with a delivered message left unseen although its text appears in the agent's command.
- [`tests/test_agents_live.py`](../../tests/test_agents_live.py): `transcript_for` gives a matched Cursor session's transcript with the reader `cursor`.
- [`imprint/ui/tests/live.spec.ts`](../../imprint/ui/tests/live.spec.ts): a Cursor session's panel from its Live card, in the advanced dashboard at 1,280 px and the simple one at 390 px. It shows the prompt, the replies, a tool row that opens to "Cursor records no tool results." and is never running, both turn lines, a message told on its next Imprint reply and placed after the first turn, a line read while open, and no sideways scroll.
- Run in WSL (2026-11-30) on the repository's Python 3.12: `test_agent_conversation`, `test_agents_live`, `test_agent_messages`, `test_needs_you`, `test_permission_prompts`, `test_live_link` and `test_dispatch_shepherd` passed (160 tests). TypeScript and ESLint on the changed files were clean. `live.spec.ts` passed 13 of 13 on a webpack build.
- The reader ran over the seven real transcripts, printing only counts. Every prompt came out without wrappers and with a time, every tool row had `no_result`, ids were unique, and lines read from mid-file were all timed.
- Not checked: the panel on a real running Cursor session in the dashboard; Windows and macOS; a `turn_ended` status other than `success`.
