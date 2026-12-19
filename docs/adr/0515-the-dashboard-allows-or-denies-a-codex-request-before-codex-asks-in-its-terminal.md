---
title: ADR 0515 — The dashboard allows or denies a Codex request before Codex asks in its terminal
description: Codex runs its PermissionRequest hook before its own approval prompt and waits for it, and the hook can allow or deny; for a request in a Codex terminal session that the person reviews, Imprint's hook offers it to the dashboard and paired devices for 15 s, where Allow or Deny settles it, and then steps aside so Codex asks in its terminal as before.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md) (would amend it once accepted: Codex's approval requests in its terminal use the prompt store, its answer files and the dashboard's controls, Allow and Deny only, held before Codex's own prompt), [ADR 0277](0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md) (Cursor CLI's calls, held the same way before Cursor asks), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (a paired device answers under the person's grant), [ADR 0275](0275-codex-delivers-conversation-notices-after-tool-calls.md) and [ADR 0475](0475-the-hook-after-a-tool-call-tells-what-waits-and-replies-stay-clean.md) (Imprint's other Codex hooks and how Codex runs them), [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (Dispatched runs and their automatic review); Task T-f4tyn of Feature T-cm4yh (remote control)

## Context

A Codex session started in a terminal could be answered only from that terminal.
Claude Code's permission prompts can be answered from the dashboard ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md)) and from paired devices ([ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)), and the remote-control plan (Feature T-cm4yh, Artifact A-h26zc) lists the Codex gap as Task T-f4tyn.
ADR 0249 had recorded, from Codex's hooks documentation, that Codex's `PermissionRequest` hook allows or denies only and that `updatedInput` fails closed.

What Codex sends and takes, from three sources that agree:

- **The schema inside the binary.** Codex CLI 0.179.0-alpha.5.1 (the VS Code extension's `openai.chatgpt-26.1215.40051` binary) embeds `permission-request.command.input` and `permission-request.command.output`.
  The input requires `session_id`, `turn_id`, `transcript_path` (nullable), `cwd`, `hook_event_name: "PermissionRequest"`, `model`, `permission_mode` (`default`, `acceptEdits`, `plan`, `dontAsk`, `bypassPermissions`), `tool_name` and `tool_input`, with `agent_id` and `agent_type` for a subagent.
  It has no tool-use id and no permission suggestions.
  The output is `hookSpecificOutput: {hookEventName: "PermissionRequest", decision: {behavior: "allow" | "deny", message}}`; `updatedInput`, `updatedPermissions` and `interrupt: true` are "reserved" and make the hook "fail closed".
- **OpenAI's hooks documentation** (developers.openai.com/codex/hooks, now learn.chatgpt.com/docs/hooks, read 2026-12-19): the hook runs "when Codex is about to ask for approval", can allow, deny or "decline to decide so the normal approval prompt continues"; `tool_name` is `Bash`, `apply_patch` or an MCP tool's `mcp__server__tool`; `tool_input.command` holds a command or a patch and `tool_input.description` Codex's reason; any deny of several hooks wins; `timeout` is in seconds; hooks must be trusted before they run.
- **Codex's source** (openai/codex, `codex-rs/hooks/src/events/permission_request.rs` and `codex-rs/core/src/tools/approvals.rs`, main on 2026-12-19): the event "runs in the approval path, before guardian or user approval UI is shown"; only when the hooks return no decision does Codex go on to its automatic reviewer or the person's prompt.
  A hook that times out fails open, and an interrupted turn kills the hook's process group (`codex-rs/hooks/src/engine/command_runner.rs`).

Codex 0.179.0-alpha.5.1 was run in a pty on this device (WSL, Ubuntu 26.04) with a throwaway `CODEX_HOME` holding only a copy of the sign-in file, `-s read-only -a on-request` and `--dangerously-bypass-hook-trust`, the person's own `~/.codex` untouched:

- A logging hook sleeping 20 s got the payload above for `touch probe-ran.txt` (`tool_name: "Bash"`, `tool_input: {command, description: "Allow \`touch probe-ran.txt\` outside the read-only sandbox?", sandbox_permissions: "require_escalated"}`, `permission_mode: "default"`).
  While it slept the terminal showed only "Working (13s • esc to interrupt)" with the hook's status; "Would you like to run the following command?" appeared when the hook ended, 20 s after it started, never before.
  So the terminal cannot answer while the hook waits: Codex's prompt waits for it, as Cursor's does ([ADR 0277](0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md)) and unlike Claude Code's, which runs beside its hook.
- The hook's parent process is Codex itself; Esc in the terminal ended the turn and Codex killed the waiting hook, before the hook could clear its record.
- The rollout's first line tells where the session runs: `session_meta.source` is `cli` with `originator: "codex-tui"` for the terminal, `exec` with `codex_exec` for `codex exec`, `vscode` for the editor extension, and an object for a subagent (`{"subagent": …}`).
  Each turn's `turn_context` names `approvals_reviewer`: `user` in the terminal, `auto_review` under `codex exec --approve-for-me`, which is how Dispatched runs start ([`runners.py`](../../imprint/dispatch/runners.py)).
- `codex exec --approve-for-me` fired `PermissionRequest` too, before its automatic reviewer.

## Decision

Imprint registers `hook_entry.py codex-permission-request` for Codex's `PermissionRequest`, with no matcher and a hook timeout of 20 s (`CodexPermissionRequestTimeout`; `setup_codex.go`, and through the launcher in a WSL profile, `wsl.go` and `wsl_bridge.py`).
It uses ADR 0249's store and answer files ([`permission_prompts.py`](../../imprint/permission_prompts.py)).

1. **Which requests.** The hook acts only on a request Codex will ask the person about in its own terminal, and says nothing otherwise, at once: its rollout (`transcript_path`) must open with `session_meta.source: "cli"`, and the turn's latest `turn_context` must name the person as reviewer (`approvals_reviewer: "user"`, or none when the turn's context does not name one or is not written yet).
   A Dispatched run (`IMPRINT_DISPATCH_RUN`), `codex exec`, the editor extension, an app server, a subagent, automatic review, and a payload without a readable rollout or without `session_id`, `turn_id` and `tool_name` are left alone, so Codex decides as before.
2. **The record.** As ADR 0249's, with `client: "codex"`: the session, its rollout and folder, the tool, Codex's reason (`tool_input.description`) and a preview of the command, patch or arguments, each redacted by Imprint's rules and shortened, no suggestions, and an expiry 15 s on (`CODEX_WAIT_SECONDS`).
3. **The answer.** The dashboard, or a paired device the person allowed, sends Allow, or Deny with an optional reason; the API refuses anything else with "Codex takes Allow or Deny from here; Allow always is given in its terminal".
   The hook takes an answer by ADR 0249's rename, so `delivered` means the same, and leaves the answered marker, so a later answer is told the first won.
   Allow prints `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}`; Deny prints `behavior: "deny"` with "The person declined this from Istaryo's dashboard." and the reason, which Codex shows as "Blocked by hook" and gives the model.
   The hook never prints `updatedInput`, `updatedPermissions` or `interrupt`.
4. **The wait.** The hook looks for an answer every quarter second for 15 s, and stops early when Codex goes away (its parent changes, outside Windows) or stops it.
   Then it removes its record and any answer it did not take, prints nothing, and Codex asks in its terminal as it would without Imprint; an answer sent after that is refused as answered in the terminal or ended.
   The terminal cannot answer during the wait; Esc there ends the turn and Codex kills the hook, whose record Live drops on its next listing because its process is gone.
   So the first answer counts: the dashboard's within the wait, else the terminal's.
5. **Where the person answers.** Live puts the request on its session's card (matched by the Codex session id or the rollout), with "Allow or deny it here; its terminal asks once this closes", Allow and Deny; the conversation panel shows the same controls, and Needs you carries them, with a row "Codex in `<folder>`" for a session Live does not show.
   A paired device answers through the live link under [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md), as it answers Claude Code's prompts.

## Rejected alternatives

- **Waiting as long as Claude Code's hook, an hour.** Codex's prompt waits for the hook (the pty run above), so a long wait would hide the terminal's prompt from the person sitting at it for that long, and Esc would be the only way out.
- **Cursor's 10 s.** Codex takes Allow from the hook, so the dashboard's answer can unblock a session there and not only refuse it, and Codex asks less often than Cursor, since most of its commands run inside its sandbox; 15 s gives a desktop notice and a paired device a few seconds more for a cost the terminal sees only on escalations.
- **Offering Allow always or an "Ask in the terminal now".** Codex fails closed on `updatedPermissions`, so Allow always cannot be given through the hook; the Task keeps the controls to Allow and Deny, and Allow always stays in the terminal's prompt.
- **Telling `codex exec` or the reviewer apart by the payload or the environment.** The payload names neither: `permission_mode` was `default` in both the terminal and `codex exec --approve-for-me`; only the rollout's `session_meta` and `turn_context` differ.
  `IMPRINT_DISPATCH_RUN` alone would leave a person's own `codex exec` and the editor's sessions held.
- **Holding the editor extension's and app servers' requests too.** Their prompts show in their own interface, which this hook would hold back as it does the terminal's; the Task is the terminal session, and a session Imprint hosts through Codex's app server (Task T-7w7p7) answers its own requests.

## Consequences

- A Codex request in a terminal session reaches the terminal's prompt up to 15 s later than without Imprint, while the dashboard and allowed paired devices can allow or deny it; the terminal shows "Running hook" meanwhile.
- Each held request keeps a Python process for up to 15 s; through the WSL bridge it runs on Windows, and the rollout is read through `\\wsl.localhost`.
- After the wait the request leaves the dashboard and Codex asks in its terminal as always, Allow always included.
- An answer sent in the moment between an Esc in the terminal and Live's next listing finds the record of a killed hook and is reported sent rather than delivered; Codex no longer waits, so nothing is approved, and the record goes on that listing.
- Codex runs a hook only once the person trusts it (`/hooks`), so the new hook does nothing until then; setup says so, as for Imprint's other Codex hooks.
- Dispatched Codex runs, `codex exec`, the editor extension and automatic review decide as before; a session whose rollout cannot be read, such as one without a rollout, is not offered.

## Invalidation conditions

- If Codex runs its `PermissionRequest` hook beside its prompt, as Claude Code does, then the hook should wait as long as ADR 0249's and watch the rollout for the terminal's answer.
- If Codex accepts `updatedPermissions` or `updatedInput` from the hook, then Allow always and Codex's questions should be offered as Claude Code's are.
- If Codex names its session's kind or its reviewer in the payload, then the hook should read those instead of the rollout.
- If 15 s proves too long at the terminal or too short to answer from a phone, then the wait should become a setting or follow the session's remote-control switch (Task T-cz49p), waiting longer only while the person has said they are away.
- If sessions Imprint hosts through Codex's app server (Task T-7w7p7) replace terminal sessions in practice, then this hook can go.

## Validation

- Codex CLI 0.179.0-alpha.5.1 (`codex --version`), interactive in a pty in WSL, throwaway `CODEX_HOME` with only the sign-in file copied, `-s read-only -a on-request`, this branch's hook, and a script answering through `permission_prompts.answer` in the dashboard's place:
  - **Allow:** the record appeared with `client: "codex"`, `tool: "Bash"`, Codex's reason and the preview `touch allowed.txt`; the answer, sent about 2 s later, was `delivered`, and a second answer was refused as answered already; Codex showed "Ran touch allowed.txt" without a terminal prompt, and the file was there.
  - **Deny with the reason "not today":** `delivered`, a second answer refused; Codex showed "Blocked by hook" with "The person declined this from Istaryo's dashboard. They said: not today", and the model replied that `touch denied.txt` was not run; no file.
  - **No answer:** the record went 15.0 s after it was made, and then Codex's own prompt appeared; an answer sent then was refused as answered in the terminal or ended, and Esc cancelled the prompt; no file.
  - **Esc while the hook waited:** the hook's process was gone 1.7 s after its record appeared, the record file still there; a listing with Live's process check dropped it, an answer after that listing was refused, and the prompts folder was empty afterwards.
  - **`codex exec --approve-for-me`** with a logging hook beside this one: `PermissionRequest` fired, this hook printed nothing and exited in 0.11 s with no record, and the automatic reviewer let the command run.
- `tests/test_permission_prompts.py` (Linux, Python 3.12), 16 new tests: which requests take part (the terminal, a turn without a reviewer, a turn context not yet written) and which are left alone (Dispatched, `codex exec`, the editor, a subagent, automatic review, no rollout, other clients' payloads); the redacted record for a command, a patch and an MCP tool; Allow and Deny accepted and everything else refused; the outputs, without the fields Codex fails closed on; the dashboard's Allow and Deny reaching the waiting hook, a second answer refused; no answer ending the wait and a later answer refused; a killed hook's record dropped by Live and its answer refused; the hook as a process (a Dispatched run and `codex exec` leave at once, an Allow printed); Live's card, Needs you's row, and the API refusing Allow always.
- `cmd/setup_hooks_test.go` and `cmd/wsl_test.go`: the hook, its command and timeout in Codex's hooks file and in a WSL profile, once after two setups, the person's own hooks kept; `internal/hooks/commands_test.go`: the command run in Codex's shell from a path with spaces and an apostrophe leaves `codex exec`'s request at once.
  `go test -p 1 ./cmd ./internal/hooks` passed with the Go SDK in `~/.cache/go-sdk` on Linux.
- Dashboard: `tsc --noEmit` and ESLint pass for the changed files; `imprint/ui/tests/live.spec.ts` (Chromium, a fresh build): a Codex request's card offers Allow and Deny only, no Allow always or Ask in the terminal now, says when the terminal asks, and sends each answer; the prompt specs of `live.spec.ts` and `needs-you-prompts.spec.ts` pass with it.
- Not checked: the hook through the installed Windows runtime and the WSL launcher, native Windows (PowerShell) and macOS, the editor extension, an MCP tool's or `apply_patch`'s request in a real run, a paired device answering a real Codex request, and a Codex older than 0.179.
