---
title: Agents Features
---

The **Features** tab has a **Project** filter while Features span several projects, kept in this browser.
Each open Feature has **Let the Dispatcher work it**, off by default.
Switched on, every device whose Dispatcher has Work on takes the Feature's Tasks in order as their Blockers finish, and every device with Review on reviews them; only you switch it, also with `istaryo tasks dispatch feature T-… on|off` ([ADR 0258](../adr/0258-the-person-lets-the-dispatcher-work-a-feature.md)).

## Landing queue

New Features land together by default in each repository.
Use **Settings → Agents → Land each Feature as a whole** in Simple mode or `dispatch.feature_branches` in Advanced mode to choose how this device starts new Features.
See [Feature branches](../dispatcher/worktrees.md#feature-branches) for how this works across devices.

The queue above the progress cards lists the Features ready to land in order.
**First in line** means the Feature is ready for Land to try.
**Landing now** appears while this device is publishing or requesting a pull request.
A quick push can finish between refreshes.
Land checks the current base and permissions again before publishing.

A Feature can have every Task Done and still be waiting for its combined review, automatic checks or a pull request.
Its card stays visible until that work finishes.
Each project shows how many Tasks have joined its branch in this round and what it needs next.
A Task without Git changes needs no merge.
Choose **Branch** for the branch name, base and recorded commits.
Select a warning to open the other Feature.
A possible conflict does not stop work.

- **Pause** holds landing for one project while its branch can still take updates.
  Other Features can pass it.
- **Resume** lets the project continue with checks against the current base.
- **Land each Task on its own** keeps separate landings for that project.
  Choose it before the first Task in the Feature starts.
- For a cancelled Feature, open **Finished** and choose **Delete branch** to remove a remote branch.
  Check the project and type the complete branch name to confirm.
  Unpublished changes can be lost.
  Cancelling alone leaves the branch in place.

See [how Land publishes a Feature](../dispatcher/landing.md#landing-a-complete-feature) and [ADR 0474](../adr/0474-the-dashboard-distinguishes-done-tasks-from-a-landed-feature.md).
