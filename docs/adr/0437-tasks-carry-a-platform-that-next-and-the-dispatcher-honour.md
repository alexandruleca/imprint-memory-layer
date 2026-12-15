---
title: ADR 0437 — Tasks carry a platform that next and the Dispatcher honour
description: A Task has one checked platform field, an OS optionally with an architecture; next, a Feature's frontier and the Dispatcher offer it only to a session on that platform, a session in WSL counting as Linux, and each device publishes its own platform on the Board so a Task no device runs says so.
---

- Status: Accepted
- Date: 2026-12-15
- Related: [ADR 0436](0436-agents-know-the-device-and-platform-they-run-on.md) (what a session knows of its platform), [ADR 0208](0208-agents-track-work-as-tasks-on-a-board-in-each-workspace.md) (the Board's fields), [ADR 0211](0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md) (what `next` offers), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher), [ADR 0272](0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md) (another per-device Board setting), [Tasks](../tasks.md#platform)

## Context

Feature T-2n2qg makes agents and Tasks platform-aware.
Its first part (ADR 0436) tells each session the OS and architecture it runs on, a session in WSL counting as Linux.
Work that can only be done or verified on one platform still had no place on the Board:
- T-6y1f8 needs the Apple Silicon Mac, and said so in prose that `next` and the Dispatcher did not read.
- `next` offered such a Task to the first agent in the project, on Windows or Linux, and the Dispatcher started a session for it on any device with the project's folder.
- A session in WSL runs its builds and tests in Linux while its Istaryo server may run on the Windows host, so the server's own OS is the wrong one to match.

The person settled the design on 2026-12-15 (T-2n2qg, P4 to P6): one value per Task, an OS optionally with an architecture, a field of its own, and WSL as Linux.

## Decision

A Task has a checked field `platform` ([`validation.py`](../../imprint/tasks/validation.py), [`platforms.py`](../../imprint/tasks/platforms.py)):
- **Values.** An OS, `windows`, `linux` or `macos`, optionally with an architecture, `x64` or `arm64`: `windows-arm64`, `macos-arm64` and so on.
  - Case does not matter.
  - `apple-silicon` is stored as `macos-arm64`; `x86_64` and `amd64` as `x64`, and `aarch64` as `arm64`.
  - None or empty means any platform.
  - Anything else is refused with a ValueError that lists the accepted values.
- **Events.** `create` records it in the created event only when set, and `edit` records it like any other field; the projection keeps the last one, None by default.
- **Surfaces.** `task_edit` (`create`, `edit`), `istaryo tasks create|edit --platform` (an empty value clears it) and the dashboard's `/api/tasks` (a JSON null clears it) set it.
  `get`, `list` and the Board show it only when set, such as `Platform: macos-arm64 (Apple Silicon)`, and the Board's JSON carries it on every Task.

**Matching.** A Task with an OS alone matches every architecture of that OS; with an architecture, only that architecture.
A session is matched as `platform_profile.task_platform()` names it (ADR 0436): one inside WSL is `linux` on the device's architecture, and only a native Windows session is `windows`.
A value this release cannot read, such as one a newer release wrote, matches no session.
- **`next`.** `tasks(action="next")` and a Feature's frontier (`next` with `feature`) offer a Task with a platform only to a session on it; its empty answer says that Tasks for other platforms are left out.
- **The Dispatcher.** Work, Review, the Shepherd's hand-backs and Refine skip a Task whose platform does not match where its session would run ([`loop.py`](../../imprint/dispatch/loop.py)).
  - That place is Linux on the device's architecture when the project's resolved folder is in a WSL distribution (`folders.resolve(...)['distro']`), else the device's own OS and architecture.
  - A project with no folder on the device yet is matched where setup would clone it (`setup.place`, ADR 0253): in WSL when all of a Windows runtime's projects live in one distribution, so a Linux Task's project is cloned there and a Windows Task's is not.
  - Each project's folder is resolved once per list; with the clients given, a Task without a platform looks up no folder.
  - Land and Mend are not filtered: they act on work already done.

**Devices.** Each device publishes its platform on the Board as the synced setting `platform:<device id>`, a JSON object such as `{"os": "macos", "arch": "arm64", "name": "Dalaran"}`.
- A Windows device with a registered WSL distribution adds `"wsl": true` and counts as both Windows and Linux; listing distributions starts none.
- The dashboard server publishes it as it starts, on every Board this device already holds, and writes only where the value changed, as `dispatching:<device>` and `project:<name>` are written; reading the Board never writes it.
- A paired device's value is kept only when the key names a device id and the value has a known OS and architecture, a name of 1 to 64 characters without line breaks, a boolean `wsl` that only Windows may set, and at most 512 characters; other keys are let through for a later release.
- A Task whose platform no published device, nor this device or session, runs says so in its `get` view and in the replies to `create` and `edit`: `No paired device runs macos-arm64 yet.`

## Rejected alternatives

- **A tag such as `os:mac`.**
  - Tags are free-form and unchecked, so `mac`, `macos` and `apple` would all appear and nothing could match them.
  - `next` and the Dispatcher would have to parse a convention that agents and people follow loosely.
- **Assigning the Task to a device (`@dalaran`).**
  - An assignee names one device, not a class of devices: a second Mac, or a new one, would not take the work.
  - Assignees already mean who the work is for (ADR 0208); mixing in where it runs would overload them.
- **GPU or accelerator requirements.**
  - No Task has needed one yet. They come later, with the field that needs them (T-2n2qg, P4).
  - The device setting lets keys this release does not read through, so a later release can add one without older devices refusing the whole setting.
- **Publishing the device's platform from every MCP server start.**
  - The MCP server writes no Board settings today, only leases; the dashboard server writes `dispatching:<device>` and records project sources.
  - A Windows server would ask WSL for its distributions once per client session.

## Consequences

- An agent sets the platform when work can only be done or verified on one, and `next` and the Dispatcher stop handing it to sessions that cannot do it.
- Older releases ignore the field: `state.py` reads a created event's known keys alone and applies only the fields in `_EDITABLE`, so an earlier release folds `platform` away, and its `next` and Dispatcher still offer such a Task anywhere until it updates.
- The events keep the field, so the first open of a store by this release projects again, once, every Task whose events carry a platform, and records that in the store's `user_version` (`_FOLD_READS` in `tasks/store.py`, as the Artifacts store does for event kinds); a Task an earlier release folded is then matched by its platform at once.
  `tests/test_task_platform.py` shows the same fold dropping a key this release does not know.
- An earlier release refuses the `platform:<device>` setting as one it does not know; the note on a Task is then missing that device until it updates.
- A Board created after the dashboard started gets this device's setting at the dashboard's next start; this device and the reading session always count for the note.
- A Feature can carry a platform, but its Tasks do not inherit it: only a Task's own field is matched.
- The person's own reads and `istaryo tasks next` are not filtered by platform, and the dashboard's Board does not show the field yet.

## Invalidation conditions

- If Tasks need more than one acceptable platform (for example Linux or macOS), then the single value becomes a list and this record is amended.
- If a Task needs a GPU, memory or accelerator class, then a new field or value is added and this record is amended with how it matches.
- If a session can run on another device than its Istaryo server (a remote runtime), then matching must use the session's device, as ADR 0436's own condition says.
- If devices whose agents take work run no dashboard server, so the note names platforms no device published though one runs them, then publishing moves to the MCP server's start.

## Validation

Run in WSL2 (Ubuntu 26.04.1 LTS, x64) on Northrend on 2026-12-15:
- `tests/test_task_platform.py`:
  - accepted, aliased, cleared and refused values, and matching by OS and architecture;
  - create, edit and clear through the tasks module, `task_edit`, `istaryo tasks` and `/api/tasks`, and the Board's JSON;
  - the `get`, list and Board text;
  - a projection stored by an earlier release, projected again once on upgrade, and the fold dropping unknown keys;
  - `next` with sessions mocked as Windows x64, WSL, Linux, an Intel Mac and Apple Silicon, and a Feature's frontier;
  - the `platform:<device>` setting: publishing once until it changes, only on Boards that exist, WSL on Windows, and refusing malformed values from a paired device;
  - the no-match note, with this device, a WSL session and a Windows device with WSL counting.
- `tests/test_dispatch_platform.py` checks Work, Review, hand-backs and Refine skipping a Task for another platform, a WSL project folder counting as Linux, a project with no folder matched where setup would clone it, one folder lookup per project, and a device whose platform cannot be read.

Not run: a Mac, Windows on ARM or a native Windows dashboard publishing its own setting; the tests mock those platforms.
The dashboard's start was not run against a real data directory.
