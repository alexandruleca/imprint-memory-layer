---
title: ADR 0430 — The product is named Istaryo, and its internal names stay imprint
description: The product is renamed Istaryo, its features grouped under five umbrellas (Imprint, Echo, Forge, Mesh and Core) that are not products, with `istaryo` as the command and `imprint` as a permanent alias, while the package, environment variables, folders, MCP server key, app ids and release archive names keep `imprint`.
---

- Status: Accepted
- Date: 2026-12-14
- Related: [ADR 0431](0431-the-site-moves-to-istaryo-com-and-the-relay-and-public-links-to-quentistaryo-com.md) (the site's, the relay's and Public links' new domains), [ADR 0179](0179-the-macos-desktop-app-is-com-alexandruleca-imprint-desktop.md) (the desktop app's bundle identifier), [ADR 0075](0075-microphone-purpose-in-the-macos-installer-wrapper.md) (the macOS installer wrapper), [ADR 0193](0193-firefox-capture-is-the-chrome-extension-signed-as-an-unlisted-add-on.md) (the Firefox add-on's id), [ADR 0023](0023-update-by-installation-type.md) (update by installation type), [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (`.imprint/workspace.json`), [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md) (built-in skills)

## Context

The project describes itself as an MCP memory server (`CLAUDE.md`), and the name Imprint covers everything it has grown to: memory, the Echo assistant, the Board and the Dispatcher, sync and Artifacts, and the runtime under them.
The website gives the Board and the Dispatcher a name of their own, the "Hive Mind" (`site/src/components/HiveMind.astro`, `docs/tasks.md`).
On 2026-12-14 Alex decided to rename the product Istaryo and to group its features under five named umbrellas.

The name is also in code and data that installs, paired devices and clients depend on:

- the Python package `imprint/` and the `IMPRINT_*` environment variables;
- the data folder `~/.imprint` and each project's `.imprint/` ([ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md));
- the MCP server key `imprint`, under which every connected client's config registers the server and from which its tool names are formed (`mcp__imprint__*`), and the built-in skills' names (`imprint`, `imprint-tasks`, `imprint-dispatch`, `imprint-artifacts`; [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md));
- the Go module `github.com/hunter/imprint`, the Electron appId `com.alexandruleca.imprint.desktop` and the macOS bundle id `com.alexandruleca.imprint`, the identities macOS keys microphone and system-audio grants to ([ADR 0179](0179-the-macos-desktop-app-is-com-alexandruleca-imprint-desktop.md));
- the release archives `imprint-<os>-<arch>.{tar.gz,zip}`, the names `imprint update` looks for (`internal/release/release.go`), and the container images `ghcr.io/alexandruleca/imprint` and `ghcr.io/alexandruleca/imprint-relay`.

## Decision

The product is **Istaryo**.
The fingerprint-ridge "i" logo stays, which is why the name starts with "i".
Istaryo is treated as a coined name, as is the relay's domain `quentistaryo.com` ([ADR 0431](0431-the-site-moves-to-istaryo-com-and-the-relay-and-public-links-to-quentistaryo-com.md)): product text gives them no origin and alludes to no other work.

### Five umbrellas

Five umbrellas group the features.
They are not products.
The first mention in a text reads "Istaryo <Name>", later ones the bare name.

- **Imprint**, memory: search and recall, ingest and learn, snapshots and restore, tagging, Organize, core memories, facts, URL ingest and the Capture extension.
- **Echo**, the assistant: Chat, voice, "Hey Echo", Reminders, Recordings and transcription, and the orb.
- **Forge**, which replaces the name "Hive Mind": the Board and Tasks, the Dispatcher and its roles, the Agents page, hosted Cursor sessions, and skills and personas.
- **Mesh**, sync and sharing: pairing and sync, the live link, the relay, Artifacts, Public links, Presentations and Comments.
- **Core**, the runtime and the promise "Your intelligence. Your infrastructure.": local models and the GPU, the vector store, workspaces, redaction and the privacy filter, client connections, the queue and upkeep, install, updates and the CLI.

### What a person sees

- The command is `istaryo`.
  `imprint` stays as a permanent alias that runs the same binary.
- The desktop app is named "Istaryo" in everything a person sees, and keeps its ids.
- The browser extension is "Istaryo Capture".
- The GitHub repository is renamed `alexandruleca/istaryo`.

### What keeps the name imprint

Internal names stay `imprint`: the memory engine is still called Istaryo Imprint, and renaming them would mean migrating every install, paired device and client config.

- The Python package `imprint/`, the `IMPRINT_*` environment variables, `~/.imprint` and `.imprint/`.
- The MCP server key `imprint`, so tools stay `mcp__imprint__*`, and the built-in skills' names.
- The Go module `github.com/hunter/imprint`, the Electron appId `com.alexandruleca.imprint.desktop`, the macOS bundle id `com.alexandruleca.imprint` and the desktop app's settings folder.
- The release archive names `imprint-<os>-<arch>.{tar.gz,zip}`, which older `imprint update` looks for, and the container image names.
- Local checkout folders, and the project name `imprint-memory-layer`, which comes from the folder name and `go.mod`, not from the GitHub repository (`session_projects` in `imprint/core_memories.py`).

### History

Historical records keep their text: ADRs, benchmark data, past CHANGELOG entries and stored memories.

## Rejected alternatives

- **Rename the internal names too.** Counted on `origin/dev` on 2026-12-14: 1,386 files and about 30,000 lines mention the name, 17,658 of those lines in benchmark data; 1,159 Python import lines of the package; 263 distinct `IMPRINT_*` environment variables; `.imprint/` paths in 75 files.
  The MCP server key is in every connected client's config, and changing it would rename every tool and break the `CLAUDE.md` files, hooks and permission allowlists that name `mcp__imprint__*`.
  The app and bundle ids hold the macOS microphone and system-audio permissions ([ADR 0179](0179-the-macos-desktop-app-is-com-alexandruleca-imprint-desktop.md)).
- **Separate products per component.** Alex rejected it: the components are feature umbrellas, not products.

## Consequences

- Text a person reads says Istaryo and the umbrella names, while paths, environment variables, tool names and ids keep `imprint`, so a reader meets both names.
- Nothing that installs, pairs or connects has to migrate: clients keep their MCP entry and tool names, so `CLAUDE.md` files, hooks and allowlists keep working; devices keep their data folders and settings; scripts that run `imprint` keep working through the alias.
- macOS keeps the desktop app's microphone and system-audio grants, since its ids stay.
  Electron names the app's data folder after its product name ([ADR 0179](0179-the-macos-desktop-app-is-com-alexandruleca-imprint-desktop.md)), so the new visible name must not move the settings folder.
- Older releases' `imprint update` finds archives under the names it knows.
  It asks GitHub for the releases of `alexandruleca/imprint-memory-layer` (`internal/release/release.go`), which reaches the renamed repository only through GitHub's redirect from a renamed repository's old name; GitHub keeps that redirect while no new repository takes the old name.
- Memories, Board Tasks and guidelines scoped to the project keep matching, since the project name does not follow the repository's.
- Old ADRs, benchmark data, CHANGELOG entries and memories keep calling the product Imprint, and the Board and the Dispatcher the "Hive Mind" where they did.
- The Firefox add-on's id, `capture@imprintmcp.alexandruleca.com` ([ADR 0193](0193-firefox-capture-is-the-chrome-extension-signed-as-an-unlisted-add-on.md)), names the old site's host; it is an identifier, not an address, and this record does not change it.

## Invalidation conditions

- If a trademark or registration conflict keeps the product from using the name Istaryo, then a new record names it again and supersedes this one's product name.
- If installs, paired devices and client configs must be migrated for another reason (a new data layout, MCP server key or app id), then renaming the internal names in that same migration is weighed again, and a record that amends this one changes the list of names that stay.
- If an umbrella comes to be installed, released or sold on its own, then whether the umbrellas are products is decided again.

## Validation

This record's change renames nothing; the changes that carry out the rename validate it.
A recount on `origin/dev` at e7380a86 while writing this record found 1,393 files and 30,768 lines matching `git grep -i imprint`, 263 distinct names matching `IMPRINT_[A-Z0-9_]+`, and `.imprint/` in 70 files, the same order as the counts above.
