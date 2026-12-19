---
title: Dispatcher claims, stopping, failures and limits
---

Before it starts one, its claim must reach the paired devices. A device with a [live link](../sync.md#live-link-between-paired-devices) stores the claim and answers with its own record of the Task and its Blockers, and is asked the same before a Stale Task is taken over ([ADR 0451](../adr/0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md)).
Only the dashboard server holds the live links. A start made in a terminal, `istaryo tasks dispatch run`, asks the server to carry its claim over them, so it waits for a sync only while the server does not run or has no link with that device ([ADR 0508](../adr/0508-a-claim-made-in-a-terminal-goes-over-the-dashboard-servers-live-link.md)).
For every other enabled peer seen in the last ten minutes, or when the link fails, the Dispatcher requests an exchange and waits up to two minutes for it to confirm outbound Board reconciliation. A local receive-only pairing or a peer's confirmed pause holds claims before a Task is taken, even when the server's last report still names a link with that device.
If delivery fails during a claim, the Dispatcher releases the Task and waits two minutes before retrying. The CLI status and Board strip show which peer holds claims in the workspace ([ADR 0352](../adr/0352-dispatch-waits-for-outbound-board-delivery.md)).
The Dispatcher also leaves the client unstarted when another device's earlier claim won, you switch the Dispatcher off, or the dashboard server stops while the claim travels.
At the start of a controlled dashboard shutdown, the server records the stop reason for sessions it watches, before waiting for HTTP requests.
If it exits before recording their final outcomes, the next Dispatcher records the interrupted sessions as stopped without counting them toward failure limits ([ADR 0220](../adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)).
While a session runs, the Dispatcher stops it itself as soon as its run no longer holds the claim: when another session's claim took the Task (recorded as lost), when the session released it unfinished (a failure), or when you released, cancelled or finished the Task (stopped, with its worktree kept).
It stops a session, or does not start its client, when its Task becomes a Feature, which is worked through its own Tasks: the Board here refuses to link a Task to a held one, but a paired device the claim has not reached yet does not, and sync brings that link.
The run is recorded as stopped, not failed, and its claim is released, even when it ends before the next check or at its time limit: a Feature's status follows its Tasks and is never read as the run's decision ([ADR 0250](../adr/0250-a-dispatched-run-whose-task-becomes-a-feature-is-stopped.md)).
At most one session keeps working on a Task; if two devices' clocks disagree, both may start and the second in order is stopped when the other's claim arrives.
On one device a Task has one session at a time, so a review never starts while its worker is still finishing, and a Task marked Blocked or waiting on another is not reviewed.
When a session's client ends, whatever it left running in its process group ends too (on Linux, macOS and inside WSL), and on Linux, macOS and inside WSL so does every process that carries its run's marker in its environment, such as the shell commands Cursor CLI runs in sessions of their own, so its worktree is not left in use.
On Linux and inside WSL the client runs under a [keeper](../adr/0501-a-keeper-ends-what-a-sessions-client-leaves-running.md), a small process that also finds and ends what hides from both, even when the dashboard has restarted.
Istaryo's learner and its Qdrant server, which a session may start, are left running.
An automatic update waits while a Dispatched session runs or is being started on the device, whoever started it, since a session can work for a long stretch without calling Istaryo ([ADR 0175](../adr/0175-releases-install-by-themselves-when-nothing-would-be-interrupted.md)).

## Temp folders and free space

Each run gets a temp folder of its own on disk, `~/.imprint/tmp/<run id>`, made private to you, and inside the WSL distribution's home for a project that lives there.
`TMPDIR`, `TMP` and `TEMP` point at it for the client and everything it starts, so build copies, package and build caches, Claude Code's scratch folder and Cursor CLI's sandbox folders land there rather than in `/tmp`, which WSL keeps in memory.
The prompt names the folder, and the `imprint-dispatch` skill tells sessions to build throwaway copies under `$TMPDIR`.
It also names the device and platform the session runs on; a worktree in a WSL distribution runs the session in Linux there ([ADR 0436](../adr/0436-agents-know-the-device-and-platform-they-run-on.md)).
When the run ends, however it ends (done, failed, stopped, past its time limit, or never started), the Dispatcher removes the folder after ending what the client left running, read-only files such as Go's module cache included.
Grok and OpenCode keep a run's conversation in that folder, so Istaryo takes it out first and learns it ([ADR 0478](../adr/0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)).
A folder its run's end could not remove, such as one still in use or one a crash left, Upkeep removes once that run is no longer under way; it removes only the folders of runs this device recorded, never another Istaryo data folder's.
The Dispatcher starts no session while the disk holding the run temp folders, or `/tmp`, has less than `dispatch.min_free_percent` free (10% by default, `0` never holds), here or in a running WSL distribution its projects live in.
The Board's strip and `istaryo tasks dispatch status` say which disk is short, in the same place as the daily limit; sessions already running go on.
[ADR 0324](../adr/0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md), [ADR 0325](../adr/0325-the-dispatcher-starts-no-session-while-the-temp-disk-is-nearly-full.md).

## Pass-overs and failures

The Dispatcher stores its runs in `data/dispatch.sqlite3` and their logs in `data/dispatch/`.
It uses Istaryo's end-of-run note tags to count review rounds and failures across paired devices.

When the Dispatcher passes over a Task, the server logs the reason once per workspace and Task while it stays a candidate with that reason.
It logs a changed reason or a subsequent start, and forgets the previous reason when the Task leaves the candidates.
The dispatch status command and the Board strip continue to show current reasons.

A failed start ends the current pass.
If two consecutive starts of the same Task on this device fail for the same reason, the Dispatcher assigns the Task to you and posts the reason in **Needs you**.
Unassign yourself or mark the Task **Ready for pickup** to let it try again.
Within the device’s consecutive failure count, failed starts count once per Task toward `dispatch.failure_limit` ([ADR 0279](../adr/0279-repeated-failed-starts-park-the-task.md)).

When a Cursor CLI run fails or stops, the Board comment uses the text of its last assistant event when available.
If that event has no text, the Dispatcher uses its usual result and log fallbacks.
A final-message file written by the client takes precedence.

## Symptoms

The Dispatcher also computes **symptoms**: deterministic signs that the flow has stopped moving a Task or a device ([ADR 0299](../adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)).
They reuse pass-over reasons, run records and landing state, and cache a `gh` check of each project's base.
Each has a `dispatch.mend.*` threshold:

- the same pass-over reason for one Task for `dispatch.mend.pass_over_minutes` (30 by default);
- `dispatch.mend.failures_in_a_row` (2) failed sessions in a row on the device;
- a failure-limit switch-off (`dispatch.mend.switch_off`), recorded when the Dispatcher switched the other roles off and over once you switch a role other than Mend on again. Manually switching roles off does not generate this symptom.
- a Done Task still waiting to land after `dispatch.mend.not_landed_hours` (2), unless it is **waiting for your merge**.
  That wait stays in [Waiting to land](landing.md) without triggering Mend, however long it takes.
- `dispatch.mend.deploy_conflicts` (2) times Land met conflicts on one Done Task within `dispatch.mend.deploy_conflict_hours` (24): each landing session that began with Git stopped on conflicts counts once.
  The symptom can appear on any paired device that has received the conflict notes and clears when the Task lands or the count in the window falls below the threshold;
- a failed CI result on the base, when `gh` is available (`dispatch.mend.ci_failed`). Mend checks completed push runs for the current remote head and reports one symptom per failing commit. The entry lists the failed, timed-out, startup-failure and action-required workflows. Land supplies the verdict for bases it already checks. `istaryo tasks dispatch status` waits for the check at most once every five minutes, the Board's strip refreshes it in the background, and Needs you shows the last answer.
- a recorded stopgap whose restore condition holds on this device (`dispatch.mend.stopgap_due`): the installed release carries the named Tasks or commits, or the date has passed; its mending asks the person to restore or keep ([ADR 0331](../adr/0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md)).
- failing checks on an open pull request of a Task's branch, or of the one Land keeps for it (`pr_ci_failed`, `dispatch.mend.pr_ci_failed`), with the pull request, its head, the failed checks and the failing tests or steps, read once from each failed run's log ([ADR 0327](../adr/0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md)).
  It comes with the same check as the base's CI, from the repository's open pull requests listed once for every Task branch;
- a pull request whose checks passed on an earlier head and fail on a head that only took in newer work from its base, by a clean merge or a rebase, while neither the base nor other pull requests fail the same way (`base_moved_broke`): a conflict in meaning git cannot see, such as a budget two changes each kept alone ([ADR 0328](../adr/0328-a-pull-request-that-passed-and-fails-once-its-base-moved-is-a-symptom.md)).
  Istaryo keeps each head's outcome, compares the two heads with git in this device's folder of the project, and names the Tasks behind the commits taken in; its mending looks for the conflict and names that work;
- the same check failing on the same test, or the same step, on two or more pull requests into one base within `dispatch.mend.base_flake_hours` (24): one `base_flake` symptom on the base that lists them, while their own symptoms wait under it.
  Its mending diagnoses once and files one Task; once that Task lands, Istaryo reruns each waiting run once through `rerun_ci`'s checks, and comments on the Task of each pull request whose run cannot hold the fix that its next worker should take the base in.

- landed work that waits for a release (`release_due`, `dispatch.mend.release_due`): Tasks a stopgap on this device waits for, or Done Tasks tagged `needs-release`, when the base's latest CI run passed on a commit that carries them all and no release or prerelease carries that commit ([ADR 0332](../adr/0332-mend-offers-the-person-a-prerelease-when-landed-work-waits-for-a-release.md)).
  With Mend on, its mending's start checks again and asks you, once per commit, on a Backlog Task that names the Tasks, the commit and the CI run: build a prerelease from `<base>@<sha>`, or not now. The Question always waits.
  On your yes, while the base is still at that commit, Istaryo runs the project's release workflow on the base once (`istaryo tasks dispatch release-workflow <project> [file]`, default `release.yml`), says when the run starts and when the release is published, and tells you once if it fails, never running it again by itself. After "Not now" it offers again for a newer green commit, not before a day has passed. Installing stays yours.
Symptoms show on the Board's Dispatcher strip, in `istaryo tasks dispatch status`, and in Needs you's **Symptoms** group with their facts and age, whether or not Mend is on.
Each disappears when its cause clears.
While concurrency is full or a limit holds the Dispatcher, it starts nothing but still checks each Task it passed over: one no longer in line is forgotten, and one passed over for its project's folder or for work missing from this device is checked again, so its symptom ends when that is fixed.

## GitHub budget

Every `gh` call Istaryo makes goes through one gate that counts it and keeps within your GitHub account's hourly budget, which every device, agent session and terminal signed in as you shares ([ADR 0326](../adr/0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md)).
Before background polling (the CI symptom above, pull-request reads for the strip, Needs you, Land's line-up and the Shepherd) it reads what is left with `gh api rate_limit`, which GitHub does not count, at most once a minute.
While less than `dispatch.github.floor` percent (20 by default) of a budget is left, that polling waits until GitHub's reset, and the strip and status say so once.
What you ask for and merges in progress still go through: opening or editing a pull request, a landing under way, the approval check before a merge, Land's base CI check and Mend's CI rerun.
When GitHub refuses a call for a rate limit, every call of that kind (REST or GraphQL) waits until the time GitHub gives: the budget's reset when it is spent, a retry-after when GitHub names one, else a minute that doubles while GitHub keeps refusing.
One list of a repository's open pull requests, asked at most every five minutes, answers every open Task branch there; a branch with none open is asked about alone.
`istaryo tasks dispatch status`, the Board's strip and Settings' Dispatcher section show this device's `gh` calls in the last hour and each budget left with the time it resets.
