---
title: ADR 0321 — Land integrates ADRs before publication
description: Land integrates ADR numbering, index changes and independent amendment links before publishing a merge or pull request.
---

- Status: Accepted
- Date: 2026-12-02
- Amends:
  - [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) — use an integrated PR head when ADR numbering or index reconciliation changes the landing tree
  - [ADR 0292](0292-land-prepares-stacked-and-conflicting-work-in-a-dispatched-session.md) — number ADRs in selected stacked picks before the landing session checks them
  - [ADR 0305](0305-the-merge-path-numbers-a-branchs-adrs-and-merges-their-index.md) — apply ADR integration to PR heads and stacked commits, and combine independent amendment links

## Context

Direct merges already use the ADR helper to number incoming records and reconcile the index.
GitHub merges a pull request from its published head, and the stacked landing sequencer previously applied selected commits directly to the base.
Neither path applied the helper, so both could encounter an ADR number already taken on the base or conflicting additions to the index.
Independent amendments also conflicted when both branches added a reciprocal link to the same published ADR.

## Decision

When ADR integration changes the result of a clean reviewed Task's PR, Land opens it from an integration branch based on the fetched target.
That branch includes the reviewed work, any numbering commit, and the reconciled tree.
Land records the adjustment in the pull request and advances an existing generated head by fast-forward.
An ordinary clean pull request still uses its Task branch.
If a Task branch already has an open pull request that now needs a generated head, Land asks the person to close it before opening the replacement.

For a stack, Land computes numbers from the ADRs added by the selected commits and replays those commits against their original parents on the fetched target.
Each replayed commit retains the source author and the original `-x` provenance line.
When a patch needs human resolution, Git's sequencer continues with the remaining patches already numbered.
The landing session checks the completed history and ADR index before Land can publish it.

Land combines concurrent additive `Amended by` header links when both sides preserve the existing links and every other part of the record.
Competing edits and other conflicts continue through the existing landing-session path.

## Rejected alternatives

Relying on GitHub to merge a Task branch directly leaves numbering and index reconciliation outside Imprint's control.
Publishing the entire stacked branch would include another Task's unlanded work.

## Consequences

The reviewed branch and published ADR numbers are preserved.
The prepared result is based on the target Land fetched for that integration.
For a GitHub merge after the target moves, the current-base checks must pass before the person merges.

## Invalidation conditions

If GitHub's merge path can run the same ADR integration against the exact target at merge time, reconsider preparing a separate PR head.

## Validation

Linux tests with disposable Git repositories cover a numbered PR head and its GitHub-style merge, stacked isolation and provenance, conflicts handed to the sequencer, and simultaneous amendments of a published record.
The GitHub API is stubbed.
Native macOS and Windows runtime landings were untested.
