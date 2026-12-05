---
title: ADR 0388 — Imprint's git uses only its own transports, the person's signing programs and git's own pack programs
description: Imprint's own git reaches remotes only over https, http, ssh and local paths, signs with the person's own signing programs rather than ones the repository's settings name, runs git's own upload-pack and receive-pack at the other end of a fetch or push over a local path, and fetches and pushes in no submodule.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) — further programs a repository's own settings name, which Imprint's git does not run
- Related: [ADR 0253](0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md) (the transports a clone may use), [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md), [worktrees](../dispatcher/worktrees.md), [threat model](../threat-model.md)

## Context

Imprint's own git runs outside every client's sandbox ([ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md)): it fetches bases, pushes Task branches, merges reviewed work and lands it.
[ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) keeps the merge drivers, filters and diff programs a repository's own settings define from running in those commands.
A repository's settings can name other programs that git runs:
- a transport that runs a local command to reach a remote, which a remote URL or a `url.<base>.insteadOf` rewrite can pick once the repository's settings allow it;
- the program that signs a commit, for a merge commit when the settings ask for signed commits (`gpg.program` and its format-specific variants, `gpg.ssh.defaultKeyCommand`);
- the program at the other end of a fetch or push (`remote.<name>.uploadpack`, `.receivepack`), which runs on this machine when the remote is a local path;
- a fetch or push in a submodule, which reads that submodule's own settings.

## Decision

- **Transports.** Every command of Imprint's own git runs with `GIT_ALLOW_PROTOCOL=https:http:ssh:file` ([`git_isolation.py`](../../imprint/git_isolation.py), `own_env`), which outranks every `protocol.*` setting.
  - This is the set a clone already uses ([ADR 0253](0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md)), plus local paths, which a project's remote can be.
  - Transports that run a command (`ext::`, `fd::`) and `git://`, whose proxy command a repository's settings can name, are refused.
  - Sessions' own git keeps its environment: the setting is Imprint's alone.
- **Signing programs.** A signing program the repository's own (local or worktree) settings name is replaced for the command by the person's own setting for it (global or system), else by git's default: `gpg`, `gpgsm`, `ssh-keygen`, and no default key command. The aliases `gpg.program` and `gpg.openpgp.program` share one value. Whether to sign still follows the settings, so a person who signs their commits gets signed merges, from their own program.
- **Pack programs.** When the repository's own settings name the program at the other end of a fetch, `ls-remote` or push, the command gets `--upload-pack` or `--receive-pack`, with the person's own setting for that remote or git's own program (`pack_programs`).
  - git keeps the first of these settings it reads, so a later setting cannot replace the repository's, and only the command line's option outranks it.
- **Submodules.** A fetch runs with `--no-recurse-submodules` and a push with `--recurse-submodules=no` (`out_of_submodules`), besides every command's `submodule.recurse=false` ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)).
- **When.** Fetch, push and `ls-remote` now read the repository's settings first, as commands that check out, merge or diff already do, and in the same call.

## Rejected alternatives

- **Replace `remote.<name>.uploadpack` and `.receivepack` through git's environment settings, as for drivers.**
  git keeps the first value it reads and reports "more than one uploadpack given, using the first", so the repository's own value stayed.
- **Allow only `https:http:ssh`, as a clone does.**
  A project's remote can be a local path, and Imprint's fetch and push from it would stop.
- **Turn signing off for Imprint's merges.**
  A person who signs every commit would get unsigned merges from Imprint; replacing only the program keeps their choice.

## Consequences

- A repository's settings can no longer make Imprint's git reach a remote through a command, sign with a program they name, or run a pack program they name at the other end of a local fetch or push.
- A project whose remote uses `git://` is not fetched or pushed by Imprint's git; https or ssh remotes are unaffected.
- A repository that names its own signing or pack program gets the person's own, or git's, in Imprint's commands.
- Fetch, push and `ls-remote` cost one more git call, to read the settings.
- **Migration:** none.
- **Rollback:** an earlier release runs these programs again.

## Invalidation conditions

- If Imprint's merges and pushes move to a repository of Imprint's own whose settings no session can write, these replacements become unnecessary there.
- If a release of git reads the last `uploadpack` setting rather than the first, the environment settings can replace it as they do drivers.

## Validation

On 2026-12-05, in WSL on Linux x64, with git 2.53 and the repository's virtual environment:

- `tests/test_dispatch_git_programs.py`:
  - a transport that runs a command, named by a remote URL or a URL rewrite, runs nothing in Imprint's fetch, `ls-remote` or push, while git's own fetch runs it;
  - fetching from and pushing to an ordinary remote still work;
  - a signing program the repository names, under each of its names, runs in neither a merge nor a cherry-pick; the person's own signing program still signs a merge;
  - the program the repository names at the other end of a local fetch, `ls-remote` or push does not run, and the commands succeed;
  - a fetch or push goes on in no submodule whose own settings name a program;
  - the settings, options and environment each command gets.
- Each behaviour test fails with its fix reverted: no protocol list, the repository's signing program kept, the person's ignored, no pack program option. Recursion into a submodule needs both of its guards removed to fail, as each is enough alone.
- The Dispatcher, Deploy, landing, worktree, WSL and folder tests pass.
