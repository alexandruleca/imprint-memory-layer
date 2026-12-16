---
title: ADR 0268 — New Task branches start from the project's main branch, never a Task's own
description: A Task's first dispatch makes its branch from the project's main branch (the checked-out branch when it is dev, develop, main, master or trunk, else the Board's recorded base, the remote's default branch or the first mainline the repository has), never from a task/* branch; devices record that branch as the project's base, refuse task/* records from any device, and Dispatched sessions block a Task whose base lacks work it needs.
---

- Status: Amended
- Date: 2026-11-30
- Amends:
  - [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) — its "The branch": the first dispatch makes the Task's branch from the project's main branch, not from whatever the folder has checked out
  - [ADR 0253](0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md) — what a device records as the branch work starts from: the project's main branch by the same rule, never a Task's branch
- Amended by:
  - [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) — when a Feature is in branch mode, its Tasks start from the Feature branch; a managed Feature branch is excluded from project bases
  - [ADR 0495](0495-a-start-moves-off-an-abandoned-task-branch-and-off-a-base-that-is-gone.md) — a Task begun on another Task's branch that is gone goes on from the project's main branch
- Related: [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) (a Task's branch takes in its base; a Blocker counts once its work is in it), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy merges into the base)

## Context

On 2026-11-30 the owner asked that "tasks should start from a main branch and the agents should check which branch is best to start their work off of."

The Board's synced setting `project:gdpr-web-compliance` recorded `{"base": "task/26akv-billing-self-service"}`, a Task's branch. ADR 0223 makes a Task's branch from "the branch checked out in the project's folder at that moment" ([`guards.task_base`](../../imprint/dispatch/guards.py)), and ADR 0253 records that same branch as where work starts ([`setup.record`](../../imprint/dispatch/setup.py)). A person reviewing a Task in their own checkout, or a device whose clone stayed on a Task branch, therefore:

- started every new Task of the project from that Task's unmerged work;
- recorded it for paired devices, which cloned it and started from it too;
- had Deploy merge reviewed Tasks into that Task branch ([`deploy.py`](../../imprint/dispatch/deploy.py)).

ADR 0223 foresaw this: "If the base branch checked out at dispatch is the wrong one more often than the right one, add a base branch per project."

## Decision

**A new Task's branch starts from the project's main branch.** The first dispatch takes the base by these rules ([`guards.project_base`](../../imprint/dispatch/guards.py)):

1. the branch checked out in the project's folder, when it is a mainline: `dev`, `develop`, `main`, `master` or `trunk`;
2. else the first of these that the repository has as a local branch, and that is not a `task/…` branch:
   1. the project's base as the Board records it;
   2. the remote's default branch;
   3. the mainlines, in that order;
3. else the checked-out branch, unless it is a Task's own. A detached HEAD gives its commit, as before.

A folder with only a Task's branch and no mainline refuses the dispatch, saying so.

A Task already started keeps the base its first checkpoint records (ADR 0254). Deploy takes the same base for a Task without one.

**Devices record the project's main branch.** A device records the project's base by the same rule, and the remote that branch tracks. `record_project_source` refuses a `task/…` base, and `project_source` ignores one that a paired device on an earlier release recorded. So the project waits for a device that records a mainline.

**Sessions check their base.** The built-in `imprint-dispatch` skill tells a session that its branch starts from the project's main branch. If the Task needs work that is not in that base yet, such as another Task's unmerged branch, the session blocks the Task naming what must land, as it already does for a Done Blocker (ADR 0254). It never starts over from that branch.

## Rejected alternatives

- **A base branch per project that the person sets.** ADR 0223's condition suggested it. The rules above give the right branch for both of the owner's projects (`dev` for imprint-memory-layer, `main` for gdpr-web-compliance) without asking, and a setting needs a place on the Board and in sync. It stays the next step if the rules pick wrong.
- **A `dispatch.base_branches` setting for the list of mainlines.** The five names cover the conventions in use. A setting can be added when a repository names its integration branch otherwise.
- **Let a session start from, or merge in, a Blocker's or related Task's unmerged branch.** ADR 0254 decided that a Blocker counts only once its work is in the base, and the skill allows no merge but the base's. Allowing it would build Tasks on work no review has passed. Blocking with the branch named leaves that choice to the person.
- **Rewrite the recorded base of Tasks already started from a Task branch.** Their branches hold that branch's commits, so moving their base would bring unreviewed work into the mainline at deploy. They finish as they started.

## Consequences

- New Tasks of a project whose checkout sits on a Task's branch start from its mainline, and the strip's clones and paired devices follow.
- The bad gdpr record is ignored by updated devices. The next hourly record from a device with the project replaces it with `main`.
- A person who checks out a feature branch of their own and expects Dispatched Tasks to build on it no longer gets that while a mainline exists. They can block or describe the dependency instead.
- Tasks first dispatched from `task/26akv-billing-self-service` before this change keep it as their base, and Deploy still merges them there.
- Choosing a base can ask the remote for its default branch, a network call, when the checked-out branch is not a mainline.

## Invalidation conditions

- If the rules pick the wrong base for a project (a repository whose integration branch is none of the five, or where the remote's default is not where work goes), then add a project base the person sets on the Board, synced, which takes precedence.
- If Tasks that build on unmerged work are blocked often enough to stall Features, then revisit starting from a Blocker's reviewed branch, as a change to ADR 0254.

## Validation

- `tests/test_dispatch_base.py` covers:
  - a mainline checked out is the base;
  - a Task branch checked out starts new work from the mainline;
  - the Board's recorded base comes before another mainline;
  - the remote's default branch comes before the mainline list;
  - only a Task branch is refused, and a detached HEAD gives its commit;
  - a person's own branch is the base only without a mainline;
  - `task/…` is never recorded nor taken from a paired device;
  - a device records the mainline while a Task branch is checked out;
  - a dispatched Task starts from `dev` while the folder is on a Task branch, without that branch's commits.
- All 21 `test_dispatch_*` modules pass on Linux (WSL), on the integrated dev that includes ADR 0254.
- Not run on the owner's devices.
