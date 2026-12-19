---
title: Skills and personas
description: How Istaryo keeps your skills and personas once, writes them into the folders your coding clients read, offers them to every MCP client, takes back edits made there, and syncs them to your paired devices, and how the built-in skills that ship with each release work, forks included.
---

A **skill** is instructions a coding agent loads when its description matches the task: a folder with a `SKILL.md` (YAML front matter with `name` and `description`, then the instructions) and, optionally, scripts and reference files. A **persona** is a role Claude Code can hand work to as a subagent: one Markdown file with the same front matter followed by the role's prompt.

Istaryo keeps each one once, in a registry outside every workspace. It writes them into the folders your connected clients read, offers them to every client through its MCP server, takes back edits you make in those folders, and keeps them the same on every paired device. [ADR 0168](adr/0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md) records the registry. [ADR 0169](adr/0169-skills-and-personas-are-written-into-the-folders-clients-read.md) records how items reach the clients' folders, [ADR 0171](adr/0171-personas-are-written-for-codex-and-cursor.md) the persona folders of Codex and Cursor, and [ADR 0170](adr/0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md) the MCP route. Istaryo also ships [built-in skills](#built-in-skills-and-forks) of its own with each release ([ADR 0213](adr/0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md), proposed).

## Where they go

Each client reads skills and personas from its own folders. Istaryo writes each item into the fewest of them that reach every connected client:

| Client | Reads skills from | Reads personas from |
| --- | --- | --- |
| Claude Code | `~/.claude/skills` | `~/.claude/agents/<name>.md` |
| Codex | `~/.agents/skills` | `~/.codex/agents/<name>.toml` (under `CODEX_HOME` when set) |
| Cursor | `~/.agents/skills`, `~/.cursor/skills`, `~/.claude/skills`, `~/.codex/skills` | `~/.cursor/agents/<name>.md`, `~/.claude/agents/<name>.md` |
| GitHub Copilot | `~/.agents/skills`, `~/.copilot/skills` | — |
| OpenCode | `~/.agents/skills`, `~/.config/opencode/skills`, `~/.claude/skills` | — |
| Grok | `~/.agents/skills`, `~/.grok/skills` | — |

With Claude Code and Codex connected, skills go to `~/.claude/skills` and `~/.agents/skills`, and personas to `~/.claude/agents` and `~/.codex/agents`; Copilot, OpenCode and Grok already read one of those skill folders, and Cursor reads Claude Code's agents. Grok also reads Claude Code's and Cursor's skill folders unless you turned that off in its settings, and lists a name it finds twice once. Cline, Claude Desktop, ChatGPT Desktop and OpenClaw read no such folders: they reach your items [through Istaryo's MCP server](#through-imprints-mcp-server). The Skills page shows the folders in use and which clients read each.

Cursor's coverage list still feeds the fewest-folders plan, and wherever Cursor is connected every skill also goes into its own `~/.cursor/skills` as a required target, because only that folder reaches every Cursor surface ([ADR 0300](adr/0300-cursors-skills-go-into-its-own-folder.md)). Cursor lists a name it finds in several folders once, preferring its own copy. Skills you already keep there stay as they are and show up for adoption.

### In WSL

On a Windows installation, every WSL profile you registered a client in (`istaryo wsl setup`, or the installer's WSL choices) gets the same folders in that profile's home: `~/.cursor/skills` for Cursor there, `~/.claude/skills` and `~/.claude/agents` for Claude Code, `~/.agents/skills` and `~/.codex/agents` for Codex, `~/.agents/skills` for Copilot. Istaryo addresses them as `\\wsl.localhost\<distribution>` paths and, when the registration names a Linux user, reads and writes as that user inside the distribution (so a private home works and the files are theirs); otherwise ordinary path I/O is enough because UNC is the default user ([ADR 0301](adr/0301-skills-and-personas-reach-the-homes-of-registered-wsl-profiles.md)). The Skills page lists them as, for example, "Cursor in WSL Ubuntu".

Opening a stopped distribution's files starts it, so Istaryo writes into a distribution only while it runs. Until then its folders show as waiting on the Skills page and in `istaryo skills apply`, and the dashboard's next pass after the distribution starts (at most 5 minutes) brings them up to date. `istaryo wsl setup` and `istaryo wsl remove` write or clean that profile's folders at once.

### Personas in Codex

[`registry_formats.py`](../imprint/registry_formats.py) renders the TOML Codex loads.

Codex reads a custom agent as a TOML file, so a persona sits in `~/.codex/agents` as `<name>.toml` with its `name`, `description` and, as `developer_instructions`, the text after its front matter. Settings for Codex alone go in the persona's front matter under `codex:` and are written as top-level keys; Claude Code and Cursor ignore them:

```markdown
---
name: reviewer
description: Reviews diffs for bugs before they merge
tools: Read, Grep
codex:
  model_reasoning_effort: high
---

You review code...
```

Only text, numbers and true/false values carry over. An edit made in the TOML file comes back into the persona like any other edit: its name, description, instructions and settings. The rest of the persona's front matter stays as it was. A file that sets a table, such as `[mcp_servers]`, is left as it is and reported. Codex spawns a custom agent when you ask for it; Cursor and Claude Code also delegate to a persona on their own when its description fits.

## What Istaryo touches

[`registry.py`](../imprint/registry.py) stores the files verbatim in `data/registry.sqlite3`, and [`registry_files.py`](../imprint/registry_files.py) reconciles the client copies.

Each folder Istaryo writes into holds `.imprint-managed.json`, listing what Istaryo wrote there. From it:

- **What you made yourself stays yours.** A skill folder or persona file Istaryo did not write is never overwritten or removed. When one has the name of an item in the registry, the Skills page reports it; adopt it or rename one of the two.
- **Edits in a client come back.** Change a skill in `~/.claude/skills` by hand or with a client's own skill tools, and Istaryo takes the change into the registry on its next pass and writes it to the other folders and devices. When the registry also changed in the meantime, for example from another device, the newer change wins and the other is kept in this device's history. An edit that is not valid yet (broken front matter, a credential) is left as it is and reported until it is. A built-in skill changed there becomes its [fork](#built-in-skills-and-forks).
- **Removing happens in Istaryo.** Removing or disabling an item takes it out of every folder, on every paired device, as long as the folder still holds what Istaryo wrote. A skill you delete in a client's folder is written again.

Passes run after every change in Istaryo, after a sync brings items, when the dashboard starts and every 5 minutes while it runs, after `istaryo connect` and `istaryo disconnect`, and on `istaryo skills apply`.

## Through Istaryo's MCP server

[`skills_tool.py`](../imprint/skills_tool.py) implements the MCP registry tools.

Every client connected to Istaryo, the desktop apps and WSL sessions included, can find and use your items without any folder:

- **Listed at the start of each session.** The MCP server's instructions name each active skill and persona with its description, after your guidelines, within about 1,500 tokens. A client that already loads them from its own folders on this computer (Claude Code, Codex, Cursor, OpenCode or Grok, as the last write reported) is not given that list again. WSL sessions still get the list, though their folders now hold the items too.
- **`skills`** (read-only) lists them with `action="list"` and reads one with `action="get", name=...`: its `SKILL.md` or `PERSONA.md`, or another file of a skill with `path`, paged with `start`.
- **`skill_edit`** creates one (`action="create"`, from a name, description and instructions, or from its files) or changes one (`action="edit"`: a new description or instructions, files added, replaced or removed with `null`, or `state` `disabled` or `active`). Each change is written into the clients' folders at once and reaches your paired devices with the next sync; the replaced version stays in this device's history. Removing an item is yours to do, here or on the Skills page.
- Built-in skills are listed, marked `built-in`, and read like your own. `skill_edit` only enables or disables one: asked to change it, it refuses and points to forking. A skill it creates with a built-in's name is that built-in's fork.
- `imprint-dispatch`, the instructions of every Dispatched session, is yours alone to change: `skill_edit` refuses to fork it or to change its fork's files, and still enables or disables it. Fork it with `istaryo skills fork imprint-dispatch` or on the Skills page ([ADR 0342](adr/0342-only-the-person-changes-the-dispatchers-instructions-and-dispatched-sessions-change-no-skill.md)).
- A Dispatched session changes none of your skills or personas: `skill_edit` and the changing `istaryo skills` commands refuse inside one, and reading stays open ([ADR 0342](adr/0342-only-the-person-changes-the-dispatchers-instructions-and-dispatched-sessions-change-no-skill.md)).

## Built-in skills and forks

`istaryo connect` installs the built-in `istaryo-rc` skill in the skill folders above.
Ask the agent to “turn on remote control”, turn it off or check its status, or use `/istaryo-rc on`, `/istaryo-rc off` or `/istaryo-rc status` where the client accepts slash commands.
The skill calls [`remote_control`](mcp.md#remote-control) for that session only.

Turning off [Board work on this device](tasks.md#board-work-on-this-device) withdraws managed copies of `imprint-tasks` and `imprint-dispatch` from client folders, including running WSL profiles.
Stopped distributions wait for the next pass while running.
The registry stays intact and paired devices receive no disable marker.

Istaryo ships **built-in skills** with each release, in `imprint/builtin_skills/<name>/` next to its code. `imprint` covers how to use Istaryo itself (search first, read and verify the evidence, store decisions with their reasons, workspaces, what not to store), `imprint-tasks` covers Istaryo's task board, `imprint-artifacts` covers writing Artifacts, which agents use first for work made to be looked at ([ADR 0411](adr/0411-imprint-artifacts-are-agents-first-pick-for-work-meant-to-be-looked-at.md)), and `istaryo-rc` turns a session's remote control on or off ([above](#built-in-skills-and-forks)). Every device lists its own release's built-ins with the origin `builtin`, and Istaryo writes them into the clients' folders and lists them in the MCP handshake like your own skills. The folder's `.imprint-managed.json` marks each one `"builtin": true`. Built-ins are read-only and never synced: each device has its release's version, which describes that release's tools.

- **Fork to change one.** `istaryo skills fork NAME`, or **Fork** on the Skills page, makes a **fork**: your own skill with the built-in's name and files. While the fork is not removed it holds the name, so your clients get the fork instead of the built-in, on every paired device, and it syncs like your other skills. Disabling the fork takes the skill out of your clients; it does not bring the built-in back to them. The Dispatcher, though, gives its sessions the built-in `imprint-dispatch` while that skill's fork is disabled. A skill of yours that already has a built-in's name counts as its fork, and so does an edit you make to a built-in in a client's folder.
- **Release changes.** A fork remembers the hash of the built-in it was made from. When a release changes that built-in, `istaryo skills` marks the fork, and the Skills page says so and shows the difference as a unified diff of each file, from your fork to the release's built-in. Nothing is merged: your fork stays as you wrote it.
- **Reset to built-in.** `istaryo skills reset NAME`, or **Reset to built-in** on the Skills page, removes the fork here and on every paired device, so the built-in returns.
- **Disable without forking.** `istaryo skills disable NAME`, or **Disable** on the Skills page, takes a built-in out of your clients. The choice is a registry record of its own, under the built-in's id, which is the same on every device, so it syncs and the newest choice wins. A built-in cannot be removed.

## The short rules block

Clients that load skills get a short Istaryo block in their global instructions file instead of the whole guidance, which now lives in the `imprint` skill ([ADR 0214](adr/0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)). Setup writes it for Claude Code (`~/.claude/CLAUDE.md`), Codex (`~/.codex/AGENTS.md`), Cursor (`~/.cursor/rules/imprint/imprint.mdc`), Copilot (`copilot-instructions.md`), OpenCode (`imprint.md`) and Grok (`~/.grok/rules/imprint.md`, only while Claude Code's file does not bring it the block), natively and in WSL profiles:

```markdown
# Istaryo Imprint
Istaryo is connected: it holds this project's past work, decisions and its Board of Tasks.
Search it first with Istaryo's search tool, before reading files or guessing.
Load the `imprint` skill for how to use it, and `imprint-tasks` to track work.
Anything made to be looked at rather than kept in the codebase (a page, report, document, diagram, mockup or deck) is published as an Istaryo Artifact, and you give its link. Use another artifact service or a plain file only when the person asks for it. Load `imprint-artifacts` to write one.
```

Cline and the desktop apps load no skills, so they keep the full block. A client named in `instructions.full_rules` (comma-separated: `claude-code`, `codex`, `cursor`, `copilot`, `opencode`, `grok`) gets the full block too, from the next time setup or `istaryo connect` runs for it. The time each client first got the short block is kept in `data/instructions.json`.

**Kept only while agents still search first.** For each client, Istaryo compares the share of its agent sessions whose first Istaryo call is `search` over the 14 days before and the 14 days after it first got the short block, from the calls the Agents page records on this device; a session that never called Istaryo does not count. Upkeep decides once per client, 14 days after the switch:

- With at least 10 sessions on each side and a drop of more than 10 points, the client joins `instructions.full_rules`, a queued `connect` rewrites its rules with the full block, and the dashboard says so once.
- With a smaller drop, or a rise, the short block stays.
- With too few sessions after the switch, the window after grows until it has 10, for up to 6 weeks; with too few before the switch, or still too few after 6 weeks, the short block stays.

The window before is counted on upkeep's first pass after the switch and kept in `data/instructions.json`, because the Agents page forgets sessions after 30 days. The Agents page (**Searching first**, on the Sessions tab) and `istaryo doctor` (`search-first:<client>`) show each client's before, after and decision.

## Rules for an item

- `name`: lower-case letters, digits and hyphens, at most 64 characters. It names the skill's folder or the persona's file.
- `description`: 1 to 1,024 characters. Agents read it to decide when to use the item, so say what it does and when.
- Text files only, at most 256 KiB each and 1 MiB and 64 files in all. Files under `__pycache__`, `.git` or `node_modules` and system files such as `.DS_Store` are not part of a skill.
- No credentials. A file holding one is refused, naming the file and the kind of secret, instead of being stored redacted: a redacted script would no longer run.

## Sync

Items travel to paired devices as their own dataset, like core memories; a device whose Istaryo predates skills neither sends nor receives them. The newest change of each item wins; the version it replaced stays in that device's history (the last 10 versions, never synced), where the Skills page can restore it. If two devices made an item with the same name before they synced, every device gives the clients the older one and marks the other.

Built-in skills never travel. Forks do, as ordinary items with the hash of the built-in they were made from, and so does the choice to disable a built-in, as a record without files. A device whose Istaryo predates built-ins skips that record, and keeps a fork as an ordinary skill.

## Commands

```bash
istaryo skills                  # list skills and personas
istaryo skills show NAME        # print an item's files
istaryo skills add PATH         # keep a skill folder (with SKILL.md) or, with --persona, a persona file
istaryo skills found            # skills and personas in the clients' folders that Istaryo does not keep
istaryo skills adopt PATH|NAME  # keep one of those (--all for every valid one)
istaryo skills disable NAME     # take it out of the clients, keep it (a built-in too)
istaryo skills enable NAME
istaryo skills remove NAME      # remove it here and on every paired device (not a built-in)
istaryo skills fork NAME        # your own copy of a built-in skill, which replaces it everywhere
istaryo skills reset NAME       # remove a built-in's fork, so the built-in returns
istaryo skills apply            # write into the clients' folders now and take back edits
```

`--kind skill|persona` picks between a skill and a persona of the same name. The dashboard's **Skills** page does the same: write a new skill or persona, edit its files, see earlier versions, and adopt what your clients already have. It lists the built-in skills under **Built in**, read-only, with **Fork**, **Disable** and, for a fork, **Reset to built-in**.
