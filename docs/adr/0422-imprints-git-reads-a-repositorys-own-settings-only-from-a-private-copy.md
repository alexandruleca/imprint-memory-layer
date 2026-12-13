---
title: ADR 0422 — Imprint's git reads a repository's own settings only from a private copy
description: Every git command Imprint runs in a repository that could start a program takes the repository's own settings from a copy Imprint makes from one read, holding only settings that describe the repository's data, in a folder of Imprint's own that git uses as the repository's common git folder; no git process of the command opens the repository's settings files, so a program they gain while it runs cannot start. Imprint first checks each git it uses this way and refuses these commands with one that fails, and a folder that holds anything else after a command is kept and the command fails.
---

- Status: Accepted
- Date: 2026-12-13
- Amends:
  - [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) — the repository's own settings reach Imprint's commands only through a private copy, so a merge driver, filter or diff program they define never runs, whenever it was written; the replacements by name stay as a second guard
  - [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — signing, pack and alternate refs programs the repository's own settings name never reach the command either, and a partial clone fetches what it lacks with git's own upload program instead of not at all
- Related: [ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) (hooks that settings define), [ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) (network credential programs, passed whatever the settings hold), [ADR 0423](0423-imprints-git-takes-the-ssh-and-askpass-programs-in-gits-own-order.md) (the SSH and askpass programs in git's own order), [ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md) (the merge repository), [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (Codex cannot write the git folder), [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) (symptoms on the strip and in Needs you), [threat model](../threat-model.md), [worktrees](../dispatcher/worktrees.md)

## Context

Imprint's own git runs outside every client's sandbox: it makes worktrees, takes a base into a Task's branch, fetches, pushes, and merges for Deploy and Land.
[ADRs 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) and [0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) keep the programs a repository's own settings name out of it.
For settings whose names the repository chooses freely (merge drivers, filters, diff programs, git-lfs extensions and custom transfers, hooks the settings define), Imprint read the settings and then ran git with each name it saw replaced or switched off.
For other settings it replaced only what that read showed: signing programs, the program at the other end of a fetch or push, the alternate refs command, and whether a missing object may be fetched.
git reads the settings again when it starts, and every git it starts reads them once more.
A program named in a setting written after Imprint's read and before a git process's own read was not replaced, and ran.

The writer is anything that can write the repository's git folder while Imprint's command runs: a session whose client's sandbox lets it, or a process a session left behind.
Codex cannot ([ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md)); a Claude Code session is dispatched with a per-action check and no OS sandbox.
An independent review on 2026-12-05 found this window for the ssh command, closed since by passing it whatever the settings hold ([ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md)), and recorded it for drivers, filters and signing programs (T-qevrw).
On 2026-12-13 a filter written during the window ran through Imprint's git helper.
A review of T-tr0vz found a second gap in the same read: on a git that ignores `GIT_NO_LAZY_FETCH` (every git before 2.45.0 but the May 2024 security releases), a command that reads the settings and needs a missing object fetched it with the upload program the repository's settings name.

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
Before a git command it runs in a repository, other than the reads that start no program (`_SAFE` in [`git_isolation.py`](../../imprint/git_isolation.py)) and a clone or init, Imprint reads the repository's settings once, where the command will run, as it already did.
From that read it makes a folder of its own ([`git_private.py`](../../imprint/git_private.py)) under `git-settings` in Imprint's data folder, or under `~/.imprint/git-settings` inside the distribution for a project in WSL, holding:
- `config`: the local and worktree entries of that read, with includes already resolved and none carried, limited to an allow-list of settings that describe the repository's data and the person's choices for it.
  - The allow-list covers the repository format and `extensions.*` (with `worktreeConfig` left out, as the worktree's entries are in the copy), the `core` settings for line endings, file modes, case, links, sparse checkout and the index, the remotes' URLs, refspecs, promisor and partial clone filter, the identity, the signing key and whether to sign, `merge`, `diff`, `fetch` and `push` settings that name no program, `http` settings but its cookie file, URL rewrites, and the git-lfs server's URL and access.
  - Nothing that names a program, a hook, a credential or a file to include is on it, and neither are a branch's upstream settings: Imprint's commands name what they fetch, merge and push.
- Imprint's own settings: no automatic gc or maintenance, no rerere, no upstream for a branch a command makes, which would be a settings write, and no worktree added with relative paths, which from git 2.48 writes the repository's format into the settings; and, for a promisor remote with no partial clone filter, the one git's own fetch of a missing object would write.
- Copies of the repository's `info/attributes` and `info/exclude`.
- An empty `refs` folder, which git needs to take the folder as a git folder.
- A copy of the repository's `HEAD` and a `commondir` file naming the repository's git folder: git takes the main worktree's checked-out branch from the common git folder's `HEAD` and the refs it names through that file, so its guards against checking that branch out twice or fetching into it hold from a linked worktree.
- Links to the repository's `worktrees` folder, to its `reftable` folder in a reftable repository (git looks for a reftable main checkout's HEAD in `GIT_COMMON_DIR`'s own stack once a `commondir` file is there), and, when it has git-lfs objects or a git-lfs filter is set, its `lfs` folder, made after their targets, and, in a shallow clone, to its `shallow` file.

git then runs with `GIT_COMMON_DIR` naming that folder and `GIT_OBJECT_DIRECTORY` naming the repository's object store.
Before 2.48, `git worktree add` writes the new worktree's `.git` file through the folder's `worktrees` link, which is gone once the command ends; after a worktree command Imprint points each `.git` file that names the folder at the repository's own admin folder.
Every git and every program the command starts inherits both, git-lfs included.
On this machine Imprint's own process makes the folder; inside a WSL distribution a POSIX shell script makes it in the same `wsl.exe` call that runs git, and the copy reaches it through `WSLENV`, not the command line.

**Why it holds.** No git process of the command opens the repository's settings files, whatever they gain while it runs.
A program the repository's own settings name never reaches the command.
The replacements by name of [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) and [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) are still made from the same read, as a second guard; the gate on fetching a missing object is not, since git's own upload program serves that fetch.

**Where refs go.** git writes refs in the repository the git folder belongs to, by the git folder's own link to it, not in `GIT_COMMON_DIR`.
git does not document this, so three things make a change in it fail closed:
- **A check of each git before its first use.** For each git, by its resolved path and `git --version` and the WSL distribution it runs in, Imprint first runs it in a throwaway repository: under a private folder it writes a loose ref, packs refs, deletes the packed ref, checks out a file whose filter the repository's settings define only after the copy was made, adds a linked worktree, commits in it, tries there to move the branch the main checkout has checked out, and fetches from a path remote.
  Its repository is in the files format whatever the person's default; where git makes reftable repositories, it also adds a linked worktree to one and tries to check its main checkout's branch out twice and to move it from the worktree.
  The check passes only when every ref change shows in the repository, the new worktree's HEAD is the repository's when the folder is gone, the filter does not run, git refuses to move the main checkout's branch, and the folder holds nothing new after each step.
  A pass is kept while the server runs; a failure is remembered for five minutes and then checked again, never kept as a pass.
  With a git that failed, Imprint runs none of the commands that read the repository's settings, and its error names that git's version, path and distribution.
  There is no fallback to reading and replacing names.
  The failure is a symptom on the Dispatcher's strip and status and in Needs you ([ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) until a git passes there; no Mend session takes it, since none can change git.
- **A read-only folder.** On Linux, macOS and inside WSL the folder and its files are read-only while git runs: a write git would make there (a ref, `packed-refs`, a settings write) fails rather than diverges.
- **A check after every command.** After each command the folder must hold exactly what Imprint put there: the same names, the same file contents and the same link targets, with `refs/` empty and no `packed-refs`.
  When it does, the folder is removed; so it is when only the link to the `worktrees` folder is gone: git removes that folder when a worktree command may have emptied it, and on Windows that removes the link, whatever the folder holds, and leaves the folder as it was.
  When it does not, the folder is kept where it is, the command fails even when git succeeded, its error names the folder and what changed, and the kept folder is a symptom until the person deletes it.
  On Windows, where a folder cannot be made read-only, this check is what stops a divergence.

**Where.** The Dispatcher's and Deploy's git ([`dispatch/git.py`](../../imprint/dispatch/git.py)), the worktrees they make ([`dispatch/worktrees.py`](../../imprint/dispatch/worktrees.py)), the merge repository ([ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)), whose settings are Imprint's own and are copied the same way, and the landing script ([`adr_landing.py`](../../imprint/adr_landing.py)), standalone or run by Deploy.
The reads git makes for Imprint before a merge (the submodule names of [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)) run in the same folder.

## Rejected alternatives

- **Keep reading the settings before each command and replacing what the read shows.**
  The window lasts as long as the command: a traced fetch's own git opened the repository's settings file three times, and a git it started opened it again.
  A filter and a merge driver written during the window ran in every command a test gave them, and on a git ignoring `GIT_NO_LAZY_FETCH` reads ran the repository's upload program.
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
- **Rely on the read-only folder alone, without a check of each git.**
  A git that wrote refs where `GIT_COMMON_DIR` says would fail every command that writes a ref with an error about a folder the person never made, and on Windows only the check after the command would stop it.
  The person chose a check that fails closed and names the git.
- **Fall back to reading and replacing names when a git fails the check.**
  That brings the window back on exactly the git that behaves unexpectedly.
- **Remove the folder after every command, whatever it holds.**
  A ref or file git wrote there would be lost without a word.
- **Keep sessions from writing the settings, as [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) does for Codex.**
  A Claude Code session is dispatched with a per-action check and no OS sandbox, so Imprint cannot keep a file from it, and interactive sessions and processes a session left behind are not covered.
  It stays worth having as defence in depth, client by client.
- **Hold `config.lock` while Imprint's command runs.** Only `git config` takes the lock; a write that does not go through git ignores it.
- **Read the settings again after the command.** A program that ran has run.

## Consequences

- A program a repository's own settings define never runs in Imprint's commands that read the settings, whenever it is written: before, during or after Imprint's read.
- A partial clone whose settings name an upload program fetches what it lacks in Imprint's merges and checkouts with git's own upload program, where [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) turned that fetch off; on a git that ignores `GIT_NO_LAZY_FETCH`, the repository's program does not run either.
- git's own fetch of a missing object records its filter (`blob:none`) in the settings of a promisor remote that has none, a write into the folder; the copy names that filter for such a remote, as the fetch would, so Imprint's fetches from it ask for no blobs, as git's do once it has fetched a missing object.
- The person's settings apply as before, their includes conditional on the git folder or the branch included.
- A repository setting outside the allow-list does not apply in Imprint's commands, which behave as git does without it.
  Settings that name programs, hooks, credentials, ssh or askpass already did not ([ADRs 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md), [0398](0398-imprints-git-uses-the-persons-network-credential-programs.md)).
- `info/attributes` and `info/exclude` apply as they were when the folder was made.
- git's own messages about the main worktree, such as a branch it has checked out, name Imprint's folder as its path; `worktree list`, which starts no program, runs without a folder, so its listing names the main checkout.
- A remote defined only in the older `remotes/` or `branches/` files is unknown to Imprint's git.
- rerere does not replay recorded resolutions in Imprint's merges.
- Programs the person's settings start (their filters, credential helper, signing program) see Imprint's folder as the repository's common git folder; one that looks for files there finds Imprint's copies, and one that writes there makes the command fail and the folder stay.
- On Windows without the symlink privilege, Imprint's git does not work in a shallow clone, whose `shallow` file it cannot link.
- For a project in WSL, a copy too large for one Windows environment variable (about 22 KB of settings) is refused.
- Each command costs a folder made, checked and removed: about a millisecond on Linux, and 30 to 70 ms for a read and about 150 ms for a checkout through WSL from Windows, where each `wsl.exe` call costs about 140 ms.
  The check of a git runs once per server: 0.15 s on Linux, about 6 s for a WSL distribution from Windows, on the first command there.
- A folder of a command the server was killed during stays under `git-settings`, read-only on POSIX.
- **Migration:** none.
- **Rollback:** an earlier release reads the repository's settings again and replaces programs by name.

## Residual limitations

- The copy holds what the read saw: an allow-listed setting written before or during the read applies, such as a remote's URL, which the protocol list still limits ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)), or a signing key, which only the person's own program uses.
- The reads that start no program still read the repository's settings directly; what they could start is fixed whatever the settings hold, and they may reach no transport.
- A push to a repository on this machine runs that repository's receive-pack with its own settings, as [ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) describes: a hook those settings define under a name they gain after Imprint's read can run there (any new name on git 2.54, a name that is an event's on git 2.55 and later).
  The upload-pack that serves the merge repository's fetch reads the project's settings too, with every program they could name for it fixed on its command line ([ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md)).
- The design relies on git writing refs by the git folder's own link rather than by `GIT_COMMON_DIR`, which git does not document; the check of each git, the read-only folder and the check after each command turn a change in that behaviour into refused or failed commands, never into refs silently written elsewhere.
- Content in the tree still picks among the person's own programs ([ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)), and git-lfs reads the tree's `.lfsconfig`.
- A session whose client has no OS sandbox can write wherever the person can, Imprint's folder included ([threat model](../threat-model.md)); the check after the command then fails the command.

## Invalidation conditions

- If git starts writing refs where `GIT_COMMON_DIR` says, the check of that git fails and Imprint's git stops there; then link the repository's `refs`, `logs` and `packed-refs` where file links can be made, or run ref writes without the folder.
- If git gains a documented way to skip the repository's own settings files, use it instead of the folder.
- If git starts reading another file of the repository's git folder that can name a program, from outside `GIT_COMMON_DIR` and the per-worktree git folder, isolate it too.
- If git-lfs stops keeping its objects through the common git folder's `lfs` folder, re-check its storage under the folder before relying on it.
- If every client Imprint dispatches, and every interactive session, keeps the repository's git folder read-only, the folder becomes defence in depth and its costs can be weighed again.
- If a local push target's receive-pack matters as a way in, give it a private folder made from its own settings the same way.

## Validation

On 2026-12-13, in WSL on Linux x64 with git 2.53.0, and with Git for Windows 2.56.0, in throwaway repositories with their own system and global settings files.

- Settings sources: a listing by scope and origin showed the sources above and their order; with `GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL` set, the local and worktree entries were still read; `GIT_CONFIG` did not change what an alias lookup read.
- Reads per command: a traced fetch from a path remote opened the repository's settings file three times in git itself, and again in a git it started.
- The window, deterministically: [`tests/test_dispatch_git_settings_race.py`](../../tests/test_dispatch_git_settings_race.py) writes a program into the repository's settings right after Imprint's read of them.
  Against origin/dev at 37640d9f, the filter ran in 5 of 5 checkouts through the Dispatcher's git and 5 of 5 through the landing script's, a merge driver in 5 of 5 merges, and, with git made to ignore `GIT_NO_LAZY_FETCH` as such a git does, the repository's upload program ran for `cat-file commit` once and for `show` and `log -1` three times each, through both.
  With this record, none ran.
- [`tests/test_git_private.py`](../../tests/test_git_private.py) on Linux:
  - the copy keeps the allow-listed settings and none that name a program, and git reads its values back byte for byte;
  - a command's folder is gone afterwards, and a conflicting merge is left for the session's git;
  - the check of a git runs once and its pass is kept; a git made to write its refs in the private folder fails the check at the loose ref, every command then refuses with an error naming its version and path, nothing runs another way, the failure shows as a symptom in Needs you that Mend does not take, and a git that passes clears it;
  - a folder a person's filter wrote into is kept, the command fails naming it and what changed, and the symptom shows until the folder is deleted;
  - the person's `includeIf "gitdir:…"` and `"onbranch:…"` settings and a filter of theirs apply in the main checkout and in a linked worktree;
  - a worktree made through `worktrees.add` belongs to the repository when plain git opens it;
  - a partial clone whose settings name an upload program merges, fetching what it lacks with git's own, and one whose promisor remote has no filter recorded checks out what it lacks and leaves its folder as it was made;
  - the shell script a WSL distribution runs, run here, reads only the copy, leaves nothing, keeps a changed folder and says where, and runs nothing with a git other than the one checked; a WSL command line carries the copy through `WSLENV`, not in its arguments.
- On Windows with Git for Windows 2.56.0, natively, those tests but the ones that need a POSIX shell, the race tests and the suites below pass (172 tests).
  Two findings came from that run: there git wrote a missing promisor filter into the folder rather than failing, now named in the copy, and removed the link to the `worktrees` folder after removing or pruning a worktree, now accepted; both are tested on every platform.
- Through WSL from Windows (Windows Python driving git 2.53.0 in a distribution): a filter written into the repository's settings right after Imprint's read ran in 3 of 3 checkouts through each of the Dispatcher's and landing's git before this record and in none with it; a linked worktree, a commit in it, a conflicting merge left for the session, a fetch from a path remote and a landing read worked and left no folder; a folder a person's filter wrote into was kept, named in the error, and shown as a symptom.
  Medians of 21 commands, before and after: `cat-file blob` 275–280 and 336–347 ms, `status` 280–287 and 314–349 ms, a file's checkout 663–719 and 826–867 ms.
  One landing read in one run failed with an error of `wsl.exe` itself and passed when run again.
- The full suite on Linux found that, in the folder, git listed the folder as the main worktree and saw the main checkout's branch checked out nowhere: from a linked worktree, `worktree add` of that branch and a fetch into it went ahead in plain git under such a folder.
  With the copy of `HEAD` and the `commondir` file both are refused, and the listing runs without a folder; a test covers both through Imprint's git, and the check of a git with the copy of `HEAD` left out fails at that step.
- The suites of the Dispatcher's and landing's git ([ADRs 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md), [0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md)) pass on Linux; three of their checks that git's own command runs a program now use plain git, as Imprint's commands no longer run it.
- Cost on Linux, median of 60 commands in a 200-file repository, before and after: `cat-file blob` 4.5–5.0 and 5.6–6.2 ms, a file's checkout 13.6 and 14.5–15.1 ms, `status` the same within noise; the first command, with the check, took 0.16 s.
- A review found that the check failed on every git before 2.48 (2.39.5 and 2.43.0, natively in containers), since their `worktree add` names the new worktree through the folder; that in a reftable repository the folder hid the main checkout's branch from git's guards; and that a person's `worktree.useRelativePaths` failed the check on 2.53.
  With the `.git` file pointed back after a worktree command, the reftable link and the setting pinned, the check passes with git 2.47.3 (Debian trixie, in a container), with and without `useRelativePaths`, and fails there at the linked worktree with the repair left out.
  Tests simulate an older git's `.git` file through Imprint's process and through the WSL script, and cover the reftable guards, a person's reftable default and their relative paths on 2.53; each fails with its part of the fix left out.
- Not exercised: macOS, git-lfs (not installed here), git 2.54 and 2.55, a real git that ignores `GIT_NO_LAZY_FETCH` (simulated by removing the variable), a shallow clone, and a git that fails the check for a reason of its own.
