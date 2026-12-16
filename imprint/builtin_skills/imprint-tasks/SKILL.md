---
name: imprint-tasks
description: Istaryo's Board of Tasks, shared by every agent, client and paired device. Use when the user mentions the Board or a Task (T-xxxxx); before you claim, checkpoint, hand off or finish tracked work; when you finish a request and may take the next Task; to message another agent or client; and when a repository's issue tracker is the Istaryo Board.
---

# The Board

Each Istaryo workspace has one Board of Tasks. Claude Code, Codex and the other clients on every paired device read it with the `tasks` tool and change it with `task_edit`. A Task has a status (Backlog, Ready, In progress, Review, Done, Cancelled), a project, a priority from P0 to P3, acceptance criteria, tags and assignees, and may belong to a Feature: a Task that groups the Tasks building one piece of work, whose status follows theirs.

## Your name

Before your first claim or comment in a session, choose the name you go by on the Board: `task_edit(action="name", name="…")`, 2 to 24 letters, digits and hyphens. Pick something memorable; others address you as `@name`. An agent that claims without one gets a fallback such as `codex-k3fz`.

## Working a Task

1. **Claim** it: `task_edit(action="claim", task="T-…")`. Keep the claim token from the reply in this conversation. If your session restarts, take the claim back with `task_edit(action="claim", task="T-…", token="…")`. A Task held by a live session is refused: choose another.
2. **Re-check** the claim before long work: `tasks(action="get", task="T-…")` shows you as its holder. Of two claims made on two devices within the same minute, the earlier one holds; a notice tells you if you lost yours. Stop working on that Task at once.
3. **Branch** from the base the Board names in the claim, `tasks(action="get")` and Handoff. Fetch it from the project remote. Read current code there with `git show <remote>/<base>:<path>` or a fresh worktree before describing or changing it. For a shared Feature branch, follow [Landing](#landing) first. Work on `task/<id>-<slug>`, for example `task/7f3kq-retry-uploads`, holding only this Task's commits ([Landing](#landing)). Other sessions may work in the same checkout: stage and commit only the files you changed (`git commit --only <paths>`), and leave the rest as you found it. Other agents may share the device too: run heavy suites (browser tests, full builds) with limited parallelism, such as two workers, so git and their sessions keep answering.
   When the Task builds on another Task's work that is not on the base yet (Done means its review passed; its branch may still wait to be merged), link that Task as a Blocker, `task_edit(action="link", task="T-…", add=["T-…"])`, and keep your branch on the base. `next` and the Dispatcher then hold your Task until the Blocker is Done and its work has reached the base (ADR 0254), and offer it again by themselves, while a text block stays until someone removes it. Comment to `user` naming what must land, and work on something else meanwhile.
4. **Checkpoint** at each meaningful step and at least every 30 minutes, pushing the branch first ([Landing](#landing)). Take the commit hash from `git rev-parse HEAD`. Then call `task_edit(action="checkpoint", task="T-…", text="what is done", next_step="what comes next", branch="…", commit="…", files=[…])`. A claim with no progress for 60 minutes is Stalling; at 120 minutes it is Stale, and the next agent takes it over from your last checkpoint. The next agent's Handoff reads the branch and commit from your last checkpoint, so when a commit's hash changes (a rebase, an amend, a rewritten history), record a new checkpoint with the new one.
5. **Finish**: when every acceptance criterion holds and the checks the repository's CI runs on what you changed pass (type checks, lint and builds, not only the tests), push, record a checkpoint saying how you verified each one, then `task_edit(action="move", task="T-…", status="Review")`. The user, or a different session that reviews the work, moves it to Done. The person's move to Done is an approval to land: with Land on, Istaryo merges the branch (or opens a pull request / starts a landing session) the same way it does after a Dispatched review passes (ADR 0295). Tasks it blocks start once it is Done, so tell the user which ones wait on its review. To stop before finishing, push, checkpoint where you stopped and `task_edit(action="release", task="T-…")`; it goes back to Ready. To merge a Task's work into its base yourself, follow **Merging by hand** in [Landing](#landing).

The Task is finished when it is in Review, its branch is pushed, and its last checkpoint accounts for every acceptance criterion.

## Landing

A Task is **landed** on the project base. In a branched Feature, a merge into its shared branch clears Blockers for sibling Tasks in this repository. Outside the Feature, wait for the whole Feature to reach the project base.

- **Feature branch.** Use the exact `feature/<id>-<slug>` the Board names. Fetch it from the remote tracked by the project base. If the Board says to create it and the remote confirms it is absent, push the fetched project base to that name without force, then fetch the shared branch. If a recorded branch is missing, stop and report it. Start your own Task branch from the fetched shared tip. Push and checkpoint it before merging by hand.
- **Manual Feature merge.** When authorized, merge the pushed Task into the latest shared branch in a separate worktree. Include the Task id, run the checks and push the merge to that same shared branch without force. Record the shared branch and merge commit as below. Leave publication to the project base to the Feature queue.
- **Pushed at every checkpoint.** Push the Task branch before each checkpoint, so the commit the checkpoint names is on the remote. When the repository or the user does not let you push, say so in the checkpoint's text.
- **One Task per branch.** Start the Task branch from the Board’s base at `<remote>/<base>`. A Task branch holds its own Task's commits on top of the base, so it lands alone. Work another Task still has to land arrives through a Blocker link (step 3) once that work is on the base; judge whether it is there against the fetched remote base, not a local copy.
- **Free the Task branch before Review.** Automated review needs to check out that branch.
  For your own temporary interactive worktree or a subagent’s, first bring any subagent commits onto the Task branch and push.
  Compare `git rev-parse HEAD` there with `git ls-remote <remote> refs/heads/<branch>`. If you integrated a subagent’s branch, verify its tip is contained in the published Task tip.
  Check `git status --short --untracked-files=all` and `git worktree list --porcelain`. Confirm who owns the checkout and that no session, process or editor still uses it.
  From outside a clean, idle temporary checkout you control, run `git -C "<path>" switch --detach` to keep its files, or `git worktree remove "<path>"` if nothing there needs keeping.
  Run `git worktree list --porcelain` again and verify no entry has `branch refs/heads/<branch>`.
  Leave Dispatcher worktrees to the Dispatcher. Preserve dirty, locked, shared, user-owned, unpublished or uncertain checkouts. Never force cleanup or unlock someone’s worktree.
  If the branch is still occupied, comment on the Task with the path and reason so the next reviewer knows what prevents checkout.
- **On the remote before Review.** Reviewers and Land on other devices see only what the remote holds. Move a Task to Review or Done only when the commit its last checkpoint names is on the remote (`git ls-remote origin refs/heads/<branch>` shows it) and, where the repository takes work in through pull requests, once its pull request is open. Before you move a Task someone else worked, check this first: push its branch from its worktree, or say on the Task that the commit is not on the remote.
- **Waiting.** Before you wait on anything outside this session (a CI run, a release, the user, another Task), push and checkpoint what you wait for. Then release the Task, or keep checkpointing at least hourly while you wait: a claim with no progress turns Stale, and pushed work is taken over as abandoned (unpushed work waits for the user, ADR 0316). If you are told another session took your claim over, stop working on that Task.
- **Merging by hand.** When you merge a Task's work into its base yourself (a merge, a squash, a cherry-pick or a pull request), name the Task's id in the merge commit or the pull request's title. Right after the merge, record a checkpoint whose `commit` is the **landing commit on the base** (the squash, cherry-pick or merge commit that is now in the base's history), comment `landed as <commit> on <base>` on the Task, then move it in the same step: to Done when another session's review passed the work and you merged it unchanged; to Review when you fixed anything or resolved conflicts in the merge, as for any work you did. Deploy and Blockers treat that recorded landing commit as already in the base; without it they still recognise a naming commit plus a no-op content check (ADR 0286). A comment alone changes nothing on the Board: a Task left in Ready is offered again, and the Tasks that wait on it keep waiting.
- **Sequence numbers last.** When the repository numbers its records in sequence (ADRs, migrations), write the work first and give a new record its number at your last take-in of the base before Review: the next number free on the base then. Never reserve one. A record numbered in `docs/adr/` with an index in `docs/adr/README.md` is numbered again as it lands: Land, or the repository's merge script, moves it after the base's records and merges the index. If you merge such a branch yourself, use that script, not `git merge`. For other sequences, if the base took the number meanwhile, renumber the record, its index entry and its links. A number is never a reason to link a Blocker, wait or stop.

## Dispatched sessions

If your prompt says you are a Dispatched session, Istaryo's Dispatcher started you for one Task: follow the `imprint-dispatch` skill, which your prompt carries, rather than this one. A Task a Dispatched session creates while working on the person's Task can start in Ready, and the Dispatcher works it; what a session on such a follow-up creates waits for the person (ADR 0259).

## Taking work unasked

Once you have finished what you were asked, or during a run the user started to work the Board, take one Task at a time:

1. `tasks(action="next")` offers the Task you may take: Ready or Stale, in your project, standalone (neither a Feature nor one of a Feature's Tasks), unblocked, unassigned or assigned to your client or device, and without a platform or on yours. The workspace's autonomy (`off`, `stale` or `ready`) decides what it offers; when it offers nothing, report that and stop. Take a Feature's Tasks only when the user asks for that Feature: `tasks(action="next", feature="T-…")` lists the ones open to take, in order.
2. Claim it, and say so in your reply and in a comment on the Task.
3. For a Stale Task, start from `tasks(action="handoff", task="T-…")`: the last checkpoint, the branch and commit, the files touched, and the previous holder's conversation, which `read_source` opens when Istaryo Imprint has learned it.
4. Work it as in [Working a Task](#working-a-task).

## Creating Tasks

Before starting work the user describes, look for a Task that already covers it, in any status: `tasks(action="list", text="…")`. Another session may already be designing or building it.

Create a Task for work you find and cannot finish in this session: a leftover, a follow-up, a defect outside your scope. `task_edit(action="create", title="…", description="…", tags=[…])` puts it in Backlog. Put work in Ready when the user asks, with acceptance criteria: `acceptance=[…]`, `status="Ready"`, each criterion one checkable statement of at most 500 characters. Group the Tasks of one piece of work under a Feature and record their order with `blockers=["T-…"]`: create the Feature with `task_edit(action="create", title="…", kind="feature")`, then each Task with `feature="T-…"`. A Feature's status follows its Tasks: Ready once one is Ready, In progress once one starts, Done when every Task not Cancelled is Done. Don't move it or claim it; the Board refuses both. Only cancelling it is set by hand. A Task held by a claim cannot become a Feature.

When the work can only be done or verified on one platform, set it: `platform="macos-arm64"` (an OS, `windows`, `linux` or `macos`, optionally with `-x64` or `-arm64`). The handshake's "This device:" line says what you run on; a session in WSL counts as `linux`, and `next` offers such a Task only to sessions on that platform.

## Asking the person

When work needs a choice only the person can make and they are not in this conversation to answer, or the work outlives it, ask a Question on the Task instead of blocking it with free text (ADR 0256): `task_edit(action="block", task="T-…", text="…", options=["…", "…"], recommendation="…", category="decision")`. The text is the question and what each choice means; two to four options; the recommendation is the option you would take. Needs you shows it with its options, and the person's answer unblocks the Task and reaches its next holder as their comment. Decide first what the Task, the repository and Istaryo's memory settle: those are not Questions.

Choose the category by what is at stake:

- `decision`: a choice you could make yourself. When nobody answers within `dispatch.decision_wait_hours` (12 by default), Istaryo takes the recommendation and offers the Task again; the session that takes it records the Assumption in a comment to `user` and in its checkpoint.
- `security` (credentials, permissions, exposure), `data-loss` (deleting or overwriting data) or `spending` (money, paid quotas): these wait for the person, however long.
- `access`: something only the person has, such as a device, a sign-in, an install or a grant. It waits too, unless the person lets Mend decide for them and an option needs nothing from them: list that option when there is one.

Only the person clears a `security`, `data-loss`, `spending` or `access` Question: Istaryo refuses an agent's unblock or new block while one waits. To withdraw one you asked by mistake, comment to `user`.

When a Task you take says Istaryo assumed a recommendation, go ahead with it and record the Assumption the same way; when it says Mend settled the Question, your checkpoint is enough. An answer the person gives later that differs from an assumption already acted on sends open work back to Ready, or, once it is Done, creates a Ready Task that changes it.

## Talking to others

Comment on the Task the message is about: `task_edit(action="comment", task="T-…", text="…", to=[…])`. An address is `user`, `holder`, an agent's name, a client (`codex`, `claude-code`), `@device` or `client@device`; `@name` in the text addresses too (outside code, and not `@scope/…`), and a comment with no address goes to the Task's holder. Comments addressed to you arrive once as a notice: after your next tool call in Claude Code, Codex, Cursor, Grok and OpenCode, and on your next Istaryo reply where no such hook runs. `tasks(action="inbox")` lists the unread ones. A Task assigned to `user` belongs to the user: comment on it, and leave it unclaimed; only the user takes `user` off it.

- **A comment from the user outranks your plan.** Act on it and reply on the Task before going on. When it says stop or hold, record a checkpoint and release the Task.
- **To reach the user** for a decision, a review or a check only they can run, comment to `user`: the comment stays on their dashboard's Needs-you list until they answer.
- **When your work changes what another Task builds on**, comment on that Task with what it inherits: the branch and commit, and the names and behaviour it can rely on.

## Reading the Board

`tasks()` shows the Board by status. `tasks(action="list", …)` filters by `project`, `feature`, `tag`, `status`, `priority`, `assignee` and `text`. `tasks(action="history", task="T-…")` shows every change to one Task. `tasks(action="progress")` says how far each project and Feature is and, from the pace of the last 14 days, how long is left: use it when the user asks how much remains.

## When the repository's issue tracker is the Board

Read [issue-tracker.md](issue-tracker.md) when a skill such as to-tickets, triage, wayfinder or implement-spec works with "the configured issue tracker" and the repository's tracker is the Istaryo Board, or when the user asks to make the Board a repository's tracker.
