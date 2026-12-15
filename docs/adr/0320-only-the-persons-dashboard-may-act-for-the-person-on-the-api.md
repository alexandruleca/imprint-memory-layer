---
title: ADR 0320 — Only the person's dashboard may act for the person on the API
description: Person-acting dashboard writes require a per-launch secret that only the desktop app or imprint ui open holds and hands to the page out-of-band; no HTTP route issues it, while read-only routes stay open.
---

- Status: Amended
- Date: 2026-12-01
- Amends: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) — its boundary for the loopback dashboard API: person-acting routes now require the per-launch secret
- Amended by:
  - [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) — credential lifetime across a reload of an already-authorised page
  - [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) — the list of routes that require the secret: the Board, core memories, Organize, skills, sync, settings and updates
  - [ADR 0377](0377-the-dashboard-secret-travels-in-a-one-shot-file-not-argv-or-the-environment.md) — launcher hand-off is a one-shot 0600 file; the secret itself never sits in argv or the process environment
  - [ADR 0440](0440-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) — reading Notes needs the secret too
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

An earlier delivery of the secret over `POST /api/ui/dashboard` gated by local Origin+Host still let a same-user process forge those headers and obtain the bearer (Wardstone review of T-ew8n2). On 2026-12-02 the person chose out-of-band delivery only: the desktop app / `imprint ui open` holds the secret; remove HTTP POST delivery.

## Decision

**Per-launch secret.** Each dashboard server process takes the launcher secret from a one-shot `0600` file named by `IMPRINT_DASHBOARD_SECRET_FILE` (preferred; [ADR 0377](0377-the-dashboard-secret-travels-in-a-one-shot-file-not-argv-or-the-environment.md)), or from `IMPRINT_DASHBOARD_SECRET` when a container pins one, or mints one when unset, and keeps it in `app.state.dashboard_secret`.
Hosted and Dispatched launchers exclude both variables when building a child environment.

**Who receives it.** The desktop app and `imprint ui open` supply the secret to the server when they spawn it (file path only on argv/env) and to the page in the URL fragment (`#dashboard=…`), which browsers omit from HTTP requests.
The desktop app supplies the same credential when it opens or navigates its standalone Agents window.
The React app reads the fragment once into memory, strips it from the location, and sends `X-Imprint-Dashboard` on its API calls.
`GET /api/ui` reports mode and tutorials, and `POST /api/ui/dashboard` is absent.
The desktop app's person actions go through its dashboard pages, and its GETs for orb and tray counts need no secret.
A page opened without the fragment cannot act for the person until the person opens it again through the launcher.

**Which routes require it.** Writes that act for the person:

- `POST /api/agents/prompts/{id}/answer`
- `POST /api/agents/remote/{fingerprint}/{session}/actions/(answer|message|stop)`
- `POST /api/agents/hosted` and `POST /api/agents/hosted/{id}/(messages|cancel|stop|reopen)`
- `PUT /api/tasks/dispatch`, `POST /api/tasks/dispatch/{run}/stop`
- `POST /api/tasks/{id}/pickup`, `POST /api/tasks/{id}/dispatch`

A missing or wrong secret is `403` with "Only the person's dashboard may do this". Read-only routes and every other write stay as they were.

**Threat model.** This stops a local process that calls those routes with a one-shot HTTP client and no secret (typical agent `curl`), and stops a same-user process that only speaks HTTP with forged Origin/Host from obtaining the secret. The launcher and the page process hold the secret in memory; an agent that can read that process's memory, its command line, or its environment may still learn it. Sandboxed Dispatched sessions that cannot reach the listener are already stopped by their sandbox.

## Rejected alternatives

- **A token for every dashboard route.** [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) rejected that: the CLI's queue calls, the extension and every read would have to carry it. This record scopes the secret to the person-acting writes above.
- **Requiring a matching Origin alone on those routes.** Origin is forgeable by any local client; without a secret, `curl -H 'Origin: http://127.0.0.1:8420'` would still succeed.
- **Delivering the secret on `GET /api/ui` or `POST /api/ui/dashboard` when Origin is local.** Browsers omit Origin on same-origin GET; a POST bootstrap with local Origin+Host is forgeable by a non-browser local client, which is how Wardstone returned T-ew8n2. The person rejected keeping that residual.
- **Putting the secret in `data/imprint_ui.json`.** Any agent that can read the data directory would learn it.
- **An OS trust boundary so only the person's dashboard process can hold the credential (parent-child IPC with peer credentials).** Stronger; the person chose out-of-band launcher delivery without that extra boundary for this Task.

## Consequences

- An agent-style loopback `curl` without the secret cannot answer prompts, start hosted sessions, switch the Dispatcher, Ready-for-pickup, or remote-stop / remote-message a paired device's agents over HTTP.
- The dashboard UI must be opened by the desktop app or `imprint ui open` (or already hold the fragment secret) before those writes succeed; a bare navigation to the port gets no secret and those actions fail closed.
- Other local writes (config, Board comments, autonomy, answering a Board Question via `POST /api/tasks/{id}/answer` including `security`/`data-loss`/`spending`/`access` Questions from [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md), agent messages that are not prompt answers) remain reachable without the secret; extending the list is a new decision.
- [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)'s claim that the loopback API is open to every local process no longer holds for the person-acting routes listed here.
- A daemon started with `imprint ui start` alone, without a later `ui open` that restarts it with a secret the opener holds, leaves person-acting closed until the person opens through the launcher.

## Invalidation conditions

- If an agent that can read the data directory during the brief window before the child deletes the one-shot file is observed acting for the person in the wild, replace the file with a channel only the person's desktop process can open (OS peer credentials or equivalent); argv/env delivery of the secret value is already replaced by [ADR 0377](0377-the-dashboard-secret-travels-in-a-one-shot-file-not-argv-or-the-environment.md).
- If person-acting writes beyond this list must be gated the same way, amend this record with the added routes rather than inventing a second secret.
- If remote dashboard access becomes supported, this secret is not remote authentication; replace the loopback boundary with a real auth design ([ADR 0024](0024-enforce-local-service-boundaries.md)).

## Validation

- `tests/test_dashboard_auth.py`: route match (including remote message/stop); agent-style no-secret requests refused with 403; wrong secret refused; correct secret reaches the handler; read-only GETs need no secret; no HTTP route issues the secret (GET `/api/ui` and POST `/api/ui/dashboard`); out-of-band issuance (launcher env + fragment) then an authorized write.
- Related API tests updated to present the secret via `tests/dashboard_client.py`.
- Regression tests check that startup consumes the environment variable, both agent launchers exclude it, and Electron supplies the credential when opening and navigating the Agents window.
- Device check: Claude Code Dispatched on WSL reached the Windows dashboard via `127.0.0.1:8420` (localhost forwarding); Cursor Dispatched Landlock on the same path was refused by its sandbox. macOS Seatbelt was not measured here.
