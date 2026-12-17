---
title: ADR 0501 — A keeper ends what a session's client leaves running
description: On Linux and inside WSL each Dispatched or hosted client runs under a small supervisor that adopts its orphans and ends them with the session.
---

- Status: Accepted
- Date: 2026-12-17
- Amends: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) — its "Stopping": the run's marker is no longer the only thing that finds what a client started outside its process group
- Related: [sessions](../dispatcher/sessions.md), [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (hosted sessions)

## Context

Istaryo ended what a session's client left running by its process group and by the run's marker in each process's environment.
On 2026-12-17, 85 `cursorsandbox` processes from five Dispatched sessions were still running on one device, one to two hours after the sessions had ended (T-15076).

Cursor CLI 2026.12.15 starts its sandboxed commands in a process with a session and a process group of its own, which hides its environment from `/proc`.
Once the process that started it has ended, its parent is systemd.
Nothing then ties it to the run.
A real session stopped in the middle of a command left two such processes.

## Decision

On Linux, and inside a WSL distribution, a client runs under a **keeper** (`imprint/dispatch/keeper.py`), one per session.
The keeper asks the kernel for the orphans below it (`PR_SET_CHILD_SUBREAPER`), so whatever the client started stays below the keeper, however it was started.

- When the client ends by itself, what it left has 2 seconds to end, then gets SIGTERM, and 3 seconds later SIGKILL. The keeper then ends with the client's exit code or signal.
- When the session is stopped, the client has 3 seconds before everything below the keeper is killed.
- It needs no Dispatcher: it does the same when the dashboard has restarted or is gone.
- The keeper is the process the run records, and leads the process group as the client did before.

Two processes Istaryo starts are meant to outlive a session: the Stop hook's learner and the Qdrant daemon.
They carry `IMPRINT_OUTLIVES_SESSION=1`, and the keeper leaves them and what they start alone.

The keeper uses Python's standard library only.
Inside a distribution, the text of the file is given to that system's own `python3`.
Without one, or where the kernel refuses, the client starts by itself as before.
The process group and the marker stay as they were and find what they can.

## Rejected alternatives

- **A control group per run** (`systemd-run --user --scope`). It holds every process too, but needs a running user systemd, which containers and some WSL distributions lack.
- **Matching the worktree in a process's working folder, command line or policy file.** It would depend on how one client version starts its commands, and the working folder of such a process is hidden as well.
- **Listing the client's descendants every few seconds.** A process can lose its parent between two looks.
- **Having the dashboard adopt the orphans.** It would not know which run an orphan belongs to, and the orphans would be lost when it restarts.
- **A process namespace around every client.** It would do it, and the sandbox of Grok and OpenCode has one, but a client that builds its own sandbox would have to do so inside it.

## Consequences

- No process a session started runs on after it, whichever client it was.
- Each session has one more process, a Python of about 12 MB, 4 MB of it its own.
- A session whose client leaves something behind ends up to 8 seconds later than its client.
- A keeper that is itself killed takes its client with it (`PR_SET_PDEATHSIG`), as killing the client did before: its run counts as over, and the Task is free for the next session. What the client left stays. The process group and the marker then find what they found before.
- macOS has no such request. What hides there is still found only by its group and its marker.

## Invalidation conditions

- If macOS or Windows gains a way to keep a process's descendants together that needs no rights, then use it there too.
- If a client must leave something running on purpose, then that needs a rule the keeper can check.

## Validation

- `tests/test_dispatch_keeper.py` and `tests/test_dispatch_run.py`: a child in its own session, with no parent left and a hidden environment, ends with a session that finished, was stopped, was stopped after a Dispatcher restart, or ended with nobody watching; another session's child stays, and so does what is meant to outlive the session. Five deliberate breaks each made a test fail.
- Real Cursor CLI 2026.12.15 on Linux, stopped in the middle of a command: two hidden sandbox processes left without the keeper, none with it.
- Started from Windows into WSL, with the same kind of child: none left after a stop or after it finished.
- Claude Code and Codex, stopped in the middle of a command: nothing left, with or without the keeper. Claude Code was also left to finish.
- Grok and OpenCode were not run. A child that left its group inside the process namespace their sandbox uses ended with it.

Not validated: a long real session, and a Linux distribution without Python.
