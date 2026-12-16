---
title: ADR 0222 — Only clients with a sandbox or a check of each action are dispatched
description: The Dispatcher starts a client only through a one-shot mode with an OS sandbox or a check of each action and none of its bypass flags, finds the clients available on each device and WSL distro itself, and ships runners for Claude Code and Codex first.
---

- Status: Amended
- Date: 2026-11-27
- Amended by:
  - [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) — its "Runners", "Available" and refused flags: a Cursor CLI runner with settings of the run's own, unavailable where its sandbox cannot run; `--approve-mcps` and `--sandbox disabled` refused for every runner
  - [ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md) — its default client: unassigned Tasks go to the allowed clients in turn, and `dispatch.default_client` becomes the opt-out
  - [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md) — its "Runners" and refused flags: on Linux and in WSL the Codex command line turns on Codex's network proxy with a profile that allows loopback alone, where the binary that starts, asked in its worktree as each run starts, is a Linux program that still has the proxy; Codex settings that would open network beyond loopback refused for every runner
  - [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) — its Codex command line: `writable_roots` no longer names the repository's git folder
  - [ADR 0367](0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md) — when the clients are checked: the strip asks for a check when it opens only on a page that holds the secret, through `POST /api/tasks/dispatch/refresh`
  - [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) — its rejected alternative of Istaryo's own sandbox: there is one on Linux and in WSL, and a client without a full sandbox can be eligible inside it
  - [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) — its list of clients that are never started: OpenCode leaves it once its runner is in, and starts only inside Istaryo's own sandbox
  - [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) — its "Runners" and that list: OpenCode has a runner, and its command line is refused without Istaryo's sandbox or without `--standalone`
  - [ADR 0463](0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md) — its "Runners" and refused flags: Grok has a runner inside Istaryo's sandbox; `--always-approve` and `--sandbox off` refused for every runner
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher), [ADR 0053](0053-connect-clients-without-touching-the-runtime.md) (the client table), [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) (sessions and claim tokens)

## Context

The owner asked that Imprint know which clients are available on the device, "we might have more harnesses installed like opencode etc" (2026-11-27). A Dispatched session runs with nobody to approve its actions.

What each client offers for one-shot, unattended runs, from its `--help` where installed and its official documentation otherwise (2026-11-27):

| Client | One-shot mode | Unattended safety | Bypasses |
| --- | --- | --- | --- |
| Claude Code 2.1.332 | `claude -p` | `--permission-mode auto`: a classifier checks each action | `--permission-mode bypassPermissions`, `--dangerously-skip-permissions` |
| Codex 0.171 | `codex exec` | `--approve-for-me`: commands run in the workspace-write OS sandbox, and approval requests are reviewed automatically (Codex refuses `--sandbox` beside it) | `--dangerously-bypass-approvals-and-sandbox`, `--sandbox danger-full-access` |
| Cursor CLI | `agent -p` | actions outside its allow-list refused; `--sandbox enabled` (Landlock on Linux) | `--force`, `--yolo`, `--sandbox disabled` |
| GitHub Copilot CLI | `copilot -p` | requests that need approval refused; `--assisted-approval`; `--sandbox` for shell commands | `--allow-all`, `--yolo`, `--allow-all-tools`, `COPILOT_ALLOW_ALL` |
| OpenCode | `opencode run` | none: no sandbox, and its default policy allows everything but `.env` files | `--auto` |
| Cline CLI | `cline "<prompt>"` | none: approves everything by default, with no allow-list or sandbox | its default |
| OpenClaw | `openclaw agent exec` | none: sandbox off, full execution policy | its default |

Claude Desktop and ChatGPT Desktop have no one-shot command-line mode.

- `imprint clients` reports whether Imprint's entry is in a client's configuration, not whether the client is installed. On Windows it shows ChatGPT Desktop connected because ChatGPT Desktop shares Codex's entry. Each connect handler checks installation in its own way: a binary on PATH, a configuration folder, or an app folder (`cmd/setup*.go`).
- On the owner's device the runtime runs on Windows, and the projects live in a WSL distro. Inside WSL, Claude Code and Codex exist only as the binaries bundled with their VS Code extensions, not on PATH. Windows has its own `claude.exe` 2.1.302 and `codex.exe` 0.166.

## Decision

**Eligible clients.** The Dispatcher starts a client only through a one-shot mode that has an OS sandbox or a check of each action, and never with that client's bypass flags or variables. Under this rule:

- **Eligible:** Claude Code, Codex, Cursor CLI and Copilot CLI.
- **Never started:** OpenCode, Cline and OpenClaw. The Board lists them as installed without a safe unattended mode.
- **Never offered:** desktop and editor-only clients.

There is no full-access option.

**Runners.** Starting a client is one entry in a runner table. An entry says:

- how to find the binary;
- which safety flags it requires, and which flags it refuses;
- how the session's id is set or read;
- how its output is read;
- what a session needs to know about its own sandbox, added to its prompt. Codex's sandbox keeps git's folders read-only, so its sessions run `git add` and `git commit` with escalated permissions, which its automatic review approves for their own branch (found in the first real run, 2026-11-27).

The first version ships two runners. Both take the model and effort from the client's own configuration.

| Runner | Command |
| --- | --- |
| Claude Code | `claude -p --permission-mode auto --session-id <uuid> --output-format stream-json` |
| Codex | `codex exec --approve-for-me -C <worktree> -c sandbox_workspace_write.writable_roots=["<the repository's git folder>"] --json --output-last-message <file>` |

Cursor CLI and Copilot CLI get runners once a device can test them.

**Available.** A client is available on a device, or in one of its WSL distros, when all of these hold:

1. **Its binary is found.** The search goes through the login shell's PATH, then the binary bundled with its VS Code extension, then the `dispatch.<client>.command` setting.
2. **It is new enough.** Its `--help` lists the safety flags its runner passes, so an older version is refused rather than run with less safety.
3. **Imprint is connected to it.** The session needs Imprint to take over its claim.

The check runs when the dashboard server starts, every hour, and when the Board's Dispatcher strip opens. The strip shows each client's version, or why it is unavailable.

**Where it runs.** A project in a WSL distro runs inside that distro: `wsl.exe -d <distro> --cd <folder> --exec <client> …`, with the client found in that distro.

**Which client works a Task.**

1. A Task assigned to a client goes to that client.
2. Any other Task goes to the default client: the first client the person allowed, in the order Claude Code, Codex, then the rest. The person can change it.
3. Every available client is allowed until the person unticks it.

Reviews follow [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md).

## Rejected alternatives

- **A full-access option for clients without a safe mode.** Declined with the rest of the design (2026-11-27). It would make OpenCode, Cline and OpenClaw usable at the cost of unattended code with the person's full authority.
- **Running those clients inside Imprint's own sandbox** (bubblewrap or similar). That is a project of its own, separate from the Dispatcher.
- **Windows binaries on `\\wsl.localhost\` paths.** Git is slow over that path, and hooks and agents would see Windows paths for a Linux project.
- **`imprint clients` as availability.** It reports configuration only, and shows ChatGPT Desktop connected while it is not installed.
- **Shipping the Cursor CLI and Copilot CLI runners now.** Neither is installed on a device where they can be tested, and they would be untested code running unattended.

## Consequences

- Of the clients Imprint connects to, two can be dispatched at first; the rest show why not.
- The bundled-binary fallback depends on the VS Code extensions' folder layout, which can change with their releases; the setting overrides it.
- A client's update that renames or drops a safety flag makes it unavailable until its runner is updated, rather than running with less safety.

## Invalidation conditions

- If OpenCode, Cline or OpenClaw gains a sandbox or a check of each action in its one-shot mode, give it a runner.
- If a client's safe mode lets through an action that damages files outside its worktree, stop dispatching that client until a new record decides.
- If Claude Code or Codex is installed on PATH inside WSL on the owner's devices, drop the bundled-binary fallback.

## Validation

- Linux (WSL Ubuntu 26.04, Python 3.12 venv): the full suite, 1,691 tests, passed on 2026-11-27 with the Dispatcher's Tasks together.
- Windows 11 (the installed runtime's Python 3.13, from a native copy of the repository): the `test_dispatch_*` modules (121 tests), `test_tasks*`, `test_cli_tasks`, `test_sync_pairs`, `test_builtin_skills`, `test_config_help`, `test_adr_records` and `test_docs_tables` passed.
- `tests/test_dispatch_clients.py` and `test_dispatch_wsl.py`: detection by setting, PATH and VS Code bundle, refusal of a version without the safety flags or without Imprint, OpenCode listed but never started, routing by assignee and default, every runner's command line checked against the bypass flags, and the command built for a project in WSL.
- Real runs on Windows 11: Codex 0.166 first refused `--sandbox` beside `--approve-for-me`, then could not commit until told to escalate `git add` and `git commit`, then took a Task from Ready to Review in 63 s; with the runtime on Windows and the project in Ubuntu-26.04, VS Code's Claude Code 2.1.332 took a Task from Ready to Review in 34 s, and Stop ended the session's process group inside WSL in 1.2 s.
- Not run: Copilot CLI (no runner yet). Cursor CLI was run on 2026-11-28, installed on the login PATH inside Ubuntu-26.04 rather than bundled, for its runner ([ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)); Claude Code and Codex installed on PATH inside WSL were not.
