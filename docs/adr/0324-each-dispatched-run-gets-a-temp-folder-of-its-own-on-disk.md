---
title: ADR 0324 — Each Dispatched run gets a temp folder of its own on disk
description: A Dispatched run's TMPDIR, TMP and TEMP point at ~/.imprint/tmp/<run id>, in the WSL distribution's home for a project there, which every client may write inside its sandbox and which goes when the run ends; Upkeep removes what a crash left.
---

- Status: Amended
- Date: 2026-12-02
- Amended by: [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) — Codex gets the run's temp folder in `writable_roots` alone, no longer beside the repository's git folder
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher), [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (clients and their sandboxes), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (worktrees), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI's own settings), [ADR 0201](0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md) (Upkeep), [ADR 0325](0325-the-dispatcher-starts-no-session-while-the-temp-disk-is-nearly-full.md) (the free-space gate), [claims, stopping and limits](../dispatcher/sessions.md#temp-folders-and-free-space)

## Context

On Northrend, a Windows device whose projects live in WSL2, `/tmp` inside the distribution is a 16 GB tmpfs, held in memory.
On 2026-12-02 at 10:10 it was 99% full, with 250 MB free.
Playwright then failed with `ENOSPC: no space left on device`: 94 failures in T-2crq2's review run, and flaky retries in an interactive landing run.

What filled it were build copies and caches Dispatched sessions had made and left, with no process using them:

- dashboard build copies `T-2crq2-ui-build` (886 MB), `t-qp55m-dash-build` (885 MB) and `imprint-ui-build-9fsmn` (885 MB);
- `pnh71-base.*` (897 MB), `t9a4r5-venv` (647 MB), `volenti-review.*` (529 MB), `t-qp55m-node_modules-*` (275 MB), `qp55m-review-npm` (177 MB), `ja5sb-gocache` (138 MB);
- `/tmp/cursor-sandbox-cache` (1.7 GB), `.pnpm-store` (471 MB) and `node-compile-cache` (470 MB);
- Claude Code's session scratch folders under `/tmp/claude-1000` (5.3 GB).

Each review that builds the dashboard (`npm ci` and `next build`) added about 900 MB, and nothing removed it.
Sessions chose these paths themselves, or their clients did: the names follow no pattern Imprint could recognise, and the largest entries (Claude Code's scratch folders, Cursor CLI's sandbox cache) are not the session's own commands.

How each client picks its temp folder, read from the versions installed on Northrend on 2026-12-02:

- Claude Code 2.1.332 puts its per-user scratch folder at `CLAUDE_CODE_TMPDIR`, else Node's `os.tmpdir()`, which follows `TMPDIR`.
- Cursor CLI 2026.12.02 puts `cursor-sandbox-cache` and its other sandbox folders under `os.tmpdir()` too, and passes `TMPDIR`, `TMP` and `TEMP` on to its shell.
  Its sandbox lets the shell write the workspace, the repository's git folder and `/tmp`, nothing else: a shell whose `TMPDIR` named a folder under the home got `mkdir: Permission denied`.
- Codex 0.171's workspace sandbox lets commands write `$TMPDIR` when it is set, and writes its own `codex-bwrap-*` folder there.

## Decision

**A folder per run.** When a Dispatched session starts, after its worktree is ready, the Dispatcher makes `~/.imprint/tmp/<run id>`, private to the person (mode 700).
For a project in a WSL distribution it is made inside the distribution, in its home, as the worktree is.
`TMPDIR`, `TMP` and `TEMP` point at it for the client and everything it starts.
Inside a distribution they are set there, with `env` on the command line `wsl.exe` runs, never on `wsl.exe`'s own Windows environment.
The prompt names the folder, and the built-in `imprint-dispatch` skill tells sessions to build throwaway copies under `$TMPDIR` rather than a `/tmp` path of their own, and to remove them before they end.

**Every client may write there inside its sandbox.**
Claude Code and Cursor CLI get the folder with `--add-dir`, as a working folder of their own; Cursor CLI's `--add-dir` joins `--print`, `--trust` and the rest among the flags its help must list for it to run.
Codex gets it in `sandbox_workspace_write.writable_roots` beside the repository's git folder, so a person whose settings exclude `$TMPDIR` from its sandbox still has it writable.

**Gone when the run ends, however it ends.** Recording a run's end (done, failed, stopped, past its time limit, or a start that failed or was called off after the folder was made) removes the folder, after what the client left running has been ended.
Read-only folders inside, such as Go's module cache, are made writable first; a link is removed, never followed.
Inside a distribution, `rm` runs there.

**Upkeep removes what is left.** An Upkeep step, `run-temp`, once per device, removes the folder of each run this device recorded that is no longer under way: one whose end could not remove it (a file still in use) or whose end was never recorded (a crash).
It looks here and in each running WSL distribution a run on this device was started in.
A folder no run in this device's store names is left alone.

## Rejected alternatives

- **Only the skill's guidance.** Telling sessions to clean up does not reach what their clients make (Claude Code's 5.3 GB of scratch folders, Cursor CLI's 1.7 GB cache), nor a session that is stopped, times out or crashes before its last step.
- **Sweeping `/tmp` by name or age.** The leftovers had arbitrary names (`pnh71-base.*`, `volenti-review.*`), and `/tmp` also holds the person's files and those of sessions still running; nothing there says whose a file is.
- **A folder per run under `/tmp`.** Removing it at the run's end stops the leak, and Cursor CLI's sandbox writes `/tmp` without `--add-dir`, but on WSL it is still memory: one dashboard review needs about 900 MB of a 16 GB tmpfs that every session and the person share.
- **A folder beside the run's log in Imprint's data folder.** For a project in WSL on a Windows runtime, that folder is on Windows and reached through the `\\wsl.localhost` share, far slower for `npm ci` than the distribution's own disk; the worktree already lives in the distribution's home for the same reason.
- **Removing every folder named like a run id that is not under way.** Northrend has two Imprint data folders (the Windows install and the one `~/.local/bin/imprint` uses inside WSL), and the test suite runs with data folders of its own: each would take the other's live runs for leftovers and delete their folders.
  Only runs this device's store recorded are swept.
- **For Cursor CLI, a `.cursor/sandbox.json` granting the folder.** The person's own `~/.cursor/sandbox.json` is never written ([ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)); one in the worktree is an untracked file a session may commit, and would overwrite a project's own.
  `readBoundary: "workspace"` in the run's own settings would have its sandbox move the shell's `TMPDIR` into a folder it can write, but it also confines what the shell may read to the workspace.
- **Setting the variables through `WSLENV`.** That puts a Linux `TMP` and `TEMP` on `wsl.exe`'s own Windows environment.

## Consequences

- What a run puts in its temp folder lives on disk and is gone when the run is recorded; on WSL, `/tmp` keeps only what sessions write to it by name, and Claude Code's and Cursor CLI's own folders move off it.
- A session cannot keep anything in its temp folder for a later run: what must survive goes in the worktree or on the Task.
- Removing a large build at the run's end takes the Dispatcher a few seconds; inside WSL, up to five minutes before it gives up and leaves the folder to Upkeep.
- A folder left by a data folder that was since deleted, or by another Imprint install, is never swept: removing it is the person's.
- Upkeep looks into a WSL distribution only while it runs, as its other steps do.
- An older Cursor CLI without `--add-dir` is listed as not available, with that reason, instead of failing every run.

## Invalidation conditions

- If a client stops honouring `TMPDIR` for its own temp files (Claude Code, Cursor CLI) or its sandbox stops letting commands write a folder given with `--add-dir` or `writable_roots`, then that client's runs need another way in, and this record is amended for it.
- If Cursor CLI's run settings gain a list of extra writable paths, then they replace `--add-dir` for it.
- If WSL's `/tmp` stops being memory-backed on the devices Imprint supports, the folder's place is still right for removal, but its location on disk stops mattering and the rejected `/tmp` alternative is open again.
- If sessions need temp files that outlive their run, then the folder's removal at the run's end is reopened.

## Validation

On Northrend (Windows 11, Ubuntu-26.04 in WSL2), each client was started inside WSL with the command line and environment the Dispatcher's runner builds and asked to run `mkdir -p "$TMPDIR/probe" && echo written > "$TMPDIR/probe/f"`:

- Claude Code 2.1.332 (`-p --permission-mode auto --add-dir <folder>`) wrote the file;
- Codex 0.171.0-alpha.13.2 (`exec --approve-for-me` with the folder in `writable_roots`) wrote it, and its log shows the command's `TMPDIR` as the folder;
- Cursor CLI 2026.12.02 (`-p --sandbox enabled --trust`) refused it with `mkdir: Permission denied` without `--add-dir` and wrote it with `--add-dir <folder>`.

Each folder was gone after `run_temp.remove`.
`codex sandbox -P :workspace` wrote under a `TMPDIR` in `~/.imprint/tmp` and was refused the same folder without `TMPDIR`.

`tests/test_dispatch_run_temp.py` checks, with a fake client, that a run's `TMPDIR`, `TMP` and `TEMP` name its folder and that the folder is gone after a run that reached Review, failed, was stopped by the person with a child still running, passed its time limit, failed to start after the folder was made, and ended while nobody watched it; that read-only folders inside go and a link out is not followed; and that Upkeep removes only recorded runs that are no longer under way.
`tests/test_dispatch_wsl.py` checks that a run in a distribution makes, sets and removes its folder there.
The Windows runtime starting a WSL run for real, macOS and native Windows clients were not run in this change.
