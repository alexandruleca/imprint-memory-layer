---
title: ADR 0516 — Android hosts the satellite dashboard only while unlocked
description: An authenticated Android Activity owns the local WebView and its credential, while background sync uses the shared Python core and a Keystore-wrapped pair secret.
---

- Status: Proposed
- Date: 2026-12-19
- Scope: The Android satellite app on the Android Feature branch
- Related: [ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md) (satellite exchange), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (agent grant), [Android spike](../evidence/2026-12-19-android-spike.md)

## Context

Task T-4a5sn needs local editing offline, sync while the app is closed and confirmation for each action on a laptop's agents.
The spike showed that the Python sync implementation runs under Chaquopy.
Its development Activity took commands in launch extras and the pair store wrote the secret directly.
An exported launcher can receive another app's intent, and a loopback port can receive requests from other apps on the phone.
Neither caller identifies the person.

## Decision

The Android Activity opens the satellite dashboard only after a strong biometric or device credential through the system prompt.
The app requires Android 11 or later to allow both authenticators together.
Stopping the Activity invalidates pending confirmations, destroys the WebView and closes its loopback server.
The scanner uses JourneyApps ZXing and returns a code to the Activity, which unlocks again before connecting.
An authenticated offer needs approval on the phone before its data can leave.

Gradle builds the existing static dashboard with pinned Node and the npm lock file, packaging the satellite page and static bundles.
The Python adapter serves that page and its assets on a random IPv4 loopback port.
It checks the Host, Origin and per-unlock dashboard secret on every data request, including reads.
The WebView restricts navigation and resources to the local server.
HTML Artifact previews have no script privileges.
Agent answers, messages and stops have no HTTP endpoint.
The host accepts a prompt from its dashboard page, binds the payload to one fresh system authentication and calls the existing live link, where the laptop enforces its grant.

A foreground service and periodic WorkManager job share one Python sync owner.
The owner can operate without the UI.
The phone wraps each pair secret with an Android Keystore AES-GCM key, binding it to the pair ID and using a fresh IV for each write.
The key allows background sync after the device's first unlock.
Desktop stores keep their existing format.

## Rejected alternatives

- Requiring biometric authentication on every use of the wrapping key would prevent unattended periodic sync.
- A WebView JavaScript interface would also be visible to child frames, including previews of files supplied by other devices.
- Keeping the spike's launch extras would let another app submit commands through the exported Activity.

## Consequences

The UI works from app-private stores even without a connection.
The first version uses one local workspace, so pairing more than one laptop combines the data those pairs share.
Only the satellite route and its narrow API are available.
Registry entries stay in the local store and are never applied to client folders here.
Leaving the Activity loses unsaved editor text.
An attacker controlling the app process could use the background key and read the synchronized data.
The development spike's plaintext pairings cannot be used with this key.

## Invalidation conditions

If Android no longer allows the periodic worker to use the key after first unlock, revisit the background delivery guarantee.
If an Artifact needs active scripts, isolate its origin and revalidate the native confirmation boundary before enabling them.
If the phone supports separate local workspaces, scope every read, edit and action to the selected workspace before exposing that choice.

## Validation

On Linux under WSL, Gradle built the arm64 APK and ran the JVM tests for one-use confirmation, cancellation and pair-bound wrapping.
Python tests exercised the loopback credential, local edits, shared worker and satellite exchanges.
Playwright exercised the mobile route at 360 pixels and the desktop QR.
On an Android 16 x86_64 emulator running the arm64 APK with ARM translation, the virtual camera read a test QR and the paired exchange brought the laptop's Task to the phone.
A screen-lock confirmation delivered a pending permission answer after a canceled attempt left it waiting.
Physical arm64 hardware, a biometric sensor and system scheduling over an extended idle period remain untested.
