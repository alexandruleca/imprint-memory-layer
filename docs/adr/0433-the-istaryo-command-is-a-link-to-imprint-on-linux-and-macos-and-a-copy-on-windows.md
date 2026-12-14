---
title: ADR 0433 — The istaryo command is a link to imprint on Linux and macOS and a copy on Windows
description: Releases carry bin/istaryo beside bin/imprint, a relative link on Linux and macOS and a byte-identical copy on Windows; every installer, setup and update puts both names on PATH, updates by older releases bring it along, and the version line names the command that ran.
---

- Status: Accepted
- Date: 2026-12-14
- Related: [ADR 0430](0430-the-product-is-named-istaryo-and-its-internal-names-stay-imprint.md) (the product is named Istaryo; this record carries out its command), [ADR 0023](0023-update-by-installation-type.md) (update by installation type), [ADR 0028](0028-complete-uninstall.md) (complete uninstall), [ADR 0091](0091-wsl-homes-with-a-connected-client-get-the-imprint-command.md) (WSL homes get the imprint command), [Installation](../installation.md#the-istaryo-command)

## Context

On 2026-12-14 Alex renamed the product Istaryo: the command becomes `istaryo`, and `imprint` stays a permanent alias that runs the same binary, so hooks, scripts, client registrations and muscle memory keep working.
Internal names stay `imprint`, among them the release archives `imprint-<os>-<arch>.{tar.gz,zip}` and the `bin/imprint[.exe]` inside them, which installed releases' `imprint update` looks for.

Before this record, `imprint` reached `PATH` in these ways:

- `install.sh` linked `~/.local/bin/imprint` to `~/.local/share/imprint/bin/imprint`;
- the macOS package's `postinstall` linked `/usr/local/bin/imprint` into the app bundle;
- on Windows, `install.ps1` adds the installation's `bin` folder to the user `PATH`, and the Windows installer does when its "Add Imprint to the user PATH" task is chosen (unchecked by default);
- setup appended a shell alias, `alias imprint="…"` or a PowerShell `function imprint`, to the shell's rc file or profile;
- a WSL home with a connected client gets a bridge script at `~/.local/bin/imprint` ([ADR 0091](0091-wsl-homes-with-a-connected-client-get-the-imprint-command.md));
- the container linked `/usr/local/bin/imprint`.

Installed releases update themselves with their own code ([ADR 0023](0023-update-by-installation-type.md)).
For an archive installation, `updateArchive` in `cmd/update.go` renames every regular file in `bin/` to `<name>.prev`, copies the new archive over the tree file by file, links symbolic links as they are, refreshes `~/.local/bin/imprint` and runs the new binary's `setup`.
For the macOS package it opens the new `.pkg`, then reads `bin/imprint version` and expects `imprint <tag>` (`finishMacPkgUpdate`); the dashboard reads the same line (`imprint/api.py`).
So what an older release does during an update is fixed: it brings whatever the archive holds and runs the new binary's `setup`.

On Windows a per-user installation (`PrivilegesRequired=lowest`) cannot count on creating symbolic links, which need Developer Mode or an elevated process.
The Windows binary built from `e7380a86` with `go1.26.12` and `-s -w` is 9,784,320 bytes, 3,944,952 compressed with `gzip -9` (measured 2026-12-14).

A Windows installation records every WSL home it registers in `.wsl-registrations.json`, whether the registration came from the installer's wizard, `imprint wsl setup` or the dashboard.
On update and repair, only `installers/windows/imprint-setup.ps1` runs `imprint wsl setup` again, and only for the wizard's choices saved in `.wsl-integrations.txt`; before this record, neither `setup` nor `updateArchive` read the registrations.
The bridge script in a WSL home names the Windows interpreter of its registration, which `imprint wsl setup --python` can choose and the record does not keep.
A WSL home can also hold a Linux installation of Imprint: registration keeps that installation's `imprint` link in `~/.local/bin` ([ADR 0091](0091-wsl-homes-with-a-connected-client-get-the-imprint-command.md)), and a Linux release from before this record links no `istaryo` there.

## Decision

Releases carry the `istaryo` command beside `bin/imprint`:

- the Linux and macOS archives, and so the macOS app bundle, hold `bin/istaryo`, a relative symbolic link to `imprint`;
- the Windows zip holds `bin\istaryo.exe`, a byte-identical copy of `bin\imprint.exe`, and the Windows installer installs `istaryo.exe` from `imprint.exe` itself;
- `scripts/validate-release.py` refuses a release tree without it.

Every installation puts both names on `PATH`:

- `install.sh` links `~/.local/bin/istaryo` and `~/.local/bin/imprint` to `bin/imprint`;
- the macOS `postinstall` links `/usr/local/bin/istaryo` and `/usr/local/bin/imprint`, and its uninstall command removes both;
- on Windows both are in the same `bin` folder, and `install.ps1` copies `imprint.exe` to `istaryo.exe` again after extracting, which also covers a pinned release from before this record;
- the container links both into `/usr/local/bin`;
- a WSL registration writes the bridge script as `imprint` in `~/.local/bin` and, beside an `imprint` that runs this runtime's bridge, the same script as `istaryo`; both leave with the home's last registration;
- setup writes a shell alias for each name, `istaryo`'s to `bin/istaryo` when the release has it.

Updates keep both names.
Older releases' updaters copy the alias in with the archive.
`setup` links `~/.local/bin/istaryo` beside a `~/.local/bin/imprint` link that runs this binary, since older updaters refresh only `imprint`'s link; a file or working link there that is not Imprint's keeps its place.
This release's updater adds `bin/istaryo` when the release it installed has none.
Windows `setup`, which every update and repair runs, adds `istaryo` to each WSL home in `.wsl-registrations.json` whose `imprint` runs this runtime's bridge, as a copy of that `imprint` under its own name, so it keeps the interpreter that registration chose.
Only `setup` for all clients does this, as every update and repair runs it; setup for one client leaves WSL homes alone.
An `istaryo` file counts as a bridge only when it opens with the bridge's first lines, since every `imprint` binary carries the marker among its strings.
Uninstall removes `istaryo`'s link and shell alias as it removes `imprint`'s: only those that point into the installation.

In a WSL home, `istaryo` follows `imprint`, so both names reach the same store:

- beside an `imprint` that is not this runtime's bridge, such as a Linux installation's link, `istaryo` is that installation's to provide: registration and Windows `setup` write none there and remove one this runtime wrote earlier;
- `setup` on Linux replaces an `istaryo` that is a Windows installation's WSL bridge, recognized by its managed-bridge marker, with its own link when `~/.local/bin/imprint` links to its binary;
- any other `istaryo` there keeps its place.

Usage, help and the CLI's hints name `istaryo`, and both names run the same code.
The one difference is `version`, which names the command that ran: `istaryo <tag>` through `istaryo`, `imprint <tag>` under every other name.
What setup records (the `imprint` shell alias, launchers, the WSL bridge's CLI path) names `bin/imprint[.exe]`, also when setup runs as `istaryo`.

## Rejected alternatives

- **A `.cmd` shim on Windows.** Ctrl-C in a batch file asks "Terminate batch job (Y/N)?", and `cmd.exe` parses the arguments again, so `%`, `^`, `!` and quotes would reach the program changed; this is how `cmd.exe` behaves, not something measured for this record.
- **A hard link on Windows.** It costs no space, but both the Windows installer and the updater replace `imprint.exe` with a new file: the link would keep running the previous build, or vanish with the `.prev` rename, until something linked it again, and the installer's uninstaller would not know a file it never installed.
- **A symbolic link on Windows.** A per-user installation cannot rely on the privilege it needs.
- **A small launcher program on Windows.** It would be a second build that has to pass on arguments, the exit code and Ctrl-C, and keep its child in the console; a copy is the program itself.
- **Writing `istaryo` in a WSL home whatever its `imprint` is.** In a home whose `imprint` is a Linux installation's link, `istaryo` became the Windows bridge, so the two names ran two runtimes with different memory stores, and the Linux installation's next `setup` left the file and warned that it did not run Imprint (found in review of this record's first implementation, 2026-12-14).
- **Writing `istaryo` from Windows `setup`'s own paths.** A home registered with `imprint wsl setup --python` runs another interpreter, which `.wsl-registrations.json` does not record, so `istaryo` would run another interpreter than `imprint` there.
- **Narrowing the WSL claim to the installer's saved choices.** Homes registered from the CLI or the dashboard, and every `install.ps1` installation's, would keep only `imprint` after an update while the CLI's hints name `istaryo`.
- **A copy on Linux and macOS.** Tar, rsync, the package's payload and the updater all keep links, and a link cannot fall out of step with the binary.
- **`version` printing `istaryo <tag>` under every name.** An older release's macOS update would read it from `bin/imprint` after installing this release, find no `imprint <tag>`, and report that the installer did not install it.
- **`version` printing `imprint <tag>` under every name.** `istaryo version` would introduce the command under its old name.
- **Naming the invoked command in every hint.** `imprint` would print `imprint` in its help; the help names the product's command whichever name ran it.

## Consequences

- Both names work after a fresh install, an update by this or an older release, and a repair, on every platform and in the container; in a WSL home, wherever `imprint` is this runtime's bridge.
- In a WSL home whose `imprint` is a Linux installation's, `istaryo` is that installation's; one from before this record has none until it updates to a release that links it.
- Windows `setup` reaches every recorded WSL home, which starts a stopped distribution, as the installer's replay of its saved choices already did; a home it cannot reach is reported, and setup goes on.
- The Windows zip grows by one copy of the binary, about 4 MB compressed and 10 MB on disk.
- Shell rc files and PowerShell profiles gain a second managed block, `# istaryo CLI alias`.
- `istaryo version` and `imprint version` differ only in the command's name.
- Help and messages printed by the Python side, and product names in Go output, still say Imprint until the text is changed.
- The relay image keeps only `imprint`, its entrypoint.
- Linux arm64 archives attached nightly to tags from before this record are built by those tags' scripts and have no `bin/istaryo`; installing one still links `~/.local/bin/istaryo`, and its next update brings the alias.

## Invalidation conditions

- If a per-user Windows installation can create symbolic links without Developer Mode or elevation, then a link replaces the copy.
- If no release that reads `imprint <tag>` after a macOS package update can still update itself, then `version` may print `istaryo <tag>` under every name.
- If the Windows binary grows past 50 MB, then the copy's cost is weighed again against a launcher or a link.
- If Alex retires the `imprint` alias, then a new record says how installations lose it, and this one is superseded.

## Validation

Run in WSL2 (Ubuntu) on 2026-12-14:

- `go build ./...` and `go test -p 2 ./...` with Go 1.26.12, including `cmd/command_name_test.go`: the invoked name, the version line under either name, setup recording `imprint.exe` when run as `istaryo.exe`, the alias's link or copy after an archive update by the updater's own extract and overlay code (a tar.gz with the link, a zip with the copy, a zip of an older release without it), the `~/.local/bin` link beside `imprint`'s and its refusal to replace another program, and both shell aliases leaving with uninstall; `cmd/wsl_test.go` and `cmd/cleanup_test.go` cover both WSL commands.
- `tests/test_release_validation.py` checks that a release tree needs the link on Linux and macOS and the identical copy on Windows.
- `tests/test_install_commands.py` runs `install.sh` end to end, twice, against a fixture release served by a fake `curl`, and checks both links and that each name runs the release's binary.
- `cmd/wsl_test.go` checks that `istaryo` in a WSL home follows its `imprint`: written beside this runtime's bridge as that script under its own name, with an interpreter `--python` chose; written nowhere beside a Linux installation's link, a user's script or another runtime's bridge, where an earlier run's `istaryo` is removed and anything else kept; kept in a home without `imprint`.
  It also checks Windows `setup`'s pass over `.wsl-registrations.json` against a stubbed `wsl.exe`: `istaryo` added once per home, made executable as the registration's user, none beside a Linux installation's `imprint`, an unreachable distribution skipped, and nothing rewritten on the next run.
  `cmd/command_name_test.go` checks that `setup` on Linux replaces a Windows installation's bridge `istaryo` beside its own `imprint` link.
- The same `cmd` tests of both WSL commands, Windows `setup`'s pass and the `~/.local/bin` link also ran natively on Windows 11 from a cross-compiled test binary; the symbolic-link cases were skipped there for lack of the privilege.

Not run here: the Windows installer and `install.ps1`, Windows `setup`'s pass against a real WSL distribution, the macOS package, a real update from an older release, the container build, and the opt-in WSL interop smoke (`scripts/test-wsl-interop.py`, extended to check `istaryo`, also that none of this runtime's stays beside a Linux installation's `imprint`).
The release workflow's Windows smoke now checks that the installed `istaryo.exe` is `imprint.exe` and that each prints its own name, its macOS smoke checks both `/usr/local/bin` links and their version lines, and its Linux smoke runs the archive's `bin/istaryo version`.
