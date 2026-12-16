---
title: Dispatcher branches, base merges and worktrees
---

A new Task branch starts from its base's remote tip.
The usual worktree is `~/.imprint/worktrees/<project>/<task>` and the branch is `task/<id>-<slug>`.
When the base tracks a remote, Istaryo fetches it and makes the branch from `refs/remotes/<remote>/<base>`, even when the project's folder has that base checked out at an older commit: your checkout's `dev` lags `origin/dev` until you pull, and Land pushes from worktrees of its own.
Your checkout is only read, never moved, pulled or reset.
Only a base that tracks no remote (a local-only repository), or a fetch that fails, starts from the folder's commit, and a folder on a detached HEAD starts from that commit as before.
The run's first checkpoint says which commit it used and why, for example `(start: dev's remote tip, fetched from origin), made from dev at <commit>`, or `(start: the folder's commit, as fetching dev from origin failed: <git's reason>)`, and the prompt names the fallback.
A Task whose Blockers were checked against the base keeps the commit that check fetched.
[ADR 0254](../adr/0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md) defines the base this way for continuing branches.

Before a work or review session continues a Task branch, Istaryo fetches the Task's original base from its upstream when configured, or uses the local branch.
It merges the base into the Task branch with the repository's Git identity, keeping both parents when new base changes come in.
If fetching fails, Istaryo uses the base's tip as its own last fetch brought it, recorded on this device, never the repository's remote-tracking ref, and says so in the prompt; with no fetch of its own to fall back on, the Task is not claimed and is passed over, counting as no failure, and the base is fetched again at most every five minutes until a fetch works ([ADR 0380](../adr/0380-a-failed-fetch-starts-work-from-the-tip-imprint-last-fetched.md)).
If the worktree has uncommitted edits, the worker preserves them before merging the named base.
A review with a deferred merge goes back to Ready.
Istaryo leaves conflicts in the worktree and tells the session to finish that merge.
The session may merge only that base into its own branch.
A review uses the merged base in its diff and evaluates ADR numbering against it.
Istaryo also integrates a newer Handoff before merging the base.
Istaryo publishes automatic integration commits before checkpointing them so another device can continue an interrupted run.
A failed publication preserves the previous Handoff at startup.
The reviewer checkpoints the reviewed commit at the verdict and Istaryo retries publication.
Istaryo pushes a merge completed during review for Deploy.
[ADR 0254](../adr/0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md).

## A start that finds an old branch

A Task worked on several devices can leave this one behind.
Before a work or review session, Istaryo checks two things and puts them right itself ([ADR 0495](../adr/0495-a-start-moves-off-an-abandoned-task-branch-and-off-a-base-that-is-gone.md)):

- **The worktree is on another of the Task's branches** than the Handoff names.
  It moves, in place, to the Handoff's branch, which starts at the Handoff's commit when it is not here yet.
  Files the repository ignores stay, and so does the old branch.
  The worktree stays where it is when it has edits, when its branch has a commit that is neither on a remote nor in the Handoff's work, or when Git refuses, such as for a branch checked out elsewhere.
  The workspace file Istaryo writes into a project is not an edit.
- **The Task's recorded base is not here.**
  A base branch only the remote has is fetched.
  Another Task's branch that is neither here nor on the remote landed or was given up: the work goes on from the project's main branch, which the Board records, with a comment for the session.
  Any other missing base, or a remote that does not answer, passes the Task over with the reason, before anything is claimed.

## Feature branches

The experimental `dispatch.feature_branches` setting is off by default ([ADR 0453](../adr/0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md)).
When enabled for a new Feature, the first confirmed Work run in each repository creates or reuses `feature/<id>-<slug>` from the project base's freshly fetched upstream tip.
The name uses the Feature's short id and original title, so two devices agree even during a rename.
The Board remembers the branch and its project base.
When you add work after landing, the next branch starts at the latest upstream base and its name ends with the first 12 characters of the previous landing commit.
An ordinary branch like `feature/search` remains a valid project base.

Before each Work or Review run, Istaryo fetches the shared branch and the project base.
If the base has new commits, Istaryo makes a two-parent merge in its [isolated merge repository](../adr/0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md).
It pushes without force and retries on a new tip if a sibling pushed first.
If the merge conflicts, Istaryo records the affected files on the Feature and starts the run from the unchanged shared branch.
The Task gets its usual worktree and its first checkpoint names the shared branch as its base.

Reviews and takeovers fetch both the shared branch and the published Task branch, even when the checkpoint is already here.
A failed fetch stops the start and reports Git's reason.
There is no local fallback for shared branches, and a missing recorded branch is never recreated from the project base.
Standalone Tasks and Features that were already underway keep the usual workflow.

### Manual work on a Feature

The Board names the same starting and landing branch in the claim, Task details and Handoff.
Keep the Task’s own work on `task/<id>-<slug>`.
For a takeover, resume the Handoff’s work branch and bring in its named base.

1. Fetch the named branch from the remote tracked by the project base.
   If the Board says to create the branch, first confirm it is absent on that remote and push the freshly fetched project base to that name without force.
   Fetch it again after creation.
   If an already recorded shared branch disappears, stop and check its status.
2. Start the Task branch from the fetched tip.
   Push your branch and checkpoint its full commit before merging.
   The Board checks the local remote-tracking refs for both branches and records the shared base ([ADR 0468](../adr/0468-manual-tasks-record-the-fetched-feature-base.md)).
3. For an authorized manual merge, fetch the shared branch again.
   Merge the Task into that branch in an isolated worktree, name the Task id in the merge, run the checks and push without force.
   Checkpoint the shared branch and published merge commit and comment `landed as <commit> on <branch>`.
   Leave the Task in Review if you changed the work or resolved conflicts.

A [trial merge](landing.md#conflicts-between-features) can warn about another Feature without blocking your work.
The shared branch satisfies sibling Blockers in this repository.
Outside the Feature, wait for the [combined review and CI](landing.md#combined-review-and-ci) and [queue](landing.md#landing-a-complete-feature) to publish it on the project base.
Use `istaryo tasks branches FEATURE pause` or `resume` to hold or continue publication.
The person can choose `opt-out` before the first Task starts.

## Occupied branches

Before claiming work, a review or a Stale takeover, the Dispatcher checks the repository's Git worktrees, inside its WSL distribution when applicable.
If the Task branch is checked out outside the Dispatcher's own worktree for that Task, the Dispatcher passes it over without a claim or a failed run and can take another Task.
`istaryo tasks dispatch status` shows the other path, whether it is locked, and Git's lock reason when one was given.
The Dispatcher comments once to you on the Task and can take it again when the branch is free.
If Git marks the conflicting entry prunable and its directory is missing and it is unlocked, the Dispatcher clears just that entry and proceeds.
It reuses its own existing Task worktree.
[ADR 0285](../adr/0285-the-dispatcher-passes-over-occupied-task-branches.md).

## What a run leaves alone

When a run starts, Istaryo records the project's branches, tags and replace refs, except `task/` and `land/` branches, and the main checkout's HEAD.
When it ends, however it ends, Istaryo compares them, and a comment to you on the Task lists each one that moved, appeared or went, and a changed HEAD: the first 50 in a code block, and how many more.
The run's end is recorded whatever happens to that comment: when the Board refuses it (its Task was deleted meanwhile), the list goes to the dashboard server's log.
The record leaves the run's row once compared.
Istaryo itself changes none of them during a run, so each listed change is either yours or the session's: check the ones you did not make before you pull, push or commit in that checkout.
Nothing is put back for you.
Istaryo's own git commands start `git --no-replace-objects` and read neither a grafts file nor a commit-graph file, and each session gets `GIT_NO_REPLACE_OBJECTS=1` and a `GIT_GRAFT_FILE` that names no file, so a review reads, and Deploy merges, the history the commit ids name; a grafts file a run leaves is listed with the refs.
Istaryo's own git runs no hook or fsmonitor program the repository's settings name, and no merge driver, filter or diff program the repository's own settings define ([ADR 0387](../adr/0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md)), even one a setting conditional on a new worktree's branch adds: Istaryo makes a worktree without its checkout, then checks it out itself inside it.
It never works inside a submodule, whose settings are its own: its status checks judge a submodule by its commit.
Istaryo's git commands that could start a program do not open the repository's own settings files while they run: each takes them from a copy Istaryo makes from one read, holding only settings that describe the repository's data (its format, remotes, identity, line endings and the like), in a folder of its own under `git-settings` in Istaryo's data folder (`~/.imprint/git-settings` inside a WSL distribution), removed when the command ends.
A repository setting outside that list, such as rerere, a branch's upstream or relative worktree paths, does not apply in Istaryo's commands; your system and global settings and their includes apply as before ([ADR 0424](../adr/0424-imprints-git-reads-a-repositorys-own-settings-only-from-a-private-copy.md)).
Before it first uses a git this way, Istaryo checks in a throwaway repository that the refs it writes land in the repository. With a git that fails, Istaryo's git commands that read the repository's settings stop, and the Dispatcher's status and Needs you name that git's version until a git passes; Istaryo checks again every five minutes, and at once after a restart.
If a folder holds anything Istaryo did not put there after a command, Istaryo keeps it, the command fails naming it, and Needs you shows it until you look at it and delete it.
Istaryo's pushes run with hooks disabled.
No hook your git settings or the repository's define (git 2.54 and later) runs in Istaryo's git, nor in a repository on this machine it pushes to, whose settings it reads first.
Where settings name a hook after a git event, Istaryo's git commits, merges, checks out and pushes nothing there until that setting is removed, and the error names it; it pushes to a repository on this machine only by an absolute path ([ADR 0397](../adr/0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md)).
For a checkout configured for Git LFS, Istaryo uploads LFS objects directly before publishing the ref ([ADR 0391](../adr/0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md)).
It uploads nothing, and pushes nothing, while the repository's own settings name the program at the other end of a fetch, which git-lfs's own git would run ([ADR 0394](../adr/0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).
Its fetches and pushes use only https, http, ssh and local paths, sign with your own signing program, and go on in no submodule ([ADR 0394](../adr/0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md)).
Its credential helpers come from your system and global Git settings ([ADR 0398](../adr/0398-imprints-git-uses-the-persons-network-credential-programs.md)).
Its SSH command and askpass program follow git's own order: `GIT_SSH_COMMAND` or `GIT_ASKPASS` in the environment of the process that runs Istaryo's git, else `core.sshCommand` or `core.askPass` in your system and global settings, else `GIT_SSH` or `SSH_ASKPASS`, else `ssh` and no askpass program ([ADR 0423](../adr/0423-imprints-git-takes-the-ssh-and-askpass-programs-in-gits-own-order.md)).
That process is the dashboard server, and for the fetches that attaching a Task's landing starts in the background, your agent client's Istaryo MCP server or the `istaryo` CLI.
These apply during Git LFS transfers too, and the repository's own settings never choose them.
For a per-repository deploy key, put its SSH command in a global `includeIf "gitdir:…"` include, and keep `GIT_SSH_COMMAND` out of those processes' environments, as it would outrank the key.
For a project in WSL, those variables come from the distribution's environment, for landing's git as for the Dispatcher's, read once per distribution while each of those processes runs: after changing them or `WSLENV` on Windows, restart the dashboard server and your agent clients ([ADR 0422](../adr/0422-imprint-reads-a-wsl-distributions-network-program-variables-once-per-server.md)).
In a linked worktree, Istaryo binds `--git-dir` and `--work-tree` to that worktree's own git directory after checking the link names this folder, so merges and pushes stay in the project's repository.
[ADR 0348](../adr/0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md), [ADR 0349](../adr/0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md), [ADR 0378](../adr/0378-imprints-git-reads-each-commits-parents-from-the-commit-itself.md), [ADR 0379](../adr/0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md), [ADR 0371](../adr/0371-imprints-git-in-a-linked-worktree-uses-that-worktrees-own-git-dir.md).

## Cleanup

When a workspace is deleted, the Dispatcher checks each finished run's recorded worktree path and asks Git to remove it if reachable.
The run is marked cleaned and logged once even if the path is gone or Git cannot remove it.
Worktrees still in use in existing workspaces are retried.
Task branches and commits stay.
[ADR 0223](../adr/0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md).
