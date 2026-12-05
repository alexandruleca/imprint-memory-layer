---
title: ADR 0375 — A Dispatched run's Board writes use its dispatch session
description: Creates and Ready moves from an MCP server that inherits IMPRINT_DISPATCH_RUN attribute Generation to that run's dispatch:<id> session without rewriting the caller's event session used for authorization.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0259](0259-work-a-dispatched-session-creates-is-dispatched-for-one-generation.md) — creates and Ready moves under IMPRINT_DISPATCH_RUN attribute Generation to the run's Board session
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (Dispatched runs), [tasks](../tasks.md)

## Context

Generation (ADR 0259) follows the Task a Dispatched session was started for, known from that run's `dispatch:<run>` claim and any claim that took it over with the token.
A Dispatched client's MCP server inherits `IMPRINT_DISPATCH_RUN` from the Dispatcher; the agent cannot clear it.
Creates already treated an unknown Dispatched server as working a follow-up.
Ready moves still used only the client's Board session, so a run whose client never took the claim over could ready Backlog work as Generation 0.

Rewriting the caller's event session to `dispatch:<run>` for every move fixed Generation but also fed that substituted identity into holder and permission checks, so a pre-takeover move used the run's claim identity for authorization.

## Decision

When the MCP server carries `IMPRINT_DISPATCH_RUN` and the client's session is not already a Dispatched claim (no takeover yet), creates and moves store `generation_session: dispatch:<run>` on the event data.
The event's actor and session stay the caller's.
Generation replay uses `generation_session` when present, otherwise the event session.
Claim takeover and other claim actions keep the client's own session with no override.
`follow_up_generation` uses that `dispatch:<run>` session so a known run gets the right Generation, and an unknown run still counts as Generation 2 for create (Backlog).

## Rejected alternatives

- **Refuse Ready moves while the client holds no claim.**
  That blocks legitimate readying after a lost takeover path; attributing Generation to the run keeps the cap without refusing the move.
- **Rewrite the caller's event session to `dispatch:<run>` for Board writes.**
  Holder and permission checks then see the run's identity, so a pre-takeover move is authorized as the Dispatcher's claim rather than as the client.

## Consequences

- A follow-up's Dispatched run cannot ready work as Generation 0 by skipping claim takeover.
- Move authorization keeps the caller's session for every status, including before takeover.
- Interactive sessions without `IMPRINT_DISPATCH_RUN` are unchanged.

## Invalidation conditions

- If Dispatched MCP servers no longer inherit `IMPRINT_DISPATCH_RUN`, then Board writes need another durable link to the run and the test below fails.

## Validation

On 2026-12-05, in WSL on Linux x64: `tests/test_dispatch_generations.py`'s `test_a_follow_up_run_that_never_took_its_claim_over_readies_at_generation_2` — Ready under `IMPRINT_DISPATCH_RUN` without takeover is Generation 2 and waits for the person; `test_after_claim_takeover_the_client_can_still_move_to_review` — Review after takeover keeps the client holder; a Ready move without takeover keeps the client session on the event and sets `generation_session`; existing Generation tests pass.

Not verified: native Windows and macOS; a live Dispatched client that skips claim.
