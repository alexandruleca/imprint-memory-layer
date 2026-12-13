---
title: ADR 0387 — Imprint's git runs no merge driver, filter or diff program a repository's own settings define
description: Before a git command that can check out, merge or diff file content, Imprint reads the merge drivers, clean and smudge filters and diff programs the repository's own settings define and replaces each for that command, a merge driver by git's own merge, and checks out new worktrees itself, so a branch's .gitattributes cannot make Imprint's merges and checkouts run them; the person's global and system settings, and git-lfs's own filter, still apply.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) — what else Imprint's git does not run: merge drivers, filters and diff programs the repository's own settings define
- Amended by:
  - [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — transports, signing programs and pack programs a repository's settings name
  - [ADR 0424](0424-imprints-git-reads-a-repositorys-own-settings-only-from-a-private-copy.md) — the repository's own settings reach these commands only through a private copy, so a program they name never runs, whenever it was written
- Related: [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (the git folder outside Codex's sandbox), [ADR 0378](0378-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) (history as the remote has it), [worktrees](../dispatcher/worktrees.md), [threat model](../threat-model.md)

## Context

Imprint's own git runs outside every client's sandbox: it makes worktrees, takes a base into a Task's branch, merges reviewed work for Deploy and Land, and the landing script merges branches by hand ([ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md)).
Besides hooks and the fsmonitor, git runs three kinds of program its settings name when content passes through it:
- a merge driver (`merge.<name>.driver`) when a file is merged;
- a clean or smudge filter (`filter.<name>.clean`, `.smudge`, `.process`) when a file is checked in or out;
- a diff program (`diff.<name>.textconv`, `.command`) when a file is diffed.
A `.gitattributes` file in the tree being worked on picks which name applies to which file, so a Task's branch decides where they run, and the repository's own settings, in its git folder, decide what they run.

## Decision

Before a git command that can check out, merge or diff file content, Imprint's git reads every setting with its scope (`git config -z --show-scope --list`) and picks the merge drivers, filters and diff programs the repository's own settings define (scopes `local` and `worktree`, names kept byte for byte).
It then runs the command with each one replaced, so git runs none of them ([`git_isolation.py`](../../imprint/git_isolation.py), `drivers_off`):
- a merge driver by git's own merge, `git merge-file --marker-size=%L %A %O %B || exit 1`, so a file merges, or conflicts with markers, as it would with no driver, and a binary file merge-file refuses is an ordinary conflict keeping ours; with `-Xours` or `-Xtheirs`, which git passes to no merge driver, `merge-file` takes `--ours` or `--theirs`;
- a filter by none (an empty command, `required` false), so content passes through as stored;
- a diff program by an empty one, so a diff that would run it fails rather than runs it.

The replacements travel in git's own environment settings (`GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n`, `GIT_CONFIG_VALUE_n`), counted after any the environment already passes, which carry any name exactly, an `=`, a space or bytes that are not text included; a command line `-c` cannot.
Inside a WSL distribution, which sees only what `wsl.exe` passes, they are numbered from 0.
On Windows a process's environment and command line are UTF-16, so a name that is not valid UTF-8 cannot reach git exactly: there the command does not run (`drivers_env`).

git's own checkout in a new worktree runs in a git of its own, which reads the settings as the new worktree sees them: an include conditional on its branch or git folder (`includeIf "onbranch:…"`, `"gitdir:…"`) applies there and not in the folder Imprint read them in.
So Imprint makes a worktree without its checkout (`git worktree add --no-checkout`) and checks it out with its own git inside the new worktree (`reset --hard`, as `worktree add` itself does), whose settings it reads there first ([`dispatch/worktrees.py`](../../imprint/dispatch/worktrees.py), `add`).
A worktree whose checkout fails is removed again.

A submodule, or a repository committed inside the worktree, has settings of its own, which Imprint does not read, so Imprint's git never works inside one:
- every command runs with `submodule.recurse=false`, so no checkout, reset or merge goes on inside a submodule;
- a status or diff judges each submodule by its commit alone (`--ignore-submodules=dirty`), so git starts no status inside it, whatever `.gitmodules` says;
- a command that may start a status of its own (a merge first saves the worktree's state with `git stash create`) runs with `submodule.<name>.ignore=dirty` for every submodule name in `.gitmodules`, on disk, in the index and in HEAD, and in the repository's settings; the command's own settings outrank both. A `.gitmodules` git cannot parse gives the names before the line it stops at, as git's own lookup does.

A repository committed inside the worktree with no `.gitmodules` entry has no name to set, and git's status of changed tracked files still goes inside it, whatever the settings say. So Imprint merges only on a clean worktree: `prepare` checks one first, and Deploy and landing sessions merge in worktrees they have just made.

- **What stays.** The person's global and system settings stay, and so does a filter whose command is exactly what `git lfs install` writes (`git-lfs clean -- %f`, `git-lfs smudge -- %f`, `git-lfs filter-process`), wherever it is set.
  git-lfs reads the repository's settings too, so when they name a program for it (`lfs.extension.<name>.clean` or `.smudge`, `lfs.customtransfer.<name>.path`), the git-lfs filter is replaced as well, wherever it is set, and so is a merge driver or filter whose command runs git-lfs: git-lfs does not run.
- **Which commands.** Every command except those that only read refs, objects or settings (`rev-parse`, `for-each-ref`, `cat-file`, `merge-base`, `fetch`, `push`, `config` and the like, and `hash-object --no-filters`).
- **Where.** The Dispatcher's and Deploy's git (`dispatch/git.py`, `result`), the worktrees the Dispatcher, Deploy and landing sessions make (`worktrees.add`), and the landing script (`adr_landing.py`).
- **When the settings cannot be read**, the command does not run.

## Rejected alternatives

- **Read no `.gitattributes` from the tree being worked on (`--attr-source` of an empty tree).**
  Git LFS selects its filter through the repository's `.gitattributes`, so every worktree of an LFS repository would hold pointer files instead of content.
- **Empty a merge driver (`merge.<name>.driver=`).** git still treats the name as a driver, fails to run it and records a conflict holding one side, without markers.
- **Pass the replacements as `-c key=value`.** git splits it at the first `=`, so a name containing `=` sets another key; and `git config --get-regexp` skips names that are not valid text in git's locale.
- **Refuse to merge a branch whose `.gitattributes` picks a configured program.**
  It stops the person's own merges of repositories that use such programs on purpose, and a filter also runs on checkout and status, not only on merge.
- **Merge with `git merge-tree --write-tree`.**
  It still applies merge drivers, and checkouts and status would still run filters.
- **Read the files a conditional include names, whatever its condition, and replace their drivers too.**
  It repeats git's own reading of includes (relative paths, `~`, nested includes) in Imprint; reading the settings in the worktree the checkout runs in uses git's own.

## Consequences

- A merge driver, filter or diff program the repository's own settings define when Imprint reads them, before each command, does not run in Imprint's own merges, checkouts, worktrees, status checks or diffs, whatever a branch's `.gitattributes` picks; nor does one a submodule's or nested repository's settings define.
- A repository that relies on a driver or filter set in its own settings gets git's own merge and no filter in Imprint's worktrees; set it in the person's global settings to have Imprint use it.
- In a file whose attributes pick a merge driver the repository's settings define, `-X` options other than `ours` and `theirs` (whitespace, diff algorithm, renormalize) do not apply: it may conflict where git's own merge would not, never merge where git's would conflict.
- On Windows, a repository whose settings define a merge driver, filter or diff program under a name that is not valid UTF-8 gets no Imprint merge, checkout or worktree until that setting is removed; the error names it.
- Imprint's worktrees are checked out by a second git call, after `worktree add`.
- A submodule or nested repository whose files changed but whose commit did not counts as unchanged in Imprint's status checks: a Task's worktree holding only such changes is clean to Imprint, and a landing session can finish with them. Imprint's checkouts leave submodules where they are, as git does by default.
- In a repository whose own settings name a git-lfs extension or custom transfer, Imprint's checkouts and worktrees hold LFS pointer files rather than content.
- Each command that can run one costs one more git call, to read the settings; a merge costs up to five more, to read `.gitmodules` too.
- **Migration:** none.
- **Rollback:** an earlier release runs them again.

## Invalidation conditions

- If Imprint's merges move to a repository of Imprint's own whose settings no session can write (T-smbje), this check becomes unnecessary there.
- If git gains a single setting that ignores repository-defined drivers and filters, it replaces this per-name list.

## Validation

On 2026-12-05, in WSL on Linux x64, with git 2.53 and the repository's virtual environment:

- `tests/test_dispatch_git_drivers.py`:
  - checking out and merging a branch whose `.gitattributes` picks a driver, filter and diff program the repository's settings define runs none of them, and the merge conflicts as git's own merge would;
  - a worktree of that branch is made without its filter, and so is one whose filter only an include conditional on its own branch defines, on a new branch, an existing one and detached; a worktree whose checkout fails is removed;
  - the landing script merges without them;
  - names with `=`, a space or a byte that is not text, and a driver picked by `merge.default`, run nothing;
  - changes to different lines of a file a replaced driver would merge merge cleanly, as git's own merge does;
  - a binary file a replaced driver would merge is an ordinary conflict keeping ours, and `-Xours`/`-Xtheirs` keep their side in such a file (`merge-tree` and `merge`);
  - settings the environment already passes still apply; inside a distribution the replacements are numbered from 0;
  - on Windows a name that is not UTF-8 stops the command, in the Dispatcher's git and the landing script;
  - a filter a nested repository's own settings define runs in neither status, diff nor merge, in the Dispatcher's git or the landing script; nor does a submodule's in a checkout or reset when the repository's settings ask git to recurse;
  - the person's git-lfs filter runs in Imprint's checkout, and stops running once the repository's settings name an extension or custom transfer program for git-lfs;
  - the worktrees `scratch` and `prepare` make run no filter a conditional include adds, and no other code in Imprint runs `worktree add`;
  - a merge starts no status inside a checked-out submodule whose `ignore` is `none`, set in `.gitmodules` as committed, as changed on disk or only in the index, or in the repository's settings, in the Dispatcher's git and the landing script; nor does a checkout when only the index's `.gitmodules` names it;
  - a `.gitmodules` both sides changed lets a merge conflict and abort; one git cannot parse gives the names before the line it stops at;
  - a git-lfs merge driver in the person's settings is replaced along with the git-lfs filter;
  - the person's own global filter still runs;
  - a git-lfs filter and read-only commands are left alone.
- The behaviour tests fail with the change removed, and the name and clean-merge tests fail on the first version of this change.
- Each test of the second review's findings fails with its fix reverted: a plain `worktree add`, no `|| exit 1`, no `--ours`/`--theirs`, no Windows check, no renumbering.
- Each test of the third review's findings fails with its fix reverted: no `submodule.recurse=false`, no `--ignore-submodules=dirty` in either caller, the git-lfs filter always kept, a plain `worktree add` in `scratch` or `prepare`.
- Each test of the fourth review's findings fails with its fix reverted: no `submodule.<name>.ignore` settings, in either caller; `.gitmodules` not read on disk; a git-lfs merge driver kept.
- Each test of the fifth review's findings fails with its fix reverted: the index's `.gitmodules` not read, a `.gitmodules` git cannot parse refused or its names dropped.
- The Dispatcher, Deploy, landing, worktree, WSL and refguard tests pass.
