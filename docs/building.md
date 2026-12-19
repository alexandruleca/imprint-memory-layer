---
title: Building and releases
description: Build the CLI, dashboard, desktop shell and native installers, with validation before publication.
---

## Local builds

Build the [independent viewer](public-link-viewer.md) separately with `make viewer-dist VERSION=<release>`.
Verify it with `(cd dist/viewer && sha256sum -c SHA256SUMS)`.

```bash
make build                         # current platform CLI
make all                           # four Go targets (no Intel macOS, ADR 0111)
make dashboard-build               # Next.js static export into imprint/ui/out (Node 22+; not tracked, CI and releases build it)
make chrome-extension-zip           # allowlisted manual-install Chrome ZIP + checksum
make ui-dist-linux ARCH=amd64       # native shell; arm64 is a separate build
make ui-dist-mac                    # Apple silicon macOS app, on macOS
make ui-dist-win                    # Windows x64 portable app
make package-local PLAT=linux/amd64 # stage + archive one platform
make package                       # stage + archive all prebuilt targets
make installer-macos ARCH=arm64     # native pkgbuild/productbuild
make installer-windows              # Inno Setup 6.3+ on Windows
```

Packaging requires Bash, rsync, Python 3, downloaded uv and the selected CLI binaries. It keeps `dist/imprint-<os>-<arch>/` for native installers. The static dashboard must be present; rebuild it before packaging. Native installers have host-specific tools; Go cross-compilation does not replace them.

Normalized Electron files live in `build/electron/linux-{amd64,arm64}/imprint-ui`, `build/electron/imprint-ui.app` and `build/electron/imprint-ui.exe`. Packaging never substitutes one Linux architecture for the other. Set `REQUIRE_ELECTRON=1` to fail when a desktop shell is missing; without it a local archive may provide the browser dashboard only.

`scripts/validate-release.py` checks runtime files, dashboard JavaScript, CLI/uv architecture and Linux AppImage architecture, and excludes development/user state. Runtime Python dependencies use the hashed locks: `base.lock.txt`, `cpu.lock.txt` (ONNX Runtime's CPU build), at most one GPU build of ONNX Runtime for the Privacy Filter in place of the CPU build's `onnxruntime` (`onnx-cuda.lock.txt`, `onnx-directml.lock.txt`, or `onnx-rocm.lock.txt` with AMD's wheel from `onnx-rocm.json`; [ADR 0122](adr/0122-the-sending-device-filters-on-its-gpu.md)) and, on Linux and Windows, one llama.cpp build, `llm.lock.txt` or its GPU build `llm-gpu.lock.txt` ([ADR 0032](adr/0032-one-onnx-runtime-per-environment.md), [ADR 0049](adr/0049-llama-gpu-offload-through-vulkan-wheels.md), [ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md)). Refresh them deliberately; uv keeps the pins already present in each output file:

```bash
uv pip compile requirements/base.txt --universal --python-version 3.12 --generate-hashes -o requirements/base.lock.txt
uv pip compile requirements/cpu.txt -c requirements/base.lock.txt --universal --python-version 3.12 --generate-hashes -o requirements/cpu.lock.txt
uv pip compile requirements/llm.txt -c requirements/base.lock.txt --universal --python-version 3.12 --generate-hashes -o requirements/llm.lock.txt
uv pip compile requirements/llm-gpu.txt -c requirements/base.lock.txt --universal --python-version 3.12 --generate-hashes -o requirements/llm-gpu.lock.txt
for build in onnx-cuda onnx-directml onnx-rocm; do
  uv pip compile requirements/$build.txt -c requirements/base.lock.txt -c requirements/cpu.lock.txt --universal --python-version 3.12 --generate-hashes -o requirements/$build.lock.txt
done
```

Setup installs a GPU build with `base` and `cpu` and uv's `--excludes` naming `onnxruntime`, so the CPU build that faster-whisper requires is left out and the venv keeps one ONNX Runtime ([ADR 0032](adr/0032-one-onnx-runtime-per-environment.md)). AMD publishes `onnxruntime-migraphx` only at `repo.radeon.com/rocm/manylinux/rocm-rel-<ROCm version>/`, one wheel per ROCm release and none on PyPI. `requirements/onnx-rocm.json` pins the cp312 wheel's URL and SHA-256 per ROCm release (`7.2.0` for the `rocm-rel-7.2` folder); add a release by downloading its wheel and recording its digest. Older ROCm releases only have `onnxruntime_rocm` builds of ONNX Runtime 1.21–1.22, whose ROCm provider upstream has since removed, and are not pinned. Keep every NVIDIA pin in `onnx-cuda.txt` at a version with both win_amd64 and manylinux x86_64 wheels.

The base interpreter is managed Python 3.12. Apple Silicon installs the hash-locked MLX packages in `requirements/mlx.lock.txt` for macOS 14+. Refresh that lock with `MACOSX_DEPLOYMENT_TARGET=14.0 uv pip compile --python-version 3.12 --python-platform aarch64-apple-darwin --generate-hashes -c requirements/base.lock.txt -c requirements/cpu.lock.txt requirements/mlx.txt -o requirements/mlx.lock.txt`. Linux and Windows use the existing llama.cpp locks. [ADR 0404](adr/0404-apple-silicon-models-run-on-mlx.md)

uv and Qdrant archives are verified against `requirements/runtime-manifest.json`; unknown versions require a manifest update or an explicitly managed binary. Release install/update verifies `SHA256SUMS`. Model downloads are separate. An installer with bundled uv still needs a network for first-run downloads; it is not an offline distribution.

The smaller [LFM audio experiment](lfm-audio-prototype.md) uses explicitly downloaded native CPU artifacts, with model/runner SHA256 digests in `runtime-manifest.json` (ADR 0042). It adds no Python profile dependencies, implicit model download or supported installer target. Keep its runtime cache and private speech exports outside release sources.

The [live Echo companion](live-voice.md) has a separate explicit source-build
command for Windows x64, macOS on Apple silicon (14+) and Linux x64. It shares
portable GGUF weights and verifies the patched native worker, without downloading
the historical Linux CLI on other operating systems. Windows builds need CMake
and Visual Studio C++ Build Tools; Macs need CMake and Xcode Command Line Tools.
The `Native voice` workflow runs real speech/transport/lifetime checks and native
Electron transparency/dashboard-toggle checks with disposable data and profiles.
macOS interactive TCC consent, Developer ID signing/notarization and acoustic
validation remain separate from automated fake-mic/typed tests. The smokes use
synthetic devices (`--use-fake-device-for-media-stream`) but never the fake
permission prompt, so the production permission handlers and OS consent check
run; on macOS they skip capture, because TCC is a person answering a dialog.
`node ui-electron/smoke-microphone.mjs` checks those handlers in real Electron
with a disposable profile: Voice and companion main frames capture audio, while
other pages, subframes, camera and mixed audio/video are refused, and the consent
IPC answers only voice pages
([ADR 0069](adr/0069-echo-opens-the-microphone-only-on-the-users-intent.md)).
Developer caches are not bundled into installers. See
[ADR 0044](adr/0044-native-desktop-voice-platforms.md).
`node ui-electron/smoke-companion-controls.mjs [dashboard-out] [screenshot-dir]`
runs real Electron against the built dashboard and a disposable fixture API, with
no voice model download: it opens Companion settings, picks the reasoning model
in the native select with the keyboard, picks a look, then hides the dashboard
and drags the docked launcher and head, checking they move together
([ADR 0070](adr/0070-companion-moves-with-the-launcher-and-keeps-options-in-settings.md)).
Except on macOS, it also enables the synthetic microphone, stops, and checks that
the next conversation turns it on again without another click.
The native voice workflow runs both smokes on every target before the real-model smoke.

electron-builder signs the macOS desktop app ad hoc as a bundle (`mac.identity: "-"`,
no hardened runtime), sealing its `Info.plist` with the microphone usage text.
macOS privacy consent reads that text through the signature. An unsigned bundle,
like the one v0.22.1 shipped, crashes on **Enable microphone**. `make package` runs
`scripts/validate-release.py`, which rejects a darwin tree whose `imprint-ui.app`
or helper apps are not signed that way, or whose app declares no
`NSMicrophoneUsageDescription`. The check runs on Linux, so it does not
replace `codesign --verify` on a Mac. See
[ADR 0055](adr/0055-ad-hoc-signed-macos-desktop-bundle.md).
The `.pkg` enclosing `Istaryo.app` also declares microphone usage: verifying only
the nested Electron signature missed a TCC crash in an installed v0.25.0 bundle.
See [ADR 0075](adr/0075-microphone-purpose-in-the-macos-installer-wrapper.md);
interactive consent with the corrected installer still needs validation.

Intel Macs are not supported ([ADR 0111](adr/0111-intel-macs-are-not-supported.md)): no release target, package, wheel or dependency pin exists for darwin/amd64, and every target installs the current ONNX Runtime. Windows silent installation skips interactive wizard pages and has a 60-minute CI deadline with process-tree cleanup and retained installer/bootstrap logs. Native package jobs and runtime checks have explicit timeouts; see [ADR 0012](adr/0012-native-package-runtime-and-silent-installs.md).

The Windows setup helper logs ordinary native stderr as progress and uses the global native exit code to detect failure; Windows PowerShell 5.1 must not turn bootstrap's stderr banner into a terminating error or shadow the updated exit code with a local variable. The helper decodes native output as UTF-8 and sets `NO_COLOR`, so `first-run.log` is plain UTF-8 text. Each line also goes to the console, so the Start menu's **Repair Istaryo** shortcut shows setup's progress in its window. The helper reopens the log for every line, so the installer wizard polls it with `LoadStringsFromLockedFile` (read/write sharing); a share-read poll makes an append fail and aborts setup. The Windows native CI job runs `scripts/test-windows-setup.ps1` against both successful stderr output and a real nonzero exit before runtime provisioning, with a concurrent poller using the wizard's sharing mode and checks for UTF-8 decoding and absent ANSI escapes.

The bundled installer is **uv 0.13.6**, pinned in the Makefile, both fetchers and
`requirements/runtime-manifest.json`. Verify fresh bootstrap with this binary;
uv 0.5.11 can accept an already-populated environment while rejecting the same
conditional hashed audio/ONNX requirements in an empty one. Hash enforcement and
platform-specific package pins remain required. See
[ADR 0104](adr/0104-bundle-uv-with-conditional-hash-lock-support.md).

## Dashboard development

The API accepts browser requests only from the dashboard's own origin ([ADR 0355](adr/0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)).
To work on the dashboard with Next.js's development server, start the API without its static dashboard and name the development server's origin, then point the pages at the API:

```bash
python -m imprint.api --dev --no-browser --dev-origin http://localhost:3000
cd imprint/ui && NEXT_PUBLIC_API_URL=http://127.0.0.1:8420 npm run dev
```

Open the exact origin you named, here `http://localhost:3000`.
`--dev-origin` may be repeated and requires `--dev`; no setting or environment variable turns it on.
Voice and wake still require the API's own origin, so try them on the built dashboard (`make dashboard-build`, then the API without `--dev`).
The API refuses what the development server's pages load without an Origin, such as a recording's player or a download link, as it refuses any other site's ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)); try those on the built dashboard too.

## Release workflow

`release.yml` runs only by hand, once CI has passed on the commit: `gh workflow run release.yml --ref main` for a stable release, `--ref dev` for a prerelease, or Actions → Release → Run workflow ([ADR 0293](adr/0293-dev-prereleases-are-published-on-demand.md), [ADR 0335](adr/0335-releases-start-only-by-hand.md)). It does not wait for CI itself. It selects a version and calls `build-release.yml`, the same build for both branches. Conventional commits retain the existing bump rules: `feat` minor, `fix`/`perf` patch, breaking changes major; documentation-only changes do not release. A manual run can force a bump.

- **main** publishes the stable release `vX.Y.Z`.
- **dev** publishes the prerelease `vX.Y.Z-dev.N`: the version main would release from the same commits, numbered from 1 for each new `vX.Y.Z`. A dev head that main already holds is not built again. That covers the fast-forward after a main release and main pushed first. A newer manual dev run cancels a dev build in progress; a stable release always finishes. See [ADR 0066](adr/0066-dev-prereleases-from-the-dev-branch.md), which amends [ADR 0014](adr/0014-main-only-release-packaging.md).

A stable release of a commit that already had a dev prerelease builds it again as `vX.Y.Z`. Release from `main` once the dev prerelease has been tried.

A release publishes every archive except Linux arm64.
Each night [`arm64-nightly.yml`](../.github/workflows/arm64-nightly.yml) checks the newest stable release and the newest prerelease for a missing `imprint-linux-arm64.tar.gz` ([ADR 0334](adr/0334-linux-arm64-is-tested-and-attached-to-each-release-nightly.md)).
For each missing archive, the tag's full Python suite runs on native Linux x64 and its Go checks, Python runtime and packaging tests and archive smoke run under arm64 emulation ([ADR 0505](adr/0505-linux-arm64-nightlies-run-the-full-python-suite-on-native-linux.md)).
All must pass before the workflow attaches the archive and updates `SHA256SUMS`.
Run `gh workflow run arm64-nightly.yml -f tag=vX.Y.Z` to build one release now.

Analysis reads every commit since the last stable tag with Git's NUL record delimiter. A later fix or documentation commit cannot hide an earlier feature/breaking change. `scripts/test-release-versioning.py` exercises the actual workflow script against disposable Git histories: precedence, a forced bump, the first release, dev prerelease numbering, the dev skip rules, and the branch policy that admits only `main` and `dev` to packaging.

The reusable workflow builds the dashboard and platform shells, creates validated archives, builds native `.pkg`/`.exe` installers, provisions/exercises native runtimes, builds and signs the [Android app](#android-app), and only then publishes a release and `SHA256SUMS` covering all archives, installers and the APK, with GitHub-generated notes; dev builds are marked as prereleases. macOS app bundles travel between runners as tar archives to preserve symlinks. The website redeploys after every successful release. Container images are built only after a stable release from main. Native build failures leave no newly published release from this pipeline.

The same release workflow builds `imprint-chrome-extension.zip`, validates its
contents and loads that exact ZIP after extraction in disposable Chromium. This
job is required by publication, and the extension ZIP is required in the complete
asset set and covered by `SHA256SUMS`. Branch CI exercises packaging in temporary
test directories; it does not publish extension releases. The local packager also
writes a `.zip.sha256` sidecar. See [ADR 0030](adr/0030-chrome-extension-release-zip.md).

Use the **Build release artifacts** manual workflow on main or dev for a build-only validation run. It does not publish. A branch-policy job rejects any other source ref before packaging starts. Native checks run on the owner's runners ([CI runners](ci-runners.md)): Linux x64 and emulated ARM64 and the Windows VMs on bedrock, and Apple silicon jobs on the laptop; local verification results and outstanding platform checks are in [platform validation](platform-validation.md).

On a push to `dev` or `main`, CI compares the push's starting and ending commits.
A change under `installers/` or to `.github/workflows/build-release.yml` adds two native installer checks.
The Windows runner installs Inno Setup and compiles `installers/windows/imprint.iss` with a stub executable.
The Apple silicon runner builds a minimal package with `installers/macos/build-pkg.sh`, expands it and rejects a missing component PackageInfo or any `<relocate>` list.
These checks neither install nor publish the packages.
Pull requests, manual CI runs and unrelated pushes skip both jobs ([ADR 0112](adr/0112-ci-runs-on-the-owners-machines.md)).

Branch push and PR CI run Go checks, Python dependency/unit/runtime checks on five native targets, dashboard lint/production build/Playwright, Electron navigation/service/lifecycle tests and workflow linting. Electron packaging/archive-content checks belong to the release workflow on main and dev; container builds/smoke run only on main. A pull request's newer push cancels its older CI run. Signing/notarization and interactive GUI/tray checks remain separate release requirements; see [installer limitations](../installers/README.md).

A started CI run for a push to `dev` or `main` is not cancelled by a newer push: GitHub keeps one running and one pending run per branch, and a newer push replaces the pending one, so each finished run is a verdict on everything merged up to its commit ([ADR 0294](adr/0294-ci-on-dev-and-main-runs-to-completion.md)). A commit whose pending run was replaced gets no verdict of its own; on `main`, that cancellation can fail the release gate for the same commit.

A `dev` or `main` run that started and then ended `cancelled` may have been cancelled by hand or by a tool using someone's token.
The job annotation "The run was canceled by @…" identifies that kind of cancellation.
A concurrency cancellation says "Canceling since a higher priority waiting request for ci-… exists", and a replaced pending run never starts a job.
Cancelling a running `dev` run lets the pending run start sooner and leaves the cancelled run's commit without a verdict.

Land checks push CI for the exact current remote base SHA and treats a cancelled run as pending.
If Land has no recorded failure for the base, it may continue after `dispatch.ci_wait_minutes` expires.
An existing failure keeps Land on hold until CI passes on the current remote base SHA.
See [ADR 0308](adr/0308-land-waits-for-the-remote-bases-ci.md).
Mend ignores a cancelled workflow run when deciding whether that run warrants a `ci_failed` symptom.

An automatic `main` Release requires successful push CI on the Release run's own commit and its gate fails if that CI run was cancelled.
Rerun the cancelled push CI with `gh run rerun <ci-run-id>`.
After CI passes on that commit, rerun the failed Release gate with `gh run rerun <release-run-id> --failed`.

CI test jobs get 60 minutes, or 120 for native Windows tests.
The nightly emulated arm64 test and smoke jobs each get 90 minutes (see [CI runners](ci-runners.md)).
On the Linux runners, Playwright installs Chromium and its system libraries with `npx playwright install --with-deps chromium`.
Browser tests still launch Chromium and fail if required runtime libraries are missing.

The separate [nightly Trivy security scan](security-scanning.md) checks source, dependency locks, configuration and secrets daily at 01:23 UTC, publishes reports and fails on high/critical findings. It also has a manual trigger.

Version injection uses `main.version`; override with `VERSION=vX.Y.Z`. Avoid committing local regenerated binary/static-export output as an incidental change.

## Android app

Every release carries `istaryo-android-arm64.apk`, the [Android app](../android/README.md) with the release's version ([ADR 0514](adr/0514-the-android-app-ships-as-a-signed-apk-in-each-github-release.md)).
`build-release.yml` builds it in its `android` job, which calls the reusable workflow [`android-apk.yml`](../.github/workflows/android-apk.yml) on the self-hosted Linux runner.
How the job signs, and why a release waits for the APK, is [ADR 0515](adr/0515-only-a-publishing-run-signs-the-apk-with-the-release-key-outside-gradle.md).

### The job

1. It runs `tests/test_android_release.py` and the sync core's satellite tests (`test_satellite`, `test_satellite_sync`), the code the app bundles.
2. `scripts/android_release.py version` turns the release's version into the APK's version name and code, and fails on a version it cannot encode.
3. In the image `cimg/android:2026.12.1`, pinned by digest in the workflow (Ubuntu 24.04, OpenJDK 17, Android platform 36, build-tools 36.0.0), `scripts/android-build-apk.sh` builds from a checkout that keeps no token, without any secret.
   uv 0.13.6, checked against `requirements/runtime-manifest.json`, installs the Python 3.13 that Chaquopy compiles with.
   The Gradle 9.4.1 wrapper runs the app's JVM unit tests (`testArm64DebugUnitTest`, in `android/app/src/test`) and `assembleArm64Release` with `-PistaryoUnsignedRelease=true` and the version.
   Before packaging, Gradle downloads Node 22 and runs `npm ci` and the dashboard's static export in `imprint/ui`, whose satellite page the app serves.
   Gradle, its plugins, Node, npm and Chaquopy download what they need, so the runner needs network; nothing is cached between runs.
4. A second container from the same image, without network, runs `scripts/android-sign-apk.sh`, and `scripts/android_release.py check` checks what it reports (below).
5. A publishing run uploads the APK as the artifact `android-apk`, which `publish` requires.

The runner drives the host's Docker, so both containers get the files through `docker cp`, as the voice-engine build does ([CI runners](ci-runners.md)).

### Version code

The version name is the release's version without its `v`.
The version code is `((MAJOR × 1000 + MINOR) × 1000 + PATCH) × 100 + slot`, where the slot is N for the prerelease `vX.Y.Z-dev.N` and 99 for the stable `vX.Y.Z`.

| Release | Version code |
| --- | --- |
| v0.81.0-dev.1 | 8100001 |
| v0.81.0-dev.3 | 8100003 |
| v0.81.0 | 8100099 |
| v0.81.1-dev.1 | 8100101 |
| v0.82.0-dev.1 | 8200001 |

Every dev build of a version is below its stable release, so a phone on dev builds updates to the stable release, and the stable release updates to the next version's dev builds.
The job refuses any other form of version, a dev number of 0 or above 98, a minor or patch number above 999, and a code above Google Play's 2,100,000,000 (from major version 21).
A local build without the version properties is `0.0.0-local` with code 1.

### Signing and checks

The signing container aligns native libraries to 16 KB with `zipalign -P 16` and signs with `apksigner` with schemes v2 and v3, keeping that alignment.
v1 (JAR signing) is off, because Android 11, the app's minimum, reads v2, and v4 is off so no `.idsig` file comes out.
Passwords reach `apksigner` and `keytool` as `file:` arguments, never on a command line.
`zipalign -c -P 16` then checks the alignment, and the container writes what `apksigner verify --verbose --print-certs` and `aapt2 dump badging` report.

`scripts/android_release.py check` fails the job unless:

- `apksigner` verified the APK with scheme v3 (and v2 too if the APK installed below Android 9, which reads only v2) and lists exactly one signer;
- that signer's certificate SHA-256 is the expected one: for a release, the fingerprint committed in [`android/release-signing-cert.sha256`](../android/release-signing-cert.sha256);
- the package is `com.istaryo.satellite` with the release's version name and code;
- the APK is at most 40 MiB; the spike's release APK was 25.3 MiB ([report](evidence/2026-12-19-android-spike.md)).

### The release key

Only a publishing run, `release.yml` calling `build-release.yml` with `publish`, passes the repository secrets `ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD` to `android-apk.yml`.
The keystore is PKCS12 with the alias `istaryo` and one password for the store and the key.
The job writes the decoded keystore and the passwords to files in its temporary directory that only its user can read, copies them into the signing container, and removes them in a step that always runs.
No secret is printed or committed; GitHub masks them in logs too.

GitHub secrets cannot be read back, so the maintainer keeps a recoverable copy of the keystore and its password outside GitHub.
An APK signed by any other key cannot update an installed app: losing every copy means no update can be signed for the phones that have it, and each must uninstall and reinstall, its data returning by sync.
Changing the key is a key rotation: it needs `apksigner`'s v3 lineage and a new `release-signing-cert.sha256`, and so a new decision.

A publishing run without all four secrets warns, signs nothing and uploads no APK.
`publish` requires `istaryo-android-arm64.apk`, so it then fails and nothing is released: no release goes out without the release-signed APK.

### Test builds

Any run that does not publish is a test build.
The signing container makes a throwaway key, the check expects that key's certificate, and the APK is uploaded as `istaryo-android-arm64-test.apk` in the artifact `android-apk-test`, which `publish` never downloads.
A test build reads no signing secret and publishes nothing.
Its key differs from the release's, so it cannot update a release installation or be updated by one.

GitHub starts a workflow by hand only once the workflow is on the default branch.
Once `android-apk.yml` is on `main`, run a test build from any branch:

```bash
gh workflow run android-apk.yml --ref <branch> -f version=v0.0.0-dev.1
```

The version must be `vX.Y.Z` or `vX.Y.Z-dev.N`.
Until then, a **Build release artifacts** build-only run on `dev` or `main` (`gh workflow run build-release.yml --ref dev`) includes the same test build beside every platform; its version input defaults to `v0.0.0-dev.1`.

## Docker relay

```bash
docker build -t imprint-relay .
docker run -p 8430:8430 imprint-relay
```

The relay Dockerfile accepts `--build-arg VERSION=vX.Y.Z`. See [Docker](docker.md) and `docker-compose.relay.yml` for deployment configuration.

## Desktop compatibility

Electron is pinned to 45.0.0. The Apple Silicon app/pkg requires macOS 14 for MLX. [ADR 0404](adr/0404-apple-silicon-models-run-on-mlx.md) Native signing/notarization and OS execution remain required before declaring a release validated.

## Full runtime container

`Dockerfile.base` holds the Python 3.12 image (pinned by digest), system packages and a venv from the hashed base, CPU and `llm` (llama.cpp CPU build) locks; `Dockerfile.imprint` adds the CLI and a fresh dashboard on top of it (`BASE_IMAGE`, by default `imprint-base:local`). Build them in that order: `docker build -f Dockerfile.base -t imprint-base:local .`, then `docker build -f Dockerfile.imprint -t imprint-local .`. The Image workflow publishes the base as `ghcr.io/alexandruleca/imprint-base:<hash>`, tagged by [`scripts/base-image-tag.sh`](../scripts/base-image-tag.sh) from `Dockerfile.base` and the three lock files, and builds it only when that tag is new: the arm64 dependency install runs under emulation for about 35 minutes, while a release on an existing base needs minutes. CI's `container` job uses the published base or builds this commit's. `.dockerignore` excludes local state and build caches. Runtime requirements include the checksum manifest; Go/Python share `IMPRINT_DATA_DIR`. Publish `-p 127.0.0.1:8420:8420` and the Artifact origin's `-p 127.0.0.1:8421:8421`, mount `/data`, and use `docker exec <container> istaryo doctor --json --probe-mcp` to diagnose it. Container ARM and GPU execution remain separate validation targets.

## Website deployment

`pages.yml` builds `site/` and deploys it to GitHub Pages on its own: no CI run, test or Release has to pass first ([ADR 0429](adr/0429-the-website-deploys-by-hand-from-main-or-dev-without-ci.md)).
It runs on pushes to `main` that touch `site/`, `docs/`, `README.md` or `BENCHMARK.md`, after each completed Release on `main` (so the download page lists the new assets), and by hand from `main` or `dev` at any time:

```bash
gh workflow run pages.yml --ref dev     # publish dev's site now
gh workflow run pages.yml --ref main    # publish main's site again
```

The newest run wins: a later deploy from `main` replaces one from `dev`.
A run started on any other branch, including `Dev` or `MAIN`, fails its `check` job with the reason and never reaches `publish`, the one job that holds the concurrency group `pages`, so it cannot cancel a deploy ([ADR 0435](adr/0435-the-website-deploy-checks-its-branch-before-it-joins-the-deploy-group.md)).
The build and deploy are in `pages-publish.yml`, which only `pages.yml` starts.
The `github-pages` environment's deployment branches are `main` and `dev` only.

GitHub Pages must use **GitHub Actions** (`build_type=workflow`), matching `pages.yml`. The old branch-root/Jekyll mode ran a second failing `pages-build-deployment` job alongside successful Astro deployments. The repository setting was corrected on 2026-10-23; the existing custom domain was retained.

The native desktop-launch fixture publishes its captured arguments by a same-directory rename, so polling never reads partially written JSON (including on Windows).

Desktop service ownership is defined in [ADR 0025](adr/0025-desktop-owned-background-service.md). `node --test ui-electron/*.test.js` exercises navigation, hidden spawning, splash ordering, hide/reopen, retry and explicit Quit. Native Python tests start the actual API with a lifetime pipe and verify shutdown. Windows CI additionally runs `scripts/test-windows-launcher.ps1` against a disposable ready installation; the fixture checks the direct GUI target and argument quoting without touching client profiles. Release ASAR checks require the startup assets and service module. These automated checks do not replace interactive console/tray/Dock validation.

WSL client registration is covered by Go profile-preservation fixtures and Python path/hook policy tests on the native CI matrix. The Windows setup regression also verifies replay of saved WSL selections. For a real interoperability check, run `scripts/test-wsl-interop.py --windows-cli <WSL-path-to-imprint.exe> --windows-python <Windows-venv-python-path>` with the base Python dependencies inside WSL. It creates disposable Claude/Codex homes and Windows data, exercises setup/idempotence, hooks, the `imprint` command (root approval, refusal, a Linux installation's link kept), actual MCP discovery/context and removal, then cleans its successful fixture. It reuses the supplied interpreter read-only; it never provisions or edits real client profiles. Windows CI does not imply that a WSL distribution is available. See [ADR 0026](adr/0026-windows-installer-wsl-client-bridge.md).

Uninstall cleanup is shared with `istaryo disable` and, per client, `istaryo disconnect` (ADR 0053). Native CI runs configuration-preservation, retry-journal and foreign-runtime fixtures on every Go target; Windows also runs `scripts/test-windows-uninstall.ps1` with successful stderr, nonzero exit and missing CLI cases. Native Inno uninstall must complete cleanup before files are removed. The Windows release job also uninstalls its disposable real installation and verifies that a process running from its venv is stopped, the install folder is gone, and MCP/hook/rule cleanup ran. Process ownership and stopping are covered by Go tests on every target. Integration journals and their backups are private installation state and are rejected by release validation. See [ADR 0027](adr/0027-symmetric-uninstall-and-branch-sync.md) and [ADR 0028](adr/0028-complete-uninstall.md).

Pull requests target `dev`; `main` only fast-forwards to a tested `dev` commit, so `dev` already holds everything `main` releases and nothing synchronizes it back ([ADR 0085](adr/0085-main-only-fast-forwards-to-dev.md)). Never force a push; a fast-forward of `main` that fails means `main` took a commit outside `dev`, which `dev` must take first.

`scripts/test-wsl-uninstall.py --windows-cli <WSL-path-to-imprint.exe> --windows-python <Windows-venv-python-path>` copies the CLI and bridge to a private Windows tree, connects disposable WSL profiles, and exercises actual native disable/uninstall, failure retry, `--keep-data` and default data removal. It never disables the supplied installation or edits real client profiles.


## Audio transcription runtime

The hashed CPU overlay also installs faster-whisper/CTranslate2 and PyAV for
[audio ingestion](audio-ingestion.md). It keeps the existing single CPU ONNX
build for VAD. Transcription explicitly uses CPU/int8; no NVIDIA libraries,
PyTorch or external FFmpeg executable are required. PyAV 15.1.0 is pinned on
Apple Silicon macOS because its wheel retains the macOS 13 baseline; other
targets use 19.0.2. See [ADR 0096](adr/0096-cpu-whisper-runtime-for-audio-imports.md).

Model files are not distribution artifacts: an uncached audio import downloads
and verifies the chosen revision/size/SHA256-pinned assets into the data
model cache. Runtime installation, ordinary text ingestion and opening Settings
never download speech weights. The default download is about 1.51 GiB; the Small
option is about 464 MiB. `scripts/smoke-runtime.py` checks native package imports
and CPU int8 availability without downloading weights. Native multilingual
execution uses `scripts/smoke-audio-ingest.py` with disposable data and supplied
fixtures; run it on each target before declaring platform execution validated.

## Bundled Echo speech engine

Release packaging requires native `voice-engine-*` artifacts from the reusable
`voice-engine.yml` workflow for Linux x64 and Windows x64. Apple Silicon uses the locked MLX Audio packages.
Linux builds run in manylinux_2_28 and link the C++/GCC runtime statically. Model
weights are excluded; engine source, integrity metadata and notices are included.
Archive staging verifies target architecture, fingerprints and executability.
Linux ARM archives omit the unsupported speech engine. `REQUIRE_VOICE_ENGINE=1`
makes a missing supported-target bundle fatal, as set by release CI.

For a developer bundle, run the native Python with filelock installed:

```bash
python -m imprint.voice_bundle --build-root /tmp/imprint-engine-build --output build/voice/voice-engine-linux-x64 --jobs 4
```

Select the output target matching the current OS; this builder is native, not a
cross-compiler. It needs CMake and a C++ toolchain but downloads no speech weights.
To exercise release-style setup in a checkout, copy that target directory to
`imprint/voice-engine` (gitignored). `scripts/smoke-voice-desktop.py --bundled-setup`
uses a disposable cache, seeds only verified model weights and clears PATH to
prove managed setup does not discover developer tools. See
[ADR 0047](adr/0047-bundled-private-voice-engine.md).

## macOS laptop runners

Trusted push/manual macOS jobs run on the owner's Apple silicon laptop instead of
hosted macOS: native CI, native voice checks, macOS installer packaging and Electron packaging. Each job runs in its own
disposable Tart VM ([ADR 0115](adr/0115-apple-silicon-jobs-run-in-disposable-tart-vms.md)).
Pull requests run no macOS jobs ([ADR 0112](adr/0112-ci-runs-on-the-owners-machines.md));
the other runners are described in [CI runners](ci-runners.md). There are no Intel
macOS jobs ([ADR 0111](adr/0111-intel-macs-are-not-supported.md)).

| Runner | Labels | Supervisor |
|--------|--------|-----------|
| `Outland-vm-<timestamp>`, one per job | `[self-hosted, macOS, ARM64, imprint-apple-silicon]` | `~/.local/share/github-runners/imprint-vm` |

The LaunchAgent `tech.imprint.vm-runner` runs
[`.github/runners/macos/supervise.sh`](../.github/runners/macos/supervise.sh). Every
30 seconds it asks GitHub for queued jobs labelled `imprint-apple-silicon`. For
each, it clones the golden VM `imprint-runner-golden`, boots it headless, mints a
just-in-time runner configuration on the host and hands it to the guest over
`tart exec` stdin. The guest runner takes exactly one job; the supervisor then
deletes the VM and the registration. A VM whose runner gets no job within ten
minutes is discarded. One VM (6 CPUs, 8 GB) runs at a time; the supervisor keeps
the laptop from idle-sleeping only while a job runs. Jobs queue while the laptop
sleeps or is offline; there is no automatic paid hosted fallback.

Host prerequisites: Tart (installed from its notarized GitHub release into
`~/.local/opt`, linked as `~/.local/bin/tart`; the Homebrew tap's formula fails on
current Homebrew), `gh` logged in with `repo` scope, and `jq`. The supervisor uses
a fine-grained token with *Administration: write* on this repository when one is
stored in the keychain item `imprint-vm-runner`
(`security add-generic-password -s imprint-vm-runner -a "$USER" -w`), else the `gh` login.

- Bake or refresh the golden VM: `.github/runners/macos/prepare-image.sh`. It
  clones the base image pinned by digest in
  [`common.sh`](../.github/runners/macos/common.sh), grows its disk to 100 GB,
  installs Homebrew `cmake`, `librsvg` and `python@3.12`, and installs the latest
  Actions runner checked against the SHA256 in its release notes. Re-run it when
  GitHub deprecates the baked runner version, and bump the digest to move the
  guest to a newer macOS.
- Install or update the supervisor: `.github/runners/macos/install.sh` (copies the
  scripts to `~/.local/share/github-runners/imprint-vm`; `--uninstall` removes it).
  Its log is `~/Library/Logs/tech.imprint.vm-runner/supervise.log`.

Jobs create a fresh Python virtual environment from the image's `python3.12` under
runner temporary storage; workflow setup actions supply Go and Node 22.
`actions/setup-python`'s prebuilt macOS interpreter requires `/Users/runner`, so
macOS jobs do not use it. The macOS app artifact preserves symlinks while omitting
AppleDouble and extended attribute metadata so Linux packaging receives only
bundle files.

The package job validates the expanded payload and compiled helper, then installs
the pkg with `sudo installer`, bootstraps it and smokes the installed runtime. The
install step refuses to run on a self-hosted runner whose environment lacks
`IMPRINT_DISPOSABLE_RUNNER=1`, which only the VM image sets. If it refuses on a
VM runner, the golden VM lacks the runner's `.env`; re-run `prepare-image.sh`.

Guests run on Tart's default NAT network and can reach the host and LAN. Tart's
`softnet` isolation would block that but needs a one-time privileged setup and is
not enabled, so the VMs are not a boundary for untrusted code (see
[CI runners](ci-runners.md#security)). Do not approve untrusted workflow runs
targeting these runners; restrict repository write access and review workflow
changes. GitHub recommends private repositories for self-hosted runners:
[runner security guidance](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners).
