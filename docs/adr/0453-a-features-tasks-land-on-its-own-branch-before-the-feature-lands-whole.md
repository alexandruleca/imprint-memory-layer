---
title: ADR 0453 — A Feature's Tasks land on its own branch before the Feature lands whole
description: When dispatch.feature_branches is on, each new Feature gets a Feature branch that its Tasks merge into; Land never merges those Tasks onto the project base alone, Blockers inside the Feature count once on that branch, and older releases that ignore the Board's branches field still avoid the project base when the Task's recorded base is the Feature branch.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — what Land merges into: a Task of a Feature in branch mode waits for the Feature to land; it is never merged into the project base alone
  - [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) — where a Blocker counts: inside a Feature, once merged into the Feature branch; between Features, once landed on the project base
  - [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) — where a Task's branch starts: from the Feature branch when the Feature is in branch mode; a managed Feature branch is excluded from project bases
  - [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) — one pull request per Feature where Imprint cannot push, unless a project setting keeps one per Task
  - [ADR 0295](0295-the-persons-done-means-land-it.md) — Done still means land it: for a Feature in branch mode, Done on a Task means land it onto the Feature branch; Done on the Feature (all its Tasks) means land the Feature onto the project base
- Amended by: [ADR 0498](0498-new-features-land-together-by-default.md) — the default and timing of rollout
- Related: [ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md) (a person-only Feature switch as Board events), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (only the person switches), [ADR 0242](0242-a-features-status-follows-its-tasks.md) (a Feature's status), [the Board](../tasks.md#features)

## Context

Today every reviewed Task lands on the project base alone ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [ADR 0295](0295-the-persons-done-means-land-it.md)).
A Feature in progress therefore leaves half-built work on `dev`, and a release waits for every in-progress Task.
The design agreed on 2026-12-15 keeps partially built Features off the integration branch and allows work already in progress to finish as planned.
The Board needs that state before any land path changes: branch name, base, mode, pause and landing standing, per repository, synced as events like the Dispatcher's per-Feature switch ([ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md)).

## Decision

**Setting.** `dispatch.feature_branches` (env `IMPRINT_DISPATCH_FEATURE_BRANCHES`) turns the behaviour on.
It is off by default until the Feature landing queue is ready.
With it off, Land, worktrees and every existing dispatch test behave as before this record.

**Board state.** Each Feature carries a `branches` map keyed by project name.
For each repository the Feature spans, the entry holds:
- `branch` — `feature/<id>-<slug>` once created;
- `base` — the project base it came from (`dev`, `main`, …), excluding Task and managed Feature branches;
- `mode` — `branch` (Feature branch) or `per-task` (each Task lands on the project base as today);
- `paused` — whether the person has paused the Feature's landing;
- `landing` — `open`, `review`, `queued`, `landed` or `returned`.

Edits are ordinary Board `edited` events.
Projection merges per project and per field, so two devices that change different fields of the same repository end with both.
Only the person sets `mode` and `paused` (opt out, opt back in, pause, resume), through `istaryo tasks branches FEATURE opt-out|branch|pause|resume` and never from a Dispatched session ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)).
Devices and agents may record `branch`, `base` and `landing`.
Older releases ignore `branches` entirely, as they ignore `platform` ([ADR 0438](0438-tasks-carry-a-platform-that-next-and-the-dispatcher-honour.md)).

**Choosing the mode.** The setting stays off until the complete flow passes end-to-end testing.
With it on, the first claim or manual move into work records a system default on the Feature in the same transaction, before that Task counts as started.
An existing Feature with work already started keeps `per-task`.
The Board checks past moves as well as current claims and checkpoints because a person can start a Task and return it to Ready without a claim.
A fresh Feature defaults to `branch`, including for repositories added after the first claim.
The default fills missing modes only, so a person's explicit choice wins in either sync order.
The first open on upgrade projects older stores' preserved branch events again.

**Starting and landing work.** Only the reserved `feature/<short Task id>-<slug>` form identifies a managed branch.
A person's branch such as `feature/search` remains a valid project base ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)).
Land holds individual Tasks in branch mode and checks that hold again after opt-out or a setting change.
A Task whose recorded base is a managed branch still needs that branch.

**Older paired devices.** Earlier releases ignore the Feature's fields but read the Task's original or corrected base from synced checkpoints ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)).
They therefore target the recorded Feature branch.
Changing an already started repository from per-Task landing to branch mode would leave earlier checkpoints pointing at the project base, so the change is refused.
Linking a Task to a Feature or changing its project must also preserve the matching base of any existing Git work, even if a later checkpoint only reported progress.
Until the Dispatcher can prepare a matching Feature base, Work waits and the Board refuses git checkpoints without a matching origin.
An older device cannot enforce a decision it never received, so keep the switch off during rollout.

**Remaining implementation in T-79pqc.** The following decisions guide the remaining Tasks.
This first change implements the state, person controls and safeguards above.

- Create a branch per repository from its integration base when the first Task starts.
  Merge the base in before every run and before landing, preserving published history.
  Start each Task from the Feature branch and merge it there after its own review, without a separate pull request.
- A Blocker in the same Feature counts when merged into its Feature branch.
  Between Features it counts once landed on the integration base.
  Each repository can finish once its Tasks are Done, in Blocker order.
- A different client reviews the combined change and full CI runs on the Feature branch.
  Findings become Ready Tasks in the Feature and count toward `dispatch.review_rounds`.
  Where the repository requires a pull request, use one per Feature unless the project keeps one per Task.
  Open a draft early when full CI runs only for pull requests.
- Queue one Feature at a time for automatic landing, respecting the person's pause.
  Merge the latest base into its branch and repeat review and CI on conflict resolutions made there by an agent.
  Two unsuccessful attempts return the choice to the person in Needs you.
  Trial merges warn other open Features of likely conflicts without blocking the queue.
- Assign ADR numbers on landing and delete the landed branch.
  Only releases advance this project's `main`.
  A Task added later reopens the Feature on a fresh branch from the integration base.
  Cancelling a Feature keeps the branch until the person deletes it and leaves its merged Tasks marked unlanded.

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
