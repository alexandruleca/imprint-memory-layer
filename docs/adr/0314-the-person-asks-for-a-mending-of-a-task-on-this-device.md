---
title: ADR 0314 — The person asks for a mending of a Task on this device
description: Mend this task in the dashboard and imprint tasks mend start a mending of one Task now, with or without a symptom and whether or not Mend is on; only the person can ask.
---

- Status: Accepted
- Date: 2026-12-02
- Related: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md), [ADR 0272](0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md), [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md), [ADR 0312](0312-mend-survives-switch-offs-and-coordinates-attempts.md), [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md), [the Board](../tasks.md#mending)

## Context

ADR 0299 recorded that "Mend this Task" is person-only.
ADR 0311 started mendings from due symptoms and left the person's request to a later Task.
Mend 5 (T-rjwwt) adds it.
Its criteria name three ways to ask: the Task card's menu, the Task drawer and `imprint tasks mend T-…`.
A mending must start even when the Task shows no symptom.
A Dispatched session must not start one, as it may not switch roles on (ADR 0229).
No MCP tool may start a mending.

Mend 3 (ADR 0312) landed while this Task ran.
It keys a Task mending's Board reservation and this device's attempt by symptom kind and facts.
It records the attempt only when the mending ends mended or failed.
A request keyed by its facts alone would be refused the second time the person asked about the same Task.

## Decision

**Mend this task**, on a card's menu and in the drawer, and `imprint tasks mend T-…` start a mending of that Task on this device now.
They work whether or not the Task shows a symptom and whether or not Mend is on.

- **Only the person asks.** `mend_ask.ask` refuses inside a Dispatched session (`IMPRINT_DISPATCH_RUN`), so the CLI does too.
  The `tasks` and `task_edit` MCP tools have no action that starts a mending, and no other tool starts one.
  The dashboard's `POST /api/tasks/{id}/mend` is the person's, as every other change made there is.
- **Limits.** The Dispatcher's `dispatch.daily_limit` and `dispatch.concurrency` apply first, as for `imprint tasks dispatch run`.
  Mend's own limits apply after them: one mending at a time on this device, and `dispatch.mend.daily_limit`.
  A Feature, a Cancelled Task and a Task that Keep to this device leaves to another device (ADR 0272) are refused with the reason.
- **A mending like the others.** It reads a throwaway read-only copy of the Task's project and comments only (ADR 0311).
  It carries an `asked` symptom whose facts say the person asked and name the Task's symptoms of the moment, or say it shows none.
  The prompt adds that no symptom need exist: the session finds what stops the Task, or says nothing does.
  The built-in `imprint-dispatch` skill says the same.
- **Each request is its own attempt.** The `asked` key carries the request's id, as the switch-off and CI keys do (ADR 0312).
  The person can ask again about the same Task with the same facts.
  When the mending ends mended or failed, it counts as this device's attempt for the symptoms it named.
  Mend then starts no second mending for those facts here.
  A stopped mending counts for none of them.
- **Who watches it.** The dashboard hands the start to its own Dispatcher, which watches the session with the sessions it started.
  The CLI waits for the session, prints its diagnosis, and stops it with Ctrl+C, as `dispatch run` does.

## Rejected alternatives

- **Queueing the request for the Dispatcher's next pass.** The pass runs only for workspaces with a role on, and the person would learn of a refusal only from the log.
  Starting at once answers the request with the run or the reason.
- **Requiring the Mend role.** The criteria ask for a mending "even without a symptom" and the design calls it on demand.
  `imprint tasks dispatch run` already starts the person's one-off session switched on or not (ADR 0229).
- **Keying the request by its facts.** After Mend 3 the second request for the same Task was refused as "already taken".
  A test reproduced it before the key carried the request's id.
- **Recording the covered symptoms when the mending starts.** Mend 3 records attempts only for mendings that ended mended or failed.
  A stopped request would otherwise keep Mend from the symptom it never diagnosed.
- **An MCP action limited to the person.** An MCP server cannot tell the person from an agent; ADR 0229 keeps such switches out of the tools.

## Consequences

The person can diagnose a Task the flow seems to ignore without switching Mend on or waiting for a symptom's threshold.
The request spends the same budgets as any Dispatched session, so a busy device refuses it with the limit's name.
Its Board reservation is under its own key: a paired device whose Mend is on can still mend a symptom this request named, since only this device records the request as an attempt for it.
The CLI holds the terminal while the session runs, as `dispatch run` does.

## Invalidation conditions

If the person needs to ask from a device whose dashboard server is not running, give the CLI a way to hand the start to a server, and amend this record.
If paired devices mend the same Task twice because of a request, reserve the named symptoms on the Board too, and amend this record.
If an MCP transport can tell the person's own client from an agent, revisit whether a tool may offer the request.

## Validation

`tests/test_dispatch_mend_asked.py` covers these cases:

- the request without a symptom and with Mend off;
- the symptoms it names, counted as mended once it ends, and a stopped request counting for none;
- a second request for the same Task;
- refusal inside a Dispatched session, from `mend_ask` and from the CLI;
- refusal of a Feature, a Cancelled Task, an unknown Task and a request over a limit;
- the MCP tools offering no action that starts a mending;
- the CLI mending a Task end to end with a fake client;
- the dashboard's endpoint started and watched by the server's Dispatcher, and its refusals.

`imprint/ui/tests/mend.spec.ts` covers **Mend this task** on the card and in the drawer at 1280 and 390 pixels, a refusal's reason, and no button for a Cancelled Task.
The Mend tests ran on WSL Ubuntu with Python 3.12 and Chromium.
A real client was not started.
