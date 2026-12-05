---
title: ADR 0359 — No page of another origin may frame the dashboard
description: Every response of the dashboard API and of the legacy graph server carries Content-Security-Policy frame-ancestors 'self' and X-Frame-Options SAMEORIGIN, so browsers show the dashboard only as its own page or inside a page of its own origin.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) (browser requests only from the dashboard's own origin), [ADR 0024](0024-enforce-local-service-boundaries.md) (loopback peers and Host), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) and [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (the person's actions need the per-launch secret), [API](../api.md), [threat model](../threat-model.md)

## Context

[ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) lets a page call the dashboard API only from the dashboard's own origin, and the person's actions need the per-launch secret the dashboard's pages hold.
Both rules hold for a dashboard page wherever it is shown, because a page in a frame keeps its own origin.
Neither the API nor the static dashboard it serves told browsers where the dashboard may be shown: no response carried `Content-Security-Policy: frame-ancestors` or `X-Frame-Options`, so any page could show the dashboard inside a frame of its own.
The person acts on the dashboard by clicking, and a click is meant for the dashboard the person sees.

Nothing Imprint ships shows the dashboard inside another page.
The desktop app loads each window from the dashboard's own origin as the window's top-level page (`ui-electron/main.js`), the browser extension calls its own routes and embeds no dashboard page, and the one frame in the repository is a desktop smoke test that frames `/voice/` from a dashboard page of the same origin (`ui-electron/smoke-microphone.mjs`).

## Decision

**Every dashboard response tells browsers that only the dashboard's own origin may frame it.**
The API wraps its whole application, the static dashboard and every other middleware included, in `http_security.NoFraming`, an ASGI middleware that adds `Content-Security-Policy: frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN` to each HTTP response.
It is added last, so it is the outermost middleware and refusals from the origin, Host and secret checks carry the headers too.
The server also runs the app wrapped in it, so the error page Starlette writes for an unhandled exception, outside the app's own middleware, carries them as well.
A response that already has a Content Security Policy keeps it and gains `frame-ancestors 'self'` when it names no `frame-ancestors`; a response that already says where it may be framed keeps that.

**The legacy graph server does the same.**
`python -m imprint.cli_viz` sends both headers on every response, its refusals included.

**Frames of the dashboard's own origin keep working.**
`'self'` and `SAMEORIGIN` allow a dashboard page to frame another dashboard page, as the microphone smoke test does with `/voice/`.

## Rejected alternatives

- **`frame-ancestors 'none'` and `X-Frame-Options: DENY`.**
  Nothing in the dashboard frames itself today, but the microphone smoke test frames `/voice/` from the dashboard's own origin to check the voice page inside a frame, and a same-origin frame gives no other page a way in.
- **Set the headers only on HTML pages.**
  The API also serves JSON, audio and downloads, which a browser can show in a frame too, and choosing by content type would miss a page served under another type.
  Two short headers on every response cost nothing measurable.
- **A Content Security Policy for the whole dashboard (scripts, styles, connections).**
  That is a larger change to the static Next.js export and the desktop app, which would need its own record and testing; framing is the boundary that was missing.

## Consequences

- A browser refuses to show any dashboard page, API answer or refusal inside a page of another origin, including a page on another port of this machine.
- The desktop app, the browser extension, voice, wake and the CLI work as before; none of them frames the dashboard from another origin.
- A dashboard development server on another port (`--dev-origin`, [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)) calls the API but does not frame it, so it is unaffected.
- A middleware added to the app after `NoFraming` would sit outside it; a test checks that `NoFraming` stays the outermost.

## Invalidation conditions

- If a page of another origin must show the dashboard in a frame, for example a desktop window served from a custom scheme, then that origin must be named in `frame-ancestors` (and `X-Frame-Options` dropped for it) in a new record.
- If the dashboard gains a full Content Security Policy, then `frame-ancestors 'self'` belongs in it and this middleware joins it rather than adding its own header.

## Validation

`tests/test_http_security.py` checks the headers on the API through its ASGI app.
`test_no_page_of_another_origin_may_frame_the_dashboard` covers an API route, a 404 at `/` (the tests serve no static dashboard), and refusals for another Origin, a remote peer and a foreign Host.
`test_framing_is_refused_outside_every_other_middleware_and_error` checks that `NoFraming` is the outermost middleware, that the secret check's refusal carries the headers, and that the server runs the app wrapped in it.
`test_the_dashboards_pages_are_never_framed_by_another_origin` serves a static page through `NoFraming`.
`test_a_policy_of_its_own_keeps_its_rules_and_gains_the_framing_rule` covers responses that already carry a policy.
The legacy graph server test checks both headers on its page and on a refusal over a real socket.
The API and legacy graph tests failed on the code before this change.
The desktop app was not run live against the changed API.
