---
title: ADR 0357 — A failed fetch starts work from the tip Imprint last fetched
description: When fetching a Task's base fails, the Dispatcher starts from the base's tip as its own last fetch brought it, recorded outside the repository, never from the repository's remote-tracking ref; with no fetch of its own to fall back on, it starts nothing.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) — the cached base a failed fetch falls back to is Imprint's own record
- Related: [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) (where new Task branches start), [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) (refs a run must leave alone), [ADR 0355](0355-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) (history as the remote has it)

## Context

Before each run the Dispatcher fetches the Task's base and starts from, or takes in, the remote's tip ([ADR 0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)).
When the fetch failed, it read the repository's remote-tracking ref instead.
That ref lives in the git folder a Dispatched session's sandbox may write, and [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) does not watch remote-tracking refs, which every fetch moves.
A Task's branch started on a moved ref would carry commits nobody reviewed under the reviewed ones, and its review would compare against that ref.
The post-landing review of 2026-12-05 (T-gadrp, T-8ckp8) confirmed it.

## Decision

- **Imprint records what its own fetch brought.**
  After each successful fetch of a base, the base's tip goes into the Dispatcher's store on this device (`fetched_tips` in `data/dispatch.sqlite3`), keyed by the repository's git folder, which its checkout and worktrees share, the remote and the branch.
  The tip is the one the fetch itself reports writing (`git fetch --porcelain`, git 2.41 and later), not the ref read afterwards; an older git, which has no such report, gives the ref.
- **A failed fetch falls back to that record.**
  The commit is the one recorded, when the repository holds it, and the run says the base could not be fetched as before.
- **Without a record, nothing starts from a guess.**
  The base cannot be read, as when git cannot run; a base the main checkout has checked out still starts from the checkout's own commit ([`worktrees.py`](../../imprint/dispatch/worktrees.py)'s `_fresh_base`).
  A Dispatched start fetches a base the main checkout does not hold before it claims the Task, so such a base claims nothing: the Dispatcher passes the Task over, and the remote's trouble counts toward no failure limit ([ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md)).
  After such a failed fetch the base is not fetched again for five minutes (`NEVER_FETCHED_RETRY`); every Task waiting on it is passed over with the same reason meanwhile, without a fetch each.
  A fetch that begins to fail between the claim and the worktree stops the run as stopped, not failed, and releases the claim.

## Rejected alternatives

- **Fail every run whose fetch fails.**
  A device that is offline for a while could continue nothing, even from the remote's tip it fetched moments before.
- **Ask the remote for its tip with `ls-remote` when the fetch fails.**
  A fetch fails mostly when the remote cannot be reached, and then so does `ls-remote`.
- **Watch remote-tracking refs in ADR 0348's record.**
  Every fetch, Imprint's and the person's, moves them, so each run would report changes.

## Consequences

- A base moved in the repository while a fetch fails is never a Task's start; the recorded tip may be older than the remote's, and the base is taken in again at the next run that fetches.
- The first failed fetch after an upgrade, before any fetch of this release, starts nothing for a base that is not checked out; the next pass tries again.
- The store gains the `fetched_tips` table (`CREATE TABLE IF NOT EXISTS`); an earlier release ignores it.

## Invalidation conditions

- If Imprint fetches into refs only it can write, or into a repository of its own, then the record can give way to those refs.
- If a session's sandbox can write `data/dispatch.sqlite3`, then the record is no safer than the ref.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_dispatch_git_history.py`'s `FailedFetchTests`: with the remote-tracking base moved and the fetch failing, `base_tip` returns the tip Imprint fetched and a new Task's worktree starts there; with no fetch of its own it raises; a fetch records the tip under the repository's git folder.
  The first two fail on dev 1339e0a0.
- The same class: `test_the_tip_is_the_one_the_fetch_wrote_not_the_ref_read_after_it` (the reported tip, also when nothing changed, wins over a ref moved after the fetch), `test_a_git_without_the_fetch_report_reads_the_ref`, `test_a_base_never_fetched_here_that_cannot_be_fetched_claims_nothing`, `test_passes_while_the_base_cannot_be_fetched_claim_nothing_and_fetch_it_once` (three passes over three Ready Tasks claim nothing and fetch once; once the wait is over the base is fetched again and the work starts), and `test_a_base_that_stops_answering_after_the_claim_is_passed_over_not_failed` (the run is stopped, its claim released, and no failure counted).

Not verified: native Windows and macOS runtimes.
