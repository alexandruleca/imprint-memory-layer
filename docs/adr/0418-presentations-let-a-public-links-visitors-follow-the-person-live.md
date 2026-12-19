---
title: ADR 0418 — Presentations let a Public link's visitors follow the person live
description: The person presents any live Public link from their dashboard; Imprint streams the page as it renders (rrweb) through the relay, sealed under the link's key, and each following visitor sees an exact replica with the person's cursor, or switches Follow off for a live copy of their own.
---

- Status: Amended
- Date: 2026-12-13
- Amended by:
  - [ADR 0425](0425-presentation-visitors-share-their-pointers-and-pings-through-the-persons-device.md) — what a visitor sends on its presentation socket: their sealed name, pointer and pings, which the relay forwards to the presenting device alone
  - [ADR 0426](0426-presentation-followers-see-their-own-copy-at-the-persons-place.md) — what a following visitor sees: their own copy kept at the person's place by default, the scaled replica only in the Exact view
  - [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) — the Artifact origin never serves a deck's speaker notes, so a presented page cannot read them
  - [ADR 0473](0473-a-deck-presentation-names-the-slide-in-each-chapter.md) — the optional slide id in a deck Chapter
  - [ADR 0506](0506-public-links-open-in-an-independent-viewer.md) — visitor socket and replica delivery
- Related: [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) (the Artifact origin), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (relay instances), [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) (Comments), [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) (Demos)

## Context

On 2026-12-13 Alex asked to present an Artifact in a meeting through its Public link: while he talks on a call, everyone on the link follows what he does in the page, sees his pointer where it is, and can still look around and leave feedback.
A screen share shows a picture of the page. A Presentation should show the page itself, crisp at any size, and be saved afterwards ([ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md)).
Facts found that day at dev 852a891a:
- The page frame on `<id>-p` runs from a service worker's cache, and no Imprint code runs in it once its entry opens (`cmd/share/sw.js:90-96`).
- The dashboard's Artifact frame is an opaque origin with no `postMessage` channel.
- The relay has no channel from one device to many visitors: `/bundle` is a single HTTP response, and `/_share` refuses browsers (`cmd/relay_share.go:713`).
The design was grilled that day (Q1-Q5, Q9, Q10, Q16, Q18, Q19).

## Decision

- **Any live Public link can be presented.**
  - On the dashboard the person presses **Present** on a live link. Every visitor of that link then sees that the person is presenting, and follows.
  - It is not a separate kind of link: no new secret, and the address already sent works.
  - A Version of any Kind can be presented, since documents, diagrams, code and images are shown through rendered pages too.
- **Only the person's device presents.**
  - The Presentation runs from the person's dashboard. Its frames reach the relay over the device's own `/_share` connection, which has announced the link with its proof.
  - The relay takes Presentation frames for a link only on a connection that announced it.
- **The page streams as it renders.**
  - While presenting, the Artifact origin adds the rrweb recorder, a pinned copy shipped with Imprint, to the presented page.
  - It records the page's structure and every change to it, the pointer, scrolling, clicks, text selection, typing and moves between the Version's pages. Password fields are masked, and canvases are sampled about twice a second.
  - The dashboard sends the stream through its server and the `/_share` connection.
  - When a visitor joins, the relay asks the device for a full snapshot, which the recorder takes, so nobody replays from the start.
- **Visitors follow a replica.**
  - The viewer, served by the relay, adds the rrweb replayer, a pinned copy embedded in the relay. It shows the presented page as a replica scaled from the person's window to the visitor's, with the person's cursor, labelled with their name, on the same spot of content.
  - **Follow** is on by default. Switched off, the visitor gets their own live copy of the Version, as on any link, with a chip showing where the person is (the nearest heading). Switched on again, it snaps to the person's current view.
- **The channel is sealed end to end.**
  - A visitor opens a WebSocket to the link's own address. The relay fans each sealed frame out to every visitor of that link, and keeps only who is connected, in memory.
  - Frames are sealed with AES-256-GCM under a key derived from the link's key (HKDF-SHA256, info `imprint-present-v1`), each with its own counter, so the relay forwards frames it cannot read.
  - Visitors send back only their sealed Comments ([ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md)), which appear live as pins for everyone in the Presentation.
  - A Presentation takes at most 50 visitors by default (`--presentation-visitors`), and on several instances it lives at the link's home ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md)).
- **The person marks the page.**
  - **Annotations** (a callout pinned to an element, a highlight, an arrow) and **Chapters** (a titled moment) are part of the stream, shown to every visitor and kept by a Demo.
  - The person sees how many visitors follow.
- **A Presentation ends** when the person presses **Stop**, when its link ends (expired, revoked or taken down), or 30 seconds after the person's dashboard tab closes. Visitors then keep their own live copy.

## Rejected alternatives

- **Replaying the person's input in each visitor's own copy.** Layouts differ with window size, so the cursor drifts. Pages that use randomness or timing come apart, and a visitor who looked around can only catch up by replaying everything.
- **A separate demo link.** It is one more secret to send and to leak, and a link already shared could not become a Presentation.
- **Presenting from any browser holding a presenter secret.** That is one more secret that lets whoever has it drive. The person's device already holds the link's proof.
- **Browsers connected to each other (WebRTC).** It fails behind many networks, and the person's machine would send every frame once per visitor.
- **Screen sharing.** It sends a picture, not the page, and none of it could become a Demo that replays crisply.

## Consequences

The relay's viewer and the dashboard carry rrweb's recorder and replayer (about 150 KB), pinned and listed with their licence.
A page whose canvases redraw constantly shows them a little behind on visitors' screens.
A Presentation's visitors all meet on one relay instance.
Presenting needs one of the person's devices online, as every Public link does.

## Invalidation conditions

- If rrweb stops being maintained, or cannot replay pages agents make, revisit how the page is mirrored.
- If Presentations routinely need more than 50 visitors, or one instance cannot fan out to them, reconsider fan-out across instances.

## Validation

Built under the Presentations Feature (T-4wv5c relay, T-9pfyw dashboard, T-t6x8x viewer) and checked on 2026-12-13:

- `cmd/relay_present_test.go`, `relay_present_peer_test.go` and `relay_present_pool_test.go`: fan-out, late joiners, slow visitors cut with 1013, the per-link visitor cap, takedown, a cluster where the channel lives at the link's home and follows it, the peer stream taken only from an instance, and one 128 MiB pool per instance in which a piece many visitors wait for counts once. Independent reviews reproduced a forwarded visitor reaching the peer stream and a pool that cut live visitors; both were fixed with tests, and mutants of every guard and release path fail them.
- `tests/test_artifacts_presentations.py` and `test_artifacts_present_relay.py`: the sealed channel through a real relay, start, stop and the 30-second end, and a visitor's Comment reaching the presenting dashboard.
- `imprint/ui/tests/artifact-present.spec.ts`: presenting, Annotations and Chapters, following the person between the Version's pages, a page outside the Version or another Artifact's page not presented, Comment pins hidden before presenting, and nothing posted carrying the dashboard origin, its token or the presented folder.
- `cmd/share/testdata/browser.mjs`: visitors following in Chromium through the relay, Follow off and on, and the offline screen.
- Full Python suite, `go test ./...`, the dashboard's Playwright suite and the site build passed on the integration branch before it landed.
