# Istaryo

Istaryo keeps a person's project knowledge, decisions and agent work in one local memory that every connected agent client and every paired device shares.

## Product and umbrellas

**Istaryo**:
The product: the app, the dashboard, the CLI and the MCP server as a whole.
_Avoid_: Imprint (for the product; that name is the memory umbrella), Hive Mind

**Imprint**:
Istaryo's memory umbrella: search and recall, ingest and learn, snapshots and restore, tagging, Organize, core memories, facts, URL ingest and the Capture extension.
The memory engine is **Istaryo Imprint** on first mention in a text, then Imprint.
_Avoid_: calling the whole product Imprint

**Echo**:
Istaryo's assistant umbrella: Chat, voice, "Hey Echo", Reminders, Recordings and transcription, and the orb.
_Avoid_: treating Echo as a separate product

**Forge**:
Istaryo's work umbrella: the Board and Tasks, the Dispatcher and its roles, the Agents page, hosted Cursor sessions, and skills and personas.
Formerly called Hive Mind.
_Avoid_: Hive Mind, treating Forge as a separate product

**Mesh**:
Istaryo's sync and sharing umbrella: pairing and sync, the live link, the relay, Artifacts, Public links, Presentations and Comments.
_Avoid_: treating Mesh as a separate product

**Core**:
Istaryo's runtime umbrella: local models and the GPU, the vector store, workspaces, redaction and the privacy filter, client connections, the queue and upkeep, install, updates and the CLI.
_Avoid_: treating Core as a separate product

## Language

### Where things live

**Workspace**:
An isolated set of memories, facts and Tasks; nothing in one workspace is visible from another.
_Avoid_: namespace, collection

**Project**:
A codebase or body of work under its canonical name, the same on every device.
_Avoid_: repo, folder

**Note**:
A document the person writes and edits in Istaryo, kept in their exact words and changed only by them; search and agents find its redacted copy.
_Avoid_: memory (what agents, files and conversations store; the *note journal* is the safety copy of those), document, page

**Client**:
An application an agent runs in and that connects to Istaryo, such as Claude Code, Codex or Cursor.
_Avoid_: harness, tool, app

**Agent session**:
One conversation of an agent in a Client, identified by the Client's own conversation id where the Client reports one, otherwise by its Istaryo server process.
_Avoid_: MCP session, process

**Agent name**:
The name an agent chooses for itself in an Agent session, shown wherever it acts and used to address it.
_Avoid_: nickname, handle, alias

### Tracking work

**Board**:
The Tasks of one workspace, laid out by Status; each workspace has exactly one.
_Avoid_: kanban, tracker, project board

**Task**:
One unit of work on a Board, belonging to one Project.
_Avoid_: issue, ticket, card, todo

**Status**:
Where a Task stands: **Backlog** (captured, not yet ready to start), **Ready** (described well enough for an agent to start), **In progress** (claimed and being worked on), **Review** (finished, waiting to be checked), **Done**, or **Cancelled**.
_Avoid_: column, state, stage

**Blocked**:
A mark that pauses work, review and landing for a Task and gives the reason. The Task keeps its Status.
_Avoid_: on hold, stuck

**Question**:
A Blocked mark that asks the person to choose between options and carries the asking agent's recommendation; a plain decision is taken as recommended if the person does not answer in time, while questions of security, data loss or spending always wait, and one of access waits unless Mend settles it with an option that needs nothing from the person.
_Avoid_: prompt, decision request, ask

**Assumption**:
An answer to a Question that work goes ahead with although the person did not give it: the recommendation once the wait is over, or the option Mend settled on. The person can still overturn it.
_Avoid_: default, guess

**Blocker**:
Another Task that must be Done before this one can start. If a Blocker in the same project names a commit in its latest Checkpoint, that commit must also be in this Task's base history.
_Avoid_: dependency, prerequisite

**Feature**:
A Task that groups the Tasks building one piece of work; its Tasks have no Tasks of their own.
_Avoid_: epic, parent, story, sub-issue, map

**Tag**:
A free-form word on a Task for grouping and filtering.
_Avoid_: label, category

**Assignee**:
Who a Task is meant for: the person, a Client, a device, or a Client on a device. A Task assigned to the person is never claimed by an agent.
_Avoid_: owner, holder, human task

### Working a Task

**Claim**:
An Agent session's hold on one Task while it works on it.
_Avoid_: lock, assignment, checkout

**Holder**:
The Agent session that holds a Task's Claim.
_Avoid_: owner, assignee, worker

**Claim token**:
The proof an Agent session keeps that a Claim is its own, so it can take the Claim back after a resume or restart.
_Avoid_: lock id, ticket

**Lease**:
How long a Claim lasts without renewal; a Claim whose Lease runs out is released.
_Avoid_: lock timeout, heartbeat

**Checkpoint**:
A progress record the Holder adds to its Task: what is done, what is next, and where the work is.
_Avoid_: status update, progress note

**Comment**:
A message on a Task from the person or an agent, optionally addressed to a Client, a device or the Holder.
_Avoid_: message, chat, note

**Stalling**:
A claimed Task whose Holder is alive but has shown no progress for a while; a warning, not yet a release.
_Avoid_: slow, idle, stuck

**Stale**:
A Task whose Claim was released because its Holder stopped renewing the Lease or stopped making progress for too long.
_Avoid_: abandoned, dead, orphaned

**Handoff**:
What the next agent starts from when it takes a Task over: the last Checkpoint, where the work is, and the previous Holder's conversation.
_Avoid_: brief, summary, context dump

**Takeover**:
Claiming a Stale Task and continuing it from its Handoff.
_Avoid_: hijack, steal, reassignment

### Dispatching

**Dispatcher**:
The part of Istaryo on one device that takes Board Tasks through the roles the person switches on for a workspace. Its flow for a Task is Work → Review → Land.
_Avoid_: loop agent, orchestrator, scheduler, runner

**Role** (of a Dispatcher):
One kind of work a device's Dispatcher takes on for a workspace. Refine prepares Backlog Tasks, Work takes Stale and Ready Tasks, Review checks finished work and judges hand-backs, Land brings reviewed work onto its base, and Mend diagnoses and frees work the flow has stopped moving.
_Avoid_: mode, job type, capability

**Mend**:
The Role whose Dispatched sessions diagnose why the flow has stopped moving a Task or a device, and free it where a repair is proven safe. When the person lets it decide for them, it also settles what waits for them but does not need them, and sends a Task that needs work to a Work session with what it found. It wakes on symptoms, on the person's request and, when it may decide, on what has waited for them a while, never on a schedule. It keeps running when the failure limit switches the other Roles off, and never switches them back on.
_Avoid_: medic, doctor, janitor, watchdog

**Symptom**:
A sign, checked by the Dispatcher without an agent, that the flow has stopped moving a Task or a device: a Task passed over for the same reason too long, failed runs in a row, a switch-off, Done work not landed, repeated deploy conflicts, or a failed CI run on the base. A symptom wakes Mend.
_Avoid_: alert, alarm, incident, stuck signal

**Mend log**:
One device's record of what Mend did there: each mending with its diagnosis, each repair Istaryo performed or refused, each decision made for the person or refused, each Task left with them and why, and the Tasks a mending filed. The Agents page's Mend tab shows it, and Needs you sums up each ended day of it in one Mend digest.
_Avoid_: mend history, audit log, report

**Dispatched session**:
An Agent session the Dispatcher started without the person to work, review or refine one Task.
_Avoid_: background agent, headless agent, worker, job

**Refinement**:
A Dispatched session that grooms one Backlog Task without acceptance criteria (criteria, description, priority, tags), reading a throwaway copy of the project, and leaves the Task in Backlog for the person; switched on as the Refine role, "Refine Backlog" on the Board.
_Avoid_: enhancement agent, grooming bot, triage

**Generation**:
How far a Task is from the person's own work: 0 for what the person or an interactive agent session created or moved to Ready, 1 for what a Dispatched session created or took out of Backlog while working a Generation 0 Task, 2 for what a session working a later Generation did; the Dispatcher takes Generations 0 and 1 only, and the person moving or editing a Task makes it 0.
_Avoid_: depth, level, lineage

**Rotation**:
The order in which a device's Dispatcher hands new work to the Clients allowed there, one after another.
_Avoid_: round robin, load balancing

**Istaryo clone**:
A Project's repository that a device's Dispatcher cloned because the device had no folder for the Project.
_Avoid_: mirror, managed checkout

### Skills

**Built-in skill**:
A skill that ships with an Istaryo release, read-only, the same on every device running that release.
_Avoid_: system skill, default skill, bundled skill

**Fork**:
The person's own editable copy of a Built-in skill, under the same name, which replaces the Built-in skill on every device.
_Avoid_: override, custom copy

### Artifacts

**Artifact**:
Something an agent made for the person to look at rather than to keep in a codebase, such as a page, document, diagram, deck or canvas.
It belongs to one Workspace and may belong to a Project.
_Avoid_: output, attachment, page (for the whole thing)

**Version**:
One immutable state of an Artifact; publishing or editing an Artifact adds a Version, and restoring an old one adds a copy of it as the newest.
_Avoid_: revision, snapshot, draft

**Kind**:
What an Artifact is and how it is shown: page, document, diagram, svg, image, code, demo, deck or canvas.
_Avoid_: type, format, mime type

**Deck**:
An Artifact made of HTML slides, each a top-level `<section>` with its own id, shown one at a time in a fixed 16:9 frame.
Optional speaker notes stay on the person's devices and are absent from Public links, Presentations and Demos.
_Avoid_: slideshow, presentation (a Presentation is live through a Public link), slides (for the Artifact as a whole)

**Canvas**:
An Artifact that arranges separate HTML screens and notes on a board, grouped into pages.
Links between screens let the person or a Visitor play the prototype.
Board notes are visible to Visitors.
A canvas Presentation is live only.
_Avoid_: board (the Board holds Tasks; a canvas's board is only its layout), whiteboard, mockup (for the Artifact as a whole)

**Public link**:
An address anyone can open, for a limited time, that shows one Version of an Artifact outside the person's devices.
_Avoid_: share link, share code, permalink

**Viewer**:
The browser application that opens a Public link and shows its Version to a Visitor.
The person chooses whether an independent host or the relay supplies it.

**Visitor**:
Someone who opens a Public link, with or without Istaryo; Istaryo knows a Visitor only by the display name they type, if any.
_Avoid_: viewer (the application that shows a link), guest, user

**Comment**:
A remark pinned to a spot in a Version, or to the whole Artifact, by the person or by a Visitor through a Public link, kept with the Artifact until it is resolved.
_Avoid_: note (a Version's note says what changed), feedback item, annotation

**Presentation**:
A time during which the person drives a Public link's Version from their dashboard and the link's Visitors follow what they do in it, live.
_Avoid_: demo link, screen share, session, presenter mode

**Demo**:
A saved Presentation that replays: what the person did in the Version, with its Annotations and Chapters, kept as an Artifact of its own.
_Avoid_: recording, session, replay

**Annotation**:
A mark the person adds to the page during a Presentation, such as a callout, highlight or arrow, which its Visitors see and its Demo keeps.
_Avoid_: note, drawing

**Chapter**:
A titled moment in a Presentation that its Demo can jump to.
_Avoid_: bookmark, marker
