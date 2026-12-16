---
title: ADR 0448 — A deck is HTML slides shown one at a time
description: Kind deck is an HTML entry of top-level section slides with unique ids; Istaryo adds a deck script that shows one 16:9 slide at a time; speaker notes live in notes.json and never leave through a Public link, Presentation or Demo.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) — Kind `deck` leaves the reserved list and becomes publishable
  - [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — a Public link's bundle leaves out a deck's `notes.json`
  - [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) — a Comment on a deck slide names that slide
  - [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — `notes.json` is not served under a Presentation's `.present-*` folder
  - [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) — a Demo does not carry a presented deck's `notes.json`
- Related: [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) (sandbox and inline scripts; the deck script uses the same policy), [ADR 0409](0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md) (a deck shows itself, so its thumbnail is the first slide)

## Context

[ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) reserved Kind `deck` for slides.
Feature T-q7gvp settled with Alex on 2026-12-16 that decks ship before the canvas, that speaker notes stay in a file of their own which never leaves through a Public link, Presentation or Demo, and that this first Task adds the Kind and one-slide viewing without new dashboard chrome.
Agents already publish pages; a deck needs a format Istaryo can validate, a runtime that fits slides into 16:9, and a place for notes that outbound channels can leave out.

## Decision

- **Kind `deck` is publishable.** Agents create and edit decks with `artifact_edit` by naming `kind="deck"`. An HTML entry alone remains a page; the Kind is never inferred from the suffix. `canvas` stays reserved.
- **Slides are top-level `<section>` elements.** The entry is UTF-8 HTML. Each slide is a `<section>` that is a direct child of `<body>` (markup without an explicit body is treated as the body, as browsers do). Each section has a unique `id` matching a letter, then letters, digits, `_` or `-`, at most 64 characters. A publish without slides, or with a missing or duplicate id, is refused with a message that says what to change.
- **The origin adds `deck.js`.** On a navigation to a deck's entry, the Artifact origin injects Istaryo's deck script before `</body>`, as it injects the pin tool with `?pin`. The script shows one slide, scales it to 16:9 inside the frame, moves with Arrow keys, Space, Home and End, and with a horizontal swipe at phone width, and posts `{imprint:"deck", v:1, …}` to the parent with the slide list and the current index. The sandbox policy and flags are unchanged: the script is inline, which `'unsafe-inline'` already allows.
- **Speaker notes are `notes.json`.** Optional. An object whose keys are slide ids and whose values are text (at most 20,000 characters each). Unknown keys are refused. The file is stored and synced with the Version, and left out of every channel that leaves the person's devices: a Public link's bundle ([ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)), the files a Demo carries under `presented/` ([ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md)), and fetches under a Presentation's `.present-*` folder so the recorded stream cannot include them ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)).
- **Thumbnails and Comments.** A deck shows itself (no `?view`), so its thumbnail is the first slide the script shows. A Comment pinned on an element under a slide names that slide in its hint; opening the Comment focuses the pin, and the deck script shows the slide that holds it.
- **Older paired devices.** A published event of Kind `deck` is well-formed for sync: a device on v0.78.0 keeps the Version and its files. That release treats every Kind other than `page` with `?view`, and its viewer falls through to highlighted source for an unknown Kind, so it displays the deck's HTML as code until it upgrades.

## Rejected alternatives

- **A deck as an ordinary page of full-height sections, with no Kind.** The Feature reserved `deck` so Public links, Presentations, Demos and the dashboard can treat slides as a Kind of their own; a page cannot refuse a missing slide id or strip `notes.json` from outbound channels by Kind.
- **One HTML file per slide.** Agents would republish every file to change one slide's neighbours; a single entry with sections keeps relative assets shared and matches the Task's suggested shape. The canvas Feature uses one file per screen for a different reason (independent artboards).
- **Notes inside each `<section>` (for example `<aside class="notes">`).** They would sit in the DOM that Presentations record and Public links serve; a separate file is the only shape that outbound channels can leave out without rewriting the HTML.
- **Reveal.js, Slidev or another framework as the format.** Those need their own runtime and CDN surface; Istaryo's script is small, runs under the existing policy, and leaves styling to the agent.
- **Changing the sandbox policy for decks.** Nothing a deck needs requires a new source or flag; changing the policy would affect every Artifact.

## Consequences

Agents publish decks through the same MCP tools as pages, with `kind="deck"` and validated sections.
The dashboard shows a deck in the same frame as a page; slide list, notes beside the slide and full-screen chrome wait for a later Task.
Paired devices that do not yet know Kind `deck` keep its Versions and show the HTML as code until they upgrade.
Speaker notes are available on every paired device that holds the Version, and absent from every share that leaves those devices.

## Invalidation conditions

- If agents need notes that visitors of a Public link can read, add an explicit public-notes file rather than serving `notes.json` in the bundle.
- If a common authoring tool cannot emit top-level `<section id>` slides, reopen the format before teaching that tool in the skill.
- If the deck script's inline size or behaviour collides with a page's own scripts often enough to break decks in practice, move it to a separate origin-served file under a path no Version may use.

## Validation

On Linux (WSL, Python 3.12), `tests/test_artifacts_deck.py` covers: publishing, editing and reading a deck; refusals for no slides and for slides Istaryo cannot tell apart; `notes.json` absent from a Public link bundle, a Presentation-served page and stream surface, and a Demo's carried files; the deck script injected on the entry with the sandbox policy unchanged; the thumbnail URL without `?view`; a Comment hint that names its slide; sync to a peer that keeps every file; and what v0.78.0's viewer would display (highlighted source).
`tests/test_artifacts.py` still refuses Kind `canvas` as reserved.
`tests/test_adr_records.py` and `tests/test_docs_layout.py` pass with this record and the glossary and docs updates.
Windows and macOS have not run these tests yet; a real browser swipe and keyboard pass wait on the dashboard Playwright suite of the follow-up Task.
