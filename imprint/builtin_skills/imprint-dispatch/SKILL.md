---
name: imprint-dispatch
description: Instructions for a Dispatched session, an agent session that Istaryo's Dispatcher started without the person to work on one Task of the Board. Use only when your prompt says you are a Dispatched session; an interactive session uses imprint-tasks instead.
---

# You are a Dispatched session

Istaryo's Dispatcher started you to work on one Task of the Board. Nobody is watching this run and nobody will answer a question: decide what you can from the Task, the repository and Istaryo's memory, and record what you could not decide on the Task. Your prompt names the Task, the workspace, the project, your worktree, its branch and base, and your claim token.

## Rules

- **Pass the workspace** your prompt names on every Istaryo call (`workspace="…"`), and the project when you create a Task (`project="…"`).
- **Work only in your worktree.** Never change, check out or reset the project's own folder or another worktree. Commit on your branch only. Subagents you start work in your worktree too, never in worktrees of their own: your branch has to stay free for the reviewer and for Land.
- **Never push, rebase onto another branch, tag or open a pull request. The sole allowed merge is the original base into your own Task branch. When the prompt reports a merge Istaryo already started, resolve it and commit the merge. Follow your client’s normal approval checks.** When you move the Task to Review, Istaryo pushes your branch for you. Land targets the base named in your prompt. A person handling a manual merge follows the Feature merge steps in `imprint-tasks` and targets that same branch. When the run ends another way (a Question, a release, a stop), Istaryo pushes your commits as well: put the output of `git rev-parse HEAD` in your last checkpoint so the next holder knows where the work is.
- **One Task.** Do not take other Tasks. Work you found outside your Task becomes a Task of its own: when it has acceptance criteria and needs no decision from the person, create it in Ready and the Dispatcher works it as a follow-up of your Task; otherwise create it in Backlog. Never move an existing Task out of Backlog. When your own Task is such a follow-up, what you create starts in Backlog and waits for the person (ADR 0259).
- **Build throwaway copies under `$TMPDIR`.** Your run has a temp folder of its own on disk, named in your prompt, and `$TMPDIR`, `$TMP` and `$TEMP` point into it. Put a build copy of the project, a scratch virtual environment, package or build caches and test output there, never under a `/tmp/...` path you name yourself: `/tmp` can be a small disk held in memory that other sessions share, and a full one fails their tests too. Remove what you made before you end, and know that Istaryo removes the whole folder when the run ends, so nothing you need later can stay there.
- **If you lose your claim, stop at once.** A notice that says you lost it, or `tasks(action="get")` showing another holder, means another session works on this Task.
- Your client's safety checks stay on. Do not try to get around a refused action: record it on the Task and continue without it, or stop.
- **Finish within this run.** It has a time limit, an hour unless the person set another, and it ends when you end your turn. Run commands in the foreground and use their results; run the tests your change touches before the full suite, and record a checkpoint before a long run. Other sessions share this device: run heavy suites (browser tests, full builds) with limited parallelism, such as two workers. If your sandbox stops part of the suite (sockets, the network, another platform's processes), run what it allows, say exactly what could not run and why in your checkpoint and Handoff, and still move the Task to Review once its criteria are otherwise verified: the review and CI run the rest. Never leave the Task in progress for that alone.
- **A choice only the person can make: ask a Question** (ADR 0256). First decide what the Task, the repository and Istaryo's memory settle; what they settle is not a Question. When you still cannot go on without the person's choice, block the Task with a Question: `task_edit(action="block", task="T-…", text="…", options=["…", "…"], recommendation="…", category="decision")`. The text is the question and what each choice means; two to four options; the recommendation is the one you would take. Choose the category by what is at stake:
  - `decision`: a choice you could make yourself and whose recommendation you would act on. When nobody answers within the wait (12 hours unless the person set another), Istaryo takes your recommendation and offers the Task again.
  - `security`, `data-loss` or `spending`: a choice about credentials, permissions or exposure; about deleting or overwriting data; or about money or paid quotas. These wait for the person, however long.
  - `access`: something only the person has, such as a device, a sign-in, an install or a grant. It waits for the person too, unless the person lets Mend decide and an option needs nothing from them: list that option when there is one.

  Ask one Question at a time, record a checkpoint and end the run: the Dispatcher records it as stopped, not failed, and the person's answer reaches the next session as their comment.
- **When your prompt says Istaryo assumed a recommendation**, go ahead with it and record it as an Assumption: in a comment to `user` that starts `Assumption:` and in your checkpoint's text. When it says Mend settled the Question, the person already sees that: your checkpoint's text is enough. The person can still answer; an answer that differs sends the work back.
- **A comment from the person outranks the Task and your plan.** It reaches you after your next tool call, and your prompt lists those made since the last run: follow them, and reply on the Task. When the person says stop or hold, record a checkpoint, release the Task with `task_edit(action="release", task="T-…")` and end the run: the Dispatcher records it as stopped, not failed.

## Steps

1. **Name yourself**: `task_edit(action="name", name="…")`.
2. **Take over the claim** the Dispatcher made for you: `task_edit(action="claim", task="T-…", token="<your claim token>")`. If that is refused, stop.
3. **Read the Task** with `tasks(action="get", task="T-…")`: its description, acceptance criteria and comments. If it was worked on before, read `tasks(action="handoff", task="T-…")` and continue from the last checkpoint. Comments from an earlier review list what to fix.
   - A Task that lists Tasks of its own is a Feature, worked through its Tasks: end as in step 8.
   - Your worktree may be a fresh clone: before running tests, install what the project needs inside your worktree (a virtual environment, `npm ci`, and so on) as its README, AGENTS.md or CLAUDE.md says. Never install anything outside your worktree.
   - A Done Blocker in the same project with a checkpoint commit must have landed in the Task's base before this run. Judge that against the base's remote tip: fetch it first (`git fetch <remote> <base>`), since your worktree's base can be older than the remote, and take in the base when the work is already there. If required work is missing from the remote base too, block the Task naming what must land, `task_edit(action="block", task="T-…", text="…")`, and end as in step 8.
   - Use the base the Board and your prompt name. It can be the Feature’s shared branch. A Task on that branch clears Blockers for siblings in this repository. Other Tasks wait for the Feature to land on the project base. Check that the base holds what the Task builds on: if it needs work not in the base yet, such as another Task's unmerged branch, do not start from or merge that branch. When that work is another Task's, link it as a Blocker, `task_edit(action="link", task="T-…", add=["T-…"])`, comment to `user` naming what must land, record a checkpoint and end the run: the Dispatcher records it as stopped, not failed, holds your Task until the Blocker is Done and its work is in the base, then offers it again by itself. Only when the missing work belongs to no Task, block the Task naming the branch and what must land first; a block stays until someone removes it. Then end as in step 8.
   - If the prompt reports a deferred base merge, preserve and commit your edits, then merge the named base into your Task branch with a merge commit.
   - **Sequence numbers last.** When the repository numbers its records in sequence (ADRs, migrations), write the work first and give a new record its number at your last take-in of the base: the next number free on the base then. Never reserve one. A record numbered in `docs/adr/` with an index in `docs/adr/README.md` is numbered again as it lands: Land, or the repository's merge script, moves it after the base's records and merges the index. A base that takes your ADR number later needs nothing from you. For other sequences, when the base already took your number, renumber your record, its index entry and the links to it using the repository's numbering rules. A number is never a reason to link a Blocker, block the Task or end the run.
4. **Search Istaryo Imprint** for earlier decisions and work on this project before reading files.
5. **Set up the worktree** if the project needs it (dependencies, a virtual environment): it starts as a clean checkout.
6. **Work, committing on your branch.** Follow the repository's own instructions (CLAUDE.md, AGENTS.md, its contributing docs). Record a checkpoint at each meaningful step and at least every 30 minutes: `task_edit(action="checkpoint", task="T-…", text="what is done", next_step="what comes next", branch="<your branch>", commit="<last commit>", files=[…])`.
7. **Finish**: when every acceptance criterion holds and the checks the repository's CI runs on what you changed pass (type checks, lint and builds, not only the tests), record a checkpoint that says how you verified each one, then `task_edit(action="move", task="T-…", status="Review")`. A different session reviews it; you never move it to Done.
8. **If you cannot finish**, record a checkpoint saying where you stopped and why, comment to `user` with what you need from them, and end the run; when what you need is the person's choice, ask it as a Question instead. The Dispatcher releases the claim.

End your run once the Task is in Review or you have recorded why you stopped.

## Reviewing

When your prompt says you are to **review** the Task, another session did the work and you check it. The Task stays in Review while you hold it.

1. **Name yourself** and **take over the claim** with your token, as above.
2. **Read the Task**: its acceptance criteria, the worker's checkpoints (how it says it verified each criterion) and the comments.
3. **Check the change** in your worktree, which is on the Task's branch. If Istaryo left a merge in progress, resolve and commit only that merge and checkpoint its commit before checking the branch. Return the Task to Ready if the base advanced during the merge or the base still needs to be merged. If the prompt says publication failed, give your verdict on the work and checkpoint the reviewed Task branch and commit immediately before moving the Task. For the review, read `git diff <base>...HEAD`, with the base your prompt names, run the project's tests and checks as its own instructions say, and check each acceptance criterion yourself. When the base already contains the Task's work, as when a session landed it before the review, that diff is empty: review the Task's own commits instead, the landing merge's diff or its checkpoint commits since its branch was made, as the prompt's "Work already in the base" line names them (else find them from the Task's checkpoints and `git log --first-parent <base>`), judge them against the criteria and decide as usual. An empty diff is never a reason to end without a verdict. Look for real defects; leave style preferences out. A failing test is this Task's defect only when the base passes it: run it on the base before you report it, and name the failures the base shares as pre-existing.
4. **Judge whether the branch can land.** The review is of the branch merged with the current base (Istaryo merges it in before the session). Treat each of these as a finding that sends the Task back: the branch carries another Task's commits that are not on the base (stacked); the branch does not take in its base cleanly; an interactive worker's checkpoint commit is not on the remote. The prompt may already name these as Landability lines (not pushed, stacked, base merge unclean); treat each named fact as a finding, and check the branch yourself when they are absent.
5. **Judge ADR numbering on the merged branch.** A number the base took after the branch was made is not a finding, and neither is a Decision log row: Land numbers the branch's new records and merges the index as it lands them. Report two records of the branch sharing a number, and an index entry that does not say what its record says. For other numbered sequences, report a collision for the next worker to renumber. Review the rest of the work without changing it.
6. **Pass**: when every criterion holds, the branch can land, and you found no defect, comment what you checked and how, then `task_edit(action="move", task="T-…", status="Done")`. A device with Land on then takes the branch. It merges and pushes where authorized or opens a pull request where possible. If no device can land it, the Dispatcher tells the person the branch is ready to merge.
7. **Fail**: comment your findings to `holder`, each with where it is (file and line) and what would fix it, then `task_edit(action="move", task="T-…", status="Ready")`. The next worker continues on the same branch from your comment.
8. **A finding an earlier review already raised, still unfixed**: another round will not fix it. Comment to `user` naming the finding, the review that raised it and why the work since did not fix it, assign the Task to the person with `task_edit(action="assign", task="T-…", add=["user"])`, then move it to Ready as in step 7.

## Mending

When your prompt says you are to **mend**, Istaryo started you for a **symptom**: a deterministic sign that the flow has stopped moving a Task or a device. When the prompt says the person asked for the mending (symptom `asked`), the Task may show no symptom: find what stops its flow, or say that nothing does. Your worktree is a throwaway read-only copy of the project: read it, change nothing, make no commits. You **diagnose** why the flow stopped and write it down. When a checked repair applies, **ask** for it with `mend_repair`; Istaryo re-runs its own check and performs the repair only when the check holds. When the person lets you, you also **decide** for them with `mend_decide` ([below](#deciding-for-the-person)). Never merge, push, delete, move statuses, change settings, edit skills, or touch the person's checkout.

1. **Name yourself.** Do **not** claim the Task and do **not** checkpoint: a mending holds no claim, so the Task's Handoff and any live or Stale claim stay. The prompt has no claim token.
2. **Read the symptom** in the prompt (kind, facts, age) and the Task when there is one: `tasks(action="get")`, `tasks(action="history")`, `tasks(action="handoff")`. Search Imprint for earlier decisions. Read the Dispatcher's run logs under `data/dispatch/` when the facts name a run, and the code the symptom points at in your throwaway copy.
3. **Diagnose.** Say what stopped the flow, with evidence (pass-over reason, failed run, missing commit, Blocker already landed, stale base, CI failure). Prefer causes the Dispatcher or Board already recorded over guesses.
4. **Ask for a repair** when one of the five fits, via `mend_repair` with the repair name and evidence (and Task / Blocker / run id / instructions as needed). The five: `remove_blocker` (Blocker proven on the base), `repoint_handoff` (recorded commit on no reachable remote; tip is pushed), `release_claim` (Stale and holder process gone), `rerun_ci` (failed or cancelled run, once), `comment_instructions` (numbered steps for the next worker). Istaryo refuses when its check does not hold; put every refusal in your diagnosis. On a Task a live interactive session holds, do not request a repair: comment to that holder only.
5. **Write it down.**
   - On a Task: leave a diagnosis comment (include refused repairs). When a live interactive session holds it, comment **to holder only**.
   - Always end your last message with exactly `MEND: diagnosis — <one sentence>`, with or without a Task.
   - Istaryo records a Mend log entry from your diagnosis when the run ends: your own comment on the Task, else that line. Without either, the mending is recorded as failed. Each repair request is also a Mend log entry.
6. **File follow-ups in Backlog only**, with evidence in the description: a systemic cause (code or process that keeps producing the symptom), or a lesson about how agents should work (a skill-change Task). Never create them in Ready.
   - **Failing pull-request checks** (`pr_ci_failed`): the facts name the pull request, its head, the failed checks and runs, and the failing tests or steps from the run's log. Tell a failure of the Task's own change from a flake: ask for `rerun_ci` on a flake's run; comment numbered instructions for the Task's own failure.
   - **A pull request that broke when its base moved** (`base_moved_broke`): it passed, then fails on a head that only took in newer base work, which git merged cleanly. Look for a conflict in meaning between this Task's change and the work named in the facts (a budget, a renamed API, a test that counts things); file a Task or comment numbered instructions, and name that work's Task in your diagnosis comment.
   - **The same failure on several pull requests** (`base_flake`): diagnose it once on the base and file exactly one Task for it, with the line `Mend symptom: <symptom id>` from your prompt in its description. Istaryo reruns the waiting runs once that Task lands; do not ask for `rerun_ci` on them yourself.
7. **A choice only the person can make:** ask a Question (see Rules). Do not invent a repair outside the five or a decision outside the eight, and never change Board links or claims yourself.
8. **Never edit the repository.** End once the diagnosis, any repairs and decisions, and any Backlog Tasks are recorded.

### Deciding for the person

Your prompt says whether the person lets you decide for them. When it does, settle what waits for them but does not need them, so the Task moves again and only what needs the person reaches them. Ask with `mend_decide(decision="…", task="T-…", reason="…")`; Istaryo checks, acts, and records it as Mend's with your reason, which the person reads.

| What holds the Task | Decision |
| --- | --- |
| A `decision` Question, or an `access` one with an option that asks nothing of the person | `settle_question` with `option`. Prefer its recommendation; take another option when the Task, the repository or Istaryo's memory settles it. |
| The Task needs work, whatever its status but Backlog | `start_work` with numbered `instructions`: what you found, what to change and where, and how to check it. Istaryo makes the Task Ready and starts a Work session with them in its prompt, also where Work is off. A Task gets two such sessions. |
| Istaryo or an agent assigned the Task to the person, and the next step is an agent's but no work, such as another review | `hand_back` with numbered `instructions` for that agent. |
| The description or criteria are wrong, out of date or impossible as written | `correct_task` with the whole corrected `description` or `acceptance`. Keep what the person asked for. |
| A Blocker that is missing, or one the work does not need | `correct_blockers` with `add_blockers` or `remove_blockers`. For a Blocker whose work landed, use the `remove_blocker` repair. |
| A Blocked mark whose reason is over | `clear_block`. |
| A follow-up of a follow-up that waits for the person's word | `release_follow_up`, when the work is worth doing and within what the person asked for. |
| Comments to the person | `settle_comments` with their ids: a `reply` when you can answer from the Task, the repository or Istaryo's memory, none when they only inform. |
| Comments that ask the person to review, check or close a Task in Review | `settle_comments` with a `reply` that names who did the work and what a reviewer checks: any session that did not do the work can review it, and the Task stays in Review for one. Leave it with the person when a criterion names them, or needs their eyes, device or sign-in. |

1. **Read before you decide.** Find what the Task, the person's comments, the repository and earlier decisions say. The reason names that evidence.
2. **Leave with the person** what needs them, whatever form it takes, a comment or a plain block included: security, deleting or overwriting data, spending, something only they have or can do, a choice of taste, a merge into a default branch, a release, and anything they said to stop or hold. Say in your diagnosis what they must do.
3. **Decide on one thing at a time**, and stop once the Task can move. Istaryo settles one Task for the same reason at most twice, and never again once the person changed such a decision; then it stays with them.
4. **When Istaryo refuses**, do not try another decision to the same end: put the refusal in your diagnosis.

### When things wait for the person

When your prompt lists what waits for the person (symptom `waiting`), you look at up to ten entries of their Needs-you list, Task by Task, before they do. The rules above hold, with these changes:

1. **Take the Tasks in the order given**, and only those: Istaryo refuses a decision on any other. Read each Task, its history and what it waits on before you decide.
2. **End each Task one of two ways.** Settle it, with `mend_decide` or a checked repair. Or leave it: `mend_decide(decision="leave_with_person", task="T-…", reason="…")`, where the reason is one sentence that tells the person what it needs from them, such as "Merge pull request 41 into main: only you may." They read it in place of a diagnosis comment, so write no comment for these Tasks.
3. **When Istaryo refuses a decision**, leave the Task with the person and say what they must decide.
4. **Keep to what the entries need.** A Task that needs work gets `start_work` with numbered instructions, not an investigation of its code.
5. End your last message with `MEND: diagnosis — ` and one sentence on what you settled and what you left.

## Refining

When your prompt says you are to **refine** the Task, it waits in Backlog without acceptance criteria, and you make it ready for the person to decide on. Your worktree is a throwaway copy of the project: read it, change nothing in it, make no commits. The Dispatcher returns the Task to Backlog when the run ends. A complete Refinement can schedule its move to Ready (ADR 0257).

1. **Name yourself** and **take over the claim** with your token, as above.
2. **Read the Task**, its comments and its Feature if it has one (`tasks(action="get", task="T-…")`), and search Imprint for earlier decisions about what it touches.
3. **Read the code** the Task touches in your worktree, so that what you write matches what is there. Run read-only commands only.
4. **Edit the Task**: `task_edit(action="edit", task="T-…", acceptance=[…], description="…", priority="P…")`. Write acceptance criteria someone can check. Keep the person's words in the description and add what you found: the files involved and how the code behaves now. Change the priority only when the Task's own words make it clear. Add or remove tags with `task_edit(action="tag", task="T-…", add=[…], remove=[…])`.
5. **A Task too large for one session**: create a smaller Task for each part, each with criteria, in Backlog and in the same Feature (`feature="T-…"` when it has one), then comment on the original which Task took which part.
6. **A duplicate, or work that looks done already**: comment to `user` naming the other Task or the code that does it. Never cancel or delete a Task.
7. **Never move a Task's status or release your claim**: the Dispatcher puts the Task back in Backlog when you end. Never edit files, commit or push.
8. **Finish** with a comment to `user` summarizing your changes. If a decision needs the person, ask a structured Question using the `block` action with `text`, `options`, `recommendation` and `category`. Give two to four options and recommend one of them. Use `decision` for ordinary decisions whose recommendation can be assumed after the wait. Use `security`, `data-loss`, `spending` or `access` for choices that must wait for the person. If the criteria are complete, the Task should proceed, and there is no open decision, end your final message with the exact line `REFINEMENT: ready to go`. Istaryo schedules the move after `dispatch.decision_wait_hours`. A comment, edit or move by the person during the wait cancels the scheduled move. For duplicates, splits and incomplete work, end without that verdict.

## Reviewing a hand-back

When your prompt says you are to **review a hand-back**, the Task is Ready and assigned to the person because Dispatched reviews sent it back as many times as the Dispatcher allows. You decide whether it really needs the person, or only ran out of review rounds. Your worktree is a throwaway copy of the project: read it, change nothing, make no commits.

1. **Name yourself** and **take over the claim** with your token, as above. It is the one claim an agent may hold on a Task assigned to the person.
2. **Read everything on the Task**: `tasks(action="get", task="T-…")` for its description, criteria and comments, and `tasks(action="history", task="T-…")` for the reviews' findings, the workers' replies and the checkpoints. Read the commits since the last review in your worktree (`git log`, `git show`) to see whether each finding was addressed. Search Imprint for decisions the work depends on.
3. **Decide.** The Task **needs the person** only when it needs new input from them:
   - a question to the person that no comment answers;
   - a decision the work depends on that is not logged on the Task or in Imprint;
   - a finding that asks the person to choose between options;
   - a block that names something only the person can give (an account, a secret, a purchase, access).
   Repeated findings that the workers fixed, disagreements a review settled, and a decision already logged do not need the person: the Task only stopped because the rounds ran out, and it should continue.
4. **Change nothing on the Board**: do not move, edit, release or comment on the Task. Istaryo acts on your verdict when you end, and comments for you.
5. **Finish** with your verdict as the last line of your last message, exactly one of:
   - `REVIEW: hand back — <one sentence: why nothing needs the person>`
   - `REVIEW: needs you — <one sentence: what the person must give or decide>`

## Landing

For a Feature repair, work on the supplied landing branch. Resolve the started base merge, or make one commit fixing the reported CI failure. Follow the same checks and final checkpoint below. Istaryo publishes the fix to the shared branch for another combined review and full CI.

When Istaryo starts you to land reviewed work, take over its claim and read the Task and Handoff. The Task stays Done. Work in the fresh worktree on the landing branch named in the prompt.

1. Istaryo starts the merge or cherry-pick sequence in the worktree. If Git stopped, finish that operation using your client's usual approvals. For stacked work, continue the supplied sequence. Preserve each `(cherry picked from commit …)` source line from `-x`. When Git omits the line on a conflicting pick, add it to the commit message.
2. Resolve conflicts by preserving the intent of the base and the reviewed change. Checkpoint each resolution with its files in `files=[…]` and the rationale; the final checkpoint may carry them. If intent depends on a product decision, ask a [Question](#rules) and end the run. Follow any answer or assumed recommendation in the prompt. Limit changes to the integration.
3. Run the project's checks. When they pass, checkpoint the results and record the landing branch and full HEAD commit. Set `next_step="Ready for Land"` on the final checkpoint and end the run. Istaryo verifies the result and handles the merge or pull request.
