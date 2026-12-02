---
title: ADR 0321 — Every gh call goes through one gate inside the account's GitHub budget
description: Imprint's gh calls pass one gate that counts them, holds optional polling below a floor of the hour's budget, stops a kind of call when GitHub refuses for a rate limit, and lists a repository's open pull requests once per TTL.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — its cached base CI check is optional polling the gate may hold
- Related: [ADR 0280](0280-deploy-skips-settled-prs-and-lasting-refusals-until-the-task-changes.md) (settled pull requests), [ADR 0290](0290-where-deploy-may-not-push-imprint-opens-one-pull-request-per-reviewed-task.md) (one pull request per reviewed Task), [ADR 0308](0308-land-waits-for-the-remote-bases-ci.md) (base CI), [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) (`rerun_ci`), [the Dispatcher's sessions](../dispatcher/sessions.md)

## Context

Imprint runs the person's own `gh` from five places: pull-request lookups per Task branch (`prs.py`, kept 300 s), Mend's base CI check (`symptoms.py`, kept 300 s), Land's base CI probe (`base_ci.py`, every 30 s per destination while Land waits), Mend's `rerun_ci` (`repairs.py`), and opening and editing Land's pull requests (`pr_landing.py`).
Each module ran `subprocess.run(['gh', …])` on its own: nothing counted the calls, nothing looked at what was left of the budget, and nothing backed off when GitHub refused for a rate limit.

One GitHub user has 5,000 REST requests and 5,000 GraphQL points an hour, shared by every device's Dispatcher, every agent session's own `gh` and the person's terminal.
On 2026-12-02, between 06:07 and 06:31 UTC, that account had used 576 of its 5,000 core requests, about 1,400 an hour (T-zg454).
Mend 5 adds pull-request CI symptoms and release offers (T-deeqp, T-gtjty, T-1v2p0), which ask GitHub more; that polling needs a shared budget first.
The Shepherd and Land asked about each Task branch separately: with N open Task pull requests in one repository, a refresh cost N calls.

## Decision

Every `gh` call under `imprint/` goes through one gate, `imprint/dispatch/github.py`.
`prs._gh` is its one entry for the other modules; a test parses every module under `imprint/` and fails on a `gh` command line anywhere else.

- **Counted.** Each call is recorded in this device's Dispatcher store (`data/dispatch.sqlite3`, kept two hours), so the dashboard server, the CLI and every other process here share one count.
- **The budget, read for free.** Before an optional call, the gate reads what is left with `gh api rate_limit`, which GitHub does not count, at most once a minute and again once a reading's reset has passed. A reading that fails holds nothing and is not asked again for a minute.
- **Which budget.** `gh pr …`, `gh release list`, `gh repo view` and `gh api graphql` spend the GraphQL budget; `gh run …`, `gh workflow …` and other `gh api` paths spend REST. Each call is held or let through by its own budget.
- **The floor.** Each call says whether it is optional. Background polling is optional: Mend's CI symptom and pull-request reads made for the strip, Needs you, Land's line-up and the Shepherd. While less than `dispatch.github.floor` percent (default 20) of a call's budget is left, an optional call is held until GitHub's reset, and the caller treats it as an answer GitHub did not give: Land asks again on a later pass and never keeps it as ADR 0280's settled "no pull request". Calls the person asked for and merges in progress are not optional: opening or editing a pull request, the lookups of a landing under way, the approval re-check before a merge, Land's base CI probe, the landing check's merged-pull-request evidence (a held answer would be kept as "not landed" until the base moves), and Mend's `rerun_ci`.
- **GitHub's stop.** A call GitHub refuses for a rate limit (`gh` says "rate limit", "HTTP 429" or "abuse detection") stops every call of its budget, optional or not, until the time GitHub gives: the budget's reset when `rate_limit` shows it spent; otherwise the retry-after the message names; otherwise a minute, doubling while GitHub keeps refusing within the hour, up to an hour. The budget is read again within the refused call's own timeout, so a rerun submitted inside the Board's write lock keeps its bound. A landing whose call the stop holds waits for the next pass; it is not a failed deploy (ADR 0274).
- **Bookkeeping never fails a call.** A busy or unreadable Dispatcher store holds nothing and counts nothing for that call, and the gate says so in the log.
- **Said once.** The gate writes each stop and each newly held reason to the log once, not per call. The Dispatcher's status (CLI and the Board's strip) has one note for each stop and for each budget under the floor.
- **Shown.** `imprint tasks dispatch status`, the Board's strip and Settings' Dispatcher section show this device's `gh` calls in the last hour, the calls the gate held, and each budget left with the time it resets (`GET /api/tasks/dispatch/github`).
- **Batching.** One `gh pr list --repo R --state open --limit 200 --json <fields>` per repository and TTL (300 s) answers every open Task branch of that repository. A branch with no open pull request there, a refresh, and a lookup after Imprint opened or edited a pull request ask about that branch alone, as before; merged and closed answers keep ADR 0280's per-Task memory. When the list itself fails for another reason than the gate (a GraphQL timeout on a large repository, say), lookups ask about each branch alone until the TTL has passed.

The gate counts `gh` invocations, not the API requests inside them: a `gh pr list` of 200 pull requests is one call here and two GraphQL pages at GitHub.
Agent sessions' own `gh` and the person's terminal are not Imprint's calls; the budget the gate reads includes them.

## Rejected alternatives

- **Reading `x-ratelimit-*` and `retry-after` from each response.** Only `gh api -i` prints headers; `gh pr` and `gh run` print the error line alone, and `GH_DEBUG=api` would copy every response body to the log. `gh api rate_limit` gives the same remaining and reset at no cost, and the message tells a secondary limit apart.
- **One budget for all calls.** `gh pr` spends GraphQL points and `gh run` REST requests; a REST stop would have held pull-request reads that GraphQL could still answer, and the reverse.
- **Holding merges below the floor too.** A merge already lined up would then wait for the next hour on a busy account while its approval and CI were known; the floor is for polling that can wait. GitHub's own stop still holds them, since more calls then only extend it.
- **Making Land's base CI probe optional.** ADR 0308 lets Land continue after `dispatch.ci_wait_minutes` without a verdict; a probe held below the floor would turn into a push without CI. It stays bounded by its own 30-second probe interval and runs only while Land has work to land or a failure to follow.
- **Counting in memory per process.** The CLI's status would then show nothing of the dashboard server's calls, and a stop GitHub gave one process would not hold another.

## Consequences

The account's budget is visible on every device, and Imprint's own polling gives way before the person's terminal and agent sessions run out.
Pull-request reads cost one call per repository and TTL for open Task branches, whatever their number.
Below the floor, symptoms built on `gh` keep their last answer and pull-request links may be missing from Needs you until the reset; merges, pull requests the person asked for and Land's CI gate go on.
Each device counts only its own calls; the remaining budget is the account's.
Every gate call writes one row to the Dispatcher store.

## Invalidation conditions

If `gh` starts printing rate-limit headers on errors (or Imprint calls GitHub's API directly), read retry-after from them instead of the message and `rate_limit`.
If GitHub stops exempting `rate_limit` from the budget, read it only after a refusal.
If a repository regularly has more than 200 open pull requests, page the open list or filter it to Task branches, since the rest of its branches fall back to one call each.
If the measured hourly use stays far below the budget with Mend 5's polling on, revisit the 20% default.

## Validation

`tests/test_dispatch_github.py` (Linux, Python 3.12):

- The parse of every module under `imprint/` finds no `gh` command outside the gate, and the check itself finds the shapes it is for.
- Faked `rate_limit` answers hold an optional GraphQL call below the floor while REST goes on, and let it through after the reset; calls marked not optional go through below the floor; the budget is read once a minute; a failed reading holds nothing; `0` never holds.
- A secondary limit with a retry-after stops GraphQL until then, holding even a merge, while REST goes on; a spent budget stops until its reset; without a time the wait doubles (60, 120, 240 s); the stop is said once in the status and once in the log; an HTTP 502 stops nothing.
- Five open Task pull requests in one repository cost one `gh` call per TTL; a branch with none open, and a refresh, are asked about alone; polling held below the floor reads as unanswered, and Land does not settle it as no pull request, finding it after the reset; a failed list falls back to each branch alone.
- A failed budget reading after the reset is asked again only after a minute; the reading after a refusal keeps the refused call's 5-second timeout; a busy store never fails the call.
- In the pull-request suite, a landing whose call GitHub's stop holds returns nothing and notes no failure, and the next pass opens the pull request.
- The status counts calls of the last hour by budget and shows each budget's reset; the CLI prints it; a held CI check keeps its last answer without a log line of its own.

The existing Dispatcher suites (pull requests, Deploy, Shepherd, base CI, symptoms, repairs) pass with their `gh` stubs taking the new keyword.
An independent review of the first version found the settled "no pull request", the failed deploy on a held landing call, the repeated failed reading, the forced reading's timeout inside the Board lock, the held landing evidence and the missing list fallback; each is fixed and tested as above.
Not run: a real account below the floor, or a real secondary limit.
