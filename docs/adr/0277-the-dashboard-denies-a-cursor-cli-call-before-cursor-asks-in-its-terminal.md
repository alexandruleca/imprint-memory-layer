---
title: ADR 0277 — The dashboard denies a Cursor CLI call before Cursor asks in its terminal
description: Cursor's beforeShellExecution and beforeMCPExecution hooks run before its own prompt, which waits for them, and can refuse a call but not approve it; for a call Cursor will ask about, Imprint's hook offers it to the dashboard for 10 s, where Deny refuses it and Allow stays in the terminal.
---

- Status: Proposed
- Date: 2026-11-30
- Amends: [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md) (the prompt store, its answer files and the dashboard's controls, for Claude Code only until now)
- Related: [ADR 0236](0236-cursor-gets-imprints-hooks-wherever-it-runs-and-one-hook-answers-each-event.md) (Imprint's Cursor hooks, natively and through the WSL launcher), [ADR 0262](0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md) (Live matches a Cursor session to its conversation's transcript), [ADR 0264](0264-cursors-imprint-entry-forwards-the-sessions-workspace-and-dispatcher-run.md) (a Dispatched run's marker in Cursor sessions); Task T-z9c79 (Cursor sessions Imprint hosts over ACP, which the dashboard answers fully; its record also took the number 0277 on its unmerged branch; whichever merges second renumbers)

## Context

The owner wants a terminal Cursor CLI session's pending approvals on the dashboard, as Claude Code's are ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md)), and chose on 2026-11-30 to do both: this record for sessions started in a terminal, through hooks, and Task T-z9c79 for sessions Imprint hosts over ACP.

Cursor CLI 2026.11.22 was run in WSL (Ubuntu 26.04) on 2026-11-30, interactively in a pty, with a scratch `HOME` whose `~/.cursor/hooks.json` held logging hooks for every event (auth through `XDG_CONFIG_HOME`, settings through `CURSOR_CONFIG_DIR`; the person's own settings untouched). The settings had `approvalMode: "allowlist"`, `Shell(ls)` allowed and the sandbox off; an MCP call went to a small stdio server. What happened:

- **The events.** A shell call fires `preToolUse` (`tool_name` `Shell`, `tool_input` with `command`, `cwd`, `timeout`), then `beforeShellExecution` with `command`, `cwd` (empty), `sandbox` (a boolean), `tool_use_id`, `conversation_id`, `generation_id`, `workspace_roots` and `transcript_path` (null on the conversation's first turn). An MCP call fires `preToolUse` (`MCP:<tool>`) then `beforeMCPExecution` with `tool_name`, `tool_input` as a JSON string, `tool_use_id`, `mcp_server_name` and the server's `command` (or `url`). `afterShellExecution`/`afterMCPExecution` and `postToolUse` fire once a call ran. Claude Code's `PermissionRequest` hook never runs in Cursor (its loader drops it).
- **Cursor's prompt waits for the hook.** With a hook sleeping 6 s, "Run this command?" appeared 0.16 s after the hook ended, never before; the MCP prompt likewise appeared 0.06 s after a 4 s hook ended. So while the hook waits the terminal shows the call running, and nobody can answer there.
- **The answers.** `deny` with `user_message` refused the command: the terminal showed "Command execution was blocked by a hook: <message>" and the agent went on knowing it was blocked. `ask` forced Cursor's prompt for an allowlisted `ls` ("Hook requested approval: <message>"). `allow` on a `touch` the allowlist lacked changed nothing: Cursor still asked ("Not in allowlist: touch"). Cursor's bundle confirms that `preToolUse` and the MCP path act only on `deny`, so no hook can approve on the person's behalf.
- **How long a hook may wait.** A hook entry's `timeout` (seconds; Cursor's default is 60) bounds it: with `timeout: 3` and a hook sleeping 6 s, Cursor stopped the hook at 3 s, ignored the deny it printed later and asked in the terminal. Cursor fails open.
- **Which calls ask.** In sandbox mode (`--sandbox enabled`) the payload's `sandbox` was `true` and the command ran without asking. In print mode (`-p`) the same `touch` was rejected without a prompt, and its payload and hook environment were identical to an interactive run's: only Cursor's own command line tells them apart. Cursor's process is `node … cursor-agent/versions/<v>/index.js <flags>`, two levels above the hook.

## Decision

Imprint registers `hook_entry.py cursor-approval` for Cursor's `beforeShellExecution` and `beforeMCPExecution`, with a hook timeout of 15 s (`CursorApprovalTimeout`; `setup_cursor.go`, and through the launcher in a WSL profile, `wsl.go`). It uses ADR 0249's store and answer files ([`permission_prompts.py`](../../imprint/permission_prompts.py)).

1. **Which calls.** The hook acts only on a call Cursor will ask about in an attended session, and says nothing otherwise, at once: not in a Dispatched run (`IMPRINT_DISPATCH_RUN`), not when Cursor's command line has `-p`/`--print`, `-f`/`--force`/`--yolo` or `--auto-review`, not when the settings' `approvalMode` is `unrestricted`, not for a command that runs in the sandbox (`sandbox: true`), and not for a call Cursor's lists settle: any part on the deny list, or every part on the allow list (`Shell(…)` rules matched as Cursor matches them, on each command between `&&`, `||`, `;` and `|`; `Mcp(server:tool)` rules by glob). The lists are the settings' `cli-config.json` (`CURSOR_CONFIG_DIR`, else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`) and each workspace root's `.cursor/cli.json`. Cursor's command line is read from the hook's ancestors: `/proc` on Linux, `ps` on macOS, and through the WSL bridge the distribution's `/proc` read from Windows (`\\wsl.localhost\<distribution>\proc`), starting at the launcher, which now passes its own process id (`--client-pid "$$"`) and `IMPRINT_DISPATCH_RUN` through `WSLENV`. Where the command line cannot be read (native Windows), the call is offered.
2. **The record.** As ADR 0249's, with `client: "cursor"` and `terminal_allow: true`: the conversation, the first workspace root, the tool (`Shell`, or `MCP <server>: <tool>`), the command or the MCP input, redacted and shortened, and an expiry 10 s on (`CURSOR_WAIT_SECONDS`).
3. **The answer.** The dashboard can send Deny, with an optional reason, or `{"decision": "terminal"}`, "Ask in the terminal now". The API refuses Allow, Allow always and answers with "Cursor takes Allow only in its terminal". The hook takes an answer by the same rename as ADR 0249's, so the API's `delivered` means the same. Deny prints `{"permission": "deny", "user_message": …, "agent_message": …}` with "The person declined this from Imprint's dashboard." and their reason; "terminal" and no answer print nothing, and Cursor asks at once.
4. **The wait.** The hook looks for an answer every quarter second for 10 s, and stops early when Cursor goes away (its parent changes, outside Windows) or stops it. The terminal cannot answer meanwhile, so there is no transcript to watch. It removes its record and any answer it did not take as it ends; Cursor's own 15 s timeout bounds it if it hangs.
5. **Where the person sees it.** Live puts the call on its session's card, matched by the conversation, which is the name of the transcript Live found for the session (the payload names none on a first turn), with "Deny it here, or allow it in its terminal"; the conversation panel and Needs you show the same controls; a call whose session Live does not show gets its own Needs-you row, "Cursor in <folder>". The controls are Deny and Ask in the terminal now, with "Allow it in its terminal: Cursor asks there once this closes, within seconds."

## Rejected alternatives

- **Answering Allow from the dashboard.** The real run showed `allow` changes nothing: Cursor's own gate still asked for `touch`. Only a session Imprint hosts over ACP can be approved from the dashboard (Task T-z9c79).
- **Waiting as long as Claude Code's hook, an hour.** Cursor's prompt waits for the hook, so a long wait would hide the terminal's prompt from the person sitting at it; Claude Code's hook waits beside its dialog instead. 10 s is long enough to see a desktop notice and press Deny, and short enough that the terminal still feels like it asks.
- **Holding every shell call.** `beforeShellExecution` fires for allowlisted and sandboxed commands too; holding those would delay every `ls` by the whole wait and show calls that never ask. Cursor's gate also asks a server classifier in some modes, which a hook cannot reproduce, so the hook leaves Auto-review sessions alone and matches the lists approximately: a miss either shows nothing (as before this record) or holds a call Cursor would have run, for at most 10 s.
- **Returning `ask` after the wait.** It forces Cursor's prompt even for a call Cursor would run by itself; saying nothing lets Cursor decide as it would without Imprint.
- **Telling print mode by the payload or the environment.** Both were identical between a print and an interactive run; Cursor's command line is the only difference found.
- **Keeping the entry on the dashboard while the terminal asks.** Once the hook ends, nothing can refuse the call any more, and Cursor's transcript records no tool results to tell when the terminal answered ([ADR 0276](0276-the-conversation-panel-reads-cursor-cli-sessions-without-tool-results-or-seen-marks.md)); an entry with nothing to press would linger.

## Consequences

- A call Cursor will ask about reaches the terminal's prompt up to 10 s later than without Imprint, while the dashboard can deny it. Ask in the terminal now ends the wait at once.
- Allow is given only in the terminal. After the wait the call leaves the dashboard and Cursor asks there as always.
- The prediction is approximate: a command whose parts Cursor parses differently, a glob rule it reads otherwise, a team or managed policy, or the server classifier can hold a call Cursor would have run (at most 10 s) or show nothing for one it asks about.
- Each held call keeps a Python process for up to 10 s. Through the WSL bridge the process runs on Windows, and Live drops its record once that process is gone.
- On native Windows the hook cannot read Cursor's command line, so a print-mode or `--force` run there that is not Dispatched gets its non-allowlisted calls held 10 s.
- Dispatched Cursor runs are untouched: they carry `IMPRINT_DISPATCH_RUN`, now also through the WSL launcher.

## Invalidation conditions

- If Cursor lets a hook approve a call, or runs a hook beside its prompt as Claude Code does, then the dashboard should offer Allow and wait as long as ADR 0249's hook.
- If Cursor names print mode, Run Everything or its gate's verdict in the payload, then the hook should read those instead of the command line and the lists.
- If a 10 s hold proves too long at the terminal or too short to notice, then the wait should become a setting.
- If ACP-hosted sessions (Task T-z9c79) replace terminal sessions in practice, then this hook can go.

## Validation

- Cursor CLI 2026.11.22, interactive in a pty in WSL, as in Context: event order and payloads for a shell and an MCP call; the prompt appearing only after the hook ended (6 s and 4 s holds); deny reaching the terminal and the agent; `ask` forcing a prompt for an allowlisted `ls`; `allow` leaving `touch` to Cursor's prompt; a 3 s hook timeout stopping a 6 s hook and Cursor asking; sandbox mode running with `sandbox: true` and no prompt; print mode rejecting without a prompt, with the same payload and environment as an interactive run.
- `tests/test_permission_prompts.py` (Linux, Python 3.12), 17 new tests: which calls take part (Dispatched, print, force, yolo, Auto-review, `unrestricted`, sandboxed, allowlisted, deny-listed, partly allowlisted, a project's `cli.json`, other payloads); Cursor's command line read from a `/proc` tree; the redacted record; Deny and terminal accepted, Allow refused; the deny output; the dashboard's Deny reaching the waiting hook and the files gone; Ask in the terminal now ending the wait; the bounded wait; the hook as a process (a Dispatched run and a sandboxed command go on at once, a Deny printed); Live's card matched by the conversation, Needs you's row, and the API refusing Allow.
- `tests/test_wsl_bridge.py`: the launcher's process id becomes the hook's start in the distribution's `/proc`, and anything else is ignored.
- `cmd/setup_cursor_test.go` and `cmd/wsl_test.go`: both hooks with their timeout in `~/.cursor/hooks.json` and a WSL profile, idempotent; the launcher's `WSLENV` and `--client-pid`. `go test ./cmd ./internal/...` passed with Go 1.27.4 on Linux.
- Dashboard: `tsc --noEmit` and ESLint pass; `imprint/ui/tests/live.spec.ts` (Chromium, a fresh build): a Cursor call's card shows no Allow, denies with a reason and sends another to the terminal.
- Not checked: the whole path end to end against the installed Windows runtime through the WSL launcher (the hooks and bridge as changed here are not installed yet), the Cursor app (not the CLI), native Windows and macOS.
