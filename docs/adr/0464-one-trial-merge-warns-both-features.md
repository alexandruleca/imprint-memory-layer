---
title: ADR 0464 — One trial merge warns both Features
description: The Board shares a trial result for each pair of published Feature branches so both sides see the same conflict and unchanged branches need no new merge.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Advisory checks of open Feature branches in one project on one upstream
- Related: [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md), [ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md), [Land](../dispatcher/landing.md#tasks-on-a-feature-branch)

## Context

A Task can pass review and merge into its own Feature while conflicting with another Feature that has yet to land.
T-damc6 calls for both groups of workers to see the conflicting files and Tasks while they can still coordinate.
The two Features can be worked on different devices, and a Feature whose children are all Done can still await landing.

## Decision

After Land publishes a Task or Work merges the base into a Feature branch, compare that branch with each other open Feature branch on the same project upstream.
Use the advertised commit IDs and Git’s `merge-tree --write-tree` through the Dispatcher's isolated Git commands.
Only the list of conflicting paths is useful to the trial.
The resulting tree is never committed, checked out or pushed.
Land still makes its own merge in the private repository.

Store one system `edited` event per observed pair on the Feature with the lower stable Board identifier.
Its `feature_trial` value names the project, peer, branches, both tips, files and contributing Task identifiers.
Each pair keeps its latest observation in Board event order, including a clean result.
A repeated check skips the same two tips.
A failed check leaves the prior result intact and the new pair eligible for another try.
The Board projects both warnings from that single observation while the recorded branches remain open.
Neither the warning nor the check determines eligibility for Work, Review or Land.

## Rejected alternatives

- Two independent comments would need two more edits to clear them and could leave only one Feature showing a warning.
- A cache in the Dispatcher process would lose the result on restart and leave a worker on another device without the warning.
- Trying the merge in a checkout risks changing the index or interrupting somebody’s work.

## Consequences

The Board can show the warning and include it in a worker’s prompt without running Git on a page read.
Older releases ignore the new edit field and preserve the events for projection on upgrade.
History grows with the number of changed pairs.
The warning describes the latest trial, so a change made outside Istaryo can take until the next trial to appear.
The file list comes from Git and Task attribution uses Land’s recorded commits on the first-parent history.
A change without such a record can have no Task to name.

## Invalidation conditions

If trials on ten open Features regularly take ten seconds or more, revisit batching and when the checks run.
If paired devices repeatedly replace a newer result with an older one, tie the projection to independently recorded branch heads.

## Validation

On Linux under WSL, `tests/test_dispatch_feature_trials.py` exercised a real landing, both prompts, an unchanged index and working tree, unchanged local and remote refs, paired Boards, clean retries, cancellation and landing.
A disposable copy of this repository at `c05f539e` with ten Feature branches adding different contents to the same file took 3.11 seconds for all 45 pairs.
The repeated pass took 0.46 seconds and ran zero merges.
The remote was local.
Native Windows checks also covered the two worker prompts, a warning cleared during branch preparation, unchanged refs and working trees, and paired Boards.
The timing check did not cover a hosted remote, Windows or macOS.
No macOS execution was verified.
