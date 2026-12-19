# Istaryo for Android

The Android app of Feature T-qyb18: a satellite device that pairs through device sync like a laptop and keeps only the small datasets.
It began as the spike T-cx0ya, whose measurements and recommendation are in [the spike's report](../docs/evidence/2026-12-19-android-spike.md).

The app is a Kotlin shell around Istaryo's own Python sync core, embedded with [Chaquopy](https://chaquo.com/chaquopy/) 17.2 and Python 3.13.
Gradle copies the repository's `imprint/` package (Python files only, without `imprint/ui`) into the app, so the phone runs the same `sync_ws`, `sync_pairs` and `sync_delta` code as a laptop.
`app/src/main/python/istaryo_satellite.py` is the bridge Kotlin calls.

## Build

You need JDK 17, the Android SDK (platform 36) and a `python3.13` on `PATH`: Chaquopy installs the Python requirements and compiles the bytecode with a build Python of the app's minor version.
Pass `-PbuildPython=/path/to/python3.13` when it is elsewhere; `uv python install 3.13` provides one.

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
That job passes `-PistaryoVersionName` and `-PistaryoVersionCode` (both or neither) and `-PistaryoUnsignedRelease=true`, then signs the unsigned APK with `apksigner` outside Gradle, so the release key never reaches the build ([ADR 0514](../docs/adr/0514-only-a-publishing-run-signs-the-apk-with-the-release-key-outside-gradle.md)).
`release-signing-cert.sha256` holds the SHA-256 of the release certificate, which the job checks every signed APK against.

## Pair with a laptop (spike)

The laptop runs this branch's code, which learns from the paired handshake that the phone is a satellite ([ADR 0508](../docs/adr/0508-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)).
The spike measured the app against its own throwaway switch; a run against that handshake is still open.
Only a debug build takes the `adb` extras below: the Activity is exported, so a release build ignores them.

```bash
# Laptop: a relay and a pairing offer
istaryo relay --port 8430
istaryo sync serve --workspace default --remember --relay ws://127.0.0.1:8430
# Emulator: 10.0.2.2 is the host's loopback
adb shell am start -n com.istaryo.satellite/.MainActivity --es code ws://10.0.2.2:8430/<room>-<pin>
# Laptop: keep the paired worker running
istaryo sync watch
# Phone: make a Task; the laptop's Board shows it after the next exchange
adb shell am start -n com.istaryo.satellite/.MainActivity --es task "A Task made on the phone"
```

The app logs every step as an `ISTARYO <unix time> <event> <json>` line under the `python.stdout` tag: `adb logcat -s python.stdout:*`.
