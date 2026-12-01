---
title: ADR 0282 — Deploy waits for a Task's Blockers to land
description: Deploy and the Shepherd's merge leave a reviewed Task until every Blocker has landed by ADR 0254's rule, checked against the branch the merge goes into; the Task waits with no run, comment or failure, and the Dispatcher's status says what it waits for.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — what it deploys: a Task a Dispatched review passed waits until its Blockers have landed in the base it merges into
  - [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) — its merge: a Task whose pull request is approved waits for its Blockers the same way
- Amended by: [ADR 0305](0305-a-tasks-own-block-holds-landing.md) — the Task’s own block also holds landing
- Related: [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) (when a Blocker counts as landed), [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) (`PROBE_EVERY`), [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) (what else deploy skips each pass), [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (reviews skip a Task waiting on another)

## Context

Task T-jfv0h (2026-12-01) records the problem. Work leaves a Task alone until its Blockers have landed: `loop.candidates` reads `tasks.takeable`, and its launch checks `guards.unlanded_blockers` after a fresh fetch ([ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)). Reviews skip a Task that is Blocked or waits on another (`loop.reviews`). Deploy did neither: `deploy.candidates` looked at a Task's history and its last failed deploy, never at `open_blockers`.

So a reviewed Task whose Blocker had not landed was merged anyway. When its code relies on the Blocker's work, the base gets the dependent half first and stays broken until the Blocker lands, and the person cannot set a landing order at all. On 2026-11-30 T-bwr6n was linked behind T-6krqr to keep ADR numbers in order; it passed review, and Deploy tried it at 00:01 regardless. Only a conflict in `docs/adr/README.md` stopped a second ADR 0279 from reaching dev.

The Task offered two places for this record: an amendment of ADR 0239, or Landing 5's record (T-d7jag, one Land role in place of Deploy and the Shepherd's merge). T-d7jag is still waiting behind T-msvn2 and its record does not exist yet, so this record amends ADR 0239 and ADR 0270; Landing 5's record carries the rule over to Land.

## Decision

**Deploy and the Shepherd's merge leave a Task until its Blockers have landed.** A Blocker has not landed when, by ADR 0254's rule:

- it is not Done (a Cancelled Blocker counts as not Done, as it does for Work); or
- it is Done, in the same project, and the commit of its last checkpoint is not in `<remote>/<base>`. Here `<base>` and `<remote>` are the branch and remote the deploy would merge into, found as `deploy.deploy` finds them: the Task's recorded base or the project's base, and the remote that base tracks.

A Done Blocker without a checkpoint commit, or from another project, has landed. `deploy.lined_up` sorts the Tasks deploy would take into those it merges and those that wait; `deploy.candidates` is the first list.

**A waiting Task is a wait, not a failure or a refusal.** It gets no run record, no comment and no Needs-you entry; Landing 2 adds one. It counts toward no limit, and deploy asks GitHub nothing about its pull request. `imprint tasks dispatch status` lists it under "Waiting to deploy", and the Board's Dispatcher strip shows it with "waits for T-… to land". The API's dispatch status carries it as `waiting`, with the Blockers' ids.

**It goes on the first pass that finds its Blockers there.** Every read checks this copy's `refs/remotes/<remote>/<base>`, without the network. A push by this device's Deploy, the person's fetch or another Task's fetch moves that ref, so a Task behind a Blocker this device just deployed goes on the next pass. When the ref does not show a Blocker, the Dispatcher's pass fetches the base, at most every `PROBE_EVERY` (five minutes) for each folder, remote and base, and checks again. A Board read never fetches. A failed fetch leaves the Task waiting until the next probe.

**`deploy.deploy` checks again after its own fetch.** It reads the Task as the Board has it then, so a Blocker linked or reopened by sync between the pass's listing and the merge still holds the Task, with no run.

A Task that deploy could not merge anywhere (no folder here, no base, a Task's branch as its base, a base without a remote) waits only for Blockers that are not Done. `deploy.deploy` then says why it cannot merge it, as before.

## Rejected alternatives

- **Skip only Blockers that are not Done, as `loop.reviews` does.** That stops a Task behind an unreviewed Blocker, but not one behind a Done Blocker whose branch has not been merged. A Task that passed review and waits for Deploy is exactly that case, as with T-6krqr and T-bwr6n. ADR 0254 made Work wait for the Blocker's commit in the base for the same reason.
- **Reuse Work's check, `guards.unlanded_blockers`, as it is.** It reads the base through `git.base_tip(refresh=False)`: the upstream of the local base branch, or `refs/heads/<base>` when the base has no upstream. When git cannot answer, it counts every Done Blocker as missing. Deploy merges into `refs/remotes/<remote>/<base>` and, when the base tracks no remote, takes the remote of the folder's checked-out branch (`guards.remote_of`). A recorded base that the folder has no local branch for would make that check wait forever while deploy could merge. A clone set up under ADR 0253 can hold only the default branch, so this can happen. Checking the ref the merge goes into keeps the wait and the merge in step.
- **Let `deploy.deploy` fetch and check on every pass.** A waiting Task would fetch its base about every 30 seconds for as long as it waits. ADR 0274 limits a held Task's remote asks to one every five minutes for the same reason. The cost of the limit is a delay: a Blocker merged where this copy does not see it (on GitHub, from another device) is noticed up to five minutes late.
- **Tell the person once, as deploy's refusals do.** A Task waiting for its Blockers is in the state the person asked for by linking them. Nothing needs the person, and a comment on a Done Task no longer reaches Needs you ([ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md)). The status lists it instead, and Landing 2 adds its Needs-you entry.

## Consequences

- The person can set a landing order: link the later Task behind the earlier one, and Deploy merges them in that order, one per pass.
- A Task behind a Blocker that never lands, such as a Cancelled one or one merged as a squash or a cherry-pick (whose commit is never an ancestor of the base), waits until the person removes the link or merges it by hand. Work waits on the same Blockers today; recognising squash and cherry-pick landings is T-ym98t.
- The Dispatcher's status reads each waiting Task's Done Blockers against this copy's refs: one `git cat-file` and one `git merge-base --is-ancestor` per Blocker, and a reachable remote is asked at most every five minutes per base.
- A Task's own block (Blocked, or an open Question) still does not stop its deploy; only its Blockers do. Whether a block should also stop the merge is left to the person (Task T-r92wy).

## Invalidation conditions

- If Landing 5 (T-d7jag) replaces Deploy and the Shepherd's merge with a Land role, its record takes over this rule for Land and supersedes this record.
- If Land merges stacked Tasks together (Landing 6), a Task whose Blockers land in the same merge stops waiting for them, and this record is amended.
- If ADR 0254's rule for when a Blocker has landed changes, for example to recognise squash and cherry-pick merges (T-ym98t), deploy follows the new rule.
- If a five-minute delay holds chains of Tasks merged outside this copy for too long, the probe interval for waiting Tasks gets its own setting, or the base is fetched on every pass while a Task waits.

## Validation

Executed on 2026-12-01 in WSL (Ubuntu-26.04), Python from the project's virtual environment, against disposable git repositories and remotes:

- `tests/test_dispatch_deploy.py` `BlockerTests`: a Blocker in Review holds the Task with no run, comment, Needs-you entry or failure, and the status and CLI say "waits for T-… to land". A Done Blocker whose commit is not in the base holds it, even after a fetch. A Blocker that lands on the remote lets the Task deploy on the next probe, not before. A Blocker this copy sees land lets the Task go without asking the remote. A Blocker this device deploys first is followed on the next pass. A Blocker linked after the pass listed the Task still holds it in `deploy.deploy`.
- `tests/test_dispatch_shepherd.py`: an approved pull request waits for its Blockers without asking GitHub, then merges.
- Each of these tests fails with the check disabled. `test_adr_records`, `test_dispatch_deploy` and `test_dispatch_shepherd` pass.
- The dispatch suite (`test_dispatch_*.py`) passed (417 tests) before dev was merged in. On the merged branch, 435 of its 436 tests passed. The other, `test_dispatch_base`'s `test_a_device_records_the_projects_mainline_not_the_task_branch_it_has_out`, timed out on a real `git ls-remote` to github.com and passes when run alone. It reaches the network whatever this change does (Task T-fz9hn).
- The dashboard's `tsc --noEmit` and `eslint` on the strip and `api.ts` pass.

Not verified: a live Dispatcher pass on the person's Board, and Windows or macOS runs; CI runs the suite there.
