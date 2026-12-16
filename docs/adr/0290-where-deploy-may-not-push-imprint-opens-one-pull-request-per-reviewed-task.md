---
title: ADR 0290 — Where Deploy may not push, Imprint opens one pull request per reviewed Task
description: For a Task a Dispatched review passed whose base is the remote's default branch that Deploy may not push to (or any default branch for the Shepherd), Imprint opens one GitHub pull request into that base with the device's gh, from the Task's branch or, when that branch is stacked, from a land branch of only the Task's own commits, and treats the person's merge on GitHub as the Task landing.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "When it cannot": a base that is the remote's default branch gets a pull request for the person to merge, not only a comment
  - [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) — its "What it flags": a reviewed Task whose base is the remote's default branch gets a pull request as well as its Needs-you entry; the Shepherd still never merges there
- Amended by:
  - [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) — Dispatched landing sessions; the "Deployed" note pairs the reviewed and landed commits, so a Task landed through its land branch's merge counts for the Tasks it blocks (the gap its Consequences name)
  - [ADR 0321](0321-land-integrates-adrs-before-publication.md) — use an integrated PR head when ADR numbering or index reconciliation changes the landing tree
  - [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) — one pull request per Feature where Imprint cannot push, unless a project setting keeps one per Task
- Related: [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (new Task branches start from the project's main branch), [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) (a failed deploy waits), [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) (lasting refusals and PR lookups), [ADR 0282](0282-deploy-waits-for-a-tasks-blockers-to-land.md) (Blockers land first), [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (what counts as landed), [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) (Needs you's Waiting to land)

## Context

Deploy ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)) never pushes to the remote's default branch unless `dispatch.deploy_branches` lists it, and the Shepherd ([ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md)) never does. For such a Task both left one comment to the person, "will not deploy it: its base is the remote's default branch", with a compare link, and a Needs-you entry. gdpr-web-compliance works from `main`, and CI passing on its `main` deploys to production, so that base stays unlisted.

On 2026-11-30 that path left ten reviewed gdpr-web-compliance Tasks off `main` for over a day. Landing them by hand took one session about an hour: 14 commits cherry-picked onto a branch from `main`, five conflicts and a missing import, as pull request #84. Most of the work came from stacked branches: Task branches made from other Tasks' branches, which carried unfinished work (T-trg22 and T-6wzf7 in Backlog, T-g3g7w only partly on `main`) that merging the branches whole would have shipped. Only each reviewed Task's own commits went into #84. [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) stops new stacking, but stacked branches already on the Board remain.

Asked how reviewed work should reach a base Deploy may not push to, the owner chose (2026-11-30, 23:20) **"PR per Task"**: Deploy opens one GitHub pull request per reviewed Task, with the Task id in its title, and the person merges it; the merge counts as landing.

The device's `gh`, signed in by the person, already finds a Task branch's pull request for the Shepherd ([`prs.py`](../../imprint/dispatch/prs.py)), and [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) recognises squash, cherry-pick and pull-request merges as landed.

## Decision

**When.** A Task a Dispatched review passed (Deploy's own Tasks, `via` review), whose base, the branch Deploy would merge into, is one the merging role may not push to: the remote's default branch that `dispatch.deploy_branches` does not list for Deploy, or any default branch for the Shepherd. The device must have `gh` and the remote must be on GitHub. Its Blockers must have landed in that base first ([ADR 0282](0282-deploy-waits-for-a-tasks-blockers-to-land.md)). A Task whose recorded base is another Task's branch is taken into the project's main base this way when that main base is one the role may not push to. Without `gh`, or on another host, the comment with a link stays as it was. A base Deploy may push to is merged as before. An approved pull request the Shepherd may not merge is left as it was: it already is one.

**The head.** The Task's own branch, unless it is **stacked**: its recorded base is another Task's branch, or another Task of the project has its last checkpoint commit in `<base>..<work>`. A stacked Task's head is `land/<task-id>-<slug>` (the slug of its branch), cut from `<remote>/<base>` in a throwaway detached worktree, with only the commits whose message names the Task (its id, its branch or `Task/<id>`) cherry-picked with `-x`. Before a branch that is not stacked is offered, `git merge-tree` checks it against the base. A conflict sends the Task back to Ready, as Deploy's merge conflict does. When a stacked Task's own commits do not apply, no pull request is opened. The Task tells the person which files **conflict with the base**, under Needs you's Waiting to land, and waits until it changes. A stacked branch with no commit naming the Task gets the same kind of note, because Imprint cannot tell its work from the rest. When its own commits change nothing on the base (cherry-picked there by hand, as in #84), the Task gets Deploy's "Deployed" note, "already in".

**The pull request.** Its title is `<task-id>: <title>`. Its body names the Task and its project and links the Task on the Board of the device's dashboard (`/agents/?task=…#board`). It also names the review that passed it, quoting the reviewing agent's comment, lists the commits it brings (short id and subject), and for a stacked branch, lists what it leaves out and why. Imprint pushes the head without force: nothing when the remote has the reviewed commit already, a fast-forward otherwise. Then `gh pr create` opens the pull request. A note to the person says it waits for them to merge it on GitHub, with its link, and Needs you's **Waiting to land** ([ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md)) lists the Task as waiting for their merge, with that link. Imprint's note about the pull request comes before the checks Waiting to land makes of the Task branch (stacked, not pushed, conflicting): the pull request's own branch answers them. The run record's outcome is `pull-request`.

**One per Task.** Deploy finds the pull request by its head with `gh pr list --head`: the open one, else the last merged, else the last closed.
- **Open, Task unchanged:** the Task is skipped in Deploy's candidates. GitHub is asked whether it is still open at most every five minutes (`prs.TTL`).
- **Open, Task changed** (a checkpoint, a move, anything the person did): the Task's new commits reach the head, pushed onto the Task branch or cherry-picked onto the land branch, never forced. The body's commit list is replaced (`gh pr edit`), and a note says it was updated. When nothing is new, the Task is held again.
- **Merged:** with its merge commit in the base, the Task is landed. Deploy's "Deployed" note names the pull request and its merge commit, and the spent branches are deleted from the remote. A branch that is not stacked counts by [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md)'s check, whatever the merge style. A stacked one counts when the merged pull request lists every commit naming the Task. Commits added after it was merged get a pull request of their own.
- **Closed without merging:** a note to the person, under Waiting to land, and the Task waits. Their next change of the Task opens a new pull request.

**Failures.** When `gh` or git fails (signed out, the network, a head branch that moved past the reviewed commit), the deploy fails as [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) says: one note, held until the Task's branch or base moves or the person acts, and counted toward no limit.

**Already refused.** A reviewed Task told "default branch" or "another Task's branch" before a pull request could be opened (before this record, or without `gh` then) is let through to Deploy once at its present change, once per process, when one can be opened now. A base Deploy still refuses then costs one try, not one every pass ([ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md)).

The Shepherd still never merges into the default branch, and Deploy still never pushes to it unless the person lists it. The person's merge on GitHub is the gate.

## Rejected alternatives

- **One rolling release pull request for every reviewed Task.** Weighed with the owner on 2026-11-30: one broken Task would block every other one, and #84 showed what untangling many Tasks in one branch costs.
- **Deploy merging into `main` itself.** Rejected by the owner the same night. gdpr-web-compliance's `main` deploys to production on green CI, and [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) and [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) keep that branch behind the person's choice.
- **Keeping the comment.** It is what left ten reviewed Tasks waiting and cost #84's hour.
- **Rebuilding the land branch from the base on every change and force-pushing it.** That is simpler to compute, but a push Imprint forces could drop what the person pushed to the branch. Imprint instead cherry-picks only the commits the branch lacks, by its `-x` lines, onto its tip. A land branch is deleted and pushed again only when no open pull request uses it.
- **Telling a stacked Task's own commits apart by ancestry alone** (excluding what the branch beneath it holds). The branch beneath is not always known: a recorded base whose Task has no checkpoint, or a Task deleted since. The owner's direction was the commits naming the Task, as in #84.
- **A branch that is not stacked but conflicts with the base going to Needs you, as a stacked one does.** A worker can merge the base into the Task's own branch and the next review checks it, as for Deploy's conflicts. A stacked branch sent back would make a worker continue on the stacked branch.

## Consequences

- A reviewed Task waiting for a protected base becomes a pull request the person can review and merge on GitHub, with CI, instead of a branch to merge by hand.
- Stacked branches already on the Board land without the stack beneath them. When their own commits do not apply, the person sees which files conflict.
- `gh` and the network are asked at most every five minutes per open pull request. Each pass resolves a project's remote at most once, and only for Tasks with a pull request note.
- The Board's strip shows the new run outcome as "pull request for you to merge".
- The pull request body links the Task on the dashboard of the device that opened it. That link opens only where that dashboard runs; on GitHub it is a reference, not a shared page.
- A Task landed through a land branch's merge is not yet recognised by [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)'s Blocker check when its stacked branch carries other unlanded work, since `landed` compares the whole branch. A Task blocked by such a Task waits until the person records the landing commit in a checkpoint, as [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) allows.
- The person's edits to the body last until the Task next changes, when Imprint writes the body again.

## Invalidation conditions

- If the person wants protected bases merged without a pull request (a merge queue, or listing them), then `dispatch.deploy_branches` or a new record replaces this path.
- If GitHub is not the only host with pull requests that matter (GitLab merge requests, for example), then this record is extended to that host's command-line tool or reopened.
- If commits naming the Task prove an unreliable way to tell a stacked Task's work, for example when agents stop naming Tasks in commits, then the landing session of Landing 6 (T-q2w1z) or an ancestry rule replaces it.
- If the Land role (T-d7jag) takes over Deploy's and the Shepherd's merging, then this path moves to that role unchanged, and its record amends this one.

## Validation

- `tests/test_dispatch_pull_requests.py` (16 tests) with a stub `gh` at `prs._gh`, real git repositories and a bare remote. It covers: a reviewed Task into `main` gets one pull request from its branch, with its title, body, note and Waiting-to-land entry; a second pass and a later change find it and open no other; another review's new commit updates its branch and body; a merge on GitHub lands the Task with a note naming the pull request and merge commit; one closed unmerged goes to Waiting to land, is said once and is replaced after the person comments; a stacked branch (detected by another Task's checkpoint, and by a Task-branch base) gets a land branch of its own commit only; stacked commits that conflict open nothing and show the files; stacked own commits already on `main` are noted landed; without `gh` and on a host that is not GitHub, the comment stays as before; the Shepherd alone opens a pull request and never merges `main`; a base Deploy may push to is merged as before with `gh` present; a Task refused before `gh` was there gets one pull request once it is; while `gh` cannot answer, a Task with an open pull request stays held and GitHub is asked again after `prs.TTL`, and a pull request `gh` cannot open is a failed deploy, told once; one `gh` opened but could not list straight after is still noted and held.
- On Linux (WSL, Ubuntu), the regression checks include `test_dispatch_deploy`, `test_dispatch_shepherd`, `test_dispatch_landed`, `test_landing` and `test_needs_you`. The Needs you test `test_nothing_of_a_done_or_cancelled_task_waits` also fails on base `fa291ff9`, where a Done Task already gets a Waiting to land row. That failure is tracked in T-cbnf2.
- Not run: against GitHub itself and its `gh` (the stub answers as `gh pr list/create/edit` do), and on the Windows device with projects in WSL.
