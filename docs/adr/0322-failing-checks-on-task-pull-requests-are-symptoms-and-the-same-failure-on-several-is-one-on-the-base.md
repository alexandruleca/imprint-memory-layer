---
title: ADR 0322 — Failing checks on Task pull requests are symptoms, and the same failure on several is one on the base
description: An open Task pull request whose checks failed on its head is a pr_ci_failed symptom; the same check failing the same way on two or more pull requests of one base within a day is one base_flake symptom whose mending files one Task, after whose landing Imprint reruns the waiting runs once.
---

- Status: Amended
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — two symptom kinds read from Task pull requests
  - [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — a `base_flake` mending files one Task, and its landing reruns the runs that waited
- Amended by: [ADR 0323](0323-a-pull-request-that-passed-and-fails-once-its-base-moved-is-a-symptom.md) — a pull request's failure after its base moved is `base_moved_broke`
- Related: [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) (the pull request Land keeps), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) (`rerun_ci`), [ADR 0321](0321-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md) (the GitHub gate and the batched list), [the Dispatcher's sessions](../dispatcher/sessions.md#symptoms)

## Context

Mend's `ci_failed` symptom read only each project's base branch ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md), `symptoms._ci_failed`).
A failing check on a Task's pull request, the Task branch's own or one Land keeps ([ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md)), only made `prs.approved()` false, and the pull request waited with no diagnosis.
On the night of 2026-12-01 a Firefox sign-in flake failed gdpr pull requests #92, #94 (three times) and #99; only the failures across pull requests showed it was main's own, and an interactive session found it by hand and filed T-xf5j2 (Feature T-zg454).
Land and the Shepherd already read each pull request with `statusCheckRollup`, and since [ADR 0321](0321-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md) one list per repository and TTL answers every open Task branch.

## Decision

Two symptom kinds join ADR 0299's, computed with the base's CI check (asked by the status, started in the background by the strip, read as last found by Needs you), and shown whether or not Mend is on:

- **`pr_ci_failed`**, one per open pull request whose head is a Task's branch (`task/<id>-…`) or Land's (`land/T-<id>-…`) of a Task on the Board, when a check of its current head failed (failure, error, timed out or startup failure; a cancelled run was superseded, not failed). Its facts name the pull request, its head, the failed checks and runs, and the failing tests, or else the failed steps, as `gh run view <run> --log-failed` names them (unittest, pytest, Playwright, Go, Jest and Vitest lines). The symptom is on the pull request's Task, so its mending is comment-only there.
- **`base_flake`**, when the same check fails on the same test, or the same step when the log names no test, on two or more pull requests into one base whose failures lie within `dispatch.mend.base_flake_hours` (24) of each other. The window is measured between the failures, never from now, so a base failure stays one while its fix takes days. Failures two or more of the same pull requests share are one symptom on the base, listing them with their Tasks and runs; their `pr_ci_failed` symptoms wait under it and are not mended. Its identity is the base and its earliest shared failure, so it keeps one mending as more pull requests, and more failures they share, join.

Building them costs no GitHub call beyond ADR 0321's batched list and one log read per failed run; each run's failing tests and steps are kept in the Dispatcher store, by job, and never read again. Each failed check gets the tests and steps of its own job (a check run is its job, by name), else the run's. A run still in progress is read once it ends, and a read that fails for a passing reason (a timeout, the network, a rate limit) is tried again on later checks, up to three times; a log GitHub says is gone counts as unreadable at once.
With `dispatch.mend.ci_failed` off, the same check asks for the pull requests' failures only, never the base's CI.
Both kinds get one mending per identity (`pr_ci_failed` per head), whatever their facts gain later.

A `base_flake` mending diagnoses once and files exactly one Task in Backlog with the line `Mend symptom: <symptom id>` in its description; Imprint records the first Task the run created with that line, and a retried mending is told that Task and not to file another.
Once that Task has landed (the Board's landing answer), the Dispatcher's next pass with Mend on, on the device that ran the mending, reruns each waiting pull request's failed run once through `rerun_ci`'s checks (finished failed or cancelled, no live interactive holder of the pull request's Task, never re-run by Mend before on this device), skipping a pull request whose head moved or that closed since. The waiting pull requests are those the mending saw and any that failed the same way since. What one pull request's rerun or comment meets (its Task deleted, a busy store) is noted for it and the rest go on; the step is done once.
GitHub reruns a workflow on its original commit, so a rerun can pass a flake but cannot take in a fix that landed later: for each pull request whose tested head does not hold the fix (as this device's git can tell), Imprint comments numbered steps on its Task for the next worker to take the base in, and names it in the Mend log entry.
Mend still merges, pushes and changes nothing on GitHub but the rerun.

`dispatch.mend.pr_ci_failed` (on) and `dispatch.mend.base_flake_hours` (24; 0 keeps every failure apart) are the person's settings.

## Rejected alternatives

- **A `gh pr checks` call per pull request.** The batched list already carries `statusCheckRollup` for every open Task pull request; another call each would undo ADR 0321's batching.
- **Grouping by check name alone.** Two pull requests can fail one job for unrelated reasons; the same failing test, or the same step when no test is named, is what showed main's own flake on 2026-12-01.
- **Keying the base failure by its pull requests.** The set grows as more pull requests fail, which would start a new mending, and file another Task, for each.
- **Only naming the pull requests after the fix, never rerunning.** The motivating failure was a flake, which a rerun can pass; the rerun costs one run per pull request, once, and the naming still tells the next worker when the rerun cannot hold the fix.
- **Letting the base_flake mending ask for the reruns itself.** The fix lands after the mending ended; Imprint watches the filed Task's landing and reruns with the same checks.

## Consequences

Failing pull-request checks show on the strip, in status and in Needs you with their tests, and the same failure across pull requests is seen once, on its base.
Each failed run costs one log read on the device that first sees it; a log `gh` cannot read is kept as unread and the symptom names checks and runs without tests.
A Task filed without the marker line is not recorded, and its landing reruns nothing; the reruns then wait for the person or a `pr_ci_failed` mending.
`base_flake` is a device symptom with no Board reservation: two paired devices with Mend on and the project's folder may each mend it and each file a Task. `ci_failed` has the same per-device design; this one is worth a Board reservation if it happens.
A pull request that fails only after its base moved, with the same failure absent from the base and other pull requests, stays a `pr_ci_failed` here; telling those apart is T-gtjty's.

## Invalidation conditions

If GitHub reruns pull-request workflows on the current base, drop the naming step and rerun alone.
If test runners in use print failures in forms the parser misses, so `base_flake` groups only by step, extend the parser rather than loosen the identity.
If a day is too short to gather a base's flake across slow review cycles, change the default of `dispatch.mend.base_flake_hours`, not the rule.

## Validation

`tests/test_dispatch_pr_ci.py` (Linux, Python 3.12), with `gh` stubbed behind the real gate:

- The log parser names unittest, pytest, Go, Playwright (numbered and ✘ lines) failures and the failed steps; heads map to Tasks for Task and Land branches; cancelled and passing checks are no failure.
- A failed check on a Task pull request's head is a symptom naming the pull request, head, checks, run and failing test; a branch of no Task is not; Needs you reads it without asking; one mending identity per head as facts grow.
- Two pull requests failing the same check on the same test are one `base_flake` listing both while a third pull request's other failure stays `pr_ci_failed`; failures over a day apart stay apart; the identity holds as a third pull request joins; its mending is told to file one Task with the marker.
- Building the symptoms costs one list call and one log read per failed run; later checks re-list once per TTL and never read a log again.
- Of two Tasks a mending filed, the first is recorded; nothing reruns before it lands; after it lands each waiting run is rerun once, a later pass reruns nothing, a run Mend already reran is not rerun, a pull request whose head moved is skipped, a pull request whose head cannot hold the fix is named on its Task, and the Mend log records it.
- After an independent review: failures over a day old but ten minutes apart stay one base failure; a newcomer sharing only some failures joins the same identity; a matrix job's tests are not given to its sibling job; a log read that failed with HTTP 502 is read again; a retried mending is told the Task already filed; with the base CI symptom off no base run is asked; a rerun that raises for one pull request leaves it alone, finishes the rest and comments once; a pull request that failed the same way after the mending is rerun and named too.

The existing symptom, Mend, repair, loop and built-in skill suites pass.
Not run: a real mending of a `base_flake` against GitHub.
