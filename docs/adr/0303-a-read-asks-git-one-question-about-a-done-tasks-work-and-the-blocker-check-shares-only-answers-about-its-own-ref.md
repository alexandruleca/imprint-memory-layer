---
title: ADR 0303 — A read asks git one question about a Done Task's work, and the Blocker check shares only answers about its own ref
description: On a Needs-you read, landing and the Blocker check name a Blocker's commit in one git call, the ancestry probe that also says whether the commit is here, asked at a base commit the Blocker check compares it with, and leave an answer that needs a second question, or another base commit, to the background; the Blocker check takes a landing answer only when landing compared the work with the ref the check reads, so a base tracking a differently named upstream shows no false Blocker row.
---

- Status: Accepted
- Date: 2026-12-01
- Amends:
  - [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md) — which answers a read computes (one question about the work; the rest in the background) and which landing answers the Blocker check takes (only those about its own ref)
- Related: [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) (Blocker checks), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (the `landed` check), [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) (landing answers)

## Context

T-9chy8's review (basalt-review on c926da55, 2026-12-01) left two findings open after ADR 0302 landed as 3fbb3230:

- **A false Blocker row.** Landing compares a Done Task's work with `refs/remotes/<remote>/<base>`, the ref Deploy pushes to. The Blocker check (`guards._tip`, `git.listed_tip`) reads the branch the base's `branch.<base>.merge` names. With local `dev` tracking `origin/integration`, which holds a Blocker's work while `origin/dev` does not, landing says "not landed", `landing.settled` passed that on, and Needs you showed "Waiting for T-… to reach this Task's base" although the Blocker check alone found the work there.
- **More than one git call per Blocker commit.** T-9chy8's criterion was one git call per repository and commit on a read. On the real-repository fixture in `tests/test_dispatch_remote.py`, a cold Needs-you read on 3fbb3230 named the Blocker's commit four times: `cat-file -e` in `work_commit`, `cat-file -e` again in `guards.landing`, `merge-base --is-ancestor`, and landing's conflict probe, `merge-tree --write-tree`. Through WSL each is about a quarter of a second.

## Decision

**One question about the work on a read.** Whether a commit is in a base's history is asked as `git merge-base --is-ancestor <commit> <tip>` (`guards.in_history`), and its exit code also says whether the commit is here: 0 in the history, 1 here but not in it, 128 not here. A yes or no is kept for the process by folder, commit and tip commit, since it never changes for those two commits; "not here" is not kept, so a fetch that brings the commit is seen at the next read. `work_commit`, `guards.landing` and `recorded_landing` take it when they are given the base's commit, so landing's answer and the Blocker check of one read, and later reads, share one call. Deploy's own calls, which pass a ref name, check presence as before.

On a Needs-you read, which checks Blockers after computing landing within `READ_BUDGET`, landing asks about a commit the read's Blocker checks name only at a base commit those checks compare it with, and nothing further. Before landing, the read lists the open Tasks whose Blocker rows it checks, by Blocker commit; landing resolves the base commits each one's check compares with (`guards.blocker_tips`), through the check's own per-read lookups, so the check asks git nothing twice. When landing's base commit is not one of them, its answer waits for the background, and the Blocker check asks its one question. This happens with a base that tracks a differently named upstream, where landing reads `<remote>/<base>` and the check reads the upstream, or with a waiting Task whose recorded base is another branch. A commit the probe finds missing stays missing for the rest of the read, so the Blocker check does not ask again; with no work to compare, it takes only a recorded landing, as `guards.landing` would after asking. An answer that needs a second question about it, whether its branch was pushed somewhere that holds it, whether it conflicts with the base, or whether a commit naming the Task brought its content (a squash), is left to the background refresh, as when the read's time runs out: the read serves the answer it held, this device's stored one, or **unknown here**. Other Done Tasks, and reads that check no Blockers (the Board, Dispatcher passes), compute their whole answer within the budget as before. Conflict answers are kept for the process by folder, base commit and work commit, so the next read takes the background's answer without git.

**The Blocker check shares only answers about its own ref.** A landing answer records `as_guard`: whether the ref it took the base's commit from (`<remote>/<base>` when present, else the local branch) is the ref the Blocker check reads for that base (`git.upstream_ref`, from the read's one listing of the repository's branches). `landing.settled` passes on only such answers. Where they differ, a base tracking a differently named upstream, or no upstream while the folder's branch tracks one, the Blocker check asks git itself. The background refresh re-evaluates `as_guard` for each landed answer it keeps, from the same listing, and stores it when it changed.

Landing's own answer is unchanged: it still compares the work with the ref Deploy pushes to, and Deploy's and Land's decisions are unchanged.

## Rejected alternatives

- **Comparing landing's work with the base's upstream, as the Blocker check does.** It would end the false row too, but landing's "waiting for Land" and Deploy's merge are about `<remote>/<base>`, where Deploy pushes; a landing answer about another branch could say "landed" while Deploy still merges the work into `<remote>/<base>`.
- **Comparing the tip commits instead of the refs.** Every push to the base would make the answers differ until the next background refresh, so warm reads would ask git about every Blocker again; the refs change only when the repository's configuration does.
- **Checking the Blocker check's ref on every read.** Exact after an upstream change, but it costs the folder lookup and the branch listing per project on every warm read (about half a second through WSL), which ADR 0302 measured warm reads without.
- **A provisional reason on a read** (say "waiting for your merge" until the conflict probe runs). It would show one reason and then another, and tell the person to merge work that conflicts; **unknown here** or the stored answer does not claim what was not asked.
- **One `merge-tree` instead of the ancestry probe.** Its exit code says whether the work is here and whether it conflicts, but a clean merge that leaves the base's tree unchanged is the same for work in the base's history and for work cherry-picked into it, and ADR 0286 counts only the first as landed without merge evidence.

## Consequences

- A cold Needs-you read names each Blocker commit in one git call per repository, at the base commit the Blocker check compares it with; warm reads name it in none. The check asks once per base commit it needs, so a Blocker shared by Tasks on different bases, or a Task stacked on another Task's branch that also takes the project's base, costs one call per base commit. A squash-merged Blocker whose work the check finds only through a commit naming its Task still costs the check's `merge-tree` content probe once, as before; the answer is then kept for the process.
- On a fast machine, a Blocker new to Done whose answer is not landed shows its stored answer, or **unknown here**, in Needs you's Waiting to land until the background refresh answers, usually within seconds; before, the read computed it when git was fast enough for `READ_BUDGET`. The same holds for any answer about a Blocker whose landing base commit is not the one its check compares with, landed or not. Every other Done Task's answer is still computed on the read.
- Every caller that passes the base's commit asks one `merge-base` where it asked `cat-file` and then `merge-base`.
- In a repository whose base tracks a differently named upstream, Needs you's Blocker rows cost the Blocker check's own git calls on each read until a Blocker's work reaches that upstream (ADR 0302's kept Blockers).
- Stored landing answers written before this record carry no `as_guard`: until the first background refresh after the update re-evaluates them, the Blocker check asks git about their Blockers, and that refresh rewrites each landed setting once.

## Invalidation conditions

- If Deploy pushes to the base's upstream rather than `<remote>/<base>`, compare landing with the upstream too and drop `as_guard`.
- If git gains one read-only command that answers ancestry and conflicts together, ask it on the read and compute not-landed reasons there again.
- If Tasks new to Done showing **unknown here** for the length of a background refresh becomes a complaint, compute the conflict probe on the read and relax the one-question bound for the Task's own answer.

## Validation

T-2s6s3, 2026-12-01, on Linux (WSL Ubuntu-26.04, Python 3.12):

- `tests/test_landing.py` `LandingFollowsItsBase.test_a_base_tracking_a_differently_named_upstream_shows_no_false_blocker_row`, over real repositories, fails on 3fbb3230 with the false Blocker row and passes here; `test_a_kept_landed_answer_stops_counting_once_its_base_tracks_another_upstream` covers the background's re-evaluation, and `OneQuestionAboutTheWork` the probe's three answers and the deferred conflict probe.
- `tests/test_dispatch_remote.py` `BlockerBaseTests.test_needs_you_asks_git_once_per_commit_for_every_task_and_never_the_network` counts every git call on the read's thread whose arguments name the Blocker's commit: four on 3fbb3230 (two `cat-file -e`, `merge-base --is-ancestor`, `merge-tree --write-tree`), one here (`merge-base --is-ancestor`), and none on the next read.
- landing-blocker-review's finding on c27da00b, reproduced from a cold start: with local dev tracking origin/integration, the read asked `merge-base --is-ancestor` at origin/dev for landing and again at origin/integration for the Blocker check. Three tests now count from a cold start, before anything warms a cache, and each fails on c27da00b with two calls and passes here with one:
  - `BlockerBaseTests.test_a_cold_read_names_the_commit_once_when_dev_tracks_a_differently_named_upstream` (the call is at origin/integration's commit).
  - `BlockerBaseTests.test_a_cold_read_names_a_commit_missing_here_once` (a Task with a recorded base, whose check asks git).
  - `LandingFollowsItsBase.test_a_base_tracking_a_differently_named_upstream_shows_no_false_blocker_row`, which now reads first and calls the guard after.
- `test_dispatch_shepherd` and `test_needs_you` pass: a Done Task that is no Blocker still shows its reason on the first read.
- On 41682c85, 240 tests pass: `test_dispatch_deploy` (43), `test_dispatch_landed` (8), `test_landing` (30), `test_needs_you` (34), `test_dispatch_remote` (34), `test_dispatch_unlanded` (6), `test_dispatch_pull_requests` (22), `test_dispatch_guards` (30), `test_dispatch_shepherd` (22) and `test_dispatch_base` (11).

Natively on Northrend (Windows 11, the installed runtime's Python 3.13 venv, projects in WSL Ubuntu-26.04), as ADR 0302's Validation did: a read-only SQLite backup of the live data taken at 15:42, a copy of it for each code version, the live transcripts and project repositories; `GET /api/tasks/needs-you` through FastAPI's test client; git subprocesses counted on the read's thread, not the background refresh's:

| Read | dev 3fbb3230 | this record (8dcf2ac0) |
|---|---|---|
| First read in a process | 35.0 s, 119 git calls; background 287 s | 24.7 s, 71 git calls; background 168 s |
| Warm (three reads) | 1.38-1.86 s, 2 git calls each | 1.18-2.02 s, 2 git calls each, while dev's run used WSL alongside; alone 0.97-1.36 s |
| Cache older than its TTL | 1.67 s; background 53 s | 1.70 s (alone 1.50 s); background 23 s |
| After a restart (stored answers) | not measured | 9.8 s, 27 git calls; background 44 s |

- The warm reads listed the same 85 rows on dev and here, identical row ids. After the restart there were 84: the missing row was an agent waiting for an answer, which comes from live sessions, not landing.
After the tip rule, again natively on Northrend, from a fresh read-only backup taken at 16:40, with the same script and one code version at a time:

| Read | dev 3fbb3230 | 41682c85 |
|---|---|---|
| First read in a process | 29.7 s, 119 git calls; background 243 s | 23.2 s, 72 git calls; background 153 s |
| Warm (three reads) | 1.37-1.92 s, 2 git calls each | 1.04-1.32 s, 2 git calls each |
| Cache older than its TTL | 1.61 s; background 44 s | 1.40 s; background 26 s |

- The warm reads listed 84 rows on both. The row ids matched except one `answer:` row, an agent waiting for an answer: its id carries the time of the live session's last turn, which moved between the two runs.

- Not verified: the desktop app over HTTP, and a repository whose base tracks a differently named upstream on Northrend's data (whether any of its projects does was not checked); the tests above cover that case on Linux.
