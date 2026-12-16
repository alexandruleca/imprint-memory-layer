---
title: ADR 0426 — Presentation followers see their own copy at the person's place; the exact replica is a choice
description: A visitor following a Presentation sees their own live copy of the page at their own window's size, kept on the person's page and with the content at the top of the person's view at the top of theirs, with the person's pointer, Annotations and Comment pins drawn over it outside the page; the scaled replica of the person's window stays as the Exact view, chosen or used when the copy cannot show the person's page.
---

- Status: Amended
- Date: 2026-12-13
- Amends: [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — what a following visitor sees: their own copy kept at the person's place by default, the scaled replica only in the Exact view
- Amended by: [ADR 0470](0470-a-deck-presentation-names-the-slide-in-each-chapter.md) — following the current slide in a deck
- Related: [ADR 0425](0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md) (presence, content-anchored spots, the pin tool on every page), [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) (Demos), [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) (the pin protocol's spots)

## Context

On 2026-12-13 Alex asked, of a Presentation he gave: "right now the screen gets centered and limited width when i am presenting could we not have that happen and have the artifact look as usual only with the presentation ui over?"

Facts found that day at `integrate/presence` 02d63268:
- A visitor who follows always sees the replica: `showReplica = presenting && following && replica !== null` (`cmd/share/viewer.js:504`), drawn over the visitor's own copy (`cmd/share/viewer.html:55-56`).
- The replica lays the person's window out at the person's size and scales it whole into the visitor's frame, centred: `scale = min(box.width / person.width, box.height / person.height)` (`cmd/share/present.js:410-420`, used at `cmd/share/replica.js:151-157`).
  At a 390 by 800 phone the person's 1280-pixel window is drawn at 0.30 of its size (`cmd/share/testdata/follow-checks.mjs`, Exact view), with body text about 5 pixels tall.
- The visitor's own copy is already live behind the replica, and since ADR 0425 every HTML page of it carries the pin tool (`cmd/share/bootstrap.js:97-121`), which finds content-anchored spots (an element's path and a point in its box) and tells where they are (`imprint/artifacts/pin.js`, `locate`).
- ADR 0425 already anchors visitors' pointers to content for those who do not follow, because pixel positions land on other content when layouts differ.
- ADR 0418 rejected replaying the person's input in each visitor's copy: layouts drift, and pages that use randomness or timing come apart.

## Decision

- **Following shows the visitor's own copy, as usual.**
  The viewer keeps the copy, laid out at the visitor's own window's size, on the page the person shows, opening it when `meta` names another page.
  A Version that is not a page is shown through the view its link carries (`.imprint-view.html`), which stands for the person's page beside it.
- **At the person's place, by content.**
  The bridge in the person's frame tells the element spot of the content at the top of the person's view, in the middle across and past any fixed or sticky box, and the spot under their pointer, each when it changes and at most every 100 ms.
  The dashboard posts them as `place` and `pointer` events, and every key batch carries the latest of each.
  The viewer asks the pin tool in the copy to bring the place's spot to the top of the view, at the pace the moves were made, a batch behind; the pin tool keeps it there through layout changes until the visitor's own wheel, touch, key or click, or a scroll it did not make.
  A visitor may look around while following, until the person's next move.
  A key batch, which the device sends everyone whenever anyone joins, moves the copy only when it names another page or another place than the one the copy was last brought to, or is the first since the Presentation began or since the viewer asked for one itself.
- **What the person shows is drawn over the copy, never in it.**
  The person's pointer with their name and the **presenting** badge, the Annotations and the Comments' pins are drawn in the viewer's layer at their spots, which the pin tool locates without being told whose they are.
- **Input is not replayed.**
  Only the place and the pointer reach the copy, as spots of content.
- **The exact replica is a choice: the Exact view.**
  A button shows the replica as before and keeps Follow on; the choice is kept for the tab.
  The viewer also shows it, with a note, when the copy cannot show the person's page: another Version, a page the copy lacks, a page whose pin tool does not answer, or a `meta` without a page.
  The replica keeps playing behind the copy, so either view is current at once.
- **Demos keep neither event.**
  A Demo's player replays the person's own view, whose rrweb events carry the scroll and the pointer; the dashboard leaves `place` and `pointer` out of the batches it keeps, and a Demo's save leaves them out without counting them as malformed.

The wire contract is [Public link channels](../public-link-channels.md#following-in-the-visitors-own-copy).

## Rejected alternatives

- **Keeping the scaled replica as the only way to follow.** It is what the request objects to: at a phone's width the person's window is drawn at 0.30 of its size, and on any window of another shape it is letterboxed (`cmd/share/present.js:410-420`).
  It stays as the Exact view for what only it shows.
- **Reflowing the replica at the visitor's width.** rrweb rebuilds the person's DOM as their page's scripts left it for the person's window, in a frame of the person's size (`cmd/share/replica.js:151-157`, `:284`), and its pointer and scroll are the person's pixels.
  Laid out at another width, the replica would show a layout the page's own scripts never computed, and the pointer and scroll would land on other content; the page's scripts do not run in the replica to compute it again.
- **Replaying all of the person's input in the visitor's copy.** ADR 0418 rejected it: layouts drift, pages using randomness or timing come apart, and a visitor who looked around catches up only by replaying everything.
  Typed text and clicks would also run the page's scripts in every visitor's copy with the person's input.
- **Keeping `place` and `pointer` in Demos.** At their limits the two take up to about 13 MB an hour (169 and 205 bytes a line, 10 a second each), against the at least 24.5 MB a Demo's events have (`imprint/artifacts/demos.py`, `events_limit`), and the player replays the person's view, which already scrolls and points.

## Consequences

Visitors read the page at their own size, on a phone too, and can select, copy and look around without leaving the Presentation.
What only the person's window shows (a tab they opened, text they type, a canvas they draw on, a page of another Version) is seen in the Exact view; the button and the note say so.
A page whose layout differs by width may have the person's place in a box the visitor's layout hides; the copy then stays where it is until the person moves on.
The viewer carries the drawing of the person's pointer, Annotations and pins it left to the replica before, and asks the pin tool for their spots every 100 ms while they are shown.
An older viewer ignores `place` and `pointer` and follows in the replica as before; a dashboard without `meta.page` (before ADR 0425) is followed in the Exact view.
`meta.page` and `place` ship together, so no released dashboard sends the one without the other.

## Invalidation conditions

- If following in the copy often leaves visitors at other content than the person's (a page whose layout reorders its content by width), anchor the place by more than the element at the top, or follow such pages in the Exact view.
- If visitors need to see what the person types or draws without switching views, revisit replaying those inputs in the copy, with ADR 0418's objections answered.
- If the pin tool stops running in every page of the visitor's copy, following in the copy cannot work, and the Exact view becomes the default again.

## Validation

Built under Task T-mc3a1 on `task/mc3a1-follow-as-usual` and checked on 2026-12-13 in WSL2 (Linux), Chromium 1248 headless:

- `cmd/share/testdata/follow-checks.mjs` through `cmd/share/testdata/browser.mjs`: a 390 by 800 visitor following a 1280 by 800 presenter sees the copy at full width, unscaled; at the person's place as they scroll and change pages, a page whose body scrolls rather than its window included; the person's pointer, an Annotation of each shape, the Comment pins and a ping at their spots, a highlight again after the page replaces its text; the pointer at the edge when out of view; looking around until the person moves, though another visitor joins or a scroll the pin tool did not make moves the view; the Exact view's replica at 0.30 with Follow kept on and the choice kept for the tab; the fallback with its note for a page the copy lacks, and for a page whose pin tool starts late until it answers; a late visitor landing at the person's place; Follow off letting the view go, and on; and no name or mark posted into the copy's frame.
  The whole browser suite, with the replica checks choosing the Exact view, passed.
- `cmd/share/testdata/present.test.mjs`: the viewer's shapes of `place` and `pointer`, which page of the copy shows the person's, and the pacing of a batch's moves.
- `imprint/ui/tests/artifact-present.spec.ts` and `artifact-demo-save.spec.ts`: the bridge's place and pointer, coalesced, posted and carried by key batches; the protocol's shapes; the address and token stripped from them; and a Demo's recording without them.
- `imprint/ui/tests/artifact-comments.spec.ts`: showing a Comment brings its pin into view on a page whose body scrolls rather than its window, which the pin tool's `focus` shares with `top`.
- `tests/test_artifacts_demos.py` and `tests/test_artifacts_presentations.py`: a Demo saved from batches holding them, without them and without counting them as dropped; the dashboard and the server naming the same kinds; the device sealing them as posted.
- Mutations of each guard failed these checks and were reverted: no `top` sent, nothing drawn over the copy, the copy always followed, the Exact choice ignored, the person's name sent into the copy, no place kept for a page still loading, every move sent at once, no pointer sent, a passage or an over-long path taken as a place, a Demo keeping them, the server counting them as dropped, key batches without the place, the Version check of `copyPage`, the pacing, every key batch followed, the body never scrolled, the read text never dropped, a late pin tool ignored, no `top` with `pin` null, the hold kept through a scroll the pin tool did not make, and `focus` scrolling the window alone.
- Locating a passage in a 500 KB page took 12.4 ms a call before the pin tool kept the text it read, and 0.08 ms after (Chromium, desktop).
- The whole Python suite, `go vet ./...`, `go test -p 2 ./...`, the dashboard's Playwright suite and the site build passed.

Not verified: Safari and Firefox, a real phone's touch scrolling against the kept place, and the desktop app's dashboard.
