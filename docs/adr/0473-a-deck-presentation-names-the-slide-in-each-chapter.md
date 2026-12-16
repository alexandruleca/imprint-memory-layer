---
title: ADR 0473 — A deck Presentation names the slide in each Chapter
description: A Chapter carries the current deck slide's stable id so visitors can follow it and a saved Demo can offer the same moments by title.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — a Chapter in a deck Presentation can name the current slide
  - [ADR 0426](0426-presentation-followers-see-their-own-copy-at-the-persons-place.md) — visitors follow a deck in their own copy by slide id
  - [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) — the relay serves the deck script for a Public link
- Related: [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) (saving and replaying Chapters), [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) (visitor Comments)

## Context

All slides in a deck share the same page and occupy the same space.
A scroll position cannot identify the visible slide and two slides can have the same title.
T-52a98 calls for visitors to follow a Presentation, turn slides independently and rejoin it, and for a saved Demo to list the slides shown.

## Decision

Start a Chapter when the presenter first shows a slide and each time the visible slide changes.
Take its title and stable id from the dashboard's active deck frame.
An optional `slide` field travels inside the existing sealed Chapter event, including copies in later key batches.
A manually named Chapter retains the current slide id.
A Demo already records Chapter titles and times, and ignores repeats of the same Chapter.

Serve the same deck script on the relay's page origin as on the Artifact origin.
The viewer checks the sending frame and origin and accepts only valid slide identifiers.
When Follow is on, it asks the live copy to display the presenter's current slide by id.
With Follow off it remembers that id while the visitor turns slides independently.
The Exact view continues to replay the recorded page.
Only the dashboard has access to speaker notes.

## Rejected alternatives

Using the title as a destination would send a visitor to the wrong slide when titles repeat.
A separate event for turning slides would duplicate the delivery and late-join behavior that Chapters already have.

## Consequences

The relay still forwards sealed events without interpreting them.
A relay running v0.78.0 serves the HTML sections in document order without a slide player.
Deploy the updated relay to serve the controls and interpret slide ids in the visitor's browser.
The presenter's dashboard must also send the new Chapter events.
Existing Demo players read the ordinary Chapter list.

## Invalidation conditions

If a deck can show two slides at once, include the presented selection in the contract before supporting that layout.
If Chapters stop travelling in key batches, carry the current slide separately so late visitors can still follow.

## Validation

Chromium on Linux under WSL opened a deck on current and v0.78.0 loopback relays at 1440 and 390 pixels.
On the updated relay the tests turned slides, delivered a pinned visitor Comment and followed by id through a late join and a change of Follow.
The dashboard browser test checked the Chapters posted to save a Demo.
No production relay, physical phone or native macOS browser was used.
