---
title: ADR 0373 — Land pull request notes travel to devices without the checkout
description: A verified Land note supplies the open pull request link on a paired device without a project checkout, and the strip puts inconclusive local checks last.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — the open pull request link can travel without a checkout
  - [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — only confirmed landing waits count, and local unknown answers appear last on the strip
  - [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md) — the latest open pull request note can supply the link when the checkout is elsewhere
- Related: [ADR 0253](0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md), [ADR 0302](0302-a-read-answers-landing-from-what-it-knows-and-refreshes-the-rest-in-the-background.md), [Dispatcher landing](../dispatcher/landing.md)

## Context

On December 4, a paired device with no checkout for a project showed 73 Done Tasks under **unknown here**.
Six of them already had open pull requests Land had announced on the Board.
The landing cache could report unknown even though the next action was available locally in the Task's comments (T-fzem5).

## Decision

A device can show **waiting for your merge** from Land's latest open pull request note when the pull request number and the link's repository match the note and the project source recorded on the Board.
Updates can replace an open note, and subsequent closure or deployment notes clear it.
A trusted landed answer takes precedence.
A cached-only read can use the note without Git and still serves a locally stored answer when it has no better result.
The note supplies display information and the next action without becoming a cached Git observation for Blockers.
The Dispatcher strip groups confirmed open pull requests together and keeps each link on its Task chip.
It shows inconclusive landing checks last, only for local checkouts.
Those checks stay out of Mend and the confirmed landing counts.

## Rejected alternatives

Hiding every unknown answer from the strip would also hide stale local checkout checks.
Keeping all unknown answers in the main group would preserve the crowding that obscured waiting pull requests.

## Consequences

Paired devices can show an actionable link without cloning the repository or querying GitHub on the reading thread.
A project without a recorded GitHub remote must wait for that record or for a trusted landing result.
The display can follow only the latest state Land has recorded on the Board.

## Invalidation conditions

If Land starts recording a structured and portable pull request state, use that record for these reads and keep compatibility with older notes while they remain in use.

## Validation

Linux tests exercised a local checkout, a device without the checkout, a cached-only read, note and repository validation, and a locally stored answer across a cache reset.
Native Windows and macOS execution remain unverified.
