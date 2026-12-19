---
title: ADR 0508 — A claim made in a terminal goes over the dashboard server's live link
description: A Dispatched start made outside the dashboard server, such as `istaryo tasks dispatch run`, asks the server to carry its claim over the server's live link through a loopback route, instead of waiting for a sync.
---

- Status: Accepted
- Date: 2026-12-19
- Amends: [ADR 0451](0451-a-dispatched-claim-reaches-a-linked-device-over-the-live-link.md) — which process carries a claim over the live link
- Related: [ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md) (a claim reaches the paired devices before a client starts), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (routes that act for the person), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (which routes those are), [Dispatcher sessions](../dispatcher/sessions.md)

## Context

On 2026-12-19 the owner saw that no Tasks were dispatched. A start made by hand, `istaryo tasks dispatch run T-wwn1c`, failed with "timed out confirming Board delivery to bedrock". The dashboard server's own starts, in the same minutes, landed T-se8t9 and dispatched the review of T-wxh90.

ADR 0451 sends a claim over the live link, but only the dashboard server holds the live links of a data directory. A terminal command holds none, so its claim always went by sync, as ADR 0451's consequences said. That sync is too slow:
- On Northrend the pair with bedrock asked for an exchange 5.4 minutes before one began, because a long exchange of memories and Organize records was already running.
- The claim waits at most 2 minutes.

So every start made by hand failed while the server's starts succeeded.

## Decision

A process without live links, such as `istaryo tasks dispatch run`, asks the dashboard server to carry a claim:
- **When.** The server must run for the same data directory, and its last pass must have reported a live link that takes claims with the pair. The report is in `dispatch.sqlite3`, as for the status. A report never outranks what holds claims: when the pairing is receive-only here, or a sync since the report recorded that the peer paused it, the claim is held before the Task is taken, as with no link at all.
- **How.** The process sends `POST /api/live-link/claims` on 127.0.0.1 with the workspace, the Task and the pair. The server checks again that the pair belongs to the workspace and that its link takes claims now. Then it carries the claim as its own Dispatcher would, and answers whether it did.
- **Waiting.** The process waits for the answer as it would for the link: at most 40 seconds for the whole request, from connecting to the last byte of the answer, however the server spaces its bytes. A cancel ends the wait and closes the connection, so the command exits at once even while the server still withholds its answer.

When the server does not run, has no link with the pair, cannot carry the claim, or does not answer in full within those 40 seconds, the claim goes by sync as before.

The route takes no person-acting secret. A terminal command cannot read the secret, and the route makes no Board change as the person. It sends one Task's records to a device whose sync with this one would carry them anyway, and stores that device's records of the Task. Like every route, it answers only loopback connections whose Host is a loopback name and that come from no other site.

## Rejected alternatives

- **Hand the whole start to the server.** A route that starts a Dispatched session acts for the person and needs the per-launch secret, which a terminal does not have. The terminal would also stop watching its own session.
- **Open a live link from the terminal.** The other device keeps one link per device, so a second link would drop the server's. Pairing keys would also be used by two processes at once.
- **A request table in `dispatch.sqlite3` that the server reads.** The server's Dispatcher pass can block for minutes, for example on a slow fetch, so a request could wait as long as a sync.

## Consequences

- A start made by hand is confirmed in about as long as one of the server's starts while the server is linked with the paired device.
- Any process of this device that can reach the loopback port can make the server carry one Task's records to a linked device. Nothing new reaches that device, and the route answers no other computer.
- A start made by hand while the dashboard server does not run still waits for a sync.
- The sync itself still takes longer to begin than a claim waits while a long exchange runs. That limits devices without a link, and any start while a link is down.

## Invalidation conditions

- If the live links move out of the dashboard server, or into every process, remove the route and carry the claim in the process that makes it.
- If a route like this one is ever used to make Board changes as the person, it must take the per-launch secret.

## Validation

- Linux (WSL Ubuntu 26.04, Python 3.12), `tests/test_dispatch_claims.py`, with the server stood in for by a loopback HTTP server:
  - a terminal's claim is carried by the server and requests no sync;
  - a claim the server could not carry goes by sync;
  - with no server, a stale registration or this process's own registration, the claim goes by sync;
  - a cancel ends the wait while the server is still asked, and a separate process whose wait is cancelled exits within seconds while the server withholds its answer;
  - an answer that breaks off, or whose body arrives after the deadline although each byte came within the socket timeout, goes by sync;
  - a pause recorded after the server's report, or a receive-only pairing, holds the claim and asks no server;
  - the server carries only for a pair of the workspace whose link takes claims, and only an existing Task;
  - the route needs no secret, refuses missing or malformed fields and an unknown workspace, and refuses a connection that is not from loopback.
- Unverified: Windows (Northrend) with bedrock, until a release carries it.
