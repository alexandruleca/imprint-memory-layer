---
title: ADR 0249 — The person answers Claude Code's permission prompts and questions from the dashboard
description: A PermissionRequest hook records each prompt Claude Code shows and waits beside its terminal dialog for an answer file the dashboard writes; the first answer, in the terminal or the dashboard, settles it, and Dispatched or print-mode sessions keep their behaviour.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (Live's rules for a session that needs the person's answer: for a Claude Code prompt the hook recorded, this record makes the state exact and answers it on the dashboard instead of pointing to the terminal), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (the Needs-you list, whose rows now answer), [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) (the conversation panel), [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) (Cursor runs Claude Code's hooks too), [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (Dispatched runs and their permission checks)

## Context

The owner asked on 2026-11-29: "conversations being asked questions or for permission should be solvable from the imprint conversation ui as well so i can unblock things from there". Live ([ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)) could only say that a session asks something and point to its terminal: a pending permission prompt is not in the transcript, and a dashboard message cannot close Claude Code's dialog.

Claude Code 2.1.332 was tried in a pty with an isolated configuration before this record (the Task's description, harness `racetest`):
- A `PermissionRequest` hook runs **beside** the terminal dialog. "Do you want to proceed?" shows while the hook waits, and a decision the hook prints 18 s later closes the dialog ("Allowed by PermissionRequest hook").
- AskUserQuestion fires `PermissionRequest` too. `{"behavior": "allow", "updatedInput": {…tool_input, "answers": {"<question>": "<label>"}}}` answers it, and the model receives the answer.
- When the terminal answers first, Claude Code goes on but does not stop the hook: it runs until its own deadline.

Claude Code's hook documentation gives the input (`tool_name`, `tool_input`, `permission_suggestions`) and the output (`decision.behavior`, `updatedInput`, `updatedPermissions`, `message`); the Agent SDK's documentation keys answers by question text, with several labels joined by ", ".

## Decision

Imprint registers a `PermissionRequest` hook for Claude Code, `hook_entry.py permission-request` (`setup.go`; through the launcher in a WSL profile, `wsl.go`), which offers each prompt to the dashboard while the terminal asks as always ([`permission_prompts.py`](../../imprint/permission_prompts.py)).

1. **The record.** The hook writes `data/prompts/<id>.json`: the session, transcript and folder, the tool, a preview of its input (a command, a file and its change, a URL, a plan, else JSON), a question's text, header, options and whether several may be chosen, and what Claude Code's suggestions would allow, in words. Each text is redacted by Imprint's rules and shortened. The full input and the suggestions stay in the hook's memory.
2. **The answer.** The dashboard writes `<id>.answer.json` once, through `POST /api/agents/prompts/{id}/answer`: Allow; Allow always, which applies Claude Code's own suggestions as its "Yes, and don't ask again" does; Deny, with an optional reason the model reads; for a question, the chosen options by their place, several where the question allows, and an optional typed answer. The hook builds Claude Code's decision from its own copy of the input and suggestions, so only a typed answer reaches the tool's input.
3. **The wait.** The hook looks for an answer and at the transcript every half second, for at most an hour (`WAIT_SECONDS`; Claude Code's timeout for it is a minute more). It stops, printing nothing, when the terminal answered first, which the transcript shows: the asking call's result (matched by tool and input, in the main transcript or a subagent's), an interrupt or a new prompt. It also stops when Claude Code goes away (its parent process changes, outside Windows) or is stopped by a signal. Either way it removes both files. The API drops records whose hook process is gone or whose time ran out.
4. **Who takes part.** Only an attended Claude Code session. A Dispatched run (`IMPRINT_DISPATCH_RUN`), print mode and the SDK (`CLAUDE_CODE_ENTRYPOINT` `sdk-*`, `CLAUDE_CODE_SESSION_ATTENDED=0`) and Cursor's payloads leave at once, with no output, so Claude Code decides as it did. The WSL launcher passes the two Claude Code variables through `WSLENV`.
5. **Where the person answers.** Live puts the prompt on its session's card (matched by Claude Code's session id, else the transcript), with the state `needs_answer`, "Asks your permission" or "Asks you to choose", and the controls; its conversation panel shows them below the conversation. The Needs-you row of that agent carries the same controls, and a prompt whose session Live does not show, one without a running Imprint server, gets a row of its own. `GET /api/agents/prompts` lists them.

## Rejected alternatives

- **Answering through the person's message to the session ([ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)).** A message reaches the model on its next turn or call; a pending dialog blocks both, so nothing would arrive until someone answers in the terminal.
- **Typing into the terminal.** Imprint does not own the terminal Claude Code runs in, and keystrokes sent there could land in the wrong dialog.
- **Answering for every client.** Codex has a `PermissionRequest` hook with allow and deny only, where `updatedInput` fails closed (its hooks documentation); Cursor's permission hook can only allow or deny, before the dialog. Neither can answer a question, so this record is Claude Code's alone.
- **Letting the dashboard send the tool's input.** The answer names options and suggestions by their place; the hook keeps Claude Code's own copies, so a crafted request to the local API cannot change what runs beyond a question's typed answer.
- **Stopping the wait on any new `user` line.** A parallel call's result is a `user` line too, and would drop a prompt that still waits. The hook ends on the asking call's own result, matched by tool and input, and only falls back to the same tool's other calls when the input differs.

## Consequences

- The terminal and the dashboard ask at once; the first answer counts. An answer the dashboard sends after the terminal answered, before the hook noticed, is ignored by Claude Code.
- Each pending prompt holds a small Python process for as long as it waits, at most an hour. A prompt left longer still waits in the terminal; the dashboard then falls back to ADR 0246's third rule.
- On Windows, the hook cannot tell that Claude Code ended by its parent; it stops on the transcript or its deadline, and the API drops the record once its process is gone.
- A subagent's call is matched in `<transcript>/subagents/` files written in the last two minutes. A subagent transcript elsewhere, or a call whose input Claude Code rewrote, falls back to the same tool's calls, which can end the wait early when a parallel call of that tool finishes first; the prompt still waits in the terminal.
- Answering approves a tool call, so the answer route keeps the dashboard API's boundary for writes: loopback connections, a loopback Host and a local Origin. A local process that can write the data folder could answer a prompt as well; it could equally change Claude Code's settings.
- Live's count of agents that need the person's answer is exact for Claude Code sessions with a prompt; the minute's silence still applies to other clients and to prompts the hook did not record.

## Invalidation conditions

- If Claude Code stops running `PermissionRequest` hooks beside its dialog, or cancels the hook when the terminal answers, then the wait and the transcript check should follow what it does instead.
- If Claude Code records pending prompts in its transcript or offers an API to answer them, then that should replace the hook.
- If Codex's or Cursor's hooks learn to answer questions and edit input, then they should get the same hook.
- If waiting processes or an hour's bound prove a burden, then the bound should become a setting or shrink.

## Validation

- `tests/test_permission_prompts.py` (21 tests, Linux, Python 3.12):
  - who takes part, including Dispatched, print mode, unattended and Cursor;
  - the redacted record, questions and suggestion labels;
  - allow, allow always, deny with a reason, a question's options, several options and typed answers, and refused answers;
  - the answer reaching the waiting hook, a second answer refused, the terminal's result, an interrupt, a parallel call's result that does not end it, a call written after the hook started, a subagent's call, the bounded wait;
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
- Not checked: a Claude Code session in a WSL profile answered from the Windows dashboard, native Windows and macOS, the conversation panel's controls in a browser (the same component as the card's), and Allow always writing a rule to a project's settings.
