---
title: ADR 0322 — The Dispatcher starts no session while the temp disk is nearly full
description: While the disk holding the runs' temp folders, or /tmp, here or in a WSL distribution runs start in, has less than dispatch.min_free_percent free (10% by default), the Dispatcher starts no session and its status names the disk.
---

- Status: Accepted
- Date: 2026-12-02
- Related: [ADR 0321](0321-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) (the runs' temp folders), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the daily limit, which holds the same way), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (`dispatch run` keeps the limits), [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md) (failures toward switching off), [claims, stopping and limits](../dispatcher/sessions.md#temp-folders-and-free-space)

## Context

On 2026-12-02 at 10:10, `/tmp` in Northrend's WSL distribution, a 16 GB tmpfs, was 99% full with 250 MB free.
The Dispatcher kept starting sessions: T-2crq2's review run then had 94 Playwright failures with `ENOSPC: no space left on device`, and an interactive landing run retried flaky tests.
A review that fails on a full disk judges the disk, not the work, and its failures count toward switching the Dispatcher off.
[ADR 0321](0321-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) moves what runs make into folders on disk that go when the run ends, but a disk can still fill: the person's own work, sessions writing to `/tmp` by name, or a disk that was nearly full already.

## Decision

Before it starts any session (Work, Review, Refine, a hand-back review, a mending or a landing session, and `imprint tasks dispatch run` or a mending the person asks for), the Dispatcher checks free space where runs write their temp files:

- on this system, the filesystem of `~/.imprint/tmp` (or its nearest existing parent) and `/tmp`, or the system's temp folder on Windows;
- on a Windows runtime, inside each running WSL distribution a run on this device was started in or a project here lives in, the filesystem of the home and `/tmp`, with `df`.

When any of them has less than `dispatch.min_free_percent` of its size free, the Dispatcher starts nothing and holds as it does at the daily limit: the reason names the disk, what is free and the setting, for example `the temp disk is nearly full: /tmp in Ubuntu-26.04 has 250.0 MB free of 16.0 GB, under 10% (dispatch.min_free_percent); free space there`.
The Board's strip shows it as *Starting nothing now*, `imprint tasks dispatch status` prints it, and `dispatch run` refuses with it.
Sessions already running go on, and Land's own merges, which start no session, are not held.

`dispatch.min_free_percent` is 10 by default, from 0 to 50; 0 turns the check off.
An answer stands for a minute, so the strip's polling does not start a `wsl.exe` every few seconds; a place that cannot be asked holds nothing.

## Rejected alternatives

- **Letting runs fail.** That was the state on 2026-12-02: 94 failures in one review, a verdict about the disk, and failures counted toward switching off.
- **Freeing space by itself.** What fills `/tmp` or the home is not Imprint's to delete; [ADR 0321](0321-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) removes only the runs' own folders.
- **A fixed 10% with no setting.** A 2 TB disk that is 92% full still has 160 GB free, and would hold the Dispatcher for good; the setting lets the person lower or switch off the check.
- **Holding only the starts in the place that is full.** It would keep native projects running while a distribution's `/tmp` is full, but the person reads one reason on the strip either way, and a WSL distribution's disk is a file on the Windows disk: one device, one hold.

## Consequences

- A full temp disk shows on the Board instead of as failed runs; the Dispatcher starts again on the first pass after the space is freed, within a minute.
- A disk filled by the person's own work holds the Dispatcher too; that is the point of the check, and the setting relaxes it.
- Checking a running distribution costs one `wsl.exe` call a minute while something asks.
- A distribution that is not running is not checked, since looking into it starts it.

## Invalidation conditions

- If runs fail with `ENOSPC` while the check passes (a filesystem the runs write to that it does not measure, such as a separate cache volume), then that filesystem joins the check.
- If the check holds the Dispatcher on devices whose disks are routinely more than 90% full with ample space left, then the default or the measure (a percentage) changes.
- If a session can be stopped and resumed cleanly when its disk fills, then holding only new starts is reopened.

## Validation

`tests/test_dispatch_run_temp.py` checks that with 256 MB free of 16 GB on `/tmp` the Dispatcher's pass starts and records no run, `guards.held()` and the Dispatcher's status give the reason, and `dispatch run` refuses with it; that the answer stands for a minute and starts resume once space is free; that 0 never holds; that a full `/tmp` reported by `df` inside a WSL distribution holds with its name; and that a distribution `wsl.exe` cannot reach holds nothing.
On Northrend's WSL distribution, `df` reported `/tmp` as a 16 GB tmpfs, and this system's own measure (`shutil.disk_usage`) was exercised by the tests on Linux.
The check run from a Windows runtime against a real distribution was not run in this change.
