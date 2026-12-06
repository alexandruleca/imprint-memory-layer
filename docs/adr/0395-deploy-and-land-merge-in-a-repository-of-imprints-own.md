---
title: ADR 0395 — Deploy and Land merge in a repository of Imprint's own
description: Deploy and Land make the merge they push in a bare repository of Imprint's own per project, which takes every object through index-pack, so the merge reads only objects whose content matches their id, never the project's shared object store.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) — where Deploy merges: a repository of Imprint's own rather than a throwaway worktree of the project
- Amended by: [ADR 0402](0402-adr-landing-commits-are-signed-like-the-projects-merges.md) — published ADR renumbering and landing `commit-tree` commits are signed the same way
- Related: [ADR 0295](0295-the-persons-done-means-land-it.md) (Land), [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) (the person's signing programs), [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md), [ADR 0378](0378-imprints-git-reads-each-commits-parents-from-the-commit-itself.md), [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md), [landing](../dispatcher/landing.md), [threat model](../threat-model.md)

## Context

Deploy and Land merge reviewed work into its base and push the result ([ADRs 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [0295](0295-the-persons-done-means-land-it.md)).
They made that merge in a throwaway worktree of the project's repository, whose object store the project's Dispatched sessions share.
Some clients' sandboxes let a session write that store, and git does not hash a stored object again when it reads it.
A merge made there reads whatever the store holds under the reviewed ids, and writes what it merges into new objects, which the push then sends.
The remote checks the objects it receives, but a merge's new objects are consistent by construction, whatever they were built from.

## Decision

- **Where.** Deploy and Land make the merge they push in a bare repository of Imprint's own for each project: `~/.imprint/merge/<project>.git`, beside the Dispatcher's worktrees, or in the home of the WSL distribution the project lives in ([`dispatch/merge_repo.py`](../../imprint/dispatch/merge_repo.py); `deploy._merge_and_push`).
  - It is made when first needed, in the project's object format, never shares objects with the project (no alternates), and is in no session's writable folders.
  - Something else in its place stops the landing, and so does a merge repository whose object format differs from the project's (two projects whose names map to the same folder), with a note that names the path and both formats, and a project that is a shallow or partial clone, whose history it could not take in, with a note saying so.
- **What lands.** Only the reviewed commit the Task's Handoff names, a landing session's prepared tip, or an approved pull request's head. When the reviewed commit is not readable here, Land lands nothing and tells the person once, naming that commit: the tip of its branch only answers whether the work already landed, never what to land — including when that tip would conflict with the base.
- **What comes in.** The base tip Deploy has just fetched and the reviewed commit, by id, fetched from the project's repository.
  - Every object passes through `index-pack`, which takes an object's id from its content.
  - An object whose content does not match its id therefore arrives under another id, and the fetch fails for want of the reviewed one.
  - The project's repository serves the fetch with an upload-pack that runs none of the programs its settings could name: no lazy fetch, no alternate refs command, its variables kept for its children (`git_isolation.local_upload_pack`).
- **The merge.** A fast-forward when the base has not moved. Otherwise the landing script's merge (`adr_landing.land`), or git's own merge through its plumbing (`merge-tree --write-tree`, `commit-tree`) with the identity the project's repository gives its own commits.
  - The merge reads the base's `.gitattributes` (`attr.tree`), as a merge in a checkout of the base did, so a `merge=union` file still merges.
  - Conflicts are reported by file, as before.
  - It is signed as a merge in the project's repository was: when the project's settings sign commits (`commit.gpgSign`), with its `user.signingKey` and `gpg.format`, by the person's own signing program, never one the repository names ([ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md); `merge_repo.signing`). `commit-tree` signs only when asked, so the merge asks.
- **What goes out.** The project's repository fetches the merge back by its id, then pushes it with the same lease on the base as before.
  - Whatever answers that fetch, an object with that id is the merge.
  - The remote checks every object it receives, so an object changed in the shared store between that fetch and the push makes the push fail.
- **After.** The landing's refs in the merge repository are dropped. The base it took stays under a ref of its own, so the next landing brings only what is new.

## Rejected alternatives

- **Hash every object a merge reads (`fsck`, `cat-file` and `hash-object`) before merging.**
  It is slow on large repositories, and git has no way to verify only the objects one merge will read.
- **Give each session a clone of its own.** It would change every worktree, takeover and review (ADR 0223) to protect the merge alone.
- **Fetch into the merge repository from the remote.** It needs the remote's credentials and settings, which may live only in the project's repository. The project's own repository, read through `index-pack`, gives the same guarantee for the reviewed ids.
- **Send the objects into the merge repository with a push from the project's repository.** The project's settings could rewrite even a path a push names (`pushInsteadOf`), so the merge repository fetches with its own settings instead.
- **Alternates pointing at the project's object store.** They would read the shared store again.

## Consequences

- What Deploy and Land push contains only content the reviewed ids name, and the base the remote has.
- A reviewed object changed in the shared store stops the landing, which fails with git's "missing object" until the store is repaired, rather than shipping the change.
- The merge repository holds a copy of the objects its landings needed. The first landing of a project copies the history of its base and work once, and later ones only what is new.
- Decisions Deploy makes before merging still read the project's repository: whether the work is already in, conflicts, stacking. A changed object there can delay or stop a landing, never change what it pushes.
- A project that is a shallow or partial clone is no longer landed by Imprint; the note says why.
- Pull-request heads Land prepares are still built in the project's repository. The person sees their diff as pushed before approving, and an approved pull request's merge is made in the merge repository.
- A client with no OS sandbox writes wherever the person can, the merge repository included.
- **Migration:** none; the merge repository is made at the first landing.
- **Rollback:** an earlier release merges in a worktree of the project again. The merge repository can be deleted.

## Invalidation conditions

- If git verifies stored objects as it reads them, the shared store's content would match its ids and the merge could move back.
- If sessions stop sharing the project's object store, the merge repository is no longer needed.

## Validation

On 2026-12-05, in WSL on Linux x64, with git 2.53, `tests/test_dispatch_merge_repo.py`:
- a landing merges the reviewed content with the project's identity, from a merge repository that has no alternates and keeps no landing refs;
- a reviewed blob rewritten in place in the shared store stops the landing with a missing object, and the remote's base does not move, while a merge made in the shared store, as before, writes the rewritten content into a new blob;
- a conflict is reported with its files, and the remote's base does not move;
- something in the merge repository's place stops it, untouched;
- the project's repository serves the fetch with the upload-pack above;
- the merge repository is in none of the folders a run may write;
- a later landing brings only what is new;
- the project serves the fetch through the hardened upload-pack;
- a shallow or partial project is refused with a note, and a SHA-256 project gets a SHA-256 merge repository;
- a merge repository already in the other object format is refused with a note naming the path and both formats, untouched.

`tests/test_dispatch_deploy.py` (`MergeRepositoryTests`):
- a file the base marks `merge=union` still lands;
- with the reviewed commit's object rewritten and its branch moved to a commit no review saw, Land lands neither;
- with the reviewed commit missing and a newer conflicting branch tip, the base is unchanged and exactly one note names the missing commit.

The rewritten-blob test fails with the merge moved back into the shared store. `tests/test_dispatch_deploy.py` passes unchanged.
