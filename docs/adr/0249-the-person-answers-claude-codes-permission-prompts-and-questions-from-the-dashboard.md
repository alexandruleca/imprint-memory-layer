---
title: ADR 0249 — The person answers Claude Code's permission prompts and questions from the dashboard
description: A PermissionRequest hook records each prompt Claude Code shows and waits beside its terminal dialog for an answer file the dashboard writes; the first answer, in the terminal or the dashboard, settles it, and Dispatched or print-mode sessions keep their behaviour.
---

- Status: Amended
- Date: 2026-11-29
- Amended by:
  - [ADR 0277](0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md) — Cursor CLI's shell and MCP calls use this store and these controls, Deny only, for a 10 s wait before Cursor's own prompt
  - [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md) — hosted Cursor sessions' requests and questions are records the dashboard server holds, without expiry, with Cursor's own choices; a later answer is told the first won after the record is gone
- Related: [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (Live's rules for a session that needs the person's answer: for a Claude Code prompt the hook recorded, this record makes the state exact and answers it on the dashboard instead of pointing to the terminal), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (the Needs-you list, whose rows now answer), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the conversation panel), [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) (Cursor runs Claude Code's hooks too), [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (Dispatched runs and their permission checks); proposed, not in force until accepted: [ADR 0515](0515-the-dashboard-allows-or-denies-a-codex-request-before-codex-asks-in-its-terminal.md) (Codex's approval requests in its terminal, Allow and Deny only, for 15 s before Codex asks)

## Context

The owner asked on 2026-11-29: "conversations being asked questions or for permission should be solvable from the imprint conversation ui as well so i can unblock things from there". Live ([ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)) could only say that a session asks something and point to its terminal: a pending permission prompt is not in the transcript, and a dashboard message cannot close Claude Code's dialog.

Claude Code 2.1.332 was tried in a pty with an isolated configuration before this record (the Task's description, harness `racetest`):
- A `PermissionRequest` hook runs **beside** the terminal dialog. "Do you want to proceed?" shows while the hook waits, and a decision the hook prints 18 s later closes the dialog ("Allowed by PermissionRequest hook").
- AskUserQuestion fires `PermissionRequest` too. `{"behavior": "allow", "updatedInput": {…tool_input, "answers": {"<question>": "<label>"}}}` answers it, and the model receives the answer.
- When the terminal answers first, Claude Code goes on but does not stop the hook: it runs until its own deadline.

Claude Code's hook documentation gives the input (`tool_name`, `tool_input`, `permission_suggestions`) and the output (`decision.behavior`, `updatedInput`, `updatedPermissions`, `message`); the Agent SDK's documentation keys answers by question text, with several labels joined by ", ". Claude Code 2.1.332's own code builds the `PermissionRequest` input from the tool's name, input and suggestions, without the `tool_use_id` its `PreToolUse` input carries, so the hook cannot name the call that asks.

## Decision

Imprint registers a `PermissionRequest` hook for Claude Code, `hook_entry.py permission-request` (`setup.go`; through the launcher in a WSL profile, `wsl.go`), which offers each prompt to the dashboard while the terminal asks as always ([`permission_prompts.py`](../../imprint/permission_prompts.py)).

1. **The record.** The hook writes `data/prompts/<id>.json`: the session, transcript and folder, the tool, a preview of its input (a command, a file and its change, a URL, a plan, else JSON), a question's text, header, options and whether several may be chosen, and what Claude Code's suggestions would allow, in words. Each text is redacted by Imprint's rules and shortened. The full input and the suggestions stay in the hook's memory.
2. **The answer.** The dashboard writes `<id>.answer.json` once, through `POST /api/agents/prompts/{id}/answer`: Allow; Allow always, which applies Claude Code's own suggestions as its "Yes, and don't ask again" does; Deny, with an optional reason the model reads; for a question, the chosen options by their place, several where the question allows, and an optional typed answer. Each write carries a submission token. The hook builds Claude Code's decision from its own copy of the input and suggestions, so only a typed answer reaches the tool's input. The hook takes an answer by renaming it to `<id>.taken.json`, and the API reports it `delivered` only when it finds that file with the same token, so a second tab cannot claim the first's acknowledgement once the submission path is free again. A further write is refused while the taken file or the answered marker remains. When the hook ended without it, the terminal having answered while the answer was written, the API removes the answer and replies 409 with "This prompt was answered in the terminal or has ended". An answer or taken answer left without its record for a minute is removed by the next listing.
3. **The wait.** The hook looks for an answer and at the transcript every half second, for at most an hour (`WAIT_SECONDS`; Claude Code's timeout for it is a minute more). It stops, printing nothing, when the terminal answered first, which the transcript shows: the asking call's result, an interrupt or a new prompt. A background task's `<task-notification>` line is not a prompt. The asking call is the payload's `tool_use_id` where Claude Code gives one; without it, the calls of this tool with exactly this input that have no result yet, in the main transcript or a subagent's (else the tool's other calls without a result). Claude Code asks for a message's identical calls one at a time, so one of them getting its result settles the prompt. The exception is when another prompt of the same session, tool and input (records carry a digest of the redacted input) was waiting as the result was written, or had been answered from the dashboard by then (a `<id>.answered.json` marker kept a minute). Then the result does not tell which prompt it settled, and the prompt ends only when each call has its result. A result Claude Code stamped before the hook started is old even when it reaches the file later. Calls before a prompt the person typed earlier are left out, since an interrupt can leave a call without a result. The hook also stops when Claude Code goes away (its parent process changes, outside Windows) or is stopped by a signal. Either way it removes its record and any answer it did not take. The API drops records whose hook process is gone or whose time ran out.
4. **Who takes part.** Only an attended Claude Code session. A Dispatched run (`IMPRINT_DISPATCH_RUN`), print mode and the SDK (`CLAUDE_CODE_ENTRYPOINT` `sdk-*`, `CLAUDE_CODE_SESSION_ATTENDED=0`) and Cursor's payloads leave at once, with no output, so Claude Code decides as it did. The WSL launcher passes the two Claude Code variables through `WSLENV`.
5. **Where the person answers.** Live puts the prompt on its session's card (matched by Claude Code's session id, else the transcript), with the state `needs_answer`, "Asks your permission" or "Asks you to choose", and the controls; its conversation panel shows them below the conversation. The Needs-you row of that agent carries the same controls, and a prompt whose session Live does not show, one without a running Imprint server, gets a row of its own. `GET /api/agents/prompts` lists them.

## Rejected alternatives

- **Answering through the person's message to the session ([ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)).** A message reaches the model on its next turn or call; a pending dialog blocks both, so nothing would arrive until someone answers in the terminal.
- **Typing into the terminal.** Imprint does not own the terminal Claude Code runs in, and keystrokes sent there could land in the wrong dialog.
- **Answering for every client.** Codex has a `PermissionRequest` hook with allow and deny only, where `updatedInput` fails closed (its hooks documentation); Cursor's permission hook can only allow or deny, before the dialog. Neither can answer a question, so this record is Claude Code's alone.
- **Letting the dashboard send the tool's input.** The answer names options and suggestions by their place; the hook keeps Claude Code's own copies, so a crafted request to the local API cannot change what runs beyond a question's typed answer.
- **Stopping the wait on any new `user` line.** A parallel call's result is a `user` line too, and would drop a prompt that still waits. The hook ends on the asking call's own result, matched by tool and input, and only falls back to the same tool's other calls when the input differs.
- **Taking any matching call's result as the prompt's.** With two identical calls in parallel, both hooks matched both calls, and the first result ended both, dropping the second prompt from the dashboard while its dialog still waited (the review of 2026-11-29 reproduced it). Ending only when every candidate has its result keeps a prompt that waits; the cost is a stale entry, below.
- **Reporting `delivered` once the record is gone.** A record also goes when the hook ends because the terminal answered. An answer written in that moment was reported delivered, and stayed on disk with no record beside it (reproduced in the same review). The hook's rename is the only proof that it took the answer.
- **Binding delivery to the prompt id alone.** After the hook renames the first answer, the submission path is free while the prompt is still listed. A second tab's Allow then found the first's taken file and reported `delivered`, and the original Deny got closed (reproduced 2026-11-29). The acknowledgement belongs to the submission's token through cleanup.

## Consequences

- The terminal and the dashboard ask at once; the first answer counts. An answer the dashboard sends after the terminal answered, before the hook noticed, is ignored by Claude Code.
- Each pending prompt holds a small Python process for as long as it waits, at most an hour. A prompt left longer still waits in the terminal; the dashboard then falls back to ADR 0246's third rule.
- On Windows, the hook cannot tell that Claude Code ended by its parent; it stops on the transcript or its deadline, and the API drops the record once its process is gone.
- With two prompts of the same tool and input waiting at once, which 2.1.332 does not do for one message's calls, a prompt the terminal answered stays on the dashboard until the other call has its result too; answering it there then reaches a hook whose call Claude Code already settled, and changes nothing. Claude Code naming the call in the payload would end this.
- A subagent's call is matched in `<transcript>/subagents/` files written in the last two minutes. A subagent transcript elsewhere, or a call whose input Claude Code rewrote, falls back to the same tool's calls, which can end the wait early when a parallel call of that tool finishes first; the prompt still waits in the terminal.
- Answering approves a tool call, so the answer route keeps the dashboard API's boundary for writes: loopback connections, a loopback Host and a local Origin. A local process that can write the data folder could answer a prompt as well; it could equally change Claude Code's settings.
- Live's count of agents that need the person's answer is exact for Claude Code sessions with a prompt; the minute's silence still applies to other clients and to prompts the hook did not record.

## Invalidation conditions

- If Claude Code stops running `PermissionRequest` hooks beside its dialog, or cancels the hook when the terminal answers, then the wait and the transcript check should follow what it does instead.
- If Claude Code records pending prompts in its transcript or offers an API to answer them, then that should replace the hook.
- If Codex's or Cursor's hooks learn to answer questions and edit input, then they should get the same hook.
- If Claude Code's `PermissionRequest` input gains `tool_use_id`, the hook already uses it; the matching by input and the stale entries of identical calls should then go.
- If waiting processes or an hour's bound prove a burden, then the bound should become a setting or shrink.

## Validation

- `tests/test_permission_prompts.py` (32 tests, Linux, Python 3.12):
  - who takes part, including Dispatched, print mode, unattended and Cursor;
  - the redacted record, questions and suggestion labels;
  - allow, allow always, deny with a reason, a question's options, several options and typed answers, and refused answers;
  - the answer reaching the waiting hook, a second answer refused, the terminal's result, an interrupt, a parallel call's result that does not end it, a call written after the hook started, a subagent's call, the bounded wait;
  - two identical calls: asked one after the other, each prompt ends on its own result; asked at once, one result ends neither and both results end both; a result after a twin was answered from the dashboard does not end the other; a result stamped before the hook started is not its own; a payload's `tool_use_id` naming the call; a call an earlier interrupt left without a result; a background task's notice;
  - `delivered` only once the hook took this submission's answer (the hook as a process, too), a second answer after the hook took the first refused with the first's taken file left for it, an answer written as the hook ended reported closed and removed, and answers left without their record removed after a minute;
  - records of ended hooks dropped; the hook as a process (a Dispatched run gets nothing at once; a question's answer is printed);
  - Live's card and report, Needs you's row, and the API listing, refusing and taking answers.
- `cmd/setup_hooks_test.go` and `cmd/wsl_test.go`: the hook, its command and timeout in Claude Code's settings and a WSL profile, idempotent, not for Codex, and the launcher's `WSLENV`. `go test ./cmd ./internal/hooks` passed with Go 1.27.4 on Linux.
- Claude Code 2.1.332 on Linux (WSL), in a pty with an isolated configuration and only this hook, `permission_prompts.answer` standing in for the dashboard:
  - **Allow:** the dialog showed at 3.7 s, the hook recorded the prompt at 4.0 s, and the answer 3 s later was delivered. "Allowed by PermissionRequest hook"; the command ran.
  - **Deny with a reason:** "Denied by PermissionRequest hook"; the model quoted "They said: not today"; no file was written.
  - **A question:** "Answered Claude's questions: Which colour? → Red", and the model replied "Red".
  - **Terminal first:** "1" pressed at 10.7 s; the record was gone by 12.0 s and no hook process remained.
  - **Dispatched** (`IMPRINT_DISPATCH_RUN` set): no record while the dialog showed, which answered as before.
- Dashboard: `tsc --noEmit` and ESLint pass for the changed files. Browser tests (Chromium, a fresh build), 29 passed with the Board and Home suites:
  - `imprint/ui/tests/live.spec.ts`: on the card, Deny with a reason; a question's single choice, several choices and a typed answer; Allow always; a refused answer's message.
  - `imprint/ui/tests/needs-you-prompts.spec.ts`: a Needs-you row's Allow always, and the row gone once answered.
- The four tests of the identical calls, the tool-use id, the notice and the answer written as the hook ended fail against the module the review read (8f1a695), as do the two of `delivered` and the old answers, which use its new parts.
- Claude Code 2.1.332 in a pty after these changes (`permission_prompts.answer` for the dashboard): allow delivered and ran, with only the answered marker left; deny with a reason; a question answered Red; terminal first, the record gone 0.5 s after "1", a later answer refused as closed. Two identical calls in one message: Claude Code asked them one at a time. The first result was stamped before the second hook started but reached the file after it, which ended the second prompt early until results are dated by their stamp. Now the first prompt goes when the terminal answers, the second waits and the dashboard's answer runs it.
- 80 recent Claude Code transcripts on this device: the only user text written while a call had no result was a `<task-notification>`.
- Not checked: a Claude Code session in a WSL profile answered from the Windows dashboard, native Windows and macOS, the conversation panel's controls in a browser (the same component as the card's), and Allow always writing a rule to a project's settings.
