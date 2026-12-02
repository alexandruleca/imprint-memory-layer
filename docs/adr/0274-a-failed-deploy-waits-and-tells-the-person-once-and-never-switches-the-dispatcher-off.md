---
title: ADR 0274 — A failed deploy waits and tells the person once, and never switches the Dispatcher off
description: A deploy that fails counts toward no limit, tells the person once for each reason on Needs you, and is tried again on that device only when the Task's branch or base moves, the Task gets a checkpoint or moves, or the person acts on it, never for time alone; a Task whose base is another Task's branch is never deployed into it.
---

- Status: Amended
- Date: 2026-11-30
- Amends:
  - [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — its "When it cannot": a failure other than a conflict or a rejected push no longer counts toward `dispatch.failure_limit` and is not tried again until something moves; a base that is a Task's branch, or is gone from the remote, waits for the person
  - [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) — its "Switching off": only Dispatched sessions count toward `dispatch.failure_limit`, so a deploy never switches the other roles off
- Amended by:
  - [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) — lasting refusals skipped in candidates until the Task or deploy_branches changes
  - [ADR 0308](0308-land-waits-for-the-remote-bases-ci.md) — Land waits on the current base CI
- Related: [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md) (failed starts count), [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) (failures outside the Task), [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (never a Task's branch as base), [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) (Ready to merge on Needs you)

## Context

On 2026-11-30 the owner reported that Work "gets disabled after a while automatically". The run records and the Board show why:

- Northrend's `data/dispatch.sqlite3` holds failed deploys of T-xstep at 07:27:45, 07:28:16 and 07:28:47, each `could not deploy to origin/task/w0wzt-all-24-official-eu-languages-machine: fatal: couldn't find remote ref refs/heads/task/w0wzt-…`. At 07:28:49 Imprint commented on T-xstep that "the Dispatcher on this device switched itself off, every role, after 3 Dispatched sessions failed in a row". It failed again at 11:43 and 11:44. The Mac (device `5bc69d43`) wrote the same comment at 10:47, 14:22 and 14:25.
- No Dispatched session ran in any of these. [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) counts "anything else" that fails in a deploy toward `dispatch.failure_limit`. `guards.failures_in_a_row` counted these runs, and the deploy pass runs before every pass's sessions, about every 30 seconds. So one Task that cannot deploy switched off Work, Review, Refine and the Shepherd on every device with Deploy on, within a minute and a half of the person switching them on.
- T-xstep (gdpr-web-compliance) was made on 2026-11-29 from `task/w0wzt-…`, before [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md). Its first checkpoint records that branch as its base. On 2026-11-29 the same deploy stopped at "cannot deploy it: its base branch tracks no remote here", once and without a failure. `guards.remote_of` falls back to the remote of the folder's checked-out branch when the base tracks none. Once that checkout tracked `origin`, deploy fetched `origin/task/w0wzt-…`, which had been deleted from the remote.

## Decision

**A failed deploy counts toward no limit.** It is still recorded in the device's run record as `failed` with git's reason. `guards.failures_in_a_row` passes over deploy runs: they neither count nor end a row of failed sessions. Only Dispatched sessions count toward `dispatch.failure_limit`, as Imprint's switch-off comment already says.

**It waits until something moves.** A failed deploy's run record keeps where the Task's branch and its base stood (`refs`, JSON): in this copy, the base's remote-tracking ref and the branch's local and remote-tracking refs, read with one `git for-each-ref`; and on the remote, both branches as `git ls-remote` reports them, or nothing when the remote could not be asked. After that, the device's deploy pass leaves the Task until one of these happens:

- the Task moves, for example back through Review to Done;
- it gets a checkpoint;
- the person does anything on it: a comment, Ready for pickup, an assignment;
- its branch or its base moves in this copy: the person's fetch, another Task's fetch or a push from here. Every read checks this, the Board's strip included, without the network;
- its branch or its base moves on the remote, or the base comes back to it. Only the Dispatcher's pass asks the remote, at most every `PROBE_EVERY` (five minutes) for each waiting Task. A remote that could not be asked when the deploy failed and answers now counts as moved, so an outage ends without the person.

Time alone never lets the Task go: an unchanged Task stays held, however long it waits. When it goes, deploy still merges the commit of the Task's last checkpoint, the one the review passed, never a newer tip of its branch. A failed deploy recorded before its refs were is tried once more, and its new record keeps them. The device's own run record decides, so each device keeps its own count.

**The person is told once.** The first failure for each reason since the Task's last move writes one note to the person: git's reason and a link to merge it, tagged as the deploy's end (`role` deploy, `outcome` failed, `started` false, [ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md)). When the remote no longer has the base (`couldn't find remote ref refs/heads/<base>`), the note says "its base branch is gone from the remote" and asks the person to merge it where it should land. Needs you shows the note as **Ready to merge** ([ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md)) until a "Deployed" note follows.

**A Task's branch is never a deploy's base.** A Task whose recorded base is a `task/*` branch, made before [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md), is not deployed into it. It gets one comment to the person naming the project's main branch to merge it into, and no run is recorded, like ADR 0239's other refusals.

## Rejected alternatives

- **Keep counting deploy failures, with a higher limit or a limit of their own.** Deploy problems have nothing to do with Work or Review sessions. A Task with a gone base fails the same way on every pass, so any count would be reached within minutes and switch the sessions off anyway, as the five switch-offs of 2026-11-30 show.
- **Treat every failure as a refusal: say it once and look again on the next pass, as for a base without a remote.** A gone base or an unreachable remote is found only by fetching, so the device would fetch every 30 seconds for a Task that cannot deploy. No failure would show in the run record or on the Board's strip.
- **Try again only when the person acts.** A network failure of a minute would then hold a reviewed Task until the person noticed it. Watching the remote recovers from it unattended.
- **Try an unchanged Task again after an hour (`RETRY_AFTER`).** This record's first version did, and looked only at Board events. Its Dispatched review (Codex, 2026-11-30) failed it on both sides of that rule. In a disposable remote, it failed one deploy, advanced `origin/dev` without a Board event, and the next pass still held the Task. Its test also expected an unchanged Task to be tried again after the hour. A base that moves is what a waiting Task needs; an hour that passes changes nothing about a gone base or a refused push. Every hourly retry of an unchanged Task fetches, and often merges and pushes, only to fail the same way.
- **Fetch the base on every pass instead of asking with `ls-remote`.** A fetch of a gone base fails, so it cannot tell when the base comes back, and a fetch writes this copy's refs on every pass. `ls-remote` only reads, and answers for both branches in one call.
- **Deploy into a `task/*` base while the remote still has it.** Deploying a Task deletes its branch from the remote, so work merged into another Task's branch is lost when that Task deploys first. Pushing to the base after it was deleted would also create the branch again. [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) already keeps new work off Task branches.

## Consequences

- A Task that cannot deploy no longer stops Work, Review, Refine or the Shepherd on any device. The person sees one Ready to merge entry with git's reason, and merges it by hand or fixes the cause.
- While nothing moves, a device never tries such a Task again. Its Dispatcher asks the remote about it at most every five minutes, one `ls-remote` that waits at most 30 seconds, and reads this copy's refs on every pass. The Board's strip reads only this copy's refs. A failed deploy costs one more `ls-remote`, up to 30 seconds when the remote does not answer, to record where the remote stood.
- A remote that refuses pushes for good (permissions, a protected branch) holds its Tasks until something moves; in an active project the base moves often, and each move costs one more attempt, said to the person only when git's reason changes.
- An unreachable remote never switches the Dispatcher off through deploys. Its Ready to merge entries and the failed runs on the Board's strip show it instead.
- Tasks made from a Task's branch before ADR 0268 wait for the person instead of deploying into that branch.
- A note's reason is the first line git printed. When git's message changes from one attempt to the next (a different path or host), the person may get a second note for the same cause.

## Invalidation conditions

- If deploy gains a way to move a Task onto the project's main branch itself (rebasing a Task made from a Task's branch), the refusal of a `task/*` base is replaced by it in a new record.
- If asking the remote every five minutes becomes a cost (many waiting Tasks, metered links, a rate-limited host), the asks are batched per remote or their interval grows.
- If deploy starts merging a newer tip of a Task's branch than its last checkpoint, a moved branch no longer means the same reviewed work, and this rule is revisited.
- If a deploy starts a client session (an agent resolving a conflict while deploying), the failures of that session count toward `dispatch.failure_limit` again, as other sessions' do.

## Validation

`tests/test_dispatch_deploy.py` (21 tests, all passing on Linux on 2026-11-30) adds:

- a failed deploy is recorded, writes one note to the person with git's reason, shows as a Ready to merge row and leaves `failures_in_a_row` at 0;
- four failed deploys in a row, each let go by the person's comment, leave every role on, with no switch-off comment and one note;
- a failed Task is not tried on the next pass, nor when the remote is asked on every pass and still cannot answer, nor a day later. The person's comment lets it go at once, and it then deploys, which ends its Ready to merge row;
- with a remote that refuses pushes to `dev` and still answers, an unchanged Task stays held after the refusal is lifted. A commit pushed to `dev` elsewhere, with no Board event, lets it go when the Dispatcher asks the remote, but not on a Board read; it then deploys onto the moved base;
- the same base move, fetched into this copy, lets the Task go on a Board read, without asking the remote;
- a commit pushed to the Task's branch after its review, without a checkpoint, lets the Task go; deploy pushes the reviewed commit, not the newer one;
- a remote that could not be asked at the failure lets the Task go once it answers, but not before `PROBE_EVERY`;
- a failure recorded without refs is tried once more and then held;
- a Task that goes through Review to Done again is tried again;
- a base deleted from the remote fails with the "gone from the remote" note, pushes nothing and waits while the remote still lacks it; pushed back, it deploys;
- a Task whose recorded base is `task/…` is never deployed, gets one comment naming `dev`, records no run and shows as a Ready to merge row.

On Linux the same day, the dispatch modules (api, base, claims, comments, features, generations, guards, lifecycle, limits, loop, refine, remote, reviews, roles, shepherd, takeover, two_devices) and `test_needs_you` passed: 263 tests. So did `test_adr_records` and the docs checks. After the corrective change, `test_dispatch_deploy` and the shepherd, roles, guards, loop, needs-you, api, lifecycle, limits, two-devices, keep and base modules passed again: 21 and 161 tests. Not run: Windows, a deploy against the real gdpr-web-compliance remote, and the Mac.
