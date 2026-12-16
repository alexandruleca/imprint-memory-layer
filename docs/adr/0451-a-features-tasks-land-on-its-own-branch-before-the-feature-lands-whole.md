---
title: ADR 0451 — A Feature's Tasks land on its own branch before the Feature lands whole
description: When dispatch.feature_branches is on, each new Feature gets a Feature branch that its Tasks merge into; Land never merges those Tasks onto the project base alone, Blockers inside the Feature count once on that branch, and older releases that ignore the Board's branches field still avoid the project base when the Task's recorded base is the Feature branch.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — what Land merges into: a Task of a Feature in branch mode waits for the Feature to land; it is never merged into the project base alone
  - [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) — where a Blocker counts: inside a Feature, once merged into the Feature branch; between Features, once landed on the project base
  - [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) — where a Task's branch starts: from the Feature branch when the Feature is in branch mode; a `feature/…` branch is never the project's recorded base
  - [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) — one pull request per Feature where Imprint cannot push, unless a project setting keeps one per Task
  - [ADR 0295](0295-the-persons-done-means-land-it.md) — Done still means land it: for a Feature in branch mode, Done on a Task means land it onto the Feature branch; Done on the Feature (all its Tasks) means land the Feature onto the project base
- Related: [ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md) (a person-only Feature switch as Board events), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (only the person switches), [ADR 0242](0242-a-features-status-follows-its-tasks.md) (a Feature's status), [the Board](../tasks.md#features)

## Context

Today every reviewed Task lands on the project base alone ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [ADR 0295](0295-the-persons-done-means-land-it.md)).
A Feature in progress therefore leaves half-built work on `dev`, and a release waits for every in-progress Task.
Alex settled Feature-branch landing on 2026-12-15 over two grilling rounds ("yes to all" to both): each new Feature gets a branch; its Tasks merge there; the Feature lands whole once reviewed and CI-green; Features already started keep landing per Task; a setting stays off until the landing queue exists.
The Board needs that state before any land path changes: branch name, base, mode, pause and landing standing, per repository, synced as events like the Dispatcher's per-Feature switch ([ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md)).

## Decision

**Setting.** `dispatch.feature_branches` (env `IMPRINT_DISPATCH_FEATURE_BRANCHES`) turns the behaviour on.
It is off by default until the Feature landing queue is ready.
With it off, Land, worktrees and every existing dispatch test behave as before this record.

**Board state.** Each Feature carries a `branches` map keyed by project name.
For each repository the Feature spans, the entry holds:
- `branch` — `feature/<id>-<slug>` once created;
- `base` — the project base it came from (`dev`, `main`, …), never a `task/…` or `feature/…` branch;
- `mode` — `branch` (Feature branch) or `per-task` (each Task lands on the project base as today);
- `paused` — whether the person has paused the Feature's landing;
- `landing` — `open`, `review`, `queued`, `landed` or `returned`.

Edits are ordinary Board `edited` events.
Projection merges per project and per field, so two devices that change different fields of the same repository end with both.
Only the person sets `mode` and `paused` (opt out, opt back in, pause, resume), through `istaryo tasks branches FEATURE opt-out|branch|pause|resume` and never from a Dispatched session ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)).
Devices and agents may record `branch`, `base` and `landing`.
Older releases ignore `branches` entirely, as they ignore `platform` ([ADR 0438](0438-tasks-carry-a-platform-that-next-and-the-dispatcher-honour.md)).

**Grandfathering.** When the setting is on and a Feature has no recorded mode for a project, a Feature that already has any started Task (claimed, progressed, in progress, in review or done) keeps `per-task`.
Only Features that start afterwards get `branch`.
`ensure_mode` records that choice as a Board event the first time it is needed.

**Where Tasks start and land (this record's share).** A `feature/…` branch is never taken as a project's main branch and never recorded as one ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)).
While a Feature is in `branch` mode, Land refuses to merge any of its Tasks into the project base (`FEATURE_LANDS`): the Feature lands as a whole later.
Creating the Feature branch, starting Task worktrees from it, merging reviewed Tasks into it, counting Blockers there, the combined review, the landing queue and pull-request shape are later Tasks of Feature T-79pqc; this record only holds the state and the base-landing refusal they read.

**Older paired devices.** A release that does not know `branches` applies none of those fields.
It still merges a Task into the Task's recorded base ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)).
When a newer device has recorded the Feature branch as that Task's base, the older device merges into the Feature branch and never onto the project base.
When the recorded base is still the project base, only an updated device refuses with `FEATURE_LANDS`; devices that have not updated yet remain a rollout gap until they do, or until Task worktrees record the Feature branch as base.

**Defaults kept for later Tasks (Alex may veto).** Branch name `feature/<id>-<slug>`; the base comes in by merge, never rebase or force-push; combined-review findings become Ready Tasks in the Feature; ADR numbers are assigned when the Feature lands; the remote Feature branch is deleted after landing.

## Rejected alternatives

- **Landing every Feature Task on the project base forever.** Leaves half-built Features on `dev` and blocks releases on unrelated in-progress work; the reason for this change.
- **Dispatching Feature branches without a setting.** Would change landing for every open Feature the moment the code ships; the person asked for a setting that stays off until the queue works.
- **Letting agents opt a Feature out or pause it.** Same risk as letting agents switch the Dispatcher ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)): a session could divert or freeze landing.
- **Storing Feature branch state only on each Task.** A Feature spans several Tasks and may span several repositories; one map on the Feature is what the landing queue and the dashboard read.
- **Rebasing the Feature branch onto the base.** Several devices build on the same Feature branch; rebase and force-push would rewrite their shared history.

## Consequences

- The Board holds everything later Feature-branch Tasks need without changing how Tasks land while the setting is off.
- A Feature the person opts out of, or one grandfathered as `per-task`, keeps today's per-Task landing.
- Land on an updated device never puts a branched Feature's Task onto the project base alone.
- Documentation and skills that still say every Task lands on the base need a later update once the queue is on by default.

## Invalidation conditions

- If Feature branches stay unused after the landing queue exists because the default off is too sticky, then the default becomes on and this record is amended.
- If multi-repository Features need different pause or mode per repository beyond the per-project map, then the person-facing CLI gains an explicit repository picker as the primary path and this record is amended.
- If older devices keep landing branched Features onto the project base after rollout, then recording the Feature branch as every Task's base must land before the setting is turned on, and this record's older-device section is amended with that gate.

## Validation

- `tests/test_feature_branches.py`: Board merge of concurrent per-field edits; setting off leaves landing unchanged; grandfathering vs new Features; person-only CLI opt-out and pause, refused inside a Dispatched session; Land refuses a branched Feature's Task onto the project base, including when the recorded base is a `feature/…` branch.
- `tests/test_adr_records.py` and `tests/test_docs_layout.py` for this record and its bidirectional links.
- Creating Feature branches, merging Tasks into them and landing Features is out of this record's scope; later Tasks of T-79pqc validate those.
