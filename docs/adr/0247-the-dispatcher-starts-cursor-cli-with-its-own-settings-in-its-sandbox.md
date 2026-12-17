---
title: ADR 0247 — The Dispatcher starts Cursor CLI with settings of the run's own, in its sandbox
description: Cursor CLI becomes the third client the Dispatcher starts, in print mode with its sandbox on and the worktree trusted, reading a copy of the person's settings that keeps the allow-list, allows Imprint's tools alone and attributes no commit to the agent, and only where Cursor's own sandbox check passes.
---

- Status: Amended
- Date: 2026-11-28
- Amends: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its "Runners": a third runner, for Cursor CLI, with what a run writes before it starts; its "Available": a client whose sandbox cannot run where it was found is unavailable; and its refused flags: `--approve-mcps` and `--sandbox disabled` for every runner
- Amended by:
  - [ADR 0269](0269-the-dispatcher-starts-cursor-cli-on-macos-where-its-sandbox-runs.md) — its "Sandbox" for macOS: a probe instead of a refusal; and its "What the marker cannot reach": on macOS the marker is read too
  - [ADR 0440](0440-cursor-cli-is-told-from-other-programs-that-take-its-name.md) — its "Command": how Cursor CLI is found when another program holds its names
  - [ADR 0501](0501-a-keeper-ends-what-a-sessions-client-leaves-running.md) — its "Stopping": a keeper finds what a client started outside its process group, with or without the run's marker
- Related: [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (the worktree), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (the CLI refuses Dispatched sessions), [ADR 0052](0052-learn-cursor-conversations-from-their-folder-names.md) (Cursor's conversations are learned from its projects folder)

## Context

[ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) found Cursor CLI eligible (`agent -p`, its allow-list, `--sandbox enabled`) and shipped no runner until a device could test it. On 2026-11-28 Cursor CLI 2026.11.22-e9042b2 was installed in Ubuntu-26.04 on the owner's device: the runtime runs on Windows, the projects live in that distribution, and its kernel (6.18.58.1) reports Landlock ABI 7. ADR 0235 (Task T-dbsxf) connects Cursor CLI there to Imprint through `~/.cursor/mcp.json`.

The installer puts two links on the login shell's PATH, `~/.local/bin/agent` and `~/.local/bin/cursor-agent`, into `~/.local/share/cursor-agent/versions/<version>/`. The person's `~/.cursor/cli-config.json` there has `approvalMode: allowlist` with `Shell(ls)` allowed, `sandbox.mode: disabled` and `attribution.attributeCommitsToAgent: true`. The person's standing rule allows no co-author lines or other attribution in commits.

What its print mode does, from its bundled code and from real runs in throwaway repositories (Validation):

- **Settings.** `CURSOR_CONFIG_DIR` moves `cli-config.json`: permissions, `approvalMode`, the sandbox and attribution. It does not move the user `mcp.json` (always `~/.cursor/mcp.json`), the sign-in (`~/.config/cursor/auth.json`) or the per-folder state and transcripts (`~/.cursor/projects/<folder>/`). A file missing keys is completed with defaults and keeps the keys it has. `approvalMode: unrestricted` is Cursor's Run Everything. A repository's `.cursor/cli.json` may set `permissions` and nothing else.
- **Trust.** Print mode exits with "Workspace Trust Required" in a folder it has not trusted, unless given `--trust`, `--yolo` or `-f`. Each Dispatcher worktree is a new folder.
- **MCP servers.** Servers in a repository's `.cursor/mcp.json` need an approval recorded for that folder: `agent mcp list` in a fresh worktree showed `other: not loaded (needs approval)`. Servers in the user `mcp.json` need none: `imprint: ready`. `--approve-mcps` approves every server. Print mode refuses an MCP tool call unless the allow-list names it ("User rejected MCP: imprint-status") or `--force` is given.
- **Sandbox.** With `--sandbox enabled` (Landlock `fully_enforced`), edits and `git commit` work in a git worktree whose git folder is outside it. Writes outside the workspace are refused, both from the shell ("Permission denied") and from the edit tool, and so is an allow-listed shell command. `/tmp` stays writable. Where its helper reports no sandbox, `--sandbox enabled` exits with "Sandbox mode is enabled but not available on this system": it fails closed. The helper `cursorsandbox` sits beside the real binary, and `cursorsandbox --policy <file> --preflight-only -- /bin/true` exits 0 where it can confine a command and 2 where it cannot.
- **Attribution.** With `attributeCommitsToAgent` on, a session committed with `--trailer "Co-authored-by: Cursor <cursoragent@cursor.com>"`. With it off, it added nothing.
- **Environment.** Shell commands get the session's environment, `IMPRINT_*` and `WSLENV` included. MCP servers are started with only `USER`, `HOME`, `LOGNAME`, `TERM`, `PATH`, `SHELL`, `NODE_DISABLE_COMPILE_CACHE` and `PWD`.
- **Output.** The prompt can come in on stdin. `--output-format stream-json` writes `assistant` and `result` events in the shape Claude Code uses, so the Dispatcher's log reading takes them as they are.

## Decision

**Command.** Cursor CLI is found as `cursor-agent`, then `agent`, on PATH or the login shell's PATH in a WSL distribution, or at `dispatch.cursor.command`. A run starts it as `cursor-agent -p --output-format stream-json --sandbox enabled --trust`, with the prompt on stdin. Its `--help` must list `--print`, `--output-format`, `stream-json`, `--sandbox` and `--trust`. It comes after Claude Code and Codex in the default order.

**Settings of the run's own.** Before the client starts, the Dispatcher writes `data/dispatch/<run>.client/cli-config.json` and points `CURSOR_CONFIG_DIR` at it (a `/mnt/…` path for a project in WSL, carried in `WSLENV`). It holds the person's own settings, read from where Cursor reads them, so their model and their allow and deny lists still apply. Four things are set whatever the person's file says:

- `approvalMode` is `allowlist`;
- `sandbox.mode` is `enabled`;
- `attribution.attributeCommitsToAgent` and `attributePRsToAgent` are `false`;
- `Mcp(imprint:*)` is added to the allow-list.

The person's own `cli-config.json` is never written. The folder goes when the run ends.

**Imprint alone.** Imprint is reached through the person's user `mcp.json`, which needs no approval. The client counts as connected when `mcpServers.imprint` is in `~/.cursor/mcp.json`, here or in the distribution. A repository's servers stay unapproved, because a new worktree has no approvals and `--approve-mcps` is never passed. Imprint's tools run because the run's allow-list names them.

**Sandbox.** Cursor CLI is available only where its own check passes. The Dispatcher runs it where the client runs: `cursorsandbox --preflight-only`, found beside the binary the PATH entry links to, with a policy read from stdin. Exit 2 shows on the Board's strip as "its sandbox cannot run here (on Linux it needs Landlock in the kernel)", with the helper's message. On macOS and Windows, where it has not been tried, the strip says so and the Dispatcher does not start it.

**Refused for every runner.** `--approve-mcps`, `--sandbox disabled` and `--sandbox=disabled` join `--force`, `-f` and `--yolo`. No runner passes `-w`/`--worktree`: the session works in the Dispatcher's worktree ([ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md)).

**Prompt note.** The prompt tells the session that its shell writes only in its worktree, the repository's git folder and `/tmp`. It also tells it to commit with the person's identity alone, with no co-author trailer or mention of Cursor.

**Stopping.** A stop also ends every process whose environment carries the run's `IMPRINT_DISPATCH_RUN`, whatever its process group. Cursor CLI runs each shell command in a session of its own (its sandboxed `bash`, two `cursorsandbox` processes and the command). Those survive the client's process group, which is all a stop signalled before, and are re-parented to init. The run's marker is the one thing they keep. This holds for every client:

- **In a WSL distribution**, `wsl.kill` and `wsl.group_alive` find the marked processes from `/proc/*/environ`.
- **On a Linux runtime**, the Dispatcher finds them the same way, both when it stops a session and once a session has ended.

Imprint's own processes that are meant to outlive a session are started without the marker. These are the Stop hook's learner ([ADR 0077](0077-stop-hook-hands-turns-to-one-waiting-learner.md)) and the Qdrant daemon a session's server starts when none runs ([ADR 0063](0063-auto-spawned-local-qdrant-server.md)). Both inherit the session's environment and run in sessions of their own. Without this, a run's end would end the learner before it learns the conversation, and would end the daemon every client shares.

`--auto-review` is not passed.

## Rejected alternatives

- **`--approve-mcps`.** It approves every MCP server, those a repository's `.cursor/mcp.json` names included: Cursor replaces its approval check with one that always passes. The throwaway repository's own server stayed "not loaded (needs approval)" without it, and was never started.
- **`--force` or `--yolo`.** Run Everything: every tool call and every MCP tool runs without the allow-list. Imprint's tools need only `Mcp(imprint:*)`, which the run's settings give.
- **Editing the person's `~/.cursor/cli-config.json`**, to turn attribution off and allow Imprint's tools. The person's file is theirs, and the Task forbade editing it without asking. A run's own copy does both for that run only. In this session, the client's safety check also refused writing the person's `~/.cursor/mcp.json`.
- **Showing Cursor CLI unavailable while attribution is on.** Not needed: the run's settings switch it off for the run, shown by a control run with it on (a trailer) and runs with it off (none).
- **`agent mcp enable imprint` in each worktree before the run.** User-level servers need no approval: Imprint was `ready` in a new, untrusted worktree.
- **A `.cursor/cli.json` in the worktree** for the allow-list. It would be a file in the person's checkout that a commit could take in, and it can set permissions only, not attribution.
- **`--add-dir <git folder>`**, as Codex needs `writable_roots`. A commit worked without it in a worktree whose git folder is outside it.
- **`--auto-review`.** A server classifier that runs the calls it finds safe and asks about the rest. The sandbox and the allow-list already let a session edit, run commands and commit. In print mode a question cannot be answered, so the classifier could only widen what runs.
- **The prompt as an argument.** It would go through `wsl.exe`'s Windows command line. Cursor reads stdin as the other clients do.
- **Cursor's `-w`/`--worktree`.** Its worktrees go under `~/.cursor/worktrees`, outside the Dispatcher's branch and cleanup.
- **A gentler stop: SIGTERM to the client alone, so it ends its shells itself.** Ten seconds later the client, its sandboxed shell and its worker server were all still running.
- **Cursor's `local-worker kill` in the worktree after each run.** The worker server Cursor starts for a repository stayed inside the client's process group in every run the Dispatcher's launch started, and ended with it. After a stop, `local-worker kill` found nothing left to end.

## Consequences

- The Dispatcher can start three clients. A Task assigned to `cursor` goes to Cursor CLI.
- **Repository configuration.** Trusting the worktree lets Cursor use the repository's own Cursor configuration, such as its rules and the allow entries of its `.cursor/cli.json`. Its MCP servers still need approval. Claude Code's print mode skips its trust question the same way. Shell commands stay confined by the sandbox, allow-listed ones included.
- **`/tmp`.** The sandbox lets a session write in `/tmp`, as Codex's workspace-write sandbox does.
- **MCP servers' environment.** Cursor starts them with a reduced environment. On the owner's setup, Imprint's server is a Windows process started through WSL interop. Its Windows environment comes from the `wsl.exe` that started the session, so `IMPRINT_WORKSPACE` and `IMPRINT_DISPATCH_RUN` still reach it. On a native Linux runtime they would not: the session passes the workspace on each call, as its prompt says, and the Board's history marks its session Dispatched once it takes the claim over. Forwarding them through `${env:…}` in Imprint's Cursor entry is Task T-kh600.
- **What stays and what goes.** The chat's resume store, which Cursor keeps in the settings folder, goes with the run. Its transcript stays in `~/.cursor/projects/<folder>/agent-transcripts`, where learning reads it. Each worktree leaves Cursor's own small per-folder state there.
- **Live view.** Live shows a Cursor session without what its transcript says, since it reads Claude Code's and Codex's transcripts only.
- **What the marker cannot reach.** A process that clears its environment, or that hides it from `/proc` as Cursor's worker server does, is found only through its process group. On macOS and Windows, stopping ends the process group only, as before.
- **What the marker reaches too far.** A long-lived process a session starts carries the marker unless it is started without it, as the learner and the Qdrant daemon are. The dashboard server, if a session started it with `imprint ui start`, would end with the run. The Dispatcher runs inside that server, so it is already running whenever a session starts.
- **Two stray worker servers.** During the experiments, two Cursor worker servers ran outside any client's group and outlived their runs. Where they came from was not found, and `local-worker kill` reached only one of them.

## Invalidation conditions

- If Cursor CLI stops reading `CURSOR_CONFIG_DIR`, or reads approval mode, attribution or permissions from somewhere else, a run would use the person's own settings. Then stop dispatching Cursor CLI until the runner sets them another way.
- If a fresh folder runs in print mode without `--trust`, drop `--trust`.
- If user-level MCP servers come to need approval in print mode, approve Imprint alone before the session (`agent mcp enable imprint` in the worktree).
- If a Dispatched Cursor session writes outside its worktree, the repository's git folder and `/tmp`, stop dispatching Cursor CLI until a new record decides (ADR 0222).
- If its sandbox is tried on macOS or Windows, allow Cursor CLI there.
- If Cursor's MCP servers come to receive the session's environment, or Imprint's Cursor entry forwards it, drop the native-runtime gap above.
- If a Cursor worker server is seen outliving a run the Dispatcher stopped, end it after each run (`cursor-agent local-worker kill` in the worktree), or start the client in a cgroup the stop removes.

## Validation

**Real runs.** These ran on 2026-11-28 on the owner's device, with Cursor CLI 2026.11.22-e9042b2 in Ubuntu-26.04. Cursor was started directly with the runner's command line, not through the Dispatcher. Each ran in a throwaway repository and a worktree of it, with a run settings folder built as above.

- Imprint's entry was in a throwaway `HOME`, because this session's safety check refused writing the person's `~/.cursor/mcp.json`. `XDG_CONFIG_HOME` kept the sign-in, and `GIT_CONFIG_GLOBAL` kept the person's git identity.
- The person's `cli-config.json` had the same checksum before and after.

What the runs showed:

1. Without `--trust`: exit 1, "Workspace Trust Required".
2. With it: the prompt was read from stdin.
3. The shell had `IMPRINT_WORKSPACE`, `IMPRINT_DISPATCH_RUN` and `WSLENV`, with `CURSOR_SANDBOX_LANDLOCK_STATUS=fully_enforced`. Imprint's `device_context` reported the session's workspace as set by `IMPRINT_WORKSPACE`.
4. The session edited a file and committed it as the person, with no trailer. The repository's own `.cursor/mcp.json` server was never started.
5. With the repository outside `/tmp`, the session committed from the worktree into the repository's git folder. Writes beside the worktree were refused from the shell and from the edit tool.
6. Control run with attribution on: the commit carried `Co-authored-by: Cursor <cursoragent@cursor.com>`.
7. Through a fake helper that reports no sandbox: exit 1, "Sandbox mode is enabled but not available on this system".
8. Settings folder on the Windows drive (`/mnt/c/…`), without `Mcp(imprint:*)` and with `Shell(touch)` allowed:
   - Imprint's `status` was refused;
   - an allow-listed `touch` outside the worktree was refused by the sandbox;
   - Cursor read and wrote the folder.
9. `ps` on the Imprint server the session started showed the reduced environment above. A Windows `cmd.exe` started with that environment still saw `IMPRINT_DISPATCH_RUN` from the `wsl.exe` that started the session.
10. `cursorsandbox --preflight-only` with the runner's policy on stdin: exit 0.
11. **Stopping, through the Dispatcher's own launch and stop code.** Started with `wsl.launch`, from inside the distribution through `wsl.exe` as the Windows runtime does, with the run's settings folder on the Windows drive and the run's marker set.
    - Before the fix, `wsl.kill` ended the client's group (the client, Imprint's server, the worker server) in 0.6 s. The sandboxed `bash`, two `cursorsandbox` processes and `sleep 300` kept running in their own session.
    - After the fix, with all of them running, `dispatched.kill` ended everything in 1.8 s, within the 3-second stop grace. No marked process was left, and no Cursor process was left anywhere.

**Tests.**

- `tests/test_dispatch_run.py`: the command line, and `--approve-mcps`, `--sandbox disabled` and `--sandbox=disabled` refused for every runner.
- `tests/test_dispatch_clients.py`:
  - finding Cursor CLI by either name on PATH, in WSL and at its setting;
  - its connection check here and in WSL;
  - refusing it for missing flags, a missing connection, a sandbox that cannot run (faked probe), a missing helper and an untried system;
  - the probe script against a fake helper;
  - the run's settings;
  - routing a Task assigned to `cursor`;
  - a fake Cursor session that takes the claim over and reaches Review, and one that fails with its last message in the comment.
- `tests/test_dispatch_wsl.py`:
  - the settings folder's Linux path carried into the distribution;
  - the distribution's stop script, run with this system's `sh`, ending a marked process in a session of its own and sparing another run's.
- `tests/test_dispatch_run.py`: on Linux, a child a session starts in a session of its own ends with the session, whether it is stopped or ends by itself.
- `tests/test_hooks.py` and `tests/test_qdrant_security.py`: the learner and the Qdrant daemon are started without the run's marker, and the learner keeps the session's workspace.

**Dispatcher-driven run (2026-11-30).** The Dispatcher started Cursor CLI 2026.11.22-e9042b2 in Ubuntu-26.04 for Board Task T-gep6e (runtime on Windows, project in that distribution, run id `1517c0f35f1b`). The session took the claim over with the Dispatcher's token, merged the base into its Task branch and committed as the person alone (Alexandru Leca; no Cursor co-author trailer). Observed in that session:

- `IMPRINT_DISPATCH_RUN` and `IMPRINT_WORKSPACE` in the shell; `CURSOR_CONFIG_DIR` on the Windows data drive with `attribution.attributeCommitsToAgent` / `attributePRsToAgent` false while the person's `~/.cursor/cli-config.json` still has them true; `CURSOR_SANDBOX_LANDLOCK_STATUS=fully_enforced`.
- A write under `/home/alexa` outside the worktree was refused (`Permission denied`); the worktree and `/tmp` stayed writable.
- Imprint's MCP tools answered (claim, checkpoint, comment), with the user `~/.cursor/mcp.json` enrolled for Cursor in the distribution.
- The CLI's refuse helper, with this session's `IMPRINT_DISPATCH_RUN` set, raises `PermissionError`: `` `imprint tasks dispatch on` is refused inside a Dispatched session `` (ADR 0229). Launching the Windows `imprint.exe` (or `cmd.exe` / `powershell.exe`) from the sandboxed Cursor session fails at WSL interop (`UtilConnectUnix`) before that helper runs, so the refusal was checked through the same code path the CLI uses, not by finishing the shell command.

**Not run.**

- A person-driven `imprint tasks dispatch stop` of a live Cursor session on this device after the 2026-11-28 stop check through `wsl.launch` + `dispatched.kill` (1.8 s). A Dispatched session cannot stop itself and finish the Task.
- A `--minutes 1` Dispatcher failure whose Board comment carries the last stream-json message from a real Cursor log (covered by the fake Cursor session test).
- Cursor CLI on macOS and native Windows.
