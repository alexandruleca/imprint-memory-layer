---
title: ADR 0396 — Imprint's git runs no hook its settings define, the person's included
description: Since git 2.54 settings can define hooks themselves, which run whatever core.hooksPath names, so Imprint's git switches every hook off by event and by name, the person's own included, and its receive-pack at a repository on this machine switches them off by event, refusing to push there with git 2.54.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) — hooks that settings define are switched off too, whoever's settings define them
  - [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — the receive-pack at a repository on this machine runs none of that repository's hooks, and git 2.54 pushes to none
- Related: [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md) (history as the remote has it), [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) (the settings read before a command), [ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md) (pushes with hooks off), [threat model](../threat-model.md), [worktrees](../dispatcher/worktrees.md)

## Context

[ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) keeps hooks out of Imprint's own git by pointing `core.hooksPath` where no hook can be, and [ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md) extends that to every push.
Git 2.54 added hooks that settings define themselves: `hook.<name>.command`, run on each event `hook.<name>.event` names, in any scope, local and worktree settings included.
`core.hooksPath` does not reach them.
On 2026-12-05 (T-ta3x0), with Git for Windows 2.56, such a hook in a repository's own settings ran during Imprint's git with either hooks path Imprint uses, so the guarantee of [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) did not hold on git 2.54 and later: macOS and Windows today, Linux as its git updates.
A session that can write a repository's git folder could have Imprint's git, which runs outside every client's sandbox, start a program.

Git offers two switches.
`hook.<name>.enabled=false` switches off one name; git 2.54.0's documentation lists it.
`hook.<event>.enabled=false` switches off every hook of one event, whoever's settings define it; it arrived in git 2.55.0.
On the command line or in git's environment settings, either outranks the repository's own settings.

## Decision

- **Every command switches off every hook event.**
  Imprint's git ([`git_isolation.prefix`](../../imprint/git_isolation.py)) carries `hook.<event>.enabled=false` for each of the 28 events git 2.56 knows (`HOOK_EVENTS`), so on git 2.55 and later no hook that settings define runs, whatever the command and whatever the settings gain while it runs.
  Older git ignores these keys.
- **A command that may run a hook switches off every hook name the settings define.**
  Before a command that is not a read, the Dispatcher's git helper and the ADR landing script already read the settings ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)); from that same read, every name with a `hook.<name>.*` setting in any scope gets `hook.<name>.enabled=false` ([`hooks_off`](../../imprint/git_isolation.py)).
  That is git 2.54's only switch, and it also reaches events newer than Imprint's list.
  Commands that write a ref run the reference-transaction hook, so `update-ref`, and `symbolic-ref` and `remote` in the forms that write, now read the settings first like every other such command.
  Both switches reach every git a command starts in the same repository, git-lfs's own included, since git hands its command-line and environment settings to them.
- **The person's own hooks do not run either.**
  Names the person's global and system settings define are switched off like the repository's, so a name both define needs no judgement.
- **A repository on this machine Imprint pushes to runs none of its hooks.**
  The receive-pack Imprint names for a local push ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)) carries the same switches by event.
  Imprint never reads that repository's settings, so git 2.54, which has no switch by event, cannot switch its hooks off: with git 2.54 Imprint refuses a push to a path on this machine, naming the version.

## Rejected alternatives

- **Keep the person's own hooks, as their merge drivers and filters are kept.**
  The Task suggested it.
  Imprint's git already runs no hook folder of the person's: its `core.hooksPath` outranks theirs ([ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md)), and its pushes run none ([ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md)).
  Keeping these would run the person's hook or not by how they declared it.
  Hooks commonly start project tooling that reads the checkout, which a session wrote, unlike a filter git-lfs provides, which Imprint's merges need to write file content.
  The receive side can switch hooks off only by event, which keeps nobody's.
- **Switch off by event alone.**
  git 2.54 has no switch by event, and its hooks would still run.
- **Switch off by name alone.**
  A name the settings read does not show could run, such as one an `includeIf "onbranch:…"` adds once a checkout moves HEAD, for a child git the command starts.
  The switch by event costs only command-line length.
- **Read the pushed-to repository's settings on git 2.54 and switch off its names.**
  It would mean resolving every form of local URL to a repository as receive-pack does, for a single git release, against settings that can change between the read and the push.
- **Keep relying on the hooks path.**
  The check of 2026-12-05 showed hooks that settings define run with an empty folder and with `/dev/null` as the hooks path.

## Consequences

- No hook runs in Imprint's merges, commits, checkouts, fetches and pushes on any git version, the person's included; the person's own git runs every hook as before.
- Every command line of Imprint's git carries 28 more settings.
  A ref write through the helper costs one settings read.
- With git 2.54, Imprint pushes to network remotes as before and refuses remotes that are paths on this machine.
- With git 2.54, a hook name that a child git started by a command gains through an `includeIf "onbranch:…"` is not among the names switched off; git 2.55 and later switch it off by event.
- Events git adds after 2.56 are switched off by name only, until `HOOK_EVENTS` lists them.

## Invalidation conditions

- If git adds hook events, then `HOOK_EVENTS` gains them; until then the switch by name still covers names the settings read shows.
- If git changes what `hook.<name>.enabled` or `hook.<event>.enabled` mean, or adds another way to define a hook than settings and hook folders, then the tests below fail or miss it, and this record is revisited.
- If git gains one switch for every hook, then Imprint uses it in place of both lists.
- If git 2.54 stops mattering (every supported platform ships git 2.55 or later), then the refusal of local pushes with git 2.54 can go.

## Validation

On 2026-12-05, natively on Windows with Git for Windows 2.56.0.windows.4 and the installed runtime's virtual environment:
- `tests/test_dispatch_git_config_hooks.py`, 9 tests, pass.
  Its `ConfigHookTests` show each hook running under plain git first, then none running through Imprint's checkout, reset, add, commit, commit-tree and update-ref, cherry-pick, merge (the helper's and the landing script's), fetch, push and worktree add: a hook of the repository's local settings, of a worktree's own settings, of the person's global settings and of a name both define, and a hook of a pushed-to bare repository on this machine.
  All four fail on dev 2e4851f8, where each hook ran.
  With the switches by event taken off Imprint's command lines, the three tests of the repository's, a worktree's and the person's hooks still pass: the switch by name alone, as git 2.54 has it, holds.

With the same git and git-lfs 3.8.1, git's trace of its settings showed every git that `git lfs` started seeing both switches, the one from the command line and the one from git's environment settings.

In WSL on Linux x64, with the repository's virtual environment and git 2.53, the switch tests (names from the settings read, events on every command line and on the receive-pack, ref writes reading the settings, the refusal with git 2.54) pass, and `ConfigHookTests` skip: git 2.53 runs no hook that settings define.

Not verified: git 2.54 and 2.55 themselves, macOS, and git 2.54 or later inside a WSL distribution.
