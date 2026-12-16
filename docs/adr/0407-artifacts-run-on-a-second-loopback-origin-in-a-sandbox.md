---
title: ADR 0407 — Artifacts run on a second loopback origin, in a sandbox
description: The dashboard server serves Artifact files on a second loopback port with a strict content security policy, and the dashboard shows them in a sandboxed frame that cannot reach Imprint's API.
---

- Status: Amended
- Date: 2026-12-12
- Amended by: [ADR 0487](0487-the-dashboard-draws-a-canvas-and-runs-the-screens-in-view.md) — a canvas's files may be framed by the Artifact origin too
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)

## Context

An Artifact page is HTML and JavaScript an agent wrote, so it is untrusted code.
The dashboard at `http://127.0.0.1:8420` can do whatever the person can: switch the Dispatcher on, delete memories, answer permission prompts.
Its only defences against other pages are a loopback check on the peer, Host and Origin (`reject_remote_origin` in `api.py`), the dashboard secret for the person's actions ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)), and `frame-ancestors 'self'`; it sets no other content security policy.
The dashboard renders no untrusted HTML today.
A page with several files links them relatively (`style.css`, `img/logo.png`), so it needs a real URL to resolve them against.
Pages agents write often load libraries and fonts from public CDNs, as Claude's artifacts do.

## Decision

The dashboard server also listens on a second loopback port, `artifacts.port` (default 8421), that serves only Artifact files and accepts loopback peers and loopback `Host` names only.
Every address there is `/<token>/<workspace>/<artifact>/<version id>/<path>`, where the token is drawn once per server process: only the dashboard, which reads it from its own API, and the pages it frames know the addresses.
That origin sets no cookies, serves no API, answers only `GET` and `HEAD`, and never sees the dashboard secret.

Every response there carries a content security policy:

- scripts, styles, fonts and images load from the Version's own folder and from cdnjs, jsDelivr, unpkg and Google Fonts (`imprint.artifacts.CDNS`); inline scripts and styles and `eval` are allowed, since agents write self-contained pages and the sandbox, not the script rules, keeps them in;
- `fetch`, XHR and WebSockets reach only the Version's own folder, so one Artifact cannot read another;
- forms submit nowhere, `base-uri` is none, and only the dashboard's origins (`127.0.0.1` and `localhost` on its port) may frame it;
- the `sandbox` directive with `allow-scripts allow-popups allow-popups-to-escape-sandbox` and without `allow-same-origin`, so the page runs at an opaque origin even when opened on its own, and its links open in a new, unsandboxed tab.

Because the page's origin is opaque, its requests for its own files are cross-origin, so responses allow any origin to read them (`Access-Control-Allow-Origin: *`); the token keeps other sites from knowing an address, and `Referrer-Policy: no-referrer` keeps it from reaching a CDN.

The dashboard shows an Artifact in an iframe from that origin with `sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"` and without `allow-same-origin`, `allow-forms` or `allow-top-navigation`.
The dashboard API refuses requests that come from the Artifact origin, including ones that carry `Origin: null` or `Sec-Fetch-Site: same-site`, and serves a Version's files only as plain text or downloads in a sandbox, never as a page.

A Version that is not a page is shown through a viewer page Imprint renders at its entry's address with `?view`, under the same policy: Markdown (with tables and strikethrough; raw HTML shown as text) and code are rendered on the server with markdown-it and Pygments, so they read offline; a Mermaid diagram, alone or fenced in Markdown, needs Mermaid from jsDelivr at a pinned version checked against its hash, and shows its source without it; an SVG or image is shown as an image, so an SVG runs no script.

## Rejected alternatives

- **Addresses without a token, readable by any origin.** Any site the person visits could then read an Artifact whose address it learned; without `Access-Control-Allow-Origin`, an Artifact could not fetch its own data.
- **An `srcdoc` frame inside the dashboard's own origin.** A sandboxed `srcdoc` has no URL to resolve a multi-file page's relative links against, and one missing `sandbox` flag would hand the page the dashboard's origin.
- **No network at all, with libraries vendored by Imprint.** Pages agents write name CDN URLs, as Claude's artifacts teach them to; a vendored set would break every page that names a library outside it.
- **Any network.** A page could send what it shows to any server, or beacon each time the person opens it.

## Consequences

Artifact pages work offline only with the libraries the browser has cached; the viewer says when a library failed to load.
CDNs and Google Fonts see the person's IP address when a page loads from them.
A second port can collide with another program; the setting moves it, and the dashboard shows when the port is taken. The origin binds over its last start's connections still closing (`SO_REUSEADDR`; `SO_EXCLUSIVEADDRUSE` on Windows, where the other would let a program take the port) and tries a port in use again every 2 seconds for four minutes, so a restart of the dashboard server right after Artifacts were viewed still shows them. In the container image the origin follows the dashboard's container mode: it listens on the container's interfaces, accepts Docker NAT peers, and the published `127.0.0.1:8421` is the boundary.

Every part of an address goes into the policy as it is, so the origin serves only workspace names, Artifact ids and Version ids in the forms a device draws, and sync takes a paired device's Versions only with ids and media types in those forms; a file a paired device has not finished sending is refused with 503 and a reason.
The desktop app's navigation rules must let the dashboard frame the Artifact origin, and must send that origin's links opened on their own to the browser.

## Invalidation conditions

- If browsers stop honouring the CSP `sandbox` directive or opaque origins for frames, reopen the isolation before showing pages.
- If agents' pages commonly need a CDN outside the list (three requests for the same host), add it to the list rather than opening the network.
- If the dashboard moves off loopback, such as for remote access, put the Artifact origin on a separate host name before that ships.

## Validation

- `tests/test_artifacts_origin.py` (20 tests, Linux, Python 3.12): a page served with the policy above, its own folder and the CDNs in each source list, `connect-src` its own folder alone, no `allow-same-origin`, no cookie, no referrer; peers, hosts and methods other than loopback reads refused; addresses without the token, by number or `latest`, climbing out of the Version or into another workspace refused; a pruned Version gone (410); Markdown, Mermaid, code and SVG through their viewer pages, raw HTML in Markdown shown as text; the origin serving on a real port and a taken port reported while the dashboard serves on; a restart right after serving a request binding the same port (it failed without `SO_REUSEADDR`), a port in use served once it is free and no retry after a stop; Docker's peers served in container mode with hosts still checked; ids outside the forms a device draws refused before the policy; a file still on its way refused with 503; an Artifact without a Version left out of the library; SVG served as text to compare; the library's list and filters, an Artifact's history, files as plain text and downloads, thumbnails; every person's action refused without the dashboard secret and done as the person with it; and every API route refusing the headers a browser sends for an Artifact page's requests, the secret notwithstanding.
- Mutations of the host check, `connect-src`, the referrer policy, the id-only address and the person's-action rule each failed the tests.
- `imprint doctor` reports the origin's port, or the reason it does not serve.
- Not run here: a real browser framing a page (the dashboard's Playwright test covers it with the Artifacts page), Windows and macOS.
