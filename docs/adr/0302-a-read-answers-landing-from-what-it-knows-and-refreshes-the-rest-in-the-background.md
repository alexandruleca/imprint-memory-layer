---
title: ADR 0302 — A read answers landing from what it knows and refreshes the rest in the background
description: A landed answer stays for the same work without asking git; a read computes only the answers it has none for, within one second, serves the rest as they stand, and leaves every answer not landed to one background refresh; Needs you's Blocker rows take these answers; so Needs you, Board reads and Dispatcher passes no longer wait for git on every Done Task.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — how the cached answers are kept and refreshed: a read no longer recomputes every Done Task when the cache is a few minutes old
- Amended by:
  - [ADR 0303](0303-a-read-asks-git-one-question-about-a-done-tasks-work-and-the-blocker-check-shares-only-answers-about-its-own-ref.md) — a read asks git one question about a Done Task's work and leaves the rest to the background; the Blocker check takes only landing answers about the ref it reads
- Related: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (the `landed` check), [ADR 0289](0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md) (Dispatcher passes read the same counts)

## Context

T-9chy8 set Needs you a target of two seconds on Northrend, where projects live in WSL and every git call goes through `wsl.exe`, about a quarter of a second each. ADR 0288's landing cache kept its answers for 180 seconds, then a read recomputed every Done Task. On a snapshot of Northrend's data on 2026-12-01 that came to 187 Done Tasks, 157 of them landed, and about 13 git calls each:

- one Needs-you read on dev's code took 630 seconds and made 2,509 git calls;
- the cache was stamped when the computation started, so after 630 seconds it was already older than 180 and the next read started again.

Board reads (`attach`) and every Dispatcher pass with Work on (`paused`) call the same refresh, so they stalled the same way. The installed release (v0.68.0-dev.1) predates landing and answered Needs you in 1.5 to 2.5 seconds.

## Decision

**A landed answer stays for the same work in the same base.** An answer records what it was computed from (the Task's checkpoint commit and branch and its recorded landing, ADR 0286) as `inputs`, and the repository and base it is about as `target`. Both are kept in memory and in this device's `landing:<task>` setting. A read serves a landed answer for the same inputs as it stands. The background refresh keeps it only while the Task's work would still land in that repository and base, which costs two git calls per project for the folder and its branch listing. When the project's base changes (its folder moves from `dev` to `main`), the answer is computed again. Work that reached a base does not leave it.

**A read spends at most one second of git.** When the cache is not fresh:

- an answer it has (the cache expired, nothing else changed; or a landed answer for the same work) is served as it stands;
- an answer the read has none for (a Task new to Done, every answer after a restart, or every one not landed after Deploy was switched on or off) is computed within `READ_BUDGET` (one second), with git's reads kept local and bounded by what is left of it ([`git.local_reads`](../../imprint/dispatch/git.py));
- an answer the time ran out for keeps this device's last stored answer, or shows **unknown here** until one exists.

**One background refresh checks the rest.** What a read left goes to one thread per workspace. Without a budget, it keeps the landed answers whose target is unchanged, computes every other answer, and replaces the cache when it finishes. A read that ran meanwhile keeps the background's newer answers. `force` still computes every answer at once.

**Needs you's Blocker rows take these answers.** A landing answer records whether it is about the project's own base. A Blocker check of a Task on that base takes a Done Blocker's landed answer without git, and a not-landed one only when its reason was reached after asking whether the work is in that base: waiting for Land, waiting for your merge, conflicts, stacked, not pushed. "No folder or remote" and "unknown here" are left to git: the Blocker check reads local refs, where a repository with no upstream can hold the work. A Task on another Task's branch takes only a landed answer, since its base may hold a Blocker's work already. A Task on any other base asks git as before. A Blocker whose work reached a base is not asked about again for that base, by the folder and the base's name, so a changed base asks again. The Dispatcher's and Land's own Blocker checks still ask git every time.

**Unchanged answers are not written again.** A setting is written only when its answer or inputs changed, so 187 Done Tasks do not rewrite and sync 187 settings every few minutes.

## Rejected alternatives

- **A longer TTL.** It would postpone the same ten minutes, and a stale-at-birth stamp would still restart it.
- **Batching the git calls** (one `rev-list` of the base, one `cat-file --batch-check`). It would cut the cost of each refresh but not take it off the request path; most of the 2,509 calls were for Tasks whose answer could not change.
- **Computing landing only in the background, with reads never asking git.** A read after a Task moved to Done, or after Deploy was switched, would show a stale or unknown answer even where git answers in milliseconds. The budget keeps inline answers where git is fast (Linux, macOS, the tests) and caps them where it is not.
- **Checking a landed answer's base on every read.** Exact after a base change, but it costs a folder lookup and a branch listing per project on every read (about half a second each through WSL). The background refresh checks it at most a few minutes later.
- **Trusting another device's landed answer.** It is shown for projects this device has no folder for, as before, but only this device's own answers are reused without asking git.

## Consequences

- Needs you, Board reads and Dispatcher passes pay at most one second for landing; on Northrend they no longer wait minutes.
- After a restart, or after Deploy is switched, some not-landed answers can show their last stored answer, or unknown here, until the background refresh finishes.
- After a project's base changes, a landed answer and the Blocker rows that take it can show the old base's answer until the next background refresh, at most a few minutes.
- A base whose history is rewritten so that landed work leaves it keeps showing that work as landed until the Task's checkpoint or recorded landing changes.
- A Blocker row on Needs you ("Waiting for … to reach this Task's base") can outlast the Blocker's landing by the age of its landing answer, a few minutes at most, until the background refresh. The Dispatcher does not wait for that: it asks git itself.

## Invalidation conditions

- If landed work leaving a base becomes a real case (force-pushed bases), add the base's tip to the inputs of a landed answer.
- If one second is too little for the reads where git is fast, or too much for the dashboard, change `READ_BUDGET`.
- If a background refresh itself takes longer than the TTL routinely, batch its git calls (the rejected alternative above).

## Validation

T-9chy8, 2026-12-01, natively on Northrend (Windows 11, the installed runtime's Python 3.13 venv, projects in WSL Ubuntu-26.04) against a read-only SQLite backup of the live data, with the live transcripts and project repositories. `GET /api/tasks/needs-you` went through FastAPI's test client, and every git subprocess on the read's thread was counted:

| Read | dev before this record | this record |
|---|---|---|
| First read in a process | 630 s, 2,509 git calls | 18.4 s, 116 git calls; the rest in the background (62 s) |
| Warm (three reads) | every read recomputes, about 630 s | 0.63-0.80 s, no git |
| Cache older than its TTL | about 630 s | 0.95 s, no git; refreshed in the background (44 s) |
| After a restart (stored answers) | about 630 s | 4.2 s, 22 git calls; then 0.75 s, no git |

- After the review's fixes (base check in the background, "no folder or remote" left to git), measured again on a fresh snapshot (81 rows, 2026-12-01 13:20): the first read took 40.2 s and the background 250 s; warm reads 1.17-1.64 s with 2 git calls; the cache older than its TTL 1.69 s; after a restart 5.7 s, then 1.17 s. The 81 rows were the same on every warm read.
- The installed release (v0.68.0-dev.1, before landing) answered the live endpoint over HTTP in 1.5-2.5 s warm.
- The warm reads listed the same 53 rows each time. Rows with Needs you's Blocker check taking landing answers and rows with it asking git were identical in one process. The one row that differed from the first read was an agent waiting for an answer, which comes from live sessions.
- Python: `tests/test_landing.py` covers a landed answer kept from memory and from the stored setting after a reset, an old answer served while the background refreshes it, a read that runs out of its budget, unchanged answers not written again, `settled`, and the Blocker rules for a Task on the project's base, on another Task's branch and on another base. `tests/test_dispatch_remote.py` covers Needs you's Blocker rows ending once landing refreshes after the base moves, and no git about a landed Blocker once the base moves on. All of these fail on the code before this record. The review of b5d963df found two more gaps, now covered by `LandingFollowsItsBase` over real repositories (both fail on b5d963df): a landed answer and a landed Blocker kept after the project's folder moved from `dev` to `main`, and a false Blocker row in a repository with no upstream. 259 tests across landing, Needs you, the Dispatcher's remote, landed, unlanded, pull-request, shepherd, loop and deploy modules, and `tasks_tool`, pass.
