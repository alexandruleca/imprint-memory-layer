---
title: Dispatcher clients and sandboxes
---

A dispatched session receives its claim token in a prompt carrying the built-in `imprint-dispatch` skill.
The launchers in [`runners.py`](../../imprint/dispatch/runners.py) use `claude -p --permission-mode auto`, `codex exec --approve-for-me`, `cursor-agent -p --sandbox enabled --trust` and, inside Istaryo's own sandbox, `opencode run --standalone` and `grok -p --permission-mode auto` for their respective clients.
The Cursor settings copy is selected with `CURSOR_CONFIG_DIR`.
Cursor CLI is `cursor-agent`, else `agent`, on PATH, only when that program is Cursor's: its file lies in Cursor's install folder, or its `--version` reads like `2026.12.14-b001b4d`.
Another program with the name, such as Grok, is passed over for the newest version in `~/.local/share/cursor-agent/versions`; with none there, the client list names the program that holds the name ([ADR 0440](../adr/0440-cursor-cli-is-told-from-other-programs-that-take-its-name.md)).
`dispatch.cursor.command`, when set, is used as it is.

It hands Tasks assigned to no client to the clients you allow in turn, one after another, and each review to the next client that did not do the work; set `dispatch.default_client` to send every unassigned Task to one client instead ([ADR 0261](../adr/0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md)).
Each session-starting role (Work, Review, Refine, and Land's landing sessions, and Mend once it exists) may pin its own client on the Board's strip or with `istaryo tasks dispatch client <role> <client|any>`; the default is any client, by the rotation below.
A Task assigned to a client still goes there; otherwise the role's pin, then `dispatch.default_client`, then the clients in turn.
When Review is pinned to the client that did the work, the next allowed client reviews that Task, and the strip says so.
When a role's pinned client cannot run here, that role falls back to the clients in turn and the strip says so ([ADR 0261](../adr/0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md), [ADR 0298](../adr/0298-each-dispatcher-role-may-pin-its-own-client.md)).
It starts Claude Code, Codex, Cursor CLI, OpenCode and Grok, each only through a one-shot mode with an OS sandbox or a check of each action and never with a bypass flag ([ADR 0222](../adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).
Dispatched OpenCode and Grok use bubblewrap on Linux and in WSL, and Seatbelt on Apple Silicon Macs ([ADR 0499](../adr/0499-seatbelt-confines-dispatched-clients-on-apple-silicon.md)).
They remain unavailable on native Windows.
Clients still without a safe mode, such as Cline and OpenClaw, are listed where they are installed and never started.
Each can write in its run's temp folder, its `$TMPDIR`: Claude Code and Cursor CLI get it with `--add-dir` as a working folder of their own (Cursor CLI's sandbox otherwise refuses it), and Codex as its only entry in `writable_roots` ([ADR 0324](../adr/0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md); checked on Linux in WSL with Claude Code 2.1.332, Codex 0.171 and Cursor CLI 2026.12.02).
Codex gets no write access to the repository's git folder, which holds the settings and hooks git runs outside any sandbox; its commits go through the escalation its note asks for, which Codex's automatic review approves ([ADR 0347](../adr/0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md)).
Cursor CLI runs only where its sandbox can (on Linux, a kernel with Landlock; on macOS, Seatbelt, [ADR 0269](../adr/0269-the-dispatcher-starts-cursor-cli-on-macos-where-its-sandbox-runs.md); never on native Windows), with a copy of your Cursor settings that keeps its allow-list, allows Istaryo's tools and attributes no commit to Cursor; your own settings file is never written ([ADR 0247](../adr/0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)).
On Linux and inside WSL, a Linux build of Codex runs with its network proxy and a permission profile that lets commands bind and connect on a loopback of their own, so tests that start their own local servers (Playwright, API tests) run, while the services running on your computer and every outside address stay out of reach; on Windows Codex's sandbox already allows loopback, so its command line is unchanged there, as it is for a Windows Codex that WSL would start, a Codex started through a wrapper script,
or one whose node comes from an empty or relative PATH entry ([ADR 0260](../adr/0260-dispatched-codex-sessions-may-reach-loopback-addresses.md)).

OpenCode has no sandbox, so it runs inside Istaryo's ([ADR 0448](../adr/0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md), [ADR 0455](../adr/0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md)): on Linux and in WSL with bubblewrap (`bwrap`) installed, or on Apple Silicon with Seatbelt ([ADR 0449](../adr/0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md)).
It uses the `model` your `opencode.json` sets, and is unavailable, with the reason, while none is set or that model cannot be used.
Each session gets copies of your settings and sign-in that end with it; your own files are not changed.
An action your settings or the project's ask about for everything, such as any edit, is allowed inside the sandbox; one they single out, such as `git push *`, is refused, and what they refuse stays refused.
Your other MCP servers, and OpenCode's tools that publish pages or make pictures and videos, are off.
OpenCode is found on PATH or in a folder its installers use, such as `~/.opencode/bin`; `dispatch.opencode.command` names another place.
Once Istaryo is connected to it, OpenCode takes its turn among your clients: untick it on the Board's strip when its model is too small for your Tasks.

Grok has a sandbox and a check of each action, in which its model reviews what reaches beyond the project, but its sandbox leaves your keys, Docker and Windows programs in reach, so it runs inside Istaryo's too, in the same places as OpenCode ([ADR 0463](../adr/0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md)).
Each session gets a Grok folder of its own that ends with it; your `~/.grok` is not changed.
From your settings it takes the model, the sign-in, what leaves your computer, which tools there are, and what you refuse or want to be asked about, in Claude Code's settings too.
Everything else stays behind: what you always approve, hooks, plugins, your other MCP servers, and pictures and videos.
An answer you gave in one of Grok's prompts stays behind too, so put a command no session may run under `[permission] deny` in `~/.grok/config.toml`.
When an action needs an approval, Grok is told that nobody can give one and goes another way.
Your sign-in is shown to the session and never copied, so a session starts only when the sign-in outlasts it; otherwise the client list says to run `grok login`, or to open Grok once.
`dispatch.grok.command` names Grok's binary when it is neither on PATH nor in `~/.grok/bin`.
Once Istaryo is connected to it, Grok takes its turn among your clients; untick it on the Board's strip to leave it out.

Before claiming work, the Dispatcher checks that the selected client command still matches the detected command and runs the client's sandbox check again where it has one.
If that check fails, the executable cannot start, or the client exits with an error on its own, the next selection and status read recheck clients at that location. This also applies to Mend.

On Linux and WSL, [Istaryo's own sandbox check](../adr/0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) uses a fresh random filename to test writes in the worktree and the run's temp folder.
If the name is already in use, the check stops and leaves the existing file alone.
Before and after a session, the sandbox removes the symbolic links that session left in its worktree's folder and beside its branch in the repository, because git run outside would write through them ([ADR 0476](../adr/0476-istaryos-sandbox-trusts-nothing-a-client-left-behind.md)).

On native Windows, Istaryo has a sandbox of its own as well, built on Windows 11's process security environments (24H2 or 25H2 with the update of August 2026 or later; [ADR 0492](../adr/0492-native-windows-has-a-sandbox-of-istaryos-own.md)).
No client runs in it yet: OpenCode and Grok on native Windows wait for runners of their own.
It writes and reads what the Linux sandbox does, reaches the internet and nothing that listens on your computer, and gets Istaryo's tools over a named pipe only that run can open.
It cannot hide the registry, so a token you keep in a Windows user variable is readable inside, though it is removed from the run's own variables: keep tokens out of user variables on a computer that runs it.
Shell hooks and Git Bash need Git for Windows 2.98 or later inside it; native `git.exe` works.
A session that moves its worktree to a branch in another folder than its own cannot write that branch, and the next start there stops with the reason until you switch the worktree back.

On macOS, the client checks use [process groups](../adr/0488-bound-macos-client-checks-with-process-groups.md) so they can end a timed-out command and its children without installing GNU `timeout`.
The [Seatbelt launcher](../../imprint/sandbox_macos.py) needs Apple Silicon, `/usr/bin/sandbox-exec` and a linked worktree with file-based Git refs.
Before a run, the Dispatcher tries the sandbox and refuses to start the client if the check fails.
The client has a private home, the worktree, its scratch folder and the parts of Git that a Task commit writes.
It cannot open applications or send Apple events, since macOS would run those outside the sandbox.
OpenCode uses private XDG folders and Grok reads its existing sign-in through a read-only link.
Istaryo's server stays outside and connects through named pipes.
Hosted Grok and OpenCode sessions remain unavailable on macOS.

Live sessions of both clients on a Mac still need verification.
CI runs the launcher on a Mac with a disposable repository.
The probe in `tests/test_seatbelt.py` compares a Task commit, protected paths, private files and a listener named `docker.sock` without using the real Docker daemon or client profiles.

On Windows, `istaryo tasks dispatch status` waits up to two seconds for client checks, including checks in the WSL distributions where projects live ([ADR 0307](../adr/0307-the-dispatchers-status-answers-from-what-the-device-knows.md)).
If a location's checks are incomplete, the command names it under `Client checks incomplete` (`client_checks_pending` in JSON).
The client list and predicted session starts use the locations whose checks finished, and role pin notices wait for a complete client list.
