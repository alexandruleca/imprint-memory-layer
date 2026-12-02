---
title: ADR 0332 — Mend offers the person a prerelease when landed work waits for a release
description: When landed Tasks wait for a release and the base's CI passed on a commit carrying them that no release carries, a release_due symptom's mending asks the person once per commit, in a Question that always waits, and only their yes runs the project's release workflow, once.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — a symptom for landed work that waits for a release
- Related: [ADR 0331](0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md) (stopgaps), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), [ADR 0293](0293-dev-prereleases-are-published-on-demand.md), [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md), [ADR 0326](0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md), [the Dispatcher's sessions](../dispatcher/sessions.md#symptoms)

## Context

On 2026-12-02 two stopgap settings on Northrend (T-0jyg9) waited on a dev prerelease that would carry T-99bj7 and T-28cja.
Building it needed someone to notice three things: dev's CI was green on a commit carrying the Tasks, the Mac runner was back, and no release carried them; then someone ran `gh workflow run release.yml --ref dev` ([ADR 0293](0293-dev-prereleases-are-published-on-demand.md): dev prereleases are built on demand).
No Dispatcher role builds releases, and a release is outward-facing: it publishes builds that every installation on the dev channel takes.
[ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) and [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) keep such choices the person's; Mend may only make them easy and timely (Feature T-zg454).

## Decision

**`release_due`** is a symptom per project and base, shown whether or not Mend is on, when all of these hold:

- landed Tasks wait for a release: each Task an active stopgap on this device names ([ADR 0331](0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md)), or a Done Task tagged `needs-release`, whose landing answer says it landed, minus those whose commit a release already carries;
- the base's latest finished `ci.yml` run on a push is green on a commit that contains every waiting Task's commit;
- no release or prerelease among the repository's ten newest carries that commit.

It is found with the base's CI check (the CLI asks, the strip starts it in the background, Needs you reads what it last found), through [ADR 0326](0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md)'s gate: at most one `gh run list` and one `gh release list` per project and TTL, and no call while no Task waits.
Release tags are read with `git ls-remote --tags` and compared by git in this device's folder of the project.

**The Question.** When Mend starts the symptom's mending, Imprint checks again and, once per commit, files a Backlog Task tagged `release-offer` whose description and Question name the Tasks, the commit and the CI run: "Build a prerelease from `<base>@<sha>`" or "Not now", recommending the build, in the `access` category, which is never assumed after the wait.
The mending is told what was asked and comments what the release would carry; it changes nothing.
The symptom ends for that commit once it is asked.
Only the person answers: the Board refuses an agent's answer, and refuses the person's own command inside a Dispatched session.

**The answer.** On the device that asked, the Dispatcher's next pass reads the person's answer as the Board has it, from whichever device they answered on:

- **Build:** only while the base's tip on the remote is still that commit, Imprint runs the project's release workflow on the base once (`gh workflow run <file> --ref <base>`, not optional for the gate), comments that it started, follows the run, and comments when the release is published, closing the Task. A base that moved is told once, and the Task closes: the next green commit is offered anew.
- **Not now:** nothing runs; the base is offered again only for a newer green commit, after a day.
- **A failed or cancelled run** is told once and never run again without the person.

The release workflow is a synced project setting, `imprint tasks dispatch release-workflow <project> [file]`, default `release.yml`; a paired device takes only a workflow file name.
Installing stays the person's: the published comment says so, and that a stopgap waiting for those Tasks comes due once the release is installed.
`dispatch.mend.release_due` (on) turns the symptom off.

## Rejected alternatives

- **Building the prerelease without asking.** A release publishes to every installation on its channel; ADR 0229 and ADR 0313 keep outward-facing actions the person's, and the motivating night still needed a person to judge whether the Mac runner was back.
- **Dispatching by commit.** `workflow_dispatch` runs on a branch or tag, not a commit; building the base's tip when it has moved past the commit the person approved would publish work they never saw listed. Imprint dispatches only while the tip is that commit and offers the newer one afresh.
- **A `decision` Question.** It would be assumed after `dispatch.decision_wait_hours`, publishing a release nobody answered for.
- **Asking from the symptom alone, without Mend.** Every strip refresh and status call would then file Tasks; asking at the mending's start keeps one place, with Mend's limits, that writes to the Board.

## Consequences

The person learns when waiting work could be released and decides with one answer; the run and its outcome reach them on the Task.
Each project with waiting Tasks costs two `gh` calls per five minutes on the device whose CI check runs; nothing otherwise.
An offer is per device: the device that asked follows the answer. A device without the project's folder never offers.
If the process stops between recording an answer and running the workflow, the offer stays started and is not run again, so a release is never dispatched twice; the person then runs it by hand.

## Invalidation conditions

If GitHub lets `workflow_dispatch` take a commit, dispatch the commit itself and drop the moved-base refusal.
If a project's CI workflow is not `ci.yml`, make the CI workflow a project setting like the release workflow.
If releases are built on a schedule for a project, turn `dispatch.mend.release_due` off there rather than answer "Not now" daily.

## Validation

`tests/test_dispatch_releases.py` (Linux, Python 3.12), in a real repository with a bare remote and `gh` stubbed behind the gate:

- Due when a Task tagged `needs-release` landed on dev and dev's CI passed on a tip carrying it that no release carries; not while CI failed, nor when CI is green only on a commit before the work, nor when a release carries the tip or already carried the work, nor for work not landed or not tagged, which costs no `gh` call; a Task a stopgap waits for counts too.
- Three checks within the TTL cost one `release list` and one `run list`.
- The Question names the Task, the commit and the CI run, is `access`, is not assumed after the wait, and is asked once per commit; one mending per commit.
- Yes runs `release.yml` (or the project's own workflow) on dev once over two passes; a base that moved runs nothing and says so once; a failed run is told once and never run again; a published release is told with its tag and closes the Task; "Not now" runs nothing and quiets the base for a day; a Dispatched session can neither answer, act on the answer nor name the workflow; the setting takes only file names from paired devices.

Not run: a real release workflow on GitHub.
