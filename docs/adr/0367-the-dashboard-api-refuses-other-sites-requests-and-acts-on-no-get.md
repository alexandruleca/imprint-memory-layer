---
title: ADR 0367 — The dashboard API refuses other sites' requests and acts on no GET
description: The dashboard API refuses every request a browser marks with a Sec-Fetch-Site other than same-origin or none, with or without an Origin, but for a named development origin, the browser extension on the capture API and links that open a dashboard page; and what a GET used to start runs only as a POST, the export download with the dashboard secret.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) — the list of routes that require the per-launch secret: the export download
  - [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) — requests without an Origin: a browser's Sec-Fetch-Site now decides them
  - [ADR 0053](0053-connect-clients-without-touching-the-runtime.md) — its `GET /api/wsl`: the WSL probe is a POST
  - [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — when the clients are checked: the strip asks for a check when it opens only on a page that holds the secret
- Related: [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (the per-launch secret), [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) (a page without the secret only reads), [ADR 0185](0185-local-chrome-capture.md) and [ADR 0188](0188-browser-dashboard-handoff.md) (the browser extension's routes and its links into the dashboard), [ADR 0359](0359-no-page-of-another-origin-may-frame-the-dashboard.md) (no page of another origin may frame the dashboard), [ADR 0024](0024-enforce-local-service-boundaries.md) (loopback peer and Host, unchanged), [API](../api.md), [threat model](../threat-model.md)

## Context

[ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) refuses every request that carries another Origin than the dashboard's own, and states its gap: a browser sends some GETs without an Origin, so they reach GET routes, and GET routes must therefore not change state.
Three GET routes on dev at 7f19b62c did work beyond reading:

- `GET /api/sync/export/download` built a bundle of the whole active workspace on every request and streamed it (`_zipped_export` in `imprint/api.py`).
  [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) put the per-launch secret on every sync POST, `POST /api/sync/export` among them, but not on this GET.
- `GET /api/wsl` ran `imprint wsl list --json`, which can start a stopped WSL distribution.
- `GET /api/tasks/dispatch?refresh=true` checked the Dispatcher's clients again, which runs each client's program ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).

Browsers also tell a server where a request comes from without an Origin: Fetch Metadata's `Sec-Fetch-Site` is `same-origin`, `same-site`, `cross-site` or `none` (a request the person started, such as a typed address or a bookmark) on every request, navigations, subresources and WebSocket handshakes included.
Chromium-based browsers, and so the desktop app's Electron, send it from version 76, Firefox from 90 and Safari from 16.4.
Clients other than browsers (the CLI, `curl`, the desktop app's main process through Node's `http`) send none.

Three callers of the dashboard reach it from another site:

- The development server that `--dev-origin` names ([ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)) serves the pages on another port, which a browser marks `same-site` (`127.0.0.1:3000`) or `cross-site` (`localhost:3000`).
- The browser extension calls the capture API under `/api/browser/` from its own origin (`chrome-extension://…`, `moz-extension://…`), which is another site; its own boundary checks that origin against the extension ID and the pairing ([ADR 0185](0185-local-chrome-capture.md)), and every request of its client (`extensions/chrome/client.js`) names the extension in `X-Imprint-Extension-Id`.
- A link elsewhere opens a dashboard page as a top-level navigation, such as the extension's handoff of a search or a recording to the dashboard ([ADR 0188](0188-browser-dashboard-handoff.md)).

Measured on 2026-12-05 with Playwright's Chromium 156 and the packaged extension against a server that recorded the headers: the extension's status, capture and job requests, from its pages and its service worker, carried `Sec-Fetch-Site: none` (with its Origin on POSTs); a tab it opened with `chrome.tabs.create` arrived as `none`; a link on its page arrived as a `cross-site` top-level navigation.
Firefox was not measured.

## Decision

**A request a browser marks as from another site reaches no route.**
`reject_remote_origin` refuses with 403, after the loopback peer and Host checks and before any route, CORS or the capture API's boundary, every request whose `Sec-Fetch-Site` is present and is neither `same-origin` nor `none`: `cross-site` and `same-site`, and any value a browser might add.
It does so with or without an Origin.
Requests without the header are judged by the other checks, as before.
Three exceptions are checked by what they carry:

- a request whose Origin is a development origin `--dev-origin` names;
- under `/api/browser/`, a request that names an extension, by `X-Imprint-Extension-Id` or by an extension's Origin; the capture API's boundary then checks it as before.
  A browser gives a page neither an extension's Origin nor that header without a preflight, which this rule refuses;
- a top-level navigation (`Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest: document`, GET or HEAD) to a dashboard page, never to an address under `/api/`.
  Frames, subresources and every other method stay refused.

The voice and wake WebSockets, which the API's HTTP middleware does not see, check `Sec-Fetch-Site` themselves beside their exact Origin (`voice_api.check_socket`).
The legacy graph server (`python -m imprint.cli_viz`) refuses the same requests and admits the same navigations.

**No GET acts or exports.**
What those GETs started runs only as a POST, which a browser sends from another page only with that page's Origin, and so never past [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)'s rule:

- `POST /api/sync/export/download` makes and streams the export, and it needs the per-launch secret: it joins [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)'s list, since it hands over the whole workspace.
  The dashboard fetches it with the secret and saves the answer from a blob.
- `POST /api/wsl` probes the WSL distributions.
  It needs no secret: listing acts for nobody, and enrolling and removing stay the queued `wsl` commands that need it.
- `POST /api/tasks/dispatch/refresh` checks the clients again and answers with the strip's status.
  As every write under `/api/tasks`, it needs the secret; `GET /api/tasks/dispatch` ignores `refresh` and answers from the last check, which it runs again only when that is over an hour old, as the server does anyway.
  The strip asks for the check when it opens only on a page that holds the secret.

## Rejected alternatives

- **Keep the export a GET and require the secret in its address.**
  The secret travels only in the URL fragment, which browsers never send ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)); in a query string it would reach the history and logs.
  The dashboard already downloaded the export with `fetch` and a blob (`imprint/ui/src/lib/sync-api.ts`), so a POST with the header changes only its request.
- **Refuse only `cross-site`.**
  A page on another port of `127.0.0.1` is `same-site`, and [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) already counts it as another origin.
  An allow-list of `same-origin` and `none` also refuses a value no browser sends today.
- **Leave `/api/browser/` to its own boundary, after this check, as a whole.**
  That boundary refuses pages' writes and preflights by their Origin, but would leave pages' requests without an Origin to its read routes judged by Host alone.
  Exempting only requests that name an extension keeps the rule on every route; the boundary still checks what the exemption lets through.
- **Apply the rule to the capture API without an exception.**
  Chromium marked the extension's requests `none`, but Firefox was not measured, and an extension's origin is another site to the browser; a browser that marks them `cross-site` would lose capture.
- **Refuse every request from another site, navigations included.**
  A link from elsewhere arrives as a `cross-site` navigation (measured above for a link on the extension's page), and refusing it would leave the person a JSON error instead of the dashboard.
  A page that opens is the dashboard itself, whose own requests are `same-origin`; API addresses and frames stay refused.
- **Require the secret to probe WSL.**
  Listing distributions acts for nobody, an agent can run `imprint wsl list` itself, and [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) keeps the secret for what acts for the person.

## Consequences

- In browsers that send Fetch Metadata, a page of another site reaches no route of the dashboard API, the capture API or the legacy graph server, with or without an Origin, and opens the dashboard only as a top-level page.
  In a browser that sends none, [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)'s Origin rule and the rule that no GET acts or exports remain.
- The export needs the secret: a page opened without it says it can only read ([ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md)).
  A script that fetched the export with a GET gets 405, or 404 where the static dashboard is mounted; the Postman collection shows the POST.
- `GET /api/wsl` answers 405, and `GET /api/tasks/dispatch?refresh=true` no longer checks the clients.
  A page that can only read shows the strip from the server's last check, which still runs every hour ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).
- Under dashboard development, the development server's own fetches carry its Origin and keep working; what its pages load without an Origin, such as a recording's player or a download link, is refused, so try those on the built dashboard ([building](../building.md#dashboard-development)).
- The desktop app loads every window from the dashboard's own origin and calls the API from its main process without the header, so it is unaffected.
- `GET /api/agents/hosted/models` ignores `refresh` too: the models a client offers are asked at most once an hour for each place a session would run.
- Known gaps:
  - `GET /api/update?refresh=true` still repeats the release check; it refreshes a cached answer and changes nothing else.
  - `GET /api/tasks/dispatch` and `GET /api/agents/hosted/models` run a client's program when their hourly answer has expired. For a project in WSL that can start its stopped distribution, at most once an hour.

## Invalidation conditions

- If a supported browser stops sending `Sec-Fetch-Site`, then this rule no longer covers it, and every GET route must be checked again against the rule that no GET acts or exports.
- If the dashboard's pages are ever served from another origin than the API outside development, for example a custom scheme in the desktop app, then their requests are another site's and must be accepted by name in a new record, as [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) says for its Origin rule.
- If the browser extension ever sends a request to the capture API without `X-Imprint-Extension-Id` or its own Origin, then its exemption must name what it sends instead.
- If remote dashboard access becomes a supported use, then this browser boundary gives way to authentication, as [ADR 0024](0024-enforce-local-service-boundaries.md) says for the loopback boundary.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_http_security.py`: `test_requests_a_browser_marks_as_from_another_site_are_refused` sends `cross-site`, `same-site`, a capitalised and an unknown value, with and without the dashboard's own Origin, to reads, `/docs`, preflights and a workspace write, and checks 403 with nothing written, while `same-origin`, `none` and no header still read and write.
  `test_a_link_from_another_site_opens_a_page_but_no_api_route` and `test_the_named_development_origin_is_not_refused_as_another_site` cover the navigation and development exceptions; the legacy graph server's test sends the same values over a real socket.
- `tests/test_browser_capture.py`: `test_the_extension_reaches_the_capture_api_whatever_site_its_browser_names` checks that the extension's status, capture, job, preflight and paired requests marked `cross-site`, `same-site` or `none` still pass, and that a page's requests to the same routes get 403 with nothing queued.
- `tests/test_dashboard_auth.py`: `test_the_export_runs_only_as_a_post_that_carries_the_dashboard_secret` checks that a GET makes no export, a POST without or with a wrong secret gets 403, and a POST with the secret streams the bundle and removes it; the route list test includes the export.
- `tests/test_commands_catalog.py` (`test_probing_runs_only_as_a_post`), `tests/test_dispatch_api.py` (`test_only_the_persons_post_checks_the_clients_again`) and `tests/test_voice.py` (`test_websocket_refuses_what_a_browser_marks_as_from_another_site`) cover the WSL probe, the clients' check and the voice socket.
- Each of these tests failed on origin/dev at b2c3e08f and again at ea0dc4ba, without this change.
- The dashboard's Playwright tests: the sync page downloads the export from a POST that carries the secret and says it can only read when refused; the WSL section probes with a POST; the Dispatcher strip checks the clients with a POST on a page that holds the secret and only reads on a page that does not.
  These six tests failed against the dashboard built from origin/dev at b2c3e08f.
- The Chromium measurement in the context: a scratch script loaded the packaged extension into Playwright's Chromium 156 and recorded the headers of its requests and of the tabs it opened.
- The full Python suite on the branch rebased onto ea0dc4ba: `Ran 3089 tests in 2 workers in 9.9 min; failures=0 errors=0 skipped=10`.
- The dashboard: `tsc --noEmit`, `npm run lint` and `npm run build` pass, and the Playwright sync, WSL profiles, board, person-acting, agents, live, mend, settings, simple pages and Needs-you specs pass against the build (145 tests).

Not verified: Firefox's `Sec-Fetch-Site` on the extension's requests, the desktop app, and a Next.js development server against the changed API.
