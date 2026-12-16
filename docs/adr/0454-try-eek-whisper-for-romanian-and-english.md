---
title: ADR 0454 — Try Eek Whisper for Romanian and English
description: Echo questions and audio transcription can use the same local Whisper model with independent switches and a way back to their previous engines.
---

- Status: Amended
- Date: 2026-12-16
- Scope: Optional CPU trial for Echo microphone questions, recordings and audio files.
- Amends:
  - [ADR 0043](0043-live-voice-and-echo-companion.md) — a microphone question can use a separate recognizer
  - [ADR 0096](0096-cpu-whisper-runtime-for-audio-imports.md) — a gated model in a pinned subfolder is an explicit choice
- Amended by:
  - [ADR 0462](0462-dictation-writes-at-the-cursor.md) — continuous dictation and explicit installation in the dashboard
  - [ADR 0472](0472-choosing-eek-whisper-in-settings-downloads-it.md) — choosing the model in Settings downloads it, and LFM hears until it is there
- Related: [ADR 0178](0178-whisper-large-v3-is-the-default-transcription-model.md) (Large v3 stays the default), [ADR 0137](0137-echo-wakes-on-hey-echo-from-a-hidden-desktop-listener.md) (the wake listener), [ADR 0400](0400-echo-can-speak-with-an-optional-cpu-model.md) (speech output)

## Context

The person asked on T-q14e0 to try the models in daily use and switch back if recognition does not improve.
That request replaces the planned comparison on personal recordings.
Echo's default recognizer works in English.
Recordings and imported audio already use a local CPU runtime for multilingual Whisper.
[Eek Whisper Turbo](https://huggingface.co/eek/whisper-turbo-ro-en) offers Romanian and English weights for that runtime.

## Decision

Use Eek Whisper Turbo as the first dictation engine to try.
Pin revision `dc8a7dccda4981b5b1db498c126f300ee1f8f8a6` and the size and SHA-256 of each of the five files in `ctranslate2-int8/`.
Share one verified cache, with separate controls for two uses.

- `voice.stt_backend=whisper-turbo-ro-en` recognizes microphone questions in an open Echo conversation. The person installs the files explicitly. Validate the WAV and resample to 16 kHz in memory. Load only local files, discard audio after recognition and release the model with the speech session. Reset to restore LFM.
- `audio.model=whisper-turbo-ro-en` selects the same model for audio files and recordings. First use can download it under the existing audio policy. Reset to restore Large v3.

Both paths use CPU int8 and turn off conditioning on earlier text.
Strip the model's window-local speaker labels, including in word timestamps, so diarization remains the only source of recording speaker identities.
Keep the wake listener, speech synthesis and conversation history policy unchanged.

## Rejected alternatives

Making the gated model a default would break transcription for installations without access and apply a bilingual model to other languages.
[Eek Parakeet](https://huggingface.co/eek/parakeet-tdt-0.6b-ro-en) ships a NeMo checkpoint and would require a conversion or another runtime.
Whisper on Vulkan would also need another runtime.
Neither change is needed for this trial.

## Consequences

A person with access can try either use independently and revert it without removing files.
The download is 825,317,645 bytes and requires an authorized Hugging Face account.
Echo still needs its usual setup and may hold both models during a conversation.
A missing or invalid model produces an error and leaves the choice with the person.
This choice establishes no accuracy or latency threshold for continuous dictation in Notes or Chat.

## Invalidation conditions

If day-to-day use is worse or delays make questions impractical, switch back and revisit a GPU runtime or a verified Parakeet conversion.
If the author makes a pinned conversion public, revisit anonymous installation.
If a revision changes the way speaker turns are marked, validate the transcript and word boundaries again before changing pins.

## Validation

Verified the five files against the pinned revision.
In Linux x64 WSL, synthetic English and Romanian speech passed the audio import smoke check, including the language change across a 30-second window.
On both Linux x64 WSL and native Windows x64, the microphone path recognized both synthetic samples offline and reset to LFM in a disposable profile.
Tests cover the gated download error, speaker labels split across tokens, local-only loading, resampling, switching during an Echo conversation and keeping audio out of the stored turn.
No personal recordings, error rate or latency measurements were used.
Physical microphone capture and macOS remain unverified.
