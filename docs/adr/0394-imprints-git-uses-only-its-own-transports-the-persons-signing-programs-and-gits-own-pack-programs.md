---
title: ADR 0394 — Imprint's git uses only its own transports, the person's signing programs and git's own pack programs
description: Imprint's own git reaches remotes only over https, http, ssh and local paths, signs with the person's own signing programs rather than ones the repository's settings name, runs git's own upload-pack and receive-pack at the other end of a fetch or push over a local path, and fetches and pushes in no submodule.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) — further programs a repository's own settings name, which Imprint's git does not run
- Amended by:
  - [ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) — the receive-pack at a repository on this machine runs none of that repository's hooks and receives into the repository whose settings Imprint read
  - [ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) — the person’s network credential programs
  - [ADR 0424](0424-imprints-git-reads-a-repositorys-own-settings-only-from-a-private-copy.md) — signing, pack and alternate refs programs the repository's own settings name never reach the command, and a partial clone fetches what it lacks with git's own upload program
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
  - A remote helper for an allowed transport that git does not ship (`file::`, `ssh::`, and `http::`/`https::` on an install without them) would fall back to an alias of its name. Every command therefore sets those aliases (`alias.remote-file` and the like) to empty, which the repository's settings cannot outrank.
- **Signing programs.** A signing program the repository's own (local or worktree) settings name is replaced for the command by the person's own setting for it (global or system), else by git's default: `gpg`, `gpgsm`, `ssh-keygen`, and no default key command. The aliases `gpg.program` and `gpg.openpgp.program` share one value. Whether to sign still follows the settings, so a person who signs their commits gets signed merges, from their own program.
- **Pack programs.** When the repository's own settings name the program at the other end of a fetch, `ls-remote` or push, the command gets `--upload-pack` or `--receive-pack`, with the person's own setting for that remote or git's own program (`pack_programs`).
  - git keeps the first of these settings it reads, so a later setting cannot replace the repository's, and only the command line's option outranks it.
- **Missing objects.** git fetches an object a partial clone lacks with its own fetch from the promisor remote, which takes that remote's upload program from the settings, past any option.
  - Commands that read no settings first (refs, commits, presence checks such as `cat-file -e`) run with `GIT_NO_LAZY_FETCH=1`.
  - Commands that read contents (`cat-file` of an object, `mktree`, `commit-tree`) now read the settings first, like merges.
  - Any command whose repository's own settings name an upload program runs with `GIT_NO_LAZY_FETCH=1` (`lazy_fetch_env`).
- **Where a push goes.** Before a push, Imprint asks git for every URL it will push to, as its `insteadOf` and `pushInsteadOf` settings rewrite them (`git remote get-url --push --all`; `_push_route`). It reads them as git does: `<scheme>::` is a remote helper, a drive letter is a path only to Git for Windows and needs no slash there, and a `::` elsewhere is part of a path.
  - **No path among them.** The push runs with `GIT_ALLOW_PROTOCOL=https:http:ssh`, so git refuses any path it resolves by itself. The same holds for a push to a URL that is not a configured remote.
  - **Paths only.** The target repository's settings may be anyone's, so its receive-pack runs with none of the programs they can name (`local_receive_pack`): no hooks, no alternate refs command, no lazy fetch, no gc after the push, and no update of a branch it has checked out, which would run its filters.
  - **Paths and servers mixed.** The push is refused.
- **Options only Imprint gives.** A fetch, `ls-remote` or push given `--upload-pack`, `--receive-pack` or `--exec`, in full or abbreviated as git allows (down to one letter), by any caller is refused before Imprint adds its own (`foreign_pack_option`). A remote's name read from the repository's settings that starts with `-` or holds whitespace counts as no remote (`remote_name_ok`), so it can never reach git as an option; Mend's handoff repair, which asks every remote, refuses a project that has one.
- **Settings children keep.** Every command, and a local push target's receive-pack, runs with `core.unsetenvvars` at git's default, so a repository cannot have Git for Windows remove the variables that carry Imprint's settings from the child processes of its merges, fetches and receives.
- **Alternate object stores.** A `core.alternateRefsCommand` the repository's own settings name is replaced by the person's own, or by `true`, which lists no refs.
- **Submodules.** A fetch runs with `--no-recurse-submodules` and a push with `--recurse-submodules=no` (`out_of_submodules`), besides every command's `submodule.recurse=false` ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)).
- **When.** Fetch, push and `ls-remote` now read the repository's settings first, as commands that check out, merge or diff already do, and in the same call.

## Rejected alternatives

- **Replace `remote.<name>.uploadpack` and `.receivepack` through git's environment settings, as for drivers.**
  git keeps the first value it reads and reports "more than one uploadpack given, using the first", so the repository's own value stayed.
- **Allow only `https:http:ssh`, as a clone does.**
  A project's remote can be a local path, and Imprint's fetch and push from it would stop. A local push instead runs its receive-pack with hooks off.
- **Turn lazy fetching off for every command.**
  Merges and checkouts in a person's blobless clone need the blobs they lack. Lazy fetching stays on for them unless the repository names an upload program.
- **Turn signing off for Imprint's merges.**
  A person who signs every commit would get unsigned merges from Imprint; replacing only the program keeps their choice.

## Consequences

- A repository's settings can no longer make Imprint's git reach a remote through a command, sign with a program they name, or run a pack program they name at the other end of a local fetch or push.
- A project whose remote uses `git://`, or needs a remote helper (`codecommit::`, `gcrypt::`, `persistent-https://`), is not fetched or pushed by Imprint's git. Plain https or ssh remotes are unaffected.
- Imprint's reads never fetch a missing object. In a partial clone whose own settings name an upload program, Imprint's merges and checkouts fail on a missing object rather than fetch it.
- A push to a repository on this machine runs none of that repository's hooks or other programs, and cannot update a branch it has checked out. A custom receive-pack the person names is not used for such a push.
- A remote whose push URLs mix paths on this machine and remote servers is not pushed by Imprint.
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
  - an alias the repository defines for the `file::` or `ssh::` remote helper, or a remote's `vcs`, runs in no fetch, `ls-remote` or push, in either caller;
  - an object missing from a partial clone whose promisor remote's upload program the repository names is never fetched, by a presence check, a content read or a merge, in either caller;
  - a push to a repository on this machine runs none of its hooks, a push to a branch it has checked out is refused, and a push over ssh keeps its receive-pack; which URLs count as local;
  - a push reaches no path through a second push URL, a URL that is not a remote rewritten by `pushInsteadOf`, or a path holding `::`, and a remote rewritten to a path by `insteadOf` is pushed as a path;
  - a push target on this machine runs neither its alternate refs command nor its own lazy fetch;
  - a person's blobless clone still merges, fetching what it lacks, and the settings reads before a merge fetch nothing with the repository's upload program;
  - a remote named like an option is no remote, every abbreviation of the pack-program options down to one letter is refused, in either caller, and Mend's handoff repair refuses a project with such a remote without asking it;
  - a one-letter ssh host stays a network push off Windows;
  - every command and a local target's receive-pack keep `core.unsetenvvars` at git's default;
  - the person's signing program wins over the repository's under either name;
  - a `core.alternateRefsCommand` the repository names runs in no fetch;
  - the settings, options and environment each command gets.
- Each behaviour test fails with its fix reverted:
  - no protocol list;
  - the repository's signing program kept, or the person's ignored;
  - no pack program option;
  - no alias overrides;
  - lazy fetching never off;
  - no local push guard, or a checked-out branch updated;
  - only the first push URL read, mixed URLs allowed, no protocol list for network pushes, or `::` read as a helper anywhere;
  - the target's alternate refs command kept, or its lazy fetch allowed;
  - lazy fetching always off, or allowed in the settings reads;
  - a remote's name taken unchecked, pack-program options taken from callers in either caller, abbreviations allowed, the drive rule applied off Windows, or `core.unsetenvvars` left to the repository;
  - the alternate refs command kept. Recursion into a submodule needs both of its guards removed to fail, as each is enough alone.
- The Dispatcher, Deploy, landing, worktree, WSL and folder tests pass.
