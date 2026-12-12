---
title: ADR 0407 — Artifacts run on a second loopback origin, in a sandbox
description: The dashboard server serves Artifact files on a second loopback port with a strict content security policy, and the dashboard shows them in a sandboxed frame that cannot reach Imprint's API.
---

- Status: Proposed
- Date: 2026-12-12
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)

## Context

An Artifact page is HTML and JavaScript an agent wrote, so it is untrusted code.
The dashboard at `http://127.0.0.1:8420` can do whatever the person can: switch the Dispatcher on, delete memories, answer permission prompts.
Its only defences against other pages are a loopback check on the peer, Host and Origin (`reject_remote_origin` in `api.py`), the dashboard secret for the person's actions ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)), and `frame-ancestors 'self'`; it sets no other content security policy.
The dashboard renders no untrusted HTML today.
A page with several files links them relatively (`style.css`, `img/logo.png`), so it needs a real URL to resolve them against.
Pages agents write often load libraries and fonts from public CDNs, as Claude's artifacts do.

## Decision

The dashboard server also listens on a second loopback port, `artifacts.port` (default 8421), that serves only Artifact files, at `/<artifact>/<version>/<path>`, and accepts loopback peers only.
That origin sets no cookies, serves no API and never sees the dashboard secret.

Every response there carries a content security policy:

- scripts, styles, fonts and images load from the Artifact's own files and from cdnjs, jsDelivr, unpkg and Google Fonts;
- `fetch`, XHR and WebSockets reach only the Artifact's own files;
- forms submit nowhere, `base-uri` is none, and only the dashboard's origin may frame it;
- the `sandbox` directive without `allow-same-origin`, so the page runs at an opaque origin even when opened on its own.

The dashboard shows an Artifact in an iframe from that origin with `sandbox="allow-scripts allow-popups-to-escape-sandbox"` and without `allow-same-origin`, `allow-forms` or `allow-top-navigation`.
The dashboard API refuses requests that come from the Artifact origin, including ones that carry `Origin: null` or `Sec-Fetch-Site: same-site`.
Markdown, Mermaid and code are rendered inside the same origin by viewer pages Imprint ships, so every Kind runs under the same rules.

## Rejected alternatives

- **An `srcdoc` frame inside the dashboard's own origin.** A sandboxed `srcdoc` has no URL to resolve a multi-file page's relative links against, and one missing `sandbox` flag would hand the page the dashboard's origin.
- **No network at all, with libraries vendored by Imprint.** Pages agents write name CDN URLs, as Claude's artifacts teach them to; a vendored set would break every page that names a library outside it.
- **Any network.** A page could send what it shows to any server, or beacon each time the person opens it.

## Consequences

Artifact pages work offline only with the libraries the browser has cached; the viewer says when a library failed to load.
CDNs and Google Fonts see the person's IP address when a page loads from them.
A second port can collide with another program; the setting moves it, and the dashboard shows when the port is taken.
The desktop app's navigation rules must let the dashboard frame the Artifact origin, and must send that origin's links opened on their own to the browser.

## Invalidation conditions

- If browsers stop honouring the CSP `sandbox` directive or opaque origins for frames, reopen the isolation before showing pages.
- If agents' pages commonly need a CDN outside the list (three requests for the same host), add it to the list rather than opening the network.
- If the dashboard moves off loopback, such as for remote access, put the Artifact origin on a separate host name before that ships.

## Validation

Nothing is implemented yet; this records the design agreed on 2026-12-12.
