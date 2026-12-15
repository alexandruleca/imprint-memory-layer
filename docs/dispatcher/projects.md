---
title: Dispatcher projects, folders and clones
---

The Board's `project:<name>` settings carry Git remote URLs and base branches.
The per-device **Keep to this device** switch syncs as the Board setting `keep:<device>`.
[`setup.py`](../../imprint/dispatch/setup.py) attempts project setup on its own thread at most every five minutes and reports the Git fatal line with the SSH reason when available.

A project's folder on a device is the one mapped to it there, else the folder of its most recent agent session; a git worktree found either way, such as a Dispatched session's under `~/.imprint/worktrees/` or a Claude Code subagent's under `.claude/worktrees/`, stands for its repository's main checkout, so the project's folder does not follow whichever Task ran last.
The Dispatcher and conversation learner use the same project naming rules. Starting the Dispatcher does not load the vector-store client for folder detection.
A device works in every project of the workspace, including ones it has no folder for: a device that has a project's folder records on the Board where its repository is cloned from and which branch work starts from (its main branch by the same rule; a Task's branch is never recorded nor taken from another device), and a device whose roles have work in a project it lacks clones it into `~/.imprint/projects/<project>` (on Windows, inside the WSL distribution your other projects live in, if they all share one) with its own git credentials and uses it;
the session installs the project's dependencies in its worktree.
A clone that fails shows on the Board's strip with git's own reason (an ssh failure says what the device needs: a key the remote accepts, available without a prompt, and the host in `known_hosts`) and is tried again later; a clone is moved into place only once complete, a clone of the same repository already there is used as it is, and anything else there is moved aside to `<project>.aside-…`.
Istaryo never deletes one, and `dispatch.setup_projects` switches this off ([ADR 0253](../adr/0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md), [ADR 0267](../adr/0267-project-setup-adopts-a-clone-in-place-moves-anything-else-aside-and-says-what-git-said.md)).

A Task with a [platform](../tasks.md#platform) is taken only where its session would run on it: in a project whose folder is in a WSL distribution, Linux on the device's architecture; otherwise the device's own OS and architecture.
Work, Review, the Shepherd's hand-backs and Refine skip any other; Land and Mend are not limited by it ([ADR 0438](../adr/0438-tasks-carry-a-platform-that-next-and-the-dispatcher-honour.md)).

**Keep to this device** on the strip (`istaryo tasks dispatch keep on|off`) makes the device take only Tasks made on it, for every role and for its agents taking work unasked, and paired devices leave its Tasks alone; an agent you ask can still take any ([ADR 0272](../adr/0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md)).
