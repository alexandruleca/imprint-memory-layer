---
title: Dispatcher pushing and Land
---

When a session moves its Task to Review, Istaryo itself (never the session) pushes the Task's branch to the remote the base branch tracks, without force, so another device can review or take it over; before reviewing or taking over, a device fetches that branch ([ADR 0238](../adr/0238-task-branches-travel-through-the-base-branchs-remote.md)).
The push follows the move within seconds, while the session may still be writing, on a thread of its own so a stalled remote never holds the Dispatcher's watcher, and again when the session ends ([ADR 0339](../adr/0339-imprint-pushes-a-work-runs-branch-as-soon-as-its-session-moves-the-task-to-review.md)).
A device whose review finds the Task's last commit missing even after fetching waits up to ten minutes from the move to Review, fetching again on each pass, before it comments that the work is not there; a Stale takeover, or a base that tracks no remote, comments at once ([ADR 0340](../adr/0340-a-review-waits-for-a-tasks-branch-for-ten-minutes-after-it-entered-review.md)).
A Work or Review run that ends any other way (a Question, a release, a stop, its time limit or a failure) has its branch pushed the same way when the remote lacks its last commit ([ADR 0329](../adr/0329-a-dispatched-runs-commits-reach-the-remote-however-the-run-ends.md)).
A project whose branch tracks no remote pushes nothing, and its work stays on the device that did it.

The flow is **Work → Review → Land** ([ADR 0291](../adr/0291-work-review-land-are-the-dispatchers-flow.md)).
With **Land** on, a device merges clean work a Dispatched review passed or that you moved to Done ([ADR 0295](../adr/0295-the-persons-done-means-land-it.md)) into its base and pushes it with Istaryo's own Git commands: a fast-forward when that branch has not moved, else a merge commit with the repository's git identity, never forced, never touching your checkout, and never to the remote's default branch (usually `main`) unless `dispatch.deploy_branches` lists it.
Land makes that merge in a repository of Istaryo's own, `~/.imprint/merge/<project>.git`, which reads only objects whose content matches their id, never your repository's shared object store ([ADR 0395](../adr/0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)).
When your repository signs its commits (`commit.gpgSign`), the merge is signed with its key by your own signing program.
The same signing setting applies to the published ADR renumbering and landing commits Istaryo makes with `commit-tree` ([ADR 0402](../adr/0402-adr-landing-commits-are-signed-like-the-projects-merges.md)).
A merge repository whose object format differs from the project's is refused with a note naming both formats and the folder to move.
When the reviewed commit is missing here, Land tells you once and lands nothing, even if the branch tip would conflict.
The Task stays Done with a "Deployed" note, and the remote Task branch is deleted.
Where direct landing is unavailable, and the device has GitHub's `gh` signed in and the project's remote is on GitHub, it opens one **pull request** per reviewed Task into that branch, for you to merge on GitHub.
A clean pull request uses the Task branch.
A new pull request for prepared work or a numbered ADR integration uses `land/<task-id>-<slug>`.
Land can advance an existing head when the result builds on it.
Its title starts with the Task id.
Its body names the Task, quotes the review that passed it, and lists its commits and, from a stacked branch, what it leaves out.
It shows under Needs you's **Waiting to land** as waiting for your merge, with its link.
A closed, unmerged pull request shows how to reopen it or ask Land to try again, with its link when it matches the project's repository.
A device with a checkout can verify the link against its Git remote.
A paired device without the checkout can show that link when Land's latest note describes an open pull request and the link matches the project's repository recorded on the Board.
A trusted landed answer takes precedence.
The Dispatcher's **Needs a look** groups open pull requests and shows the link on each Task's chip.
With a local checkout, **unknown here** appears at the end of the strip and does not count toward the landing total or start Mend.
Without a local checkout, **unknown here** is shown only on the Task.
[ADR 0373](../adr/0373-land-pull-request-notes-travel-to-devices-without-the-checkout.md) records these rules.
An open one takes new commits when the Task changes, and Land can merge it once approved where this device may do so.
Merging it on GitHub lands the Task, with a "Deployed" note naming the pull request and its merge commit.
Closing it unmerged brings the Task back to you, and your next change to the Task opens a new one.
Without `gh`, or on another host, you get one comment with a link instead ([ADR 0290](../adr/0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md)).
A deploy that fails for another reason (the remote unreachable, the base gone from it) tells you once, with git's reason, as **Ready to merge** on Needs you; that device tries it again only when the Task's branch or its base moves, here or on the remote, or when you act on the Task (a comment, a move, Ready for pickup), never because time passed, and a failed deploy never counts toward switching the Dispatcher off, which counts only sessions.
A Task made from another Task's branch is never deployed into that branch ([ADR 0274](../adr/0274-a-failed-deploy-waits-and-tells-the-person-once-and-never-switches-the-dispatcher-off.md)).

Land also takes approved GitHub pull requests with no failing checks, matching the approved head and the Task's base.
A device that previously enabled only Shepherd lands through approved pull requests into non-default branches, even if the default is listed in `dispatch.deploy_branches`.
The CLI accepts the old `deploy` and `shepherd` names with a migration note for one release.
Each pass resolves a project's folder and remote once; an open pull request is re-checked about every five minutes, and a merged, closed or missing one is not asked again until the Task changes; a lasting refusal (a Task's branch as base, no upstream remote, or a default branch not allowed) is not retried until the Task changes or you list the base for Land ([ADR 0280](../adr/0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md)).
Until then a Task whose pull request is merged, closed or missing is left out of the pass before its Blockers, holds or git are checked, so Done Tasks landed by hand, or on a host without pull requests, cost a pass nothing.

## Tasks on a Feature branch

With [Feature branches](worktrees.md#feature-branches) enabled, Land merges a reviewed Task into its Feature’s shared branch in the same repository.
Moving the Task to Done yourself gives the same approval.
The shared branch must match the Task’s recorded base and the Feature’s Board entry.
Land uses the remote tracked by the Feature’s project base, even after you switch branches locally.
It opens no pull request for an individual Task, including where the project base requires a pull request.
A device restricted to approved pull requests cannot make this direct push.
After a merge, Land removes the Task branch only if it still points at the reviewed commit.
A newer push stays on that branch.

If a Task conflicts with the Feature branch, a [landing session](#landing-sessions) resolves it in isolation.
Istaryo checks the merge parents, publishes the resolution as a fast-forward of the Task branch, records the new checkpoint and returns the Task to Review.
The Feature branch stays unchanged until the new review passes or you move the Task to Done ([ADR 0461](../adr/0461-a-feature-branch-conflict-returns-the-task-to-review.md)).

A merged Task shows **on the Feature branch** until its Feature lands on the project base.
It stays out of **Waiting to land**.
A finished Feature awaiting landing counts once per project toward the pause on new Work, so an unfinished Feature can still start its remaining Tasks.

### Combined review and CI

When you enable the Feature for dispatch, Land checks full CI on the shared branch from its first merged Task ([ADR 0465](../adr/0465-review-and-ci-must-pass-on-the-same-feature-commit.md)).
For a GitHub Actions `.github/workflows/ci.yml` or `ci.yaml` that runs only on a pull request into the base, Land opens a draft then and marks it ready after review.
If neither workflow exists and the repository has other workflows, or the branch filters cannot be read, Land reports why it cannot verify full CI.
If there are no workflows, the Feature says no CI ran and the review decides.

Once the repository's Tasks are Done or Cancelled and their changes have landed on the shared branch, Land brings the project base into that branch.
With branch reviews enabled, one Review session checks the combined change against the Feature description in a detached checkout.
It uses another client than the one that worked the most Tasks when available.
The session ends with one verdict for that commit, which may come with its reasons around it.
Without a clear verdict the review counts as failed and runs again.
The completed Task used for the claim stays Done.
When the base or the Feature changes during the review, such as when another Feature lands, the run ends as stopped without counting as a failure, and the new commit gets its own review.
Each finding becomes a Ready Task in the Feature, with its file and reason.
At `dispatch.review_rounds`, the findings wait in Backlog assigned to you in **Needs you**.
Choose which ones to work and return those to the agents through the Board.

Open the Feature's details to see the branch, commit and review and CI results.
A changed branch commit must pass a new review and its own full CI before it can enter the queue.
A failed, pending or unreadable CI run holds the Feature out of the queue.
See [ADR 0453](../adr/0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md).

### Landing a complete Feature

Each repository lands once its own Tasks are complete.
A Blocker in another repository of the Feature holds publication until its work reaches that repository's base.
Adding a Task after landing reopens only its repository, on a fresh branch.
The next review and landing cover only the new work ([ADR 0469](../adr/0469-feature-publications-are-recorded-per-repository.md)).

Where a GitHub repository requires a pull request, Land opens one for the Feature and lists its Tasks, reusing any draft from CI.
The Feature details link to the pull request for you to merge.
Land checks the reviewed head, target and reported merge commit on the remote base before recording the landing, including after a squash merge.
If you need one pull request per Task, list the project in `dispatch.per_task_pr_projects` before starting the Feature.
Set this on each device that starts Tasks.

When direct landing is enabled, Land publishes one reviewed Feature at a time to the project base.
It can use the remote’s default branch only if you list it in `dispatch.deploy_branches`.
Devices configured to land only pull requests skip this direct step.

Land brings base updates into the shared branch, including any [ADR renumbering](../adr/0321-land-integrates-adrs-before-publication.md).
A conflict or failed full CI starts a landing session to fix the Feature on its branch.
The changed commit needs a new combined review and full CI.
After two unsuccessful attempts, a Task in **Needs you** explains the problem and the queue continues.
Fix the cause and move that Task to **Done** to have Land try again.

Use `istaryo tasks branches FEATURE pause` to hold publication while the branch takes in base changes.
Other Features can land in the meantime.
Use `istaryo tasks branches FEATURE resume` to continue with checks against the current base.

The merge contains the exact files that passed review and CI.
If another device lands first, the next Feature must take in that change and pass the checks again.
The Board records the merge commit on the Feature and its completed Tasks in this repository.
Land removes the shared branch and managed Task branches from the remote when they still point to the published revisions.
If the publishing device stops just after pushing, another device can recover the landing from the merge's parents and tree.
When the review result has yet to sync, recovery also requires Land's exact merge message for that Feature and branch.
The recovering device records what landed, leaves the review pending and keeps the remote branches.
See [ADR 0467](../adr/0467-features-land-one-at-a-time-on-the-tested-tree.md).

### Conflicts between Features

After a Task lands on a Feature branch, Istaryo tries that branch against each other open Feature branch in the same project on the same upstream.
It also checks after bringing the project base into the branch.
A trial reads the published tips, leaves worktrees and refs alone and pushes nothing.
A pair of unchanged tips reuses its last result.

If Git finds a conflict, both Features show the files and the Tasks that changed them in `istaryo tasks show` and the Board data.
The next Dispatched session on either side gets the same warning for its project.
Work, Review and Land can continue.
A clean trial clears the warning, as does landing, cancelling or opting out either Feature.
If Git cannot check the pair, Istaryo keeps the previous result until it can try again ([ADR 0464](../adr/0464-one-trial-merge-warns-both-features.md)).

## Blockers

Inside a Feature, a Done Blocker counts once its work is on the shared branch in this repository.
Outside that Feature, the project base must contain the work, even if another Feature’s branch already includes it.

Land holds a Task with a Blocked mark or an open Question, including an approved pull request.
The CLI and the Board's Dispatcher strip show a reviewed Done Task under Waiting to land with `blocked: <reason>`.
The hold adds no run, comment, or failure and clears when the block does ([ADR 0318](../adr/0318-a-tasks-own-block-holds-landing.md)).
Land respects a Task's Blockers: a reviewed Task is merged only once each Blocker is Done and, for a Blocker in the same project whose checkpoint names a commit, that commit is in the branch the merge goes into, the same rule Work follows.
Until then the Task waits with no run, comment or failure, and `istaryo tasks dispatch status` and the Board's strip say it "waits for T-… to land"; the first pass that finds its Blockers there merges it.
A Blocker this device deploys or fetches counts on the next pass, one merged elsewhere within five minutes, so linking one Task behind another sets the order they land in ([ADR 0282](../adr/0282-deploy-waits-for-a-tasks-blockers-to-land.md)).

A Blocker must reach Done.
If a Blocker in the same project has a commit in its latest checkpoint, that work must also have **landed** in the Task's base: the commit is an ancestor, or a recorded landing commit is (the commit Land's "Deployed" note names, such as the merge of a stacked Task's `land/` pull request,
[ADR 0292](../adr/0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md)), or the Task's own changes since its branch was made are there ([ADR 0286](../adr/0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md), [ADR 0306](../adr/0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md)): bringing them in with `git merge-tree --write-tree` changes nothing in the base, or,
with a commit (or merged pull request) naming the Task in the base and no newer one reverting it, nothing with `-Xours` there or at that commit; or every own commit has a verified match in the base through patch equivalence (`git cherry`) or a same-subject commit that holds its changes without conflicts ([ADR 0319](../adr/0319-rebase-landing-verifies-each-commit-and-fetch-freshness-names-the-base.md)).
Squash merges, cherry-picks, rebases, differently named PR heads, stacked branches and a file renamed as it landed count.
When the Task's recorded base is another Task's branch, landing in the project's main base counts too.
A Blocker from another project counts once it is Done.
The Dispatcher refreshes the upstream for this check before it starts a session.
The Board's **Needs you** and interactive task selection use the base refs this device has locally.
**Needs you** names the Blocker whose work is still missing from that base.
A Done Blocker without a checkpoint commit satisfies the dependency.
Deploy's "already in" note uses the same `landed` check, including for a Task whose recorded base is a Task branch when the work is already on the project's main base.
When that recorded Task branch is no longer here, the check compares with the project's main branch alone, where the Task's next start goes on from ([worktrees](worktrees.md#a-start-that-finds-an-old-branch)).

## Base CI before landing

Land checks `.github/workflows/ci.yml` on supported GitHub destinations before a direct or approved-PR push changes the base.
It uses the device's `gh` to ask for a push run on that branch at the exact fetched SHA.
It follows external updates and checks the actual commit it pushed, including a merge commit.
Git rejects the update if the base changed in the meantime, and Land tries again against the new head.

An unknown verdict waits for `dispatch.ci_wait_minutes` (60 by default), including after a restart.
Land reports a timeout once for that head and may then proceed.
A definite failure holds the base until its current commit passes CI, including on a rerun.
Needs you shows one entry per failure episode with the SHA, run link and Land updates since the last known green result.
These checks do not consume session slots or hold unrelated bases.
Non-GitHub remotes, missing `gh` and repositories without that workflow keep their usual landing behavior, with an explanation in Dispatcher status.
A temporary GitHub error or missing run does not change repository support or clear a hold.
[ADR 0308](../adr/0308-land-waits-for-the-remote-bases-ci.md) records the policy.

## Landing sessions

When Land can merge or open a pull request for a reviewed Task and finds conflicts or a stack of another Task's unlanded work, it starts a Dispatched landing session ([ADR 0292](../adr/0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md)).
The Task stays Done and retains its reviewed checkpoint.
Istaryo starts the session's Git operation on a fresh branch from the current upstream base.
It merges the reviewed commit for ordinary conflicts, or cherry-picks only commits naming the Task with `-x` for a stack.
A stack without identifiable commits waits for you to identify the work.
The session records conflict resolutions and project checks in checkpoints.
One checkpoint can hold both, as long as it names the files it resolved.
When it needs a product decision, it asks a [Question](../tasks.md#questions) and Land waits for the answer or an assumed recommendation.
The Task stays available past its usual archive date until Land records its deployment.

In a project that keeps architecture decision records in `docs/adr/` with their index in `docs/adr/README.md`, as this one does, Land first numbers a Task's new records after the base's highest and merges the index record by record, rebuilding its decision log.
A number another Task took meanwhile, or a conflict in the index alone, therefore needs no separate conflict-resolution session.
Land numbers the ADRs in a stack using only the selected patches and preserves each pick's original commit ID.
If those patches also conflict, the session resolves the remaining conflicts and checks that the records and index agree.
Land combines independent amendment links on the same published record when the rest of the record agrees.
For pull requests, the prepared tree reflects the target Land fetched, so merge against the current base only after its checks pass ([ADR 0321](../adr/0321-land-integrates-adrs-before-publication.md)).
To merge such a branch yourself, run `python scripts/land-adrs.py <branch>` on the base instead of `git merge` ([ADR 0305](../adr/0305-the-merge-path-numbers-a-branchs-adrs-and-merges-their-index.md)).

Landing sessions count toward the same concurrency, daily and failure limits as Work.
Land validates the finished Git history and takes the prepared result on the device that produced it.
It applies the existing merge permissions or opens the Task's pull request with the resolution notes and check results.
If the base advances before publication, Land evaluates the new base on its next pass.
If repeated session failures hand the Task to you, unassign yourself to let Land try again.
