---
title: ADR 0434 — The desktop app is named Istaryo and keeps its identity
description: The desktop app, its windows, tray, macOS bundle and Windows shortcuts say Istaryo, while its app ids, Electron profile folder, Windows AppId and install folder stay; an update from a release named Imprint replaces /Applications/Imprint.app with a link to Istaryo.app until nothing runs from it and removes the Windows shortcuts that open this installation.
---

- Status: Accepted
- Date: 2026-12-14
- Scope: the macOS and Windows update paths are checked by the release workflow on its macOS and Windows runners; they were not run while this record was written
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo; this record carries it out for the desktop app and its installers), [ADR 0433](0433-the-istaryo-command-is-a-link-to-imprint-on-linux-and-macos-and-a-copy-on-windows.md) (the istaryo command), [ADR 0179](0179-the-macos-desktop-app-is-com-alexandruleca-imprint-desktop.md) (the desktop app's bundle identifier), [ADR 0074](0074-uninstall-removes-the-shared-desktop-profile.md) (the shared desktop profile), [ADR 0023](0023-update-by-installation-type.md) (update by installation type), [ADR 0055](0055-ad-hoc-signed-macos-desktop-bundle.md) (ad-hoc signing), [Installation](../installation.md#updating-from-a-release-named-imprint)

## Context

ADR 0430 names the desktop app Istaryo and keeps its ids.
People see the old name in these places: the window titles, the tray tooltip and menu, the macOS menu bar, the startup screen, the macOS bundle `/Applications/Imprint.app` (and `~/Applications/Imprint.app` that setup writes for an `install.sh` installation), the Windows Start menu folder, its shortcuts and Apps & features, and the Linux menu entry.
v0.75.x installations must update to the renamed app and keep their state.

The desktop app's state lives in its Electron profile: window positions, the dashboard's browser storage and `wake.json` ("Hey Echo", ADR 0137).
Electron puts the profile at `<appData>/<app.name>`, and `app.name` is the shipped `package.json`'s `productName`, else its `name`.
electron-builder 26.15 uses `build.productName` for the bundle, the executable and their version info, but writes only `build.extraMetadata` into the `package.json` inside `app.asar`.
So `ui-electron/package.json`'s `name`, `imprint-ui`, sets the profile folder, and `build.productName` does not.
On 2026-12-14 a Linux package built with `build.productName` set to Istaryo held `"name": "imprint-ui"` and no `productName`, and Electron 45.0.0 started headless with that `package.json` reported `app.name` `imprint-ui` and `userData` `~/.config/imprint-ui`.
ADR 0179 says the profile folder follows the product name `Imprint`; that is not what Electron does, and this record does not rely on it.
Outside Electron, `internal/platform.DesktopProfileDir` and both uninstallers name `imprint-ui` directly ([ADR 0074](0074-uninstall-removes-the-shared-desktop-profile.md)).
`app.name` also keys Electron's default Windows AppUserModelID, the safe-storage keychain item and the Linux window class.

On macOS, Installer treats a bundle in a package as relocatable by default: when a bundle with the same identifier is already installed elsewhere, it installs the payload there.
`Istaryo.app` keeps the identifier `com.alexandruleca.imprint`, so without a change Installer would put the new bundle into the existing `/Applications/Imprint.app`.

A v0.75.x installation updates itself with its own code (ADR 0023).
For the macOS package, `finishMacPkgUpdate` in v0.75.1's `cmd/update.go` opens the new package, then runs `/Applications/Imprint.app/Contents/Resources/imprint/bin/imprint version` and expects the new tag before it runs that binary's `setup` and `ui restart`.
If `Imprint.app` is gone, that check fails and the update stops with an error, although the new app is installed.

The Windows installer of v0.75.1 has `AppName` Imprint, its AppId GUID, `DefaultDirName={localappdata}\Programs\Imprint` and `DefaultGroupName=Imprint`.
Inno Setup reuses the previous Start menu folder on an update unless `UsePreviousGroup=no`, and an `[InstallDelete]` entry deletes a file whatever it points to.

## Decision

The desktop app says Istaryo everywhere people see its name, and keeps every identifier and folder its state or its updates depend on.

- **Electron.** `build.productName` is Istaryo, so the bundle is `Istaryo.app` and the Windows executable `Istaryo.exe`.
  `name` stays `imprint-ui`, so the profile folder and `app.name` stay; nothing calls `app.setName` or pins `userData`.
  Windows, the tray, menus, dialogs and the startup screen say Istaryo, and on macOS the app sets its own menu bar so About, Hide and Quit say Istaryo rather than `app.name`.
  A release check reads the packaged `app.asar` and fails if its `package.json` would name another profile folder (`ui-electron/verify-package.js`).
- **macOS package.** It installs `/Applications/Istaryo.app` with the identifier `com.alexandruleca.imprint` and bundle relocation turned off (`pkgbuild --component-plist` with `BundleIsRelocatable` false).
  Its postinstall replaces an earlier release's `/Applications/Imprint.app` with the relative link `Imprint.app -> Istaryo.app`, only when that app is ours: a real folder with our identifier, launcher and release tree, on a machine that now has the new binary.
  It removes `Uninstall Imprint.command` only when it is the file an earlier release installed.
  The link is removed only by a `setup` for every client (`retirePackageAppLink`), after that run has connected them all, and only when it points to `Istaryo.app`, no process runs from it, and no client's registry, hooks file or the shell's rc file still names a path under it.
  Setup registers Claude Code again when its registration runs the runtime from `Imprint.app`, since it otherwise keeps any registration named `imprint`; the clients list and cleanup count a registration naming that path as this runtime's.
  The update and setup code find the binary through either path.
- **macOS from `install.sh`.** Setup writes `~/Applications/Istaryo.app` and removes the `~/Applications/Imprint.app` it wrote for the same installation, recognised by its launcher's project line.
- **Windows installer.** `AppName` is Istaryo; the AppId, the launcher mutex and the install folder `{localappdata}\Programs\Imprint` stay.
  `UsePreviousGroup=no` makes the Start menu folder Istaryo on an update.
  After installing, it removes `Imprint.lnk`, `Repair Imprint.lnk` and `Uninstall Imprint.lnk` from the old Start menu folder, the folder once empty, and `Imprint.lnk` on the desktop, each only when its target and arguments name this installation's folder.
- **Linux.** The menu entry keeps its file `imprint.desktop` and its `X-Imprint-Project` marker, and is named Istaryo, with `imprint` among its keywords.

## Rejected alternatives

- **Pin the profile with `app.setPath('userData', …)` or `app.setName('imprint-ui')`.** Neither is needed while `name` stays, and `app.setName` would also have to run before anything reads `app.name`.
  The packaged `package.json` already gives `imprint-ui`, and the release check fails the build if it stops doing so.
- **Rename the profile folder and move it on first start.** It would move the safe-storage key, the Windows AppUserModelID and the Linux window class with it, and a copy has to handle a running old app and a failed move, for no visible gain: people never see the folder.
- **Keep the bundle named `Imprint.app` and change only its display name.** Finder, Spotlight and Launchpad would still show `Imprint.app` in places, and ADR 0430 names the app Istaryo.
- **Remove `/Applications/Imprint.app` in postinstall.** v0.75.1's updater reads the new version through that path, so every update from it would end in an error after installing.
- **Remove the link when the app next opens.** The launcher runs setup only when the environment is missing, so after a package opened by hand or a failed setup, Claude Code's hooks and every client's registration still run the runtime through the link; without it, the `PreToolUse` hook on Read, Grep and Glob exits with status 2 and blocks those tools.
- **Link only `Imprint.app/Contents/Resources/imprint/bin/imprint`.** The updater also runs `setup` and `ui restart` through that path, and a half bundle under the old name would show in Finder and Launchpad as an app that does not open.
- **Leave relocation on.** Installer would put the new payload into the existing `Imprint.app`, so no `Istaryo.app` would appear on an update.
- **`[InstallDelete]` entries for the old shortcuts.** They delete by name, so a shortcut someone else put there under that name would go too; the `[Code]` step reads each shortcut first.
- **A new install folder, `Programs\Istaryo`.** Inno Setup keeps the previous folder on an update anyway, and a second folder for fresh installs would split documentation, support and the release smoke tests between two paths for no visible gain.

## Consequences

- The profile, `wake.json`, the data directory, the macOS bundle identifiers and the Windows AppId are those of v0.75.x, so an update keeps them.
  macOS privacy grants follow the identifiers as before; with ad-hoc signing, macOS already ties them to each build (ADR 0179), so an update may ask again for the microphone, as earlier updates could.
- A desktop app still running from `Imprint.app` during a package update keeps running, but its helper processes now resolve to `Istaryo.app`, whose helpers are named `Istaryo Helper`, so new windows may fail until it is reopened.
- The link stays through the update itself, since the earlier release's updater runs that setup from it, and goes at the next setup for every client: the next update's, or `istaryo setup`.
  It also stays while a client file still names it, such as the registry of a client no longer installed, or when the person cannot remove it (it is root's, in `/Applications`); it does no harm and points to the new app.
- An `Imprint.app` that is not ours, or one the person moved elsewhere, is left alone.
- Windows: a taskbar or Start pin made from an old shortcut keeps working, since the launcher's path is unchanged, and keeps the old name.
  When Windows Script Host is disabled, the old shortcuts cannot be read and are kept; the installer log says so.
- The Linux AppArmor profile setup installs keeps its comment naming the Imprint desktop app: setup compares the installed profile byte for byte, so changing it would ask for `sudo` again on every installation.
- `installers/macos/Imprint.app.template` keeps its folder name; only the bundle it builds is named `Istaryo.app`.

## Invalidation conditions

- If no supported installation runs a release whose updater reads `/Applications/Imprint.app`, drop the link from postinstall and the code that removes it.
- If the macOS app is signed with a Developer ID, check that its designated requirement still names `com.alexandruleca.imprint` before relying on grants carrying over.
- If electron-builder starts writing `build.productName` into the packaged `package.json`, the release check fails; then pin the profile folder in `main.js` before anything reads `app.name`.
- If Inno Setup's `[InstallDelete]` gains a way to delete a shortcut only when it points into `{app}`, replace the `[Code]` step with it.

## Validation

- Run on Linux (WSL2) on 2026-12-14:
  - the Electron unit tests (`node --test ui-electron/*.test.js`), including the window, tray and menu names and the shipped metadata;
  - `electron-builder --linux dir` and `node ui-electron/verify-package.js` on its `app.asar`, and Electron 45.0.0 headless on the packaged `package.json`, which reported `userData` `~/.config/imprint-ui`;
  - the Go tests for the launcher, the link removal, the update's binary path and the install kind (`go test ./cmd/ ./internal/...`), and `GOOS=windows` and `GOOS=darwin GOARCH=arm64` builds;
  - `tests/test_desktop_installers.py`, which runs the macOS postinstall against temporary folders (an earlier release's app becomes the link, a foreign or partial app stays, a fresh install makes no link) and checks the Inno script and the package's relocation setting;
  - `tests/test_release_validation.py` for the macOS bundle names and identifiers.
- Checked by the release workflow, not run here:
  - the macOS app's names and identifier, and its packaged profile name;
  - the Windows executable's product name;
  - on macOS, installing v0.75.1's package, then this one, and checking the link, the old path's version line, the uninstall commands and the profile;
  - on Windows, installing v0.75.1 with its desktop shortcut and a foreign shortcut in its Start menu folder, then this installer, and checking the old shortcuts, the foreign one, the new ones, Apps & features, the install folder and the profile.
- Not checked anywhere: the macOS menu bar on a real Mac, a desktop app left running during a package update, and a pinned taskbar shortcut.
