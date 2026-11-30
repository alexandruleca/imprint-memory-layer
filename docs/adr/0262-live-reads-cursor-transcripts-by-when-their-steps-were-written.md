---
title: ADR 0262 — Live reads Cursor CLI sessions from their transcripts, timed by when each step was written
description: Cursor CLI writes a step only once its tools have run and records no time, tool result, model or usage, so Live matches a Cursor session to its folder's conversation by the hook's sessionStart record, and by a transcript's first prompt only where the hook recorded none, times its records by the file's last write, shows Thinking while a turn runs and Waiting for you after turn_ended, and shows no model or tokens.
---

- Status: Amended
- Date: 2026-11-29
- Amends: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) — its transcripts of Claude Code and Codex: Live reads Cursor's too
- Amended by: [ADR 0276](0276-the-conversation-panel-reads-cursor-cli-sessions-without-tool-results-or-seen-marks.md) — its "Cursor's conversation panel stays empty": the panel reads the transcript Live found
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

**Two more real runs (2026-11-29), with this record's code serving Imprint.** Each was an interactive Cursor CLI 2026.11.22 session in WSL, in a throwaway project whose `.cursor/mcp.json` started Imprint from the branch with a throwaway data folder. They showed:
- **A probe process first.** Cursor started the Imprint server once for 0.2 s, before the workspace was trusted, and then again for the session. The probe made no call. With the first version of the matching, the probe was nearer the first prompt and took the transcript, so the running session showed none.
- **MCP calls under other names.** Cursor writes a call to an MCP server's tool as `CallDynamicTool` with `namespace` (`imprint`), `toolName` and `arguments`, and its tool discovery as `GetDynamicTools`.
- **No project hooks.** The project's `.cursor/hooks.json` (sessionStart and stop) did not run.

## Decision

Live reads Cursor sessions from their transcripts ([`hook_entry.py`](../../imprint/hook_entry.py), [`agents_live.py`](../../imprint/agents_live.py), [`live_transcripts.py`](../../imprint/live_transcripts.py)).

1. **The hook records the conversation at sessionStart.** A payload with `cursor_version` is recorded with client `cursor` and its first workspace root as cwd, with no path yet. The first stop names the path; the record keeps its first time, the session's start. An empty path never replaces a known one.
2. **One Cursor session, one conversation, by the hook's record first.** Matching runs in two steps:
   - **The hook's records.** Each Cursor session pairs with the hook's record of its folder's conversation whose sessionStart is nearest its start (no earlier than 5 minutes before it), one to one with the other sessions there. A conversation with no transcript yet is paired too. A paired record stays with its session when another MCP handshake arrives on its own. New hook evidence can still replace an earlier guess. Ended sessions can keep their records across midnight while those records are in the matching window. Once the transcript exists, Live reads the record's path, or `~/.cursor/projects/<folder>/agent-transcripts/<id>/<id>.jsonl` if the hook has yet to name the path.
   - **The folder, only without a record.** A session paired with no record takes the transcript in its folder whose first prompt's `<timestamp>` is nearest its start (no earlier than 5 minutes before it). It never takes a transcript of a conversation the hook recorded or another session holds. A first prompt still being written is read again once whole.

   A Cursor session waits for the person's first prompt, so neither step has an upper bound in time, unlike Codex's 5 minutes. A WSL folder is looked up in the distribution's home, as for Claude Code.

   A process that ended within 10 seconds of its start without a call is Cursor listing Imprint's tools, and takes no transcript. Live leaves out every Cursor session that has ended: it has no tokens to count for today, and it must not hold the running session's transcript.
3. **Cursor's records are timed by when they were written.** Each record read is timed by the file's last write, which is no later than the read. A user record's `<timestamp>` gives the turn's start where it parses (to the minute). A Cursor card's times stay between its session's start and now, so a resumed conversation shows no earlier time.
4. **What a card shows.** A user record starts a turn and `turn_ended` ends it. A step's tool calls are finished when read: the card shows **Thinking** while a turn runs, with the step's calls among its last actions, labelled by the existing rules (`Shell` as Running, Testing or Building; `Read` and `Grep` as Reading code; `StrReplace`, `Delete` and `EditNotebook` as Editing; `CallDynamicTool` as the server's tool, `mcp__<namespace>__<toolName>`, so Imprint's read as Searching Imprint, Updating the Board and so on; `GetDynamicTools` as Loading tools). After `turn_ended` it shows **Waiting for you** for 15 minutes, then Idle, and `/api/agents/waiting` counts it. A turn that ends on a question needs your answer ([ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)).
5. **No model and no tokens.** Cursor cards show neither, History keeps no totals for a finished Cursor session, and today's per-client totals leave Cursor out. The hook payloads' `model` and stop's token counts are not taken.
6. **History** links a finished Cursor session's learned conversation (`conversation/<first 8 characters of its id>`) and does not look for its transcript again.

Cursor's conversation panel ([ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)) stays empty: Task T-nyctm.

## Rejected alternatives

- **A tool call in flight until the next record.** The run showed a step is written after its tools ran. A card would show the finished command as running while the model thinks, and Thinking while the command actually runs.
- **One nearest match over the hook's records and the first prompts together.** The first implementation (26fc3bb) did this. A review on 2026-11-29 reproduced a permanent swap: session A started at 1000 (its record at 1005), B at 1120 (its record at 1119, no path yet), and A's first prompt was at 1120. B took A's transcript by its first prompt, 0 s from its start against A's record 5 s from A's. Once B's path arrived, A took B's. The prompt's `<timestamp>` is only to the minute and comes whenever the person writes, while the record is written as the session starts. So a record is the better evidence, even before its transcript exists.
- **Matching within 5 minutes of the session's start, as for Codex.** Cursor's transcript begins at the first prompt, which can come any time after the session starts.
- **Timing records by when Live read them.** The dashboard may open long after a turn ended. The file's last write is never later and is right for its newest record.
- **Model and tokens from the hook payloads.** That would mean a new store for each conversation's stop counts. Showing none is honest, and the criteria allow it.

## Consequences

- A Cursor command waiting for approval, or a long one, shows as Thinking: its step is not written yet. The "may be waiting for your permission" rule never fires for Cursor.
- Times are as good as the file's last write. A first read of a long transcript times every earlier record by that write.
- Where Imprint's hooks are installed in `~/.cursor/hooks.json` ([ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md)), the hook records every Cursor conversation, Imprint's MCP server or not, so the folder fallback leaves them all alone. It matters only where the hook did not run. There, two sessions of one folder whose first prompts come in the opposite order to their starts can still swap, and a Cursor run without Imprint's server there can have its conversation taken by an idle Imprint session.
- Hook ownership is inferred from folder and time and remembered in the dashboard process. If the dashboard first reads several ambiguous sessions together, the nearest eligible match wins.
- A conversation resumed with `--resume` began before the session, so the folder fallback skips it. The hook's record matches it only when its first record falls within the 5 minutes before the session.

## Invalidation conditions

- Cursor writes times, tool results, the model or usage in its transcripts: read them instead.
- Cursor writes a tool call before the tool runs: show it in flight until the next record.
- Cursor passes its MCP servers a conversation id: match by it.
- Cursor renames `CallDynamicTool` or its fields, or its probe process makes calls or lives longer than 10 seconds: update the labels or the probe rule.
- Cursor moves its transcripts out of `~/.cursor/projects/<folder>/agent-transcripts/`, or changes the `<timestamp>` format.

## Validation

- Real runs: above. The second showed, from `agents_live.live()` while the session ran: one card with client `cursor`, its folder, project `shop`, its Board name and the Task it claimed (role working), `transcript` true and Thinking during the turn; then Waiting for you after `turn_ended`, `model` and `tokens` null, its actions as Updating the Board and Loading tools, and `waiting()` counting it. The session found its own new transcript beside the folder's older one. These ran in WSL against the branch's own server, as native Linux; the hook's record was not exercised, since the project hooks did not run.
- A third run served the same kind of WSL session from Windows: the Windows runtime's Python and packages ran this branch's code, from a copy in Windows' temp folder with a throwaway data folder. Its `live()` on Windows showed one card with the session's `\\wsl.localhost\…` folder, its Board name and claimed Task, `transcript` true (the transcript found through the distribution's share), Waiting for you after `turn_ended`, no model or tokens, and `waiting()` counting it. The probe process 5 s earlier was left out. Its project was empty because the throwaway folder was under `~/.cache`, which the shared project naming does not name; a WSL project folder such as `~/code/imprint-memory-layer` is named there.
- Not run: the installed Windows runtime with Imprint connected to Cursor inside WSL (`imprint connect cursor`), so the hook's sessionStart record from a real run; macOS; Cursor on native Windows.
- Tests in [`test_agents_live.py`](../../tests/test_agents_live.py):
  - the parser: prompt time, a turn's start, steps finished when read, `turn_ended`, no timestamps, a half-written line;
  - the hook's record at sessionStart with a null path and at stop;
  - one-to-one matching of two sessions in one folder through the hook, and the folder fallback, with a WSL folder;
  - the review's swap: an earlier session that first prompts as a later one starts keeps its transcript, and the later one gets its own once written;
  - the folder fallback leaving a conversation the hook recorded alone, and a first prompt read again once written whole. These three tests fail on the first implementation and pass now;
  - the probe process taking no transcript, and `CallDynamicTool`/`GetDynamicTools` labels;
  - the waiting count, a resumed conversation's times, and History.
- Two findings of the last review (2026-11-29), fixed under Task T-4mwga (2026-11-30). Each regression below fails on dev's code before the fix (c2dd0b9, the matching as merged in 7a035a5) and passes with it:
  - **A new session took an ended session's record.** A started 150 s ago, its record at 149 s, and ended 20 s ago; B's server started 5 s ago in the same folder. Live, polled between B's MCP handshake and its hook, gave B A's transcript, and kept it after B's own sessionStart and stop named B's. Now the records are paired over every Cursor session seen today, ended ones included, so A's record stays A's, and the pairs are made again on every read. The regression polls Live while A runs, after it ends and B connects (no transcript), after B's sessionStart (none yet) and after B's stop (B's own). Two more show that a card matched before its own record arrived, through another Cursor run's record or by a first prompt, takes the transcript its record names once it does.
  - **History saved a later session's transcript on an earlier one.** A ran from 300 s to 200 s ago without a record; B started 100 s ago with its own record and transcript. Opening History before Live saved B's transcript on A. Now a finished session matches only a record, rollout or first prompt from no later than a minute after its end (a prompt's time is to the minute), for every client, and History first finds the running sessions' transcripts as Live does, so a running session's is never saved on a finished one. The regressions open History before Live: the review's case; a running session without any record whose first prompt falls within the finished one's lifespan; and a Codex rollout begun after a finished Codex session ended.
  - Not seen in a real run: since an ended session keeps its own record, a Cursor process started within 5 minutes of its conversation's sessionStart for the same conversation (a server restart, or `--resume` of a conversation whose session ended) shows no transcript; the record cannot tell it from a new conversation whose record has not arrived. Cursor's tool-listing probe is left out by the 10-second rule, as before.
- Follow-up regressions for T-4mwga's second review:
  - Live pairs A with its hook 30 seconds after A's start. B's handshake arrives 5 seconds after the hook. A keeps its transcript on the next poll, and B waits for evidence of its own conversation.
  - A ends 20 seconds before midnight and B connects 5 seconds after it. On the first Live poll, A still owns its record and B has no transcript.
  - History opens before Live with a running Codex session's rollout 8 seconds before a finished session's start in the same folder. The running session keeps the rollout even though the finished session started closer to it. History saves no path or totals on the finished session.
