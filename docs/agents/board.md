---
title: Agents Board
---

**Board** shows the workspace's [Tasks](../tasks.md) in a column per status and refreshes every 5 seconds while agents work ([ADR 0208](../adr/0208-agents-track-work-as-tasks-on-a-board-in-each-workspace.md)).
Each column fits the window's height and scrolls on its own, its name and count staying in view.

- **Progress** shows each project and Feature with a bar of its Done Tasks, what is in progress, in review, blocked or Stale, and how long is left at the pace of the last 14 days ([the Board](../tasks.md#progress)).
  A Feature's card shows its bar too, and its drawer the estimate.
- **Show only**, under the toolbar beside the filters on, counts the Tasks with comments for you, waiting for your review, assigned to you, Stale, Stalling and Blocked; clicking a count shows only those Tasks.
- Above the columns, **Needs you** shows the first five entries of the Needs-you list, one line each, folds (remembered in the browser), and **See all** opens the Needs-you tab.
  An empty Board shows it too.
- A card shows the Task's id, priority, project (while the Board holds more than one and the column is not grouped by project), title, Feature (or, on a Feature, how many Tasks it has, how many are Done and how many in progress or review), its marks, assignees and tags in one row, the agent working on it and when it last made progress, a **Stalling**, **Stale**, **Blocked** or **Waits on** mark, and its comments.
  Clicking the id copies it; the Feature line opens the Feature; the card's menu also has **Copy id**, **Copy link**, **Open its Feature**, **Work on this in Cursor** and **Mend this task**.
- **Work on this in Cursor**, on a card's menu and at the top of a Task's drawer, starts a Cursor session Imprint hosts on that Task, in both dashboards ([ADR 0297](../adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)).
- **Mend this task**, on a card's menu and at the top of a Task's drawer, asks for a mending of that Task on this device now, with or without a symptom, in both dashboards ([ADR 0314](../adr/0314-the-person-asks-for-a-mending-of-a-task-on-this-device.md)).
  Its diagnosis arrives as a comment on the Task and in the [Mend log](mend.md); a Feature or a Cancelled Task does not offer it.
  It is offered for a Task that is not a Feature, is neither Done nor Cancelled, and that no running agent holds (a Stale one is taken over).
  Its form shows the Task as the session's first message (its id, title and first criteria), the Task's project and where the session runs there, or why it cannot (no folder on this device; then **Start** stays off), Model and Mode, the no-sandbox notice and **Anything to add**, an optional note sent after the Task.
  Cursor is told to claim the Task first, as any agent does, to stop and say so if another session holds it, then to read it, checkpoint and move it to Review when every criterion holds; Imprint itself claims nothing.
  A Task assigned to you is handed over: you are taken off it once Cursor's session has opened, just before it gets the Task, so a session that cannot start leaves it yours, and so does a change you make to it while Cursor starts.
  The session's panel opens over the page and is named by the Task until Cursor names it; it is listed on Live like any hosted session.
- Done and Cancelled start folded to narrow strips with their counts, so every status fits; Backlog starts open and folds the same way.
  A strip unfolds on click and still takes a dropped card.
  Which columns are folded is kept in this browser.
- **Find tasks** searches ids, titles, descriptions, criteria and tags.
  **Filters** narrows to a project, Feature, tag, priority, assignee or agent, and the filters on show under the toolbar next to **Show only**, each with its own clear button.
  **Group by** splits each column by project or Feature.
  Filters and grouping are kept in this browser.
- Drag a card to another column, or onto a card to place it above, or use the card's menu.
  A move the Board refuses, such as Ready without an acceptance criterion, says why and offers to add criteria.
- **New task** puts one in Backlog, or in Ready with criteria.
- A card opens the Task: its id (click to copy) and **Copy link**, status, priority, project (one the Board knows, or **Another project…**), Feature, the agent working on it with a **Release** button (a Stale Task offers **Move back to Ready**), its Generation when a Dispatched session made or moved it (Generation 2, made by a session on a follow-up, waits for you until you move or edit it;
  [ADR 0259](../adr/0259-work-a-dispatched-session-creates-is-dispatched-for-one-generation.md)), the Blocked mark, **Ready for pickup** while the task is assigned to you, blocked or Stale, **Related**, criteria, description, tags and assignees, where the work stands (last checkpoint, branch and commit, files, the agent's conversation), comments with a box to address an agent, the history, **Cancel task** and **Delete**.
  The address opens it too (`/agents/?task=T-…#board`).
- **Related** lists the Tasks it links to, each with its status and priority: its Feature, the Feature's Tasks (moving ones first, eight until **Show all**), the Tasks it waits on (each removable, and **Add a task it waits on** by id) and the Tasks waiting on it.
  A row opens that Task in the drawer, and **Back** returns along the way it came.
  A Task id written in a description, criterion, checkpoint, comment or Blocked reason is a link too.
- Above the columns, in both dashboards, the **Dispatcher** strip is one line: a toggle each for Review, Work, Refine Backlog and Land in this workspace, each off by default ([ADR 0291](../adr/0291-work-review-land-are-the-dispatchers-flow.md)), the session running with **Stop** or what it would take next, today's sessions against the daily limit, and how many things need a look.
  While the dashboard runs, Review checks finished work and can judge hand-backs from the review-round limit.
  Work takes Stale and Ready tasks, and Refine gives Backlog tasks acceptance criteria.
  Land uses Git and GitHub to merge or open pull requests.
  **More** opens the strip, and the browser remembers it open.
  On one side are each role's switch with what it does and its client, **Keep to this device**, which takes only tasks made on this device and has paired devices leave them alone ([ADR 0272](../adr/0272-a-device-can-keep-to-itself-taking-only-its-own-tasks.md)), and the other paired devices whose Dispatcher is on with their roles.
  On the other are the sessions running, each with **Stop**, what it would take next, the reviewed Tasks Land leaves until their Blockers land ("waits for T-… to land", [ADR 0282](../adr/0282-deploy-waits-for-a-tasks-blockers-to-land.md)), the projects it sets up, **Needs a look**, and the last results.
  Needs a look holds the symptoms ([ADR 0299](../adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)), with alike ones in one line: every Done Task not landed for the same reason, such as a branch not pushed, shows the reason and what to do once, with its Tasks as chips that open them.
  The strip asks git nothing about Done Tasks and shows where projects live and their worktrees as found within the last 30 seconds, so its pause and next Tasks can lag the Dispatcher's own pass briefly until the background refresh answers ([ADR 0307](../adr/0307-the-dispatchers-status-answers-from-what-the-device-knows.md)).
  Its clients button, in the open strip's header, lists the clients this device can start unattended, each with its version or why it cannot, such as Cursor CLI where its sandbox cannot run, and the clients installed that it never starts, such as OpenCode, wherever it finds them: on this system and in each WSL distribution its projects live in ([ADR 0222](../adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md), [ADR 0247](../adr/0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)): untick one to keep the Dispatcher from it,
  and choose who works tasks assigned to no client: **In turn** (the default), where each place's next client is marked,
  or one client for all of them ([ADR 0261](../adr/0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md)).
  The same roles are `imprint tasks dispatch roles review,work,refine,deploy` ([the Board](../tasks.md#from-the-terminal)).
  Tick **Mark the next switch as a temporary stopgap** and give Tasks or a date to make the next role switch temporary: the role shows the condition, and when the installed release carries those Tasks or the date passes, Mend asks you whether to switch it back ([ADR 0331](../adr/0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md)).
  **Refine Backlog** has the device, when no review or work is waiting, start an agent that adds acceptance criteria and detail to Backlog tasks without any and leaves them in Backlog for you ([ADR 0230](../adr/0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md)).
- The strip also lists the projects this device sets up because a role has work there and it had no folder: one being cloned, one that failed with git's reason (for an ssh failure, what the device needs) and when it is tried again, and the ones Imprint cloned, with their folder ([ADR 0253](../adr/0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md), [ADR 0267](../adr/0267-project-setup-adopts-a-clone-in-place-moves-anything-else-aside-and-says-what-git-said.md)).
- Below the Board, the advanced dashboard sets what agents take unasked in this workspace (`tasks.autonomy`).
- On any page, a comment an agent addressed to you, or a Task reaching Review, shows a toast with **Open**; in the desktop app it is also a native notification while the dashboard is not in front.
  Closing the toast leaves the comment unread: it stays on Home's **Needs you** until you open its Task, reply to it, or dismiss it there ([ADR 0241](../adr/0241-a-needs-you-list-shows-what-waits-for-the-person.md)).
  More than three new comments at once are told in one toast that opens the Needs-you tab ([ADR 0265](../adr/0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md)).
- The simple dashboard lists this page as **Tasks** with Live, Needs you, the Board and Features, without History, the Board's history, lease times, branch and files.
  The Agents page's tutorial walks through the tabs, who needs you and the Board's columns.
