---
title: ADR 0417 — The person and Public link visitors comment on Artifact Versions
description: A Comment is pinned to a spot in a Version, or to the whole Artifact, by the person on the dashboard or by a visitor through a Public link; Comments are synced Artifact events that agents read as data and mark addressed, and only the person resolves, reopens or deletes them.
---

- Status: Proposed
- Date: 2026-12-13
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
  - The device opens it, applies the limits (plain text, 2,000 characters, at most 50 Comments per visitor id per link) and stores it. A Comment arriving when no device is online fails, and the viewer says so.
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
Anyone with a link can write up to 50 Comments a visitor id; a determined visitor can draw new ids, so the person can delete Comments, and a revoked link takes no more.
Visitor text now reaches agents, so tool output frames it as quoted data.

## Invalidation conditions

- If visitors abuse Comments beyond what deleting them handles, add a per-link switch to turn visitor Comments off, or a total cap per link.
- If pins on later Versions land on the wrong element often, anchor by more than a CSS path (text around the element, its position among siblings).

## Validation

Proposed: not built yet. It will be built under Feature T-58av6.
