---
title: ADR 0409 — Each Artifact Version gets a thumbnail one device renders
description: The first device able to render a Version screenshots it with a headless Chrome or Edge, else the desktop app's offscreen window, and the thumbnail syncs with the Version.
---

- Status: Proposed
- Date: 2026-12-12
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)

## Context

The owner wants a library with thumbnails, to find an Artifact by how it looks.
Imprint has no way to turn HTML into an image: no `capturePage` in the desktop app, no offscreen window, and Playwright only in the dashboard's tests.
It has Pillow and pypdfium2 for images and PDF pages, and the dashboard already finds an installed Chrome or Edge on each system to open its app window (`_launch_browser` in `api.py`).
Some devices run without a desktop session or a browser, such as a headless server that agents work on.

## Decision

Each Version gets one PNG thumbnail, 1280×800 CSS pixels rendered and scaled to 640×400.
The dashboard server of any device that holds a Version without a thumbnail renders it in the background, one at a time:

1. with an installed Chrome or Edge, headless, loading the Version from the Artifact origin ([ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md)) so its content security policy applies, with a time limit;
2. otherwise, while the desktop app runs, in a hidden offscreen window of the app with `capturePage`.

An image is scaled with Pillow and a PDF's first page drawn with pypdfium2, without a browser.
Documents, diagrams and code render through the same viewer pages as in the dashboard, so they are captured like pages.
An agent may supply its own thumbnail when it publishes, such as a screenshot it already took.
The thumbnail is a `thumbnail` event naming a file ([ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md)) and syncs with the Version ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)); when two devices render the same Version, the earlier event wins on every device.
Until a thumbnail exists, the library card shows the title, Kind and the first lines of the Artifact's text.

## Rejected alternatives

- **Capturing in the person's browser, with a script in the Artifact's frame drawing its page onto a canvas.** Images and fonts from CDNs taint the canvas, and the dashboard would have to load every Artifact to draw its card.
- **Only the desktop app renders.** A device without the desktop app running, such as a headless server, would never make thumbnails for what its agents publish.
- **Only thumbnails agents supply.** Most agents cannot take a screenshot, and the person's library would be mostly blank cards.

## Consequences

A headless browser start costs a second or two and some memory per thumbnail, in the background.
A device without Chrome, Edge or the desktop app still shows thumbnails another device made.
A page that changes after load (animations, data it loads) is captured as it looks after the time limit.

## Invalidation conditions

- If Chrome and Edge drop the headless `--screenshot` mode, render with the desktop app or a pinned headless browser instead.
- If thumbnails miss for many Versions (a third without one after a day), add a bundled renderer.

## Validation

Nothing is implemented yet; this records the design agreed on 2026-12-12.
