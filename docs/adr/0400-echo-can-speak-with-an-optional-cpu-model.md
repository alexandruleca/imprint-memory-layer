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
Operators provision the optional dependencies and weights outside Imprint distributions.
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
A clean Linux x64 WSL installation fetched all nine asset files, then revalidated the same cache with external networking disabled.
The integration run used a Ryzen AI Max+ 395 with four speech threads, the bundled LFM engine and Qwen3.5-4B Q4_K_M loaded into memory on CPU.
Linux network namespaces restricted the run to loopback.
Replayable Chat fixture text traversed the real Echo WebSocket and synthesized through Supertonic, with the harness acknowledging each PCM event.
The measurements start at typed submission. They measure delivery to the WebSocket reader and exclude physical speaker and browser latency.

| Fixture | Time to first PCM | Total time inside speech worker calls | Audio delivered | Peak speech process RSS |
| --- | ---: | ---: | ---: | ---: |
| English, cold speech worker | 1.75 s | 2.21 s | 5.62 s | 496 MiB |
| Romanian, warm speech worker | 0.63 s | 1.37 s | 8.90 s | 500 MiB |

The English fixture begins “I found two notes about the backup.” The Romanian fixture begins “Am găsit două notițe despre copia de siguranță.”
The longest interval between delivered audio events was 0.46 s for English and 0.74 s for Romanian.
The fixtures fit within a single playback credit window. Existing tests also hold the window full to check backpressure and stop behavior.
Separate cold Chat turns generated both fixtures word for word with real Qwen inference.
For English, first text arrived at 108.36 s and first PCM at 111.10 s.
For Romanian, first text arrived at 102.35 s and first PCM at 105.67 s, with 2.71 s spent in speech worker calls.
The isolated Romanian smoke used a 240 s harness timeout after an earlier follow-up did not complete within the test window.
Cold Chat prefill dominated response latency.
Native Windows and Apple silicon macOS trials and physical speaker latency remain pending.
