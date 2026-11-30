---
title: ADR 0277 — Deploy skips settled PRs and lasting refusals until the Task changes
description: With the Shepherd on, each deploy pass resolves a project's folder and remote once, remembers a merged, closed or missing pull request until the Task changes, and does not retry a lasting refusal (Task branch as base, no upstream remote, or a default branch not allowed) until the Task changes or Deploy's branch list lets it through.
---

- Status: Accepted
- Date: 2026-11-30
- Amends:
  - [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) — its merge pass: pull-request lookups are per project per pass, and a settled answer is kept until the Task changes
  - [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) — its refusals: a lasting refusal is skipped in candidates the same way a failed deploy is held, with no hourly retry
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "When it cannot": lasting refusals are not re-evaluated every pass
- Related: [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (never a Task's branch as base)

## Context

On 2026-11-30, with every Dispatcher role on and projects in WSL, `deploy.candidates('default')` took 0.7 s, but `deploy.candidates('default', pull_requests=True)` (every pass when the Shepherd is on) took **143 s** for about 160 Done Tasks. `Loop.dispatch` runs deploy first each pass (`PASS_SECONDS` 30), so a pass took about 2.5 minutes: ended runs, time limits and lost claims were noticed late, and nothing new started.

Two costs dominated:

1. **Every Done Task was checked for a pull request on every pass.** For each Task not already deployed since its last move, `_pull_request` resolved the project's folder through `wsl.exe`, read the upstream remote and its URL — three process starts per Task — before `prs.pull_request`'s five-minute cache. The `gh` answer was cached; the git calls in front of it were not.
2. **Tasks Deploy can never take were re-evaluated on every pass.** Ten gdpr-web-compliance Tasks were Done with a passed Dispatched review whose recorded base was another Task's branch ([ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)). `_say_once` kept the comment from repeating, but `deploy.deploy` still resolved the folder and computed the base for each of them every pass.

## Decision

**One remote URL per project per pass.** `candidates` resolves each project's folder and upstream remote URL once into a pass-local map, and every Task of that project reuses it.

**Settled pull requests stay settled.** When the answer for a Task's branch is missing, merged or closed, that answer is kept until the Task gets a checkpoint, a move, or anything the person does. Open pull requests keep the short TTL in `prs.pull_request` so an approval can still be seen.

**Lasting refusals are held like a failed deploy, without the hourly retry.** After Imprint has said once that the base is a Task's branch, that there is no upstream remote, or that the base is the remote's default and not allowed, `candidates` skips the Task until a checkpoint, a move or the person changes it. When the refusal was the default branch and `dispatch.deploy_branches` now lists that base while Deploy is on, the hold clears so Deploy can try. The one comment to the person stays as today; no run is recorded for these refusals.

## Rejected alternatives

- **Only lengthen `prs.pull_request`'s TTL.** The expensive work was the git calls before that cache, and a longer TTL would delay seeing a newly approved open PR.
- **Record lasting refusals as failed runs and reuse `_held`.** A lasting refusal is not a failure: [ADR 0274](0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md) records no run for a Task-branch base, and an hourly retry would keep resolving folders for Tasks that can never deploy.
- **Watch running sessions between candidate lookups.** Useful if a pass still took long; with the costs above removed, a Shepherd pass should stay near a Deploy-only pass, so that change was left out.

## Consequences

- A Shepherd pass over a large Done set no longer starts `wsl.exe` once per Task for git before asking GitHub.
- Tasks that can never deploy stop costing a folder resolve every 30 seconds after their one comment.
- An open PR that becomes approved is still seen within the existing five-minute TTL; a merged or closed one is not asked again until the Task changes.
- Listing a refused default branch in `dispatch.deploy_branches` with Deploy on offers that Task again without the person editing it.

## Invalidation conditions

- If pull-request state must be refreshed on a timer even for merged or closed PRs (for example to clear Needs you when someone merges on GitHub without a Board event), then settle less aggressively or key the memory on the PR number's state from GitHub.
- If lasting refusals need an hourly re-check because bases or remotes appear without a Board event, then add a retry interval like failed deploys.
- If watching between candidates becomes necessary for another slow step, then add it in a new record.

## Validation

- `tests/test_dispatch_deploy.py`: a lasting Task-branch refusal is absent from `candidates` until the person comments; listing the default branch clears its hold for Deploy; two Done Tasks of one project with `pull_requests=True` resolve the folder once, and a settled "none" is not asked again until that Task changes.
- Existing deploy and Shepherd tests (review-passed merge, approved PR merge, default-branch refusal) still pass.
- Timing on the Windows device with WSL projects (the 143 s case) is recorded on the Task when measured there; Linux unit tests do not reproduce that cost.
