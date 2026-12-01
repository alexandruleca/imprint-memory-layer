---
title: Dispatcher Refine
---

Switch the role from the command line with `imprint tasks dispatch refine on|off`.

With **Refine** on (shown as Refine Backlog), a pass that starts no review or work starts a refinement instead: an agent that reads a throwaway copy of the project and gives a Backlog Task without acceptance criteria its criteria, a fuller description, priority and tags, splits a large one into smaller Backlog Tasks or comments when it duplicates another, and leaves it in Backlog with a comment to you; each Task is refined once until you change it ([ADR 0230](../adr/0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md)).
A complete Refinement with no open decision marks its Task **Ready to go** and the Board shows when it will move to Ready.
The move happens after `dispatch.decision_wait_hours` on a device with Work or Refine on.
Your comment, edit or move during the wait cancels the scheduled move.
A Refinement that needs your decision asks a [Question](../tasks.md#questions) and leaves the Task in Backlog ([ADR 0257](../adr/0257-a-refinement-that-finds-a-task-complete-moves-it-to-ready-unless-the-person-objects.md)).
