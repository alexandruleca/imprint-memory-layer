---
title: ADR 0518 — The Android app records a meeting in a microphone foreground service
description: The phone records the room as mono WebM/Opus with MediaRecorder in a foreground service of type microphone, straight into the recording's folder, also with the screen off; stopping hands the upload to a one-time job that needs the network and retries until the exchange completes.
---

- Status: Proposed
- Date: 2026-12-19
- Scope: The Android app on the Android Feature branch
- Related: [ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md) (a paired device transcribes), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (resumable audio transfer), [ADR 0516](0516-android-hosts-the-satellite-dashboard-only-while-unlocked.md) (the unlocked Activity), [ADR 0517](0517-a-satellite-is-sent-only-the-recordings-it-holds.md) (what comes back)

## Context

Task T-ryb7q builds the phone side of [ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md): the person records a meeting in the room on the phone, and a paired laptop transcribes and diarizes it.
A meeting lasts an hour or more, and the phone's screen turns off and locks meanwhile.
The Activity that hosts the dashboard stops with the screen and closes its WebView and loopback server ([ADR 0516](0516-android-hosts-the-satellite-dashboard-only-while-unlocked.md)), and the sync service stops with it.
On Android 14 and later, a service that uses the microphone in the background must be a foreground service of type `microphone`, started while the app is visible, with `RECORD_AUDIO` granted.
A recording's audio already travels in 1 MiB pieces that resume from the bytes the other device holds, and becomes the recording only when its size and SHA-256 match ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md)).
The laptop transcribes WebM, Ogg or WAV with PyAV (`recordings.split_channels`); a dashboard recording is stereo, the microphone on the left and the computer's audio on the right.
Android does not let an app capture the audio of another app's call: playback capture covers only apps that allow it, and never voice calls.

## Decision

**A foreground service of type microphone records.**
The person starts a recording on the unlocked app's Recordings page, after confirming that everyone in the room knows; the app asks for the microphone permission the first time.
`RecorderService` runs in the foreground with an ongoing notification that has a Stop action, and holds a partial wake lock while it records.
It keeps recording with the screen off, the app closed or the phone locked, until the person stops it on the page or in the notification, the recorder fails, or the audio reaches `audio.max_file_size_mb`.

**MediaRecorder writes mono WebM/Opus straight into the recording's folder.**
The recording is created first with `recordings.start`, so it is `recording` while the audio grows and is listed to no paired device.
MediaRecorder writes 48 kHz mono Opus at 32 kbit/s, about 14 MB an hour, to `recordings/<id>/audio.webm`; stopping calls `recordings.stop`, which names the paired device that transcribes it.
The laptop takes a recording with one channel as the room alone: it is transcribed and diarized as the microphone, and no copy of it passes for the computer's audio.
A recording whose process ended while it recorded is stopped when the app's process next starts, with the audio written until then; one with no audio is removed.

**Stopping hands the upload to a one-time job.**
The app enqueues a WorkManager job, expedited while the system's quota allows, that needs a network connection and holds sync for up to nine minutes.
It succeeds when every active pair has finished an exchange that began after it started, and otherwise retries with exponential backoff from 30 seconds.
A network that drops mid-transfer stops the exchange; the next one resumes from the bytes the laptop holds.

**The app says what it cannot record.**
The page says that Android does not let apps record call audio from other apps, such as the phone, Meet, Zoom or Teams, and that such a call is recorded on the laptop.

## Rejected alternatives

- **Record with AudioRecord and encode Opus in the app.** MediaRecorder writes WebM/Opus itself from Android 10, and the app's minimum is Android 11.
- **Record to a temporary file and copy it into the recording on stop.** It would hold the audio twice for no gain, and a recording that ended with the process would be harder to find.
- **Keep the service running as a data-sync foreground service to upload after stopping.** Android 12 and later restrict starting foreground services from the background, and the service would have to watch the network itself; WorkManager waits for the network and retries.
- **Stream the audio to the laptop while recording.** [ADR 0512](0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md) rejected it: it needs the laptop online for the whole meeting.
- **Capture call audio with playback capture.** It cannot capture voice calls or apps that do not allow it, which covers the calls the person means.

## Consequences

- A meeting recorded on the phone keeps recording with the screen off and reaches the laptop without the person opening the app again, once a network is there.
- The phone holds the audio until the person deletes it on a laptop; about 14 MB an hour.
- The notification shows that the microphone is in use for as long as it records, as Android requires.
- A call held on the phone cannot be recorded by the phone.
- A recording in progress is lost after its last write if the process is killed; the audio written until then is kept, and the laptop indexes it on arrival.

## Invalidation conditions

- If Android stops letting a foreground service of type microphone record with the screen off, then the recorder is redesigned, and this record is superseded.
- If the transfer of a recording often outlasts the job's limit on real networks, then the upload moves to a long-running worker, and this record is amended.
- If the person wants the phone to record calls and Android offers a way, then this record is reopened.

## Validation

To be completed by Task T-ryb7q with the JVM, Python and emulator checks.
