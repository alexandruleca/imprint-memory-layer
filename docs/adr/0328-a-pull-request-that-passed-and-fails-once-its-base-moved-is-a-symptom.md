---
title: ADR 0328 — A pull request that passed and fails once its base moved is a symptom
description: A Task pull request green on an earlier head and red on a head that only took in newer base work, by a clean merge or a rebase, is a base_moved_broke symptom naming both runs and the Tasks behind the commits taken in, unless the base or other pull requests fail the same way.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0327](0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md) — a pull request's failure after its base moved is told apart from `pr_ci_failed`
- Related: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md), [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) (`comment_instructions`), [ADR 0326](0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md), [the Dispatcher's sessions](../dispatcher/sessions.md#symptoms)

## Context

gdpr #99 (T-241rx) and #89 (T-rvc0q) each kept the loader under its 5 KB compressed budget on their own base, and together went over it.
git merged them cleanly, so Land would merge the first and leave the second's pull request red with no explanation; on the night of 2026-12-01 an interactive session had to measure both, make room and test again (Feature T-zg454).
[ADR 0327](0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md) shows that pull request as `pr_ci_failed`, which tells its mending what failed but not that the Task's own change passed until other work landed.
A budget, a renamed API and a test that counts things all fail this way: a conflict in meaning between two changes that git cannot see as a conflict in text.

## Decision

`base_moved_broke` is a symptom on an open Task pull request when:

- its checks passed on an earlier head (every check ended successful, neutral or skipped), as Imprint recorded when its check saw that head;
- they fail on the current head;
- the current head differs from the green one only by the base work it took in: either a merge commit whose first parent is the green head and whose tree is exactly git's clean merge of its second parent into it, or the green head's change replayed onto a newer base (the merge base with the base's tip moved forward, and the green head's change applied there gives exactly the new tree);
- the base's own latest CI run has not failed, and no other pull request fails the same way (then it is `base_flake`, ADR 0327).

It takes the pull request's place as `pr_ci_failed`, on its Task.
Its facts name the earlier green run, the new red run, how the head moved, the number of base commits taken in, and the Tasks their messages name, else the pull requests they name, else their subjects.
Each Task pull request head's outcome is kept in the Dispatcher store for 30 days, and each comparison of two heads once; git runs in this device's folder of the project, fetching a head it lacks by its commit as Land's base CI probe does, and costs no GitHub API call.
One mending per red head.

The mending is told the work the pull request met and to look for a conflict in meaning, not text, between this Task's change and that work; it files a Task, or comments numbered instructions for the Task's next worker (`comment_instructions`), and names the other Task in its diagnosis comment.
When the session's diagnosis does not name that work, Imprint comments it on the Task itself, so the Task always names what its pull request met.

## Rejected alternatives

- **Comparing the two heads' trees by diff text (patch-id).** Base work that changed lines next to the Task's own makes the diffs differ though the change is the same; git's own merge of the change onto the newer base, compared with the red head's tree, is exact either way.
- **Treating any red head after a green one as moved.** A Task's own new commit failing its tests is the ordinary `pr_ci_failed`; only a head that took in nothing but base work points at the work that landed.
- **Reporting it while the base or other pull requests fail too.** The failure is then the base's, which `ci_failed` or `base_flake` already show; blaming the move would send the mending after the wrong work.

## Consequences

The mending of a pull request that broke when its base moved starts from the work it met instead of from its own diff.
A device without a folder for the project, or whose git cannot fetch the heads, shows `pr_ci_failed` instead.
A head Imprint never saw green (the pull request was opened after it failed, or this device's check missed the green head in the 5-minute window) is not compared.
A merge that also changed something of its own, a conflict resolved by hand included, stays `pr_ci_failed`.

## Invalidation conditions

If GitHub's check data starts carrying the base a run tested, compare those bases instead of keeping head outcomes on the device.
If moved heads are commonly missed because their green head was seen only on another device, sync head outcomes between paired devices.
If commit messages stop naming Tasks or pull requests, name the Tasks from Land's recorded landing commits instead.

## Validation

`tests/test_dispatch_base_moved.py` (Linux, Python 3.12), in real git with a bare remote and the budget check computed from each head's tree:

- The #99/#89 shape: two Task branches each keep a 5,000-byte bundle budget alone (3,500 bytes each); Land merges the first; the second merges dev in and fails (6,000 bytes). It shows `base_moved_broke` naming the green run 601 at the first head, the red run 602 at the merge, the merge of dev's newer work, the first Task and the failing test, and no `pr_ci_failed`.
- A rebase onto the newer dev is one too; a merge that added a file of its own is not, and stays `pr_ci_failed`; a failure the base's own CI shows stays `pr_ci_failed`; the same failure on another pull request is `base_flake`; git is asked once per pair of heads.
- The mending's prompt names the other Task and asks for a conflict in meaning; when the session's diagnosis leaves that Task out, Imprint's comment on the Task names it, and not when the diagnosis does; one mending per red head.

The ADR 0327 suite passes with repositories carrying their folder.
Not run: a real pull request on GitHub, or a head fetched by its commit from GitHub.
