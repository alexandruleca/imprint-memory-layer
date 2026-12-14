---
title: ADR 0435 — The website deploy checks its branch before it joins the deploy group
description: pages.yml checks the exact branch in a job of its own and holds no concurrency group there; only a run on main or dev reaches the job that holds the group pages and starts the build and deploy in pages-publish.yml.
---

- Status: Accepted
- Date: 2026-12-14
- Amends: [ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) — a run on another branch is refused by a check job before any concurrency group, not by the build job's first step under a group of its own, and the build and deploy jobs move to `pages-publish.yml`
- Related: [ADR 0294](0294-ci-on-dev-and-main-runs-to-completion.md) (how CI's own runs share groups), [Building](../building.md#website-deployment)

## Context

[ADR 0429](0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md) lets `pages.yml` deploy the website by hand from `main` or `dev`, and promises that a run started on any other branch never cancels such a deploy.
It kept that promise with a workflow-level concurrency group, `pages` for `refs/heads/main` and `refs/heads/dev` and a group of its own for any other ref, and a first step that refused other branches.

A review of T-sf3rc (Ridgeglass, 2026-12-14) found two branch names that break it.
GitHub compares strings in expressions without regard to case ([operators](https://docs.github.com/en/actions/reference/workflows-and-actions/expressions#operators)), so for `refs/heads/Dev` and `refs/heads/MAIN` the group expression gave `pages` and the refusing step's condition was false.
The reviewer evaluated the workflow's expressions with `@actions/expressions` 0.3.62 for both refs.
Such a run joins `pages` with `cancel-in-progress` and can cancel a real deploy before the environment refuses its own deploy job.
No expression function compares case-sensitively, and a concurrency group is chosen before any step runs, so no step can keep a run out of the group it was put in.

## Decision

`pages.yml` has two jobs.

- **`check`** holds no concurrency group. Its one step compares the event, the exact `GITHUB_REF` and, for a Release, the Release's branch in the shell, where comparison is case-sensitive. It passes a push to `main`, a dispatch on `main` or `dev`, and a successful Release on `main`. It refuses anything else with the reason, before any build. Its `if` still skips a failed Release, or one on another branch, without failing the run.
- **`publish`** needs `check`, holds the group `pages` with `cancel-in-progress`, and calls `pages-publish.yml`, a reusable workflow (`workflow_call`) holding the build and deploy jobs as they were. The newest deploy from `main` or `dev` still wins, and the group covers both jobs together as the workflow-level group did.

A refused run therefore never joins any group and cannot cancel a deploy, whatever its branch is called.
The `github-pages` environment still admits `main` and `dev` only; the triggers, the build and the deploy are unchanged.

## Rejected alternatives

- **A case-sensitive comparison in the group expression.** GitHub's expression language has no case-sensitive string operator or function (`==`, `contains`, `startsWith` and `endsWith` all ignore case), so no expression can tell `Dev` from `dev`.
- **Keep the workflow-level group and only fix the step.** The reviewer noted that a shell check alone leaves the workflow-level cancellation in place: the run has already joined `pages` before its first step.
- **Job-level groups on `build` and `deploy`, without a reusable workflow.** With `pages` on both jobs, an older run's `deploy` starting would cancel a newer run's `build` that holds the same group, the reverse of "the newest wins".
- **One job that builds and deploys.** It would keep everything in `pages.yml`, but the build would then run inside the `github-pages` environment and record a deployment for every failed build. It would also change the build and deploy that ADR 0429 validated, where moving them unchanged to a reusable workflow does not.

## Consequences

- A refused run still shows as failed, with the reason as an error annotation, and its `publish` job is skipped.
- The website's workflow is two files; `pages-publish.yml` is never started on its own, and a push touching either file redeploys `main`'s site.
- `check` takes a turn on bedrock's trusted Linux runner before the build, as every job does ([ADR 0341](0341-bedrock-runs-one-ci-runner-per-lane.md)); it runs one shell command.

## Invalidation conditions

- If GitHub adds a case-sensitive comparison to expressions, or evaluates `concurrency` after an earlier job, then the check can return to an expression and the two jobs can merge back into one workflow.
- If GitHub stops honouring `concurrency` on a job that calls a reusable workflow (actionlint 1.7.12 accepts it), then the group moves to the top of `pages-publish.yml`, which only a run that passed `check` reaches.
- If ADR 0429 is superseded, so that the website no longer deploys by hand from two branches, then this record goes with it.

## Validation

- The check's shell, extracted from `pages.yml` and run locally, passes these runs:
  - dispatches on `refs/heads/main` and `refs/heads/dev`;
  - a push to `refs/heads/main`;
  - a Release on `main`.
- It refuses, with the reason, each of these:
  - `refs/heads/Dev` and `refs/heads/MAIN`;
  - a task branch, `refs/tags/dev`, `refs/heads/main2` and `refs/heads/dev/x`;
  - a Release whose branch is `MAIN` or `dev`.
- actionlint 1.7.12 (`-shellcheck=''`, as CI's `workflows` job runs it) passes both files. `scripts/test-release-versioning.py` and `scripts/test-ci-branch-tests.py` pass.
- A dispatch from the task branch on GitHub, `gh workflow run pages.yml --ref task/sf3rc-exact-ref-check`, is recorded in T-sf3rc's checkpoint: its `check` failed with the error and `publish` was skipped.
- Not yet run under this structure: a deploy from `dev` or `main`. It is the deploy ADR 0429 validated, now called through `publish`. The release cutover (T-s55z1) deploys the site by hand through it.
