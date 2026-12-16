---
title: ADR 0409 — Each Artifact Version gets a thumbnail one device renders
description: The first device able to render a Version screenshots it with a headless Chrome or Edge, else the desktop app's offscreen window, and the thumbnail syncs with the Version.
---

- Status: Amended
- Date: 2026-12-12
- Amended by: [ADR 0487](0487-the-dashboard-draws-a-canvas-and-runs-the-screens-in-view.md) — a canvas's thumbnail is a still of its first page
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)

## Context

The owner wants a library with thumbnails, to find an Artifact by how it looks.
Imprint has no way to turn HTML into an image: no `capturePage` in the desktop app, no offscreen window, and Playwright only in the dashboard's tests.
It has Pillow for images, and the dashboard already finds an installed Chrome or Edge on each system to open its app window (`_launch_browser` in `api.py`).
Some devices run without a desktop session or a browser, such as a headless server that agents work on.

## Decision

Each Version gets one PNG thumbnail, 1280×800 CSS pixels rendered and scaled to 640×400.
The dashboard server of any device that holds a Version without a thumbnail renders it in the background, one at a time, in a worker thread it starts and stops with the Artifact origin (`imprint/artifacts/thumbnails.py`):

1. with an installed Chrome or Edge, headless, loading the Version from the Artifact origin ([ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md)) so its content security policy applies, with a time limit;
2. otherwise, while the desktop app runs, in a hidden offscreen window of the app with `capturePage`.

An image Version is scaled with Pillow, without a browser: contained and centred in 640×400 on a transparent background, shrunk but never enlarged; an image Pillow cannot read is captured through its viewer page instead. Pillow opens an image Version only as PNG, JPEG, GIF, WebP or AVIF, the formats an image Artifact may be, and a capture only as PNG, so bytes that another plugin claims, such as EPS, which would run Ghostscript, are refused; it shrinks an image before turning and converting it.
Documents, diagrams, SVG and code render through the same viewer pages as in the dashboard (the origin's `?view`), so they are captured like pages.
Every capture is scaled to 640×400 with Pillow too, so both renderers store the same kind of picture.
An agent may supply its own thumbnail when it publishes, such as a screenshot it already took, and it is used as given; so that it lands first, a Version waits 5 seconds after it is published before it is rendered, and is checked again just before its thumbnail is stored.
The thumbnail is a `thumbnail` event naming a file ([ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md)), recorded as Imprint's own, and syncs with the Version ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)); when two devices render the same Version, the earlier event wins on every device.
Until a thumbnail exists, the library card shows the title, Kind and the first lines of the Artifact's text.

Which Versions, in what order: every Version of every Workspace that has none, each Artifact's latest Version first, newest first, then the earlier ones, newest first; never a pruned Version, a deleted Artifact or a Version whose files have not all arrived from a paired device.
The worker looks every 5 seconds, reads the stores again only when one changed or a minute passed, and rests a second between two renders.

The browser is found as the app window's is, with Edge added and, on WSL, never a Windows browser, which could neither write its screenshot to a Linux path nor be killed with its children from Linux.
The setting `artifacts.thumbnail_browser` (`auto`, `off`, or the path of a Chromium browser) chooses another or none.
Each capture runs `--headless=new --hide-scrollbars --window-size=1280,800 --screenshot` with a 3 second virtual-time budget and a fresh temporary profile, in a process group of its own at low priority (`nice -n 10`, on Windows below normal), and is killed with everything it started after 30 seconds, or at once when the dashboard server stops. The page's policy limits what it fetches, not where it navigates, so the browser also gets a proxy that refuses everything, a loopback port held bound and never listening, which every request goes through except to the Version's own origin and the CDNs (`--proxy-bypass-list=<-loopback>;…`): a page that sends the browser to another local service, the dashboard or the network around it gets an error page captured, not that service.
The worker thread runs at a lower priority too on Linux, where a thread has one of its own; requests never wait for it.

A Version that fails is tried again after a minute, then after ten, and is left after its third failure for the life of the process. Any error rendering one Version counts as its failure, so one Version never holds up the others.
After three browser failures in a row, Versions go to the desktop app for half an hour.

The desktop app and the dashboard server talk through the dashboard API, as the person ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)): on a server it started, the app asks `POST /api/artifacts/thumbnails/claim` every 10 seconds or as the server says, gets the next Version's origin address held for it for a minute, captures it in an offscreen window without the app's preload, in an in-memory session of its own that grants no permission, downloads nothing and cannot navigate away or open windows, and sends the PNG to `POST /api/artifacts/thumbnails/<lease>`, or the reason to `…/<lease>/failed`.
While the server renders with a browser of its own, it answers with nothing to do and asks the app to wait five minutes.
`GET /api/artifacts/thumbnails` and `imprint doctor` say what renders thumbnails on the device.

## Rejected alternatives

- **Capturing in the person's browser, with a script in the Artifact's frame drawing its page onto a canvas.** Images and fonts from CDNs taint the canvas, and the dashboard would have to load every Artifact to draw its card.
- **Only the desktop app renders.** A device without the desktop app running, such as a headless server, would never make thumbnails for what its agents publish.
- **Only thumbnails agents supply.** Most agents cannot take a screenshot, and the person's library would be mostly blank cards.
- **The desktop app sends captures to an endpoint any loopback process may call.** Any agent could then put a picture on any Version; claim and delivery act for the person, so only the app that holds the secret does it, and a delivery must name a lease the server gave out.
- **Driving the browser through the DevTools protocol.** It gives finer control of when to capture, but needs a WebSocket client and the browser's debugging port; the screenshot flag with a virtual-time budget captured pages, CDN libraries and Mermaid diagrams as they look once loaded (Validation).

## Consequences

A headless browser start costs a second or two and some memory per thumbnail, in the background.
A device without Chrome, Edge or the desktop app still shows thumbnails another device made.
A page that changes after load (animations, data it loads) is captured as it looks after the time limit.
Headless Chrome renders in the light colour scheme; the desktop app's window follows the app's theme, so a viewer page may be captured dark there.
On Linux, a Chromium installed as a snap cannot write its screenshot to the system's temporary folder; name another browser with the setting.
A Version that failed three times waits for the next start of the dashboard server.

## Invalidation conditions

- If Chrome and Edge drop the headless `--screenshot` mode, render with the desktop app or a pinned headless browser instead.
- If thumbnails miss for many Versions (a third without one after a day), add a bundled renderer.

## Validation

- `tests/test_artifacts_thumbnails.py` (31 tests, Linux under WSL2, Python 3.12): which Versions wait and in what order across workspaces, and that thumbnailed, pruned, deleted and incomplete ones are left; Pillow's scaling of captures, other shapes and data it cannot read; images scaled without a browser and stored as Imprint's; pages captured from the origin and documents through `?view`; an image Pillow cannot read captured instead; failures waiting a minute, then ten, then left, and tried again by a new process; three browser failures in a row handing Versions to the desktop app for half an hour; an agent's thumbnail that lands first kept, with one `thumbnail` event; the 5-second wait for it; nothing captured while the origin does not serve; stores read again only when changed or after a minute; only PNG, JPEG, GIF, WebP and AVIF opened (EPS never reaching its plugin, BMP refused) and captures only as PNG; a turned photo shrunk first still filling its height; an unexpected error counted as that Version's failure while an older one gets its thumbnail; with the real browser, a page that navigates to another loopback server leaves it unreached and uncaptured (the server was reached and captured before the proxy); the browser candidates, the setting's four forms and `imprint doctor`'s check; a browser that hangs killed after its time limit with the process it started, a browser killed when the worker stops, and one that exits without a screenshot reported with its last log line; the desktop app's claim, its lease, delivery of a 2560×1600 capture, refusal without the dashboard secret or from an Artifact page, a failure, a bad capture and an expired lease each counted, no work offered while the server has a browser, and images left to Pillow; the worker thread's start and stop, and the dashboard server starting and stopping it.
- Its real-browser test ran with Chrome for Testing 156.0.8078.4 in `--headless=new` (Playwright's `chromium-1248`) and again with its `chrome-headless-shell`: a page whose stylesheet and script come from its own Version, a Markdown document and an image, served by the origin on a real port; the page's script ran in the sandbox.
- By hand with the same Chrome: a page loading Chart.js from jsDelivr with a 1.5 s animation, a Markdown document with a table and code, a Mermaid diagram (loaded from jsDelivr against its hash), an SVG and a Python file each got the thumbnail they look like.
- `ui-electron/thumbnails.test.js` (7 tests) and three new tests in `ui-electron/main.test.js` (Node 22): jobs only on `127.0.0.1` and never on the dashboard's origin, requests carrying the secret, the offscreen window's options, session and navigation rules and its removal, time limits, the claim loop, failure reports and waits; the dashboard's frames left unchecked while the Artifact origin's pages opened on their own go to the browser, from the dashboard and the Agents window; claims only with the secret of a server the app started.
- Real Electron 45.0.0 on Linux (WSLg): `ui-electron/smoke-thumbnails.mjs` captured a page served under the origin's sandbox policy offscreen at 1280×800 after its script fetched its own data, and left no window; and the app's module claimed and captured a page and a document from a real dashboard server (`python -m imprint.api` with `artifacts.thumbnail_browser` off), which stored both thumbnails.
- Not run: Windows and macOS, with either renderer; Edge; the desktop app's `main.js` against a real server.
