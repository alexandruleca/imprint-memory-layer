---
title: ADR 0422 — Imprint's git reads a repository's own settings only from a private copy
description: Every git command Imprint runs in a project takes the repository's own settings from a copy Imprint makes from one read, holding only settings that describe the repository's data, in a folder of Imprint's own that git uses as the repository's common git folder; no git process of the command opens the repository's settings files, so a program they gain while it runs cannot start, and the person's own settings apply as before.
---

- Status: Proposed
- Date: 2026-12-13
- Related: [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) (merge drivers, filters and diff programs replaced from a read before each command; this record would amend it), [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) (signing, pack and alternate refs programs replaced from that read; this record would amend it), [ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) (hooks that settings define), [ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) (network credential programs, passed whatever the settings hold), [ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md) (the merge repository, whose settings are Imprint's own), [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (Codex cannot write the git folder), [threat model](../threat-model.md)

## Context

Imprint's own git runs outside every client's sandbox: it makes worktrees, takes a base into a Task's branch, fetches, pushes, and merges for Deploy and Land.
[ADRs 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) and [0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) keep the programs a repository's own settings name out of it.
For settings whose names the repository chooses freely (merge drivers, filters, diff programs, git-lfs extensions and custom transfers, hooks the settings define), Imprint reads the settings and then runs git with each name it saw replaced or switched off.
For other settings it replaces only what that read showed: signing programs, the program at the other end of a fetch or push, the alternate refs command, and whether a missing object may be fetched.
git reads the settings again when it starts, and every git it starts reads them once more.
A program named in a setting written after Imprint's read and before a git process's own read is not replaced, and runs.

The writer is anything that can write the repository's git folder while Imprint's command runs: a session whose client's sandbox lets it, or a process a session left behind.
Codex cannot ([ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md)); a Claude Code session is dispatched with a per-action check and no OS sandbox.
An independent review on 2026-12-05 found this window for the ssh command, closed since by passing it whatever the settings hold ([ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md)), and recorded it for drivers, filters and signing programs (T-qevrw).
On 2026-12-13 a filter written during the window ran through Imprint's current git helper.

**Where git takes settings from** (git 2.53 on Linux, and git's documentation):
- *system*: `$(prefix)/etc/gitconfig`, or `GIT_CONFIG_SYSTEM`, skipped with `GIT_CONFIG_NOSYSTEM`;
- *global*: `$XDG_CONFIG_HOME/git/config` and `~/.gitconfig`, or `GIT_CONFIG_GLOBAL`, with the files their includes name, conditional on the git folder, the branch or the remotes' URLs;
- *local*: `config` in the repository's common git folder and the files its `include.path` and `includeIf` settings name;
- *worktree*: `config.worktree` in a linked worktree's own git folder, read when `extensions.worktreeConfig` is on;
- *command*: `GIT_CONFIG_COUNT` pairs, then `-c` and `--config-env` in the order given.

Nothing in git skips the local or worktree scope.
`GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL` replace only the person's scopes, and `GIT_CONFIG` changes only what `git config` itself reads.
The command scope outranks the repository's for a setting git takes the last value of, but it can only name keys, and git takes the first `remote.<name>.uploadpack` it reads ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).
Beside its settings the repository's git folder holds other files git reads when it runs: `info/attributes`, which picks drivers, filters and diff programs by name; `info/exclude`; `hooks/`; and the older `remotes/` and `branches/` files, which define remotes (git 2.53 still read one from `remotes/`).

`GIT_COMMON_DIR` names the folder git takes a repository's shared files from, settings included ([git(1)](https://git-scm.com/docs/git)), and `GIT_OBJECT_DIRECTORY` names its object store.

## Decision

**What is isolated.** The repository's own settings: `config`, every file its includes name, and `config.worktree`; and the files beside them git reads as it runs: `info/attributes`, `info/exclude`, `hooks/`, `remotes/` and `branches/`.
These are what a session that can write the git folder controls.

**What stays as git reads it.**
- The person's system and global settings, with their includes, which still see the real git folder, branch and remotes: credential helpers, the person's ssh, askpass and signing programs, the git-lfs filter `git lfs install` writes, their URL rewrites, and their own drivers and filters.
- The repository's objects, refs and per-worktree state (HEAD, the index, a merge in progress).
- Content in the tree (`.gitattributes`, `.gitmodules`), as [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) handles it.

**A private settings folder for each command.**
Before a git command it runs in a project, other than the reads that start no program (`_SAFE` in [`git_isolation.py`](../../imprint/git_isolation.py)), Imprint reads the repository's settings once, where the command will run, as it already does.
From that read it makes a folder of its own in Imprint's data, beside the merge repository ([ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)), inside the distribution for a project in WSL, holding:
- `config`: the local and worktree entries of that read, with includes already resolved and none carried, limited to an allow-list of settings that describe the repository's data and the person's choices for it.
  - The allow-list covers the repository format and `extensions.*` (with `worktreeConfig` off, as the worktree's entries are in the copy), the `core` settings for line endings, file modes, case, links, sparse checkout and the index, the remotes' URLs, refspecs, promisor and partial clone filter, `branch.<name>.*`, the identity, the signing key and whether to sign, `merge` and `diff` settings that name no program, and the git-lfs server's URL and access.
  - Nothing that names a program, a hook, a credential or a file to include is on it.
  - When the read shows a git-lfs extension or custom transfer in the repository's settings, the copy replaces the git-lfs filter, as [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) does.
- Imprint's own settings: no automatic gc or maintenance and no rerere.
- Copies of the repository's `info/attributes` and `info/exclude`, as read then.
- An empty `refs` folder, which git needs to take the folder as a git folder.
- Links to the repository's `worktrees` and `lfs` folders, made after their targets, and, in a shallow clone, to its `shallow` file.

git then runs with `GIT_COMMON_DIR` naming that folder and `GIT_OBJECT_DIRECTORY` naming the repository's object store.
Every git and every program the command starts inherits both, git-lfs included.

**Why it holds.** No git process of the command opens the repository's settings files, whatever they gain while it runs.
A program the repository's own settings name never reaches the command, so none needs replacing by name.

**Where refs go.** git writes refs in the repository the git folder belongs to, by the git folder's own link to it, not in `GIT_COMMON_DIR`.
git does not document this, so the folder is made read-only once filled: a write git would make there (a ref, `packed-refs`, a settings write) fails rather than diverges.
Where a folder cannot be made read-only (Windows), Imprint checks after the command that nothing was added, and fails the operation if something was.
The folder is removed after the command.

**Where.** The Dispatcher's and Deploy's git ([`dispatch/git.py`](../../imprint/dispatch/git.py)), the worktrees they make ([`dispatch/worktrees.py`](../../imprint/dispatch/worktrees.py)), and the landing script ([`adr_landing.py`](../../imprint/adr_landing.py)).
A push to a repository on this machine runs that repository's receive-pack with a folder made the same way from that repository's settings, which Imprint already reads ([ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md)).
The merge repository already reads only Imprint's settings, and the upload-pack that serves its fetch has the programs a repository's settings could name for it fixed on its command line ([ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)).

**What it replaces.** The replacements by name of [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) and [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) for the repository's own settings: merge drivers, filters, diff programs, signing programs, pack programs, the alternate refs command, and the gate on fetching a missing object.
What also reaches the person's settings stays: hooks off by event and by name ([ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md)), the network credential programs ([ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md)) and the protocol list ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).

## Rejected alternatives

- **Keep reading the settings before each command and replacing what the read shows.**
  The window lasts as long as the command: a traced fetch's own git opened the repository's settings file three times, and a git it started opened it again.
  A filter written during the window ran through Imprint's current helper.
- **Pass a replacement for every name, unconditionally.**
  git's environment settings name keys, not patterns, and these names are open-ended.
  Settings with fixed names can be passed unconditionally (signing programs, the alternate refs command, the pack programs as options, a protocol list without local paths for lazy fetches), but that leaves drivers, filters, diff programs, git-lfs's program settings and hooks the settings define.
- **`GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL` with a private copy, or `GIT_CONFIG`.**
  They replace only the person's scopes: the repository's local and worktree settings were still read.
  `GIT_CONFIG` changed nothing for a command other than `git config`, as git documents.
- **Fix the attributes instead (`--attr-source`) and switch off every name they pick.**
  The git folder's `info/attributes` outranks the tree's ([gitattributes(5)](https://git-scm.com/docs/gitattributes)), and a status or diff reads the worktree's own `.gitattributes`; both are read when the command runs, so a name picked after the scan escapes it.
- **A private git folder (`GIT_DIR`) with the repository's objects and the worktree's index.**
  A checkout through it ran no filter the repository's settings defined, however they changed.
  But the person's `includeIf "gitdir:…"` settings no longer applied there (an identity set that way was missing), and HEAD, refs and a merge in progress would live in the private folder.
  Merges that leave conflicts for a session, cherry-picks, fetches and pushes would each have to be rebuilt from plumbing.
- **A shadow common folder linking every shared entry (refs, `packed-refs`, logs, objects).**
  Links for refs are unneeded, since git writes refs in the repository anyway.
  On Windows a link to a file such as `packed-refs` needs the symlink privilege, which was refused without it, while links to folders (junctions) need none.
  A link to an entry that does not exist yet makes git fail, as `worktree add` did until the `worktrees` folder existed, so only the few folders that must be shared are linked, after their targets.
- **Keep sessions from writing the settings, as [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) does for Codex.**
  A Claude Code session is dispatched with a per-action check and no OS sandbox, so Imprint cannot keep a file from it, and interactive sessions and processes a session left behind are not covered.
  It stays worth having as defence in depth, client by client.
- **Hold `config.lock` while Imprint's command runs.** Only `git config` takes the lock; a write that does not go through git ignores it.
- **Read the settings again after the command.** A program that ran has run.

## Consequences

- A program a repository's own settings define never runs in Imprint's git, whenever it is written: before, during or after Imprint's read.
- A partial clone whose settings name an upload program fetches what it lacks in Imprint's merges and checkouts again, with git's own upload program, where [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) turned that fetch off.
- The person's settings apply as before, their includes conditional on the git folder or the branch included.
- A repository setting outside the allow-list does not apply in Imprint's commands, which behave as git does without it.
  Settings that name programs, hooks, credentials, ssh or askpass already did not ([ADRs 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md), [0398](0398-imprints-git-uses-the-persons-network-credential-programs.md)).
- `info/attributes` and `info/exclude` apply as they were at the read.
- A remote defined only in the older `remotes/` or `branches/` files is unknown to Imprint's git.
- rerere does not replay recorded resolutions in Imprint's merges.
- Programs the person's settings start (their filters, credential helper, signing program) see Imprint's folder as the repository's common git folder; one that looks for files there finds Imprint's copies.
- On Windows without the symlink privilege, Imprint's git does not work in a shallow clone, whose `shallow` file it cannot link.
- Each command costs a folder made and removed; the settings read it is made from already happens.
- **Migration:** none.
- **Rollback:** an earlier release reads the repository's settings again and replaces programs by name.

## Residual limitations

- The copy holds what the read saw: an allow-listed setting written before or during the read applies, such as a remote's URL, which the protocol list still limits ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)), or a signing key, which only the person's own program uses.
- The reads that start no program, and the upload-pack that serves the merge repository's fetch, still read the repository's settings directly; what they could start is fixed whatever the settings hold.
- The design relies on git writing refs by the git folder's own link rather than by `GIT_COMMON_DIR`, which git does not document; the read-only folder, or the check after the command on Windows, turns a change in that behaviour into a failed operation, never into refs silently written elsewhere.
- Content in the tree still picks among the person's own programs ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)), and git-lfs reads the tree's `.lfsconfig`.
- A session whose client has no OS sandbox can write wherever the person can, Imprint's folder included ([threat model](../threat-model.md)).

## Invalidation conditions

- If git starts writing refs where `GIT_COMMON_DIR` says, every command that writes a ref fails on the read-only folder; then link the repository's `refs`, `logs` and `packed-refs` where file links can be made, or run ref writes without the folder.
- If git gains a documented way to skip the repository's own settings files, use it instead of the folder.
- If git starts reading another file of the repository's git folder that can name a program, from outside `GIT_COMMON_DIR` and the per-worktree git folder, isolate it too.
- If git-lfs stops keeping its objects through the common git folder's `lfs` folder, re-check its storage under the folder before relying on it.
- If every client Imprint dispatches, and every interactive session, keeps the repository's git folder read-only, the folder becomes defence in depth and its costs can be weighed again.

## Validation

On 2026-12-13, in WSL on Linux x64 with git 2.53.0, and with Git for Windows 2.56.0 started from WSL, in throwaway repositories with their own system and global settings files.
The folder was built by prototype scripts; Imprint's code does not make it yet.

- Settings sources: a listing by scope and origin showed the sources above and their order; with `GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL` set, the local and worktree entries were still read; `GIT_CONFIG` did not change what an alias lookup read.
- Reads per command: a traced fetch from a path remote opened the repository's settings file three times in git itself, and again in a git it started.
- The window, while the repository's settings were being rewritten throughout: through Imprint's current helper (origin/dev at 36504dd0) a filter they defined ran in some checkouts; through a private git folder (40 checkouts) and through the private settings folder (60), in none.
  The person's global filter still ran through the folder.
- Under the folder, on Linux:
  - loose and packed refs, a deleted packed branch, `pack-refs`, a fetch, `update-ref`, a commit in a linked worktree, and a reftable repository's refs were all written in the repository, and the folder held nothing new;
  - `worktree add` worked with the `worktrees` link and wrote a relative link to the repository;
  - a conflicting merge in a linked worktree left the merge for that worktree's own git;
  - status honoured the copied `info/exclude`;
  - a partial clone fetched a missing object, and a fetch from a path remote ran; the upload program the repository's settings named ran in neither, and ran without the folder;
  - the person's `includeIf "gitdir:…"` settings applied in the main checkout and a linked worktree, and an `"onbranch:…"` one in a linked worktree on that branch;
  - with the folder read-only, a fetch, `worktree add`, a commit, a conflicting merge and its abort, ref updates and deletes, `pack-refs` and an automatic gc succeeded, as did the partial clone's fetches, and a settings write there failed.
- Under the folder, with Git for Windows 2.56: a hook the repository's settings defined and a filter they defined both ran with plain git and neither ran under the folder; refs and a new worktree went into the repository; links to folders (junctions) were made without privilege, and a link to a file was refused.
- Not exercised: macOS, git-lfs (not installed here), git 2.54 and 2.55, the check after a command on Windows, a local push target's receive-pack, and Imprint's own code.
