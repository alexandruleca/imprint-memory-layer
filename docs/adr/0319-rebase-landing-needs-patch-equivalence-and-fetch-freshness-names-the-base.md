---
title: ADR 0319 — Rebase landing needs patch equivalence, and fetch freshness names the base
description: A Task counts as rebased into the tip only when every own commit is patch-equivalent there (`git cherry`), not when subjects alone match; a copy of the base is fresh only from that remote ref's log or a FETCH_HEAD that names that branch.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) — the rebased path requires patch-id equivalence instead of matching commit subjects; freshness of `<remote>/<base>` ignores a `FETCH_HEAD` rewritten by a fetch of another branch
- Related: [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (the landed check), [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) (what a device shows)

## Context

A retrospective review of T-28cja on 2026-12-02 reproduced two false answers against temporary repositories, after the implementation of ADR 0306 had already landed on `dev`:

- **Same subject, divergent patches.** Two commits that share a long subject and change different files make `rebased_into` return the tip commit, even though `git cherry` marks the Task patch absent (`+`). Landing and Blocker checks then treat missing work as already in.
- **Fetch of another branch.** Fetching `origin/other` rewrites `FETCH_HEAD` while `logs/refs/remotes/origin/dev` stays old. `_fetched_at` took the newer of those two, so a stale `origin/dev` looked fresh: a definitive not-landed answer could sync, and the background refresh could skip fetching `dev`.

ADR 0306 chose subject matching over `git cherry` so conflict-resolved rebases whose patches changed (T-dpff5, T-xhhza, T-cs37k) still counted when later edits broke the content check. That rule cannot tell a real rebase from an unrelated commit that reused the subject. Squash and content paths already cover landings cherry cannot see.

## Decision

**Rebased means patch-equivalent, and still held.** `guards.landing`'s `rebased` path holds only when every commit of `tip..work` (merges aside) is marked `-` by `git cherry tip work`, and bringing those own changes into the tip with `-Xours` leaves the tip's tree as it is (so a later revert is not landed). The commit cited is the newest tip commit `git rev-list --left-only --cherry-mark tip...work` marks `=`. Matching subjects alone is not evidence. Squash, naming-commit evidence and the own-changes content check (without `-Xours`) are unchanged.

**Freshness names the base.** A device's copy of `<remote>/<base>` is as fresh as the newer of:

- the mtime of `logs/refs/remotes/<remote>/<base>` (clone, moving fetch, or push), and
- the mtime of `FETCH_HEAD` when that file records a fetch of branch `<base>` (including a no-op fetch of it).

A `FETCH_HEAD` that only names another branch does not freshen this base.

## Rejected alternatives

- **Keep subject matching and also require overlapping paths or blobs.** Same-file divergent edits with a shared subject would still pass, and path overlap is a second heuristic beside subjects.
- **Require `holds_changes` at the subject-matched tip commit.** With `-Xours` it still accepts conflicting same-file content; without it, clean cherry-picks that later moved lines still pass, but conflict-resolved rebases fail the same way cherry does, so the extra merge-tree calls buy nothing over patch-id.
- **Drop `FETCH_HEAD` and trust only the remote-tracking reflog.** A no-op `git fetch <remote> <base>` updates `FETCH_HEAD` and leaves the reflog untouched, so the hourly background refresh would keep fetching a base that is already current.
- **Record fetch times in Imprint settings.** A second clock next to git's own files would drift from fetches the person or another tool ran.

## Consequences

- Conflict-resolved rebases whose patches no longer match (`git cherry` `+`) and that have no naming commit and fail the content check at the tip are not landed by the rebased path. They need a naming commit, a content match, or a later change that restores patch equivalence.
- Clean rebases and cherry-picks, including ones whose lines later moved on the tip, still land: later edits do not change the cherry-picked commit's patch-id against the Task commit.
- Fetching an unrelated remote branch no longer makes a stale base look fresh, so wrong not-landed answers from never-fetched clones stay unknown until that base is fetched.

## Invalidation conditions

- If conflict-resolved rebases without a naming commit become common again and wrongly wait to land, reopen a rebased rule that needs stronger evidence than subjects (for example a recorded landing note or a PR merge oid).
- If a git version stops writing `branch '<name>' of` into `FETCH_HEAD`, parse whatever form names the fetched branch, or stop counting `FETCH_HEAD` for no-op freshness.

## Validation

T-28cja, 2026-12-02, on Linux (WSL Ubuntu-26.04):

- `tests/test_dispatch_landed.py`: divergent commits that share a subject are not rebased; a clean cherry-pick whose lines later changed on the tip still lands by patch-id.
- `tests/test_landing.py`: fetching `origin/other` leaves a day-old `origin/dev` unknown for what waits.
- Existing OwnChangesCase and LandingByOwnWork cases still pass.
