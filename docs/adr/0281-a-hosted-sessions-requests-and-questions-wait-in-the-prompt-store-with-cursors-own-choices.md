---
title: ADR 0281 — A hosted session's requests and questions wait in the prompt store, with Cursor's own choices
description: A hosted Cursor session's permission requests and cursor/ask_question questions are records in ADR 0249's prompt store, held by the dashboard server, so Live, the panel, Needs you and the orb's count show them and the first answer from any counts; requests offer Allow once, Always allow labelled with the allowlist entry Cursor then writes, and Reject; questions their options or Skip.
---

- Status: Amended
- Date: 2026-11-30
- Amends:
  - [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — where a hosted session's permission requests wait and which answers they offer (no longer the panel alone, Allow once and Reject), and `cursor/ask_question`, which is answered instead of refused
  - [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md) — the prompt store also holds records the dashboard server writes and takes the answers of, without an expiry, and a later answer is told the first won after the record is gone
- Amended by: [ADR 0464](0464-hosted-grok-and-opencode-run-in-istaryos-sandbox-and-keep-only-the-conversation.md) — its "Always allow": one that ends with the session (Grok, OpenCode) is offered in the client's words, without an allowlist entry
- Related: [ADR 0277](0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md) (terminal Cursor CLI calls in the same store, Deny only), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (the orb's and tray's count), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (paired devices answering, T-rehzr), Task T-4gtfy, design T-pwc9q (decisions 4, 14 and 17), Feature T-ner81

## Context

[ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) hosts Cursor CLI sessions over ACP and, in its first slice, kept their `session/request_permission` requests in the session's memory, answered in its panel only, with Allow once and Reject; it refused `cursor/ask_question`. The person decided in T-pwc9q (2026-11-30) that a hosted session's requests and questions reach them wherever Claude Code's prompts do (decision 4), that Allow always is offered and labelled with its consequence (decision 14), and that Cursor's questions are supported whole, multiple choice included (decision 17).

What Cursor CLI 2026.11.22 does, from its bundle (`~/.local/share/cursor-agent/versions/2026.11.22-e9042b2/`, chunk `178.index.js`) and the real runs:

- **Permission requests** carry the call's `title`, `kind` and a reason (`"Not in allowlist: <entries>"` for a shell command) and the options `allow-once`, `allow-always` and `reject-once`. On `allow-always`, Cursor's `persistAllowlistEntry` writes `Shell(<cmd>)` for each command not allowed, `Write(<path>)` for a write, edit or delete, `Read(<path>)`, `Mcp(<server>:<tool>)`, and for web requests `WebFetch(<domain>)` or `WebSearch(<term>)`, into `~/.cursor/cli-config.json`'s `permissions.allow` (`url-utils.ts`: `` `${type}(${value})` ``), which terminal sessions read too. A subagent's web request names its entry in the option itself ("Always allow `<domain>`").
- **Questions.** `ask-question-handler.ts` sends the client request `cursor/ask_question` with `{toolCallId, title, questions: [{id, prompt, options: [{id, label}], allowMultiple}]}` (no `sessionId`) and expects `{outcome: {outcome: "answered", answers: [{questionId, selectedOptionIds}]}}` or `{outcome: {outcome: "skipped", reason?}}`; anything else counts as cancelled. There is no free-text answer. On any error, `-32601` included, it falls back to one permission request per single-choice question and drops multiple-choice ones and those without options.
- **No capability gates it.** `initialize` reads only `clientCapabilities.subagents` (or `_meta.subagents`) and `_meta.parameterizedModelPicker`; the question request is sent whatever the client advertises.
- **ADR 0249's store** (`data/prompts/`) already gives every reader what is needed: Live and Needs you list its records, the orb and tray count them, and `POST /api/agents/prompts/{id}/answer` writes one answer file exclusively, which the waiter takes by renaming it, so the first answer counts and only its submission is told `delivered`.

## Decision

**The hosted session is the hook.** For each request the session writes a record into ADR 0249's store and keeps the agent's request (and its tool call id, which may hold a newline and never leaves the session) in memory; a thread of the session looks for answer files every 0.2 s while any request waits and takes the first answer as the hooks do (the shared `take`), removes the record and leaves the store's "answered" word, and only then answers the agent. A stopped turn or session answers what still waits as cancelled and removes its records; a server's next start removes records of sessions it no longer runs.

**The record.** As ADR 0249's, with `client: "cursor"`, `hosted` and `session` (the hosted session's id), `project`, `cwd`, the server's own pid, and `expires_at: null`: it waits as long as its turn, not an hour, since there is no terminal to fall back to. A request shows its tool (Shell, Write/Edit/Delete, Read, Fetch, Web search, `MCP <server>: <tool>`), Cursor's reason, and the command, path and change or the MCP input, redacted and shortened; `options` holds Cursor's own choices by name and kind, `allowlist` the entries Allow always adds as Cursor names them, read from the request (the "Not in allowlist" reason, the path or URL in the title, the MCP title, a subagent's option), and `suggestions` the label "Always allow `<entry>` (adds it to Cursor's allowlist for every session)". A question shows each question's prompt, whether several options may be chosen, and its options, in Claude Code's question shape, with Cursor's title.

**The answers.** A request takes `allow`, `allow_always` and `deny`, each only when Cursor offered that kind, and the session answers with Cursor's own option id: `allow-always` makes Cursor write the entry itself; Imprint never writes `~/.cursor`. Deny's reason is not passed on (ACP's answer has no field for it). A question takes its options by place, at least one for each question that has any and one for a single-choice question, never typed text, or `skip`; the session answers with the questions' and options' own ids, or `skipped`. The record's `decision` entries say what the person chose (`answered` or `skipped` for a question).

**Where it shows.** Live puts a hosted request on its session's row under **Cursor sessions you started here** (no agent card matches it: a hosted session has no transcript until it gets its own card in T-6krqr); the panel shows it below the conversation; Needs you lists it as "Cursor (hosted) in `<project>`"; the orb and tray count it with Needs you's entries. All of them use the same controls: **Allow once**, **Always allow `<entry>` (adds it to Cursor's allowlist for every session)** and **Reject**; a question's options and **Skip**, without a typed answer. The session-specific answer endpoint ADR 0278 added is removed.

**Nothing is advertised for questions.** Imprint answers `cursor/ask_question` instead of refusing it, which is all Cursor 2026.11.22 looks at.

**A later answer is told the first won.** The store now refuses an answer as "answered already" when the prompt's record is gone but its "answered" word remains (kept 60 s), instead of "answered in the terminal or has ended"; that applies to Claude Code's prompts too.

**Implementation correction (T-4gtfy).** Cursor can omit the shell candidates when its allowlist is empty. The MCP request title uses a display name while Cursor persists a provider identifier. When the request cannot identify the entries, or redaction or shortening would prevent displaying them in full, the record leaves `allowlist` empty and explains why Always allow is unavailable. The dashboard hides the button and answer validation refuses `allow_always`. Cursor's one-time and rejection choices remain available as offered.

## Rejected alternatives

- **Keeping requests in the session and showing them on Live and Needs you through a second path.** Two answer paths would need their own arbitration for the first answer; the store already has exclusive answer files, delivery acknowledgement and every reader.
- **Letting Cursor fall back to permission requests for questions** (ADR 0278's behaviour). Cursor then drops multiple-choice questions and those without options and asks the rest one at a time, against decision 17.
- **Advertising an ask-question capability in `initialize`.** Considered on the design's assumption that Cursor needs it; its code reads no such capability, so any name would be invented.
- **Imprint writing the allowlist entry.** Imprint never writes `~/.cursor` (ADR 0278); answering `allow-always` lets Cursor write exactly the entry its own policy would.
- **Claude Code's hour-long expiry.** A hosted request has no terminal dialog to fall back to: on expiry it would either leave Cursor waiting with nothing on the dashboard or cancel a turn the person means to come back to. The record lives as long as the request; the server's pid and its next start bound it.
- **Typed answers to questions.** ACP's answer carries option ids only (`selectedOptionIds`).

## Consequences

- A hosted session's requests and questions are answered from its row on Live, its panel and Needs you, and count toward the orb's and tray's number; the first answer counts, and a second is told so.
- Always allow changes Cursor's allowlist for every Cursor session, terminal ones included; the label says so and names the entry beforehand. When the exact entries are unavailable the dashboard explains why it cannot offer persistent approval.
- Reject's reason, which the dashboard offers for Claude Code, is not shown for hosted requests and would not reach Cursor.
- A record is written by the dashboard server: if the server ends, Live drops the record once its pid is gone and the next start removes it.
- Questions reach the person only when Cursor's backend gives the model its AskQuestion tool: in the real runs over ACP it offered none, in Agent or Plan mode, so the question path is checked against Cursor's code and a fake agent only.
- Until T-6krqr, a hosted request is on the hosted session's row, not on an agent card; paired devices do not see it until T-rehzr.

## Invalidation conditions

- If Cursor gates `cursor/ask_question` on a client capability, then Imprint advertises it in `initialize`.
- If ACP's or Cursor's answer to a question gains free text, then the question form offers a typed answer for hosted sessions too.
- If Cursor names the allowlist entries in its request (an option name or `_meta`), then the label takes them from there instead of reading the title and reason.
- If Cursor's permission request gains a timeout of its own, then hosted records get an expiry to match.
- If hosted sessions get Live cards (T-6krqr) or reach paired devices (T-rehzr), then their requests move onto those cards and travel with the Live report, under ADR 0252's switch.

## Validation

- `tests/test_hosted_sessions.py` (with `tests/fake_acp_agent.py`, which now asks `cursor/ask_question` with a single- and a multiple-choice question in Cursor's shape): the record of a hosted request in the store and on Needs you, Allow once, Allow always and Reject each answered through the store with Cursor's own option id, the first of two simultaneous answers counting and the second told so, a stopped turn answering cancelled and taking the record away, the question's single and multiple choice answered with Cursor's ids, Skip, a question with nothing to ask skipped, the API's listing, the orb's count and a server's next start removing what it left. `tests/test_permission_prompts.py`: the allowlist entries for every kind of request, redaction, every answer kind accepted and refused, the record without expiry, "answered already" after the record is gone, and the start's removal. Run on Linux (WSL Ubuntu 26.04).
- Browser tests (`imprint/ui/tests/hosted.spec.ts`, `needs-you-prompts.spec.ts`) at 1280 and 390 pixels: the panel's three choices with the Always allow label, a question answered on Live's row with several options, Skip, and a Needs-you entry answering a hosted request.
- Real check, 2026-11-30, Cursor CLI 2026.11.22 in WSL (Ubuntu 26.04), the branch's code natively in WSL with a scratch data folder, the dashboard's API through FastAPI's test client, in a throwaway folder with a harmless script `./imprint4gtfyprobe`:
  - The request arrived with Cursor's three options and "Not in allowlist: ./imprint4gtfyprobe"; the record named `Shell(./imprint4gtfyprobe)`; Needs you listed it as "Cursor (hosted) in probe4gtfy", `/api/agents/waiting` counted it, and Allow once through `/api/agents/prompts/{id}/answer` was `delivered`, a second answer refused with "This prompt was answered already", and the command ran.
  - Always allow: Cursor added exactly `Shell(./imprint4gtfyprobe)` to `~/.cursor/cli-config.json`'s `permissions.allow`, the entry the label named, and nothing else changed there.
  - Questions: asked to use its ask-question tool, the model said it had none, in Agent and in Plan mode, so `cursor/ask_question` was never sent; its shape here is from Cursor's code.
- Not run: the Windows runtime with a WSL project, the desktop app's orb and tray, macOS, and the browser against a real session.
