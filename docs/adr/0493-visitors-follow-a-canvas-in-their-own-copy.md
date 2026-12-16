---
title: ADR 0493 — Visitors follow a canvas in their own copy
description: A Public link isolates screen HTML on the link’s page origin and a Presentation sends the visible board rectangle or the open screen id.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Comments, Public links and live Presentations for the canvas Kind
- Related: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md), [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md), [ADR 0489](0489-the-dashboard-follows-a-prototype-link-by-screen-id.md)

## Context

The canvas board lives in the dashboard and each screen runs in a separate opaque sandbox.
The Presentation recorder runs inside one framed page.
It can neither observe its siblings nor read their parent's board.
Recording the dashboard would expose controls and private content outside the shared Version.
The v0.78.0 relay can open an HTML entry but has no board viewer.

## Decision

Include an escaped HTML index of the screens and notes as the bundle's entry for older viewers.
The new viewer reads the board before transferring files to the isolated page origin.
It draws titles and notes as text and runs only listed HTML screens from that origin.
Like other Public links the frames keep the page origin so its service worker can serve the files.
That origin is distinct from the viewer that holds the key.
Accept Play messages only from the active frame at that origin and only for its declared destinations.
Expose no layout editor or write channel.

During a Presentation, send the visible rectangle in board coordinates, a screen id identifying its page, and the open screen id when applicable.
Carry that state in the existing sealed stream and repeat it for late arrivals.
Fit the rectangle into the visitor's available space or open that screen locally.
Follow can be turned off and on again.

The person's Comment pins carry either a page and board coordinates or an element path and a stable screen id.
The dashboard attaches the id from the sending window.
Only that screen receives its pins, without Comment text.
Visitors can send a Comment on the shared Version as a whole.

## Rejected alternatives

A recording from one of the screens would omit the board, its notes and the other screens.
Opaque sandbox origins on the relay left the service worker unable to serve a screen in Chromium.

## Consequences

Visitors see the board or the same screen, including Play transitions.
Form entries, screen scroll positions and other local interactions stay on each device.
Canvas Presentations do not offer Exact view, shared pins, Annotations or saving a Demo.
A link opened on an older relay offers a list and direct links to screens.
A moved screen keeps its pins by id.
If its markup changes, finding the element still depends on the path.

## Invalidation conditions

If visitors must see a screen's exact interaction state, then evaluate a recorder per screen with a separate privacy review.
If the relay changes how it serves the Version's files, then recheck the need for the page origin sandbox flag.

## Validation

The Python tests check that a moved screen keeps its Comment, a removed one loses its marker, an agent sees its id and the fallback escapes HTML.
The Chromium dashboard tests cover pinning and the transmitted view.
The relay browser checks cover both screen sizes, read-only behavior, Comments, Follow and a v0.78.0 viewer.
Native mobile browsers and other engines remain unverified.
