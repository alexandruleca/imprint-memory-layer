---
title: ADR 0471 — Istaryo's sandbox trusts nothing a client left behind
description: The script that builds Istaryo's sandbox runs outside it, so it makes its files anew, removes the links a client left where git writes, asks the repository whether a folder is its worktree, and keeps what a client may write from one start to the next.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Istaryo's own sandbox, on Linux and in WSL.
- Amends: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) — its "What a run can write": which branch that is, what makes a folder a worktree, and what is done with the folders before and after a run; its consequence that a branch of its own can be committed on anywhere
- Related: [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) and [ADR 0463](0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md) (the clients that run in it), [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) (what is said of refs that moved)

## Context

A client in the sandbox writes in its worktree, its temp folder, the worktree's folder in the repository and its branch's folder ([ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md)).
`sandbox.sh` prepares the same folders before it starts the next client there, and it does so outside the sandbox, with the person's rights.
So does git: the Dispatcher merges the base into a worktree before a session starts, and the person works there too.

A security review on 2026-12-16 found that a client could leave a link there and have it followed.
Each of these was then tried with the sandbox as it was, and worked:

- A link in place of a file the script makes, such as the one that names git's stand-in folder or the one that holds a branch's folder. The next start wrote over the file it led to, or made one there.
- A link named `index`, `logs/HEAD` or `ORIG_HEAD` in the worktree's folder, the branch's own log, or `objects/info/commit-graph`. Git outside writes through each of them, and into a log it writes the commit's title, which the client chose.
- `HEAD` set to a branch beside `main`. The next start made all of `refs/heads` writable.
- In a folder that is no worktree, a `.git` file that names another repository. The next start made that repository's objects and a branch's folder writable.
- A link in place of a file of the run's own that is shown in place of the person's. The next start showed what it led to, such as a key.

Starting twice in the same folder is ordinary: a Task is taken up again after a review, and a conversation is reopened.

## Decision

[`sandbox.sh`](../../imprint/sandbox.sh) treats everything a client could write as made by it.

- **Files are made anew.** The script removes what is there and creates the file only where nothing is. It never writes to something it finds.
- **Folders are used only when they are no links.** A link anywhere between the repository's git folder and `objects`, `lfs`, `reftable` or the branch's folder stops the start, with its place named. A file or folder of the run's own that is shown in place of another must lie in the run's temp folder after every link is followed.
- **Links go when a client ends, and again before the next start.** Git makes none in a worktree's folder or beside a branch, so every one there is removed, except `HEAD`, which git replaces and never writes through. In `objects`, `lfs` and `reftable` the person may keep one, so there only those made since the start are removed.
- **The repository says what its worktrees are.** A folder is taken for a worktree only when its folder in the repository lies directly in `worktrees` and names this folder back. Both are places no client writes.
- **What a client may write is settled when it first starts.** The branch's folder is written down in `.git/istaryo`, which no client can write. If `HEAD` is as it was when the client ends, the note goes, and whatever the person does to the worktree afterwards counts. If the client moved it, or was killed, the note stays: the next start gives the same folder, and refuses a branch outside it, naming the branch and the note.
- **A branch beside `main` is not written.** `feature` lies in `refs/heads` itself, with every other branch that has no folder, so a client there can work and not commit. `fix/feature` has a folder of its own.

`check` also tries to write among the repository's branches, as it did among its tags.

## Rejected alternatives

- **Have each caller pass the branch it expects.** The Dispatcher knows it. A hosted session in a folder the person picked knows only what `HEAD` says, which an earlier client there may have set.
- **Put `HEAD` back when a client ends.** A rebase that is not finished leaves it on no branch, and the next session has to go on from there.
- **Keep the note in the worktree's own folder, read-only inside.** A mount over one file ends when someone outside replaces that file, and a second client in the same worktree does when it ends.
- **Remove every link in `objects`.** A person who moved their packs to another disk would lose sight of them.
- **Give the client a copy of the worktree's folder and take over what is sound when it ends.** The dashboard, checkpoints and the person's own git would not see its commits while it works, and a killed run's commits would be lost.

## Consequences

- A project in a subfolder of a worktree can be worked in and committed from. Before, the start was refused there.
- A worktree whose link back is out of date, for instance after it was moved by hand, is refused until `git worktree repair` mends it.
- A repository whose `objects` or `lfs` is a link is refused for a worktree.
- Findutils must be installed where the client runs, for a comparison that BusyBox's `find` does not have.
- Git that runs outside in the same worktree while a client works there still follows a link the client makes at that moment.
- A machine that loses power during a run keeps the links in `objects` that the run made. All others go at the next start.
- Two clients that work at the same time, one of them in a folder that is no repository, could still change a folder for a link between the script's look at it and its use.
- The notes of runs that ended as they began are removed. The empty folder `.git/istaryo` stays.

## Invalidation conditions

- If git starts to make links in a worktree's folder or beside a branch, then removing them breaks that worktree, and the rule needs exceptions.
- If bubblewrap can refuse the making of links inside, or takes folders by descriptor in every version that is in use, then the last three gaps above can be closed and this record should be replaced.
- If a file that Istaryo writes outside is found to lie where a client can write, and is not made anew, then stop starting clients in that folder until it is.

## Validation

- `tests/test_sandbox.py` runs each attack of the Context in the real sandbox, in WSL's Ubuntu 26.04 with bubblewrap 0.11.1: a first run plants it, and a second start, or git outside, meets it. Every one of these tests failed before the change.
- They also cover a fully made-up repository with a link in place of each folder, a killed run, a branch beside `main`, a rebase left on no branch, a worktree the person switched between runs, one with relative links and a project in a subfolder.
- Not verified: distributions other than Ubuntu 26.04, and a repository on a network drive.
