---
title: ADR 0260 — Dispatched Codex sessions may reach loopback addresses
description: The Codex runner lets a Dispatched session bind and connect to loopback addresses inside its sandbox, with outside network still off, if a real run shows Codex can allow exactly that.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (the runners and their flags, which this would amend), [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (reviews in another client)

## Context

Codex does most Dispatched reviews on Northrend, beside Claude Code's work. Its workspace-write sandbox has no network, loopback included. On 2026-11-29 three reviews said they could not run part of the tests:

- T-2jctz: "The sandbox blocked Playwright's local server".
- T-xrrmd: "The sandbox blocked Playwright's local server" and "the broader Go suite hit the sandbox's loopback restriction".
- T-qhy1a: "The full Go suite was blocked by sandbox restrictions on loopback sockets".

Codex 0.171 has an `allow_local_binding` setting and a loopback network proxy (strings in its binary). It is not yet known whether these allow loopback alone, with outside network still off.

## Decision

If a real run shows that a Codex setting allows binding and connecting to loopback addresses and nothing beyond them, the Codex runner passes that setting. The sandbox stays on, and outside network stays off. If no setting allows exactly that, the runner stays as it is, and the reviewer says which tests it could not run, as it does now.

## Rejected alternatives

- **`sandbox_workspace_write.network_access=true`.** It opens all network to an unattended session.
- **`danger-full-access`.** It is a refused flag (ADR 0222).
- **Leaving it as it is** without checking. Reviews would keep skipping browser and server tests.

## Consequences

- Codex reviews can run Playwright, local API servers and loopback tests.
- A session can reach any service listening on the device's loopback, such as the dashboard's API.

## Invalidation conditions

- If services on loopback grant a session more than the sandbox should (for example, the dashboard's API switching the Dispatcher on), then loopback access must exclude their ports or be dropped.

## Validation

Not implemented yet. Which setting allows loopback alone is to be found by a real run.
