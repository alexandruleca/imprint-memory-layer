"""One Dispatched session: started for a Task, watched, and its outcome recorded (ADR 0220).

The Dispatcher claims the Task itself as the session ``dispatch:<run id>``
before the client starts, with the child's pid on the lease so a crashed
session makes the Task Stale at once. The prompt hands the session the
claim token, and the session takes the claim over on its first Imprint
call. A worker that ends without moving its Task to Review has failed: the
claim is released, with a comment holding the end of its log. A worker
that moved it to Review during the run still finishes as ``review`` and
has its branch pushed, even when the Task has left Review by the time
the run is recorded; a claim lost mid-run is ``lost`` even when the
periodic check never saw it (ADR 0296). A review that moved the Task to
Done or Ready during the run still finishes as ``passed`` or
``returned`` even when another session has claimed or moved the Task
before the run is recorded (ADR 0304).
"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid

from .. import OWN_ENV, dashboard_auth, git_isolation, processes, tasks
from ..tasks import refinement, settlements
from ..tasks.actors import SYSTEM
from ..tasks.feature_trials import lines as branch_warnings
from ..tasks.text import indented, one_line
from . import feature_repair, feature_review, feature_work, folders, git, grok, guards, keeper, landing_session, mend_work, opencode, refguard, run_temp, runners, store, waiting, worktrees

DISPATCH = 'dispatch:'
# Keep the landing handoff usable with personal copies of an older skill.
LANDING_INSTRUCTIONS = """Landing instructions take precedence over the Work and Review steps.
Take over the claim and read the Task and Handoff. It stays Done while you prepare its landing.
Work only on the supplied landing branch. For a CI repair, commit just the requested fix.
For a merge or cherry-pick, Istaryo has already started the operation.
If Git stopped, resolve the conflicts and finish that operation using the client's usual checks.
Resolve conflicts by preserving the intent of the reviewed work and the base. Keep the -x
source line in each cherry-pick, adding it to the commit message if Git omits it on conflict.
Checkpoint each resolution with the files and rationale. If intent needs a product decision,
ask a Question and stop. Make no changes outside the integration.
Run the project's checks. Checkpoint the results, your branch and full HEAD commit, with
next_step exactly "Ready for Land". Then end the run. Istaryo handles publication and merging.
"""
# How the Dispatcher identifies a refinement since the person last changed the Task (ADR 0230).
REFINE_MARK = 'Dispatched to refine'
# A Review judging whether a Task the review-round limit stopped needs the person (ADR 0271).
HANDBACK_MARK = 'Dispatched to review a hand-back'
# How the Dispatcher identifies a mending of a symptom (ADR 0299 / Mend 2).
MEND_MARK = 'Dispatched to mend'
# Roles whose session reads a throwaway copy and changes no code: no Task branch, no base merge.
READ_ONLY_ROLES = ('refine', 'shepherd', 'mend')

# The last line of a hand-back review, accepting earlier skills’ verdict format (ADR 0271).
_VERDICT = re.compile(r'^\W*(?:SHEPHERD|REVIEW):\s*(hand back|needs you)\s*(?:[-—–:]+\s*(.*))?$', re.I | re.M)
SKILL = 'imprint-dispatch'
WORKABLE = ('backlog', 'ready', 'in_progress')
BASE_UPDATED = 'taking in the Task base'
STOP_GRACE = 3.0
RENEW_EVERY = 60.0
POLL = 2.0
LOG_TAIL = 1500
# Variables of the process that starts a session that must not reach it: a
# client's own session markers, the WSL bridge's, Istaryo's own and refused ones.
_DROPPED_ENV = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SSE_PORT',
                'IMPRINT_CLIENT_SESSION', keeper.OUTLIVES, *OWN_ENV, dashboard_auth.ENV, dashboard_auth.FILE_ENV, *runners.REFUSED_ENV)


class ClaimLost(LookupError):
    """Another device's earlier claim on the Task won (ADR 0224)."""


class ClaimUnconfirmed(LookupError):
    """A recent peer did not confirm delivery of the Board claim."""


class Cancelled(Exception):
    """The run was called off before its client started, such as when the
    Dispatcher was switched off while its claim travelled (T-2tsmh): the
    run is recorded as stopped and its claim released."""


class NowhereToStart(LookupError):
    """The base could not be fetched after the claim, and Imprint has never
    fetched it on this device to start from: the run is recorded as stopped,
    not failed, and its claim is released. ``start`` fetches a base this
    checkout does not hold before claiming, so this is only a fetch that
    began to fail in between; most such Tasks are passed over unclaimed."""


class StartFailed(RuntimeError):
    """The session could not start after its Task was claimed: its run is
    recorded as failed (``run``), and the claim released (ADR 0228)."""

    def __init__(self, message: str, run: dict):
        super().__init__(message)
        self.run = run


LOST_CHECK = 10.0  # How often a running session's claim is checked, in seconds.


def session_of(run_id: str) -> str:
    """The Board session a Dispatched session holds its Task as until it takes the claim over."""
    return f'{DISPATCH}{run_id}'


def _workspace(workspace: str | None) -> str:
    from ..workspace_policy import workspace_name
    return workspace_name(workspace)


def is_handback(run: dict) -> bool:
    return bool(run.get('handback')) or run['role'] == 'shepherd'


def combined_review(run: dict) -> dict | None:
    if run.get('role') == 'review' and run.get('refs'):
        return json.loads(run['refs']).get('combined')
    return None


def read_only(run: dict) -> bool:
    return bool(combined_review(run)) or is_handback(run) or run['role'] in ('refine', 'mend')


def instructions() -> str:
    """The text of ``imprint-dispatch``: the person's fork while it is active,
    else the built-in. A disabled fork no longer speaks for the person (ADR
    0342); a disabled built-in only leaves the clients' folders, and the
    Dispatcher still needs its instructions."""
    from .. import registry
    held = registry.find(SKILL, 'skill')
    if held['origin'] != registry.BUILTIN and held['state'] != 'active':
        held = registry.get(registry.builtin_id('skill', SKILL))
    text = held['files']['SKILL.md']
    if text.startswith('---'):
        end = text.find('\n---', 3)
        if end != -1:
            text = text[end + 4:]
    return text.strip()


# Board text kept on its one line of the prompt (a title cannot add a token,
# role or Task line), or indented under its bullet (T-8a38x).
_line, _block = one_line, indented


def _start_reason(worktree: dict) -> str:
    """`` (<which commit>: <why>)`` for a new branch's first checkpoint, with
    git's reason when a fetch failed; empty when ``prepare`` gave none."""
    reason = worktree.get('base_reason')
    if not reason:
        return ''
    error = worktree.get('refresh_error')
    return f" (start: {_line(reason)}{': ' + _line(error) if error else ''})"


def _fallback(worktree: dict) -> str:
    """What a run whose base fetch failed uses instead, as the prompt names it."""
    return "the project folder's commit" if worktree.get('base_source') == 'folder' else 'cached base'


def persons_comments(task: str, workspace: str) -> list[str]:
    """The person's comments on ``task`` since its last Dispatched run ended,
    on any paired device, or since it was created; each a prompt line with
    its time, kept under its bullet, the newest within the notice cap (ADR 0240)."""
    from ..notices import CAP
    history = tasks.history(task, workspace=workspace)
    since = max([e['recorded_at'] for e in history if e['kind'] == 'comment' and e['actor'] == 'system'
                 and isinstance(e['data'].get('dispatch'), dict)]
                + [r['ended_at'] for r in store.runs_of(task) if r['ended_at'] and r['workspace'] == workspace]
                + [0.0])
    lines = [f"- {time.strftime('%Y-%m-%d %H:%M', time.localtime(e['recorded_at']))}: {_block(e['data']['text'])}"
             for e in history if e['kind'] == 'comment' and e['actor'] == 'user' and e['recorded_at'] > since
             and e['data'].get('text')]
    kept, used = [], 0
    for line in reversed(lines):
        if used + len(line) > CAP and kept:
            break
        kept.insert(0, line)
        used += len(line) + 1
    return kept


def _released_at_persons_word(run: dict) -> bool:
    """Whether this run's session released its claim after a comment from
    the person, as the skill tells it to on "stop" or "hold" (ADR 0243): a
    stop, not a failure."""
    try:
        history = tasks.history(run['task'], workspace=run['workspace'])
    except LookupError:
        return False
    ours = _our_sessions(run['task'], run['id'], run['workspace'])
    said = False
    for event in history:
        if event['recorded_at'] < run['started_at']:
            continue
        if event['kind'] == 'comment' and event['actor'] == 'user':
            said = True
        elif event['kind'] == 'released' and said and event['session'] in ours:
            return True
    return False


def release_lines(symptom: dict) -> list[str]:
    """Imprint checks a release offer again and asks the person; the mending is told what was asked (ADR 0332)."""
    from . import releases
    return releases.mending_lines(symptom)


def pull_request_lines(symptom: dict | None) -> list[str]:
    """What a mending of failing pull-request checks is told (ADR 0327)."""
    from . import pr_ci
    kind = (symptom or {}).get('kind')
    if kind == pr_ci.BASE_FLAKE:
        waiting = '; '.join(f"#{pr.get('number')} ({pr.get('task')}, run {pr.get('run') or '?'}, {pr.get('pr_url') or ''})"
                            for pr in (symptom.get('prs') or [])[:10])
        filed = pr_ci.filed_for(symptom['id'])
        if filed:
            return [f'- Waiting pull requests: {_line(waiting)}',
                    f'- An earlier mending of this base failure already filed {filed}: do not file another. '
                    f'Diagnose, and comment what you find on {filed}. Once it lands, Istaryo re-runs each waiting '
                    'run once; do not ask for rerun_ci on them yourself.']
        return [f'- Waiting pull requests: {_line(waiting)}',
                '- The same check fails the same way on several pull requests into one base: diagnose it once, '
                'on the base, and file one Task for it in Backlog (task_edit create) with the evidence, putting '
                f"the line `{pr_ci.MARKER} {symptom['id']}` in its description. Once that Task lands, Istaryo "
                're-runs each waiting run once; do not ask for rerun_ci on them yourself.']
    if kind == pr_ci.BASE_MOVED_BROKE:
        named = ', '.join(symptom.get('others') or []) or 'the commits named in the facts'
        return [f"- The work it met: {_line(named)}",
                f"- This pull request passed its checks before it took in {symptom.get('base') or 'its base'}'s newer "
                f"work and fails after, though git merged it cleanly: look for a conflict in meaning, not text, "
                f"between this Task's change and {named} (a budget both kept alone, a renamed API, a test that "
                'counts things). Then file a Task for it, or comment numbered instructions for this Task\'s next '
                f'worker (comment_instructions), and name {named} in your diagnosis comment.']
    if kind == pr_ci.PR_CI_FAILED:
        return ['- The facts name the pull request, its head, the failed checks and runs, and the tests or steps '
                "that failed as Istaryo read them from the run's log. Tell a failure of the Task's own change from "
                'a flake: for a flake ask for rerun_ci on the run; for its own failure comment numbered instructions '
                'for its next worker (comment_instructions).']
    return []


def handoff_lines(handoff: dict | None, project: str) -> list[str]:
    """Earlier work on the Task, from its Handoff: where the session continues."""
    if not handoff or not handoff.get('checkpoints'):
        return []
    lines = ['', 'Earlier work on this Task (its Handoff): continue from it.']
    previous = handoff.get('previous_holder')
    if previous:
        lines.append(f"- Previous holder: {_line(tasks.label(previous))} on {_line(previous.get('device') or 'a device')}")
    last = handoff.get('last_checkpoint') or {}
    if last.get('text'):
        lines.append(f"- Last checkpoint: {_block(last['text'])}")
    if last.get('next'):
        lines.append(f"- Its next step: {_block(last['next'])}")
    if handoff.get('branch') or handoff.get('commit'):
        lines.append('- Work: ' + ' @ '.join(_line(p) for p in (handoff.get('branch'), handoff.get('commit')) if p))
    if handoff.get('files'):
        lines.append('- Files: ' + ', '.join(_line(f) for f in handoff['files'][:30]))
    if handoff.get('conversation'):
        lines.append(f"- Its conversation: read_source(source=\"{_line(handoff['conversation'])}\", "
                     f"project=\"{_line(project)}\"), if Istaryo Imprint has learned it")
    return lines


def assumption_lines(state: dict, *, landing_only: bool = False) -> list[str]:
    """A Question nobody answered within its wait, which Imprint answered by
    its recommendation (ADR 0256): the session goes ahead with it and
    records it as an Assumption."""
    assumed = tasks.assumption(state)
    if not assumed or (landing_only and not assumed.get('landing')):
        return []
    held = assumed['answer']
    return ['', ('Mend settled the Question asked on this Task for the person. ' if 'why' in held else
                 'Nobody answered the Question asked on this Task in time, so Istaryo assumed its recommendation. ') +
                'Go ahead with it, and record it as an Assumption, ' +
                ('in your Checkpoint; the person already sees it' if 'why' in held else
                 'in a Comment to the user and in your Checkpoint, so the person can still answer') +
                '; an answer that differs sends the work back.',
            f"- Question: {_block(assumed['text'])}",
            '- Options: ' + '; '.join(f'{n}. {_line(o)}' for n, o in enumerate(assumed['options'], 1)),
            f"- Assumption: {_line(held['text'])}",
            *([f"- Why Mend chose it: {_line(held['why'])}"] if held.get('why') else [])]


def decision_lines(state: dict, workspace: str) -> list[str]:
    """Whether a mending may decide for the person here (ADR 0491), with the
    comments to them on its Task that they have not read, by id."""
    from . import decisions
    if not decisions.allowed(workspace):
        return ['- The person has not let Mend decide for them here: Istaryo refuses mend_decide.']
    lines = ['- The person lets you decide for them here. Settle what waits for them without needing them with '
             'mend_decide, as the "Deciding for the person" part of "Mending" says. Istaryo refuses what stays with '
             'the person: include any refusal in your diagnosis.']
    waiting = [item for item in tasks.user_inbox(mark=False, workspace=workspace) if item['task'] == state.get('id')]
    if waiting:
        lines.append('- Comments to the person on this Task that they have not read:')
        lines += [f"  - {item['id'][:settlements.COMMENT_REF]}, {tasks.label(item['by'])}: {_line(item['text'])}"
                  for item in waiting[-10:]]
    return lines


def landability_lines(worktree: dict, handoff: dict | None = None) -> list[str]:
    """What Imprint already knows about whether the Task branch can land alone:
    Landing 4's checkpoint flags (not pushed, stacked) and whether the base
    merge was clean. Each named problem is a finding that sends the Task back."""
    if worktree.get('scratch'):
        return []
    lines = []
    last = (handoff or {}).get('last_checkpoint') or {}
    if last.get('pushed') is False:
        branch = _line(last.get('branch') or worktree.get('branch') or 'the Task branch')
        lines.append(f'- Landability: not pushed — push {branch} so others and Land can see it. '
                     "An interactive worker's unpushed checkpoint is a finding that sends the Task back.")
    stacked = last.get('stacked_on') or ()
    if stacked:
        named = ', '.join(_line(t) for t in stacked)
        lines.append(f'- Landability: stacked on {named} — the branch carries another Task\'s commits '
                     'that were outside the base at checkpoint time. Verify against the current remote base '
                     'and any published dev integration before returning the Task for a dependency still missing.')
    if worktree.get('merge_pending') and not worktree.get('catch_up'):
        lines.append('- Landability: base merge unclean — Istaryo could not take the base in cleanly '
                     '(conflicts remain). That is a finding once settled, or return the Task to Ready '
                     'if the base still needs to be merged.')
    elif worktree.get('merge_deferred') and not worktree.get('catch_up'):
        lines.append('- Landability: base merge unclean — uncommitted work deferred merging the base. '
                     'Return this Task to Ready so a worker can preserve the edits and take in the base.')
    elif not any(worktree.get(key) for key in ('merge_pending', 'merge_deferred', 'catch_up', 'handoff_pending')):
        lines.append(f"- Landability: base merge clean — Istaryo took {worktree['base']} at "
                     f"{worktree['base_commit']} into the Task branch without conflict "
                     '(or it was already there).')
    return lines


# How far back a review looks along the Task branch for the commit its base
# already holds: the Task's own commits and base merges, never a long history.
_LANDED_WALK = 200


def landed_work(path: str, worktree: dict, *, checked: str | None, made: str | None) -> dict | None:
    """Where a reviewed Task's work is when its base already holds all of it,
    as when a session landed it by hand before the review (T-z4vek), so
    ``git diff <base>...HEAD`` is empty. ``checked`` is the work the review
    checks (the Task's last checkpoint commit, or its branch's newer tip) and
    ``made`` the commit the Dispatcher made its branch from, read before this
    run's own checkpoint. ``work`` is the newest commit of the Task branch's
    first-parent line that the base holds; ``merge`` the merge that brought it
    into the base, onto its first parent ``onto``; else ``since``, where the
    branch was made, when the work went into the base without a merge. A work
    commit on the base's own line with neither is named alone when the Task's
    checkpoint names it. None when the diff is not empty or the branch has no
    commits of its own; a Git failure gives None too, as this only guides the
    reviewer and never stops the review."""
    if not checked or any(worktree.get(key) for key in ('scratch', 'merge_pending', 'merge_deferred',
                                                         'catch_up', 'handoff_pending')):
        return None
    tip, target = worktree['tip'], worktree['base_commit']
    try:
        if not git.is_ancestor(path, target, tip) or git.tree_id(path, tip) != git.tree_id(path, target):
            return None
        line = git.run(path, 'rev-list', '--first-parent', f'--max-count={_LANDED_WALK}', tip).split()
        work = next((commit for commit in line if git.is_ancestor(path, commit, target)), None)
        since = made and git.tip_of(path, made)
        if work is None or work == since:
            return None
        merge = git.landing_merge(path, work, target)
        if merge:
            return {'work': work, 'merge': merge, 'onto': git.run(path, 'rev-parse', f'{merge}^1')}
        if since and git.is_ancestor(path, since, work):
            return {'work': work, 'since': since}
        return {'work': work} if work == git.tip_of(path, checked) else None
    except git.GitError:
        return None


def landed_lines(landed: dict | None, worktree: dict) -> list[str]:
    """What a reviewer reads when the base already holds the Task's work
    (``landed_work``): the merge that landed it or the Task's own commits,
    instead of an empty diff."""
    if not landed:
        return []
    work, target = landed['work'], worktree['base_commit']
    line = (f"- Work already in the base: {worktree['base']} at {target} holds this Task's work "
            f"(its commit {work}), so `git diff {target}...HEAD` is empty. ")
    if landed.get('merge'):
        merge, onto = landed['merge'], landed['onto']
        line += (f"Review the merge that landed it, {merge}: `git diff {onto} {merge}` for its changes "
                 f"and `git log {onto}..{merge}` for the commits it brought in.")
    elif landed.get('since'):
        line += (f"Review the Task's own commits since its branch was made from {landed['since']}: "
                 f"`git log --first-parent {landed['since']}..{work}` and `git diff {landed['since']} {work}`.")
    else:
        line += f"Review the Task's own checkpoint commits, from `git show {work}` back."
    return [line + ' Judge them against the criteria and decide as usual.']


def asked_in_run(run: dict, state: dict) -> bool:
    """Whether this run's session ended waiting on a Question it asked (ADR
    0256): it stopped for the person, which is not a failure."""
    asked = tasks.pending_question(state)
    if not asked or asked['at'] < run['started_at']:
        return False
    return (asked.get('by') or {}).get('session') in _our_sessions(run['task'], run['id'], run['workspace'])


def linked_blocker_in_run(run: dict, state: dict) -> str | None:
    """The public id of an open Blocker this run's session linked during the
    run, or None. Linking a missing Blocker and ending is a stop, not a
    failure (ADR 0284): only this session's link counts, and only while the
    Blocker is still open."""
    open_ids = list(state.get('open_blockers') or [])
    if not open_ids:
        return None
    try:
        history = tasks.history(run['task'], workspace=run['workspace'])
    except LookupError:
        return None
    ours = _our_sessions(run['task'], run['id'], run['workspace'])
    from ..tasks.store import _reading, _uid
    with _reading(run['workspace']) as conn:
        open_by_uid = {_uid(conn, blocker): blocker for blocker in open_ids}
    for event in history:
        if event['recorded_at'] < run['started_at']:
            continue
        if event['kind'] != 'linked' or event.get('session') not in ours:
            continue
        for uid in event['data'].get('add_blockers') or []:
            if uid in open_by_uid:
                return open_by_uid[uid]
    return None


def moved_to_review_in_run(run: dict) -> bool:
    """Whether this run's session moved the Task to Review during the run
    (ADR 0296): the person may have moved it on from Review before the
    run is recorded, so current status alone is not enough."""
    try:
        history = tasks.history(run['task'], workspace=run['workspace'])
    except LookupError:
        return False
    ours = _our_sessions(run['task'], run['id'], run['workspace'])
    return any(event['kind'] == 'moved' and event['data'].get('status') == 'review'
               and event.get('session') in ours and event['recorded_at'] >= run['started_at']
               for event in history)


def review_decision_in_run(run: dict) -> str | None:
    """The review outcome this run's session already decided during the run
    (``passed`` or ``returned``), or None (ADR 0304). Another session may
    have claimed or moved the Task before finish records the run, so
    current status alone is not enough. The last Done or Ready move by
    this run's sessions wins."""
    if run.get('role') != 'review':
        return None
    try:
        history = tasks.history(run['task'], workspace=run['workspace'])
    except LookupError:
        return None
    ours = _our_sessions(run['task'], run['id'], run['workspace'])
    decided = None
    for event in history:
        if event['recorded_at'] < run['started_at']:
            continue
        if event['kind'] != 'moved' or event.get('session') not in ours:
            continue
        status = event['data'].get('status')
        if status == 'done':
            decided = 'passed'
        elif status == 'ready':
            decided = 'returned'
    return decided


def _stopgap_lines(symptom: dict | None, workspace: str) -> list[str]:
    """Re-check a due stopgap and ask the restore Question; tell the mending what was asked."""
    from . import stopgaps
    stopgap_id = (symptom or {}).get('stopgap')
    entry = stopgaps.get(stopgap_id) if stopgap_id else None
    if not entry or not stopgaps.condition_holds(entry):
        return ['- Stopgap check: the restore condition no longer holds on this device; '
                'diagnose that and do not ask the person to restore.']
    asked = stopgaps.ask_restore(entry)
    return [
        f"- Stopgap check: the condition still holds. Istaryo asked {asked['id']} a Question "
        f"(category access, never assumed): \"{stopgaps.restore_option(entry)}\" or "
        f"\"{stopgaps.keep_option()}\". The person's answer applies the restore; you change nothing.",
        f"- Comment on {asked['id']} with your diagnosis that the condition holds, and end with "
        '`MEND: diagnosis — <one sentence>`.',
    ]


def _device_line(folder: str, distro: str | None = None) -> list[str]:
    """The device and platform the session runs on (ADR 0436): a run in a
    WSL distribution (``distro``, its worktree a Linux path there) or a
    worktree on a ``\\wsl.localhost`` share runs the session's tools in
    Linux."""
    try:
        from .. import platform_profile
        facts = platform_profile.current()
        distribution = distro or (git.location(folder)[0] if folder else None)
        if distribution:
            facts = {**facts, 'wsl_distribution': distribution, 'session_os': 'linux'}
        return [f"- Device: {_line(facts['device'])}, {_line(platform_profile.describe(facts))}"]
    except Exception:  # the prompt goes out without it rather than not at all
        return []


def prompt(state: dict, *, workspace: str, worktree: dict, token: str, role: str = 'work',
           note: str = '', handoff: dict | None = None, base: str | None = None, said: list[str] = (),
           symptom: dict | None = None, live_holder: dict | None = None, landed: dict | None = None,
           tmp_dir: str = '', distro: str | None = None, order: settlements.WorkOrder | None = None) -> str:
    """The Dispatched session's prompt: the Task, where to work, its temp
    folder, claim token, Handoff, client sandbox note, and instructions.
    ``landed`` names reviewed commits already held by the base, ``order``
    what Mend sent the session to do (ADR 0496)."""
    doing = {'work': 'work on', 'review': 'review', 'refine': 'refine',
             'shepherd': 'judge whether the person is needed on', 'landing': 'land',
             'mend': 'mend'}[role]
    project = _line(state.get('project') or (symptom or {}).get('project') or 'project')
    batch = bool(symptom) and symptom['kind'] == waiting.KIND
    if batch:
        doing = 'look at'
    if worktree.get('scratch'):
        where = (f"- Your worktree: {worktree['cwd']}, a throwaway copy of {worktree['base']} at "
                 f"{worktree['base_commit']}: read it, change nothing")
    else:
        where = f"- Your worktree: {worktree['cwd']}, on branch {worktree['branch']}, " + (
            f"made from {worktree['base']} at {worktree['base_commit']}" if worktree.get('fresh', True)
            else f"continuing at {worktree.get('tip') or worktree['base_commit']}")
    task_line = (f"- Task: {state['id']}: {_line(state['title'])}" if state.get('id')
                 else f"- {_line(symptom['title'])}" if batch
                 else f"- Device symptom: {_line((symptom or {}).get('title') or (symptom or {}).get('kind') or 'symptom')}"
                      ' (no Board Task)')
    return '\n'.join([
        f"You are a Dispatched session. Istaryo's Dispatcher started you, without the person, to {doing} "
        + ('what waits for the person on its Board' if batch else 'a symptom of the flow' if role == 'mend'
           else 'one Task of its Board') + '.',
        '',
        task_line,
        *(f"- {_line(warning)}" for warning in branch_warnings(state)),
        f'- Workspace: {workspace}: pass workspace="{workspace}" on every Istaryo call',
        f"- Project: {project}: pass project=\"{project}\" when you create a Task",
        where,
        *_device_line(worktree.get('cwd') or '', distro),
        *([f'- Your temp folder: {tmp_dir}, your $TMPDIR: build throwaway copies there, never under a /tmp path '
           'of your own; it goes when this run ends'] if tmp_dir else []),
        *([f"- Base: {worktree['base']} at {worktree['base_commit']}"]
          if not worktree.get('scratch') and not worktree.get('fresh', True) else []),
        *([f"- Base merge in progress: Istaryo started merging {worktree['base']} at "
           f"{worktree['merge_pending']} into your Task branch. After taking over the claim and reading the Task, resolve and commit this merge."]
          if worktree.get('merge_pending') and not worktree.get('catch_up') else []),
        *([f"- The base has advanced to {worktree['base_commit']} since this merge began. After committing it, "
           "return this Task to Ready for another run to take in the latest base."]
          if worktree.get('merge_pending') and worktree['merge_pending'] != worktree['base_commit']
          and not worktree.get('catch_up') else []),
        *([f"- Base fetch failed: {_line(worktree['refresh_error'])}. Using {_fallback(worktree)} "
           f"{worktree['base_commit']}."]
          if worktree.get('refresh_error') else []),
        *([f"- Uncommitted work deferred merging {worktree['base']} at {worktree['base_commit']}. "
           + ("Return this Task to Ready so a worker can preserve the edits and take in the base."
              if role == 'review' else "Preserve and commit the edits before merging that base into your Task branch.")
           ] if worktree.get('merge_deferred') and not worktree.get('catch_up') else []),
        *([f"- The Task branch also advanced to {worktree['catch_up']} on another device. "
           + ("A base merge is in progress. Preserve any resolution edits before clearing its merge state. "
              if worktree.get('merge_pending') else "")
           + "Set the local changes aside safely, record where to recover them in a Task comment, "
           "and return the Task to Ready so Istaryo can integrate that commit before the next worker reapplies them."
           ] if worktree.get('catch_up') else []),
        *([f"- Handoff merge in progress: Istaryo started integrating checkpoint {worktree['handoff_pending']}. "
           "Finish and checkpoint the merge Istaryo started. If the result is missing the named base, "
           "return the Task to Ready for another run to take it in."]
          if worktree.get('handoff_pending') else []),
        *(["- Istaryo could not publish the integrated Task branch. Give your verdict on the work. "
           "Checkpoint the reviewed Task branch and commit immediately before moving the Task so Istaryo can "
           "retry publication for that verdict."] if role == 'review' and worktree.get('publication_failed') else []),
        *([f'- Your claim token: {token}'] if token else
          ['- No claim token: do not claim a Task.'] if batch else
          ['- No claim token: do not claim the Task; comment only.'] if role == 'mend' else
          [f'- Your claim token: {token}']),
        *([f'- Review against: {base} (`git diff {base}...HEAD` when it is a commit)',
           '- Your role: review. Follow the "Reviewing" part of the instructions below.'] if role == 'review' else []),
        *(landability_lines(worktree, handoff) if role == 'review' else []),
        *(landed_lines(landed, worktree) if role == 'review' else []),
        *(['- Your role: refine. Follow the "Refining" part of the instructions below.'] if role == 'refine' else []),
        *(['- Your role: review (hand-back). Follow the hand-back instructions below (called "Shepherding" in older skills), and end your last '
           'message with its verdict line.'] if role == 'shepherd' else []),
        *(waiting.prompt_lines(symptom) if batch else
          ['- Your role: mend. Follow the "Mending" part of the instructions below.',
           f"- Symptom: {(symptom or {}).get('kind')}: {_line((symptom or {}).get('facts') or (symptom or {}).get('reason') or '')}",
           *([f"- Symptom since: {time.strftime('%Y-%m-%d %H:%M', time.localtime((symptom or {}).get('since')))}"]
             if (symptom or {}).get('since') and (symptom or {}).get('kind') != 'asked' else []),
           *(['- Asked by the person: they asked for this mending, with or without a symptom. Find why the '
              'flow is not moving this Task, or say that nothing stops it.']
             if (symptom or {}).get('kind') == 'asked' else []),
           *(_stopgap_lines(symptom, workspace) if (symptom or {}).get('kind') == 'stopgap_due' else []),
           *pull_request_lines(symptom),
           *(release_lines(symptom) if (symptom or {}).get('kind') == 'release_due' else []),
           *([f"- Live holder: {tasks.label(live_holder)} holds this Task. "
              "Diagnose and comment to holder only; do not ask a Question or request a repair."]
             if live_holder else
             ['- When a checked repair applies, ask for it with mend_repair (one of remove_blocker, '
              'repoint_handoff, release_claim, rerun_ci, comment_instructions) and its evidence. '
              'Istaryo re-checks and performs it only when the check holds; include any refusal in '
              'your diagnosis.']
             if (symptom or {}).get('kind') != 'stopgap_due' else
             ['- Do not change the setting yourself: the person answers the restore Question.']),
           *([] if live_holder else decision_lines(state, workspace)),
           *(['- Do not claim or checkpoint this Task: a mending is comment-only so its '
              'Handoff and any live or Stale claim stay.',
              '- Leave the diagnosis on the Task as a comment, and end your last message with '
              '`MEND: diagnosis — <one sentence>` too, so Istaryo records it in the Mend log.']
             if state.get('id') else
             ['- No Board Task: leave the diagnosis as your last line '
              '`MEND: diagnosis — <one sentence>` so Istaryo records it in the Mend log.']),
           ] if role == 'mend' else []),
        *handoff_lines(handoff, state.get('project') or project),
        *(landing_session.instructions(worktree) if role == 'landing' else []),
        *(['', LANDING_INSTRUCTIONS] if role == 'landing' else []),
        *(assumption_lines(state, landing_only=role == 'landing') if role in ('work', 'landing') else []),
        *(mend_work.prompt_lines(order) if order else []),
        *(['', "The person's comments on this Task since its last Dispatched run, which outrank the Task and your "
               'plan: follow them, and reply on the Task.', *said] if said else []),
        *(['', note] if note else []),
        '',
        'Follow these instructions:',
        '',
        instructions(),
    ]) + '\n'


def _env(workspace: str, run_id: str, distro: str | None = None, *, minutes: float | None = None) -> dict:
    env = {key: value for key, value in os.environ.items() if key not in _DROPPED_ENV
           and not key.startswith('IMPRINT_WSL_')}
    # The session's Imprint server serves the Task's workspace whatever its folder says (ADR 0072's env pin).
    env['IMPRINT_WORKSPACE'] = workspace
    env['IMPRINT_DISPATCH_RUN'] = run_id
    # Wall-clock end of the run: the MCP server stops renewing past it when the
    # watcher is gone (T-ytc4j / ADR 0376).
    limit = 60 * float(minutes if minutes is not None else guards.limit('dispatch.session_minutes'))
    env['IMPRINT_DISPATCH_DEADLINE'] = f'{time.time() + limit:.3f}'
    # The session's git reads the objects and history Imprint merges and pushes, not what a replace
    # ref or a grafts file says (refguard): Linux git's settings inside a distribution.
    env.update(git_isolation.session_env(env, windows=git_isolation.windows_host() and not distro))
    return env


def _group() -> dict:
    """Start the client in its own process group, so stopping it stops its children."""
    if sys.platform == 'win32':
        return {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {'start_new_session': True}


def _signal_group(pid: int, force: bool) -> None:
    if sys.platform == 'win32':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', *(['/F'] if force else [])], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return
    try:
        os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        except OSError:
            pass


def alive(run: dict) -> bool:
    """Whether a run's client still runs: its pid is still the process it
    started as (``pid_started``), never a process that got the pid later."""
    return processes.same(run.get('pid'), run.get('pid_started'))


def watching(run: dict) -> bool:
    """Whether the process that watches a run (``watcher``) still runs."""
    return processes.same(run.get('watcher'), run.get('watcher_started'))


def under_way() -> list[dict]:
    """Runs on this device that stopping Imprint would interrupt, whoever
    started them (the dashboard's Dispatcher, Dispatch now, or `imprint
    tasks dispatch run`): their client runs, or the process starting them
    has not started it yet, such as while its claim waits for the paired
    devices (ADR 0224)."""
    return [run for run in store.unfinished() if alive(run) or (not run.get('pid') and watching(run))]


def kill(pid: int, proc: subprocess.Popen | None = None, grace: float = STOP_GRACE, *,
         distro: str | None = None, run_id: str | None = None, identity: str | None = None,
         variable: str = 'IMPRINT_DISPATCH_RUN') -> None:
    """End a client and everything it started: SIGTERM to its process group
    (a tree kill on Windows; the group inside its WSL distribution for a
    project there), then SIGKILL after ``grace`` seconds; the same for what
    it started outside its group, found by its run's marker on Linux and
    inside the distribution (ADR 0247). On Linux the keeper a client runs
    under does most of this itself, and gets the time for it: killed sooner,
    what it keeps would be lost sight of (ADR 0501).
    Works on a session another process started, by its pid and the ``identity`` it
    started with (``processes.started``): a pid that now belongs to another
    process, or one whose identity is unknown, is never signalled.
    ``variable`` names the marker: a hosted session's is its own (ADR 0278)."""
    def alive():
        return proc.poll() is None if proc else processes.same(pid, identity)
    if distro or sys.platform.startswith('linux'):
        patience = grace + 2 * keeper.GRACE
    else:
        patience = grace
    if distro and run_id:
        # The group inside the distribution first: ending wsl.exe alone leaves it running.
        from . import wsl
        if wsl.kill(distro, run_id, force=False, variable=variable):
            deadline = time.monotonic() + patience
            while wsl.group_alive(distro, run_id, variable) and time.monotonic() < deadline:
                time.sleep(0.2)
            if wsl.group_alive(distro, run_id, variable):
                wsl.kill(distro, run_id, force=True, variable=variable)
    if pid and alive():
        _signal_group(pid, force=False)
        deadline = time.monotonic() + patience
        while alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        if alive():
            _signal_group(pid, force=True)
    if proc:
        proc.wait()
    if not distro:
        _end_marked(run_id, grace, variable)  # what it started outside its group


def marked(run_id: str | None, variable: str = 'IMPRINT_DISPATCH_RUN') -> list[int]:
    """Processes on this Linux or macOS system, this one aside, whose
    environment carries the run's ``IMPRINT_DISPATCH_RUN`` (``variable``):
    what its client started in sessions of their own, as Cursor CLI's
    sandboxed shell does, which outlive its process group (ADRs 0247, 0269).
    Empty elsewhere."""
    if run_id and sys.platform == 'darwin':
        return _marked_on_macos(run_id, variable)
    if not run_id or not sys.platform.startswith('linux'):
        return []
    marker, found = f'{variable}={run_id}'.encode(), []
    try:
        entries = [entry.name for entry in os.scandir('/proc') if entry.name.isdigit()]
    except OSError:
        return []
    for name in entries:
        if int(name) == os.getpid():
            continue
        try:
            with open(f'/proc/{name}/environ', 'rb') as environ:
                if marker in environ.read().split(b'\0'):
                    found.append(int(name))
        except OSError:
            continue
    return found


def _marked_on_macos(run_id: str, variable: str = 'IMPRINT_DISPATCH_RUN') -> list[int]:
    """The person's own processes whose environment carries the run's marker:
    ``ps -E`` adds each one's environment to its command line, for the
    person's processes only (ADR 0269)."""
    marker = f'{variable}={run_id}'
    try:
        listed = subprocess.run(['ps', '-E', '-ww', '-x', '-o', 'pid=,command='], capture_output=True, text=True, encoding='utf-8', errors='replace',
                                timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in listed.splitlines():
        pid, _, rest = line.strip().partition(' ')
        if pid.isdigit() and int(pid) != os.getpid() and marker in rest.split():
            found.append(int(pid))
    return found


def _end_marked(run_id: str | None, grace: float = STOP_GRACE, variable: str = 'IMPRINT_DISPATCH_RUN') -> None:
    """SIGTERM to the run's marked processes, then SIGKILL after ``grace`` seconds."""
    for force in (False, True):
        left = marked(run_id, variable)
        if not left:
            return
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
            except OSError:
                pass
        deadline = time.monotonic() + grace
        while marked(run_id, variable) and time.monotonic() < deadline and not force:
            time.sleep(0.1)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def end_leftovers(run: dict, grace: float = STOP_GRACE) -> None:
    """End what a session's client left running in its process group once
    the client itself has ended: a server or a watcher it started would
    keep its worktree in use (T-2tsmh). Called as soon as the client is
    seen to end: a group with members keeps its id, so it is never another
    process's. On Windows the group cannot be found once its first process
    has ended, and nothing is done. On Linux, processes carrying the run's
    marker go too, whatever their group (ADR 0247)."""
    try:
        if run.get('distro'):
            from . import wsl
            if wsl.group_alive(run['distro'], run['id']):
                kill(0, grace=grace, distro=run['distro'], run_id=run['id'])
            return
        pgid = run.get('pid')
        if sys.platform != 'win32' and pgid and _group_alive(pgid):
            for force in (False, True):
                try:
                    os.killpg(pgid, signal.SIGKILL if force else signal.SIGTERM)
                except OSError:
                    break
                deadline = time.monotonic() + grace
                while _group_alive(pgid) and time.monotonic() < deadline:
                    time.sleep(0.1)
                if not _group_alive(pgid):
                    break
        _end_marked(run.get('id'), grace)  # and what it started outside its group (ADR 0247)
    except Exception as error:  # what it left must not keep the run from being recorded
        print(f"[imprint] dispatcher could not end what run {run.get('id')} left running: {error}",
              file=sys.stderr, flush=True)


def last_message_path(run_id: str):
    """Where a client that writes its final message to a file (Codex) puts it."""
    return store.log_path(run_id).with_suffix('.last')


def client_dir_path(run_id: str):
    """A folder of the run's own for its client (Cursor CLI's settings,
    ADR 0247), beside its log; it goes when the run ends."""
    return store.log_path(run_id).with_suffix('.client')


def _remove_client_dir(run_id: str) -> None:
    import shutil
    shutil.rmtree(client_dir_path(run_id), ignore_errors=True)  # a file still open on Windows stays: harmless


def _keep_conversation(run: dict) -> None:
    """What a client wrote to the run's temp folder is learned and shown after it too (ADR 0478)."""
    try:
        from .. import dispatched_sessions
        dispatched_sessions.keep(run)
    except Exception as error:  # its conversation must not keep the run from being recorded
        print(f"[imprint] dispatcher could not keep the conversation of run {run.get('id')}: {type(error).__name__}: {error}",
              file=sys.stderr, flush=True)


def _remove_temp(run: dict) -> None:
    """The run's temp folder goes with it (ADR 0324); what cannot go now, Upkeep sweeps later."""
    try:
        if not run_temp.remove(run['id'], run.get('distro')):
            print(f"[imprint] dispatcher could not remove the temp folder of run {run['id']} yet",
                  file=sys.stderr, flush=True)
    except Exception as error:  # its folder must not keep the run from being recorded
        print(f"[imprint] dispatcher could not remove the temp folder of run {run['id']}: {error}",
              file=sys.stderr, flush=True)


def log_tail(path, limit: int = LOG_TAIL, *, client: str = '') -> str:
    """The end of a session's log as people read it: the final message the
    client wrote beside it, Cursor's final assistant event if it has text,
    the final result, the last message, or the raw end of the log."""
    try:
        with open(str(path)[:-len('.log')] + '.last' if str(path).endswith('.log') else '', encoding='utf-8',
                  errors='replace') as last:
            text = last.read().strip()
        if text:
            return text[-limit:]
    except OSError:
        pass
    try:
        with open(path, encoding='utf-8', errors='replace') as log:
            lines = log.read().splitlines()
    except OSError:
        return ''
    said = {'opencode': opencode.last_words, 'grok': grok.last_words}.get(client)
    if said and (text := said(lines)):
        return text[-limit:]
    last_text = result = ''
    prefer_assistant = client == 'cursor'
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if not result and event.get('type') == 'result' and isinstance(event.get('result'), str):
            result = event['result'].strip()
        if result and not prefer_assistant:
            return result[-limit:]
        item = event.get('item') if isinstance(event.get('item'), dict) else {}
        if not last_text and item.get('type') == 'agent_message' and isinstance(item.get('text'), str):
            last_text = item['text'].strip()
        if (prefer_assistant or not last_text) and event.get('type') == 'assistant':
            message = event.get('message')
            content = message.get('content') if isinstance(message, dict) else None
            parts = content if isinstance(content, list) else []
            texts = [part['text'] for part in parts
                     if isinstance(part, dict) and part.get('type') == 'text'
                     and isinstance(part.get('text'), str) and part['text']]
            text = '\n'.join(texts).strip()
            if prefer_assistant:
                # Cursor's result joins all assistant messages. If the final
                # event has no text, resume the usual result-first fallback.
                if text:
                    return text[-limit:]
                prefer_assistant = False
                if result:
                    return result[-limit:]
            if not last_text:
                last_text = text
    return (result or last_text or '\n'.join(lines).strip())[-limit:]


GONE = 'the Task was deleted'
# A Task linked to the run's Task on a paired device before its claim got there (ADR 0250).
BECAME_FEATURE = 'the Task became a Feature, which is worked through its own Tasks'


def _a_feature(task: str, workspace: str) -> bool:
    """Whether the run's Task is a Feature now (ADR 0242)."""
    return (_state_or_none(task, workspace) or {}).get('kind') == 'feature'


def _state_or_none(task: str, workspace: str) -> dict | None:
    """The Task's state, or None when it was deleted or its workspace is gone."""
    try:
        return tasks.get(task, workspace=workspace)
    except LookupError:
        return None
    except ValueError as error:
        if str(error).startswith('Unknown workspace'):
            return None
        raise


def _task_uid_of(task: str, workspace: str) -> str | None:
    """The Board's stable identity for ``task``, or None when it is gone."""
    from ..tasks.store import _reading, _uid
    try:
        with _reading(workspace) as conn:
            return _uid(conn, task) if conn is not None else None
    except LookupError:
        return None


def _state_for_run(run: dict) -> dict | None:
    """The Task this run was started for, by stable uid when recorded.

    A sync id collision keeps the older Task under the original public id and
    renames the newer one (ADR 0218). Looking up only ``run['task']`` then
    finds the other Task; ``task_uid`` keeps this run on the one it started
    for (ADR 0376). When the public id moved, the run record is updated.
    """
    workspace = run.get('workspace') or ''
    uid = run.get('task_uid') or None
    state = None
    try:
        if uid:
            state = tasks.get_uid(uid, workspace=workspace)
        else:
            state = _state_or_none(run.get('task') or '', workspace)
    except LookupError:
        return None
    except ValueError as error:
        if str(error).startswith('Unknown workspace'):
            return None
        raise
    if state is None:
        return None
    if state['id'] != run.get('task'):
        try:
            store.update(run['id'], task=state['id'])
            run['task'] = state['id']
        except Exception:
            pass
    return state


def _our_sessions(task: str, run_id: str, workspace: str) -> set[str]:
    """The Board sessions that hold this run's claim (``claimcheck.holders``).
    Read the Task's state before calling this, never after."""
    from . import claimcheck
    return claimcheck.holders(tasks.history(task, workspace=workspace), session_of(run_id))


def _newer_tip(path: str, tip: str | None, candidate: str) -> str:
    """``candidate`` when it is ``tip`` or a descendant; otherwise ``tip``."""
    if not tip or tip == candidate or git.is_ancestor(path, tip, candidate):
        return candidate
    return tip


def _published_task_tip(task: str, folder: dict, workspace: str, *,
                        fetched: tuple[str, str | None] | None = None) -> tuple[str | None, str | None]:
    """The newest Task-branch commit among its checkpoints and, when fetched,
    its remote-tracking tip (T-ef2d4, T-cyhks). A later checkpoint wins, as
    the Handoff does, unless the tip already chosen holds it: a Dispatcher's
    later "continuing at" parent does not beat a worker's earlier child, and
    a commit amended or reset away is never brought back by an older
    checkpoint or the remote. ``(branch, commit)`` or ``(None, None)``."""
    path, prefix = folder['path'], worktrees.branch_prefix(task)
    branch = tip = None
    for event in tasks.history(task, workspace=workspace):
        if event['kind'] != 'checkpoint' or event['data'].get('landing'):
            continue
        data = event['data']
        name, commit = (data.get('branch') or ''), data.get('commit')
        if not commit or not name.startswith(prefix):
            continue
        if not fetched:
            guards.fetch_work(task, folder, workspace, data)
        if not git.has_commit(path, commit):
            continue
        try:
            commit = git.run(path, 'rev-parse', '--verify', '--end-of-options', f'{commit}^{{commit}}')
        except git.GitError:
            continue
        if tip is None or not git.is_ancestor(path, commit, tip):
            branch, tip = name, commit
    if not branch:
        return None, None
    if fetched:
        name, published = fetched
        if published and name == branch:
            tip = _newer_tip(path, tip, published)
        return branch, tip
    remote = guards.remote_of(folder, guards.recorded_base(task, workspace))
    if remote:
        guards.refresh_branch(path, remote, branch)
        published = git.tip_of(path, f'refs/remotes/{remote}/{branch}')
        if published:
            tip = _newer_tip(path, tip, published)
    return branch, tip


def start(task: str, *, workspace: str | None = None, client: str | None = None,
          role: str = 'work', handback: bool = False, landing: dict | None = None,
          combined: dict | None = None,
          symptom: dict | None = None, live_holder: dict | None = None, folder: dict | None = None,
          on_wait=None, cancelled=None, minutes: float | None = None) -> tuple[dict, subprocess.Popen]:
    """Claim ``task`` and start a Dispatched session of ``client`` on it
    (by default, choose by assignment, role pin, device default and
    Rotation, ADRs 0261 and 0298): (the run's record, the client's process).
    ``cancelled`` says why the run must not start after all, or None; it
    is asked while the claim travels and once more before the client
    starts, and an answer raises ``Cancelled``. ``minutes`` is its time
    limit, by default ``dispatch.session_minutes``. A mending (``role='mend'``)
    may omit a Board Task (device symptom) and never claims: a claim
    checkpoint with no branch would empty the Handoff, and claiming a
    Stale Task would release it to Ready (ADR 0311)."""
    from .. import board_device
    if not board_device.enabled():
        raise ValueError(board_device.OFF)
    from . import claimcheck, mending
    workspace = _workspace(workspace)
    skip_claim = False
    if role == 'mend':
        if not symptom or (symptom.get('task') or '') != (task or '') or symptom.get('workspace') != workspace:
            raise ValueError('a mending needs a symptom for this Task or device and workspace')
        if symptom['kind'] == waiting.KIND:
            # Read again since Mend lined it up: what waited may have ended, or be looked at elsewhere.
            symptom = waiting.still(symptom)
            if symptom is None:
                raise LookupError('nothing it was to look at waits for the person any more')
        elif not mending.is_local(symptom) or not mending.available(symptom):
            raise LookupError('the symptom is left to another device or has already been taken')
        # Every Task mending is comment-only: never claim or checkpoint.
        skip_claim = True
        if task:
            state = tasks.get(task, workspace=workspace)
            if mending.departed(symptom, state):
                raise LookupError(f'{task}: the pass-over no longer applies')
            # Read again since Mend lined it up: Keep or an assignment may have arrived by sync.
            if elsewhere := mending.left_elsewhere(state, workspace):
                raise LookupError(elsewhere)
            live_holder = live_holder if live_holder is not None else mending.live_holder(state)
        else:
            state = {'id': '', 'title': symptom.get('title') or symptom['kind'],
                     'project': (folder or {}).get('project') or symptom.get('project'),
                     'assignees': [], 'status': 'ready', 'checkpoints': None}
            live_holder = None
    else:
        state = tasks.get(task, workspace=workspace)
    if role == 'review' and handback:
        role = 'shepherd'  # use the existing read-only session path
    if role == 'landing' and (not landing or state['status'] != 'done' or state.get('holder')
                             or 'user' in state['assignees']):
        raise ValueError(f"{state['id']} has no available reviewed landing plan")
    if role == 'work' and state['status'] not in WORKABLE:
        raise ValueError(f"{state['id']} is {tasks.STATUS_LABELS.get(state['status'], state['status'])}: "
                         'a Dispatched session works on Backlog, Ready or Stale Tasks')
    if combined and (role != 'review' or landing or state['status'] != 'done' or state.get('holder')
                     or state.get('feature') != combined['feature'] or state['project'] != combined['project']
                     or state['id'] not in combined['members']):
        raise ValueError('The completed Task is unavailable for combined review')
    if role == 'review' and not combined and state['status'] != 'review':
        raise ValueError(f"{state['id']} is not in Review: a Dispatched review checks finished work")
    if role == 'refine' and state['status'] != 'backlog':
        raise ValueError(f"{state['id']} is not in Backlog: a Dispatched refinement grooms Backlog Tasks (ADR 0230)")
    if role == 'shepherd' and not guards.awaits_shepherd(state, workspace):
        raise ValueError(f"{state['id']} is not a Ready Task the review-round limit handed to the person and no "
                         'Shepherd has judged since (ADR 0271)')
    if role == 'mend' and mending.one_at_a_time():
        raise ValueError(mending.one_at_a_time())
    if role == 'mend' and (reason := mending.held()):
        raise ValueError(reason)
    if (task or role == 'mend' and mending.reserves(symptom)) and (reason := claimcheck.hold_reason(workspace)):
        raise ClaimUnconfirmed(reason)
    if state.get('stale') and role != 'mend':
        state = still_stale(state, workspace, on_wait=lambda: _wait_turn(on_wait, cancelled))
    if state.get('id'):
        under = next((r for r in store.unfinished() if r['task'] == state['id'] and r['workspace'] == workspace
                      and r['role'] != 'mend'), None)
        if under:  # one session a Task on this device: a reviewer never shares a worker's worktree (T-2tsmh)
            raise ValueError(f"{state['id']} already has a Dispatched session on this device "
                             f"({under['role']}, run {under['id']}): one at a time")
    folder = folder if folder and folder.get('ok') else folders.resolve(state['project'], workspace)
    if not folder['ok']:
        raise LookupError(folder['reason'])
    from . import clients
    distro = folder.get('distro')
    where = f' in {distro}' if distro else ''
    if client is None:
        choices = clients.allowed(where=distro)
        pin_role = {landing_session.ROLE: 'land', 'shepherd': 'review'}.get(role, role)
        client = (guards.reviewer(state, choices, workspace, distro) if role == 'review'
                  else clients.for_task(state, choices, tasks.device_name(), workspace=workspace, place=distro,
                                       role=pin_role))
        if client is None:
            raise LookupError(f"No client this device may start for {state.get('id') or role}{where}: "
                              '`istaryo tasks dispatch status` says which are available')
    runner = runners.get(client)
    # Only a client available where the project lives: new enough and connected to Imprint (ADR 0222).
    found = next((f for f in clients.detected(where=distro) if f['client'] == runner.client), None)
    if not found or not found['available']:
        raise LookupError(f"{runner.label} is not available{where}: "
                          f"{(found or {}).get('reason') or 'no runner checked it'}")
    binary = clients.binary(runner, distro)  # before claiming: a missing client claims nothing
    if not binary:
        clients.forget(distro)
        raise LookupError(f'{runner.label} was not found{where}: put {runner.names_text} on PATH or set {runner.setting}')
    if binary != found.get('binary'):
        clients.forget(distro)
        found = clients.detect(runner, distro)
        if not found['available']:
            raise LookupError(f"{runner.label} is not available{where}: {found['reason']}")
        binary = found['binary']
    if problem := clients.launch_problem(runner, binary, distro):
        raise LookupError(f'{runner.label} is not available{where}: {problem}')
    scratch = role in READ_ONLY_ROLES or bool(combined)
    base = target = refresh_error = origin = fetched = None
    # A Task worked on before continues from its Handoff (ADR 0223).
    handoff = (tasks.handoff(state['id'], workspace=workspace)
               if state.get('checkpoints') and not scratch else None)
    if not scratch:
        if state.get('blocked') or state.get('open_blockers'):
            raise ValueError(f"{state['id']} is blocked or waiting for its Blockers to reach Done")
        origin = guards.branch_base(state['id'], workspace)
        base = (landing or {}).get('base') or (origin[0] if origin else guards.project_base(folder, workspace))
        if not landing and guards.is_feature_branch(base):
            target, published = feature_work.fetch_pair(folder, base, handoff or {}, workspace)
            fetched = ((handoff or {}).get('branch'), published)
        if origin and not landing and not guards.is_feature_branch(base):
            base, target = guards.start_base(folder, base, workspace)
        commits = guards.blocker_commits(state, workspace)
        scoped = feature_work.missing(state, commits, workspace, refresh=True)
        if scoped:
            raise ValueError(f"{state['id']} is waiting for {', '.join(scoped)} to reach the required branch")
        if commits and scoped is None:
            if target is None:
                target, refresh_error = git.base_tip(folder['path'], base, refresh=True)
            project_target = None
            if guards.is_task_branch(base):
                try:
                    main = guards.project_base(folder, workspace)
                    project_target, _ = git.base_tip(folder['path'], main, refresh=True)
                except (ValueError, git.GitError):
                    project_target = None
            waiting_on = guards.missing_from_base(
                folder['path'], target, commits, workspace=workspace,
                remote=(feature_work.upstream(folder, base, workspace) if guards.is_feature_branch(base)
                        else guards.remote_of(folder, None if guards.is_task_branch(base) else base)),
                fetch=True, project_target=project_target)
            if waiting_on:
                raise ValueError(f"{state['id']} is waiting for {', '.join(waiting_on)} to reach {base}")
        elif not landing and target is None and base != folder.get('branch') and git.upstream_remote(folder['path'], base):
            # A base this checkout does not hold starts from its remote tip: fetched
            # before the claim, so a base Imprint never fetched here claims nothing
            # while its remote cannot be reached (NeverFetched passes the Task over).
            target, refresh_error = git.base_tip(folder['path'], base, refresh=True)
    # Where the Task's own commits start, read before this run's checkpoint adds a base of its own (T-z4vek).
    made = origin[1] if origin and role == 'review' else None
    if landing and (not handoff or not git.has_commit(folder['path'], handoff.get('commit'))):
        raise LookupError(f"{state['id']}: its reviewed work is missing")
    if landing and git.run(folder['path'], 'rev-parse', '--verify', '--end-of-options',
                           f"{handoff['commit']}^{{commit}}") != landing['work']:
        raise ValueError(f"{state['id']}: its reviewed checkpoint changed")
    start_at = None
    on_branch = (handoff or {}).get('branch') or ''
    prefix = worktrees.branch_prefix(state['id'])
    if not landing and handoff and handoff.get('commit') and (role == 'review' or on_branch.startswith(prefix)):
        # A review checks the work where it ends, on whatever branch it was done.
        if not fetched:
            guards.fetch_work(state['id'], folder, workspace, handoff)  # from the remote, when not here (ADR 0238)
        start_at = handoff['commit']
        try:
            start_at = git.run(folder['path'], 'rev-parse', '--verify', '--end-of-options', f'{start_at}^{{commit}}')
        except git.GitError as error:
            raise LookupError(f"{state['id']}: checkpoint commit {start_at} is missing here") from error
    # Newest Task-branch tip among checkpoints and the fetched remote (T-ef2d4,
    # T-cyhks): never an older "Dispatched … continuing at" that outranked a
    # worker's later commit as the Handoff's last event.
    prior_branch = prior_tip = None
    if not landing and not scratch:
        prior_branch, prior_tip = _published_task_tip(state['id'], folder, workspace, fetched=fetched)
    if prior_tip and on_branch.startswith(prefix):
        # Task-branch review or takeover: the Handoff is the last checkpoint, so
        # the tip is the Handoff or holds it (a worker's commit that a later
        # "continuing at" parent outranked, or the remote ahead). Start there;
        # nothing is left to merge.
        if not start_at or git.is_ancestor(folder['path'], start_at, prior_tip):
            start_at = prior_tip
        prior_branch = prior_tip = None
    elif not (role == 'review' and start_at and not on_branch.startswith(prefix)):
        prior_branch = prior_tip = None  # only interactive reviews seed from prior_*
    if not scratch and not landing:
        continued = (on_branch, start_at) if start_at and tasks.clean_branch(on_branch) == on_branch \
            and on_branch.startswith(prefix) else None
        occupied = worktrees.occupied(folder, state['id'], state['title'], prior_branch=prior_branch,
                                      handoff=continued, prune=True)
        if occupied:
            marker = 'The Dispatcher passed over this Task because its branch is checked out in another worktree.'
            if not any(event['kind'] == 'comment' and event['actor'] == 'system'
                       and event['data'].get('text', '').startswith(marker)
                       for event in tasks.history(state['id'], workspace=workspace)):
                tasks.comment(state['id'], f"{marker} {occupied['reason']}. "
                              "It can try again once the branch is free.",
                              to=['user'], actor=SYSTEM, workspace=workspace)
            raise LookupError(occupied['reason'])
    run_id = uuid.uuid4().hex[:12]
    conversation = str(uuid.uuid4())
    last_message = str(last_message_path(run_id))
    if distro:
        from . import wsl
        last_message = wsl.linux_path(distro, last_message)
    actor = tasks.agent(session_of(run_id), client=runner.client)
    scratch_id = state.get('id') or (f"mend-{(symptom or {}).get('kind') or run_id}" if role == 'mend' else '')
    mend_refs = {'combined': combined} if combined else None
    if role == 'mend':
        mend_refs = {'symptom': symptom, 'live_holder': bool(live_holder), 'scratch_id': scratch_id,
                     'skip_claim': bool(skip_claim)}
    # Session roles take a concurrency slot under the same write lock as the
    # insert, so the CLI and the dashboard loop cannot both pass a check-then-start (T-ytc4j).
    slot = None if role in ('landing', 'land') or landing else max(0, guards.limit('dispatch.concurrency'))
    run = store.add({'id': run_id, 'workspace': workspace, 'task': state.get('id') or '',
                     'task_uid': _task_uid_of(state.get('id') or '', workspace),
                     'title': state['title'],
                     'project': state.get('project') or folder.get('project'), 'client': runner.client,
                     'role': 'review' if role == 'shepherd' else role, 'handback': role == 'shepherd',
                     'session': session_of(run_id), 'conversation': conversation, 'started_at': time.time(),
                     'watcher': os.getpid(), 'watcher_started': processes.started(os.getpid()), 'distro': distro,
                     'refs': json.dumps(landing) if landing else (json.dumps(mend_refs) if mend_refs else None)},
                    concurrency=slot)
    store.rotated(workspace, distro or '', runner.client)  # the next unassigned Task goes to the next client (ADR 0261)
    proc = None
    claimed = {'task': state, 'token': ''}
    claimed_at = time.time()
    try:
        if not skip_claim:
            try:
                claimed = tasks.claim(state['id'], actor=actor, pid=os.getpid(), workspace=workspace,
                                      for_person=role == 'shepherd', landing=bool(landing or combined))
            except (PermissionError, ValueError) as error:
                store.update(run_id, ended_at=time.time(), outcome='refused', detail=str(error))
                raise
            claimed_at = time.time()  # after the claim is recorded: an exchange that began earlier did not carry it
    except (PermissionError, ValueError):
        raise

    def waiting_turn():
        _wait_turn(on_wait, cancelled)
    try:
        if role == 'mend' and task:
            reservation = mending.board_mend.claim(
                task, mending.board_key(symptom), workspace,
                duration=60 * guards.limit('dispatch.session_minutes') + 600)
            if reservation is None:
                store.update(run_id, ended_at=time.time(), outcome='refused',
                             detail='the mending was already claimed')
                raise ClaimLost(f'{task}: the mending was already claimed')
            mend_refs['mend_claim'] = reservation['id']
            run['refs'] = json.dumps(mend_refs)
            store.update(run_id, refs=run['refs'])
            delivery_problem = claimcheck.exchange(workspace, time.time(), task=task, on_wait=waiting_turn)
            if delivery_problem:
                raise ClaimUnconfirmed(delivery_problem)
            if not mending.holds_claim(run):
                store.update(run_id, ended_at=time.time(), outcome='refused',
                             detail='another device claimed the mending first')
                raise ClaimLost(f'{task}: another device claimed the mending first')
        if role == 'mend' and symptom['kind'] == waiting.KIND:
            claims = waiting.reserve(symptom, duration=60 * guards.limit('dispatch.session_minutes') + 600)

            def kept(symptom, claims):
                mend_refs.update(symptom=symptom, mend_claims=claims)
                run.update(refs=json.dumps(mend_refs), title=symptom['title'])
                store.update(run_id, refs=run['refs'], title=run['title'])
            kept(symptom, claims)
            reserved_at = time.time()
            for waits_on in dict.fromkeys(row['task'] for row in symptom['rows'] if row['id'] in claims):
                if delivery_problem := claimcheck.exchange(workspace, reserved_at, task=waits_on, on_wait=waiting_turn):
                    raise ClaimUnconfirmed(delivery_problem)
            symptom, claims = waiting.keep_held(symptom, claims)
            if symptom is None:
                store.update(run_id, ended_at=time.time(), outcome='refused',
                             detail='another device looks at what waits for the person')
                raise ClaimLost('what waits for the person: another device reserved it first')
            kept(symptom, claims)
            state = {**state, 'title': symptom['title']}
        if not skip_claim:
            # The claim must reach the paired devices before the client starts (ADR 0224).
            verdict, who = claimcheck.confirm(state['id'], workspace, session_of(run_id), claimed_at, on_wait=waiting_turn)
            if verdict == claimcheck.HELD and _a_feature(state['id'], workspace):
                verdict, who = claimcheck.ENDED, BECAME_FEATURE  # the exchange brought a Task of its own
            if verdict == claimcheck.LOST:
                finish(run_id, None, lost=who, started=False)
                raise ClaimLost(f"{state['id']} was claimed first by {who}: no session started")
            if verdict == claimcheck.UNCONFIRMED:
                raise ClaimUnconfirmed(who)
            if verdict != claimcheck.HELD:
                finish(run_id, None, reason=f'was not started: {who or "its claim ended"}', stopped=True, started=False)
                raise ClaimLost(f"{state['id']}: {who or 'its claim ended'} before the session started")
        _call_off(cancelled)
        if not scratch:
            if guards.branch_base(state['id'], workspace) != origin:
                raise Cancelled('the Task base changed while its claim was being prepared')
            # Sync can bring new Blocker links or a changed Blocker's work while the claim travels.
            current = tasks.get(state['id'], workspace=workspace)
            if current.get('blocked') or current.get('open_blockers') or \
                    guards.blocker_commits(current, workspace) != commits:
                raise Cancelled('its Blockers changed while the claim travelled')
            if (state.get('project'), state.get('feature')) != (current.get('project'), current.get('feature')):
                raise Cancelled('The Task changed project or Feature while its claim travelled')
            if not landing and tasks.feature_branches.blocks_task_landing(current, workspace):
                try:
                    base, target = feature_work.prepare(folder, current, workspace, origin[0] if origin else None)
                except git.GitError as error:
                    raise Cancelled(str(error)) from error
                refresh_error = None
                _call_off(cancelled)
            if origin and not landing and base != origin[0] and not tasks.feature_branches.is_feature_branch(base):
                if target is None:
                    target, refresh_error = git.base_tip(folder['path'], base, refresh=True)
                guards.record_start_base(state['id'], origin[0], base, target, handoff, session=session_of(run_id),
                                         workspace=workspace)
        if landing:
            current_handoff = tasks.handoff(state['id'], workspace=workspace)
            if (current_handoff['task']['status'] != 'done' or 'user' in current_handoff['task']['assignees']
                    or current_handoff.get('last_checkpoint') != handoff.get('last_checkpoint')):
                raise Cancelled('the reviewed checkpoint changed while the claim travelled')
        if combined:
            try:
                feature, children = feature_review.current(combined, folder, workspace)
            except (git.GitError, ValueError, LookupError) as error:
                raise Cancelled(str(error)) from error
            folder = dict(folder, commit=combined['head'], branch=combined['branch'])
        worktree = (landing_session.prepare(folder, state, run_id, landing) if landing
                    else worktrees.scratch(folder, scratch_id) if scratch  # read only, no branch (ADR 0230)
                    else worktrees.prepare(folder, state['id'], state['title'], start=start_at,
                                           base=base, target=target, refresh_error=refresh_error,
                                           prior_branch=prior_branch, prior_tip=prior_tip, handoff=continued,
                                           **({'required_tip': origin[2]} if origin and origin[2] else {})))
        # The run's own temp folder on disk, gone when the run ends however it ends (ADR 0324).
        tmp_dir = run_temp.make(run_id, distro)
        # The client's own folder beside the .last file, as the client sees it.
        context = {'session_id': conversation, 'cwd': worktree['cwd'], 'git_dir': worktree['git_dir'],
                   'last_message': last_message, 'client_dir': last_message[:-len('.last')] + '.client',
                   'tmp_dir': tmp_dir, 'minutes': minutes}
        runners.check(runner.argv(binary, context), runner=runner)  # a refused command line goes no further
        fields = {'worktree': worktree['path'], 'branch': worktree['branch'], 'base': worktree['base']}
        if landing:
            fields['refs'] = json.dumps({**worktree['landing'], 'conflicts': worktree['landing_conflicts']})
        publish_integration = worktree.get('integrated') or (
            role == 'review' and start_at and not worktree.get('catch_up') and not worktree.get('handoff_pending')
            and (start_at != worktree['tip'] or on_branch != worktree['branch']))
        if any(worktree.get(key) for key in ('merge_pending', 'handoff_pending')):
            fields['detail'] = BASE_UPDATED
        store.update(run_id, **fields)
        run.update(fields)
        if role == 'mend':
            text = (f"{MEND_MARK} with {runner.label} on this device{where}: "
                    f"a read-only copy at {worktree['path']} of {worktree['base']} at {worktree['base_commit']}"
                    f" for {(symptom or {}).get('kind')}"
                    + (f" on {state['id']}" if state.get('id') else '') + '.')
            branch = commit = None
        elif scratch:
            text = (f"{REFINE_MARK if role == 'refine' else HANDBACK_MARK} with {runner.label} on this device{where}: "
                    f"a read-only copy at {worktree['path']} of {worktree['base']} at {worktree['base_commit']}.")
            branch = commit = None
        else:
            # Keep the previous Handoff reachable if an integration cannot be published.
            where_from = (f"made from {worktree['base']} at {worktree['base_commit']}" if worktree['fresh']
                          else f"continuing at {worktree['tip']}, base {worktree['base']} at {worktree['base_commit']}")
            # Which commit a new branch starts from and why (T-0cdkz), before the
            # ", made from <base> at <commit>." that recorded_base reads at the end.
            why = _start_reason(worktree) if worktree['fresh'] else ''
            text = (f"Dispatched to {runner.label} on this device{where}: worktree {worktree['path']} "
                    f"on {worktree['branch']}{why}, {where_from}.")
            branch, commit = worktree['branch'], worktree['tip']
            if worktree.get('catch_up') or worktree.get('handoff_pending'):
                branch, commit = on_branch, start_at
            elif publish_integration:
                _call_off(cancelled)
                published, _ = _push(run)
                if published is False:
                    worktree['publication_failed'] = True
                    store.update(run_id, detail=BASE_UPDATED)
                    branch, commit = on_branch or branch, start_at or worktree['previous_tip']
            elif role == 'work' and start_at and start_at != commit:
                branch, commit = on_branch, start_at
        if landing:
            text = f"Dispatched to land with {runner.label}: {worktree['branch']} from {base} at {landing['target']}."
        prompt_state = claimed.get('task') or state
        if state.get('id') and not skip_claim and not combined:
            # Preparing the shared branch may have changed a warning since we claimed.
            prompt_state = tasks.checkpoint(
                state['id'], text, branch=branch, commit=commit,
                next_step='The Dispatched session takes the claim over and works the Task.',
                actor=actor, workspace=workspace)
        elif state.get('id') and role == 'mend':
            tasks.comment(state['id'], text, actor=SYSTEM, workspace=workspace,
                          to=['holder'] if live_holder else ['user'])
        order = settlements.work_order(tasks.history(state['id'], workspace=workspace)) if role == 'work' else None
        if combined:
            text = feature_review.prompt(feature, children, combined)
        else:
            review_base = (worktree['merge_pending'] or worktree['base_commit']) if role == 'review' else None
            landed = landed_work(folder['path'], worktree, checked=start_at, made=made) if role == 'review' else None
            text = prompt(prompt_state, workspace=workspace, worktree=worktree, token=claimed.get('token') or '',
                          role=role, note=runner.note, handoff=handoff, base=review_base,
                          said=persons_comments(state['id'], workspace) if state.get('id') else (),
                          symptom=symptom, live_holder=live_holder, landed=landed, tmp_dir=tmp_dir,
                          distro=distro, order=order)
        # What the client may do where it runs beyond what every run gets
        # (Codex: loopback behind its proxy), asked of the binary that starts
        # now, in the worktree it starts in: a Codex updated or replaced since
        # its hourly check, or a launcher that finds another interpreter from
        # the worktree, must not get network its proxy does not hold in (ADR 0260).
        context = {**clients.offers(runner, binary, distro, worktree['cwd']), **context}
        argv = runners.check(runner.argv(binary, context), runner=runner)
        if distro:
            argv = wsl.launch(distro, worktree['cwd'], argv, run_id, run_temp.variables(tmp_dir))
        _call_off(cancelled)  # the last moment it can be called off
        if role == 'mend':
            if not mending.holds_claim(run):
                raise Cancelled('another device claimed the mending first')
            # The exchange confirming delivery may itself bring the Task's closure.
            if task and symptom['kind'] == 'pass_over' and mending.departed(symptom, tasks.get(task, workspace=workspace)):
                raise Cancelled('the pass-over no longer applies')
        log = store.log_path(run_id)
        log.parent.mkdir(parents=True, exist_ok=True)
        env = _env(workspace, run_id, distro)
        if not distro:
            env.update(run_temp.variables(tmp_dir))  # inside a distribution, wsl.launch sets them there
        own = runner.prepare(client_dir_path(run_id), context, distro)  # Cursor CLI: the run's own settings
        env.update(own)
        if distro:
            env = wsl.launch_env(env, carry=tuple(own))  # wsl.exe starts the client in its worktree inside the distribution
        # The refs the session must leave alone, as they stand when it starts: compared when it ends.
        store.update(run_id, guard=json.dumps(refguard.snapshot(folder['path'])))
        with open(log, 'wb') as output:
            output.write(runner.heading(context).encode('utf-8'))
            output.flush()
            try:
                proc = subprocess.Popen(argv if distro else keeper.command(argv),  # wsl.launch has its own keeper
                                        cwd=None if distro else worktree['cwd'], stdin=subprocess.PIPE,
                                        stdout=output, stderr=subprocess.STDOUT, env=env, **_group())
            except OSError:
                clients.forget(distro)
                raise
        identity = processes.started(proc.pid)
        if not skip_claim:
            tasks.renew(session_of(run_id), pid=proc.pid)
        # From here the session runs: its time limit counts from now, not from the claim (T-2tsmh).
        began = time.time()
        store.update(run_id, pid=proc.pid, pid_started=identity, started_at=began)
        if order:
            mend_work.started(state['id'], order, run_id, workspace)
        try:
            proc.stdin.write(text.encode('utf-8'))
            proc.stdin.close()
        except OSError:
            pass  # The client ended at once; its log says why.
    except ClaimLost:
        raise
    except (Cancelled, ClaimUnconfirmed) as called_off:
        if isinstance(called_off, ClaimUnconfirmed):
            claimcheck.defer(workspace, str(called_off))
        finish(run_id, None, reason=f'was not started: {called_off}', stopped=True, started=False)
        raise
    except git.NeverFetched as unreachable:
        # The remote, not the Task: no failed start to count (ADR 0228's limit).
        if proc is not None:
            kill(proc.pid, proc)
        finish(run_id, None, reason=f'was not started: {unreachable}', stopped=True, started=False)
        raise NowhereToStart(f"{state['id']} was not started: {unreachable}") from unreachable
    except Exception as error:
        if proc is not None:
            kill(proc.pid, proc)  # it started, but what had to follow did not
        ended = finish(run_id, None, reason=f'could not start: {error}')
        raise StartFailed(f"{state['id']} could not start: {error}", ended) from error
    return {**run, 'pid': proc.pid, 'pid_started': identity, 'started_at': began}, proc


def still_stale(state: dict, workspace: str, *, on_wait=None) -> dict:
    """``state``, a Task Stale here, as the linked devices know it now.
    PermissionError when its holder works there after all, or the Task moved
    on; ClaimUnconfirmed, holding the workspace, when a device could not be
    asked and does not sync either."""
    from . import claimcheck
    was = state['status']
    if reason := claimcheck.refresh(state['id'], workspace, on_wait):
        claimcheck.defer(workspace, reason)
        raise ClaimUnconfirmed(reason)
    state = tasks.get(state['id'], workspace=workspace)
    if state.get('holder') and not state.get('stale'):
        raise PermissionError(f"{state['id']} is held by {tasks.label(state['holder'])} on "
                              f"{state['holder'].get('device') or 'another device'}, which is still at work")
    if state['status'] != was:
        raise PermissionError(f"{state['id']} moved to {tasks.STATUS_LABELS.get(state['status'], state['status'])} "
                              'on another device')
    return state


def _wait_turn(on_wait, cancelled) -> None:
    if on_wait:
        on_wait()
    _call_off(cancelled)


def _call_off(cancelled) -> None:
    from .. import board_device
    if not board_device.enabled():
        raise Cancelled(board_device.OFF)
    why = cancelled() if cancelled else None
    if why:
        raise Cancelled(why)


class Session:
    """A running Dispatched session this process watches: one it started
    (``proc``), or one it adopted by pid after the process that started it
    went away. ``step`` renews the Dispatcher's lease until the session
    takes the claim over, stops the session past its time limit, and
    records the outcome once it has ended."""

    def __init__(self, run: dict, proc: subprocess.Popen | None = None, *, minutes: float | None = None):
        self.run, self.proc, self.pid = run, proc, run['pid']
        self.limit = 60 * float(minutes if minutes is not None else guards.limit('dispatch.session_minutes'))
        self.renewed, self.reason, self.stopped, self.lost = time.monotonic(), None, False, None
        self.checked = time.monotonic()
        # The session ended its claim by moving the Task on (claimcheck.FINISHED), and
        # whether its branch was pushed for that already (ADR 0339). The push itself
        # runs on a thread of its own so a stalled remote never holds the watcher.
        self.finished, self.published = False, False
        self._early_push: threading.Thread | None = None

    def running(self) -> bool:
        return self.proc.poll() is None if self.proc else alive(self.run)

    def stop(self, reason: str, *, stopped: bool = True) -> None:
        """End the session: ``stopped`` (by the person or the server's
        shutdown) unless it is a failure, such as its time limit."""
        if not self.reason:
            self.reason, self.stopped = reason, stopped
        kill(self.pid, self.proc, distro=self.run.get('distro'), run_id=self.run['id'],
             identity=self.run.get('pid_started'))

    def step(self) -> dict | None:
        """None while the session runs; the run's record once it has ended."""
        from .. import board_device
        if self.running():
            if not board_device.enabled():
                self.stop(board_device.OFF)
            elif time.time() - self.run['started_at'] > self.limit:
                self.stop(f'ran past its {self.limit / 60:g}-minute limit and was stopped', stopped=False)
            elif time.monotonic() - self.checked >= LOST_CHECK and (ended := self._claim_ended()):
                self.stop(ended[0], stopped=ended[1])
            elif time.monotonic() - self.renewed >= RENEW_EVERY:
                from . import mending
                refs = mending._refs(self.run) if self.run.get('role') == mending.ROLE else {}
                if not refs.get('skip_claim') and self.run.get('task'):
                    tasks.renew(self.run['session'], pid=self.pid)
                self.renewed = time.monotonic()
            if self.running():
                self._publish_review()
                return None
        if self._early_push is not None and self._early_push.is_alive():
            # finish's push must not race the early one, and waiting for it here would hold
            # the watcher's lock on a stalled remote: a later step records the run (ADR 0339).
            return None
        self._early_push = None
        code = self.proc.wait() if self.proc else None  # An adopted session's exit code is not known.
        end_leftovers(self.run)
        return finish(self.run['id'], code, reason=self.reason, stopped=self.stopped, lost=self.lost)

    def _claim_ended(self) -> tuple[str, bool] | None:
        """Why the session must stop because it no longer holds its claim,
        or because its Task became a Feature while it held it, and whether
        that is a stop rather than a failure; None while it holds a Task or
        has finished with it (ADRs 0224, 0225, 0250)."""
        from . import claimcheck, mending
        self.checked = time.monotonic()
        workspace = self.run['workspace']
        if self.run.get('role') == mending.ROLE:
            refs = mending._refs(self.run)
            if refs.get('skip_claim') or not self.run.get('task'):
                if not mending.holds_claim(self.run):
                    return 'was stopped: its mending reservation ended', True
                return None
        state = _state_for_run(self.run) if self.run.get('task') or self.run.get('task_uid') else None
        if state is None:
            return f'was stopped: {GONE}', True
        task = state['id']
        verdict, who = claimcheck.standing(task, workspace, session_of(self.run['id']))
        if verdict == claimcheck.LOST:
            self.lost = who
            return f'lost its claim to {who} and was stopped', False
        if verdict == claimcheck.RELEASED:
            if _released_at_persons_word(self.run):
                return "released its claim at the person's word and was stopped", True
            blocker = linked_blocker_in_run(self.run, state)
            if blocker:
                return f'linked {blocker} as a Blocker and was stopped', True
            return 'released its claim without finishing and was stopped', False
        if verdict == claimcheck.ENDED:
            return f'was stopped: {who}', True
        self.finished = verdict == claimcheck.FINISHED
        if verdict == claimcheck.HELD and self.run['role'] == landing_session.ROLE and (
                state['status'] != 'done' or 'user' in state['assignees']):
            return 'was stopped because the Task is no longer available to Land', True
        if verdict == claimcheck.HELD and state.get('kind') == 'feature':
            return f'was stopped: {BECAME_FEATURE}', True  # a stop, not a failure: its claim is released
        return None

    def _publish_review(self) -> None:
        """Start pushing a work run's Task branch as soon as the claim check
        sees the session's own move to Review, while the session may still be
        writing its last words (ADR 0339): the move reaches the paired devices
        at once, and their reviews see only what the remote holds. Once a run.
        The network push runs on a thread of its own so a stalled remote never
        holds the Dispatcher's watcher lock; ``step`` records the run only once
        it has ended, and ``finish``'s push still comments on failure."""
        if self.published or not self.finished or self.run.get('role') != 'work':
            return
        self.published = True
        if not moved_to_review_in_run(self.run):
            return
        run = self.run
        self._early_push = threading.Thread(
            target=_push, args=(run,), kwargs={'quiet': True},
            name=f"imprint-early-push-{run['id']}", daemon=True)
        self._early_push.start()

    def _await_early_push(self) -> None:
        """Block until the early push has ended. ``step`` never does: it
        returns None while the push runs."""
        if self._early_push is not None:
            self._early_push.join()
            self._early_push = None


def watch(run: dict, proc: subprocess.Popen, *, minutes: float | None = None) -> dict:
    """Wait for the session to end, then record its outcome (``Session.step``)."""
    session = Session(run, proc, minutes=minutes)
    try:
        while (ended := session.step()) is None:
            time.sleep(POLL)
    except KeyboardInterrupt:
        session.stop('was stopped by the person')  # a stop, not a failure
        ended = session.step()
    return ended


def request_stop(run_id: str, reason: str = 'was stopped by the person') -> dict:
    """Stop a running session from any process: the reason is recorded for
    whoever watches it, then its process group is ended."""
    run = store.get(run_id)
    if run is None:
        raise LookupError(f'No Dispatched session {run_id} on this device')
    if run['ended_at'] is not None:
        raise ValueError(f"Dispatched session {run_id} already ended: {run['detail']}")
    store.update(run_id, stop_reason=reason)
    kill(run['pid'], distro=run.get('distro'), run_id=run_id, identity=run.get('pid_started'))
    return store.get(run_id)


def stop_past_deadline() -> list[str]:
    """Stop unfinished runs whose wall-clock session limit has passed, even
    when no watcher is alive (T-ytc4j). Returns the run ids stopped."""
    limit = 60 * float(guards.limit('dispatch.session_minutes'))
    now = time.time()
    stopped = []
    for run in store.unfinished():
        if (run.get('role') or '') not in store._SESSION_ROLES:
            continue
        started = float(run.get('started_at') or 0)
        if not started or now < started + limit:
            continue
        if not alive(run):
            continue
        try:
            request_stop(run['id'], reason='reached its session time limit')
            stopped.append(run['id'])
        except (LookupError, ValueError):
            pass
    return stopped


def scratch_of(run: dict) -> str:
    """The name of a read-only run's throwaway copy: its Task's id, or for a
    mending the one it recorded (``mend-<kind>`` for a device symptom)."""
    if run.get('role') == 'mend':
        from . import mending
        return mending._refs(run).get('scratch_id') or run['task'] or f"mend-{run['id']}"
    return run['task']


def _remove_scratch(run: dict) -> None:
    """A refinement or mending's throwaway copy goes as soon as it ends; cleanup tries again when it is in use."""
    try:
        folder = folders.resolve(run['project'], run['workspace'])
        scratch_id = scratch_of(run)
        if folder['ok'] and scratch_id:
            worktrees.remove_scratch(folder, scratch_id)
        store.mark_run_cleaned(run['id'])
    except Exception:  # in use (Windows keeps a folder a process still has open): cleanup takes it later
        pass


def _tag(run: dict, outcome: str, counted: bool = True) -> dict:
    """The tag on Imprint's note at a run's end, which every paired device
    counts toward handing a Task to the person (ADR 0234); ``counted`` is
    False for a failure outside the Task (ADR 0255)."""
    tag = {'run': run['id'], 'role': 'shepherd' if is_handback(run) else run['role'], 'outcome': outcome, 'started': bool(run.get('pid'))}
    if not counted:
        tag['counted'] = False
    conflicts = landing_session.conflict_files(run)
    if conflicts:  # a landing that began with conflicts, which every device's Mend counts (ADR 0299)
        tag['conflicts'] = conflicts[:20]
    return tag


def _uncounted(run: dict, exit_code: int | None, tail: str, took_over: bool) -> str | None:
    """Why a run that failed by itself says nothing about its Task, or None
    when it counts (ADR 0255): its client was not signed in, or it ended with
    an error before its session took the claim over."""
    if took_over:
        return None
    runner = runners.RUNNERS.get(run['client'])
    if runner and runner.signed_out(tail):
        return f'{runner.label} is not signed in on this device'
    if exit_code not in (0, None):
        return 'it ended with an error before its session took the claim over'
    return None


def _refinement_ended(run: dict, state: dict, label: str, exit_code: int | None) -> tuple[str, str]:
    """Finish a refinement that ended on its own (ADRs 0230 and 0257).
    A successful ready-to-go verdict can schedule a move after the wait.
    Criteria, a Question or a comment can complete the run without a move."""
    task, workspace = run['task'], run['workspace']
    ours = _our_sessions(task, run['id'], workspace)
    commented = any(e['kind'] == 'comment' and e['session'] in ours and e['recorded_at'] >= run['started_at']
                    for e in tasks.history(task, workspace=workspace))
    tail = log_tail(store.log_path(run['id']), client=run['client'])
    verdict = tail.splitlines()[-1].strip() if tail else ''
    asked = asked_in_run(run, state)
    marked, left = refinement.finish(task, ours, workspace=workspace, started_at=run['started_at'],
                                     ready=exit_code == 0 and not asked and verdict == 'REFINEMENT: ready to go')
    if left:
        outcome, detail = 'failed', (f"moved the Task to {tasks.STATUS_LABELS[left]}, "
                                     'which a refinement never does')
    elif asked:
        return 'refined', 'asked the person a Question, and its Task stays in Backlog'
    elif marked:
        return 'refined', 'marked the Task ready to go'
    elif state['acceptance'] or commented:
        return 'refined', 'refined the Task, which stays in Backlog'
    else:
        outcome, detail = 'failed', 'ended without refining the Task'
    text = f'The Dispatched refinement ({label}) {detail}.'
    if tail:
        text += f'\n\nThe end of its log:\n\n{tail}'
    tasks.comment(task, text, actor=SYSTEM, workspace=workspace)
    return outcome, detail


def shepherd_verdict(text: str) -> tuple[str, str] | None:
    """A Shepherd session's verdict from its last message (ADR 0271):
    ``('hand back' | 'needs you', why)``, the last verdict line, or None."""
    found = list(_VERDICT.finditer(text or ''))
    if not found:
        return None
    kind, why = found[-1].group(1).lower(), (found[-1].group(2) or '').strip()
    return kind, why[:600]


def _shepherd_ended(run: dict, state: dict, label: str) -> tuple[str, str]:
    """Act on a Shepherd session's verdict (ADR 0271): release its claim, then
    either mark the Task ready for pickup as Imprint, or tell the person what
    it needs from them. No verdict changes nothing and counts as failed."""
    task, workspace = run['task'], run['workspace']
    verdict = shepherd_verdict(log_tail(store.log_path(run['id']), limit=4000, client=run['client']))
    holder = state.get('holder') or (state.get('previous_holder') if state.get('stale') else None)
    if holder and holder['session'] in _our_sessions(task, run['id'], workspace):
        tasks.release(task, status='ready' if state['acceptance'] else 'backlog', actor=SYSTEM, workspace=workspace)
    if verdict is None:
        tasks.comment(task, f'The Dispatched hand-back review ({label}) ended without a verdict, so the Task stays with you.',
                      actor=SYSTEM, workspace=workspace, dispatch=_tag(run, 'failed'))
        return 'failed', 'ended without a verdict'
    kind, why = verdict
    history = tasks.history(task, workspace=workspace)
    if kind == 'hand back' and guards.shepherd_handbacks(history) < guards.SHEPHERD_HANDBACKS:
        try:
            tasks.ready_for_pickup(task, actor=SYSTEM, shepherd=True, workspace=workspace)
        except (ValueError, PermissionError, LookupError) as error:
            kind, why = 'needs you', f'it could not be handed back: {error}'
        else:
            tasks.comment(task, f'The Dispatched hand-back review ({label}) found nothing here that needs you, so Istaryo '
                          f'marked it ready for pickup and the review rounds count from zero again'
                          + (f': {why}' if why else '.'), actor=SYSTEM, workspace=workspace,
                          dispatch=_tag(run, 'handed-back'))
            return 'handed-back', 'handed the Task back to agents'
    if kind == 'hand back':
        why = (f'it was handed back {guards.SHEPHERD_HANDBACKS} times already, so it stays with you'
               + (f' ({why})' if why else ''))
    tasks.comment(task, f'The Dispatched hand-back review ({label}) found that this Task needs you'
                  + (f': {why}' if why else '.'), to=['user'], actor=SYSTEM, workspace=workspace,
                  dispatch=_tag(run, 'kept'))
    return 'kept', 'left the Task with the person'


def _lost(run: dict, winner: str, started: bool) -> str:
    """Record a run whose claim another device's earlier claim beat
    (ADR 0224): its worktree goes, its commits stay on the branch."""
    detail = (f'lost its claim to {winner} and was stopped' if started else
              f'was not started: {winner} claimed the Task first')
    if started and run['role'] == landing_session.ROLE:
        if worktrees.remove_recorded(run['worktree'], run['distro']):
            store.mark_run_cleaned(run['id'])
    elif started and read_only(run):
        _remove_scratch(run)
    elif started:
        try:
            folder = folders.resolve(run['project'], run['workspace'])
            if folder['ok']:
                worktrees.remove(folder, run['task'])
        except Exception:  # A worktree still in use is removed when its Task ends (Dispatcher 7).
            pass
    text = f"The Dispatched session on this device {detail}."
    if started and run.get('branch'):
        text += f" Its commits, if any, stay on {run['branch']} here."
    if _state_for_run(run) is not None:
        tasks.comment(run['task'], text, actor=SYSTEM, workspace=run['workspace'])
    return detail


def _push(run: dict, *, quiet: bool = False) -> tuple[bool | None, str]:
    """Push a run's Task branch to the remote its base tracks, never with
    force, as Imprint and not as the session (ADR 0238). Return whether
    it succeeded (None when there is no remote), and a summary. A failure
    is said on the Task, or with ``quiet`` only logged (ADR 0339)."""
    if not run.get('branch'):
        return None, ''
    folder = folders.resolve(run['project'], run['workspace'])
    if not folder.get('ok'):
        return None, ''
    remote = feature_work.upstream(folder, run.get('base'), run['workspace'])
    if not remote:
        return None, ''
    try:
        git.push_branch(folder['path'], remote, run['branch'])
    except git.GitError as error:
        if quiet:
            print(f"[imprint] dispatcher could not push {run['branch']} to {remote}: {error}", file=sys.stderr,
                  flush=True)
        else:
            tasks.comment(run['task'], f"Istaryo could not push {run['branch']} to {remote}: {error}. Other devices "
                          'cannot review or take over this work until the branch is pushed.', to=['user'],
                          actor=SYSTEM, workspace=run['workspace'])
        return False, f"could not push {run['branch']} to {remote}"
    return True, f"pushed {run['branch']} to {remote}"


def _push_unpublished(run: dict) -> str:
    """Push a Work or Review run's Task branch when the remote lacks its last
    commit, however the run ended: a Question, a release, a stop, a time
    limit or a failure (ADR 0238, as amended by ADR 0329). Other devices see
    only what the remote holds. Never the base, never a read-only run's
    copy, and nothing for a branch with no commits of its own; '' when
    nothing was pushed, else what ``_push`` said."""
    branch, base = run.get('branch'), run.get('base')
    if run['role'] not in ('work', 'review') or read_only(run) or not branch or branch == base:
        return ''
    folder = folders.resolve(run['project'], run['workspace'])
    if not folder.get('ok'):
        return ''
    path = folder['path']
    remote = feature_work.upstream(folder, base, run['workspace'])
    tip = git.tip_of(path, f'refs/heads/{branch}') if remote else None
    if not tip:
        return ''
    base_tip = git.tip_of(path, f'refs/remotes/{remote}/{base}') or git.tip_of(path, f'refs/heads/{base}')
    if base_tip and git.is_ancestor(path, tip, base_tip):
        return ''  # no commits of its own
    there = git.remote_tip(path, remote, branch)
    if there is None or there == tip or (there and git.is_ancestor(path, tip, there)):
        return ''  # unreachable now, or the remote already has it
    return _push(run)[1]


def _finish_landing(run: dict, label: str, exit_code: int | None) -> str | None:
    from . import claimcheck

    task, workspace = run['task'], run['workspace']
    sessions = _our_sessions(task, run['id'], workspace) - {session_of(run['id'])}
    try:
        if claimcheck.standing(task, workspace, session_of(run['id']))[0] != claimcheck.HELD:
            return 'ended without holding the landing claim'
        result = landing_session.complete(run, tasks.history(task, workspace=workspace), sessions)
        current = tasks.get(task, workspace=workspace)
        holder = current.get('holder') or (current.get('previous_holder') if current.get('stale') else None)
        if current['status'] != 'done' or current.get('blocked') or not holder or holder['session'] not in sessions:
            return 'the Task or landing claim changed during verification'
        shared = guards.is_feature_branch(result['base'])
        if result.get('repair'):
            feature_repair.publish(current, result, workspace)
            tasks.release(task, actor=SYSTEM, workspace=workspace, expected_session=holder['session'])
        elif shared:
            feature_work.review_resolution(current, result, workspace, holder['session'])
        else:
            tasks.release(task, actor=SYSTEM, workspace=workspace, expected_session=holder['session'])
    except (ValueError, PermissionError, git.GitError) as error:
        return str(error)
    detail = 'returned the resolution to Review' if shared else 'prepared the reviewed work for Land'
    tasks.comment(task, f'The Dispatched landing session ({label}) {detail} at {result["tip"][:12]}.',
                  actor=SYSTEM, workspace=workspace, dispatch=_tag(run, 'prepared'))
    store.update(run['id'], ended_at=time.time(), exit_code=exit_code, outcome='prepared',
                 detail=detail, refs=json.dumps(result))
    return None


def _tell_moved_refs(run: dict) -> None:
    """Tell the person on the run's Task when the repository's branches, tags
    or main checkout HEAD changed while the run was under way, outside the
    branches Imprint and its sessions work on (refguard). The run's end is
    recorded whatever happens here: a note the Board refuses (its Task was
    deleted meanwhile, say) goes to the log. The recorded refs are compared
    once, then cleared from the run's row."""
    if not run.get('guard'):
        return  # the session never started, or its refs were already compared
    try:
        moved = refguard.check(run['guard'])
        text = refguard.notice(moved, json.loads(run['guard'])['path']) if moved else ''
        if len(moved) > refguard.LISTED:  # the note counts the rest; the log keeps them
            logging.getLogger(__name__).warning('Dispatched run %s changed these refs: %s', run['id'], moved)
    except (git.GitError, OSError, ValueError, KeyError) as error:
        # git's reason in a code block, as the refs are: what it quotes addresses no one.
        text = ("Istaryo could not check that this Dispatched run left the repository's branches, tags and "
                f"main checkout HEAD where they were:\n\n~~~\n{str(error).replace('~~~', '~ ~ ~')}\n~~~")
    try:
        if text and run.get('task'):
            try:
                tasks.comment(run['task'], text, to=['user'], actor=SYSTEM, workspace=run['workspace'])
                return
            except Exception as error:  # the run's end is recorded whatever the Board says
                text = f'{text}\n(Istaryo could not comment this on {run["task"]}: {error})'
        if text:
            logging.getLogger(__name__).warning('Dispatched run %s: %s', run['id'], text)
    finally:
        store.update(run['id'], guard=None)


def finish(run_id: str, exit_code: int | None, *, reason: str | None = None, stopped: bool = False,
           lost: str | None = None, started: bool = True) -> dict:
    """Record how the run ended. A worker whose session moved the Task to
    Review during the run succeeded (ADR 0296), even when the Task has left
    Review by the time this is recorded; a review whose session moved the
    Task to Done or Ready during the run is ``passed`` or ``returned``
    (ADR 0304), even when another session has claimed or moved the Task
    first — including when the periodic claim check already set ``lost=``,
    stopped the session because the claim ended (ENDED), or the session hit
    its time limit after that decision. A session stopped by the person or
    the server's shutdown is still ``stopped``, including when that stop
    arrives after the reviewer's own Ready or Done move while the claim is
    still held.
    Any other end releases the claim this run holds, with a comment.
    One whose claim another device won is ``lost`` (ADR 0224), including
    when the session exited before the periodic check saw it (ADR 0296),
    any other end ``failed`` (ADR 0220)."""
    from . import claimcheck, clients
    run = store.get(run_id)
    if run['ended_at'] is not None:
        return run  # Already recorded, by whoever saw it end first.
    workspace, task = run['workspace'], run['task']
    _remove_client_dir(run_id)  # the client has ended, or never started
    _keep_conversation(run)
    _remove_temp(run)
    _tell_moved_refs(run)
    stop_reason = run.get('stop_reason')
    if stop_reason:
        reason, stopped = stop_reason, True
    if exit_code not in (0, None) and not (stopped or lost or reason):
        clients.forget(run.get('distro'))
    state = _state_or_none(task, workspace)
    if plan := combined_review(run):
        outcome, detail = 'stopped' if stopped else 'failed', reason or 'The review did not finish'
        try:
            verdict, who = claimcheck.standing(task, workspace, session_of(run_id))
            if lost or verdict != claimcheck.HELD:
                outcome, detail = 'lost', lost or who or 'The review claim ended'
            elif not reason and exit_code in (0, None):
                text = log_tail(store.log_path(run_id), limit=20000, client=run['client'])
                outcome, detail = feature_review.finish(plan, run, text)
        except tasks.feature_branches.Moved:
            outcome, detail = 'stopped', 'the Feature changed during the review, so what it is now is reviewed again'
        except (ValueError, LookupError, git.GitError, OSError) as error:
            detail = f'Could not verify the combined review: {error}'
        finally:
            holder = (state.get('holder') or state.get('previous_holder')) if state else None
            if holder and holder.get('session') == run['session']:
                try:
                    tasks.release(task, actor=SYSTEM, workspace=workspace, expected_session=run['session'])
                except (ValueError, PermissionError):
                    pass  # another holder or the person ended this claim
            store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome=outcome, detail=detail)
            if run.get('worktree'):
                _remove_scratch(run)
        return store.get(run_id)
    # An ordinary review's own Done/Ready move is recognised before a claim-loss,
    # claim-ended stop, or session time-limit failure (ADR 0304): another claim,
    # a person move that ends the claim (ENDED), or a timeout while the reviewer
    # is still alive after a return or pass must not erase the decision.
    # Undecided reviews and hand-backs keep loss/stop/timeout. An explicit
    # request_stop (a stored reason other than the shutdown marker), and a shutdown or interrupt while this
    # run still holds the claim (Session.stop with stopped=True, claim HELD),
    # still stop.
    if (lost or reason) and (not stop_reason or stop_reason == store.DASHBOARD_SHUTDOWN):
        decided_before_stop = (
            review_decision_in_run(run)
            if state is not None and run['role'] == 'review' and not is_handback(run)
               and state.get('kind') != 'feature'
            else None)
        if decided_before_stop:
            # Yield only for claim-check and timeout causes; an explicit
            # shutdown or local interrupt while the claim is still held stays
            # stopped, matching finish's documented shutdown behaviour.
            incidental = bool(lost) or not stopped
            if not incidental and state is not None:
                verdict, _ = claimcheck.standing(task, workspace, session_of(run_id))
                incidental = verdict != claimcheck.HELD
            if incidental:
                lost, reason, stopped = None, None, False
        elif lost:
            detail = _lost(run, lost, started)
            store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome='lost', detail=detail)
            return store.get(run_id)
    if state is not None and state.get('kind') == 'feature' and not stopped:
        # A Feature's status follows its Tasks (ADR 0242), never the run's decision: a run that ended before
        # its next check, at its time limit or unwatched once its Task became one is stopped too (ADR 0250).
        reason, stopped = f'was stopped: {BECAME_FEATURE}', True
    label = runners.RUNNERS[run['client']].label if run['client'] in runners.RUNNERS else run['client']
    if (state and not stopped and not reason and run['role'] == 'landing' and exit_code in (0, None)
            and state['status'] == 'done' and not state.get('blocked')):
        error = _finish_landing(run, label, exit_code)
        if error is None:
            return store.get(run_id)
    else:
        error = None
    if run['role'] == 'mend' and not lost:
        from . import mend_log, mending
        try:  # the Tasks it filed, for the Mend log and its digest (ADR 0315)
            mend_log.collect_filed(run)
        except Exception as error:  # the run's end is recorded whatever the Board says
            print(f'[imprint] dispatcher could not list what mending {run_id} filed: {error}',
                  file=sys.stderr, flush=True)
        if not mending.holds_claim(run):
            stopped, reason = True, 'its mending reservation ended'
        if stopped or reason:
            outcome, detail = 'stopped' if stopped else 'failed', reason or 'ended without a diagnosis'
            diagnosis = mending.diagnosis_from(run, state) if outcome == 'failed' else ''
            mending.finish_claim(run, outcome, diagnosis or detail)
            mending.add_log(workspace=workspace, symptom=mending.symptom_of(run) or {
                'kind': run.get('title') or 'mend', 'task': task, 'project': run.get('project'),
                'workspace': workspace, 'device': None, 'id': None,
            }, diagnosis=diagnosis or detail, run_id=run_id, live_holder=bool(mending._refs(run).get('live_holder')),
                            outcome=outcome, detail=detail)
            mending.release_if_held(run, state)
        else:
            outcome, detail = mending.finish_mending(run, state, exit_code=exit_code)
        if outcome in ('mended', 'failed') and (symptom := mending.symptom_of(run)):
            mending.remember_attempt(symptom, run_id)
            from . import mend_ask
            mend_ask.cover(symptom, run_id)  # the symptoms the person's mending answered (ADR 0314)
        store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome=outcome, detail=detail)
        if run.get('worktree'):
            _remove_scratch(run)
        return store.get(run_id)
    reached_review = (state is not None and run['role'] == 'work' and state.get('kind') != 'feature'
                      and ((not reason and state['status'] == 'review') or moved_to_review_in_run(run)))
    # Prefer the session's own Done/Ready move over current status: a person
    # move off Done must not turn a pass into a return (ADR 0304).
    review_can_finish = (state is not None and not reason and not stopped and run['role'] == 'review'
                         and not is_handback(run) and state.get('kind') != 'feature')
    own_review_decision = review_decision_in_run(run) if review_can_finish else None
    # A session that lost its claim and exited before the periodic check still ends as lost (ADR 0296),
    # unless this run already decided the review (ADR 0304): another claim after a return is left alone.
    if state is not None and not reached_review and not own_review_decision:
        verdict, who = claimcheck.standing(task, workspace, session_of(run_id))
        if verdict == claimcheck.LOST:
            detail = _lost(run, who, True)
            store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome='lost', detail=detail)
            return store.get(run_id)
    decided_review = own_review_decision
    if decided_review is None and review_can_finish:
        decided_review = {'done': 'passed', 'ready': 'returned'}.get(state['status'])
    if state is None:
        # Nothing to release or comment on; cleanup removes its worktree, keeping the branch.
        outcome, detail = 'stopped', reason or f'ended: {GONE}'
    elif reached_review:
        # The session's own move to Review counts, whatever status the Task has now (ADR 0296).
        # A Task that became a Feature still stops as ADR 0250, even if it reached Review first.
        outcome, detail = 'review', 'moved the Task to Review'
        _, pushed = _push(run)  # so another device can review it (ADR 0238)
        if pushed:
            detail = f'{detail}; {pushed}'
    elif not reason and is_handback(run):
        outcome, detail = _shepherd_ended(run, state, label)
    elif decided_review:
        # A review may have taken in a new base or finished its merge.
        _, pushed = _push(run) if run['detail'] == BASE_UPDATED else (None, '')
        pushed = pushed or _push_unpublished(run)  # a fix it committed must reach other devices
        if decided_review == 'passed':
            outcome, detail = 'passed', 'passed the review and moved the Task to Done'
            tasks.comment(task, f"A Dispatched review ({label}) passed this Task: {run['branch']} is ready to merge.",
                          to=['user'], actor=SYSTEM, workspace=workspace, dispatch=_tag(run, outcome))
        else:
            outcome, detail = 'returned', 'found problems and sent the Task back to Ready'
            # Every paired device counts the rounds from this note (ADR 0234).
            tasks.comment(task, f'A Dispatched review ({label}) sent this Task back to Ready.', actor=SYSTEM,
                          workspace=workspace, dispatch=_tag(run, outcome))
            # Release only a claim that is still this run's: never someone else's (ADR 0304).
            # Re-read after the note: a claim taken during the write must not be released.
            current = _state_or_none(task, workspace) or state
            holder = current.get('holder') or (current.get('previous_holder') if current.get('stale') else None)
            if holder and holder['session'] in _our_sessions(task, run_id, workspace):
                try:
                    tasks.release(task, actor=SYSTEM, workspace=workspace,
                                  expected_session=holder['session'])
                except (PermissionError, ValueError):
                    pass  # the claim changed or already ended between the snapshot and the write
        if pushed:
            detail = f'{detail}; {pushed}'
        store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome=outcome, detail=detail)
        guards.after_review(store.get(run_id), outcome)
        return store.get(run_id)
    elif not reason and run['role'] == 'refine':
        outcome, detail = _refinement_ended(run, state, label, exit_code)
    else:
        if not stopped and not reason and run['role'] in ('work', 'landing') and _released_at_persons_word(run):
            stopped, reason = True, "released its claim at the person's word"
        elif not stopped and not reason and run['role'] in ('work', 'landing') and asked_in_run(run, state):
            stopped, reason = True, 'asked the person a Question, and its Task waits for the answer'
        elif not stopped and not reason and run['role'] == 'work' and (
                blocker := linked_blocker_in_run(run, state)):
            stopped, reason = True, f'linked {blocker} as a Blocker; the Task waits for it'
        outcome = 'stopped' if stopped else 'failed'
        detail = reason or error or (f'ended (exit code {exit_code}) without preparing the landing'
                            if run['role'] == 'landing' else f'ended (exit code {exit_code}) without moving the Task to Review'
                            if run['role'] == 'work' else f'ended (exit code {exit_code}) without deciding the review')
        # A holder whose process ended is Stale at once, and the Board shows it as the previous holder.
        holder = state.get('holder') or (state.get('previous_holder') if state.get('stale') else None)
        ours = _our_sessions(task, run_id, workspace)
        tail = log_tail(store.log_path(run_id), client=run['client'])
        # Only a failure that ended by itself is judged: a time limit or a stop says what it says.
        uncounted = (_uncounted(run, exit_code, tail, took_over=bool(ours - {session_of(run_id)}))
                     if outcome == 'failed' and not reason else None)
        released = False
        if holder and holder['session'] in ours and \
                (state['status'] != 'review' or run['role'] == 'review'):
            # A reviewer's release leaves it in Review; a refinement's puts it back in Backlog (ADR 0230).
            try:
                tasks.release(task, actor=SYSTEM, workspace=workspace,
                              **({'status': 'backlog'} if run['role'] == 'refine' else {}),
                              **({'expected_session': holder['session']} if run['role'] == 'landing' else {}))
                released = True
            except (PermissionError, ValueError):
                if run['role'] != 'landing':
                    raise
        text = f'The Dispatched session ({label}) {detail}.'
        published = _push_unpublished(run)
        if published:
            text += f' Istaryo {published}, so other devices can see its commits.'
        if released:
            text += ' Its claim is released.'
        if uncounted:
            text += f' This does not count toward handing the Task to you: {uncounted}.'
            runner = runners.RUNNERS.get(run['client'])
            if runner and runner.signed_out(tail):
                clients.forget(run.get('distro'))  # checked again before its next run, so it waits until signed in
                login = runner.login_with(clients.binary(runner, run.get('distro')))
                text += f' The Dispatcher starts it again once `{login}` has signed it in.'
        if tail:
            text += f'\n\nThe end of its log:\n\n{tail}'
        tasks.comment(task, text, actor=SYSTEM, workspace=workspace, dispatch=_tag(run, outcome, not uncounted))
    store.update(run_id, ended_at=time.time(), exit_code=exit_code, outcome=outcome, detail=detail)
    if read_only(run):
        _remove_scratch(run)
    if run.get('distro'):
        from . import wsl
        try:
            wsl.run(run['distro'], ['rm', '-f', wsl.pid_file(run_id)], timeout=10)
        except RuntimeError:
            pass  # A file in the distribution's /tmp; it goes with the next restart.
    ended = store.get(run_id)
    if outcome == 'failed':
        if (state and run['role'] == 'landing' and run.get('pid')
                and feature_repair.failed(ended, state, detail)):
            return ended
        guards.after_failure(ended)
    return ended


def run(task: str, *, workspace: str | None = None, client: str | None = None, minutes: float | None = None,
        on_start=None, role: str = 'work', handback: bool = False, symptom: dict | None = None,
        live_holder: dict | None = None, folder: dict | None = None) -> dict:
    """Dispatch ``task`` now, to work on it or (``role='review'``) to review
    it, and wait for its session to end: the run's record."""
    started, proc = start(task, workspace=workspace, client=client, role=role, handback=handback,
                          symptom=symptom, live_holder=live_holder, folder=folder, minutes=minutes)
    if on_start:
        on_start(started)
    return watch(started, proc, minutes=minutes)
