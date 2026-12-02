---
title: ADR 0286 — Squash-merged, cherry-picked and PR-merged work counts as landed
description: Deploy and Blocker checks treat a Task's work as in a base when the checkpoint commit is an ancestor, when a recorded landing commit is, or when merge evidence and a no-op merge-tree -Xours agree that bringing the work in would change nothing.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "already in the base": ancestry alone is replaced by one `landed` check that also recognises squash, cherry-pick and pull-request merges
  - [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) — its Blocker rule: a Done Blocker's work counts once `landed` is true for the Task's base (and the project's main base when the recorded base is another Task's branch)
- Amended by:
  - [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) — work outside the base's history is judged by the Task's own changes since its branch was made, a naming commit counts back to the newest revert, and the same changes or a rebase with verified commit matches count too ([ADR 0319](0319-rebase-landing-verifies-each-commit-and-fetch-freshness-names-the-base.md))
- Related: [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (never deploy into a Task's branch), [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) (Task-branch bases wait for the person), [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) (lasting Task-base refusals; a Dispatcher pass re-checks them for an already-in landing), [ADR 0282](0282-deploy-waits-for-a-tasks-blockers-to-land.md) (Deploy and the Shepherd wait for Blockers to land, by this same check)

## Context

Imprint decided that a Task's work was in its base only when the Task's last checkpoint commit was an **ancestor** of the base: Deploy's "already in" note ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)) and the Blocker check ([ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)). Work merged any other way was never recognised. That covered a GitHub squash merge, a cherry-pick, a rebase merge, and a merge from a differently named branch. On 2026-11-30:

- **T-byg45** was squash-merged through PR #41 as `0f1611f` on `dev`. Its last checkpoint commit did not exist in the repository; the branch tip on origin was elsewhere. **T-gcx0k** was passed over on every pass as waiting for T-byg45 to reach `dev`, which ancestry would never see. Deploy kept T-byg45 as a candidate forever.
- **T-xstep** (gdpr-web-compliance) went to `main` through PR #83, cherry-picked from a differently named head branch. Deploy still listed it, and Needs you told the person to merge it into `main`, while its recorded base was another Task's branch ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)).

Signals measured the same day (git 2.53): for those two Tasks, `git merge-tree --write-tree -Xours <base> <work>` equalled the base's tree, and commits in the base named the Task id or branch; for an unmerged control, the no-op content check failed and no commit named it. Nine other stuck gdpr Tasks correctly failed the content check (6–45 files would change) with no naming evidence.

## Decision

**One `landed` check.** `guards.landed` / `guards.landing` decide whether a Task's work is in a branch tip. Deploy's already-in path and ADR 0254's Blocker check both use it. It is true when:

1. the work commit is an ancestor of the base (as before); or
2. a landing commit recorded on the Task (the checkpoint's `commit` after a hand squash, cherry-pick or PR merge) is an ancestor of the base; or
3. there is **evidence** that it was merged, **and** merging adds nothing: a commit in the base made after the Task's creation names the Task id or its branch (including the `Task/<id>` form GitHub squash titles use), or its GitHub PR (where `gh` is available) is merged with a merge commit in the base. "Adds nothing" means `git merge-tree --write-tree -Xours <base> <work>` gives the base's tree. Overlapping hunks resolve to the base's newer side, so later fixes on the base do not hide a landing.

Evidence alone is not enough (a partial squash must not count). Content alone is not enough (a never-merged branch whose every hunk conflicts with the base must not count).

**Missing work commit.** When the checkpoint commit is not in the repository, the check uses the Task branch's remote tip after a fetch (Deploy / dispatch) or the remote-tracking tip already here (Board reads).

**Task-branch recorded base.** When the Task's recorded base is another Task's branch, Deploy never merges into it ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md), [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md)). It still checks the project's main base: if `landed` there, it writes the normal already-in note (citing the evidence commit as `through …, squash/cherry-pick` when that path applied) and leaves candidates. A Dispatcher pass re-checks a lasting Task-base refusal for that landing ([ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md)). Blocker checks likewise accept landing in the project's main base when the waiting Task's recorded base is a Task branch.

**Hand merges.** The built-in `imprint-tasks` skill records the landing commit as the checkpoint's `commit` after a squash, cherry-pick or PR merge done by hand, so path 2 applies without waiting for evidence.

## Rejected alternatives

- **Ancestry only (status quo).** The live T-byg45 and T-xstep cases never clear; Blockers behind squash-merged work stall Features.
- **Content alone (`merge-tree -Xours` equals base).** A never-merged branch whose every hunk conflicts with later base changes would falsely count as landed.
- **Evidence alone (commit or PR naming the Task).** A partial squash that lands only some of the work would falsely count as landed.
- **Looking up every merged PR by Task id on GitHub.** Commit-message evidence already covers differently named head branches (T-xstep); a broad `gh` search per Task is slower and needs network on Board reads.

## Consequences

- Squash-merged, cherry-picked and PR-merged Tasks get Deploy's already-in note and leave candidates and Needs you; Blockers behind them become takeable once the base holds the work.
- `merge-tree` and a bounded `git log --grep` run when ancestry fails; answers for a (folder, work, tip, Task) are kept for the process until the tip moves.
- A Task-branch lasting refusal is still cheap on Board reads; only a Dispatcher pass re-checks it for an already-in landing on the project base.
- Agents who merge by hand should checkpoint the landing commit so ancestry alone succeeds thereafter.

## Invalidation conditions

- If git older than 2.38 (no `merge-tree --write-tree`) must be supported, then another content check is required or the evidence path is limited to recorded landing commits and ancestry.
- If repositories routinely land work under messages that name neither the Task id nor its branch, and without a PR head that matches the Task branch, then another evidence source is required.
- If `merge-tree -Xours` no-ops become common for unfinished work that only conflicts with the base, then the evidence requirement must be tightened further.

## Validation

`tests/test_dispatch_landed.py` covers: squash with a later change to the same lines (landed); cherry-pick (landed); rebase merge (landed); evidence with only part of the work merged (not landed); a never-merged conflicting branch with no evidence (not landed); a recorded landing commit (landed); missing local commit with the branch tip on the remote (landed). Existing Deploy and Blocker suites still pass on Linux (WSL). Live clearing of T-byg45 / T-xstep on the Windows device is recorded on the Task when Deploy runs with this code.
