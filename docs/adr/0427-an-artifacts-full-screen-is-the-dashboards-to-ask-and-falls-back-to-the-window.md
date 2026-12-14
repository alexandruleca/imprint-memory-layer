---
title: ADR 0427 — An Artifact's full screen is the dashboard's to ask for, and falls back to the window
description: The dashboard asks for full screen on the box that holds an Artifact's frame, which the desktop app grants to the dashboard and Agents windows' own page and never to a frame inside it; when the browser refuses, has no full screen or leaves the request unanswered for 0.7 seconds, the box fills the window instead, and the frame, its overlay and the presenter's bar stay together in either.
---

- Status: Accepted, amended 2026-12-14 (T-en6b1)
- Date: 2026-12-13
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
- Menus, popovers and toasts are portaled to the end of the page: in the browser's own full screen they do not show over the Artifact; in the window-filling overlay they show above it. Dialogs mount inside the box while it is in the browser's own full screen (see the amendment), so the actions that open one, such as Present asking for the name visitors see, work there.
- Escape pressed while the focus is inside the Artifact's frame reaches the dashboard only through the pin tool in Comment mode, so in the window-filling overlay the person leaves with the bar's button or Escape outside the frame.

## Amendment, 2026-12-14: the desktop window's drag areas, Present, and Stop (T-en6b1)

Alex found in the desktop app that **Exit full screen** could not be clicked, that full screen offered no way to start a Presentation, and that stopping one left the Artifact in full screen.

- **Drag areas.** The frameless window's drag handles (`.app-drag`: the top bar's empty space and the sidebar header, `globals.css`) stay laid out under the Artifact in either mode: in the browser's own full screen the page beneath the full screen element keeps its layout, and the overlay is drawn over them. Chromium hit-tests drag regions ahead of the page and ignores stacking, so the bar at the top of the screen sat in the top bar's handle and its clicks moved the window instead. While a box with `data-fullscreen` is on the page the handles compute `no-drag`, as they already do while a dialog, menu, popover or select is open.
- **Present.** The full screen bar offers **Present** under the same condition as the toolbar (a Version that is not a Demo, a live link, no Presentation asked for) and starts it as the toolbar does. While the box is in the browser's own full screen, dialogs mount inside it (`PortalContainer`, read by the shared dialog), so the name prompt and the choice between links show there.
- **Stop.** A Presentation that ran and ends, by **Stop**, its link ending, or the page leaving it, leaves full screen. One that never started (the name prompt cancelled, a refused start) leaves it as it was.

Rejected alternatives:

- **`no-drag` on the full screen bar alone.** The handles are drawn beneath the bar, not around it, and globals.css records that a `no-drag` box over a handle did not reliably carve it out (the Update dialog in v0.19.0).
- **Leaving full screen before Present opens a dialog.** The person asked to start from full screen; dropping out of it for a prompt, then needing to enter it again, is the problem reported.
- **Portaling menus, popovers and toasts into the box too.** Nothing the full screen bar or the presenter's bar opens is a menu, popover or select today (the visitors list is drawn inline), so each would add a container to a shared component without a caller that needs it. Toasts, among them the one a visitor's ping raises, still do not show in the browser's own full screen; moving the page's toaster into the box is a change of its own.

## Invalidation conditions

- If Electron or Chromium answers a refused `fullscreen` permission by rejecting the request, the 0.7-second wait becomes a fallback for other browsers only and may be shortened.
- If iPhone Safari gains element full screen, the overlay remains only for refusals and unanswered requests.
- If an Artifact's own page needs full screen (a slide deck, a video), granting it to the Artifact origin's frame needs its own record: it is a frame of another origin inside the dashboard.
- If Electron stops computing drag regions for elements outside the full screen element, the handles' rule matters only for the overlay.
- If the full screen bar or the presenter's bar gains a menu, a popover or a select, its content needs the same container as dialogs, or it does not show in the browser's own full screen.

## Validation (amendment)

On 2026-12-14, in the T-en6b1 worktree, `tests/artifact-fullscreen.spec.ts` (Playwright, Chromium) covers, in both modes: the drag handles computing `no-drag` while the Artifact fills the screen in a desktop window and back to `drag` after **Exit full screen**; Present from the full screen bar starting a Presentation that stays full screen, and **Stop** leaving it; a Presentation started before full screen leaving it on Stop; the name prompt shown inside the browser's own full screen and on top, and cancelling it staying in full screen; and no Present without a live link. Not verified: the packaged desktop app's drag regions.

## Validation

On 2026-12-13, in the T-dvyaw worktree:

- `node --test ui-electron/*.test.js` passes, with a test that the dashboard and Agents windows are granted full screen at request and check, and that a subframe on the Artifact origin, Echo's window and a navigated-away page are refused; removing the request grant makes it fail.
- Playwright (Chromium, headless) covers the browser's full screen (Exit full screen, the browser leaving it, the focus going back), a refused request and a missing API (the overlay, Escape, the bar), a request left unanswered for page, document, image, diagram and demo Kinds, Escape leaving Comment mode first, and visitors' pointers and the presenter's bar inside the box in both modes, with each of the presenter's tools the element under its own middle (the review found the bar to leave full screen over three of them); making the fallback a no-op makes the refused and unanswered tests fail.
- Not verified: the packaged desktop app on Windows, macOS and Linux, and a real iPhone.
