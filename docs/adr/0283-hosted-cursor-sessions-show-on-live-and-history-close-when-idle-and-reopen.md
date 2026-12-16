---
title: ADR 0283 — Hosted Cursor sessions show on Live and History, close when idle, and reopen
description: A hosted Cursor session has a Live card from Imprint's stream record (not transcript matching), appears on History when it ends and opens in the panel from that record, is learned as conversation/<first 8 of its id>, closes after two hours with no turn, and reopens from History via session/load in a new process.
---

- Status: Amended
- Date: 2026-11-30
- Amends: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — Live, History, learning, the 2-hour idle close and reopening, which that record deferred
- Amended by: [ADR 0464](0464-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md) — its "Reopen": a Grok or OpenCode session can be reopened for 30 days, since only its conversation is kept
- Related: [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) (Live), [ADR 0117](0117-the-dashboard-shows-each-agent-session-and-its-calls.md) (History), [ADR 0034](0034-learn-from-client-stores-by-conversation-ownership.md) (learning), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the panel), Task T-6krqr, design T-pwc9q decisions 3, 10, 15 and 16, Feature T-ner81

## Context

[ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) gave the person a way to start a Cursor session from the Agents page over ACP, talk to it and stop it, with Imprint keeping its own redacted record because Cursor writes no transcript and runs no hooks in that mode. That slice left out what the person decided for after the conversation runs (T-pwc9q decisions 3, 10, 15 and 16; T-6krqr): a Live card whose state comes from the stream; History when it ends; learning into memory; close after two hours with no turn; reopen from History with `session/load`. Without those, a hosted session was invisible to Live's cards and History, never learned, and could only be continued while its process still ran.

## Decision

**Live card from the stream.** Every running hosted session is a Live card with client Cursor (hosted) (`cursor-hosted`), its project, Board name and held Task when its MCP bridge named itself on the Board, and a state from the stream: Working while a turn runs, Waiting for you after a turn ends (as Live's fifteen minutes), then Idle. The card is built from the hosted session object, not from transcript matching. The MCP process Cursor starts for Imprint (which carries `IMPRINT_HOSTED_SESSION`) is recorded with that run id and never shown as a Live card of its own, so Live does not mistake it for a terminal Cursor session.

**History from Imprint's record.** When a hosted session ends, a row in `agent_activity` (client `cursor-hosted`, id the hosted session id) lists it on History. Opening it reads the conversation panel from Imprint's record (`data/hosted/<id>.jsonl`), not from a client transcript. Brief-session filtering never hides these rows.

**Learning.** On end, the redacted record is indexed as `conversation/<first 8 characters of its id>` in the session's project and workspace, through the same replace-source path other conversations use. The source key matches what History shows once learned.

**Idle close.** A session with no turn for two hours is ended: its process group is stopped, outcome `idle`, and History gets it. The idle watcher runs while any hosted session does.

**Reopen.** History offers Reopen when the ended session's metadata still holds Cursor's ACP session id. Reopen starts a new `cursor-agent acp` process in the same project, calls `session/load` with that id (Imprint's record continues; Cursor replays its store), and the person talks again in the dashboard. A terminal cannot continue a hosted session, and the start form says so (as ADR 0278 already required).

## Rejected alternatives

- **Matching hosted MCP bridges to terminal Cursor transcripts for Live.** ACP writes no `agent-transcripts` file and runs no sessionStart hook, so matching would leave a ghost card or steal another session's transcript. Imprint's stream record is the source of truth for hosted sessions.
- **Reading Cursor's `~/.cursor/acp-sessions/<id>/store.db` for History and learning.** Undocumented format; rejected in ADR 0278. Imprint's record already holds what the panel and learner need; `session/load` only reopens Cursor's side in a new process.
- **Leaving idle sessions running until the person stops them.** Decision 3: a session with no turn for two hours is closed; reopen recovers it when wanted.

## Consequences

- Live shows hosted and terminal Cursor sessions side by side without confusing them.
- History and learning cover hosted conversations the same way they cover others, with the panel still richer (tool results included).
- A forgotten hosted process does not run forever; reopen needs Cursor's ACP session id to still be loadable on the device.
- Hosted requests and questions on Live and Needs you follow ADR 0281. Still deferred: Task start and simple UI (T-pnh71); paired devices (T-rehzr).

## Invalidation conditions

- If Cursor's ACP mode starts writing a transcript Live can match and learn from, then hosted sessions may use that path and this record's Live/learning special case can shrink.
- If `session/load` stops replaying prior turns, then reopen cannot continue the conversation and History's Reopen is withdrawn or replaced.
- If a hosted session can be continued with `cursor-agent --resume` in a terminal, then the start form's notice and this record's separation of hosted from terminal change.

## Validation

- `tests/test_hosted_sessions.py` LiveHistoryIdleTests (Linux, fake ACP agent): Live card with `cursor-hosted` and no bridge card; History row and learn source key after stop; idle close ends the process group; reopen sends `session/load` and continues. Prior Start/Turn/Stop tests still pass.
- Browser: existing `hosted.spec.ts` covers the start form and panel; History reopen is covered by the API test path above. Not run: macOS, real Cursor CLI idle/reopen in this slice.
