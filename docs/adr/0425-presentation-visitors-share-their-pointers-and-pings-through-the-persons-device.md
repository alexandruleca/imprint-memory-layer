---
title: ADR 0425 — Presentation visitors share their pointers and pings through the person's device
description: During a Presentation every visitor's name, pointer and "look here" pings reach the person and the other visitors; visitors send them sealed on their presentation socket, the relay forwards them to the person's device only, and the device merges them into its own sealed stream; names and pointers are drawn outside the page and never recorded.
---

- Status: Accepted
- Date: 2026-12-13
- Amends: [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — what a visitor sends on its presentation socket: their sealed name, pointer and pings, which the relay forwards to the presenting device alone, besides the Comments they send on the link's own socket
- Related: [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) (Comments, their names and their seal), [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) (Demos), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (relay instances)

## Context

A Presentation ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)) goes one way.
Visitors see the person's page and pointer, but the person sees only how many follow, and a visitor cannot point at anything.
On 2026-12-13 Alex asked to make it multi-user: the people watching should be able to show the person things, whether they follow or look around on their own, and the person should see their names and pointers as they see the person's.

Facts found that day at dev c23ba5f5:
- A visitor's socket accepts nothing: the relay closes it on any message (`cmd/relay_present.go:637-640`), and visitors send back only sealed Comments, by a separate request.
- The relay keeps no identity for a visitor, only addresses for its per-address cap (`relay_present.go:133-151`), and the device learns only the count (`imprint/artifacts/presentations.py:301-305`).
  A visitor's name and id live in their browser, and only once they have commented (`cmd/share/comment.js:15-25`).
- The person's pointer travels as rrweb's viewport coordinates and lands on the same content only because the replica is laid out at the person's window size; Comment pins are anchored to content instead (`cmd/share/present.js:388-417`).
- The Artifact's page can read anything drawn in its frame, in the replica or in the visitor's own copy, which is why pins reach them without text or names (`docs/public-link-channels.md`, "The visitor's replica").
- Demos keep only the batches the dashboard posted, and drop event kinds they do not know (`imprint/artifacts/demos.py:54`, `imprint/ui/src/lib/demo-recording.ts`).

The design was grilled that day (Q1-Q14), and every recommendation was accepted.

## Decision

- **Everyone sees everyone.**
  Each visitor's name and pointer are shown to the person and to every other visitor, and anyone can switch off other people's pointers.
  The person's pointer keeps its name label and gets a **presenting** badge no visitor's has; a visitor who takes the person's exact name is shown with "(visitor)" after it.
- **Visitors show, never drive.**
  A visitor sends their pointer, at most 10 times a second and only when it moves, and **pings**: a "look here" ripple everyone sees, at most one every 2 seconds.
  While following, a click pings; in their own copy, an Alt-click or the Ping button; on a touch screen, a long press, and no live pointer.
  Visitors never click, type or scroll in the person's page.
- **Names and consent.**
  On joining a Presentation a visitor is asked for a name, offered the one kept for their Comments; skipping shows them as `Visitor N`.
  Their pointer is shared by default, with a banner that says so and a **Hide my pointer** switch.
- **Visitors who do not follow** send their pointer anchored to the content under it, as a pin protocol spot.
  The person sees it on that spot when it is in view, as a name tag at the edge when it is not, and in a **Visitors** list with whether each follows and the page and heading they are at.
  Everyone sees the list's names and Follow states; the page and heading, **Go to** (the person moves to a visitor's spot, with the followers) and **Ask everyone to follow** (a banner with a one-click Follow, never forced) are the person's.
- **The person's device is the hub.**
  A visitor seals each presence message under a key derived from the link's key (info `imprint-presence-v1`) and sends it on the socket it already has.
  The relay forwards it, with a random number it gave the visitor's connection, to the device that presents the link, and to no one else.
  The device opens it, applies its limits, keeps the roster of the Presentation, and sends `presence`, `pointers`, `ping` and `follow` events to everyone in its sealed stream, at most 10 batches a second, with the current roster and pointers in every key batch.
  It names visitors by the relay's number, never by what they claim.
- **Limits at the relay.** A visitor's frame is at most 1 KiB, and a binary frame, another type, or a frame beyond a bucket that holds 60 frames and refills 20 a second closes the socket.
- **Nothing of presence goes into a page or a recording.**
  The dashboard and the viewer draw pointers, names and pings in a layer of their own above the frame; what they send into a frame to find where a spot is carries no name.
  Presence is not in what the dashboard posts, so Demos never hold it.

The wire contract is [Public link channels](../public-link-channels.md#presence).

## Rejected alternatives

- **The relay fans each visitor's messages out to every other visitor.** With the 50 visitors a link takes, pointers at 10 a second would be about 25,000 messages a second through the relay for one Presentation, against about 500 when the device merges them into one update every tenth of a second. The relay would also have to keep the roster, and could not, since it reads nothing.
- **Drawing visitors' names and pointers inside the page.** The Artifact's scripts share that origin and could read who is in the room, and in the person's frame the recorder would take them into the stream and into Demos.
- **Recording visitors in Demos.** Visitors agreed to be seen live, not kept; a Demo stays the person's recording with the Comments it already keeps.
- **Visitors sharing their pointer only after turning it on.** In a meeting being seen is expected, and a switch that starts off leaves the person looking at nobody; a banner and Hide my pointer keep the choice with the visitor.
- **Visitors driving the person's page.** The page runs on the person's device; input from visitors would be remote control of it.
- **At most 20 frames in any one second at the relay.** A viewer sends up to about 14 a second, and frames that a network stall of half a second bunches together arrive faster than that; the relay would close the visitor's socket, which also carries the Presentation they follow. The review of the relay's first build found this; a bucket of 60 lets a stall of about four seconds through at the viewer's pace, and the viewer holds back pointers while its socket is still sending.
- **Naming visitors by the id kept with their Comments.** A message could claim any id, and showing everyone each visitor's Comment id would link their Comments to them; the relay's number for the connection cannot be claimed and means nothing elsewhere.

## Consequences

The relay keeps one more number per visitor connection and forwards two more message types between instances.
A visitor's pointer reaches other visitors one relay round trip later than it reaches the person.
The person's device opens and merges up to 50 visitors' messages while presenting.
Names are chosen and unchecked, as for Comments: the person's badge and the "(visitor)" suffix keep the person apart, nothing more.
Older devices, relays and viewers ignore what they do not know, so a visitor on a new viewer with an older device sees no one else, and nothing breaks.

## Invalidation conditions

- If Presentations routinely carry more visitors than one device can merge, or than the 50 the relay takes, reconsider where presence is merged.
- If visitors need to act in the person's page (a shared form, a vote), revisit "visitors show, never drive" with its own security review.
- If content-anchored spots often land visitors' pointers on the wrong element, anchor them by more than a CSS path, as ADR 0417 says for pins.

## Validation

Built on 2026-12-13 under Feature T-754j8, four parts in parallel against the contract and its seal vectors (Task T-z6tfw): the relay (T-5myp9), the device (T-gxrhg), the viewer (T-nj6jv) and the dashboard (T-e05an). Each part had an independent review before it merged; each review's findings were fixed with a test that fails without the fix:

- The device: a visitor's integer coordinate too large for a float made `math.isfinite` raise out of the device's receive loop and close its relay connection, ending every Public link on it, repeatably; coordinates are now range-checked first and a presence message whose handling fails is dropped alone. The sealer's counter is taken under a lock of its own, so a cancelled caller cannot repeat a nonce.
- The relay: the limit of 20 frames in any second became a bucket of 60 refilled 20 a second, since frames a short stall bunches together would have closed the visitor's socket and the Presentation on it; a move of the link's home now tells the device who it closed.
- The viewer: after a reconnect a visitor no longer sees their former self; sends keep a margin below the device's limits and hold pointers while the socket is still sending; hidden tabs say hello from incoming batches; the pin tool tracks presence on every page of the visitor's copy while Comments stay pinned on the entry.
- The dashboard: edge tags stay whole near the sides, an ask names at most the 500 spots the bridge answers, and Go to opens a document's entry by its view.

On the integrated branch, before acceptance:

- `go test -p 2 ./...`: every package passes; the presence and present tests 20 times each at `-cpu 2` and `-cpu 24`.
- `python -m unittest discover -s tests`: 3932 tests, OK (31 skipped).
- `node --test cmd/share/testdata/present.test.mjs`: 22 pass, the seal vectors byte for byte.
- `cmd/share/testdata/browser.mjs` against the relay built from the branch, with Chromium: 127 checks pass, 36 of them presence with three visitors, one on a touch screen.
- The dashboard: `tsc`, `eslint`, `next build` and Playwright, 575 passed and one test of the Public links dialogs that is flaky on the base too.
