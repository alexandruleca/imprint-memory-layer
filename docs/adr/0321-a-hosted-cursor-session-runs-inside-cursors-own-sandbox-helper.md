---
title: ADR 0321 — A hosted Cursor session runs inside Cursor's own sandbox helper
description: Imprint starts a hosted session's whole cursor-agent acp process under the cursorsandbox helper that ships beside Cursor's binary, so its writes stay in the project, /tmp and Cursor's own folders whatever Cursor's allowlist lets run; reads and the network stay open; a session started from a Task, which needs Imprint's tools, and a place where the helper cannot confine run as before, and the notice says why.
---

- Status: Accepted
- Date: 2026-12-02
- Scope: Linux and WSL, observed with Cursor CLI 2026.12.01-2cce722 and 2026.12.02-5c6ebdc. macOS runs the same helper over Seatbelt and the same code path, but was not tried.
- Amends: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — its "No sandbox": a hosted session is confined where Cursor's helper runs, and its notice says whether it is
- Related: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) and [ADR 0269](0269-the-dispatcher-starts-cursor-cli-on-macos-where-its-sandbox-runs.md) (the Dispatcher's Cursor runs in Cursor's sandbox and probes the same helper), [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md) (Allow always), [ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md) (a session from a Task claims it with Imprint's tools), [ADR 0264](0264-cursors-imprint-entry-forwards-the-sessions-workspace-and-dispatcher-run.md) (Cursor's Imprint entry), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (what a local process may do on the dashboard API), design T-pwc9q decision 13, Feature T-ner81

## Context

A hosted session runs `cursor-agent acp` with no sandbox ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)): in ACP mode Cursor ignores `--sandbox enabled` and its config file's sandbox setting. The only guard is Cursor's allowlist; a command on it, or one the person allows, can write anywhere the person can. The person asked for Imprint to confine the process itself (T-pwc9q decision 13; T-2v0wr, 2026-12-01).

Observed on 2026-12-01 and 2026-12-02 in WSL (Ubuntu 26.04):

- **Cursor ships its sandbox as a separate helper.** `cursorsandbox` sits beside the real binary (the helper [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)'s probe already runs with `--preflight-only`). `cursorsandbox --policy <file> -- <command…>` runs the command confined and passes its standard input and output through as they come. It deletes the policy file once read. Its file takes `{"sandbox": {"type": "workspace_readwrite", "cwd", "networkAccess", "additionalReadwritePaths", "additionalReadonlyPaths", …}}`. `additionalReadonlyPaths` is a map from a root folder to paths under it, `{"<root>": ["<relative path>", …]}`: a list fails with "expected a map", and a map to absolute paths parses but protects nothing.
- **What it allows.** Writes in `cwd`, in `/tmp` and in the added paths. Elsewhere a write fails with "Permission denied", in `~` too. Reads are not limited. Without `networkAccess` no socket opens at all; with it, everything does, loopback included. A read-only path that exists refuses writes with "Read-only file system"; one that does not exist yet is not protected and can be created.
- **WSL interop is closed inside it.** `cmd.exe` failed to start ("UtilBindVsockAnyPort: socket failed", or "UtilConnectUnix: connect failed" with the network on). No Windows program runs, so none escapes the confinement. That includes Imprint's own Cursor entry on a Windows runtime, `~/.cursor/imprint-wsl`, which runs the Windows `python.exe`. Natively, Imprint's server would start inside, but could not write Imprint's data folder.
- **Cursor writes outside the project during a session.** In `~/.cursor`: `acp-sessions/<id>/` (its store), `cli-config.json` (caches, and Allow always), `statsig-cache.json`, `projects/<p>/` (`worker.log`, `repo.json`), plugin and skill manifests. Sign-in is under `~/.config/cursor`.
- **Cursor's ACP agent takes MCP servers over HTTP.** Its `initialize` answer has `mcpCapabilities: {"http": true, "sse": true}`. Imprint has no HTTP MCP endpoint.
- `cursor-agent sandbox run` prints the command's output only when it ends, so it cannot carry the JSON-RPC stream.

The person chose, on 2026-12-02, that a session where confinement is unavailable runs with a notice rather than being refused, and then asked for the best recommendation to be made and built. The open question was how a confined session reaches Imprint's tools.

## Decision

**An ordinary hosted session runs entirely under Cursor's helper.** Imprint starts `sh -c <launch> <binary> <policy> <binary> [--model <id>] acp`. The launch script writes the policy to a fresh temporary file where the process runs (inside the distribution for a WSL project) and execs the helper beside the real binary (`readlink -f`) with that file. The command after `--` is still checked by `runners.check` first. Everything the agent starts inherits the confinement: Cursor's worker-server, its language server, the shell commands it runs and the MCP servers of `~/.cursor/mcp.json`. The code is `imprint/hosted/confine.py`.

**What a confined session may reach, on Linux, in WSL and on macOS:**

| | Reaches | Does not reach |
| --- | --- | --- |
| Writes | the project folder; `/tmp`; `~/.cursor` and Cursor's sign-in folder (`~/.config/cursor`, or `$XDG_CONFIG_HOME/cursor` natively) | everything else the person can write; inside `~/.cursor`, `mcp.json`, `hooks.json`, `rules/`, `skills/`, `agents/`, `commands/` and Imprint's launcher `imprint-wsl` are held read-only, so no confined command changes what the person's unconfined sessions run |
| Reads | everything the person can read, as in Cursor's own sandbox | — |
| Network | everything, loopback included: Cursor's model API is remote | — |
| Processes | Linux programs the person may run | Windows programs, through WSL interop |
| Imprint's tools | — | Imprint's configured server does not run inside: from WSL it is a Windows program, and natively it cannot write Imprint's data folder |

**Checked at each start.** Imprint runs the helper's preflight with the session's policy in the environment where the session will run.
The check then creates and removes a canary file in the person's home folder to establish that the write can succeed before confinement.
Inside the helper, the same write must fail and a marker in `/tmp` must succeed.
If the canary cannot be created and removed before confinement, the session starts unconfined with a notice explaining why.
A canary that was written inside the helper is removed.

**A session from a Task is not confined.** "Work on this in Cursor" ([ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)) starts a session that must claim its Task with Imprint's tools, which do not run inside. It starts as before, unconfined.

**Where the helper cannot confine** (no helper beside the binary, a preflight that fails on a kernel without Landlock or a refused Seatbelt profile, a canary that was written, a check that could not run), the session starts as before, unconfined (the person's choice, 2026-12-02). Native Windows still hosts nothing.

**The notice says which.** A confined session: "Confined: writes only in this project, /tmp and Cursor's folders; reads and the network are open, and Imprint's tools do not run inside. Commands outside your allowlist ask you". An unconfined one: "No sandbox (<reason>): commands outside your allowlist ask you". The session's view and its saved metadata carry `sandbox` (whether it is confined), `sandbox_reason` and `notice`, so the panel and History show it after the session ends. The start form says "Confined where Cursor's sandbox runs: …", since whether a session is confined is known only once it starts.

**Allow always stays.** It writes Cursor's global allowlist, which the person's unconfined terminal sessions also use; the confinement does not change what it means there ([ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md)).

## Rejected alternatives

- **Cursor's own `--sandbox enabled`.** It has no effect in ACP mode ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md); Cursor's permission providers report `insecure_none`).
- **`cursor-agent sandbox run -- cursor-agent acp`.** Observed: it prints the command's output only when the command ends, under a heading, so no ACP message reaches Imprint while the session runs.
- **No network.** Observed: without `networkAccess` the helper refuses every socket. Cursor's model API is remote, so the session could not work.
- **Only `~/.cursor/acp-sessions` writable.** Observed: Cursor also writes `cli-config.json`, `statsig-cache.json`, `projects/<p>/` and plugin and skill manifests in `~/.cursor`. `cli-config.json` is also where Allow always writes. Holding the few files that steer other sessions read-only, inside a writable `~/.cursor`, keeps Cursor working and closes that way out.
- **Imprint's tools served to each confined session over loopback HTTP, with a token per session, now.** This was the first recommendation (T-2v0wr, 2026-12-01) and is the better end state: every session confined, Task sessions included, with Imprint's tools. It was not built in this change. It is a new way for a process to call Imprint's tools, a security decision of its own beside [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)'s boundary. On a Windows runtime it works only when WSL reaches Windows' loopback: this device's WSL uses mirrored networking, but WSL's default NAT mode does not reach it. It is Task T-g6hh8, and it would change only which sessions this record confines, not how.
- **Imprint's data folder writable inside the confinement**, so that Imprint's server runs inside natively. A confined command could then rewrite Imprint's settings (`dispatch.cursor.command`, for one), which Imprint runs unconfined. That is an escape, and on a Windows runtime it would not help, because interop stays closed.
- **WSL's interop socket opened inside the confinement**, so that `imprint-wsl` starts. Any confined command could then start Windows programs, which run outside the confinement.
- **A session from a Task confined without Imprint's tools.** It could not claim its Task ([ADR 0297](0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)), so "Work on this in Cursor" would fail every time.
- **Refusing a session where confinement is unavailable.** The person chose to run with the notice instead (2026-12-02).

## Consequences

- A command the person allows, or one on the allowlist, can no longer write outside the project, `/tmp` and Cursor's folders, nor start a Windows program from WSL, in an ordinary hosted session.
- An ordinary hosted session has no Imprint tools: the `imprint` entry of `~/.cursor/mcp.json` cannot start inside, or, natively, cannot write.
- A session from a Task stays unconfined until Imprint's tools reach a confined session another way.
- Not covered: reads and the network. A confined command can read the person's files (`~/.ssh` included) and send them anywhere, as in Cursor's own sandbox. On the dashboard API it can do what any local process can ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).
- Steering files that do not exist yet in `~/.cursor` are not protected: a confined command can create a `hooks.json` or `rules/` the person does not have. Imprint's own entry makes `mcp.json` exist wherever Imprint is connected to Cursor.
- `/tmp` is shared with the person's other processes; Cursor's own sandbox allows it too.
- The confinement depends on a helper Cursor ships but does not document. The canary check detects whether the helper blocks the test write, including when a policy format change leaves that write allowed.
- Each start runs the helper twice more: 0.09 s inside WSL (measured 2026-12-02), plus one more `wsl.exe` call on a Windows runtime.
- The helper protects every `.git/config` under its writable folders by mounting it read-only. One such file that vanished between its search and the mount (another process's test in `/tmp`) failed a start once with "Failed to mount … read-only: No such file or directory". Such a start ends with Cursor's error, and starting again works.

## Invalidation conditions

- If Cursor's ACP mode starts honouring `--sandbox enabled`, then hosted sessions use it, as Dispatched ones do, and this record is superseded.
- If Cursor stops shipping `cursorsandbox` beside its binary, or changes its policy file so that the canary check fails, then sessions run unconfined with the notice until this is revisited.
- If a confined command writes outside the reachable paths, or starts a Windows program, then sessions are no longer called confined until the cause is fixed.
- If Imprint's tools reach a confined session without running inside it (the per-session HTTP endpoint), then sessions from a Task are confined too, and this record is amended.
- If the person decides that reads or the network must be limited too, then a confinement of Imprint's own (bubblewrap, Landlock) is designed, since Cursor's helper offers no read limit short of its `workspace` boundary.

## Validation

- `tests/test_hosted_confine.py`: the policy, the wrapped command line, the reasons for each failed check, the check and launch scripts run by `sh` against a stand-in helper (confined only when the canary is refused; a written canary removed), and a hosted session started under the stand-in helper that shows and saves "Confined". `tests/test_hosted_sessions.py`: an unconfined session's notice names its reason; a session from a Task is unconfined and says why.
- Run in WSL on 2026-12-02 against the real helper of Cursor CLI 2026.12.02-5c6ebdc: the check confines a project folder, and reports "let a test write outside the project through" when the policy's `cwd` is the home folder.
- A real hosted session through Imprint's own code in WSL on 2026-12-02 (`hosted.start`, real `cursor-agent acp`, the person's `~/.cursor`): its view said "Confined: …"; the agent asked to run `sh -c 'echo inside > probe-in.txt; echo outside > ~/2v0wr-probe/outside/probe-out.txt; echo rc=$?'`, which was answered Allow once; `probe-in.txt` was written in the project and the second write failed with "Permission denied" (`rc=2`).
- Not tried: macOS, and a native Linux runtime's Imprint entry inside the confinement.
