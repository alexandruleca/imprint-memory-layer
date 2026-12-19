---
title: ADR 0515 — Only a publishing run signs the APK with the release key, outside Gradle
description: Gradle builds the Android app's release APK unsigned and without secrets; a networkless container signs it with apksigner and the job checks the signer against the certificate pinned in the repository; only a publishing run gets the release key, every other run signs with a throwaway key, and a release is not published without the release-signed APK.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0514](0514-the-android-app-ships-as-a-signed-apk-in-each-github-release.md) (the APK in each release, its version code and key custody), [ADR 0112](0112-ci-runs-on-the-owners-machines.md) (the trusted runner drives the host's Docker), [ADR 0202](0202-stable-releases-submit-the-extension-to-the-chrome-web-store.md) (store jobs warn and skip without their secrets), [building](../building.md#android-app)

## Context

[ADR 0514](0514-the-android-app-ships-as-a-signed-apk-in-each-github-release.md) proposes an `android` job in `build-release.yml` that signs the APK with `apksigner`, checks its certificate against one pinned in the repository, signs test runs with a debug key, and, without the signing secrets, signs nothing and leaves the APK out of the release.
Task T-dfp0m, which builds that job, asks instead that the `publish` job fail when the APK is missing, that no secret appear in logs or the repository, and that a manual test build pass without publishing.

The release key exists as the repository secrets `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`.
An APK signed by another key cannot update an installed app.

Building the app runs Gradle, the Android Gradle plugin and Chaquopy, which download plugins, libraries and Python packages while they build.
Gradle's usual way to sign, a `signingConfig` fed with the keystore and passwords through properties or environment variables, puts the key inside that process.

The trusted Linux runner drives the host's Docker, so the job runs containers by copying files in and out with `docker cp`, as the voice-engine build does ([ADR 0112](0112-ci-runs-on-the-owners-machines.md)).
GitHub starts a manual run only for a workflow on the default branch, and `build-release.yml` builds every platform and accepts only `main` and `dev`.

## Decision

**The build has no key.**
Gradle builds the arm64 release APK unsigned (`-PistaryoUnsignedRelease=true`) in the pinned Android image, with the network it needs and no secret in its container.

**A container without network signs.**
A second container from the same image, started with `--network none`, gets the unsigned APK and a key.
It aligns native libraries to 16 KB with `zipalign`, signs with `apksigner` (schemes v2 and v3; v1 is left out because Android 11, the app's minimum ([ADR 0516](0516-android-hosts-the-satellite-dashboard-only-while-unlocked.md)), reads v2, and so is v4's separate file; for an APK that needs Android 9 or later `apksigner verify` reports only v3, which those versions read, so the check asks for v2 only below that), and writes what `apksigner verify --print-certs` and `aapt2 dump badging` report.
Passwords reach `apksigner` as `file:` arguments, never on a command line.
On the runner, `scripts/android_release.py check` then requires one signer whose certificate's SHA-256 is the expected one, the release's version name and code, and a size within the budget; otherwise the job fails.

**Only a publishing run gets the release key.**
The Android build is its own reusable workflow, `android-apk.yml`.
`build-release.yml` calls it with `release-signing` on, and passes it the four secrets, only in a publishing run.
That run decodes the keystore and writes the passwords into files in the job's temporary directory that only the job's user can read, copies them into the signing container and removes them in a step that always runs.
It expects the certificate in `android/release-signing-cert.sha256` and uploads `istaryo-android-arm64.apk` as the artifact `android-apk`.

Every other run, a manual run of `android-apk.yml` from any branch or a build-only run of `build-release.yml`, is a test build.
The signing container makes a throwaway key, the check expects that key's certificate, and the APK is uploaded as `istaryo-android-arm64-test.apk` in the artifact `android-apk-test`, which `publish` never downloads.
No step that reads a signing secret runs.

**No release without the release-signed APK.**
A publishing run without all four secrets warns and signs nothing, as the store jobs do without theirs.
`publish` requires `istaryo-android-arm64.apk` and lists it in `SHA256SUMS`, so it then fails and no release goes out.
This replaces ADR 0514's "`publish` then leaves the APK out".

## Rejected alternatives

- **Signing in Gradle with a `signingConfig` fed by the secrets.** Every plugin and build-time download in that process could read the key, and the build needs network.
- **Leaving the APK out of a release that has no signing secrets**, as ADR 0514 proposed. T-dfp0m requires `publish` to fail without the APK, and a release without it breaks ADR 0514's one release with one version for the phone and the desktop.
- **Failing the `android` job itself when a publishing run has no secrets.** The outcome is the same, no release; warning and skipping keeps the build and tests running, as the store jobs do ([ADR 0202](0202-stable-releases-submit-the-extension-to-the-chrome-web-store.md)), and the required-asset check in `publish` stays the one place that decides what a release holds.
- **Signing test builds with the release key.** A manual run from any branch would then read the secrets, and a test build could install over a release.
- **The Android job inline in `build-release.yml`.** A test build would then build every platform and run only from `main` or `dev`; as its own reusable workflow, like `voice-engine.yml`, it runs alone once it is on `main`.

## Consequences

- A missing or wrong signing secret stops every release, desktop included, until it is fixed; the `android` job's warning names the secrets.
- A key that does not match the pinned certificate fails the job before anything is uploaded, so a release can never carry an APK that would not update installed phones.
- A test build cannot update a release installation, or be updated by one, because its key differs: install it on a test phone or uninstall first.
- Each run downloads Gradle, its plugins, Node with the dashboard's npm packages, and Chaquopy's packages afresh; no cache is kept between runs.
- The job runs `testArm64DebugUnitTest`, so the app's JVM unit tests (`android/app/src/test`) run in every release without a workflow change.
- `build-release.yml`'s manual version default becomes `v0.0.0-dev.1`, because the version code needs `vX.Y.Z` or `vX.Y.Z-dev.N`.

## Invalidation conditions

- If the app moves to Google Play with Play App Signing, then the key in GitHub becomes an upload key, and the pinned certificate and this record are reopened.
- If GitHub or the runner offers signing with a key that never leaves a key service, then the repository secrets and the decoded keystore are replaced, and this record is superseded.
- If a release must go out while the Android build cannot be signed, then the rule that `publish` requires the APK is reopened.

## Validation

`scripts/android_release.py` and the wiring of `build-release.yml` and `android-apk.yml` are covered by `tests/test_android_release.py`, and actionlint 1.7.12 passes on the workflows.
`scripts/android-sign-apk.sh` was run on 2026-12-19 in WSL with build-tools 36.0.0 and OpenJDK 17, the versions the image holds, on a minimal APK made with `aapt2`, with a throwaway key and with a stand-in release key: it signed with v2 and v3 only, kept a stored native library 16 KB aligned, and the check accepted the right certificate and refused another and a wrong version.
Not yet run: the job on the runner (the image, Gradle, the real app), a manual test build, and a publishing run with the real key, whose secrets cannot be read outside GitHub.
