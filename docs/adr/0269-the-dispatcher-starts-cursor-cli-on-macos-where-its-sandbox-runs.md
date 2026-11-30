---
title: ADR 0269 — The Dispatcher starts Cursor CLI on macOS where its sandbox runs
description: On macOS Cursor CLI is available to the Dispatcher when its own sandbox helper's preflight passes, or, without the helper, when Seatbelt's sandbox-exec is there, since Cursor refuses to start with its sandbox enabled where the sandbox is unavailable; native Windows stays refused, and a stop ends the run's marked processes on macOS too.
---

- Status: Accepted
- Date: 2026-11-30
- Scope: the macOS paths (the probe's Seatbelt branch, the `ps -E` sweep) were not run on a Mac; they rest on Cursor's fail-closed start, which ADR 0247 verified on Linux. The first Dispatched Cursor run on the owner's Mac is still to be recorded.
- Amends: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) — its "Sandbox" for macOS: a probe instead of a refusal; and its "What the marker cannot reach": on macOS the marker is read too
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (only clients with a sandbox or a check of each action)

## Context

On 2026-11-30 the owner reported that on his Mac Cursor CLI "fails because it says it wasn't sandbox tested... it should just work if it's set up." `Cursor.problem` in [`runners.py`](../../imprint/dispatch/runners.py) returned "its sandbox has been tried on Linux only, so the Dispatcher does not start it on macOS yet" on any system but Linux, before any check ran. ADR 0247 recorded that as a limit and named the condition for lifting it: "If its sandbox is tried on macOS or Windows, allow Cursor CLI there."

What Cursor CLI 2026.11.22-e9042b2 itself does, from its bundle on the owner's Linux device:

- With `--sandbox enabled`, a start where the sandbox is not supported exits with "Error: Sandbox mode is enabled but not available on this system. … Run 'agent sandbox disable' to switch to allowlist mode." It fails closed, as ADR 0247 verified on Linux.
- Its installer lists `cursorsandbox` among the helpers it places beside the binary and checks for a code-signing team on macOS, so the macOS package is expected to carry the helper.
- Cursor's sandbox on macOS is Seatbelt (`sandbox-exec`).

Two further gaps for macOS: ADR 0247's probe ran `/bin/true`, and the sweep that ends a run's processes in sessions of their own read `/proc`, which macOS does not have.

## Decision

**On macOS, Cursor CLI is available where its sandbox runs.** The Dispatcher runs the same probe there as on Linux: the `cursorsandbox` helper beside the binary, `--preflight-only` on a harmless command (`/usr/bin/true`, else `/bin/true`).

- Exit 0: available.
- Without the helper: available when `/usr/bin/sandbox-exec` is there, since Cursor then decides itself and refuses to start without its sandbox.
- Exit 2 shows on the strip as "macOS refused its Seatbelt profile", with the helper's message.

The command line keeps `--sandbox enabled`, the refused flags stay refused, and no bypass flag is ever passed. On Linux and inside WSL nothing changes. Native Windows, where Cursor has no sandbox, stays refused, and the strip says Cursor CLI runs inside WSL for projects that live there.

**On macOS a stop reaches the run's marked processes.** The person's own processes whose environment carries the run's `IMPRINT_DISPATCH_RUN` are found with `ps -E -ww -x`, which adds a process's environment to its command line for the person's processes. A stop ends them, as on Linux.

## Rejected alternatives

- **Keep refusing until a person has tried it on a Mac.** That is ADR 0247's condition, and the owner asked for the opposite. Starting it changes nothing about safety: a run either has Cursor's sandbox or Cursor refuses to start. The first run on the Mac is the try, and the Scope says so.
- **Probe `sandbox-exec` directly with a deny-write profile, on every check.** It would test Seatbelt itself but not Cursor's use of it. It would also mean writing a Seatbelt profile Imprint must keep correct. Cursor's own helper, and Cursor's own refusal, are the checks that match what runs.
- **Read macOS processes' environments through `sysctl` (`KERN_PROCARGS2`).** It is exact, but it needs a ctypes binding to a private layout. `ps -E` gives the same for the person's own processes, which are the only ones a run can start.

## Consequences

- On the owner's Mac, Cursor CLI joins Claude Code and Codex in the clients the Dispatcher hands work to in turn (ADR 0261), once signed in and connected to Imprint.
- If the macOS package lacks the helper and Seatbelt cannot confine the run, the first run fails at start with Cursor's message. ADR 0255 does not count a failure before the claim was taken over against the Task.
- `ps -E` shows the environment as it was at each process's start, which is when the marker is set. A process that clears its environment is found only through its process group, as on Linux.

## Invalidation conditions

- If a Dispatched Cursor run on macOS writes outside its worktree, or starts without its sandbox, then refuse Cursor CLI on macOS again until the probe tests confinement itself.
- If Cursor's macOS package stops shipping `cursorsandbox` and stops refusing a start without its sandbox, then drop the `sandbox-exec` fallback.
- If Cursor gains a sandbox on native Windows, then probe it there the same way.

## Validation

- `tests/test_dispatch_clients.py`:
  - on macOS, Cursor CLI is available after a passing preflight and after "no helper, Seatbelt present";
  - a refused Seatbelt profile and a missing helper say why;
  - exit 4 means nothing on Linux;
  - native Windows is refused without a probe;
  - the probe tests still read Cursor's own preflight.
- `tests/test_dispatch_run.py`: on macOS, the marker is read from `ps -E` output for the run's processes only, not this one's or another run's.
- All 21 `test_dispatch_*` modules pass on Linux (WSL), 342 tests.
- Not run on macOS: the probe's Seatbelt branch, `ps -E` on a real Mac, and a Dispatched Cursor run there.
