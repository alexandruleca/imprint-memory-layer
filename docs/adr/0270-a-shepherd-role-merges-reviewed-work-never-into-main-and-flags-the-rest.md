---
title: ADR 0270 — A Shepherd role merges reviewed work, never into main, and flags the rest for the person
description: A fifth Dispatcher role, Shepherd, off by default, merges Tasks whose Dispatched review passed or whose GitHub pull request is approved with no failing checks into their base when that base is not the remote's default branch, and turns every Task it may not merge (a base that is main, or tracks no remote) into a Needs-you entry with links.
---

- Status: Amended
- Date: 2026-11-30
- Amends:
  - [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) — its roles: a fifth, Shepherd
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "When it cannot": a Task deploy may not merge is a Needs-you entry with links, not only a comment
  - [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md) — what waits: a Done Task waiting for the person to merge it is a reason of its own, as its invalidation condition foresaw
- Amended by:
  - [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) — approved pull requests move into Land
  - [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) — pull-request lookups once per project per pass; settled PRs until the Task changes
  - [ADR 0282](0282-deploy-waits-for-a-tasks-blockers-to-land.md) — its merge: a Task whose pull request is approved waits for its Blockers to land
  - [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) — its "What it flags": a reviewed Task whose base is the remote's default branch also gets one GitHub pull request for the person to merge
- Related: [ADR 0308](0308-land-waits-for-the-remote-bases-ci.md) (base CI for approved PRs), [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) (the Shepherd's other pass), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Task branches travel through the base's remote), [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (Task bases are mainlines)

## Context

On 2026-11-30 the owner asked for "a new row with a skill that checks that PRs are reviewed and that they get merged to dev or main depending on repository pattern". Asked whether it may merge into main in repositories without a dev branch, he answered: "no, never to main just flag them as issues for me with links". Asked whether it should check GitHub pull requests, he answered yes.

Deploy ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)) already merges Done Tasks whose Dispatched review passed into their base, and refuses the remote's default branch unless `dispatch.deploy_branches` lists it. It does not look at pull requests, so work reviewed on GitHub stays unmerged. A refusal is one comment to the person on a Done Task, and since [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md) nothing of a Done Task waits, so that comment no longer reaches Needs you. The live Board held three such comments ("cannot deploy it: its base branch tracks no remote") on Done gdpr-web-compliance Tasks.

## Decision

**A fifth role, Shepherd.** It is off by default, per device and workspace, switched by the person on the Board's strip or with `imprint tasks dispatch roles …,shepherd`, like the others ([ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md)). It has two passes. This record is the merge pass; [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) is the hand-back pass.

**What it merges.** It merges by Imprint's own git, as Deploy does, with no agent session, and counts toward no session limit. It takes:

- Done Tasks whose latest Dispatched review passed, Deploy's own Tasks;
- Tasks in Review or Done whose GitHub pull request for the Task's branch has an approving review decision, is not a draft, and has no failing check. Imprint finds the pull request with the device's `gh` from the project's folder. Without `gh`, or signed out, only Dispatched reviews count, and the strip says so.

It merges only into the Task's base, and only when that base is not the remote's default branch. That holds whatever `dispatch.deploy_branches` says. A Task in Review merged this way moves to Done with the "Deployed" note.

**What it flags.** A Task either role may not merge becomes a Needs-you entry, **Ready to merge**, with links. This covers a base that is the remote's default branch, a base that tracks no remote, and work missing from this copy. The links are its pull request when there is one, else a GitHub compare page of its branch against its base, else the branch's name. The entry ends when the Task is deployed or merged, or when the person dismisses it. A dismissal holds until the refusal is noted again.

## Rejected alternatives

- **Merge into the default branch when the repository has no dev branch.** The owner refused it.
- **Merge through GitHub (`gh pr merge`).** It would need the pull request to exist for every Task, and Deploy's own merge already makes GitHub mark a pull request merged when its commits reach the base. One merge path keeps Deploy's conflict and retry rules for both roles.
- **Extend Deploy instead of adding a role.** The owner asked for a new row, and Deploy's `dispatch.deploy_branches` lets the person allow main there. The Shepherd never merges into main, whatever is listed. A device can run either, or both.
- **Show refusals as before, a comment only.** Since ADR 0265 a comment on a Done Task waits for no one, so the person would never see it.

## Consequences

- Work reviewed on GitHub reaches dev without the person merging it. Work for main always waits for the person, as an entry on Needs you with a link to merge it.
- Deploy's refusals reach Needs you again, for Deploy too.
- A pull request's approval counts only for its Task's branch on a device with `gh` signed in. Imprint never reads pull requests through any other credential.

## Invalidation conditions

- If an approved pull request is merged by the Shepherd and then reverted because checks were still running, then also require every check to have completed, not only none failing.
- If repositories appear whose integration branch is the remote's default branch while releases come from another branch, then let the person name, per project, a branch the Shepherd may merge into.

## Validation

- `tests/test_dispatch_shepherd.py`:
  - the role is a fifth, off by default;
  - a passed review and an approved pull request are merged into `dev`;
  - a draft, unapproved or failing pull request is not merged;
  - a base that is the default branch is never merged, even when listed, and becomes a Needs-you entry with the pull request's link or a compare link;
  - the entry ends once the Task is deployed, and a dismissal holds.
- Run on Linux (WSL). Not run against GitHub: `gh` is faked in the tests.
