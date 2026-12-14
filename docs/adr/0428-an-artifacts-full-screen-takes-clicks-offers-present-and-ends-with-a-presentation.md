---
title: ADR 0428 — An Artifact's full screen takes clicks in the desktop window, offers Present and ends with a Presentation
description: While an Artifact fills the screen the desktop window's drag areas compute no-drag so the full screen bar takes clicks; the bar offers Present under the toolbar's condition, dialogs mount inside the box in the browser's own full screen, and a Presentation that ran takes the Artifact out of full screen when it ends.
---

- Status: Accepted
- Date: 2026-12-14
- Amends: [ADR 0427](0427-an-artifacts-full-screen-is-the-dashboards-to-ask-and-falls-back-to-the-window.md) — the full screen bar offers Present and dialogs show in the browser's own full screen, where ADR 0427 offered no action that opens one
- Related: [ADR 0039](0039-shadcn-overlays-and-desktop-drag-handles.md) (the drag handles stand down while an overlay is open; this adds full screen), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations), [Artifacts](../artifacts.md#the-artifacts-page)

## Context

Alex found on 2026-12-14, in the desktop app, three faults in an Artifact's full screen ([ADR 0427](0427-an-artifacts-full-screen-is-the-dashboards-to-ask-and-falls-back-to-the-window.md)), Task T-en6b1:

- **Exit full screen** could not be clicked.
  The frameless window's drag handles (`.app-drag`: the top bar's empty space and the sidebar header, `imprint/ui/src/app/globals.css`) stay laid out under the Artifact in either mode: in the browser's own full screen the page beneath the full screen element keeps its layout, and the window-filling overlay is drawn over them.
  Chromium hit-tests drag regions ahead of the page and ignores stacking, so the bar at the top of the screen sat in the top bar's handle and its clicks moved the window.
- Full screen offered no way to start a Presentation: ADR 0427 left every action that opens a dialog off the full screen bar, since dialogs are portaled to the end of the page and do not show in the browser's own full screen.
- Stopping a Presentation left the Artifact in full screen.

## Decision

- **Drag areas.** While a box with `data-fullscreen` is on the page, the handles compute `no-drag`, as they already do while a dialog, menu, popover or select is open ([ADR 0039](0039-shadcn-overlays-and-desktop-drag-handles.md)).
- **Present.** The full screen bar offers **Present** under the toolbar's condition (a Version that is not a Demo, a live Public link, no Presentation asked for) and starts it as the toolbar does.
  While the box is in the browser's own full screen, dialogs mount inside it (`PortalContainer`, `imprint/ui/src/components/ui/portal-container.tsx`, read by the shared dialog), so the name prompt and the choice between links show there.
- **Stop.** A Presentation that ran and ends, by **Stop**, its link ending or the page leaving it, takes the Artifact out of full screen.
  One that never started (the name prompt cancelled, a refused start) leaves full screen as it was.

## Rejected alternatives

- **`no-drag` on the full screen bar alone.** The handles are drawn beneath the bar, not around it, and `globals.css` records that a `no-drag` box over a handle did not reliably carve it out (the Update dialog in v0.19.0).
- **Leaving full screen before Present opens a dialog.** The person asked to start from full screen; dropping out of it for a prompt, then entering it again, is the fault reported.
- **Portaling menus, popovers and toasts into the box too.** Nothing the full screen bar or the presenter's bar opens is a menu, popover or select today (the visitors list is drawn inline), so each would add a container to a shared component without a caller that needs it.
  Toasts are left to Task T-ngen5.

## Consequences

- In the desktop app the full screen bar takes clicks in both modes, and the window cannot be dragged by its top bar while an Artifact fills the screen.
- The person starts and stops a Presentation without leaving full screen, and its end leaves full screen with it.
- Toasts, among them the one a visitor's ping raises with its **Go to**, and a failed start's error, still do not show in the browser's own full screen (Task T-ngen5); in the window-filling overlay they show above it.

## Invalidation conditions

- If Electron stops computing drag regions for elements outside the full screen element, the handles' rule matters only for the overlay.
- If the full screen bar or the presenter's bar gains a menu, a popover or a select, its content needs the same container as dialogs, or it does not show in the browser's own full screen.
- If the person asks to stay in full screen after a Presentation, ending it should leave full screen as it was.

## Validation

On 2026-12-14 `imprint/ui/tests/artifact-fullscreen.spec.ts` (Playwright, Chromium) covered, in both modes: the drag handles computing `no-drag` while the Artifact fills the screen in a desktop window and `drag` again after **Exit full screen**; Present from the full screen bar starting a Presentation that stays in full screen, and **Stop** leaving it; a Presentation started before full screen leaving it on Stop; the name prompt shown inside the browser's own full screen and on top, and cancelling it staying in full screen; and no Present without a live link.
Without the change 8 of its 9 tests failed; with it all 9 passed, and the full dashboard suite passed (601 tests).
Not verified: the packaged desktop app's drag regions on Windows, macOS and Linux.
