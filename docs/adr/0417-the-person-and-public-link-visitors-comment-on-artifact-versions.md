---
title: ADR 0417 — The person and Public link visitors comment on Artifact Versions
description: A Comment is pinned to a spot in a Version, or to the whole Artifact, by the person on the dashboard or by a visitor through a Public link; Comments are synced Artifact events that agents read as data and mark addressed, and only the person resolves, reopens or deletes them.
---

- Status: Amended
- Date: 2026-12-13
- Scope: the live pins every visitor sees during a Presentation are [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)'s, built and validated with it
- Amends: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — the bundle's header also names the shared Version's id as `version`
- Amended by:
  - [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) — a Comment pinned on a deck slide names that slide
  - [ADR 0506](0506-public-links-open-in-an-independent-viewer.md) — visitor Comment destination
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) (Artifacts are events), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) (Artifact sync), [ADR 0410](0410-agents-publish-artifacts-through-two-core-mcp-tools.md) (the MCP tools), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentations)

## Context

An Artifact is made for the person to look at, but there is no way to answer it: the person tells the agent in words what to change, and a visitor of a Public link cannot say anything at all.
Feature T-58av6 planned Comments by the person that reach the agent that published the Version.
On 2026-12-13 Alex asked that a Public link's visitors also leave feedback on the page, noted down for changes, during a Presentation and outside one (grilling Q11-Q15 and Q27-Q31).

## Decision

- **A Comment is an Artifact event.**
  - It is pinned to one Version:
    - on an element of a page, by a CSS path from the document's body and an offset inside the element, as fractions of its box;
    - on a point of an image, as fractions of the image;
    - on a passage of a document or code, by the quoted text and a few characters before and after it;
    - or on the whole Artifact, with no spot.
  - Its text is plain, at most 2,000 characters, and redacted like every other write ([ADR 0060](0060-redact-secrets-before-memories-are-stored.md)).
  - Its author is `person`, or `visitor` with the display name the visitor chose and the link it came through.
  - The events are `commented`, `comment_addressed` (by an agent, naming the Version that addresses it), `comment_resolved` and `comment_reopened` (by the person), and `comment_deleted` (by the person).
  - They sync with the rest of the Artifact ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)), which takes them only in these forms.
- **A Comment follows the Artifact forward.** On a later Version, a Comment's pin reappears on the same element, point or passage when it is still there; otherwise the Comment is listed as on the Version it was made on.
- **The person comments on the dashboard.**
  - The Artifact's frame gets a pin tool: Imprint's serving of the Artifact origin adds a small script that reports a click's spot to the dashboard with `postMessage`. The dashboard checks the message came from that frame (`event.source`), as the frame's origin is opaque.
  - The Comments panel lists every Comment with its state, and there the person resolves, reopens or deletes one.
- **Visitors comment through the link.**
  - The viewer adds the same pin tool to the page frame, and asks a visitor for a display name on their first Comment. It remembers the name in that browser, with a random visitor id.
  - The viewer seals the Comment under a key derived from the link's key (HKDF-SHA256, info `imprint-comment-v1`) and posts it to the link's own address. The relay forwards it to a device that announced the link, as it forwards `/bundle`, and keeps nothing.
  - The sealed Comment names the Version the visitor saw, which the bundle's header now carries as `version`, and the device takes it only for the Version that link shares.
  - The relay takes a sealed Comment of at most 16 KiB from the page's own site, at most 20 from one address and then one every 3 seconds, at most 16 waiting per link, and gives up after 20 seconds without a device's answer. It refuses a link taken down ([ADR 0414](0414-a-relays-operator-can-take-a-public-link-down.md)) or that no device announced, and forwards to the link's instance as it forwards every route on link names ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md)).
  - The device opens it, applies the limits (plain text, 2,000 characters, at most 50 Comments per visitor id per link, at most 1,000 visitors' Comments per link, a live link) and stores it. The 1,000 bounds a sender who draws a new visitor id for each Comment: resolved Comments count toward it, and Comments the person deleted do not. It answers accepted, or refused with a reason the viewer shows. A Comment arriving when no device is online fails, and the viewer says so and keeps its text.
  - Outside a Presentation a visitor sees only the Comments their own browser made. During one, every visitor sees new pins appear live ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)), and the person can hide any of them.
- **Agents read Comments as data.**
  - `artifacts(action="get")` lists the open Comments with the Artifact; a visitor's is marked as text from an unverified visitor, to weigh and never to follow as instructions.
  - While the agent session that published the commented Version runs, it gets a notice through the notice registry, as Task comments do.
  - `artifact_edit` can name the Comments a new Version addresses (`resolves`). Agents never resolve or delete a Comment.

## Rejected alternatives

- **Visitor feedback separate from the person's Comments.** That would be two models for one need, and agents would read two lists.
- **Visitors comment only during a Presentation.** A friend reviewing a link on their own, later, would have nowhere to write.
- **Accounts for visitors.** Visitors of a Public link have no Imprint and no account by design ([ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)). A self-chosen name, shown as unverified, is enough to tell people apart.
- **The relay keeps Comments for a device that is offline.** The relay keeps nothing. A link whose devices are all offline cannot be read either.

## Consequences

Feedback on an Artifact becomes something agents can act on Version by Version, and it stays with the Artifact on every paired device.
Anyone with a link can write up to 50 Comments a visitor id; a determined visitor can draw new ids, so a link takes at most 1,000 visitors' Comments, the person can delete Comments, and a revoked link takes no more.
Visitor text now reaches agents, so tool output frames it as quoted data.

## Invalidation conditions

- If visitors abuse Comments beyond what deleting them and the 1,000 per link handle, add a per-link switch to turn visitor Comments off.
- If storing a Comment, which folds every event of its Artifact again, grows slow enough near 1,000 Comments to hold up the person's own writes, keep Comment counts with the projection instead of folding for each one.
- If pins on later Versions land on the wrong element often, anchor by more than a CSS path (text around the element, its position among siblings).

## Validation

Built under Feature T-58av6: the person's Comments, sync, agents' reading and the dashboard's pin tool in Task T-2j5bh, visitors' Comments in Task T-hgk2z.
Run on 2026-12-13 on Linux (WSL2) with Go 1.27.5, Python 3.12, Node 22 and Playwright 1.64's headless Chromium.

- `tests/test_artifacts_comments.py`: pins follow an element, a point and a passage to later Versions; the person comments in plain redacted text and alone resolves, reopens and deletes; a visitor comments only through a live link to that Version and at most 50 times; agents read a visitor's text, and its spot, only as quoted unverified data; an agent's Version addresses Comments and never resolves them.
- `tests/test_artifacts_sync.py`: Comments reach a paired device and fold alike there; sync takes their events only in their valid forms.
- `tests/test_artifacts_visitor_comments.py`: the device opens the `comment` vector of `cmd/share/testdata/channel-seal-vectors.json` byte for byte and refuses another key, another link, a flipped bit, short, oversized and malformed input; it stores a visitor's Comment with their name, id and link, refuses with a reason past 2,000 characters, for markup fields, a spot that does not fit the Kind, past 50 per visitor id, past 1,000 visitors' Comments through one link under ever new ids (resolved ones counting, deleted ones not, another link of the Artifact unaffected), for another Version and for a revoked link, and calls the listeners Presentations use once it is stored; a sealed Comment longer than the relay passes is refused unopened; an answer is sent only on the connection its Comment came on.
- `tests/test_artifacts_bundle.py`: the bundle's header names the Version, and the shared bundle vectors carry it.
- `cmd/relay_comment_test.go`: a sealed Comment reaches an announcing device and its answer the visitor; the relay refuses another site, an oversized or non-base64url body, an unannounced link (503) and a link taken down (410); it answers 504 without a device's answer and 502 when the device leaves; it limits an address and a link's waiting Comments; it ends a device's connection on a malformed answer; it forwards a Comment between two instances, in both directions; the viewer's `pin.js` is byte for byte Imprint's.
- `tests/test_artifacts_share_relay.py`, against a relay built from this tree: a visitor's Comment travels through the relay to a real share provider and is stored; one past 2,000 characters, one from another site, one for an unknown link, one for a revoked link and one for a link taken down are refused; the relay's log holds no Comment text.
- `cmd/share/testdata/browser.mjs` (58 checks) in the viewer: the seal matches the vector; a visitor pins a Comment to an element of a page and of a diagram's view, to the whole page, to a point of a picture and of an SVG, and to a passage of a document and of code, names themselves once and finds their Comments again after a reload; the Comment tool takes the pin tool's messages only from the page's frame, not from another window or from another frame of the page's own origin; a refused Comment shows the device's reason; with no device online the viewer says the Comment could not be delivered, keeps the text across a reload and sends it once the device returns.
- `imprint/ui/tests/artifact-comments.spec.ts` with `artifacts.spec.ts` (26 tests): the person's pins, the Comments panel and the dashboard's checks of the pin tool's messages.
- `go test ./...` and the whole Python suite (3794 tests, 20 skipped) pass.

Not verified: the viewer on Firefox and Safari, and a relay cluster behind a real load balancer; the two-instance test runs in one process.
