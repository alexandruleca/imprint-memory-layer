---
title: ADR 0400 — Echo can speak with an optional CPU model
description: Echo can use Supertonic 3 for local Chat speech in a separate Python environment.
---

- Status: Accepted
- Date: 2026-12-06
- Scope: Optional speech output for the local Chat route.
- Related: [ADR 0043](0043-live-voice-and-echo-companion.md), [ADR 0071](0071-each-look-speaks-in-its-own-voice.md), [ADR 0092](0092-voice-generation-follows-playback.md)

## Context

Echo uses LFM2.5 Audio for recognition, standalone phrase synthesis and interleaved replies.
The CPU audition for Task T-t8bwd found that a Supertonic 3 process with four threads synthesized the English and Romanian test sentences in 1.10 s and 1.40 s after warming up on a Ryzen AI Max+ 395.
Those sentences generated 5.7 s and 8.8 s of audio, respectively.
These were direct synthesis timings before Echo integration.

## Decision

Give the local Chat route an optional Supertonic 3 speech backend.
Use the archived MIT SDK in a user-installed venv with CPU ONNX Runtime, separate from Imprint’s platform-specific ONNX Runtime.
The documented asset install fetches only the pinned OpenRAIL-M model files and verifies their sizes and SHA-256 digests before replacement.
Imprint ships neither the optional dependencies nor the weights in its distributions.
The API owns a private stdio worker with downloads disabled and passes text one phrase at a time.
The API resamples its mono output to the existing 24 kHz PCM16 protocol and emits bounded chunks under the existing playback credit.
A stop can terminate a phrase in progress by reaping its worker.
Keep LFM as the default, the recognizer and the interleaved model.

## Rejected alternatives

ZONOS3-Mini could produce a first PCM chunk in under 1.3 s on the audition machine, but the tested CPU configuration took 19.94 s and 26.57 s to finish the English and Romanian fixtures.
It fell behind playback in both cases.
Using Supertonic in Imprint’s own Python would couple its CPU ONNX dependencies to Imprint’s existing platform and GPU choices.

## Consequences

The separate environment adds operator setup and about 400 MB of weights.
One complete phrase must be synthesized before its first PCM event.
The archived upstream is no longer maintained, so continuing to offer it depends on Imprint being able to maintain the integration.
Romanian pronunciation for synthesized replies does not change recognition accuracy for Romanian microphone input.

## Invalidation conditions

If a maintained bilingual model matches the latency and footprint under Echo’s real playback workload, reopen the model choice.
If the archive, model terms or optional dependencies no longer permit safe provisioning, remove the opt-in backend until a replacement is verified.

## Validation

Focused worker and WebSocket tests check resampling, audio events, phrase order, cancellation and missing asset feedback.
A standalone Linux x64 WSL trial produced audible-length PCM in English and Romanian with the real archived assets.
Native Windows and Apple silicon macOS trials remain pending.
