---
title: ADR 0484 — Remembering a fact does not schedule an alert
description: Echo narrows the tools for a request to remember a fact before the model sees the clock or invents a time.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md) — enforce the distinction between remembering a fact, taking a Note and setting a reminder
- Related: [ADR 0158](0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md), [live voice](../live-voice.md)

## Context

Qwen3.5-4B on CPU turned a request to remember a database decision into a daily reminder.
The clock supplied by Chat and the arguments the model invented both looked like valid times.
With just the reminder tool removed, the model saved the decision and started a ten-minute timer.

## Decision

Classify a direct English request such as “Remember that our API uses JSON Web Tokens” against the current user message before adding time context.
When it has no time or alert cue, offer only `store` and `kg_add` in Chat and only `take_note` in read-only voice.
Explain the memory limitation and offer a Note in voice.
Check the same allowlist at execution on every round, including calls a model emits without a matching schema.
“Remind me tomorrow at 9” and “Remember to call Dan at 3pm” keep the ordinary scheduling tools.

## Rejected alternatives

- Stronger instructions alone still allowed the local model to invent an alert.
- Removing only `set_reminder` left other scheduling tools open to the same mistake.
- Trusting the time in tool arguments would accept the model's invented time.

## Consequences

The rule applies to the tool-capable providers.
It deliberately recognizes a small set of imperative English forms.
Other languages, indirect phrasing and statements that contain time cues still rely on normal tool selection.
A direct request combining a fact with unrelated work may need a second turn.

## Invalidation conditions

Revisit the rule if intent detection covers more languages or a provider can reliably enforce tool selection directly from the user's words.

## Validation

`tests/test_echo_notes.py` exercises both schemas and unoffered calls without a model.
With Qwen3.5-4B Q4_K_M on CPU, three Chat trials stored the decision and three read-only trials took or offered a Note.
None scheduled an alert.
Both control requests set reminders at the requested local times.
[Live voice](../live-voice.md) describes the disposable trial.
