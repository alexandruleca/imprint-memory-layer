---
title: ADR 0355 — The dashboard API accepts browser requests only from its own origin
description: A request that carries an Origin reaches the dashboard API only when that Origin is http:// and the loopback Host it was sent to, so every browser write from another page gets 403 and no CORS grant; GETs a browser sends without an Origin are not covered, and a development server's origin is accepted only when the launcher names it with --dev-origin.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0004](0004-runtime-dependencies-and-local-boundaries.md) — which browser origins the dashboard API and the legacy graph server accept, and which get CORS
- Amended by: [ADR 0367](0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md) — requests without an Origin: a browser's Sec-Fetch-Site now decides them
- Related: [ADR 0024](0024-enforce-local-service-boundaries.md) (loopback peers and Host, unchanged), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) and [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (the person's actions need the per-launch secret), [ADR 0185](0185-local-chrome-capture.md) (the browser capture API's own boundary), [API](../api.md), [threat model](../threat-model.md)

## Context

[ADR 0004](0004-runtime-dependencies-and-local-boundaries.md) restricted browser origins and CORS to "loopback dashboard origins".
The API implemented that as any port of `127.0.0.1`, `localhost` or `[::1]`: `reject_remote_origin` accepted every Origin that `http_security.local_origin` accepts, and `CORSMiddleware` granted CORS to the same set through `allow_origin_regex` in `imprint/api.py`.
So a page on any loopback port counted as the dashboard, whatever program served it.

The dashboard needs one origin.
The API serves the static dashboard itself, and the pages call it with relative URLs (`API_BASE` is empty unless `NEXT_PUBLIC_API_URL` is set, `imprint/ui/src/lib/api-base.ts`).
The desktop app loads every window from the API's own origin (`UI_ORIGIN` in `ui-electron/main.js`), and its main process, the CLI and `curl` send no Origin.
Voice and wake already required the exact same origin (`voice_api.check_socket`, `create_session`).
The browser extension has its own routes and checks under `/api/browser/` ([ADR 0185](0185-local-chrome-capture.md)).
The only caller from another origin was dashboard development: `npm run dev` in `imprint/ui` serves the pages on its own port with `NEXT_PUBLIC_API_URL` pointing at an API started with `--dev`.

## Decision

**A browser request is accepted only from the dashboard's own origin.**
When a request carries an Origin header, the API accepts it only when the Origin is `http://` followed by the request's Host, and that Host is a loopback host (`http_security.own_origin`).
Every other Origin is refused with 403 before any route or CORS handling runs, preflights included.
A page on another port is another origin, and so is the same port under another loopback name: the dashboard served at `http://localhost:8420` calls `localhost:8420`, never `127.0.0.1:8420`.
Each of `127.0.0.1`, `localhost` and `[::1]` works as its own origin.

**CORS grants nothing unless the launcher names a development origin.**
The dashboard's own pages are same-origin and need no CORS.
`python -m imprint.api --dev --dev-origin http://localhost:3000` names an exact loopback origin of a development server; the API then accepts that origin as well and grants it CORS.
`--dev-origin` may be repeated, must be an `http` origin on a loopback host, and requires `--dev`, which serves no static dashboard.
No setting or environment variable enables it, so an installed dashboard never accepts another origin.

**Requests without an Origin, and the other boundaries, are unchanged.**
The loopback peer and Host checks of [ADR 0024](0024-enforce-local-service-boundaries.md) still run first.
The CLI, `curl` and the desktop app's main process keep working without an Origin.
The browser capture API keeps its own extension-origin checks, voice and wake keep requiring the exact same origin with no development exception, and the person's actions still need the per-launch secret.

**The legacy graph server follows the same rule.**
`python -m imprint.cli_viz` accepts an Origin only when it is its own.

## Rejected alternatives

- **Compare the Origin with the API's listening port instead of the Host header.**
  A container whose port is published on another host port (`127.0.0.1:9000:8420`) is reached as `localhost:9000`, so its own pages would be refused.
  The Host is the address the browser connected to, which is what the same-origin rule compares, and `local_host` already refuses a Host that is not loopback.
- **Treat `127.0.0.1`, `localhost` and `[::1]` on the same port as one origin.**
  Browsers treat them as different origins, and the dashboard's pages never call the API under another name.
  Another program can listen on `[::1]` on the same port while the API listens on `127.0.0.1`, so the name is part of the address.
- **Allow the development server through a setting or an environment variable.**
  A setting persists in `data/config.json`, and an environment variable can stay in a shell profile, so either could reach the installed dashboard that `imprint ui` starts.
  A launcher flag lasts as long as the development process and works only beside `--dev`.

## Consequences

- Every request that carries another Origin, which includes every browser request with a method other than GET or HEAD from a page on another port of this machine, gets 403 before any route runs and no CORS grant.
- The check does not cover requests without an Origin.
  A browser sends none on image loads, page navigations and other GETs that do not ask to read the answer, so those still reach GET routes, without a CORS grant; GET routes must therefore not change state.
- Developing the dashboard against a live API needs `--dev-origin` for the development server's origin, as [building](../building.md#dashboard-development) describes.
- The desktop app, the CLI, the browser extension, voice and Docker's published port work as before.
- This is a browser boundary, not authentication: a program that sends no Origin is checked by the peer and Host rules alone, and programs running as the same user remain outside the [threat model](../threat-model.md).

## Invalidation conditions

- If the dashboard's pages are ever served from another origin than the API outside development, for example a custom scheme in the desktop app, then that origin must be accepted by name in a new record.
- If dashboard development stops using a separate development server, then `--dev-origin` can be removed.
- If remote dashboard access becomes a supported use, then this loopback origin rule gives way to authentication, as [ADR 0024](0024-enforce-local-service-boundaries.md) says for the loopback boundary.

## Validation

`tests/test_http_security.py` covers the rule on the API through its ASGI app: `test_only_the_dashboards_own_origin_may_call_it` sends GETs, preflights and a workspace write from other loopback ports and from the same port under another loopback name, checks they get 403 without a CORS grant and that the write never runs, and checks that the dashboard at each loopback name and a client without an Origin still write.
`test_a_development_origin_is_allowed_only_when_named` and `test_launcher_names_development_origins_only_with_dev` cover `--dev-origin`, `test_own_origin_is_the_host_the_request_was_sent_to` covers `own_origin`, and the legacy graph server test now sends other loopback origins over a real socket.
The new API and legacy graph tests failed on the code before this change.
A launched API (`--dev --dev-origin http://localhost:3000`, on `127.0.0.1` and on `::1`) answered the same way over a real socket.
The full Python suite passed on Linux (WSL): 3,039 tests, 10 skipped.
The desktop app, the browser extension and a Next.js development server were not run live against the changed API.
