# Istaryo for Android

Istaryo for Android is a satellite that keeps the Board, Notes, Artifacts, core memories, skills and personas on the phone for use offline.
It began as the spike T-cx0ya, whose measurements and recommendation are in [the spike's report](../docs/evidence/2026-12-19-android-spike.md).

The app is a Kotlin shell around Istaryo's own Python sync core, embedded with [Chaquopy](https://chaquo.com/chaquopy/) 17.2 and Python 3.13.
Gradle copies the Python files and built-in skills from `imprint/`, so the phone runs the same `sync_ws`, `sync_pairs` and `sync_delta` code as a laptop.
It downloads Node, installs the dashboard dependencies from the lock file and builds the static export.
Only the satellite page and static bundles go into the APK.
`app/src/main/python/istaryo_satellite.py` is the bridge Kotlin calls.

## Build

You need JDK 17, the Android SDK (platform 36) and a `python3.13` on `PATH`.
Chaquopy installs the Python requirements and compiles the bytecode with a build Python of the app's minor version.
Pass `-PbuildPython=/path/to/python3.13` when it is elsewhere.
`uv python install 3.13` provides one.

```bash
cd android
echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew assembleX86_64Debug          # the emulator
./gradlew assembleArm64Release         # phones (arm64-v8a), minified, signed with the debug key
```

Each ABI is a product flavor with its own APK under `app/build/outputs/apk/<abi>/<type>/`.
Native libraries are stored uncompressed and 16 KB aligned.
A local build is version `0.0.0-local` with version code 1.

Each release carries `istaryo-android-arm64.apk`, built by the release's `android` job ([building](../docs/building.md#android-app)).
That job passes `-PistaryoVersionName` and `-PistaryoVersionCode` (both or neither) and `-PistaryoUnsignedRelease=true`, then signs the unsigned APK with `apksigner` outside Gradle, so the release key never reaches the build ([ADR 0515](../docs/adr/0515-only-a-publishing-run-signs-the-apk-with-the-release-key-outside-gradle.md)).
`release-signing-cert.sha256` holds the SHA-256 of the release certificate, which the job checks every signed APK against.

## Pair with a laptop

Use an Android 11 or newer device with a screen lock and a laptop running a [satellite-capable build](../docs/sync.md#automatic-sync-between-paired-devices).
Use a fresh install for testing if you previously ran the development spike, which stored unprotected test pairings.

1. On the laptop, open **Devices and sync** and choose the workspace to serve.
   Choose **Two-way**, enable automatic sync and start serving.
   Keep the code private.
2. Unlock Istaryo with a strong biometric or your screen lock.
   In **Devices**, tap **Scan QR code** and allow camera access, or enter the share code manually.
   The scanner returns to the lock screen.
3. Check each device before approving the other one.
   The phone asks before sharing its local data.
   All laptops paired here share the phone's single local workspace, including changes made before pairing.
   Only pair workspaces you intend to combine.
4. Keep both apps open through the first exchange.
   Use the device name to check the last sync and the refresh button to request another.
   A new Task, comment or Note saved without a connection stays on the phone and syncs when both devices reconnect.
5. For agent actions, allow the phone to answer agents on the laptop in **Devices and sync**.
   Open **Live** for agents or **Needs you** for pending prompts and Board requests.
   Each answer, message and request to stop a Dispatched run needs a fresh biometric or screen-lock confirmation.
   These actions need a live connection.

**More** holds Recordings, Reminders, Artifacts, core memories, skills and personas, and Devices.
Artifact previews show static files and accept comments on the version being read.
Scripts in an HTML preview do not run.
Skills and personas sync as registry entries and are never installed into client folders on the phone.

## Record a meeting

The phone records a meeting in the room, and a paired laptop transcribes it and tells the voices apart ([ADR 0512](../docs/adr/0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md)).
The laptop needs **Sync recordings** on in **Devices and sync**; the phone turns it on for itself.

1. In **More → Recordings**, give the meeting a title and confirm that everyone in the room knows it is being recorded.
2. Tap **Record** and allow the microphone the first time.
   A notification shows that the microphone is in use, with a **Stop** button.
   The recording continues with the screen off, the phone locked or the app closed ([ADR 0518](../docs/adr/0518-the-android-app-records-a-meeting-in-a-microphone-foreground-service.md)).
3. Stop it on the page or in the notification.
   The phone sends the audio to the paired laptop that syncs recordings and was seen last, as soon as a network is there, and resumes after a dropped connection.
4. The laptop transcribes and diarizes it by itself.
   The transcript, by speaker, appears on the phone after the next exchange: at once while the app is open, otherwise with the periodic sync.

The recording's page says which laptop transcribes it, and warns when that laptop does not take recordings.
While it waits, another paired laptop that syncs recordings can be chosen.
The audio is mono WebM/Opus, about 14 MB an hour, and stays on the phone.
Android does not let apps record the audio of calls held in other apps, such as the phone app, Meet, Zoom or Teams: record those calls on the laptop.
The laptop's own meetings are not sent to the phone ([ADR 0517](../docs/adr/0517-a-satellite-is-sent-only-the-recordings-it-holds.md)).

## Reminders

Reminders and timers set on any paired device ring on the phone at their time, offline too, once an exchange has brought them ([ADR 0513](../docs/adr/0513-reminders-sync-between-paired-devices.md), [ADR 0519](../docs/adr/0519-the-android-app-rings-synced-reminders-with-one-exact-alarm.md)).
Allow notifications when the app asks after unlocking.
Each alert is a notification with **Done** and **Snooze** (ten minutes); its text shows only while the phone is unlocked.
Done or snoozed on the phone reaches the other devices at the next exchange, and done on a laptop clears the phone's notification at the next exchange.
**More → Reminders** lists the alerts waiting and the reminders to come.
The app uses exact alarms through `USE_EXACT_ALARM`, which an APK installed directly may use, and sets them again after the phone restarts.
Scheduled jobs run only on the device that made them and never ring on the phone.

## Check the app

Run `./gradlew testArm64DebugUnitTest lintArm64Debug` here and `python scripts/run-tests.py -j 2 test_android_satellite test_satellite_sync` from the repository root.
Run `npm run test:e2e -- --workers=2 tests/satellite.spec.ts tests/sync.spec.ts` in `imprint/ui` after the dashboard build with Playwright Chromium installed.
On a test device, background and reopen the app, cancel an agent answer, verify it is still pending on the laptop, then retry and confirm.
Check a change from each side with the relay disconnected and reconnected.
The foreground service stops when the app leaves the screen.
Android schedules periodic sync with a network constraint and a minimum interval of 15 minutes, so delivery while closed can take longer.
See [the Android host decision](../docs/adr/0516-android-hosts-the-satellite-dashboard-only-while-unlocked.md) for what the lock protects.
