---
title: ADR 0512 — A paired device transcribes the recordings a satellite makes
description: A device can be set not to transcribe its own recordings; it names a paired device that does, which transcribes the recording when it arrives untranscribed and sends the transcript back as the recording's newer version.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0138](0138-memories-that-wait-for-llm-tagging-travel-to-a-paired-device-that-tags.md) (tagging left to a paired device), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (recordings travel between devices), [ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md) (the satellite), [audio ingestion](../audio-ingestion.md)

## Context

A phone's microphone records a meeting in the room well, so the person wants to record on the phone and get the transcript.
Transcription and speaker diarization run on models a phone does not hold; the downloaded models on Northrend take 30 GB, and Echo's audio worker refuses arm64 (`voice_runtime.py:29-34`).

Today, stopping a recording always queues transcription on the same device (`api_stop_recording`, `api.py:859-872`).
With `sync.recordings` on at both ends, a finished recording travels to the other device: `stopped`, `ready` or `failed`, audio in resumable 1 MiB pieces, then details and transcript ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md), `recording_sync.py`).
A received recording that was never transcribed stays so, because nothing on the receiving device queues it.

LLM tagging already works this way between devices: with `tagger.llm` off and `tagger.peer` on, new memories wait for a paired device that tags, and the tags come back by sync ([ADR 0138](0138-memories-that-wait-for-llm-tagging-travel-to-a-paired-device-that-tags.md)).

## Decision

**A device may leave transcription to another.**
A device-local setting says whether this device transcribes its own recordings. It is on by default, and off by default on a satellite.
With it off, stopping a recording queues nothing. The recording keeps the status `stopped` and names the paired device that will transcribe it: the person's home device ([ADR 0510](0510-a-linked-device-searches-chats-and-ingests-for-a-satellite.md)) at the time it stopped.
The person can name another paired device for a recording that waits.

**The named device transcribes what arrives.**
When a recording arrives untranscribed and names this device, it queues the transcription as if it had stopped the recording itself, in the recording's workspace on this device.
Any other device that receives it leaves it alone, so one recording is transcribed once.
The transcript and its segments travel back as the recording's newer version, as recordings already do.
The transcript's memories stay on the devices that take memories; a satellite shows the transcript but takes no memories ([ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)).

**Both ends must sync recordings.**
Turning off transcription on a device requires `sync.recordings` on there, and the named device must have it on too.
The phone says so when the named device does not take recordings, instead of letting the recording wait without an answer.

## Rejected alternatives

- **Transcribe on the phone.** The models do not run there, and an hour of meeting would drain the battery.
- **Stream the audio over the live link while recording.** It needs a laptop online for the whole meeting; a recording made offline would be lost to transcription.
- **Let every receiving device transcribe.** Two laptops would each transcribe the meeting, and the copies' memories would differ and meet again through sync.

## Consequences

- A meeting recorded on the phone gets a transcript once the named device has received it and transcribed it, which needs both online for the audio to pass.
- The person sees on the phone that a recording waits for a named device, and can choose another.
- A desktop can use the same setting, for example a light laptop that leaves transcription to a workstation.
- The phone cannot record call audio from other apps, such as Meet, Zoom or Teams on the phone; Android does not allow capturing it in general.

## Invalidation conditions

- If a transcription model good enough for meetings runs on phones within their battery and memory limits, then a satellite may transcribe locally by default, and this record is amended.
- If recordings stop travelling between devices (ADR 0177 superseded), then this record is reopened with it.

## Validation

Proposed: nothing is built yet.
The stop handler, the recording sync statuses and the tagging precedent were read on `dev` at 31ebc441 on 2026-12-19.
Task T-azb1y builds and tests the setting and the transcription on arrival; Task T-ryb7q builds the phone's recorder.
