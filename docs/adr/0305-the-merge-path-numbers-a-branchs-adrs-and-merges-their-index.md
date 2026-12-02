---
title: ADR 0305 — The merge path numbers a branch's ADRs and merges their index
description: Whoever merges a branch, Land or a person with scripts/land-adrs.py, numbers its new records after the base's and merges docs/adr/README.md record by record, so parallel Tasks never wait or go back for an ADR number.
---

- Status: Amended
- Date: 2026-12-01
- Amends: [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) — a conflict in the ADR index alone no longer starts a landing session
- Amended by: [ADR 0321](0321-land-integrates-adrs-before-publication.md) — apply ADR integration to PR heads and stacked commits, and combine independent amendment links
- Related: [ADR 0001](0001-record-significant-decisions.md), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md), [How to write and maintain ADRs](README.md#how-to-write-and-maintain-adrs)

## Context

`tests/test_adr_records.py` requires records numbered 1..N, and every Task that records a decision took "the next free number on the base" (the built-in skills' *Sequence numbers last*). Tasks worked in parallel therefore took the same numbers. On 2026-11-30 alone 0242, 0275 and 0277 were each taken twice, and five more open branches collided on 0277, 0279 and 0280. Sessions reserved numbers by hand in comments and memory and linked landing-order Blockers. Linking T-bwr6n as T-fyqar's Blocker called off T-fyqar's run. Reviews sent Tasks back to Ready for a collision alone: two of T-ym98t's four review rounds went to renumbering (0282 at 01:14, 0283 at 01:36), and it reached the review-round limit.

Distinct numbers were not enough either. Every new record also appends a row to the Decision log and usually an entry to *Current decisions* in `docs/adr/README.md`, so two ADR Tasks conflict on the index even when their numbers differ. T-55jzk's deploy conflicted there at 22:44 after T-327k9 touched the index. The index's own rule already let "whichever merges second" renumber an unmerged record, but nothing did it for them.

The person chose this option on T-k3rex on 2026-12-01: the merge path owns ADR landing.

## Decision

Sessions keep writing `docs/adr/NNNN-slug.md` with the next number free on their base, and never reserve one. Whoever merges a branch into the base lands its records with one helper, [`imprint/adr_landing.py`](../../imprint/adr_landing.py):

- **Numbering.** The branch's new records, those it added since its merge base that the base does not have, are numbered from the one after the base's highest, in their own order. A commit on top of the branch renames them and rewrites their titles, the links to them and their `ADR NNNN` mentions, including lists and ranges, in the files the branch changed. A number new on the branch can only be mentioned by the branch's own lines. Records the base already has never change.
- **The index.** The merge is built with `git merge-tree`. When `docs/adr/README.md` is its only conflict, the index merges by record: Git's line merge, then each conflicting hunk whose lines are all `- [ADR NNNN]` entries merged entry by entry. The Decision log is rebuilt from the records. A row still matching its record is kept as written, and a missing or stale row is generated. The result must list exactly the records in force under *Current decisions* and the proposed ones under *Open proposals*, each once.
- **Land.** Deploy's conflict check and its merge use the helper whenever the base keeps an ADR index and the branch changed its folder. Numbers and index conflicts no longer start a landing session ([ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md)) or send a Task back. A landing session for any other conflict merges the commit with the records already numbered.
- **By hand.** A person runs `python scripts/land-adrs.py <branch>` on the base instead of `git merge`. It runs the same helper, fast-forwards to the merge when only the index conflicted, and otherwise leaves the other conflicts in the working tree. After resolving them, `python scripts/land-adrs.py --index` rebuilds the Decision log and checks the index.
- **Reviews.** A number the base took after the branch was made is not a finding, and neither is an index row the merge rebuilds. Reviews still report two records of the branch itself sharing a number, and an index entry that does not say what its record says.

## Rejected alternatives

- **Drafts numbered at merge.** Branches would add `docs/adr/draft-<slug>.md` and the merge would number them. That removes the collision at write time, but every session, skill and link would change. The base would also need a CI check that no draft lands. Keeping the numbered layout needed no change to how records are written. The refinement on T-k3rex set out both options, and the person chose this one.
- **Relaxing contiguity to unique and ascending numbers.** Duplicates would still be caught, but abandoned reservations would leave gaps. It does nothing for conflicts in the index, which bounced T-55jzk with distinct numbers.
- **Reserving numbers on the Board, or landing-order Blockers.** Sessions already reserved numbers by hand in comments and memory. A fixed reservation past an unmerged number fails the contiguity test on every branch until the earlier ones land. A Blocker linked for a number called off T-fyqar's run.
- **Renumbering only when two files share a number.** It leaves the index conflicts described in the context.
- **A Git merge driver, or a hook in the repository, for the index.** A custom merge driver needs configuration outside the repository on every device, and `merge=union` would silently keep both sides of an entry both branches changed. Deploy runs outside any sandbox, so a script from the branch being landed must not run there. The helper is Imprint's own code.

## Consequences

- Parallel Tasks that each add records land in either order without hand-assigned numbers, Blockers, review rounds or landing sessions. The second one's records move to the next numbers, and the merge commit's second parent is the numbering commit, whose parent is the reviewed commit, so landing checks still find the Task's work in the base.
- A Task's record can land under a different number than its branch and review used. Deploy's note on the Task names each move (`0302 → 0305`). Board comments and memories that quoted the old number are not rewritten.
- The helper applies to any project whose base has `docs/adr/README.md` with this layout. Other projects merge exactly as before.
- Known gaps:
  - Two Tasks changing the same published record's header, for example both amending it, conflict in that record and still go to a landing session.
  - Mentions of a renumbered record outside the branch's changed files are not found.
  - A Task Land opens a pull request for ([ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md)) is merged by GitHub, which does not run the helper. The person merges such a branch locally with the script, or the branch takes in its base first.
  - Stacked work landed by cherry-picks is not numbered.

## Invalidation conditions

- If records stop being numbered in one sequence, for example drafts numbered at merge or dated filenames, retire the numbering half of the helper and the skills' rule that points to it.
- If the index stops being hand-written, for example generated in CI from the records, retire the entry-by-entry merge and keep only the rebuild.
- If Land stops merging with Imprint's own Git code and leaves every merge to a hosting service, move the helper to a step that runs before the pull request is opened, or reopen this decision.
- If collisions between published records' headers become common, extend the merge to header fields or reopen this decision.

## Validation

- `tests/test_adr_landing.py` (10 tests, run on Linux with Git 2.53) covers two branches that took the same number landing in turn: the second is renumbered, its links and mentions rewritten, and the published record and the base's own mention unchanged. It also covers an index conflict between distinct numbers resolved without renumbering, a reserved number's gap closed, another file's conflict left with the records numbered, one entry both sides changed left to a person, a branch without records merged as usual, the one-pass rewrite of filenames, mentions, lists and ranges, and `scripts/land-adrs.py` in both modes. Each landed tree is checked as `tests/test_adr_records.py` checks the repository.
- `tests/test_dispatch_deploy.py` `test_a_record_whose_number_the_base_took_meanwhile_is_renumbered_and_lands`: a Dispatched worker and review take 0002, the base takes 0002 meanwhile, and Land pushes one merge with the Task's record as 0003, a merged index and no landing session. This repository's index at 0304 records rebuilds to itself unchanged.
- Not run: a Windows runtime landing a WSL project, where Git runs through `wsl.exe` with the helper's input on standard input; macOS.
