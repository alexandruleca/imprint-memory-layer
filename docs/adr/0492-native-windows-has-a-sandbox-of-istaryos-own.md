---
title: ADR 0492 — Native Windows has a sandbox of Istaryo's own
description: On Windows 11 with process security environments, Istaryo confines a client's whole process by path, as bubblewrap does on Linux, checks it before each run, and passes its own tools in over a named pipe only that run can open.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: the sandbox and its check on native Windows. No client runs in it until a runner of its own record uses it.
- Amends: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) — its consequence that native Windows has no such sandbox
- Related: [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) (where Grok and OpenCode run), [ADR 0476](0476-istaryos-sandbox-trusts-nothing-a-client-left-behind.md) (what a client left behind), [ADR 0450](0450-istaryos-python-loads-no-code-from-the-folder-it-starts-in.md) (Python loads no code from where it starts)

## Context

Istaryo starts Grok and OpenCode only inside its own sandbox, which ran on Linux and in WSL only ([ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md)).
Asked whether Istaryo may start them on native Windows with nothing around them, Alex answered "Look for a sandbox on Windows" (T-67tzd, 2026-12-16).

Windows 11 24H2 and 25H2 have *process security environments* since their update of August 2026 (builds 26100.9278 and 26200.9278).
A program describes an environment once, by path: what its processes may write, read, see only the names of, and not see at all, and whether they reach the network.
Every process started in it is an AppContainer.
Microsoft's MXC (github.com/microsoft/mxc, MIT) wraps the same calls; its builds send telemetry Microsoft requires.

Tried on Northrend (Windows 11 25H2, build 26200.10251) with a prototype in Python, no program installed and no administrator:

- A path's most specific entry decides: a writable folder inside a hidden one is writable, a read-only file inside a writable folder is read-only, and a file of its own may be writable alone.
- Deleting, renaming, replacing or making a hard link of a read-only file is refused, and so is renaming a writable folder.
- Native `git.exe` commits on the Task branch when only `objects`, the worktree's folder, the branch's folder with its logs and the file `packed-refs.lock` are writable. Other branches, tags and the repository's `config` are refused.
- PowerShell, `cmd`, Python and OpenCode 2.5.1 work inside. Writes and reads in the person's home folder outside the paths given, Istaryo's data, the credential store, other processes, WMI and the task scheduler, writes to the registry, `wsl.exe` and the WSL shares, the clipboard and the screen are refused. So is every program that listens on the computer's own addresses.
- Git looks at every folder on the way to a lock it makes, from the drive down, and Windows lets a process look at a folder only where it may list the one it is in. A commit in a repository inside a hidden folder therefore failed until that folder showed its names.
- Windows replaces `TMP` and `TEMP` with a temp folder of the container's own, and removes the container's folders when the environment closes.
- Git Bash and every MSYS2 program fail to start inside (0xC0000142), a known fault of MSYS2's `fork` that git-for-windows/msys2-runtime#148 fixes for Git for Windows 2.98, in release candidates on 2026-12-16.
- `taskkill.exe` fails inside, asking for the person's sign-in, so OpenCode, which ends its child processes with it, waited forever when a run ended.

## Decision

[`sandbox_windows.py`](../../imprint/sandbox_windows.py) asks Windows for a process security environment through `processmodel.dll` and starts the client in it.
`wrap` returns the launcher's command line, `python -P -c …` with the run's settings and the client's command, so a runner uses it in place of the client's own command line, as `sandbox.wrap` on Linux.
The launcher starts the client suspended in a job that ends every process of the run when the client ends, and ends with the client's exit code.

**What a run can write.** Its worktree, its temp folder, the folders its runner names, and what a commit writes, chosen as on Linux ([ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md), [ADR 0476](0476-istaryos-sandbox-trusts-nothing-a-client-left-behind.md)): `objects`, `lfs`, `reftable`, the folder its branch is in with that folder's logs, and the worktree's own folder.
The worktree's `.git` file, `gitdir`, `commondir` and `config.worktree` stay read-only inside it.
In place of Linux's stand-in folder, the file `packed-refs.lock` alone is writable, so git can take and drop the lock and cannot replace `packed-refs`.
What a client may write is settled at its first start and kept in `.git/istaryo`, the note Linux keeps; a folder is a worktree only when the repository names it back.
Links in the worktree's folder and the branch's go before and after each run, junctions included.
In `objects`, `lfs` and `reftable`, which every worktree shares, the links there when a run starts stay, and any other goes when it ends.
The run notes them in `.git/istaryo` and holds the note while it goes on; a note nobody holds is a killed run's, and the next run to start removes what that run's client left first.
Git makes no links there.
A `packed-refs.lock` that is no plain file, or that stays the same for 3 seconds, goes before and after each run: git holds the lock only while it writes it.
The launcher runs git outside from a full folder on `PATH` that lies outside the run's folders, never from the folder it starts in; with no git there and a `.git` in reach, the run is refused.

**What a run reads.** The home folder and what Windows gives every AppContainer (Windows and Program Files), except the known places of keys, sign-ins, other clients, browsers, shells' histories, Windows' credential and key stores, the person's temp folder, other systems' disks and Istaryo's data, as on Linux.
A hidden place that is a link is hidden where it leads as well.
A folder of these on the way to one the run is given shows its names and nothing of its files, so git can look at it.
Names under the home folder that a runner shows stay readable.

**What it reaches.** The internet and the other computers on the local network, as on Linux.
Nothing that listens on the computer itself, at its loopback or its network addresses, Istaryo's dashboard and memory store included, and no part of the desktop: no clipboard, no other program's windows, no system settings.
Variables that hold a credential are removed, as on Linux, and so are those Istaryo sets for itself, as for every agent it starts ([ADR 0450](0450-istaryos-python-loads-no-code-from-the-folder-it-starts-in.md)).

**Istaryo's tools.** The server runs outside, one per connection, started before the connection and answering a ping first.
The client's MCP entry is a script in the run's read-only `.tools` folder, run by Istaryo's base Python, that joins it to the server through a named pipe.
The pipe has a random name and admits only the run's container and the person, at the container's integrity level; a second run is refused.
A run holds eight connections at most, and a message longer than 64 MiB ends its connection.

**A stand-in for `taskkill`.** `.tools\bin` comes first on PATH and holds a `taskkill` that ends a process and its children the way the run may.

**A check before each run.** `check` starts the sandbox where the client is about to run and tries each way out: a file in the home folder, one in the repository's git folder and among its branches and tags, Istaryo's data, and a port the check itself listens on at each of the computer's loopback addresses.
It first makes sure the git folder it is given exists, and makes the same file in the home folder from outside.
Only an answer without any finding passes.

## Rejected alternatives

- **MXC's own program, `wxc-exec.exe`.** It sends telemetry Microsoft requires, which Istaryo does not, and is one more program to install and keep current; the operating system's calls it makes are the same.
- **Codex's sandbox for Windows, with a restricted token and changed access lists.** It grants its token access by writing access-control entries into the person's folders; a process security environment changes nothing on disk.
- **Show nothing of the home folder but what a run needs.** The same reason as on Linux ([ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md)): toolchains and caches live there under names that differ for each project. With the most specific entry deciding, hiding a list inside a readable home is as exact as on Linux.
- **Hide a folder on the way to a given one entirely.** Git cannot commit then (measured above).
- **Run the client in WSL instead.** A Windows project and a Windows client stay on Windows; a client installed in WSL already runs there in the Linux sandbox.

## Consequences

- Windows 11 24H2 or 25H2 with the update of August 2026 or later is needed. Elsewhere `unsupported` says so, and a client that depends on it is unavailable with that reason.
- The registry is not a file, so the environment cannot hide it: a run reads the person's own keys (`HKCU`), with the user variables in `HKCU\Environment`. A token kept in a user variable is readable inside, though it is removed from the run's own variables. Writing to the registry is refused.
- A run can read most of the home folder and send what it reads over the network, as on Linux and in the other clients' sandboxes.
- A hidden folder on the way to a given one, such as the person's temp folder when a run's folder lies in it, shows the names of everything in it, never what the files hold.
- Shell hooks and Git Bash fail inside until Git for Windows 2.98. Native `git.exe` works.
- Inside, `TMP` and `TEMP` name the container's own temp folder and `TMPDIR` the run's; both are writable.
- The `taskkill` inside is Istaryo's stand-in.
- Windows hides no file the person shares with every AppContainer by its access list.
- A run that is killed may leave `istaryo-<pid>.lock` in the branch's folder, as on Linux. Git ignores it.
- A link the person makes in `objects`, `lfs` or `reftable` while a run goes on is removed when it ends, and so is one made there after a killed run started, when the next run starts.
- A `packed-refs.lock` that git outside holds unchanged for 3 seconds while a run starts or ends is taken for one left behind, and that git's command fails.
- A run reaches the other computers on the local network, and what listens there without asking who connects.

## Invalidation conditions

- If a way out of the sandbox is found that `check` does not try, stop starting the clients that depend on it until the check tries it and the sandbox closes it.
- If Windows lets a process security environment hide registry keys, hide the person's own keys and this record's registry consequence goes.
- If Microsoft changes the specification's schema incompatibly or withdraws the API, the environment is refused at creation and every client that depends on it becomes unavailable; review then.
- If Git for Windows 2.98 does not fix MSYS2 programs inside, shell hooks need another way.

## Validation

- `tests/test_sandbox_windows.py` runs the real launcher on Northrend (build 26200.10251) with a repository and a linked worktree of its own under the person's temp folder: the commit succeeds; another branch, a tag, `main` and the repository's config are refused and do not change; the branch's note and the holder file are gone after the run; a write to the home folder and a read of Istaryo's data and of `.ssh` are refused; a token variable is gone and an API key stays; a junction left in the worktree's folder is gone; two connections reach a stub server, and another run's pipe is refused; `taskkill` ends a process tree; a file beside the run's folders in the person's temp folder cannot be read while its name shows; and `check` passes, and reports both git findings once the repository's git folder is given writable.
- A program named `git` in the worktree and in a folder of it on `PATH` never runs outside, and Istaryo's own variables do not reach the run.
- A message to Istaryo's tools longer than the limit ends its connection.
- Measured from inside on Northrend: a port listening on every address refused at the loopback address, the LAN address and both VPN addresses, which reach it from outside; another computer on the local network and the internet reached.
- Six deliberate breaks each made a test fail: Istaryo's data left unhidden, the pipe opened to every AppContainer, the folders on the way to a given one hidden or left readable, git named alone, the shared folders' links left, and no limit on a message (its test then waits until its time runs out).
- The same file checks, on any system, the specification read back by an independent reader, the plan against real repositories (worktree, main checkout, a branch beside `main`, a `.git` file that names another repository, a branch moved between runs, links before and after a run and after a killed one, the person's links kept, a lock left on `packed-refs`, git on `PATH` and missing, a hidden place that is a link), the run's variables and the check's verdicts.
- Its real tests are skipped where Windows has no process security environments.
- Not verified: Windows 11 24H2, a repository on another drive or a network share, Git Bash with Git for Windows 2.98, and any client in this launcher: OpenCode 2.5.1 ran in the prototype only.
