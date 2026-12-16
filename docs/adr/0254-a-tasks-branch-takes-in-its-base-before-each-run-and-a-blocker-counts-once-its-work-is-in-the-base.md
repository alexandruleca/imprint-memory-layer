---
title: ADR 0254 — A Task's branch takes in its base before each run, and a Blocker counts once its work is in the base
description: Before every work or review run, Imprint merges the Task's freshly fetched base into its branch and leaves any conflict for the session to resolve, and a Task blocked by another becomes takeable only once that Blocker's work is in the base.
---

- Status: Amended
- Date: 2026-11-29
- Amends:
  - [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) — Imprint takes in the base and the session may finish that merge
  - [ADR 0211](0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md) — Done Blockers in the same project with checkpoint commits must be in the base
  - [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) — Imprint also publishes automatic integrations before launching the session
- Amended by:
  - [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) — its Blocker rule: a Done Blocker's work counts once `landed` is true (ancestry, recorded landing, or evidence plus no-op content), including in the project's main base when the recorded base is a Task branch
  - [ADR 0380](0380-a-failed-fetch-starts-work-from-the-tip-imprint-last-fetched.md) — a failed fetch falls back to the tip Imprint last fetched
  - [ADR 0390](0390-the-person-can-repoint-a-ported-task-to-the-project-base.md) — a verified explicit base correction takes precedence over the original checkpoint
  - [ADR 0448](0448-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) — inside a Feature, a Blocker counts once on the Feature branch; between Features, once on the project base
- Related: [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy merges a reviewed Task into its base)

## Context

A Task's first run makes its branch from the branch checked out in the project's folder. Later runs continue that branch (`imprint/dispatch/worktrees.py`), and nothing brings the base's newer commits into it. Sessions may not merge (ADR 0223). Northrend's runs on 2026-11-29 show what that costs:

- **T-akmbd.** It needed the code of its Blocker T-h7bjp. T-h7bjp was Done on the Board, but its branch was not merged into the base. The session tried to merge that branch into its own, the client's safety check refused, and it stopped without writing code, in two runs.
- **T-e5zyz and T-942kz.** Their reviews failed on ADR numbering, because each branch was made from a dev that lacked ADRs other branches had since landed (0247–0249), and neither session could merge dev in. T-e5zyz could only be merged by hand.

## Decision

**The base, before every run.** Before each work or review run on an existing Task branch, Imprint's own git code does two things in the worktree:

1. It fetches the Task's base. That is the branch the Task's first run started from, taken from its remote when it tracks one, else the local branch.
2. It merges the base into the Task's branch with a merge commit under the repository's git identity, as Deploy does (ADR 0239).

If fetching fails, Imprint logs the failure and uses the cached upstream ref when available. The prompt identifies the fallback. If local edits prevent a clean start, Imprint preserves them and names the deferred base in the prompt. A worker commits the edits before taking in that base. A reviewer returns the Task to Ready for a worker. If the Task branch also advanced on another device, the session preserves its local edits and returns the Task to Ready so Imprint can integrate the newer checkpoint on the next run.

It never rebases and never forces a push: Task branches are pushed and other devices fetch them (ADR 0238).

**Conflicts.** When the merge conflicts, Imprint leaves it in progress in the worktree and says so in the session's prompt. The session resolves it and commits as part of its work. The built-in `imprint-dispatch` skill allows a Dispatched session this one merge: the base into its own Task branch. Every other merge, and every push, stays forbidden.

When a newer Handoff has diverged from the Task branch, for example after additional interactive work, Imprint merges it before taking in the base. If that integration conflicts, Imprint names the pending Handoff merge in the prompt. The session may finish the merge Imprint started. It checkpoints the result and returns to Ready if the named base still needs to be merged.

For a Task with a remote, Imprint pushes automatic integration commits before recording them as the run's Handoff. This keeps the checkpoint fetchable even if the client never starts or gives a verdict. If publication fails, Imprint keeps the previous Handoff commit and tells the person. A reviewer gives a verdict on the work even if that push fails, checkpoints the reviewed Task branch and commit at the verdict, and Imprint retries publication. A reviewer that finishes a conflicted merge checkpoints the result and Imprint pushes it at the verdict so a Deploy device can fetch it.

**ADR numbers.** A session whose ADR number the base already took renumbers its own record, as the ADR index says ("whoever merges second renumbers"). A reviewer judges numbering on the merged branch.

**Blockers.** A Blocker must be Done. Its work must also be in the Task's base when both Tasks belong to the same project:

- When the Blocker's last Checkpoint names a commit, that commit must be an ancestor of the base.
- A Blocker without a commit counts once it is Done. A Blocker in another project also counts once it is Done, since its commit belongs to a different project.

Until then the Task waits, and the Needs-you entry says which Blocker's work has not reached the base yet.

## Rejected alternatives

- **Rebasing the Task's branch onto the base.** It rewrites a branch that is already pushed and that other devices have fetched, and it needs a forced push.
- **Leaving the merge to the session.** T-akmbd's client refused it, and the session rightly did not work around the refusal. Imprint's own git code does it the same way every time.
- **Merging the base only before a review.** The worker would still build on old code, and the reviewer would meet conflicts it may not fix.
- **Reserving ADR numbers on the Board.** That is a mechanism for one repository's convention. Once the base is merged in, the collision shows in the branch that has to renumber.
- **A Blocker counts once it is Done, as now.** T-akmbd started twice on a base without its Blocker's work.

## Consequences

- Task branches gain merge commits, and Deploy more often finds a branch that already contains its base.
- Resolving a conflict becomes part of a session's work, and a review sees the merged result.
- A Task waits while its Blocker is Done but not yet merged, for example while a pull request to the base waits for the person.

## Invalidation conditions

- If a client's safety check refuses resolving a conflict in a merge Imprint started, a conflicted merge must be handed to the person instead.
- If a project requires linear history, the base must be rebased in while the branch is unpushed, and merged after that.

## Validation

The Dispatcher tests use disposable repositories and local remotes to cover base updates, merge parents and author identity, review diffs, conflict handoff, interrupted worktree recovery, cached upstream fallback, and Blocker ancestry. The same tests run in the native Linux and Windows CI matrix. The original remote and merge regression suite passed on Linux and native Windows. The follow-up handoff publication and interactive review regressions passed on Linux, including abbreviated Handoffs with conflicts, rejected pushes at a passing verdict, and prior Task history beyond the ten most recent checkpoints. Native Windows execution of those follow-up cases remains unverified because this session could not launch a Windows process from WSL. The full Linux suite stalled in the FastAPI TestClient on both the base revision and this branch.

- **Published Task tip before the Handoff (T-ef2d4, folded from T-cyhks):** the prior tip is the latest Task-branch checkpoint, unless an earlier checkpoint's commit already holds it, and the fetched remote-tracking tip only when it holds that one. When a device already has the Task branch and the prior tip is not in HEAD, `worktrees.prepare` takes that tip in before integrating the Handoff—fast-forward when possible, else a merge commit—only on a clean worktree with no merge in progress. A Dispatched review or takeover starts at that tip, never at an older Dispatcher "continuing at" commit that outranked a worker's later checkpoint as the Handoff's last event, and never merges back a checkpointed commit the worker amended or reset away. Covered by `test_third_interactive_review_back_on_a_stale_local_task_branch` (A→B→A interactive reviews), `test_review_elsewhere_starts_at_worker_commit_after_dispatcher_continuing_at` and `test_review_never_merges_back_a_commit_amended_away` in `tests/test_dispatch_remote.py`. The refresh of the remote Task branch keeps its own once-a-minute mark, so it never stops the next run from fetching a Handoff commit pushed in the same minute (`test_a_review_soon_after_another_fetches_a_commit_pushed_between`; `test_dispatch_pull_requests` first showed it).

- **Seen on real devices, 2026-11-29 to 2026-12-01** (T-r86rp, T-g4kmb): dev holds 83 `Merge base dev` commits, the message the Dispatcher writes when it takes a Task branch's base in before a run (`worktrees.prepare`).
- **Seen by Alex, 2026-12-01:** a Task that waited on its Blocker started once the Blocker's work reached the base.

