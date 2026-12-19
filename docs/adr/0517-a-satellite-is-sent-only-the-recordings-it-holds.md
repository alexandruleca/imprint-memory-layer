---
title: ADR 0517 — A satellite is sent only the recordings it holds
description: With recordings sync on at both ends, a laptop sends a satellite newer versions of the recordings the satellite lists, such as the transcript of a meeting the phone recorded, and never its own meetings or their audio.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (recordings travel between devices), [ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md) (the satellite), [ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md) (a paired device transcribes a satellite's recordings), [ADR 0518](0518-the-android-app-records-a-meeting-in-a-microphone-foreground-service.md) (the phone's recorder)

## Context

A phone's recording reaches a laptop only while `sync.recordings` is on at both ends ([ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md)), so the Android app turns it on for itself.
Recordings sync sends every finished recording a device holds, with its audio, to a peer that lacks it (`recording_sync.manifest` and `sync_delta.wanted`).
A laptop's own meetings would then all go to the phone: a recording may be up to `audio.max_file_size_mb` (1 GiB by default), and a laptop that has recorded meetings for months holds many.
A satellite takes only the person's small datasets ([ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)); a library of meeting audio is not one of them.
What the phone needs back from a recording it made is its newer version: the status, the transcript, the parts by speaker and the speakers' names.

## Decision

**A laptop sends a satellite only the recordings the satellite lists in its manifest.**
When the peer is a satellite, the recording keys a laptop sends are those whose recording the satellite's manifest names, by id, with or without `#audio` or `#part` (`sync_delta.satellite_recordings`).
A recording the phone made and sent is listed there, so its transcribed version comes back; a recording made elsewhere is never sent.
The direction from the satellite is unchanged: it sends every finished recording it holds.
Deletions are unchanged: a recording deleted on either device is deleted on the other.

## Rejected alternatives

- **Send a satellite every recording without its audio.** The phone would show the laptop's transcripts too, but the details, transcript and parts of each recording would still fill it, and a later choice to send their audio would follow; nothing on the phone asks for them yet.
- **Leave `sync.recordings` off on the phone and send its recordings another way.** It would duplicate the resumable, checksummed transfer recordings sync already has ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md)).

## Consequences

- The phone holds its own meetings and their transcripts, and none of the laptop's meetings.
- A laptop's meeting cannot be read on the phone; a later decision can add that, for example without audio.
- A recording the phone deleted, or never held, is not offered to it again, since the laptop sends only what the phone lists.

## Invalidation conditions

- If the person wants the laptop's meetings on the phone, then a satellite is sent them under a new rule, without their audio unless asked, and this record is amended.
- If a satellite starts to transcribe ([ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md) amended), then this record is reopened with it.

## Validation

`tests/test_satellite_sync.py` reconciles a laptop holding its own meeting and a transcribed phone meeting: a satellite peer is sent only the phone's, an older desktop peer both.
`tests/test_android_satellite.py` sends a phone recording to a laptop in pieces, drops the transfer after two and resumes it, and checks the size and SHA-256 on arrival.
