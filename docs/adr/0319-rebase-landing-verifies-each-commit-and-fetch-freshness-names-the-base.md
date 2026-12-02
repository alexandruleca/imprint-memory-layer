---
title: ADR 0319 — Rebase landing verifies each commit, and fetch freshness names the base
description: A rebased Task needs a verified match for each own commit. A copy of the base gets its freshness from that remote ref's log or a FETCH_HEAD that names the branch.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) — the rebased path verifies each own commit, and freshness of `<remote>/<base>` ignores a `FETCH_HEAD` rewritten by a fetch of another branch
- Related: [ADR 0286](0286-squash-merged-cherry-picked-and-pr-merged-work-counts-as-landed.md) (the landed check), [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) (what a device shows)

## Context

A retrospective review of T-28cja on 2026-12-02 reproduced two false answers against temporary repositories, after the implementation of ADR 0306 had already landed on `dev`:

- **Same subject, divergent patches.** Two commits that share a long subject and change different files make `rebased_into` return the tip commit, even though `git cherry` marks the Task patch absent (`+`). Landing and Blocker checks then treat missing work as already in.
- **Fetch of another branch.** Fetching `origin/other` rewrites `FETCH_HEAD` while `logs/refs/remotes/origin/dev` stays old. `_fetched_at` took the newer of those two, so a stale `origin/dev` looked fresh: a definitive not-landed answer could sync, and the background refresh could skip fetching `dev`.

ADR 0306 chose subject matching over `git cherry` so conflict-resolved rebases whose patches changed (T-dpff5, T-xhhza, T-cs37k) still counted when later edits broke the content check. That rule cannot tell a real rebase from an unrelated commit that reused the subject. Strict patch equivalence misses verified conflict-resolved rebases once later edits obscure their changes at the tip.
Mainline branch names in the naming evidence also let recent base merges displace commits that actually identify the Task.

## Decision

**Verify each rebased commit.**
Use `git cherry` from the Task's made-from commit, or its merge base when that commit is unavailable.
A patch-equivalent commit counts directly.
For a changed patch, look for a base commit with the same subject since the Task was created.
Merging that one original commit's changes into the candidate must leave its tree unchanged without `-Xours`.
Check for newer revert messages that identify the candidate or the Task.
Exclude mainline branch names from the search for commits naming the Task.

**Freshness names the base.** A device's copy of `<remote>/<base>` is as fresh as the newer of:

- the mtime of `logs/refs/remotes/<remote>/<base>` (clone, moving fetch, or push), and
- the mtime of `FETCH_HEAD` when that file records a fetch of branch `<base>` (including a no-op fetch of it).

A `FETCH_HEAD` that only names another branch does not freshen this base.

## Rejected alternatives

- **Keep subject matching and also require overlapping paths or blobs.** Same-file divergent edits with a shared subject would still pass, and path overlap is a second heuristic beside subjects.
- **Require strict patch equivalence.** Conflict resolution can change a patch while retaining its changes.
- **Check the content only at the current tip.** Later edits can obscure changes that were present at landing.
  Using `-Xours` there can also hide divergent changes behind a conflict.
- **Drop `FETCH_HEAD` and trust only the remote-tracking reflog.** A no-op `git fetch <remote> <base>` updates `FETCH_HEAD` and leaves the reflog untouched, so the hourly background refresh would keep fetching a base that is already current.
- **Record fetch times in Imprint settings.** A second clock next to git's own files would drift from fetches the person or another tool ran.

## Consequences

- Clean and conflict-resolved rebases can both count after later edits at the tip.
- Changed patches without a matching subject or a clean content match still need other landing evidence.
- A revert with no identifying message can evade the history check.
- Fetching an unrelated remote branch no longer makes a stale base look fresh, so wrong not-landed answers from never-fetched clones stay unknown until that base is fetched.

## Invalidation conditions

- If changes made during a rebase often obscure the original patch at the candidate commit, use explicit evidence such as a recorded landing commit or a PR merge OID.
- If a git version stops writing `branch '<name>' of` into `FETCH_HEAD`, parse whatever form names the fetched branch, or stop counting `FETCH_HEAD` for no-op freshness.

## Validation

T-28cja, 2026-12-02, on Linux (WSL Ubuntu-26.04):

- `tests/test_dispatch_landed.py` covers clean cherry-picks, conflict-resolved rebases followed by later edits, divergent commits with the same subject, reverts, and mainline commits crowding out Task evidence.
- `tests/test_landing.py`: fetching `origin/other` leaves a day-old `origin/dev` unknown for what waits.
- Existing OwnChangesCase and LandingByOwnWork cases still pass.
- Northrend's live Board through Windows Python with this worktree and `origin/dev` at `58352594`: all 26 Tasks listed as already landed or with nothing to land read as landed, including T-dpff5, T-xhhza, T-cs37k and T-31n67.
- All 11 GDPR Tasks listed as waiting still read as waiting.
  T-2jctz now reads as landed because `1c86a9cb` is in the base.
