---
title: ADR 0428 — An Artifact's full screen takes clicks in the desktop window, offers Present and ends with a Presentation
description: While an Artifact fills the screen the desktop window's drag areas compute no-drag so the full screen bar takes clicks; the bar offers Present under the toolbar's condition and fits a phone, the browser's own full screen goes to the page holding the Artifact so it survives the presented Version opening, dialogs and toasts mount inside it, and a Presentation that ran takes the Artifact out of full screen when it ends.
---

- Status: Accepted
- Date: 2026-12-14
- Amends: [ADR 0427](0427-an-artifacts-full-screen-is-the-dashboards-to-ask-and-falls-back-to-the-window.md) — the browser's own full screen goes to the page holding the Artifact, with the box covering it, rather than to the box; the full screen bar offers Present, and dialogs and toasts show in the browser's own full screen, where ADR 0427 offered no action that opens one
- Related: [ADR 0039](0039-shadcn-overlays-and-desktop-drag-handles.md) (the drag handles stand down while an overlay is open; this adds full screen), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations), [Artifacts](../artifacts.md#the-artifacts-page)

## Context

Alex found on 2026-12-14, in the desktop app, three faults in an Artifact's full screen ([ADR 0427](0427-an-artifacts-full-screen-is-the-dashboards-to-ask-and-falls-back-to-the-window.md)), Task T-en6b1:

- **Exit full screen** could not be clicked.
  The frameless window's drag handles (`.app-drag`: the top bar's empty space and the sidebar header, `imprint/ui/src/app/globals.css`) stay laid out under the Artifact in either mode: in the browser's own full screen the page beneath the full screen element keeps its layout, and the window-filling overlay is drawn over them.
  Chromium hit-tests drag regions ahead of the page and ignores stacking, so the bar at the top of the screen sat in the top bar's handle and its clicks moved the window.
- Full screen offered no way to start a Presentation: ADR 0427 left every action that opens a dialog off the full screen bar, since dialogs are portaled to the end of the page and do not show in the browser's own full screen.
- Stopping a Presentation left the Artifact in full screen.

The review of the first change (Slatewatch, 2026-12-14) reproduced three more in Chromium:

- Present of a link to another Version dropped the browser's own full screen.
  Present opens the link's Version first, and the page makes the box again for each Version (`CommentedArtifact` is keyed by it, `imprint/ui/src/components/artifacts/viewer.tsx`); the browser leaves its own full screen when its element leaves the page, so the bar went and the drag handles came back while the Presentation ran.
  The window-filling overlay stayed, since its state belongs to the page.
- A refused start said nothing in the browser's own full screen: its toast mounted at the end of the page, outside the element there, as did the toast a visitor's ping raises with its **Go to** (Task T-ngen5).
- On a 320 pixel screen, with one open Comment and a live link, **Present** pushed **Exit full screen** past the screen's right edge.

## Decision

- **Drag areas.** While a box with `data-fullscreen` is on the page, the handles compute `no-drag`, as they already do while a dialog, menu, popover or select is open ([ADR 0039](0039-shadcn-overlays-and-desktop-drag-handles.md)).
- **The page holds full screen.** The dashboard asks the browser for its own full screen on the Artifact page's root (`useFullscreen(root)`), which stays while another Version opens, not on the box, which is made again; in either mode the box covers the screen as a fixed layer over the rest of the page (`fullscreenClass`).
- **Present.** The full screen bar offers **Present** under the toolbar's condition (a Version that is not a Demo, a live Public link, no Presentation asked for) and starts it as the toolbar does, a link to another Version included.
- **Dialogs and toasts.** While an element is in the browser's own full screen, dialogs and the page's one toaster mount inside it (`usePortalContainer`, `imprint/ui/src/components/ui/portal-container.tsx`, read by the shared dialog and `imprint/ui/src/components/ui/sonner.tsx`): the name prompt, the choice between links, a refused start's reason and a visitor's ping with its **Go to** show there.
  The toaster moves rather than doubling; Sonner (2.0.8) hands a toaster the toasts still open as it mounts, so none is lost on the move.
  A frame or a video in full screen holds nothing put inside it, so then they stay at the end of the page.
- **Narrow screens.** Below the `sm` breakpoint (640 pixels) the bar's actions show as icons, their names kept for assistive technology, so **Exit full screen** stays on the screen.
- **Stop.** A Presentation that ran and ends, by **Stop**, its link ending or the page leaving it, takes the Artifact out of full screen.
  One that never started (the name prompt cancelled, a refused start) leaves full screen as it was.

## Rejected alternatives

- **`no-drag` on the full screen bar alone.** The handles are drawn beneath the bar, not around it, and `globals.css` records that a `no-drag` box over a handle did not reliably carve it out (the Update dialog in v0.19.0).
- **Leaving full screen before Present opens a dialog.** The person asked to start from full screen; dropping out of it for a prompt, then entering it again, is the fault reported.
- **Asking for full screen again once the new Version shows.** The screen would leave full screen and come back on every switch, and a request made outside a click or key press may be refused (the browser's transient activation); the page that already outlives the switch needs neither.
- **Keeping one box for every Version (no key).** The key resets each Version's Comments, Comment mode and Presentation; doing that by hand to keep one element is a larger change than moving the request to the page that already outlives it.
- **An inline error inside the box for a refused start.** It would tell only that one failure; a visitor's ping and its **Go to** need the same place, and one toaster that follows full screen serves every toast.
- **Portaling menus, popovers and selects into the element too.** Nothing the full screen bar or the presenter's bar opens is one of them today (the visitors list is drawn inline), so each would add a container to a shared component without a caller that needs it.

## Consequences

- In the desktop app the full screen bar takes clicks in both modes, and the window cannot be dragged by its top bar while an Artifact fills the screen.
- The person starts and stops a Presentation without leaving full screen, the presented Version opening meanwhile, and its end leaves full screen with it.
- Toasts show in the browser's own full screen, wherever on the page they are raised; in the window-filling overlay they show above it as before.
- In the browser's own full screen the rest of the Artifact page (its toolbar, the banner) is laid out under the box, as the dashboard's frame is under the overlay.
- Menus, popovers and selects still mount at the end of the page and do not show in the browser's own full screen.

## Invalidation conditions

- If Electron stops computing drag regions for elements outside the full screen element, the handles' rule matters only for the overlay.
- If the full screen bar or the presenter's bar gains a menu, a popover or a select, its content needs the same container as dialogs, or it does not show in the browser's own full screen.
- If the Artifact page itself is made again for each Version (its key or route changes with the Version), full screen ends on the switch again, and the request must move to an element above it.
- If browsers keep an element's own full screen while it is moved or made again, the box can hold it again.
- If the person asks to stay in full screen after a Presentation, ending it should leave full screen as it was.

## Validation

On 2026-12-14 `imprint/ui/tests/artifact-fullscreen.spec.ts` (Playwright, Chromium) covered, in both modes: the drag handles computing `no-drag` while the Artifact fills the screen in a desktop window and `drag` again after **Exit full screen**; Present from the full screen bar starting a Presentation that stays in full screen, and **Stop** leaving it; a Presentation started before full screen leaving it on Stop; the name prompt shown inside the browser's own full screen and on top, and cancelling it staying in full screen; and no Present without a live link.
Without the change 8 of its 9 tests failed; with it all 9 passed, and the full dashboard suite passed (601 tests).

The fixes after review added, in both modes: Present of another Version's only live link, and of a link to another Version chosen in the links list, staying in full screen until **Stop** leaves it; a refused start's reason and a visitor's ping shown inside the element in full screen and on top (`document.elementFromPoint`, since a toast outside it passed a DOM visibility check while Chromium hid it), with **Go to** scrolling the presented page; and every control of the bar inside a 320 pixel screen.
Without these fixes 6 of the spec's 19 tests failed (in the browser's own full screen both Version paths, the refused start and the ping; the 320 pixel bar in both modes, with **Exit full screen** ending at x=357.5); with them all 19 passed, and the full dashboard suite passed (611 tests).
A disposable headless Linux Electron 45 window with the project's preload passed Exit, Present, the presenter's tools, Stop and the drag handles' return in both modes (the reviewer, on the first change).
Not verified: the packaged desktop app's drag regions on Windows, macOS and Linux.
