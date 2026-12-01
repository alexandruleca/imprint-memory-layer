---
title: ADR 0305 — Only the person's dashboard may act for the person on the API
description: Person-acting dashboard writes require a per-launch secret the UI receives from GET /api/ui when its Origin is a local dashboard origin; a loopback client without that secret is refused, while read-only routes stay open.
---

- Status: Accepted
- Date: 2026-12-01
- Amends: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) — its boundary for the loopback dashboard API: person-acting routes now require the per-launch secret
- Related: [ADR 0024](0024-enforce-local-service-boundaries.md) (loopback peer/Host/Origin), [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md), [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md), [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)

## Context

[ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) keeps agents from switching the Dispatcher through the CLI and from having an MCP tool for it, and states the remaining gap: the dashboard API has no token. [`reject_remote_origin`](../../imprint/api.py) refuses remote peers and foreign Origins, but a loopback request with no Origin reaches every handler. An agent that can run `curl` against `127.0.0.1` could therefore:

- answer its own permission prompts and questions ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md));
- start or stop a hosted Cursor session, which has no sandbox ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md));
- switch Dispatcher roles or stop a Dispatched run over HTTP;
- mark a Task Ready for pickup.

On this device (Northrend, WSL Ubuntu-26.04, dashboard on the Windows host at port 8420):

| Caller | Reach the dashboard API? | Evidence |
| --- | --- | --- |
| Any unsandboxed process on the same OS as the listener | Yes | ADR 0229; `reject_remote_origin` allows no-Origin loopback |
| This Dispatched Cursor session (Landlock `fully_enforced`, WSL) | No | Live: WSL `127.0.0.1:8420` connection refused; Windows host `10.255.255.254:8420` blocked by the session's sandbox network policy |
| Codex Dispatched on Linux/WSL (ADR 0260 proxy profile) | No to the device dashboard | ADR 0260: own netns loopback only |
| Codex Dispatched on native Windows | Yes | ADR 0260 |
| Claude Code Dispatched / interactive | Likely yes when Bash/`curl` is allowed | No OS network sandbox (ADR 0222); not re-probed this run |
| Cursor Dispatched on WSL/Linux | No | Landlock; this session; prior finding |
| Hosted Cursor (no sandbox) | Yes on the same-loopback OS | ADR 0278 |
| WSL unsandboxed → Windows dashboard | Depends on WSL localhost forwarding | Not measured unsandboxed this run (sandbox approval refused the probe) |

## Decision

**Per-launch secret.** Each dashboard server process generates a secret at start (`app.state.dashboard_secret`) and never writes it to disk.

**Who receives it.** `GET /api/ui` returns it as `dashboard` only when the request's `Origin` is a local dashboard origin and `Host` is a loopback host. The React app loads that value and sends `X-Imprint-Dashboard` on its API calls. The desktop app's person actions go through that same page; its own GETs for orb/tray counts stay read-only and need no secret.

**Which routes require it.** Writes that act for the person:

- `POST /api/agents/prompts/{id}/answer`
- `POST /api/agents/remote/{fingerprint}/{session}/actions/answer`
- `POST /api/agents/hosted` and `POST /api/agents/hosted/{id}/(messages|cancel|stop|reopen)`
- `PUT /api/tasks/dispatch`, `POST /api/tasks/dispatch/{run}/stop`
- `POST /api/tasks/{id}/pickup`, `POST /api/tasks/{id}/dispatch`

A missing or wrong secret is `403` with "Only the person's dashboard may do this". Read-only routes and every other write stay as they were.

**Threat model.** This stops a local process that calls those routes with a one-shot HTTP client and no secret (typical agent `curl`). It does not claim to stop a same-user process that forges a local `Origin`, fetches `/api/ui`, and replays the secret. Host/Origin remain attacker-controlled headers ([ADR 0024](0024-enforce-local-service-boundaries.md)). Sandboxed Dispatched sessions that cannot reach the listener are already stopped by their sandbox.

## Rejected alternatives

- **A token for every dashboard route.** [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) rejected that: the CLI's queue calls, the extension and every read would have to carry it. This record scopes the secret to the person-acting writes above.
- **Requiring a matching Origin alone on those routes.** Origin is forgeable by any local client; without a secret, `curl -H 'Origin: http://127.0.0.1:8420'` would still succeed.
- **Putting the secret in `data/imprint_ui.json` or the process environment for Electron.** Any agent that can read the data directory or `/proc` would learn it; the UI already runs same-origin against the server.

## Consequences

- An agent-style loopback `curl` without the secret cannot answer prompts, start hosted sessions, switch the Dispatcher or Ready-for-pickup over HTTP.
- The dashboard UI must load `/api/ui` (or already hold the secret) before those writes succeed; a page that never received a local Origin gets no secret and those actions fail closed.
- Other local writes (config, Board comments, autonomy, agent messages that are not prompt answers) remain reachable without the secret; extending the list is a new decision.
- [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)'s claim that the loopback API is open to every local process no longer holds for the person-acting routes listed here.

## Invalidation conditions

- If a same-user process that scrapes `/api/ui` with a forged Origin is observed acting for the person in the wild, replace HTTP delivery of the secret with a channel only the desktop app or a one-time browser open holds.
- If person-acting writes beyond this list must be gated the same way, amend this record with the added routes rather than inventing a second secret.
- If remote dashboard access becomes supported, this secret is not remote authentication; replace the loopback boundary with a real auth design ([ADR 0024](0024-enforce-local-service-boundaries.md)).

## Validation

- `tests/test_dashboard_auth.py`: route match; agent-style no-secret requests refused with 403; wrong secret refused; correct secret reaches the handler; read-only GETs need no secret; `/api/ui` returns `dashboard` only with a local Origin.
- Related API tests updated to present the secret via `tests/dashboard_client.py`.
- Device check: Dispatched Cursor on WSL with Landlock could not reach the Windows dashboard (above). Unsandboxed curl to that host was not re-run this session (sandbox approval refused). macOS Seatbelt and Claude Code auto-allow of `curl` were not measured here.
