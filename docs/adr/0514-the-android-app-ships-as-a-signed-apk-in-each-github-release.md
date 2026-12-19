---
title: ADR 0514 — The Android app ships as a signed APK in each GitHub release
description: Every release builds, tests and signs the Android app with the desktop's version and attaches the APK to the same GitHub release; the version code orders dev builds before their stable release, the signing key lives in GitHub secrets with a copy outside GitHub, the app updates itself on its update channel, and Google Play comes later.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0108](0108-installations-opt-in-to-dev-builds-in-settings.md) (the update channel), [ADR 0202](0202-stable-releases-submit-the-extension-to-the-chrome-web-store.md) (store jobs that skip without secrets), [ADR 0335](0335-releases-start-only-by-hand.md) (releases start by hand), [ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md) (the satellite), [ADR 0515](0515-only-a-publishing-run-signs-the-apk-with-the-release-key-outside-gradle.md) (how the job signs, and no release without the APK), [building](../building.md)

## Context

On 2026-12-19 the person chose to distribute the Android app as an APK from GitHub Releases first, with Google Play later, and to automate its release as the Chrome extension's is.
They asked the session that implements the release to generate the signing key and put it in the repository's GitHub secrets.

Releases start by hand: `release.yml` computes the version from conventional commits and starts `build-release.yml` ([ADR 0335](0335-releases-start-only-by-hand.md)).
That workflow builds and tests each piece in its own job, and its `publish` job checks the full set of files, writes `SHA256SUMS` and creates the GitHub release.
A `vX.Y.Z-dev.N` prerelease comes from `dev`, a stable release from `main`.
Store jobs run after `publish` and skip with a warning when their secrets are missing ([ADR 0202](0202-stable-releases-submit-the-extension-to-the-chrome-web-store.md)).
Desktop installations follow `update.channel`, `stable` or `dev` ([ADR 0108](0108-installations-opt-in-to-dev-builds-in-settings.md)).
The repository is public, so its releases can be read without a token.

A satellite only pairs with a desktop that understands it ([ADR 0509](0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)), so the phone and the laptops should run releases that know each other.

## Decision

**One release, one version.**
A new `android` job in `build-release.yml` runs on the self-hosted Linux runner, in a container image pinned by digest with JDK 17 and the Android SDK.
It runs the app's JVM tests and the Python sync core's tests in satellite mode, then builds the release APK.
It signs with `apksigner` (signature schemes v2 and v3) and checks that the certificate matches the one pinned in the repository and that the APK stays under a size cap.
It uploads `istaryo-android-arm64.apk`.
The `publish` job adds the APK to the files it requires and to `SHA256SUMS`, so it is part of the same GitHub release, prerelease or stable, with the desktop's version.

**Version code.**
`versionName` is the release's version.
`versionCode = ((MAJOR × 1000 + MINOR) × 1000 + PATCH) × 100 + (dev ? N : 99)`.
For example, 0.81.0-dev.3 is 8,100,003 and 0.81.0 is 8,100,099.
A dev build therefore updates to the stable release of its version, and a stable release to the next version's dev builds.

**The signing key.**
The session that builds the release job generates the key once and stores it as the GitHub secrets `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`.
GitHub secrets cannot be read back, so a recoverable copy is kept outside GitHub, in a place the person names, and the session says where it is.
The key and its passwords are never printed, committed or sent anywhere else.
Without the signing secrets the job builds and tests but signs and publishes nothing, with a warning, and `publish` then leaves the APK out.
Test runs (`workflow_dispatch`, version `v0.0.0-test`) sign with a debug key and publish nothing.

**Updates from the app.**
The app follows `update.channel`, `stable` or `dev`, as a desktop does.
Every few hours it checks GitHub Releases and downloads a newer APK.
It installs it through Android's PackageInstaller only after checking its SHA-256 against the release's `SHA256SUMS` and that its signing certificate is the installed app's.
The person confirms each update; Android asks once for the permission to install apps from this source.
The releases are public, so Obtainium and similar tools work too.

**Google Play later.**
A `play-store` job after `publish`, for stable releases only, will send an Android App Bundle to the internal track and skip with a warning when its secrets are missing, on ADR 0202's pattern.
With Play App Signing on the existing key, APK and Play installations can update each other.

## Rejected alternatives

- **Google Play first.** Its review and account setup would delay the first build. The person chose the APK first.
- **A release of its own for the app, with its own version.** The phone and the laptops could then run releases that do not know each other's handshake.
- **A key generated per build or kept only in GitHub.** An APK signed with another key cannot update the installed app, and GitHub secrets cannot be read back if the key is needed elsewhere.

## Consequences

- Every release, dev or stable, carries an APK the phone can install and update to.
- Losing the key means no update can install over the app, and every phone must reinstall. For a satellite that is bearable, because its data comes back by sync. Scheme v3 allows rotating the key later.
- A dev build number above 98 does not fit the version code; such a version needs this record amended.
- An emulator smoke in CI that installs the APK and pairs it with a local backend and relay, as the extension's smoke does, comes later. It needs KVM on the runner, which is to be checked on bedrock.

## Invalidation conditions

- If the app moves to Google Play as its main channel, then the in-app updater is switched off for Play installations, and this record is amended.
- If releases stop being public, then the updater needs a token, and this record is reopened.
- If the phone and the desktop need separate release cycles, then the version-code scheme and the shared release are reopened.

## Validation

Proposed: nothing is built yet.
`release.yml` and `build-release.yml` (the extension, `publish` and store jobs) were read on `dev` at 31ebc441 on 2026-12-19.
Task T-dfp0m builds the job and generates the key; Task T-sc9dn builds the in-app updater.
