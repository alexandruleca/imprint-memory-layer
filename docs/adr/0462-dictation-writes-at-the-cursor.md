---
title: ADR 0462 — Dictation writes at the cursor
description: A local dictation session writes successive phrases into the open Note or Chat draft and releases the microphone on Stop.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Dashboard Notes and Chat in the desktop app and local browser
- Amends: [ADR 0454](0454-try-eek-whisper-for-romanian-and-english.md) — the same recognizer also serves continuous dictation, with explicit installation in the dashboard
- Related: [ADR 0069](0069-echo-opens-the-microphone-only-on-the-users-intent.md) (microphone choice), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (dashboard secret), [ADR 0441](0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) (Note storage)

## Context

T-y3m6z asks for typing and speaking in one field, through pauses and beyond 30 seconds.
Echo treats each pause as the end of a question and can act on its transcript.
A person dictating into Chat must be able to correct the text before sending it.

## Decision

Use a separate same-origin loopback WebSocket at `/api/voice/dictation`.
Check the browser origin and the dashboard secret in the opening exchange, before accessing the model.
The secret travels in the first message and stays out of the URL.
An explicit install action uses the pinned Eek Whisper files with byte progress.
Start only loads local files, verifies them before capture, and holds one recognizer until the connection closes.
Echo can select that same recognizer independently.

Use the microphone selected for Voice and the existing 20 ms capture worklet.
A pause of 18 quiet frames submits a phrase for transcription and leaves capture running.
Cut uninterrupted speech before the 30-second WAV limit, carry the last second into the next phrase, and trim matching words only at that boundary.
Process phrases in order and drop the audio after recognition.
Stop closes the microphone immediately and waits for the last phrase.
Insert each result at the live caret through the editor's normal input event.
The Note autosaves and the Chat message stays a draft.

## Rejected alternatives

- Reusing an Echo conversation would let each pause submit a question.
- Recording a meeting for later transcription would write the person's speech to disk and delay insertion until Stop.
- Holding the initial cursor position would put phrases before words typed while recognition was running.

## Consequences

The person can pause to type and resume speaking.
No dictation audio goes into a recording, chat history or a Note.
Leaving the editor discards any phrase still pending.
There is one dictation session per dashboard service.
An open Echo conversation or a recording takes priority when the person asks to dictate.
A meeting normally uploads every five seconds, so the service expires a recording's microphone claim after a minute without a piece to recover from a closed window.
A slow recognizer can fall behind and different spellings on either side of a cut can repeat a word.
The page reports a backlog of eight phrases and stops capture to bound memory.

## Invalidation conditions

If recognition routinely exceeds two seconds after a pause on Northrend, revisit inference speed and the model choice.
If the recognizer exposes reliable streaming word boundaries, replace the overlap and text matching with those boundaries.

## Validation

On Linux x64 in WSL, the socket tests cover origin and secret checks, microphone contention, installation progress, invalid audio and multiple phrases without files.
Chromium tests with simulated audio cover mixed typing, a 36-second pause, a 34-second phrase across the WAV limit, Stop and a Chat draft that stays unsent.
They do not measure microphone hardware, recognition accuracy or latency with real model weights.
Native macOS and Windows runs of these changes remain unverified.
