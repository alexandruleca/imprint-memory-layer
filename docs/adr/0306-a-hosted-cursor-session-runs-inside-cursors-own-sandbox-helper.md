---
title: ADR 0306 — A hosted Cursor session runs inside Cursor's own sandbox helper
description: Imprint starts a hosted session's whole cursor-agent acp process under the cursorsandbox helper that ships beside Cursor's binary, so its writes stay in the project, /tmp and Cursor's own folders whatever Cursor's allowlist lets run; reads and the network stay open; where the helper cannot confine it, the session runs as today and says why.
---

- Status: Proposed
- Date: 2026-12-01
- Scope: design for the person to agree (Task T-2v0wr); nothing is implemented on its authority. The facts below were observed in WSL (Ubuntu 26.04) with Cursor CLI 2026.12.01-2cce722; macOS was not tried.
- Amends: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — its "No sandbox": a hosted session is confined where Cursor's helper runs, and its notice says which
- Related: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) and [ADR 0269](0269-the-dispatcher-starts-cursor-cli-on-macos-where-its-sandbox-runs.md) (the Dispatcher's Cursor runs in Cursor's sandbox and probes the same helper), [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md) (Allow always), [ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md) (a session from a Task claims it with Imprint's tools), [ADR 0264](0264-cursors-imprint-entry-forwards-the-sessions-workspace-and-dispatcher-run.md) (Cursor's Imprint entry), Task T-ew8n2 (which local processes may act for the person on the dashboard API), design T-pwc9q decision 13, Feature T-ner81

## Context

A hosted session runs `cursor-agent acp` with no sandbox ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)): in ACP mode Cursor ignores `--sandbox enabled` and its config file's sandbox setting. The only guard is Cursor's allowlist; a command on it, or one the person allows, can write anywhere the person can. The person asked for Imprint to confine the process itself (T-pwc9q decision 13; T-2v0wr, 2026-12-01).

Observed on 2026-12-01 in WSL:

- **Cursor ships its sandbox as a separate helper.** `cursorsandbox` sits beside the real binary (the helper [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)'s probe already runs with `--preflight-only`). `cursorsandbox --policy <file> -- <command…>` execs the command confined and passes its standard input and output through as they come. It deletes the policy file once read. Its file takes `{"sandbox": {"type": "workspace_readwrite", "cwd", "networkAccess", "additionalReadwritePaths", …}}` (the field names are in the helper's binary: `readBoundary`, `hardcodedReadPaths`, `additionalReadonlyPaths`, `disableTmpWrite`, `blockGitWrites`, `ignoreMapping`).
- **What it allows.** Writes in `cwd`, in `/tmp` and in the added paths. Elsewhere a write fails with "Permission denied", in `~` too. Reads are not limited (`readBoundary` `system`). Without `networkAccess` no socket opens at all; with it, everything does, loopback included: Qdrant on 127.0.0.1:6333 answered. Paths given as read-only inside a writable folder are mounted read-only: a write fails with "Read-only file system" and a rename over them with "Device or resource busy" (tried through `cursor-agent sandbox run --readonly-paths`, which builds the same policy).
- **WSL interop is closed inside it.** `cmd.exe` failed to start ("UtilBindVsockAnyPort: socket failed", or "UtilConnectUnix: connect failed" with the network on). No Windows program runs, so none escapes the confinement. That includes Imprint's own Cursor entry on a Windows runtime, `~/.cursor/imprint-wsl`, which runs the Windows `python.exe`.
- **A real hosted session works inside it.** `cursorsandbox --policy P -- cursor-agent --model auto acp`, with the project as `cwd`, `networkAccess` on and `~/.cursor` and `~/.config/cursor` writable, was driven over ACP: `initialize`, `session/new`, one prompt. The command `sh -c 'echo inside > probe-in.txt; echo outside > ~/2v0wr-probe/outside/probe-out.txt'` asked for permission and was answered Allow once. It wrote `probe-in.txt` and failed on the second file with "Permission denied", exit code 2, although the person allowed it.
- **Cursor writes outside the project during a session.** In `~/.cursor`: `acp-sessions/<id>/` (its store), `cli-config.json` (caches, and Allow always), `statsig-cache.json`, `projects/<p>/` (`worker.log`, `repo.json`), plugin and skill manifests. Sign-in is under `~/.config/cursor`.
- **Cursor's ACP agent takes MCP servers over HTTP.** Its `initialize` answer has `mcpCapabilities: {"http": true, "sse": true}`. Imprint has no HTTP MCP endpoint today.
- `cursor-agent sandbox run` prints the command's output only when it ends, so it cannot carry the JSON-RPC stream.

## Decision

Proposed, for the person to agree:

**The whole process runs under Cursor's helper.** Imprint starts `<the helper beside the real binary> --policy <file> -- <binary> [--model <id>] acp`. The policy is written fresh for each start, where the process runs (inside the distribution for a WSL project), and the helper removes it. The command after `--` is still checked by `runners.check`. Everything the agent starts inherits the confinement: Cursor's worker-server, its language server, the shell commands it runs and the MCP servers of `~/.cursor/mcp.json`.

**What a confined session may reach, on Linux, in WSL and on macOS:**

| | Reaches | Does not reach |
| --- | --- | --- |
| Writes | the project folder; `/tmp`; `~/.cursor` and Cursor's sign-in folder (`~/.config/cursor`, or `$XDG_CONFIG_HOME/cursor`) | everything else the person can write; inside `~/.cursor`, the existing `mcp.json`, `hooks.json`, `rules/`, `skills/`, `agents/`, `commands/` and Imprint's launcher, held read-only so that no confined command can change what the person's unconfined sessions run |
| Reads | everything the person can read, as in Cursor's own sandbox | — |
| Network | everything, loopback included: Cursor's model API is remote | — (the dashboard API's acting routes are T-ew8n2's) |
| Processes | Linux programs the person may run | Windows programs, through WSL interop |

**Checked at each start.** The helper's `--preflight-only` runs with the session's own policy. Then the helper runs one write with that policy into a path that must stay closed: a canary file in the person's home. The session is confined only when the preflight passes and the canary write fails. This catches a Cursor release that reads the file differently and would otherwise confine less while Imprint said "confined".

**Where the helper cannot confine** (no helper beside the binary, a preflight that fails on a kernel without Landlock or a refused Seatbelt profile, or a canary that was written), the session starts as today, unconfined. Its notice names the reason. Native Windows still hosts nothing.

**The notice says which.** A confined session: "Confined: writes only in this project, /tmp and Cursor's folders; reads and network are open. Commands outside your allowlist ask you." An unconfined one: "No sandbox (<reason>): commands outside your allowlist ask you." The session's metadata records `confined` and the reason, for Live and History.

**Allow always stays.** It writes Cursor's global allowlist, which the person's unconfined terminal sessions also use; the confinement does not change what it means there ([ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)).

**Imprint's tools in a confined session: the person's choice (T-2v0wr's Question).** Inside the helper, Imprint's configured server cannot start on a Windows runtime, because interop is closed. On native Linux and macOS it starts, but it cannot write Imprint's data folder. A session from a Task needs those tools to claim the Task ([ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)). The proposal, recommended: the dashboard serves Imprint's MCP tools to each confined session over loopback HTTP, at an address with a token only that session holds, passed in `session/new`. The tools then run in Imprint's server as they do for every client, outside the confinement, and the configured entry exits when it sees `IMPRINT_HOSTED_SESSION`, so Imprint does not run twice.

## Rejected alternatives

- **Cursor's own `--sandbox enabled`.** It has no effect in ACP mode ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md); Cursor's permission providers report `insecure_none`).
- **`cursor-agent sandbox run -- cursor-agent acp`.** Observed: it prints the command's output only when the command ends, under a heading, so no ACP message reaches Imprint while the session runs.
- **No network.** Observed: without `networkAccess` the helper refuses every socket. Cursor's model API is remote, so the session could not work.
- **Only `~/.cursor/acp-sessions` writable.** Observed: Cursor also writes `cli-config.json`, `statsig-cache.json`, `projects/<p>/` and plugin and skill manifests in `~/.cursor`. `cli-config.json` is also where Allow always writes. Holding the few files that steer other sessions read-only, inside a writable `~/.cursor`, keeps Cursor working and closes that way out.

## Consequences

- A command the person allows, or one on the allowlist, can no longer write outside the project, `/tmp` and Cursor's folders, nor start a Windows program from WSL.
- Not covered: reads and the network. A confined command can read the person's files (`~/.ssh` included) and send them anywhere, as in Cursor's own sandbox. It can also reach the dashboard API on loopback; what that API lets a local process do is T-ew8n2's.
- `/tmp` is shared with the person's other processes; Cursor's own sandbox allows it too.
- The confinement depends on a helper Cursor ships but does not document. The canary check makes a changed format fall back to "No sandbox (…)", never to a false "Confined".
- The helper protects every `.git/config` under its writable folders by mounting it read-only. One such file that vanished between its search and the mount (another process's test in `/tmp`) failed a start once, "Failed to mount … read-only: No such file or directory"; a start that fails so is retried once.
- macOS runs the same helper over Seatbelt; it was not tried.

## Invalidation conditions

- If Cursor's ACP mode starts honouring `--sandbox enabled`, then hosted sessions use it, as Dispatched ones do, and this record is superseded.
- If Cursor stops shipping `cursorsandbox` beside its binary, or changes its policy file so that the canary check fails, then sessions run unconfined with the notice until this is revisited.
- If a confined command writes outside the reachable paths, or starts a Windows program, then sessions are no longer called confined until the cause is fixed.
- If the person decides that reads or the network must be limited too, then a confinement of Imprint's own (bubblewrap, Landlock) is designed, since Cursor's helper offers no read limit short of its `workspace` boundary.

## Validation

- Observed in WSL, 2026-12-01, Cursor CLI 2026.12.01-2cce722, the facts in Context, among them a real `cursor-agent acp` session inside the helper whose allowed command failed to write outside the project.
- Not yet implemented: no tests, and no run through Imprint's hosted sessions.
