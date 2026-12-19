---
title: Android spike - Chaquopy runs the sync core
description: Task T-cx0ya of Feature T-qyb18 measured whether an Android app can embed Istaryo's Python sync core with Chaquopy and pair with a laptop, and recommends Python over a Kotlin port.
---

## Result

Run on **2026-12-19** on the branch `task/cx0ya-android-spike`, from `origin/dev` at `31ebc441`.
**Status: spike evidence for decision 2 of Feature T-qyb18, not a shipped feature.**

An APK built from `android/` embeds CPython 3.13 with [Chaquopy](https://chaquo.com/chaquopy/) 17.2.0 and runs the repository's own `imprint` package.
On an Android 16 (API 36) x86_64 emulator it paired with a laptop dev build through a local relay with a share code (SPAKE2, then AES-256-GCM frames), received the laptop workspace's Board and Notes, and a Task made on the phone reached the laptop's Board.
The phone imports none of Qdrant, numpy, llama.cpp, Hugging Face Hub or pydantic.

**Recommendation: embed Python with Chaquopy, as planned.**
The unchanged sync core needed two lazy imports and a satellite switch of a few dozen lines, while plan B would port more than 5,000 lines of protocol code that changes every week.
The cost is an APK of about 25 MiB per ABI and about 68 MB of PSS, with a cold start of about 2 seconds to a completed exchange on the emulator.
A battery figure from a physical phone is still missing.

## What was built

| Part | Where | Kept for |
| --- | --- | --- |
| Lazy imports of the vector store in the sync core | `imprint/sync_ws.py`, `imprint/sync_delta.py`, commit `1db75c6c` | superseded by Android 03 (below) |
| Throwaway satellite switch on both devices | `imprint/sync_delta.py`, `imprint/sync_ws.py`, commit `f1a92108` | never merged |
| Gradle project, Kotlin screen, Python bridge | `android/` | Android 09 |

Android 03 (Task T-wxh90, commit `fc3f0ce3` on the Feature branch, ADR 0509) landed while the spike ran.
It makes the same two imports lazy and turns the satellite into a real handshake capability (`sync.satellite`, `IMPRINT_SYNC_SATELLITE`), with a test that runs a real exchange in an interpreter that refuses `qdrant_client`, numpy and `llama_cpp`.
So `1db75c6c` and `f1a92108` both conflict with the Feature branch in `imprint/sync_delta.py` and `imprint/sync_ws.py`, and neither should be merged: the Feature branch's side is the one to keep.
The bridge sets both switches, so the same app pairs with a laptop on the spike branch or on the Feature branch.

The app is one Kotlin `Activity` without AndroidX.
It starts Python on a background thread, calls `istaryo_satellite.setup()` to point `IMPRINT_DATA_DIR` at the app's private files, and runs the laptop's paired-sync worker (`imprint.sync_pairs.run`) on a thread.
`adb shell am start` extras drive it: `code` pairs, `task` creates a Task, `dump`, `modules` and `tls` log what it holds.
The bridge logs each step as `ISTARYO <unix time> <event> <json>` under the logcat tag `python.stdout`, and every timing below comes from those lines.

Gradle copies `imprint/**/*.py` without `imprint/ui` into the build (`syncIstaryoPython`), and Chaquopy compiles it to bytecode.
Copying keeps the dashboard's Node modules, tests and scripts out of the APK without a second list of modules to maintain.
All 308 modules go in, though the phone imports only a fraction of them (below).

The laptop side was the worktree's code on Python 3.12, with a scratch data directory and a Qdrant of its own on port 16333, and the Go relay built from the same tree on port 8430.
The emulator reached the relay at `ws://10.0.2.2:8430`.

## The satellite switch

The paired exchange assumes every device keeps memories:
the manifest scrolls Qdrant and reads the knowledge graph and source snapshots (`sync_delta.manifest`), `paired_datasets()` always takes memories and facts, `sources` travels whatever the handshake says, and a new pairing's session pulls and pushes the whole workspace.
The spike's switch, `IMPRINT_SATELLITE=1`, changes those four places on the phone and one on the laptop:

- The phone lists only the Board, Notes, Artifacts, core memories and skills, with empty memories, facts and sources, so it opens neither Qdrant nor the graph.
- It offers only those extras, and says `"satellite": true` in the paired handshake.
- A laptop paired with a satellite drops memories, facts, sources and the tagging backlog from what it sends.
- A new pairing ends right after the pairing records are swapped, without the one-shot pull and push.

The stream header's `"vectors": true` needed no change: the paired chunks always carry it, and a stream without memories passes the check.
Deletions needed none either, since they only name memories and recordings the other device holds, and the satellite's manifest has none.
Android 03 carries the same choice in the handshake as a real capability (ADR 0509), and also stops a laptop that cannot serve a satellite before any transfer.

## Import seams

Every module the sync path loads at import time imports cleanly without the heavy packages.
That was checked in a Python 3.13 virtual environment holding only `spake2`, `websockets` and `cryptography` 42.0.8, with an import hook that fails any import of the heavy packages, before an APK existed.
The hook found the two seams that were not.

| Seam | Before | Fix | Commit |
| --- | --- | --- | --- |
| `sync_ws.process_import_buffer` | imported `vectorstore` at the top, for any batch | imports it when a batch of memories arrives | `1db75c6c` |
| `sync_delta.export_chunks` | imported `vectorstore`, `source_snapshots` and `device` at the top | memories through `_memory_chunks`, snapshots only when sources are wanted | `1db75c6c` |
| `sync_delta.manifest` | scrolls Qdrant, reads facts and snapshots | satellite manifest | `f1a92108` (throwaway) |
| `sync_delta.paired_datasets`, `extras_offered`, `reconcile` | always memories and facts | satellite datasets and the `satellite` capability | `f1a92108` (throwaway) |
| `sync_ws.receive_session` with `remember` | one-shot pull and push of the workspace | ends after pairing | `f1a92108` (throwaway) |

`tests/test_sync_delta.py` gained a test that sends and stores the Board in a process where `imprint.vectorstore` cannot be imported; it fails when either lazy import is undone.

Only `imprint.vectorstore` fails to import on the phone: it needs `qdrant_client` at line 40, and `imprint.embeddings` needs numpy and Hugging Face Hub.
These import cleanly and work as they are: `config`, `sync_crypto`, `sync_ws`, `sync_pairs`, `sync_delta`, `sync_deletions`, `sync_pair_lock` (its `fcntl` lock), `tasks`, `person_notes`, `person_notes_sync`, `core_memories`, `registry`, `artifacts.sync`, `device`, `source_snapshots`, `imprint_graph`, `organize`, `placement_sync`, `recording_sync`, `tag_backlog` and `live_link`.
Received Notes do not try to store their searchable copy: `person_notes.poke()` wakes a keeper only the dashboard's server starts.

After pairing, exchanges, a Task made on the phone and importing `live_link`, the app had loaded 70 of the 308 bundled `imprint` modules, about a fifth of the source by size.
Beyond the standard library it loaded only cryptography (with cffi), spake2, websockets and Chaquopy's own modules.
Bundling only what the phone imports would save about 2.9 MB of the 3.7 MB `app.imy`, at the price of a module list to keep in step with lazy imports; the spike bundles all of them.

## Chaquopy packages for Python 3.13

| Package | Source | Version on the phone | Notes |
| --- | --- | --- | --- |
| cryptography | Chaquopy's index | 42.0.8 | The newest Chaquopy build; laptops run 50.0.2, and PyPI has no Android wheels |
| cffi, chaquopy-libffi | Chaquopy's index | 1.17.1, 3.3 | pulled in by cryptography |
| spake2 | PyPI | 0.9 | pure Python wheel |
| websockets | PyPI | 17.3 | pure Python wheel, without the C speedups |
| pydantic-core | none | - | not in Chaquopy's index, so neither `qdrant-client` nor FastAPI can run on the phone |
| numpy, grpcio | Chaquopy's index | not installed | 1.26.2 and 1.67.0 exist for 3.13 |

Python 3.13 on Chaquopy supports only `arm64-v8a` and `x86_64`.
Chaquopy bundles OpenSSL, SQLite and a CA bundle (`cacert.pem`).
SPAKE2 and AES-GCM interoperate between cryptography 42.0.8 on the phone and 50.0.2 on the laptop: every pairing and exchange below used both.
Python's default TLS context on the phone verified the public relay's certificate with that bundle: an HTTPS request to `sync.quentistaryo.com/health` got an HTTP answer, a 403 that the edge gives Python's default User-Agent on a laptop too.

## Measurements

All on the `istaryo-spike` AVD (Pixel 6 profile, Android 16, x86_64, 4 cores, 2 GB) under KVM in WSL2 on an AMD Ryzen AI Max+ 395 host, with the release build unless noted.
An emulator on a fast x86_64 host is quicker than a mid-range arm64 phone, so read the times as a lower bound.

### APK size

Release builds are minified with R8 and signed with the debug key; debug builds are shown for comparison.

| ABI | Release | Debug |
| --- | --- | --- |
| arm64-v8a | 26,535,285 bytes (25.3 MiB) | 27,394,489 bytes |
| x86_64 | 26,692,273 bytes (25.5 MiB) | 27,551,525 bytes |

Where the arm64-v8a release goes:

| Part | Bytes in the APK |
| --- | --- |
| `libpython3.13.so` | 5,419,800 |
| OpenSSL (`libcrypto_python.so`, `libssl_python.so`) | 5,507,480 |
| Standard library (`stdlib-common.imy`, `stdlib-arm64-v8a.imy`) | 5,774,553 |
| The `imprint` package as bytecode (`app.imy`, 308 modules) | 3,708,823 |
| Requirements (`requirements-common.imy`: cryptography, cffi, websockets, spake2, pycparser) | 2,067,600 |
| SQLite (`libsqlite3_python.so`) | 1,217,120 |
| Chaquopy's bootstrap and native standard library modules | about 2,300,000 |
| Kotlin code (`classes.dex`) | 18,764 compressed |

Native libraries are stored uncompressed.
`zipalign -c -P 16` passes on both APKs, and every `.so` in the arm64 APK, including those inside the Python packages (`_rust.so`, `_cffi_backend.so`, `libffi.so`), has 16 KB (`0x4000`) LOAD segment alignment (`llvm-readelf -l`).

### Cold start to a completed exchange

Method: `am force-stop`, ask the laptop to exchange at once (`sync_pairs.request_exchange()`, as the Dispatcher does), then `am start -W`.
The time runs from the `ActivityManager: Start proc` line to the bridge's `exchange_done` line, both from `logcat -v epoch`.
The phone has the lower device id, so it opens the paired room and the laptop joins it.

| Run | Nothing new | 1 Task and 1 Note to receive |
| --- | --- | --- |
| 1 | 2.01 s | 2.21 s |
| 2 | 1.53 s | 2.20 s |
| 3 | 1.64 s | 1.91 s |
| Median | 1.64 s | 2.20 s |

Within that, `Python.start()` took 0.40 to 0.50 s and importing the sync core 0.36 to 0.47 s; the first frame (`am start -W` TotalTime) came after 0.79 to 0.91 s.
The first start after installing took 1.53 s for `Python.start()` (debug build) while Chaquopy unpacked its assets.
The exchange itself, from the worker's attempt to the stored result, took 0.45 to 0.70 s.

A Task made on the phone waits for the laptop's next attempt, since asking for an exchange starts only the device that asks.
The first one reached the laptop's Board after 43 s; the live link of Android 04 is the way to make that immediate.

### Memory

`dumpsys meminfo com.istaryo.satellite` after an exchange, the app on screen:

| Measure | kB |
| --- | --- |
| Total PSS | 68,235 |
| Private dirty | 41,240 |
| Native heap (PSS) | 18,868 |
| Unknown (mostly Python's own allocations, PSS) | 17,352 |
| Java heap (PSS) | 2,024 |
| Total RSS (includes shared ART pages) | 158,096 |

During a larger exchange, PSS was sampled every 0.7 s while the laptop sent 300 new Tasks with 400-character descriptions and 100 Notes of about 2 KB each (the phone stored 400 Task records and 100 Notes).
The exchange took 3.36 s and 1.13 s of CPU.

| Moment | Total PSS (kB) | Total RSS (kB) |
| --- | --- | --- |
| Before the exchange, after 12 minutes of running | 77,969 | 170,632 |
| Highest sample during the exchange | 81,103 | 173,768 |
| When the exchange was stored | 81,475 | 174,140 |
| A minute later | 81,844 | 174,776 |

PSS grew slowly over the hour of paired sync below: 77,645 kB after 20 minutes, 78,431 kB after 40 and 78,833 kB after 60, with private dirty memory going from 43,172 to 44,200 kB.
That is about 1 MB an hour while the laptop added six Tasks and six Notes.
It looks like the Board itself and Python's allocator keeping freed memory, not a leak, but a day-long run on a physical phone should confirm it.

### One hour of paired sync

**This is an emulator figure. A battery figure for a real device still needs a physical phone.**
The emulator's power profile gives its CPU 0 mA at every speed and the battery 1,000 mAh, so the milliampere-hours below say nothing about a phone; the CPU time, network traffic and wakeups do carry over.

Method: `dumpsys batterystats --reset` and `dumpsys battery unplug`, then one hour (08:37 to 09:37) with the app on screen, the screen kept on and the paired worker exchanging every 60 s.
The laptop added a Task and a Note every 10 minutes, six times, so some exchanges carried changes.
Then `dumpsys batterystats --charged com.istaryo.satellite`.

| Measure | One hour |
| --- | --- |
| Exchanges | 58, none failed, 12 that carried changes |
| Exchange time | median 0.64 s, longest 1.32 s |
| The app's CPU time | 54.05 s user and 11.25 s system: 65 s, 1.8% of one core |
| Wi-Fi traffic | 111.07 KB in and 101.30 KB out (775 and 659 packets): about 3.7 KB per exchange |
| Wakeups and wakelocks | 67 Wi-Fi wakeups, no wakelocks |
| Estimated drain (meaningless on the emulator) | 0.159 mAh: screen 0.150, CPU 0.009 |

Not all of the 65 s of CPU comes from the sync core.
Each exchange used 0.04 to 0.14 s of CPU (`cpu_s` in the bridge's log), about 6 s for the hour.
The worker's tick every 2 s reads the pairs (`sync_pairs.pairs()`, 0.27 to 0.35 ms on the device, including the `PRAGMA integrity_check` that `private_store.connect` runs on every open), and the screen's summary every 15 s took 4.8 to 6.2 ms; together about 2 s.
The same worker in a phone-like Python on the laptop used 1.46 s of CPU in 10 minutes with 10 exchanges, about 9 s an hour.
A sampling profiler inside the app's Python found no long stalls and no garbage collection over 10 ms.
So about 10 s of the 65 s is accounted for, and the rest, from ART, Chaquopy, the screen or the emulator, needs `simpleperf` on a physical phone to place.

A phone in the person's pocket would not run this way: Android stops a background app's network in Doze, so the app MVP exchanges when it is opened or woken by Web Push (ADR 0511 on the Feature branch), not once a minute.

### The arm64 build

The arm64-v8a release APK also installs and pairs on the x86_64 emulator, which runs it through its ARM translation (`libndk_translation`; `primaryCpuAbi=arm64-v8a`).
That proves only that the arm64 build works: `Python.start()` took 5.2 s and importing the sync core 1.87 s under translation, which says nothing about a real arm64 phone.
That run came before release builds stopped taking the `adb` extras (f4e52480); to repeat it, build `assembleArm64Debug`.

## Problems met

- Android Gradle Plugin 9.3.1 needs Gradle 9.5.0; the project uses AGP 9.2.1 with the Gradle 9.4.1 wrapper, both within Chaquopy 17.2's range.
- Chaquopy needs a build Python of the app's minor version to install requirements and compile bytecode; `uv python install 3.13` provided `~/.local/bin/python3.13`.
- The root `.gitignore` ignores every `python/` folder; `android/.gitignore` tracks the app's Python sources again.
- Android's `socket.gethostname()` is `localhost`, so the laptop's approval prompt names the phone `localhost` (os `android`, user `android` from the bridge); Android 03 should send the device's name.

## Reproduce

```bash
# Laptop (worktree on the spike branch), in a scratch data directory
export IMPRINT_DATA_DIR=$PWD/scratch-desktop IMPRINT_QDRANT_PORT=16333 IMPRINT_QDRANT_GRPC_PORT=16334 PYTHONPATH=$PWD
go build -o /tmp/istaryo . && /tmp/istaryo relay --port 8430 &
python -m imprint.cli_sync serve --workspace default --remember --relay ws://127.0.0.1:8430   # accept with y
python -m imprint.cli_sync watch &

# App
cd android && echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew assembleX86_64Debug assembleArm64Release   # the emulator's debug build pairs; release builds give the sizes above
avdmanager create avd -n istaryo-spike -k "system-images;android-36;google_apis_playstore;x86_64" -d pixel_6
emulator -avd istaryo-spike -port 5580 -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect &
# Only a debug build takes the extras below: the Activity is exported, so a release build ignores them
adb -s emulator-5580 install -r app/build/outputs/apk/x86_64/debug/app-x86_64-debug.apk
adb -s emulator-5580 shell am start -n com.istaryo.satellite/.MainActivity --es code ws://10.0.2.2:8430/<room>-<pin>
adb -s emulator-5580 shell am start -n com.istaryo.satellite/.MainActivity --es task "A Task made on the phone"
adb -s emulator-5580 logcat -v epoch -s python.stdout:*
```

## Recommendation

Embed Python with Chaquopy, as decision 2 planned.

- **It works with the code as it is.** The laptop's own session, pairing, delta and store code ran on the phone, and the only changes it needed for the Board and Notes were two lazy imports and the satellite choice, which Android 03 has since made a handshake capability.
- **One implementation stays one** ([ADR 0018](../adr/0018-single-sync-implementation-and-end-to-end-encryption.md)). The files a Kotlin port would duplicate (`sync_ws`, `sync_delta`, `sync_pairs`, `sync_crypto`, `sync_deletions`, the Board's merge and store, Notes and Artifacts sync, the live link) hold more than 5,000 lines, and 110 commits touched them in the 30 days to 2026-12-19. Each of those would need a twin in Kotlin, tested against the Python side, to keep a phone paired.
- **The costs are moderate.** About 25 MiB per ABI, of which 21 MiB is the Python runtime, OpenSSL and SQLite; about 68 MB of PSS; about 2 s from a cold start to a completed exchange on the emulator.
- **The risks are known.** cryptography on the phone is the 42.0.8 build Chaquopy publishes, eight major versions behind the laptop's, so security updates wait for Chaquopy or for our own wheel build. websockets runs without its C speedups. The battery figure above comes from an emulator.

Plan B would make sense if a physical phone shows the battery or start-up cost to be unacceptable, or if Chaquopy stops publishing builds for new Python and cryptography releases.

## Left open

- A battery figure from a physical arm64 phone, cold start times on one, and the 55 s of CPU an hour that the emulator run could not place.
- Running the app against the Feature branch's real satellite handshake (ADR 0509): the bridge already sets `IMPRINT_SYNC_SATELLITE`, but the spike measured only its own switch.
- The device's name in the handshake instead of Android's `localhost`.
- Trimming the bundled `imprint` modules to those the phone imports, if size matters.
- Search and chat through a linked device (ADR 0510), and release signing with the GitHub release workflow (ADR 0514), in Android 09 and later.
