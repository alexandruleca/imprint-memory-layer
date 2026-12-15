---
title: ADR 0440 — Cursor CLI is told from other programs that take its name
description: A cursor-agent or agent on PATH counts as Cursor CLI only when its file lies in Cursor's install folder or its --version reads like Cursor's; another program is passed over for the newest version Cursor's installer keeps, here, in a WSL distribution and in the WSL profile probe, and a missing Cursor CLI's reason names the program that holds its name.
---

- Status: Accepted
- Date: 2026-12-15
- Amends:
  - [ADR 0235](0235-cursor-cli-inside-wsl-gets-imprints-mcp-entry-and-rule.md) — its "Detection": the probe checks that a name on the login shell's PATH is Cursor CLI, and else takes the newest version Cursor's installer keeps
  - [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) — its "Command": how Cursor CLI is found, here and in a WSL distribution
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (a client's binary is found before its safety flags are checked), [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (hosted Cursor sessions find the binary as the Dispatcher does)

## Context

ADRs 0235 and 0247 find Cursor CLI by name: `cursor-agent`, else `agent`, on PATH, or the login shell's PATH in a WSL distribution.
ADR 0235 listed the case this record answers: "If a program named `agent` that is not Cursor CLI turns up on WSL login PATHs, detection must check the binary itself".

On 2026-12-05, Cursor CLI's background update in Ubuntu-26.04 on the owner's device switched that device to the Grok CLI: it installed Grok's program and pointed its own links `~/.local/bin/cursor-agent` and `~/.local/bin/agent` at it, `~/.grok/bin/agent-host`.
It recorded the switch in `~/.cursor/grok-switch.json` (`"provider": "cursor-cli"`, `"state": "active"`, `"agentHostInstalledByCursor": true`). The owner had not asked for it.
Grok's `--version` prints `grok 2.0.15 (f5c6f2a85b5a, public 1.0.106) [unified]`.
Cursor CLI stayed installed. Its installer keeps each version in a folder of its own, `~/.local/share/cursor-agent/versions/<version>/`, with the binary `cursor-agent` in it; on 2026-12-15 there were four, the newest `2026.12.14-b001b4d`, whose `--version` prints its folder's name.
Cursor kept updating that folder after the switch. `cursor-agent update --channel cursor` is its command to switch back.

While the switch is active, Cursor's own binary hands over to Grok when its input, output and errors are all a terminal. Without a terminal, as in Dispatched and hosted sessions, it stays Cursor CLI.
It sets `CURSOR_AGENT_GROK_HANDOFF=1` for the program it hands over to, and does not hand over when that is set already.

The lookup took Grok's binary.
The Dispatcher then found none of Cursor's required flags in Grok's `--help`, and the dashboard said "this version lacks --print, --output-format, stream-json, --sandbox, --trust, --add-dir, which Dispatched sessions need: update it".
Until the hourly check ran again, two Dispatched Cursor runs had started Grok and failed within 6 seconds ("grok: -p -: prompt is empty").

## Decision

**What counts as Cursor CLI.** A program that holds `cursor-agent` or `agent` on PATH is Cursor CLI when either holds:
- its file, with links followed, lies in a `cursor-agent/versions/` folder, where Cursor's installer keeps it;
- the first line its `--version` prints is a date and a hash, as Cursor's is (`2026.12.14-b001b4d`).

The path is checked first, so Cursor's own link is never run to find out what it is.
Any other program is passed over, and one program under both names is asked once.

**Where else it is looked for.** When neither name is Cursor CLI, the newest version its installer keeps is used: `~/.local/share/cursor-agent/versions/*/cursor-agent`, the last folder by name in byte order that holds an executable.
Cursor names the folders by date with zero-padded months and days, so that order is their date order.
A Cursor CLI found on PATH is used as it is found there, even when a newer version is installed.

**Where it applies.** Every place that finds Cursor CLI follows this rule:
- on this system, `lookup` in [`runners.py`](../../imprint/dispatch/runners.py);
- in a WSL distribution, one script in its login shell, `lookup_script` in the same file;
- the WSL profile probe in [`cmd/wsl.go`](../../cmd/wsl.go), which records `cursor_cli`, with a copy of that script.

Hosted Cursor sessions find it through the Dispatcher, so they follow it too.
A `dispatch.cursor.command` that names a program is used as it is, without a check, as before.

**What the dashboard says.** When no Cursor CLI is found and another program holds its name, the reason names that program by its `--version` line, or its file when it prints none: "cursor-agent on PATH is grok 2.0.15 (…), not Cursor CLI: install Cursor CLI or set dispatch.cursor.command".
When `dispatch.cursor.command` names another program, the reason says so and asks for Cursor CLI's binary or an empty setting.
"Update it" is said only of a Cursor CLI without the flags.
A signed-out Cursor CLI's reason gives the sign-in command with the binary's path, since `cursor-agent login` may start the other program. For a binary in its installer's folder, `CURSOR_AGENT_GROK_HANDOFF=1` comes first, so that it does not hand the terminal to Grok.

## Rejected alternatives

- **Take the newest installed version whatever PATH holds.** It would stop using a Cursor CLI the person put on PATH on purpose, such as one installed elsewhere or an older version.
- **Tell Cursor CLI by its `--help` alone.** It cannot tell an old Cursor CLI from another program, which is how Grok came to be told to update.
- **Ask every name its `--version`.** It starts a process at each check where the link's path already answers, as Cursor's own links do.
- **Tell the person to switch back with `cursor-agent update --channel cursor`.** It changes which program their own terminal starts, to sign in to a client that Istaryo can reach without it.
- **Treat Grok as Cursor CLI's successor and start it instead.** Its `--help` has none of the sandbox flags a Dispatched session must run with (ADR 0222), so it would be a client of its own, with its own safety review.
- **Take the newest version by when its folder last changed.** A folder's time changes whenever an entry is added to it or removed, and Cursor adds a `.running` folder of its own to a version folder. The name carries the version's own date.

## Consequences

- After the switch to Grok, the Dispatcher, hosted Cursor sessions and WSL registrations use Cursor CLI again. In a terminal, `cursor-agent` still starts Grok: Istaryo never changes links it does not own.
- Cursor CLI is also found when its links are on no PATH at all, such as in a dashboard server started without `~/.local/bin` on PATH.
- Another program that holds a name costs one `--version` run at each lookup, stopped after 10 seconds: at the hourly check and at the start of each Dispatched or hosted Cursor session. With Cursor's own links, nothing extra runs.
- Where the names hold no Cursor CLI, a WSL distribution is asked once instead of twice: the whole lookup is one script in one login shell.
- The script exists twice, in Python and in Go. A test fails when the two differ.
- A profile registered while another program held the names, in a distribution without Cursor CLI, keeps the Cursor files that registration wrote until `istaryo wsl remove` or `istaryo disconnect cursor` takes them out.

## Invalidation conditions

- If Cursor's installer keeps its versions elsewhere, or names their folders so that byte order is no longer date order, change `versions` and the ordering together in `runners.py` and `cmd/wsl.go`.
- If Cursor CLI's `--version` stops reading like a date and a hash, a Cursor CLI outside its installer's folder is taken for another program: change `version_line`.
- If Cursor's installer gains a stable link of its own inside its folder, use that instead of choosing the newest version.
- If Cursor stops updating or ships no more Cursor CLI, there is nothing left to find: the choice is then a Grok client of its own, or none.
- If Cursor CLI also hands over without a terminal, or stops honouring `CURSOR_AGENT_GROK_HANDOFF`, Dispatched and hosted sessions or the sign-in command start Grok: check this first when a Cursor run's log begins with "Starting the Grok CLI".
- If another client's names are taken over on PATH, give its runner the same two fields.

## Validation

- **Python**, on Linux (Ubuntu-26.04 in WSL, Python 3.12): `tests/test_dispatch_clients.py` runs fake Cursor and Grok programs, locally and through the real script in `sh -lc`.
  - It covers another program with both names passed over for the newest version, a folder that changed last not counting as newest, Cursor CLI on PATH used as it is, a set command used as it is, the reasons above, and the Go copy of the script matching the Python one.
  - Each of these tests failed on the code before this change.
- **Go**, with go1.27.5: `TestWSLProbeFindsCursorCLIPastAnotherProgramWithItsNames` runs the probe in a real shell against the same cases, and failed on the probe before this change. `go vet ./...` and `go test ./cmd/...` passed.
- **Owner's device**, with Grok's links in place, through `wsl.exe` where it applies: the local lookup, the script in Ubuntu-26.04's login shell and the Go probe each found `2026.12.14-b001b4d`, and the Dispatcher's check listed Cursor CLI as available.
- **Not run:** macOS, where Cursor's installer is assumed to keep the same folders, and native Windows, where Cursor CLI never runs.
