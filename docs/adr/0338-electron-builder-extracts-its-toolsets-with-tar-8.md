---
title: ADR 0338 — electron-builder extracts its toolsets with tar 8
description: The desktop app's build overrides the tar 7 copies electron-builder and node-gyp ask for with tar 8.1.0, the only line that fixes the sixteen node-tar advisories of 2026-12-02, after the toolsets it extracts and the app it builds came out identical with either.
---

- Status: Accepted
- Date: 2026-12-03
- Related: [ADR 0186](0186-electron-builder-matches-the-desktop-apps-files-with-minimatch-11.md) (the same kind of scoped override, for minimatch), [ADR 0013](0013-remediate-security-scan-dependencies.md), [ADR 0011](0011-nightly-trivy-security-scanning.md), [security scanning](../security-scanning.md)

## Context

The nightly Trivy scan of 2026-12-02 (run 46988541770) failed on `ui-electron/package-lock.json`: sixteen high node-tar advisories (CVE-2026-140234 to CVE-2026-140252) in tar 7.5.22, and the critical cross-spawn CVE-2026-137199 in 7.0.6, which `imprint/ui/package-lock.json` also held.
Every copy is a development dependency of the build: tar comes from `app-builder-lib` 26.15.3 (`^7.5.7`) and `node-gyp` 12.4.0 (`^7.5.4`), cross-spawn from `builder-util`, `@malept/cross-spawn-promise` and eslint. None of them is in the packaged app.

cross-spawn 7.1.2 is inside every range that asks for it, so the locks take it as an ordinary update.
tar is different. 7.5.24 fixes only CVE-2026-140242; the other fifteen name 8.0.0 or 8.0.2 as the fix. The newest `app-builder-lib` (26.18.0) and `node-gyp` (13.1.0) still require `^7.5.7`.
tar 8 is a new API: Node 22 or later, no callbacks, no Node.js streams. `extract()` reads a `file` or an `input`, and returns a promise.

Of tar's callers in the build, three matter:

- `app-builder-lib/out/util/electronGet.js` calls `await tar.extract({ file, cwd, strip: 1 })` on every `.tar.gz` toolset it downloads with a pinned checksum: 7-Zip for Linux, macOS and Windows, the icons bundle, the AppImage runtime, the NSIS bundle and the macOS Linux tools. tar 8 keeps that call.
- `app-builder-lib/out/targets/archive.js` creates `tar.*` targets. The app builds no such target (AppImage, NSIS, portable, dmg).
- `node-gyp/lib/install.js` pipes a download into `tar.extract({ cwd, strip, ... })` with no file. tar 8 does not support that. node-gyp runs only when `@electron/rebuild` finds native modules, and `ui-electron/package.json` has no runtime dependencies.

## Decision

`ui-electron/package.json` overrides tar with a key limited to the versions that lack the fixes:

```json
"overrides": {
  "minimatch@>=7.0.0 <11.0.1": "^11.0.9",
  "tar@>=7.0.0 <8.0.2": "^8.1.0"
}
```

`app-builder-lib` and `node-gyp` get tar 8.1.0, and the lock drops tar 7's own dependencies (`minipass`, `minizlib`, `chownr`, `@isaacs/fs-minipass`, its `yallist`).
Both locks take cross-spawn 7.1.2 without an override.

## Rejected alternatives

- **tar 7.5.24.** It is inside the requested ranges but fixes one of the sixteen advisories.
- **Wait for electron-builder and node-gyp.** Neither has a release, or a prerelease, that requires tar 8.
- **Suppress the tar findings in `.trivyignore.yaml`.** [Security scanning](../security-scanning.md) says not to suppress a finding just to pass, and a fixed release exists that the build can use, as in [ADR 0186](0186-electron-builder-matches-the-desktop-apps-files-with-minimatch-11.md). The archives are checksummed downloads, but the build machines extract them with the code the advisories name.
- **A blanket `"tar": "^8.1.0"` override.** It would also move any tar 6 or older that a later dependency brings, outside the advisories' range.

## Consequences

- The desktop build extracts its toolsets with tar 8.1.0. CI and the release build the desktop app on Node 22, which tar 8 requires.
- If the app ever gets a native module, `@electron/rebuild` runs node-gyp, and node-gyp's streamed header download fails under tar 8. The build then stops with an error; it does not package something different.
- Each electron-builder update has to keep the override valid, as with minimatch.
- Nothing changes in the dashboard (apart from cross-spawn in its lock), the website or the Python runtime.

## Invalidation conditions

- If `app-builder-lib` and `node-gyp` require tar 8.0.2 or later themselves, remove the override.
- If tar publishes a 7.x release that fixes all sixteen advisories, take it and remove the override.
- If the app adds a native module, or a build packages different files with the override than without it, remove the override and record how the findings are handled instead.

## Validation

All of this ran on Linux x64 with Node 22.23.5 and electron-builder 26.15.3, on clean exports of the repository, before the change was committed.

- **Toolsets compared.** `app-builder-lib`'s own `downloadBuilderToolset` extracted, into fresh caches, the seven `.tar.gz` toolsets the Linux, Windows and macOS builds use (7-Zip for linux-x64, darwin-arm64 and win-x64; icons 1.1.0; AppImage runtime 1.0.3; NSIS 1.2.1; linux-tools-mac darwin-arm64), once with tar 7.5.22 and once with tar 8.1.0 from the same archives. The 748 entries (602 files, 77 symbolic links) are identical in mode, size, SHA-256 and link target.
- **Builds compared.** `electron-builder --linux AppImage --x64` built the app with and without the override. The `linux-unpacked` trees (72 files besides `app.asar`) are identical. The `app.asar` contents (17 entries) are identical, except the `overrides` field in `package.json`.
- **Release.** Native Windows (NSIS and portable) and macOS packaging did not run before commit. Their tar calls are the toolset extraction compared above. The Release workflow then built and smoke-tested every package with the override for v0.68.0-dev.5 (run 47061422193, 2026-12-03).
