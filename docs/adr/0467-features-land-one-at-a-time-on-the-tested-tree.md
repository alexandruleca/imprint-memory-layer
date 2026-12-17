---
title: ADR 0467 — Features land one at a time on the tested tree
description: Land publishes a merge of the current base and the reviewed Feature whose files are identical to the ones that passed the checks.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Direct landing of dispatched Features in repositories using Feature branches
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) (Feature branches), [ADR 0465](0465-review-and-ci-must-pass-on-the-same-feature-commit.md) (review and CI), [ADR 0321](0321-land-integrates-adrs-before-publication.md) (numbering), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (default branch), [landing](../dispatcher/landing.md#landing-a-complete-feature)

## Context

Two paired devices may choose different Features from their local copies of the Board.
Both Features could pass against the same base while failing together.
T-av7wv requires the second Feature to include the first before its final checks, even when the devices have yet to exchange Board events.

## Decision

Use the Git remote to serialize direct publication for each repository and base.
Bring the latest base into the Feature and settle ADR numbering there before the combined review and full CI.
The final merge has the checked base as first parent, the checked Feature commit as second parent and exactly the Feature commit's tree.
Recheck the remote tips, the default branch policy, the Board state and permission for direct landing immediately before a normal fast-forward push.
A competing merge changes the base and prevents that push.
The next pass brings in that change and requires checks on the new revision.

Record the same merge on the Feature and its completed Tasks in one Board transaction.
A device missing that event can recover from the published merge by verifying both parents and the tree.
Only delete managed remote branches that still point to the revisions consumed.

## Rejected alternatives

A device-local queue alone leaves both devices free to publish changes checked against an old base.
Resolving conflicts during the final merge would publish files that the combined review and CI never saw.

## Consequences

The Board can lag behind Git without a second landing.
A competing push costs another review and CI run.
Paused Features can incorporate base updates while others land.
A conflict or a failed CI run sends work to an isolated landing session on the Feature.
After two unsuccessful attempts the reason goes to the person in Needs you and other Features remain eligible.
Pull-request-only workspaces skip direct publication.

## Invalidation conditions

If a supported remote accepts two divergent normal pushes from one base, then disable direct landing there until publication can be serialized.
If the published tree differs from the checked tree, then stop automatic landing and require checks on the final contents.

## Validation

On Linux under WSL, tests used two Board workspaces and two clones competing on a disposable Git remote.
Only the first push succeeded, the other device recovered the merge and the next Feature required a fresh review and CI.
Tests also covered pause and resume, default branch opt-in, conflict resolution, a simulated CI failure and two failed repairs.
CI and agent responses were simulated.
The live trial of 2026-12-17 ([ADR 0498](0498-new-features-land-together-by-default.md)) covered GitHub workflows, landings from Windows and Linux, and an interruption on each side of the push.
Landing from macOS remains unverified.
