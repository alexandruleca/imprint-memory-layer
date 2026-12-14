---
title: ADR 0427 — An Artifact's full screen is the dashboard's to ask for, and falls back to the window
description: The dashboard asks for full screen on the box that holds an Artifact's frame, which the desktop app grants to the dashboard and Agents windows' own page and never to a frame inside it; when the browser refuses, has no full screen or leaves the request unanswered for 0.7 seconds, the box fills the window instead, and the frame, its overlay and the presenter's bar stay together in either.
---

- Status: Amended
- Date: 2026-12-13
- Amended by: [ADR 0428](0428-an-artifacts-full-screen-takes-clicks-offers-present-and-ends-with-a-presentation.md) — the browser's own full screen goes to the page holding the Artifact, with the box covering it, the window's drag areas stand down in full screen, the full screen bar offers Present with dialogs and toasts shown inside, and a Presentation that ran leaves full screen when it ends
- Related: [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) (the Artifact origin and its sandbox), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations), [ADR 0425](0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md) (visitors' pointers drawn over the frame), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (the Agents window), [Artifacts](../artifacts.md#the-artifacts-page)

## Context

The Artifacts page had a full screen button on the frame that did nothing in the desktop app and nothing on an iPhone.
Found on 2026-12-13 for Task T-dvyaw:

- The desktop app's session permission handlers (`ui-electron/main.js`) granted microphone, display capture and clipboard writes, and refused every other permission.
  Chromium asks the session for `fullscreen` before an element may go full screen, and the refusal left the page's `requestFullscreen()` promise pending rather than rejected, so the button neither worked nor failed.
- iPhone Safari has no element full screen (`requestFullscreen` is missing), and the button called it without a fallback.
- The box that went full screen held only the frame: the presence layer ([ADR 0425](0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md)) is positioned from the frame's offsets inside that box, and the presenter's bar sat outside it.

## Decision

The dashboard asks for full screen on the box that holds an Artifact's frame, with the frame's overlay (visitors' pointers) and the presenter's bar inside it, for every Kind.

- The desktop app grants `fullscreen`, at request and at check, only to the dashboard's own document in the dashboard and Agents windows: their main frame, on the dashboard's origin, asking for the dashboard's origin.
  A frame inside the dashboard, such as an Artifact on the Artifact origin, is still refused, and so is Echo's window and a page the window navigated to elsewhere.
- When the request is refused, `requestFullscreen` is missing, or the request has not settled after 0.7 seconds (`FULLSCREEN_SETTLE_MS`), the box becomes a fixed overlay that fills the window above the dashboard's frame and below dialogs.
- Either way a bar over the Artifact's top, below the presenter's bar so it covers none of its tools, names it and has **Exit full screen**; Escape leaves the overlay unless Comment mode, a Presentation's tool, a menu or a dialog takes it first (in the browser's own full screen the browser takes Escape), and the focus goes back to the control that asked once the browser has left full screen.

## Rejected alternatives

- **Granting `fullscreen` to every request in the desktop app.**
  The Artifact's frame has no `allow="fullscreen"` except a Demo's player, so its own requests fail anyway, but a blanket grant would let any page the windows navigate to go full screen; the dashboard's own document is the only one that needs it.
- **Only fixing the desktop app.**
  iPhone Safari has no element full screen, and a browser may refuse or never answer for reasons of its own (a policy, an embedding), so the page still needs a way to fill the window without the API.

## Consequences

- Full screen works in the desktop app's dashboard and Agents windows and in every browser, and on an iPhone the Artifact fills the window.
- Visitors' pointers and the presenter's bar stay over the Artifact while it fills the screen, since they live in the box that goes full screen.
- Dialogs, menus and toasts are portaled to the end of the page: in the browser's own full screen they do not show over the Artifact, so actions that open one are not offered from the full screen bar; in the window-filling overlay they show above it.
- Escape pressed while the focus is inside the Artifact's frame reaches the dashboard only through the pin tool in Comment mode, so in the window-filling overlay the person leaves with the bar's button or Escape outside the frame.

## Invalidation conditions

- If Electron or Chromium answers a refused `fullscreen` permission by rejecting the request, the 0.7-second wait becomes a fallback for other browsers only and may be shortened.
- If iPhone Safari gains element full screen, the overlay remains only for refusals and unanswered requests.
- If an Artifact's own page needs full screen (a slide deck, a video), granting it to the Artifact origin's frame needs its own record: it is a frame of another origin inside the dashboard.

## Validation

On 2026-12-13, in the T-dvyaw worktree:

- `node --test ui-electron/*.test.js` passes, with a test that the dashboard and Agents windows are granted full screen at request and check, and that a subframe on the Artifact origin, Echo's window and a navigated-away page are refused; removing the request grant makes it fail.
- Playwright (Chromium, headless) covers the browser's full screen (Exit full screen, the browser leaving it, the focus going back), a refused request and a missing API (the overlay, Escape, the bar), a request left unanswered for page, document, image, diagram and demo Kinds, Escape leaving Comment mode first, and visitors' pointers and the presenter's bar inside the box in both modes, with each of the presenter's tools the element under its own middle (the review found the bar to leave full screen over three of them); making the fallback a no-op makes the refused and unanswered tests fail.
- Not verified: the packaged desktop app on Windows, macOS and Linux, and a real iPhone.
