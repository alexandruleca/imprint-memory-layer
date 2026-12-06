---
title: ADR 0397 — Imprint's git runs no hook its settings define, the person's included
description: Since git 2.54 settings can define hooks themselves, which run whatever core.hooksPath names, so Imprint's git switches every hook off by event and by name, the person's own included, runs nothing that could start a hook under settings that name a hook after an event, and receives a push on this machine into the repository whose settings it read, its hooks switched off by name and by event.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) — hooks that settings define are switched off too, whoever's settings define them
  - [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — the receive-pack at a repository on this machine runs none of that repository's hooks and receives into the repository whose settings Imprint read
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

On 2026-12-06 an independent review of this record's first version, checked against git's source (v2.55.0, v2.56.0) and with Git for Windows 2.56, found two gaps.
Git 2.55 and later do not switch off an event's hooks by the event's name while the settings also define a hook of that name (one with a `command`, or `parallel` set to true), and git accepts such a name as long as the hook names no event.
A hook may also have an empty name (`[hook ""]`), which the reading of names missed; git 2.54 also reads a bare `[hook]` section as that name.
The repository on this machine Imprint pushes to was defended by the switches by event alone, since Imprint never read its settings, and with git 2.54 Imprint refused to push there at all, which on macOS (Apple Git 2.54) refused every push to a local repository.

## Decision

- **Every command switches off every hook event, and the hook with an empty name.**
  Imprint's git ([`git_isolation.prefix`](../../imprint/git_isolation.py)) carries `hook.<event>.enabled=false` for each of the 28 events git 2.56 knows (`HOOK_EVENTS`), so on git 2.55 and later no hook that settings define runs, whatever the command and whatever the settings gain while it runs, as long as no hook takes an event's name (below).
  It also carries `hook..enabled=false`, the switch of the empty name.
  Older git takes these keys without a word.
- **A command that may run a hook switches off every hook name the settings define.**
  Before a command that is not a read, the Dispatcher's git helper and the ADR landing script already read the settings ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)); from that same read, every name with a `hook.<name>.*` setting in any scope, the empty name included, gets `hook.<name>.enabled=false` ([`hooks_off`](../../imprint/git_isolation.py)).
  That is git 2.54's only switch, and it also reaches events newer than Imprint's list.
  Commands that write a ref run the reference-transaction hook, so `update-ref`, and `symbolic-ref` and `remote` in the forms that write, now read the settings first like every other such command.
  Both switches reach every git a command starts in the same repository, git-lfs's own included, since git hands its command-line and environment settings to them.
- **Nothing that could start a hook runs under settings that name a hook after an event.**
  When that read shows a name from `HOOK_EVENTS` with a `command` or `parallel` setting, in any scope, the helper and the landing script refuse the command before git runs it, naming the setting ([`HookNamedAfterEvent`](../../imprint/git_isolation.py)).
  The commands that take no settings read are the reads of `_SAFE` (`rev-parse`, `config`, `for-each-ref`, `merge-base`, `rev-list`, `show-ref`, `symbolic-ref` and `remote` in the forms that read, and the like) and a `cat-file` that asks only whether an object is there, its type or size.
  None of them writes a ref, the index or a commit, checks out, merges, receives or runs gc, which are the paths on which git starts a hook, so they need neither the read nor the refusal and keep running, which lets Imprint still read the repository and report the refusal.
- **The person's own hooks do not run either.**
  Names the person's global and system settings define are switched off like the repository's, so a name both define needs no judgement.
- **A repository on this machine Imprint pushes to runs none of its hooks, with git 2.54 and later.**
  Before the push ([`_push_route`](../../imprint/dispatch/git.py)), Imprint finds the repository each push URL names where receive-pack looks (`<path>/.git`, `<path>`, `<path>.git/.git`, `<path>.git`) and reads its settings with its own git, which starts no program.
  It reads them from inside that git folder, as receive-pack opens it, so an include conditional on the folder's path or relative to the current folder adds the same settings to both.
  It refuses the push when they name a hook after an event; otherwise the receive-pack it names ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)) carries, besides the switches by event and the empty name's, `-c hook.<name>.enabled=false` for every hook name those settings define, each quoted for the shell that runs it ([`local_receive_pack`](../../imprint/git_isolation.py)).
  The switches by name alone keep the hooks from running on git 2.54, so Imprint pushes to repositories on this machine with every git version again.
  The receive-pack receives into that repository's git folder, which Imprint names itself, rather than into a path git derives from the URL, so the settings read are those of the repository that receives.
  Imprint refuses the push for a URL that is not an absolute path, URLs of one remote naming more than one repository, a git folder that holds another repository at `.git` (which receive-pack would take first), a name `-c` cannot carry exactly (one holding `=`; with Git for Windows, one holding `/`, which its shell may rewrite; one that is not UTF-8 on Windows), and, with Git for Windows, any path not starting with a drive letter.
  A change to that repository's settings between the read and the push is the same window [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) accepts for the settings read before a command; on git 2.55 and later the switches by event still cover it.

## Rejected alternatives

- **Keep the person's own hooks, as their merge drivers and filters are kept.**
  The Task suggested it.
  Imprint's git already runs no hook folder of the person's: its `core.hooksPath` outranks theirs ([ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md)), and its pushes run none ([ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md)).
  Keeping these would run the person's hook or not by how they declared it.
  Hooks commonly start project tooling that reads the checkout, which a session wrote, unlike a filter git-lfs provides, which Imprint's merges need to write file content.
- **Switch off by event alone.**
  git 2.54 has no switch by event, and its hooks would still run.
- **Switch off by name alone.**
  A name the settings read does not show could run, such as one an `includeIf "onbranch:…"` adds once a checkout moves HEAD, for a child git the command starts.
  The switch by event costs only command-line length.
- **Switch off a hook named after an event by its name and go on.**
  That switch reaches that one hook; the event's other hooks would then depend on the read showing every name, which the previous alternative explains it does not.
  On git 2.55 and later a hook named after an event and given no event never runs, and one given an event stops git itself, so no working setup is refused there.
  git 2.54 runs such a hook, and Imprint refuses it there too: one rule for every version, and the error names the setting to rename.
- **Read the settings before the read-only commands too.**
  None of them starts a hook, so the read would protect nothing, and it would double the cost of the commonest commands, among them the reads that tell the person why Imprint refused.
- **Refuse local pushes with git 2.54** (this record's first version).
  With the pushed-to repository's settings read, the switches by name cover git 2.54; the refusal stopped every push to a local repository on macOS, Deploy's and the tests' included.
- **Let receive-pack find the repository from the path git derives from the URL.**
  git derives that path by rules of its own, which can name another folder than the URL as written; the settings Imprint read would then not be those of the repository that receives.
  Imprint names the git folder it read, and refuses the layouts where receive-pack would take another.
- **Keep relying on the hooks path.**
  The check of 2026-12-05 showed hooks that settings define run with an empty folder and with `/dev/null` as the hooks path.

## Consequences

- No hook runs in Imprint's merges, commits, checkouts, fetches and pushes on any git version, the person's included; the person's own git runs every hook as before.
- Every command line of Imprint's git carries 29 more settings.
  A ref write through the helper costs one settings read.
- Settings that name a hook after an event stop every command of Imprint's git that could start a hook in that repository, and every push to a repository on this machine whose settings do, until the setting is removed; the error names it.
- A push to a repository on this machine costs up to six more reads (finding the repository, checking its folder, reading its settings), and Imprint pushes to one only by an absolute path, a drive-letter one with Git for Windows; a remote with a relative path, a `~` path, a `file://` URL naming a host or several local repositories is refused, naming the reason.
- Settings that a child git gains through an `includeIf "onbranch:…"` once a command has moved HEAD are not in the read that precedes the command.
- Events git adds after 2.56 are switched off by name only, until `HOOK_EVENTS` lists them.

## Invalidation conditions

- If git adds hook events, then `HOOK_EVENTS` gains them; until then the switch by name still covers names the settings read shows.
- If git changes what `hook.<name>.enabled` or `hook.<event>.enabled` mean, or adds another way to define a hook than settings and hook folders, then the tests below fail or miss it, and this record is revisited.
- If git gains one switch for every hook, then Imprint uses it in place of both lists.
- If git stops letting a hook take an event's name, or makes `hook.<event>.enabled=false` switch off the event whatever names the settings define, then the refusal of such names can go.
- If git's receive-pack gains a way to be given its repository exactly, then Imprint uses it in place of its check for a repository inside the git folder.

## Validation

On 2026-12-05, natively on Windows with Git for Windows 2.56.0.windows.4 and the installed runtime's virtual environment:
- `tests/test_dispatch_git_config_hooks.py`, 9 tests, pass.
  Its `ConfigHookTests` show each hook running under plain git first, then none running through Imprint's checkout, reset, add, commit, commit-tree and update-ref, cherry-pick, merge (the helper's and the landing script's), fetch, push and worktree add: a hook of the repository's local settings, of a worktree's own settings, of the person's global settings and of a name both define, and a hook of a pushed-to bare repository on this machine.
  All four fail on dev 2e4851f8, where each hook ran.
  With the switches by event taken off Imprint's command lines, the three tests of the repository's, a worktree's and the person's hooks still pass: the switch by name alone, as git 2.54 has it, holds.

With the same git and git-lfs 3.8.1, git's trace of its settings showed every git that `git lfs` started seeing both switches, the one from the command line and the one from git's environment settings.

In WSL on Linux x64, with the repository's virtual environment and git 2.53, the switch tests (names from the settings read, events on every command line and on the receive-pack, ref writes reading the settings, the refusal with git 2.54) pass, and `ConfigHookTests` skip: git 2.53 runs no hook that settings define.

On 2026-12-06, after the review:
- Natively on Windows with Git for Windows 2.56.0.windows.4 and the installed runtime's virtual environment, `test_dispatch_git_config_hooks`, `test_dispatch_git_programs`, `test_dispatch_git_history` and `test_dispatch_merge_repo` pass, 73 tests, none skipped.
  The new `ConfigHookTests` show each hook running under plain git first.
  Under settings that name a hook after an event, Imprint's checkout, commit, merge (the helper's and the landing script's), update-ref, reset and push are refused before git runs, and nothing runs; a hook with an empty name runs in none of Imprint's commands, also with the switches by event taken off.
  A pushed-to repository on this machine that names a hook after an event receives nothing; one with a hook of an empty name and one of an ordinary name runs neither, also with the switches by event taken off its receive-pack.
- With each part of the change reverted in turn (the empty name's match, the refusal, the names on the receive-pack, the refusal at the pushed-to repository, naming its git folder to receive-pack, the empty name's switch, the check for a repository inside that folder, one repository per remote), at least one of these tests fails.
- With the switches by event taken off every command line and receive-pack, as on git 2.54, which has no such switch, and the empty name's switch kept, `test_dispatch_git_config_hooks` passed on that Windows host except the test that checks for the switches by event: 15 of 16, every hook kept from running by the switches by name alone.
- In WSL on Linux x64 with git 2.53, the switch tests pass and `ConfigHookTests` skip, and the Dispatcher, Board, landing, ADR and docs tests pass, 1375 tests, 9 skipped.

Not verified: git 2.54 and 2.55 themselves (2.54 only as simulated above), macOS, and git 2.54 or later inside a WSL distribution.
