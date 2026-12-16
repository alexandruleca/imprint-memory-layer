---
title: ADR 0457 — A deck is HTML slides shown one at a time
description: Kind deck is an HTML entry whose top-level sections are slides with ids of their own; a script of Istaryo's lays each out at 1280 x 720 and shows one, scaled to the frame; a Version names its speaker notes apart from its files, so nothing made for others can hold them.
---

- Status: Amended
- Date: 2026-12-16
- Amends:
  - [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) — Kind `deck` is published, and its Version names speaker notes apart from its files
  - [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — a deck's speaker notes are not among the files a bundle is made from
  - [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) — a Comment pinned on a deck slide names that slide
  - [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — the Artifact origin never serves a deck's speaker notes, so a presented page cannot read them
  - [ADR 0419](0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) — a Demo of a deck carries its files, which do not include the speaker notes
- Amended by: [ADR 0470](0470-a-deck-presentation-names-the-slide-in-each-chapter.md) — a Public link runs the same deck script and follows slides by id
- Related: [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md) (the sandbox, unchanged), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) (paired devices get the notes), [ADR 0409](0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md) (the thumbnail is the first slide)

## Context

[ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) reserved Kind `deck` for slides.
Agents publish slides as a page of full-height sections today, which nobody can present from: there is no single slide to show, name or comment on.
Alex settled on 2026-12-16 that decks come before design canvases, and that speaker notes never leave through a Public link, a Presentation or a Demo.

A paired device may run an older release.
v0.78.0 answers a Public link by packing every file that the Version's `published` event lists, whatever its Kind.
A rule that only newer releases know cannot keep a file out of what that device sends.

## Decision

**The entry is one HTML file, published with `kind="deck"`.**
HTML alone stays a page.
A slide is a `<section>` directly under `<body>`, with an `id` of its own: a letter, then letters, digits, `_` or `-`, at most 64 characters.
Its title is its `data-title`, else its `aria-label`, else its first heading, else its `id`.
Istaryo reads slides with the parser that Comments use for their spots.

**A publish or an edit that is no sound deck is refused, with what to change.**
That covers a deck without slides, a missing, malformed or repeated `id`, and a `<section>` without its closing tag, which would swallow the slides after it.
A deck stays a deck until a publish names another Kind, so a broken edit never turns it into a page.

**Istaryo's script shows the slides.**
The Artifact origin adds `deck.js` to the entry as an inline script, as it adds the pin tool, under the same policy and sandbox flags.
It lays out every slide at 1280 x 720 CSS pixels, scales it to fit the frame and centres it.
The slides not shown stay laid out but unseen, so a chart on one has its size when its turn comes.
Arrow keys, Page Up, Page Down, Space, Home, End and a horizontal swipe move between slides; a key the slide itself uses is left to it.
The script tells the dashboard its slides and which one is shown, and shows the one the dashboard asks for.
The pin tool draws the pins of the shown slide only, and opening a Comment shows its slide.

**Speaker notes are `notes.json` to agents, and apart from the files in the record.**
Agents write and read one file, `notes.json`: an object from slide id to text, at most 20,000 characters a slide.
The `published` event holds it as `notes: {sha256, size}`, beside `files` and not in it.
Everything made for others is made from `files`, so it has no notes to leave out, also on a device that does not know decks.
The person, their agents, the CLI, a download, a restore and paired devices get both.
A publish that would make the notes an ordinary file is refused: a name such as `slides/notes.json`, or another Kind while the deck has notes.

## Rejected alternatives

- **List `notes.json` with the files and leave it out of each bundle, Presentation and Demo.** This was the first version of the change. A paired v0.78.0 device that answers the link sends every listed file, notes included. The filters also removed a file of that name from ordinary pages.
- **Notes inside each slide, such as `<aside class="notes">`.** A Public link serves that HTML and a Presentation records the page, so both would carry them.
- **A page of full-height sections, without a Kind of its own.** Istaryo could then neither refuse a slide without an `id` nor know that a file holds notes.
- **One HTML file per slide.** Styles, fonts and scripts would be repeated or loaded again in each, and reordering slides would mean renaming files.
- **Slides laid out at the size of the frame.** Text would wrap differently on a phone, in the dashboard and on a projector, and the agent could check none of them.
- **Hide the other slides with `display: none`.** A chart or diagram drawn in a hidden slide measures a width of zero.
- **reveal.js or another framework as the format.** Each brings its own runtime, which a deck would load from a CDN or carry as files. What is needed here is 8 KB of script.

## Consequences

- Sizes in `vw` and `vh`, and media queries, follow the frame and not the slide. Agents size slides in pixels, `rem` or per cent.
- What stands directly under `<body>` and is no slide is not shown.
- A paired device on v0.78.0 keeps every Version, shows the deck's HTML as code and never lists its notes. An edit made there publishes an ordinary page without the notes; the deck's own Versions keep theirs.
- A Version stored by this release has a field that the projection of older ones lacks, so each store is projected again once after the update (fold version 3).
- A search finds the text of the slides, not of the notes.
- A Public link has no deck script yet: visitors see the slides below each other, as on a page.
- An ordinary page may still have a file called `notes.json`, which is shared like its other files.

## Invalidation conditions

- If visitors are to read the notes, publish them as a file of the deck under another name; do not move `notes` into `files`.
- If agents often need slides of another shape than 16:9, let the entry name its size.
- If authors' own scripts or styles often break under `deck.js`, show the deck in a frame inside a page of Istaryo's.
- If no paired device can still run v0.78.0 or older, the notes may be listed with the files under a flag; until then they stay apart.

## Validation

On Linux (WSL), `tests/test_artifacts_deck.py` publishes, edits, reads and restores a deck, checks each refusal, and searches a Public link's bundle, what the origin serves to a presented page, and a saved Demo for the text of the notes.
One test runs the released v0.78.0 code from the repository's history: it keeps every Version and file, shows the source, and its own Public link holds no notes.
`imprint/ui/tests/artifact-deck.spec.ts` runs the script in Chromium: the scaling, the keys, a Comment that opens its slide, and a swipe on a screen 390 pixels wide.
Not verified: Safari, Firefox and macOS.
