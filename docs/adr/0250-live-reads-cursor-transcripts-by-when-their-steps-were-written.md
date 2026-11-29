---
title: ADR 0250 — Live reads Cursor CLI sessions from their transcripts, timed by when each step was written
description: Cursor CLI writes a step only once its tools have run and records no time, tool result, model or usage, so Live matches a Cursor session to its folder's conversation by the hook's sessionStart record or the first prompt, times its records by the file's last write, shows Thinking while a turn runs and Waiting for you after turn_ended, and shows no model or tokens.
---

- Status: Proposed
- Date: 2026-11-29
- Amends: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) — its transcripts of Claude Code and Codex: Live reads Cursor's too
- Related: [ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md) (Cursor's MCP servers get no conversation id), [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) (Cursor's hook payloads), [ADR 0052](0052-learn-cursor-conversations-from-their-folder-names.md) (Cursor's transcript folders), [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (needs your answer), Task T-942kz

## Context

Live ([ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)) gave a running Cursor CLI session an empty card: client, folder, project, Board name and Task, but "Using Imprint" for a minute after an Imprint call and Idle otherwise. It found no transcript:
- the hook recorded a `/.cursor/` transcript with no client, so matching by client and folder never succeeded;
- Cursor's `transcript_path` is null at sessionStart, and the first stop can come long after the session starts;
- Live looked only in Claude Code's and Codex's folders, and read only their records.

Cursor passes its Imprint server no conversation id ([ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md)): a session can be matched to its transcript only by folder and time.

**What a real run showed (2026-11-29).** Cursor CLI 2026.11.22-e9042b2, interactive under a pseudo-terminal in WSL, with its transcript polled every 0.5 s. The prompt asked for `sleep 20; echo finished`, a file read and a search:

| Seconds | Record written |
|---|---|
| 12.0 | the user record, with `<timestamp>Sunday, Nov 29, 2026, 8:47 AM (UTC+2)</timestamp>` |
| 33.5 | the step with text and `Shell` (`command`, `description`, `block_until_ms` 25000) |
| 35.5 | one step with `Read` (`path`) and `Grep` (`path`, `pattern`) |
| 36.5 | the text `DONE`, then `{"type":"turn_ended","status":"success"}` |

The `Shell` step was written 21.5 s after the prompt, after the 20 s command had run. Cursor writes a step, its text and its tool calls, only once the step's tools have run. It never writes tool results, times, the model or usage. Every Cursor transcript on this device (two) has this shape.

## Decision

Live reads Cursor sessions from their transcripts ([`hook_entry.py`](../../imprint/hook_entry.py), [`agents_live.py`](../../imprint/agents_live.py), [`live_transcripts.py`](../../imprint/live_transcripts.py)).

1. **The hook records the conversation at sessionStart.** A payload with `cursor_version` is recorded with client `cursor` and its first workspace root as cwd, with no path yet. The first stop names the path; the record keeps its first time, the session's start. An empty path never replaces a known one.
2. **One Cursor session, one conversation.** A Cursor session takes the nearest of its folder's conversations that began no earlier than 5 minutes before it, one to one with the other sessions there:
   - by the hook's record: its path, or, while none is named, `~/.cursor/projects/<folder>/agent-transcripts/<id>/<id>.jsonl` once the first turn has written it;
   - else by a transcript in that folder, whose first prompt's `<timestamp>` says when it began.

   A Cursor session waits for the person's first prompt, so the match has no upper bound in time, unlike Codex's 5 minutes. A WSL folder is looked up in the distribution's home, as for Claude Code.
3. **Cursor's records are timed by when they were written.** Each record read is timed by the file's last write, which is no later than the read. A user record's `<timestamp>` gives the turn's start where it parses (to the minute). A Cursor card's times stay between its session's start and now, so a resumed conversation shows no earlier time.
4. **What a card shows.** A user record starts a turn and `turn_ended` ends it. A step's tool calls are finished when read: the card shows **Thinking** while a turn runs, with the step's calls among its last actions, labelled by the existing rules (`Shell` as Running, Testing or Building; `Read` and `Grep` as Reading code; `StrReplace`, `Delete` and `EditNotebook` as Editing). After `turn_ended` it shows **Waiting for you** for 15 minutes, then Idle, and `/api/agents/waiting` counts it. A turn that ends on a question needs your answer ([ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)).
5. **No model and no tokens.** Cursor cards show neither, History keeps no totals for a finished Cursor session, and today's per-client totals leave Cursor out. The hook payloads' `model` and stop's token counts are not taken.
6. **History** links a finished Cursor session's learned conversation (`conversation/<first 8 characters of its id>`) and does not look for its transcript again.

Cursor's conversation panel ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)) stays empty: Task T-nyctm.

## Rejected alternatives

- **A tool call in flight until the next record.** The run showed a step is written after its tools ran. A card would show the finished command as running while the model thinks, and Thinking while the command actually runs.
- **Matching within 5 minutes of the session's start, as for Codex.** Cursor's transcript begins at the first prompt, which can come any time after the session starts.
- **Timing records by when Live read them.** The dashboard may open long after a turn ended. The file's last write is never later and is right for its newest record.
- **Model and tokens from the hook payloads.** That would mean a new store for each conversation's stop counts. Showing none is honest, and the criteria allow it.

## Consequences

- A Cursor command waiting for approval, or a long one, shows as Thinking: its step is not written yet. The "may be waiting for your permission" rule never fires for Cursor.
- Times are as good as the file's last write. A first read of a long transcript times every earlier record by that write.
- A second Cursor client in the same folder without Imprint's MCP server could have its conversation taken by an idle Imprint session there.
- A conversation resumed with `--resume` began before the session, so the folder fallback skips it. The hook's record matches it only when its first record falls within the 5 minutes before the session.

## Invalidation conditions

- Cursor writes times, tool results, the model or usage in its transcripts: read them instead.
- Cursor writes a tool call before the tool runs: show it in flight until the next record.
- Cursor passes its MCP servers a conversation id: match by it.
- Cursor moves its transcripts out of `~/.cursor/projects/<folder>/agent-transcripts/`, or changes the `<timestamp>` format.

## Validation

- Real run: above. The live checks were done on WSL with the worktree's code, not against the Windows runtime. Native Linux, macOS and Windows were not run.
- Tests in [`test_agents_live.py`](../../tests/test_agents_live.py):
  - the parser: prompt time, a turn's start, steps finished when read, `turn_ended`, no timestamps, a half-written line;
  - the hook's record at sessionStart with a null path and at stop;
  - one-to-one matching of two sessions in one folder through the hook, and the folder fallback, with a WSL folder;
  - the waiting count, a resumed conversation's times, and History.
