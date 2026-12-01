---
title: ADR 0305 — Only the person's dashboard may act for the person on the API
description: Person-acting dashboard writes require a per-launch secret the UI receives from POST /api/ui/dashboard when its Origin is a local dashboard origin; a loopback client without that secret is refused, while read-only routes stay open.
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
- mark a Task Ready for pickup;
- through the live link, stop a Dispatched run or message a hosted session on a paired device (`POST /api/agents/remote/.../actions/{stop,message}`).

On this device (Northrend, WSL Ubuntu-26.04, dashboard on the Windows host at port 8420), measured 2026-12-01:

| Caller | Reach the dashboard API? | Evidence |
| --- | --- | --- |
| Any unsandboxed process on the same OS as the listener | Yes | ADR 0229; `reject_remote_origin` allows no-Origin loopback |
| WSL process (Claude Code Dispatched, `claude -p --permission-mode auto`, Ubuntu-26.04) → Windows dashboard via `127.0.0.1:8420` | Yes | Live: `curl http://127.0.0.1:8420/api/ping` → 200; no listener on 8420 inside WSL (`ss -ltn`); WSL localhost forwarding reaches the Windows host |
| Same WSL session → Windows host IP `10.255.255.254:8420` or the LAN gateway | No | curl exit 7 (unreachable) |
| This Dispatched Cursor session (Landlock `fully_enforced`, WSL) | No | Live: WSL `127.0.0.1:8420` connection refused — Cursor's sandbox, not WSL (Claude Code on the same forwarding path succeeds) |
| Codex Dispatched on Linux/WSL (ADR 0260 proxy profile) | No to the device dashboard | ADR 0260: own netns loopback only |
| Codex Dispatched on native Windows | Yes | ADR 0260 |
| Claude Code Dispatched / interactive (Bash/`curl` allowed) | Yes when WSL localhost forwarding is on (as above); yes on the same OS as the listener | Probed this run from WSL |
| Hosted Cursor (no sandbox) | Yes on the same-loopback OS | ADR 0278 |

Browsers send no `Origin` on a same-origin GET or HEAD (Fetch spec); they do send it on POST. Production dashboard and Electron load the UI from the API's own origin (`API_BASE` `""`, `UI_ORIGIN` `http://127.0.0.1:8420`), so a secret delivered only on `GET /api/ui` with a local Origin never reaches the real page. Checked in headless Chromium 1248: same-origin GET arrived with Origin null; same-origin POST with `Origin: http://127.0.0.1:<port>`.

## Decision

**Per-launch secret.** Each dashboard server process generates a secret at start (`app.state.dashboard_secret`) and never writes it to disk.

**Who receives it.** `POST /api/ui/dashboard` returns `{dashboard}` only when the request's `Origin` is a local dashboard origin and `Host` is a loopback host. The React app loads that value (POST, so the browser sends Origin) and sends `X-Imprint-Dashboard` on its API calls. On a person-acting 403 it clears the cached secret, fetches again and retries once (server restart mints a new secret; ADR 0084). `GET /api/ui` returns only mode/tutorials and never the secret. The desktop app's person actions go through that same page; its own GETs for orb/tray counts stay read-only and need no secret.

**Which routes require it.** Writes that act for the person:

- `POST /api/agents/prompts/{id}/answer`
- `POST /api/agents/remote/{fingerprint}/{session}/actions/(answer|message|stop)`
- `POST /api/agents/hosted` and `POST /api/agents/hosted/{id}/(messages|cancel|stop|reopen)`
- `PUT /api/tasks/dispatch`, `POST /api/tasks/dispatch/{run}/stop`
- `POST /api/tasks/{id}/pickup`, `POST /api/tasks/{id}/dispatch`

A missing or wrong secret is `403` with "Only the person's dashboard may do this". Read-only routes and every other write stay as they were.

**Threat model.** This stops a local process that calls those routes with a one-shot HTTP client and no secret (typical agent `curl`). Delivery is gated by a local `Origin` on the POST (and loopback Host); both Host and Origin remain forgeable by a non-browser local client ([ADR 0024](0024-enforce-local-service-boundaries.md)), so this does not claim to stop a same-user process that forges Origin, POSTs `/api/ui/dashboard`, and replays the secret. Sandboxed Dispatched sessions that cannot reach the listener are already stopped by their sandbox.

## Rejected alternatives

- **A token for every dashboard route.** [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) rejected that: the CLI's queue calls, the extension and every read would have to carry it. This record scopes the secret to the person-acting writes above.
- **Requiring a matching Origin alone on those routes.** Origin is forgeable by any local client; without a secret, `curl -H 'Origin: http://127.0.0.1:8420'` would still succeed.
- **Delivering the secret on `GET /api/ui` when Origin is local.** Browsers omit Origin on same-origin GET; the real dashboard and Electron never receive it. Accepting `Sec-Fetch-Site: same-origin` on GET was considered; that header is equally forgeable by a non-browser client, and POST already carries Origin for a real page.
- **Putting the secret in `data/imprint_ui.json` or the process environment for Electron.** Any agent that can read the data directory or `/proc` would learn it; the UI already runs same-origin against the server.

## Consequences

- An agent-style loopback `curl` without the secret cannot answer prompts, start hosted sessions, switch the Dispatcher, Ready-for-pickup, or remote-stop / remote-message a paired device's agents over HTTP.
- The dashboard UI must POST `/api/ui/dashboard` (or already hold the secret) before those writes succeed; a page that never received a local Origin gets no secret and those actions fail closed.
- Other local writes (config, Board comments, autonomy, answering a Board Question via `POST /api/tasks/{id}/answer` including `security`/`data-loss`/`spending`/`access` Questions from [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), agent messages that are not prompt answers) remain reachable without the secret; extending the list is a new decision.
- [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)'s claim that the loopback API is open to every local process no longer holds for the person-acting routes listed here.

## Invalidation conditions

- If a same-user process that scrapes `POST /api/ui/dashboard` with a forged Origin is observed acting for the person in the wild, replace HTTP delivery of the secret with a channel only the desktop app or a one-time browser open holds.
- If person-acting writes beyond this list must be gated the same way, amend this record with the added routes rather than inventing a second secret.
- If remote dashboard access becomes supported, this secret is not remote authentication; replace the loopback boundary with a real auth design ([ADR 0024](0024-enforce-local-service-boundaries.md)).

## Validation

- `tests/test_dashboard_auth.py`: route match (including remote message/stop); agent-style no-secret requests refused with 403; wrong secret refused; correct secret reaches the handler; read-only GETs need no secret; browser-shaped GET without Origin gets no secret; `POST /api/ui/dashboard` with a local Origin returns it and without Origin or with a foreign Origin is refused.
- Related API tests updated to present the secret via `tests/dashboard_client.py`.
- Device check: Claude Code Dispatched on WSL reached the Windows dashboard via `127.0.0.1:8420` (localhost forwarding); Cursor Dispatched Landlock on the same path was refused by its sandbox. macOS Seatbelt was not measured here.
