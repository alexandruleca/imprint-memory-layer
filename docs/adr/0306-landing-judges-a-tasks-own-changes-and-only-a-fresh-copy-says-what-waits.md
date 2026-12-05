---
title: ADR 0306 — Landing judges a Task's own changes, and only a fresh copy of the base says what waits
description: Work outside the base's history is landed when the Task's own changes since its branch was made are there (a commit naming it, back to the newest revert, or the same changes, or the same commit subjects after a rebase); a Done Task with no commit has nothing to land; a device that lacks the work, or whose copy of the base is over a day old, answers unknown, and fetches a stale base in the background; a device's synced answer never replaces a better one.
---

- Status: Amended
- Date: 2026-12-01
- Amends:
  - [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) — how `landed` judges work outside the base's history: by the Task's own changes since its branch was made, not everything since the full merge base, with a naming commit checked back to the newest revert, and two more ways to be in (the same changes; the same subjects after a rebase)
  - [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — which answers a device gives and shows: nothing to land without a commit, unknown without the work or without a fresh copy of the base, and which device's synced answer stands
- Amended by: [ADR 0319](0319-rebase-landing-verifies-each-commit-and-fetch-freshness-names-the-base.md) — verify each rebased commit and ignore a `FETCH_HEAD` from another branch
  - [ADR 0373](0373-land-pull-request-notes-travel-to-devices-without-the-checkout.md) — the latest open pull request note can supply the link when the checkout is elsewhere
- Related: [ADR 0289](0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md) (Work's pause counts these answers), [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md) (the background refresh), [ADR 0303](0303-a-read-asks-git-one-question-about-a-done-tasks-work-and-the-blocker-check-shares-only-answers-about-its-own-ref.md) (one question about the work on a read), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (the first checkpoint names where a Task's branch was made)

## Context

On 2026-12-01 about 21:15, Northrend (v0.68.0-dev.2) showed 34 Done Tasks waiting to land. Its Work pause (ADR 0289) stopped every new Task, and the Land role would have started landing sessions for six imprint Tasks and opened pull requests for thirteen gdpr Tasks. A read-only check against git, with the installed `landing._landing_of`, found 12 that really had work off their base (gdpr T-kr2kr, T-9qbbx, T-s1nja, T-gb4g1, T-rvc0q, T-241rx, T-t2hjr, T-9hq71, T-v0a7t, T-tp168, T-h721m; imprint T-2jctz). The other 22 were in, or had nothing to land:

- **Squash, rebase and pull-request landings missed.** ADR 0286 counts work outside the base's history only when a commit naming the Task is there and `git merge-tree -Xours` from the full merge base leaves the base's tree unchanged. A stacked Task's full merge base brings its parent's commits too (gdpr T-w0wzt, T-xstep, T-v5key and others, landed through PRs #83 and #84). T-byzex's migration was renumbered from `0025_authenticator_move.sql` to `0026_` when PR #81 squashed it, so the merge added the old file back. T-dpff5, T-xhhza, T-cs37k and T-31n67 were rebased onto dev with their subjects kept and no commit naming them; later changes to the same lines made the content check fail.
- **No commit.** T-z5d8h, T-942kz and T-r86rp have no checkpoint commit and showed "no folder or remote". T-hz9p0, T-z7zw1 and T-yn3e9 name the branch `dev` and no commit, so the base's own tip stood in for their work and they flipped to "waiting for Land" whenever origin/dev moved during a read.
- **Answers from devices that cannot know.** bedrock cloned imprint into `~/.imprint/projects/` (ADR 0253) and never fetched it again. It wrote about 60 `not_pushed` answers into the synced `landing:` settings, because the Task branches were never in its clone, and Outland.local did the same for T-8xpc6 and T-h7eez. A device without the folder showed them. Each refresh also rewrote any answer whose row another device wrote last, so two devices took turns rewriting it.

The gdpr PR #84 batch also showed the opposite case: T-h721m's change landed as `8448161` and was reverted in `487e89a`, so its work is not in `main` although a commit names it.

## Decision

**The Task's own changes.** Work whose commit is not in the base tip's history (`guards.landing`) is judged by what the Task changed since its branch started. That starting point is tried two ways: the commit the Dispatcher made its branch from, read from its first checkpoint ("made from `<branch>` at `<commit>`", `guards.made_from`), when that commit is in the work's history, which drops a stacked parent's changes; then the work's merge base with the tip, which drops base commits the branch merged in. It is landed when one of these holds, in this order:

1. **evidence**: commits in the tip name the Task (its id, branch, or `Task/<id>`, since it was made) or its merged pull request. They are read newest first and back to the newest one that reverts (`revert…` or `This reverts commit`), since what came before a revert is no longer in. Bringing the own changes in with `-Xours` leaves the tip's tree, or a naming commit's tree, as it is. A file the work adds that the tree holds byte for byte under another path counts as there. A file in the work that is empty, changed or removed in the tree does not.
2. **content**: without `-Xours` and without evidence, bringing the own changes into the tip leaves its tree as it is.
3. **rebased**: every commit of `tip..work`, merges aside, has its subject among the tip's commits since the Task was made, and every subject is at least 12 characters.

Land's already-in note says which (`squash/cherry-pick`, `with the same changes`, `rebased`) and through which commit. On a Board read (ADR 0303) only the ancestry question is asked; the rest is left to the background.

**Nothing to land.** A Done Task with no checkpoint commit and no branch, or a mainline branch (or the base itself) and no commit, is landed on every device, with or without the folder. A base branch's tip is never taken for a Task's work.

**What a device cannot say.** A device whose copy of the repository lacks the work's commits answers **unknown here**, not "not pushed": a device that has them says whether they were pushed or squashed away. A device answers "not landed" only from a copy of the base fetched within a day (`FRESH_FOR`). That is the newer of the repository's `FETCH_HEAD` and the log of `refs/remotes/<remote>/<base>`, read from the files. An older copy answers unknown here. The background refresh fetches a project's base whose copy is older than an hour, at most hourly each (`FETCH_AFTER`), so a device's own folders stay fresh. A clone that nothing else fetches is fetched, or, if the fetch fails, gives no answer.

**Which synced answer stands.** One `landing:` setting per Task syncs, newest write wins. A device writes its answer only when it differs from its own last one and:

- it is not unknown here, since a folder git could not read for a moment must not erase what is known;
- and the stored answer is none, unknown, another device's about other work, or another device's not landed with an older fetch than this one's.

Another device's landed answer about the same work stands. A device without the folder shows another device's answer only when it is about the Task's current work and is landed, or is not landed with its device's fetch time within a day of answering. Answers written before this record, which carry no fetch time, are not shown when not landed. Every answer now carries its device's fetch time and the base commit it compared with.

## Rejected alternatives

- **`git cherry` / patch-id equivalence.** It catches a clean rebase, but T-dpff5, T-xhhza and T-cs37k were rebased with conflicts resolved (`git cherry` marks them `+`), and it says nothing about a squash. A merge tree of only the own changes covers squash, rebase and stacking with one mechanism, and the subject rule covers rebases whose patches changed.
- **Evidence at a naming commit without stopping at reverts.** It finds code moved after landing, but it called T-h721m landed after its revert.
- **Accepting any added file whose content exists elsewhere, without evidence.** An empty `__init__.py`, or a file copied from another, would count as landed. Renames are accepted only with a naming commit, and never for an empty file.
- **Never fetching, and answering unknown when the copy is old.** gdpr's `main` moves only when Alex merges, so a day without a fetch would hide its 11 real waiting Tasks. A fetch of the base alone, hourly and only in the background, changes no branch the person works on.
- **Letting "unknown here" withdraw a device's own earlier answer.** A transient git timeout while resolving a folder (seen during this record's live check) would rewrite every one of the device's answers twice, and other devices would lose what is known meanwhile.
- **Trusting every synced answer, as before.** A device that never fetched or never had the Task branch wrote "not pushed" for work long in `dev`.

## Consequences

- An unlanded Done Task costs up to about a dozen more git calls when its base moves: two starting points, naming commits, and the leftover check. Through WSL that is a few seconds per Task in the background refresh. A landed answer is still kept without git (ADR 0302).
- The background refresh may reach the network: one `git fetch <remote> <base>` per project at most hourly, without prompting for credentials. A device that cannot fetch says so in the server log once per try.
- A device with the folder but without the work (another device's local branch) shows the Task as unknown here, and Work's pause and Needs you no longer count it there (T-99bj7).
- Peers on releases before this one still write their old answers. A device on this release shows such a row's not-landed answer only from a device with a fresh fetch, and replaces it with its own better one once.
- A Done Task with no commit leaves Needs you's Waiting to land.

## Invalidation conditions

- If a project's mainline is rewritten (force-pushed or reset) after a landing, revisit "another device's landed answer stands": a revert is caught, a rewrite is not.
- If teams use short or generic commit subjects such as "wip" and "fix tests" for whole Tasks, drop the subject rule or require the Task id in the subject.
- If background fetching is unwanted on some device, add a setting and answer unknown there instead.

## Validation

T-28cja, 2026-12-01, on Linux (WSL Ubuntu-26.04, Python 3.12, git 2.53):

- `tests/test_dispatch_landed.py` `OwnChangesCase` covers:
  - a stacked Task squashed without its parent: landed only from its made-from commit, while the old full-merge-base check fails;
  - a rebase whose lines changed later;
  - short subjects that prove nothing;
  - code moved after a squash: landed at the naming commit;
  - a revert: not landed, and landed again after a newer naming commit;
  - a migration renumbered as it landed;
  - an added file found elsewhere without evidence: not landed;
  - the same changes made on the base;
  - a Board read raising `Deferred` after the ancestry question.

  Each of revert stop, rename tolerance, subject rule and made-from start, switched off one at a time, fails exactly its own test.
- `tests/test_landing.py` covers the rest:
  - `LandingByOwnWork`: nothing to land with no commit and without a folder; a commit on the base never taking the base's tip as its work; missing work as unknown; a copy over a day old as unknown, and a fresh one as not pushed; the background fetching a stale base and not again within the hour.
  - `SyncedAnswers`: the trust and write rules.
- Live, read-only, on Northrend's Board and its WSL checkouts, with this record's code under the installed runtime's Windows Python, computing every Done Task of both projects (no settings written):
  - The 22 above, and the six with no commit, read landed.
  - gdpr's 11 real ones read waiting: not pushed, or stacked on T-26akv. T-h721m reads not pushed after its revert.
  - T-2jctz reads landed: it was merged into dev (1c86a9cb) during the check.
  - The only other imprint Tasks waiting were T-99bj7 and T-k3rex, Done with review commits not yet merged while Land is off.
  - Totals: imprint 151 landed and 2 waiting, gdpr 43 landed and 11 waiting. 310 s for 208 Tasks with nothing cached; an unlanded Task took 3.5-8 s.
