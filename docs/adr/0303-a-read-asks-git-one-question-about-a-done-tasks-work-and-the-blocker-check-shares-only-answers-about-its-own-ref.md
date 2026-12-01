---
title: ADR 0303 — A read asks git one question about a Done Task's work, and the Blocker check shares only answers about its own ref
description: On a Board or Needs-you read, landing and the Blocker check name a work commit in one git call, the ancestry probe that also says whether the commit is here, and leave an answer that needs a second question to the background; the Blocker check takes a landing answer only when landing compared the work with the ref the check reads, so a base tracking a differently named upstream shows no false Blocker row.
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

A read (an answer computed within `READ_BUDGET`) asks git nothing further about that commit. An answer that needs a second question about it, whether its branch was pushed somewhere that holds it, whether it conflicts with the base, or whether a commit naming the Task brought its content (a squash), is left to the background refresh, as when the read's time runs out: the read serves the answer it held, this device's stored one, or **unknown here**. Conflict answers are kept for the process by folder, base commit and work commit, so the next read takes the background's answer without git.

**The Blocker check shares only answers about its own ref.** A landing answer records `as_guard`: whether the ref it took the base's commit from (`<remote>/<base>` when present, else the local branch) is the ref the Blocker check reads for that base (`git.upstream_ref`, from the read's one listing of the repository's branches). `landing.settled` passes on only such answers. Where they differ, a base tracking a differently named upstream, or no upstream while the folder's branch tracks one, the Blocker check asks git itself. The background refresh re-evaluates `as_guard` for each landed answer it keeps, from the same listing, and stores it when it changed.

Landing's own answer is unchanged: it still compares the work with the ref Deploy pushes to, and Deploy's and Land's decisions are unchanged.

## Rejected alternatives

- **Comparing landing's work with the base's upstream, as the Blocker check does.** It would end the false row too, but landing's "waiting for Land" and Deploy's merge are about `<remote>/<base>`, where Deploy pushes; a landing answer about another branch could say "landed" while Deploy still merges the work into `<remote>/<base>`.
- **Comparing the tip commits instead of the refs.** Every push to the base would make the answers differ until the next background refresh, so warm reads would ask git about every Blocker again; the refs change only when the repository's configuration does.
- **Checking the Blocker check's ref on every read.** Exact after an upstream change, but it costs the folder lookup and the branch listing per project on every warm read (about half a second through WSL), which ADR 0302 measured warm reads without.
- **A provisional reason on a read** (say "waiting for your merge" until the conflict probe runs). It would show one reason and then another, and tell the person to merge work that conflicts; **unknown here** or the stored answer does not claim what was not asked.
- **One `merge-tree` instead of the ancestry probe.** Its exit code says whether the work is here and whether it conflicts, but a clean merge that leaves the base's tree unchanged is the same for work in the base's history and for work cherry-picked into it, and ADR 0286 counts only the first as landed without merge evidence.

## Consequences

- A cold Needs-you read names each Blocker commit in one git call per repository and base; warm reads name it in none.
- On a fast machine, a Task new to Done whose answer is not landed now shows its stored answer, or **unknown here**, until the background refresh answers, usually within seconds; before, a read computed it when git was fast enough for `READ_BUDGET`. Landed answers are still computed on the read.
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
- 205 tests across `test_dispatch_deploy`, `test_dispatch_landed`, `test_landing`, `test_needs_you`, `test_dispatch_remote`, `test_dispatch_unlanded`, `test_dispatch_pull_requests` and `test_dispatch_guards` pass.
