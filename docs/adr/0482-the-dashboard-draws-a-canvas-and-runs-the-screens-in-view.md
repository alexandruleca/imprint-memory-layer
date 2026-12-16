---
title: ADR 0482 — The dashboard draws a canvas and runs the screens in view
description: The dashboard draws a canvas's board itself beside a list of its pages and screens, gives each screen a sandboxed frame of its own, and runs only the screens in or near the view.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: The dashboard's Artifacts page and the thumbnail; Comments on a screen, Public links and Presentations of a canvas are not covered
- Amends:
  - [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) — a canvas's files may also be framed by the Artifact origin, for the still its thumbnail is taken from
  - [ADR 0409](0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md) — a canvas's thumbnail is a still of its first page, with no script running
- Related: [ADR 0470](0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md) (the format, unchanged), [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) (a deck is drawn inside its frame instead), [how a canvas is used](../artifacts.md#looking-at-a-canvas)

## Context

[ADR 0470](0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md) stores a canvas and left showing it open.
A design can hold dozens of screens, each a live page that an agent wrote.
Running all of them at once is heavy, and none may reach the dashboard or another screen.
T-59vka asks that 40 screens open to a usable view in under 3 seconds and that panning stays smooth.

Three layouts were built as screenshots on a real board (Artifact A-bey5g, branch `proto/canvas-layouts`).
Alex picked the second one on 2026-12-16: the list of pages and screens beside the board.

## Decision

**The dashboard draws the board.**
Positions, titles and notes are data that it reads from `board.json` and writes as text.
Only the screens are agents' code.
A board it cannot read is shown as source.

**Each screen is a frame of its own on the Artifact origin**, under the sandbox a page has, without `allow-same-origin`.
Every frame therefore has an opaque origin, and two screens of one canvas cannot read each other.

**A screen runs while it is within 200 pixels of the view and drawn at least 40 pixels wide.**
It stops once it is more than 400 pixels away, so the edge of the view does not flicker.
A stopped screen has no frame at all and loads afresh when it returns.

**Screens on the board take no input.**
The board keeps the mouse, the touches and the keys for moving around.
A screen opened alone, at its real size, takes them all.

**The dashboard takes the keyboard focus back from a screen on the board.**
A script can focus its own page even in a frame that is `inert` or hidden, and the board's keys then stop working.
The board notices when its window loses focus, and checks every 250 ms.

**The thumbnail is a still of the first page.**
The Artifact origin serves it at the board's address with `?view`, for the renderer of [ADR 0409](0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md).
It holds the first page's screens in sandboxed frames, and its policy allows no script.

## Rejected alternatives

- **The board alone, without a list (layout A).** It shows the least around the design. Alex chose the list, which names every page and screen and leads to each in one click.
- **One screen at a time with a small map (layout C).** It hides how the screens relate, which is what a canvas is for.
- **A viewer page of Istaryo's on the Artifact origin that draws the board, as for a Demo.** The list, the Version switch, full screen and later the editing of positions belong to the dashboard, so each would need messages to and from that page. It would isolate nothing more: the screens need frames of their own either way.
- **Run every screen all the time.** With this rule switched off, the test that a distant screen stops fails. Every script and timer of a large design would keep running unseen.
- **Keep the focus away from screens with `inert`, `display: none` or the `focus-without-user-activation` policy.** Each was tried in Chromium 156, and a screen's script took the focus in all three.

## Consequences

- A screen that stops loses what was typed or clicked in it. The same holds for a screen opened alone once it closes.
- With every screen of a page in view and wide enough, all of them run.
- A screen that grabs the focus constantly can still cost some key presses on the board.
- A screen can send `postMessage` to a sibling frame, as any framed page can. It is heard only by a screen whose own script listens, and the dashboard ignores it.
- A Public link to a canvas still shows the JSON source, and a canvas takes Comments on the whole Artifact only. T-vd7q4 covers both.

## Invalidation conditions

- If a browser lets a frame without `allow-same-origin` read another frame of the same site, then screens need separate hosts before a canvas runs again.
- If boards of 40 screens drop below 30 frames a second while panning on a supported computer with a GPU, then replace distant or small screens with stills.
- If browsers keep the focus out of `inert` frames, then remove the periodic check.
- If people need a screen's state to outlive a pan, then keep recently used screens running up to a limit.

## Validation

- `imprint/ui/tests/artifact-canvas.spec.ts` covers mouse, trackpad, touch and keyboard, pages, opening a screen and going back, isolation, stopping, a new Version, an unreadable board and full screen, at 1440 x 900 and 390 pixels wide, in light and dark, in Chromium with a mocked API. The isolation and stopping tests fail when `allow-same-origin` is added or distant screens keep running.
- `tests/test_artifacts_canvas.py` checks the still's headers and content, and `tests/test_artifacts_thumbnails.py` renders one in a real browser.
- 40 screens of 1280 x 800, each with 30 cards, a timer and an animation, were measured on Northrend from the real Artifact origin, with a mocked API, in headless Chrome 159 on Windows with an AMD Radeon 8060S, three runs. The computer was also running other sessions' builds and tests, at a load of 6 to 14.
  - The board was drawn in 1.6 to 2.2 seconds. All 40 screens and 12 list previews had loaded after 3.9 to 6.1 seconds. An earlier build of the same day, at a similar load, took 0.7 to 0.9 and 2.3 to 3.0 seconds.
  - Panning kept a median frame interval of 16.7 ms and a 95th percentile of 16.8 to 16.9 ms, both with all 40 running and at 100%, where 8 ran. The longest interval was 17 ms at 100%; with all 40 running it was 33 ms in two runs and 1.4 seconds once.
  - Chromium in WSL, drawing in software, had a 95th percentile of 33 to 50 ms with all 40 running and 16.8 ms at 100%, on the earlier build.
- Not tested: Safari, where a trackpad pinch sends other events, and Firefox.
