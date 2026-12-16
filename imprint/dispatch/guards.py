"""What bounds the Dispatcher's spending (ADR 0220, "Limits", "Failures", "Its own Tasks").

- ``dispatch.daily_limit`` sessions start a day on this device;
- after ``dispatch.failure_limit`` failures in a row, sessions that failed
  to start counted once per Task, the Dispatcher switches itself off and
  tells the person (ADR 0228 as amended); a failed deploy does not count
  (ADR 0274);
- a Task whose Dispatched sessions fail twice, for reasons of the Task's
  own, goes to the person, as does one returned by
  ``dispatch.review_rounds`` reviews (ADR 0255); each count starts again
  when the person hands the Task back (ADR 0266);
- a Task Dispatched work fed, one a Dispatched session made or moved
  while working a follow-up of the person's work (Generation 2), is never
  worked on or reviewed until the person moves or edits it, so dispatched
  work cannot feed itself without end (ADRs 0227, 0259).

A session the person stopped, or the server's shutdown, is *stopped*: it
is no failure.
"""

from __future__ import annotations

import datetime
import re
import sys
import time

from .. import tasks
from ..tasks.actors import SYSTEM
from . import store

TASK_FAILURES = 2


def limit(key: str) -> int:
    """One of the Dispatcher's limits, read afresh so a change applies on the
    next pass. A value out of its bounds (an earlier release accepted any
    number) reads as its default, and resolve reports it."""
    from ..config_schema import resolve
    return int(resolve(key)[0])


_setting = limit


def started_today(now: float | None = None) -> int:
    """Sessions started on this device since local midnight: runs whose
    client started, and runs still starting. A run refused, lost, stopped
    or failed before its client started spent no session (T-2tsmh)."""
    midnight = datetime.datetime.combine(datetime.date.fromtimestamp(now or time.time()), datetime.time()).timestamp()
    return sum(1 for run in store.recent(500)
               if run['started_at'] >= midnight and (run['pid'] is not None or run['ended_at'] is None))


def held() -> str | None:
    """Why the Dispatcher starts nothing now despite being on, or None: the
    daily limit, or a temp filesystem too full for a run (ADR 0325)."""
    limit = _setting('dispatch.daily_limit')
    if started_today() >= limit:
        return (f'{limit} Dispatched sessions started today, the daily limit (dispatch.daily_limit): '
                'more start tomorrow')
    from . import run_temp
    return run_temp.full()


def outside_failure_row(run: dict) -> bool:
    """Whether ``run`` neither counts toward nor ends a row of failures: it
    has not ended, was stopped or refused, is a deploy (ADR 0274) or is a
    mending (ADR 0311), whose diagnosis must not reset the row or change the
    facts of the ``failures`` symptom it diagnoses."""
    return (run['ended_at'] is None or run['outcome'] in ('stopped', 'refused')
            or run['role'] in store.LAND_ROLES or run['role'] == 'mend')


def failures_in_a_row() -> int:
    """Failed runs since the last success, counting only runs started after
    the Dispatcher was last switched on (``outside_failure_row`` skips the
    rest). A failed start counts once per Task in that row."""
    since = store.last_switched_on()
    count = 0
    failed_starts = set()
    for run in store.recent(100):
        if outside_failure_row(run):
            continue
        if run['started_at'] < since or run['outcome'] != 'failed':
            break
        if run['pid'] is None:
            failed_starts.add((run['workspace'], run['task']))
        else:
            count += 1
    return count + len(failed_starts)


def _handed_back(event: dict) -> bool:
    """The person taken off a Task by themselves, or by Imprint on a Shepherd's verdict (ADR 0271) or Mend's (ADR 0491)."""
    return event['kind'] == 'assigned' and 'user' in (event['data'].get('remove') or []) and (
        event['actor'] == 'user' or (event.get('actor') == 'system' and event['data'].get('by') in ('shepherd', 'mend')))


def handed_back_at(history: list[dict]) -> float:
    """When the person last took themselves off the Task, by Ready for
    pickup or by hand, or the Shepherd or Mend handed it back: what the
    Dispatcher counted before that handed the Task to them, and is settled
    (ADRs 0266, 0271, 0491). 0 when it never was."""
    return max((event['recorded_at'] for event in history if _handed_back(event)), default=0.0)


# How often the Shepherd hands one Task back before it stays with the person (ADR 0271).
SHEPHERD_HANDBACKS = 2
# The note after_review leaves when the review-round limit hands a Task to the person.
ROUNDS_HANDOFF = 'Dispatched reviews sent this Task back'


def shepherd_handbacks(history: list[dict]) -> int:
    return sum(1 for event in history if _handed_back(event) and event.get('actor') == 'system'
               and event['data'].get('by') == 'shepherd')


def awaits_shepherd(state: dict, workspace: str | None) -> bool:
    """Whether the Shepherd may judge ``state`` (ADR 0271): Ready, assigned
    to the person by the review-round limit's latest hand-off, not judged by
    a Shepherd since, handed back fewer than ``SHEPHERD_HANDBACKS`` times,
    and asking the person no Question (ADR 0256)."""
    if state['status'] != 'ready' or 'user' not in state['assignees'] or state.get('kind') == 'feature' \
            or tasks.pending_question(state):
        return False
    try:
        history = tasks.history(state['id'], workspace=workspace)
    except LookupError:
        return False
    if shepherd_handbacks(history) >= SHEPHERD_HANDBACKS:
        return False
    handoff = judged = 0.0
    for event in history:
        if event['kind'] != 'comment' or event['actor'] != 'system':
            continue
        tag = event['data'].get('dispatch')
        if ROUNDS_HANDOFF in (event['data'].get('text') or '') and not tag:
            handoff = event['recorded_at']
        elif isinstance(tag, dict) and tag.get('role') == 'shepherd':
            judged = event['recorded_at']
    return handoff > 0 and judged < handoff


def run_ends(task: str, workspace: str) -> dict[str, dict]:
    """How each Dispatched run on ``task`` ended since the person last
    handed it back (ADR 0266), by run id, on every paired device: the tags
    on Imprint's notes at the runs' ends in the Task's synced history, and
    this device's own runs (some may predate the tags), each run once (ADR
    0234). Only Imprint's own notes count."""
    try:
        history = tasks.history(task, workspace=workspace)
    except LookupError:
        history = []
    since = handed_back_at(history)
    ends = {r['id']: {'role': r['role'], 'outcome': r['outcome'], 'started': bool(r['pid']), 'counted': True}
            for r in store.runs_of(task)
            if r['ended_at'] is not None and r['ended_at'] > since and r['workspace'] == workspace}
    for event in history:
        if event['recorded_at'] <= since:
            continue
        tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event.get('actor') == 'system' else None
        if isinstance(tag, dict) and isinstance(tag.get('run'), str):
            ends[tag['run']] = {'role': tag.get('role'), 'outcome': tag.get('outcome'),
                                'started': tag.get('started') is True,
                                # A failure outside the Task (no sign-in, a crash before the claim) does not count
                                # (ADR 0255); a note without the flag, from an earlier release, counts.
                                'counted': tag.get('counted') is not False}
    return ends


def _after_failed_start(run: dict) -> None:
    """Park a Task after consecutive starts fail with the same reason here."""
    task, workspace = run['task'], run['workspace']
    since = handed_back_at(tasks.history(task, workspace=workspace))
    previous = next((r for r in store.runs_of(task)
                     if r['workspace'] == workspace and r['role'] not in store.LAND_ROLES
                     and r['id'] != run['id'] and r['ended_at'] is not None
                     and since < r['ended_at'] <= run['ended_at']), None)
    if not previous or previous['outcome'] != 'failed' or previous['pid'] is not None \
            or previous['detail'] != run['detail']:
        return
    state = tasks.get(task, workspace=workspace)
    if 'user' in state['assignees'] or state.get('holder') or state['status'] in ('done', 'cancelled'):
        return
    tasks.assign(task, add=['user'], actor=SYSTEM, workspace=workspace)
    tasks.comment(task, f'Two Dispatched starts on this Task failed for the same reason: {run["detail"]}. '
                  'The Dispatcher leaves it to you. Mark it ready for pickup, or unassign yourself, '
                  'to let agents take it again.', to=['user'], actor=SYSTEM, workspace=workspace)


def after_failure(run: dict) -> None:
    """Use separate counts for failed starts and for sessions that ran.

    Sessions that ran count only for failures of the Task's own (ADR 0255).
    """
    if run.get('pid') is None and (run.get('detail') or '').startswith('could not start: '):
        _after_failed_start(run)
        return
    failed = sum(1 for end in run_ends(run['task'], run['workspace']).values()
                 if end['outcome'] == 'failed' and end['started'] and end['counted'])
    if failed < TASK_FAILURES:
        return
    state = tasks.get(run['task'], workspace=run['workspace'])
    if 'user' in state['assignees']:
        return
    tasks.assign(run['task'], add=['user'], actor=SYSTEM, workspace=run['workspace'])
    advice = ('Unassign yourself to let Land try again.' if run.get('role') == store.LANDING_ROLE else
              'Mark it ready for pickup, or unassign yourself, to let agents take it again.')
    tasks.comment(run['task'], f'Dispatched sessions failed on this Task {failed} times, so the Dispatcher leaves it '
                  f'to you: their comments above say where each stopped. {advice}',
                  to=['user'], actor=SYSTEM, workspace=run['workspace'])


def switch_off_after_failures(run: dict) -> bool:
    """Switch the other roles of each workspace's Dispatcher on this device off, preserving Mend,
    after ``dispatch.failure_limit`` failures in a row (ADR 0237), and tell
    the person once, on the last failed Task. True when it switched off.

    A run outside the row (``outside_failure_row``: a mending, whose device
    symptoms have no Task, or a deploy, ADR 0274) never trips it, even when
    the row already meets the limit (ADR 0311)."""
    limit = _setting('dispatch.failure_limit')
    if outside_failure_row(run) or limit <= 0 or failures_in_a_row() < limit:
        return False
    from . import status
    failures = failures_in_a_row()
    switched = False
    for workspace in store.switched_on_workspaces():
        roles = store.roles(workspace)
        if roles - {'mend'}:
            status.set_roles(workspace, roles & {'mend'},
                             failure={'limit': limit, 'count': failures, 'task': run.get('task')})
            switched = True
    if not switched:
        from . import mend_work
        mend_work.tell_when_failing(run)
        return False
    tasks.comment(run['task'], f'The Dispatcher on this device switched itself off after {limit} '
                  'Dispatched sessions failed in a row. It switched off every role except Mend, which stays on if you '
                  'enabled it. The comments on the failed Tasks say why. Switch the other roles on '
                  'again from the Board when that is fixed.', to=['user'], actor=SYSTEM, workspace=run['workspace'])
    return True


def waits_for_person(task: str, generations: dict[str, int]) -> bool:
    """Whether the Dispatcher leaves ``task`` to the person (ADR 0259): it
    is a follow-up of a follow-up, Generation 2, made or moved by a
    Dispatched session that worked a follow-up, and the person has not moved
    or edited it since. ``generations`` is ``tasks.generations(workspace)``,
    read once a pass."""
    return generations.get(task, 0) >= tasks.LAST_GENERATION


# The person's changes that make a refined Task worth refining again (ADR 0230).
_PERSONS_CHANGES = ('created', 'edited', 'appended', 'moved', 'comment', 'assigned', 'tagged', 'linked')


def refined_since_change(task: str, workspace: str) -> bool:
    """Whether a Dispatched refinement started on ``task`` after the person's
    last change to it (ADR 0230): each Task is refined once, until the
    person changes it."""
    from .dispatched import REFINE_MARK
    refined = False
    for event in tasks.history(task, workspace=workspace):
        if event['kind'] == 'checkpoint' and (event['session'] or '').startswith('dispatch:') and \
                (event['data'].get('text') or '').startswith(REFINE_MARK):
            refined = True
        elif event['actor'] == 'user' and event['kind'] in _PERSONS_CHANGES:
            refined = False
    return refined


MISSING_WORK = "is not in this device's copy of the repository"
# How long after a Task's move to Review a review here waits for the branch
# before it says the work is missing: the move reaches this device before the
# push of the device that did the work (ADR 0340).
PUSH_WAIT = 600.0


def push_may_follow(state: dict, now: float | None = None) -> bool:
    """Whether a Task in Review entered it less than ``PUSH_WAIT`` ago, so
    its branch may still be on its way to the remote (ADR 0340)."""
    entered = state.get('status_at')
    if state.get('status') != 'review' or entered is None:
        return False
    return (time.time() if now is None else now) - entered < PUSH_WAIT


# How often one Task's branch is fetched at most: about once a pass (ADR 0238).
FETCH_EVERY = 60.0
# By (folder, branch) for fetch_work, and (folder, branch, 'refresh') for
# refresh_branch, so a refresh never stops fetch_work from fetching a commit
# pushed since (T-ef2d4).
_fetched: dict[tuple[str, ...], float] = {}
NO_UPSTREAM = 'no upstream'
def branch_base(task: str, workspace: str | None) -> tuple[str, str, str | None] | None:
    """The explicit base correction, or the first Dispatcher branch origin (ADR 0223)."""
    try:
        history = tasks.history(task, workspace=workspace)
    except LookupError:
        return None
    return tasks.work.checkpoint_base(history)


def branch_origin(task: str, workspace: str | None) -> tuple[str, str] | None:
    base = branch_base(task, workspace)
    return (base[0], base[1]) if base else None


def recorded_base(task: str, workspace: str | None) -> str | None:
    """The Task’s most recent explicit base, or its original Dispatcher base."""
    made = branch_origin(task, workspace)
    return made[0] if made else None


def made_from(task: str, workspace: str | None) -> str | None:
    """The commit from which the Task’s own changes start (ADR 0306)."""
    made = branch_origin(task, workspace)
    return made[1] if made else None


# The branches a project's work goes into, whatever the repository calls its
# integration branch; a Task's or Feature's own branch is never one (ADR 0268).
MAINLINES = ('dev', 'develop', 'main', 'master', 'trunk')
TASK_BRANCH = 'task/'
is_feature_branch = tasks.feature_branches.is_feature_branch


def is_task_branch(branch: str | None) -> bool:
    return bool(branch) and branch.startswith(TASK_BRANCH)


def _local_branch(path: str, name: str) -> bool:
    from . import git
    return git.result(path, 'rev-parse', '--verify', '--quiet', f'refs/heads/{name}')[0] == 0


def integration_tip(listing: dict | None, base: str, remote: str | None, branch: str | None) -> str | None:
    """Evidence for a manual Task when the release checkout is on main.

    Only the same remote's published dev counts. Never choose a write
    destination or infer that a Task explicitly targeting main has landed.
    """
    if not listing or base != 'main' or not (branch == 'dev' or is_task_branch(branch)):
        return None
    return listing['remotes'].get(f'refs/remotes/{remote or "origin"}/dev')


def project_base(folder: dict, workspace: str | None, *, network: bool = True, listing: dict | None = None) -> str:
    """The branch a new Task branch starts from (ADR 0268): the branch
    checked out in the project's folder when it is a mainline; else the
    project's base as the Board records it, the remote's default branch, or
    the first mainline, whichever this repository has as a local branch;
    else the checked-out branch, unless it is a Task's own. A detached HEAD
    gives its commit. ValueError when only a Task branch is there. Without
    ``network`` (a Board read) the remote is not asked for its default;
    ``listing`` (``git.branches``) answers what git would be asked here."""
    from . import git
    path, checked = folder['path'], folder.get('branch')
    if checked in MAINLINES:
        return checked
    candidates = []
    source = tasks.project_source(folder['project'], workspace=workspace) if folder.get('project') else None
    if source and not is_task_branch(source['base']) and not is_feature_branch(source['base']):
        candidates.append(source['base'])
    tracked = git.listed_remote(listing, checked) if listing is not None else git.upstream_remote(path, checked)
    default = git.default_branch(path, (checked and tracked) or 'origin', network=network, listing=listing)
    if default:
        candidates.append(default)
    for name in dict.fromkeys([*candidates, *MAINLINES]):
        if (not is_task_branch(name) and not is_feature_branch(name)
                and (name in listing['heads'] if listing is not None else _local_branch(path, name))):
            return name
    if checked is None:
        return folder['commit']
    if not is_task_branch(checked) and not is_feature_branch(checked):
        return checked
    kind = "a Feature's" if is_feature_branch(checked) else "a Task's"
    raise ValueError(f"{folder.get('project') or path}: its folder {path} is on {checked}, {kind} branch, and it has "
                     f"no main branch ({', '.join(MAINLINES)}) to start new work from: check one out there")


def repoint_base(task: str, expected_tip: str, workspace: str) -> dict:
    """Record the person's verified move from a Task branch to the project base."""
    from ..tasks.view import _view
    from . import folders, git

    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', expected_tip):
        raise ValueError('Supply the full hash of the published Task tip')
    handoff = tasks.handoff(task, workspace=workspace)
    state = handoff['task']
    task = state['id']

    def require_idle(current):
        if current.get('holder') or current.get('stale') or any(
                run['workspace'] == workspace and run['task'] == task for run in store.unfinished()):
            raise PermissionError(f'{task} still has a claim or run. Release it before re-pointing its base')
        if current['kind'] != 'task' or current['status'] not in ('ready', 'review'):
            raise ValueError(f'{task} must be a Task in Ready or Review')

    require_idle(state)
    origin = branch_origin(task, workspace)
    branch = tasks.clean_branch(handoff.get('branch'))
    if not origin or not is_task_branch(origin[0]) or not branch or branch == origin[0]:
        raise ValueError(f'{task} needs a recorded Task-branch base and a separate published work branch')
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        raise LookupError(folder['reason'])
    path = folder['path']
    base = tasks.clean_branch(project_base(folder, workspace))
    remote = remote_of(folder, base) if base and not is_task_branch(base) else None
    if not remote or branch == base:
        raise ValueError(f"{task}'s project needs a separate base branch that tracks a remote")
    if git.run(path, 'rev-parse', '--is-shallow-repository') == 'true':
        raise ValueError('A complete repository is required to verify the Task history')
    target = git.fetch_branch(path, remote, base) or git.remote_tip(path, remote, base)
    tip = git.fetch_branch(path, remote, branch) or git.remote_tip(path, remote, branch)
    if tip != expected_tip or git.remote_tip(path, remote, branch) != expected_tip:
        raise ValueError(f'{expected_tip} is no longer the published tip of {remote}/{branch}')
    if not target or not git.is_ancestor(path, target, tip):
        raise ValueError(f'{remote}/{branch} does not contain the fetched {remote}/{base} base')
    for prior in git.run(path, 'rev-parse', f'--disambiguate={origin[1]}').splitlines():
        if git.has_commit(path, prior) and git.is_ancestor(path, prior, tip) and not git.is_ancestor(path, prior, target):
            raise ValueError(f'{remote}/{branch} still contains work from {origin[0]} outside {remote}/{base}')

    def unchanged(conn, uid, current):
        require_idle(_view(conn).public(current))
        if any(current[key] != state[key] for key in ('id', 'project', 'status', 'checkpoints', 'last_checkpoint')):
            raise ValueError(f'{task} changed while Istaryo checked the published branches')

    return tasks.system_checkpoint(task, f'Repointed the Task base to {base} at {target}.',
                                   branch=branch, commit=tip, workspace=workspace, check=unchanged)


def start_base(folder: dict, base: str, workspace: str | None) -> tuple[str, str | None]:
    """(the base a Task's next session starts from, its commit when that had
    to be fetched), for a recorded ``base`` this device may not have (ADR
    0495). A branch only the remote has is fetched. A Task branch that is
    neither here nor on the remote landed or was given up, so the work goes
    on from the project's base. The person's own branch, a commit, and a
    remote that does not answer are no reason to change anything:
    LookupError, before anything is claimed."""
    from . import git
    path = folder['path']
    if git.upstream_remote(path, base) or (git.has_commit(path, base) if is_oid(base) else _local_branch(path, base)):
        return base, None
    if is_oid(base):
        raise LookupError(f'{base}, the commit this Task starts from, is not here')
    project = project_base(folder, workspace)
    remote = remote_of(folder, project)
    tip = git.remote_tip(path, remote, base) if remote else ''
    if tip is None:
        raise LookupError(f'{base}, the branch this Task starts from, is not here, and {remote} did not answer '
                          'whether it still has it')
    if tip:
        try:
            return base, git.fetch_branch(path, remote, base) or tip
        except git.GitError as error:
            raise LookupError(f'{base}, the branch this Task starts from, is only on {remote}, and fetching it '
                              f'failed: {error}') from error
    if not is_task_branch(base):
        raise LookupError(f'{base}, the branch this Task starts from, is neither here nor on '
                          f'{remote or "a remote"}: create it again, or cancel the Task and make one on another branch')
    return project, None


def record_start_base(task: str, gone: str, base: str, commit: str, handoff: dict, *, session: str,
                      workspace: str | None) -> None:
    """Record that ``task`` goes on from ``base`` at ``commit``, since its
    Task-branch base ``gone`` is no more (ADR 0495). Its Handoff keeps its
    branch, commit and next step. ``session`` holds the Task meanwhile."""
    def still_ours(conn, uid, state):
        if (state.get('holder') or {}).get('session') != session:
            raise PermissionError(f"{state['id']}'s claim ended before its base was recorded")

    tasks.system_checkpoint(task, f'Repointed the Task base to {base} at {commit}.', branch=handoff['branch'],
                            commit=handoff['commit'], next_step=(handoff.get('last_checkpoint') or {}).get('next'), base_gone=gone,
                            workspace=workspace, check=still_ours)
    tasks.comment(task, f'This Task began on {gone}, which is neither here nor on the remote any more, so its work '
                  f'goes on from {base}. Where the two overlap, {base} holds what landed.', to=['holder'], actor=SYSTEM,
                  workspace=workspace)


def blocker_commits(state: dict, workspace: str | None, known: dict[str, dict] | None = None) -> dict[str, str]:
    """The latest checkpoint commits of Done Blockers in this project (ADR
    0254). ``known``: Tasks by id the caller has just listed, so a read of
    many Tasks does not read the Board again for each Blocker."""
    commits = {}
    open_blockers = set(state.get('open_blockers', ()))
    for blocker in state.get('blockers', ()):
        if blocker in open_blockers:
            continue
        try:
            prerequisite = (known or {}).get(blocker) or tasks.get(blocker, workspace=workspace)
        except LookupError:
            continue  # The Blocker was deleted after this snapshot.
        commit = (prerequisite.get('last_checkpoint') or {}).get('commit')
        if prerequisite['status'] == 'done' and prerequisite['project'] == state['project'] and commit:
            commits[blocker] = commit
    return commits


def missing_from_base(path: str, target: str, commits: dict[str, str], *,
                      workspace: str | None = None, known: dict[str, dict] | None = None,
                      remote: str | None = None, fetch: bool = False,
                      project_target: str | None = None) -> list[str]:
    """Done Blockers whose work is not yet in ``target`` (ADR 0254 as amended
    by ADR 0286). ``project_target``: also accept landing in the project's
    base when the Task's recorded base is another Task's branch."""
    return [blocker for blocker, commit in commits.items()
            if not _blocker_landed(path, blocker, commit, target, workspace=workspace, known=known,
                                   remote=remote, fetch=fetch, project_target=project_target)]


def _blocker_landed(path: str, blocker: str, commit: str, target: str, *,
                    workspace: str | None, known: dict[str, dict] | None,
                    remote: str | None, fetch: bool, project_target: str | None,
                    memo: dict | None = None) -> bool:
    try:
        state = (known or {}).get(blocker) or tasks.get(blocker, workspace=workspace)
    except LookupError:
        state = {'id': blocker, 'created_at': None, 'last_checkpoint': {'commit': commit}}
    branch = (state.get('last_checkpoint') or {}).get('branch')
    # A Board read passes the base's commit: the ancestry probe landing() asks
    # then also says whether the commit is here (ADR 0303).
    work = work_commit(path, commit, branch, remote=remote, fetch=fetch,
                       tip=target if is_oid(target) else None, memo=memo)
    for tip in dict.fromkeys(t for t in (target, project_target) if t):
        # No work here (its commit and branch missing): only a recorded landing can say, as
        # landing() would after asking git again whether the commit is here.
        if recorded_landing(path, state, commit, tip) or (work is not None and landing(
                path, state, work, tip, branch=branch, remote_url=None, light=memo is not None) is not None):
            return True
    return False


def _once(memo: dict, key: tuple, compute):
    """``compute()``'s answer, or the GitError it raised, kept in ``memo``
    under ``key``: one read of many Tasks asks git each question once."""
    from . import git
    if key not in memo:
        try:
            memo[key] = (compute(), None)
        except git.GitError as error:
            memo[key] = (None, error)
    found, error = memo[key]
    if error is not None:
        raise error
    return found


def unlanded_blockers(state: dict, workspace: str | None, *, memo: dict | None = None,
                      commits: dict[str, str] | None = None, settled: dict[str, bool] | None = None) -> list[str]:
    """Done Blockers whose work this device cannot verify in the Task base
    (ADR 0254 / 0286). Board reads use local refs and never reach the
    network; dispatch refreshes the upstream before a run. ``memo``: one
    read's answers, shared by its calls, so a read of every open Task
    (Needs you) runs git once per folder, base and commit. ``commits``:
    only these of the Task's Blockers (``blocker_commits``) are checked.
    ``settled``: whether Done Tasks' work landed on the project's own base,
    as this device's landing answers say (``landing.settled``): a Task on
    that base takes them without git, and a Task on another Task's branch
    takes the landed ones (ADR 0302)."""
    commits = blocker_commits(state, workspace) if commits is None else commits
    if not commits:
        return []
    from . import feature_work
    scoped = feature_work.missing(state, commits, workspace, memo=memo)
    if scoped is not None:
        return scoped
    known_missing: list[str] = []
    if settled:
        recorded = recorded_base(state['id'], workspace)
        on_project, stacked = recorded is None, recorded is not None and is_task_branch(recorded)
        rest = {}
        for blocker, commit in commits.items():
            landed = settled.get(blocker)
            if landed and (on_project or stacked):
                continue  # its work is on the project's base, which this Task's base takes in
            if landed is False and on_project:
                known_missing.append(blocker)
                continue
            rest[blocker] = commit
        commits = rest
        if not commits:
            return known_missing
    return known_missing + _unlanded_by_git(state, workspace, memo, commits)


def _unlanded_by_git(state: dict, workspace: str | None, memo: dict | None, commits: dict[str, str]) -> list[str]:
    from . import git
    memo = {} if memo is None else memo
    try:
        found = _check_bases(state, workspace, memo)
        if found is None:
            return list(commits)
        folder, base, main = found
        path = folder['path']
        commits = {blocker: commit for blocker, commit in commits.items()
                   if (path, blocker, commit, base, main) not in _blockers_landed}
        if not commits:
            return []  # each one's work reached this base once, and stays there (ADR 0302)
        target, project_target = _check_tips(memo, path, base, main)
        into = None if is_task_branch(base) else base
        remote = _once(memo, ('remote', path, into), lambda: remote_of(folder, into))
        missing = []
        for blocker, commit in commits.items():
            key = ('landed', path, blocker, commit, target, project_target)
            if _once(memo, key, lambda b=blocker, c=commit: _blocker_landed(
                    path, b, c, target, workspace=workspace, known=None,
                    remote=remote, fetch=False, project_target=project_target, memo=memo)):
                if len(_blockers_landed) >= LANDING_KEPT:
                    _blockers_landed.clear()
                _blockers_landed.add((path, blocker, commit, base, main))
            else:
                missing.append(blocker)
        return missing
    except git.GitError:
        return list(commits)


def _check_bases(state: dict, workspace: str | None, memo: dict) -> tuple[dict, str, str | None] | None:
    """The folder and base ``_unlanded_by_git`` checks ``state``'s Blockers
    in, and the project's base when that base is another Task's branch; None
    when the project has no folder here. Raises GitError (once per read)."""
    from . import folders, git
    folder = _once(memo, ('folder', state['project'], workspace), lambda: folders.resolve(state['project'], workspace))
    if not folder['ok']:
        return None
    path = folder['path']
    base = recorded_base(state['id'], workspace) or _once(
        memo, ('base', path, folder['project'], workspace),
        lambda: project_base(folder, workspace, network=False, listing=_listing(memo, path)))
    main = None
    if is_task_branch(base):
        try:
            main = _once(memo, ('project_base', path, folder['project'], workspace),
                         lambda: project_base(folder, workspace, network=False, listing=_listing(memo, path)))
        except (git.GitError, ValueError):
            main = None
    return folder, base, main


def _check_tips(memo: dict, path: str, base: str, main: str | None) -> tuple[str, str | None]:
    """The commits of ``base`` and ``main`` (``_check_bases``) the Blocker
    check compares the work with, read once per read. A Task branch that is
    not here leaves the project's base alone: work on it is landed, and the
    Task's next start moves there when the branch is gone (ADR 0495)."""
    from . import git
    project_target = _once(memo, ('tip', path, main), lambda: _tip(memo, path, main)) if main else None
    try:
        target = _once(memo, ('tip', path, base), lambda: _tip(memo, path, base))
    except git.GitError:
        if project_target is None:
            raise
        return project_target, None
    return target, project_target


def blocker_tips(state: dict, workspace: str | None, memo: dict) -> tuple[str, set[str]] | None:
    """The folder and the base commits ``unlanded_blockers`` compares
    ``state``'s Blockers' work with in a read sharing ``memo``, resolved as it
    resolves them (the same ``memo`` keys, so no git question twice); None
    when it asks git nothing about their work (no folder here, or git cannot
    say where the base is). Landing on a Needs-you read asks about a Blocker's
    commit only at one of these (ADR 0303)."""
    from . import git
    try:
        found = _check_bases(state, workspace, memo)
        if found is None:
            return None
        folder, base, main = found
        tips = _check_tips(memo, folder['path'], base, main)
    except (git.GitError, ValueError):
        return None
    return folder['path'], {tip for tip in tips if tip}


# Blockers whose work reached a Task's base, by (folder, Blocker, its commit,
# the base's name, the project's base when that is another Task's branch).
# Work that reached a base stays in it, so a read asks git only about the
# rest; a project whose base changes (dev to main) asks again. Through WSL
# each Blocker cost three to five git calls on every read (ADR 0302).
_blockers_landed: set[tuple] = set()


def _listing(memo: dict, path: str) -> dict | None:
    """One listing of the repository's branches (``git.branches``) that a
    read's Tasks share; None when git cannot give it (an older git without
    these fields), and each question is then asked as before."""
    from . import git
    try:
        return _once(memo, ('branches', path), lambda: git.branches(path))
    except git.GitError:
        return None


def _tip(memo: dict, path: str, base: str) -> str:
    """The base's commit as ``base_tip(refresh=False)`` gives it, read from
    the read's listing of the repository's branches."""
    from . import git
    listing = _listing(memo, path)
    found = git.listed_tip(listing, base) if listing is not None else None
    return found if found is not None else git.base_tip(path, base, refresh=False)[0]


# Whether work is in a base tip, by (folder, work commit, tip, task id): once
# both commits are here the answer never changes for that tip, so it is kept
# for the process, and a read asks git again only when the base moves.
_landing_cache: dict[tuple[str, str, str, str], tuple[str, str] | None] = {}
LANDING_KEPT = 5000

# Whether a commit is in a tip's history, by (folder, commit, tip commit):
# both commits were here when it was answered, and the answer never changes,
# so landing and the Blocker check of one read, and later reads, share it.
_ancestry: dict[tuple[str, str, str], bool] = {}


class Deferred(Exception):
    """A Board read would ask git a second question about one commit: the
    answer is left to the background refresh (ADR 0303)."""


def is_oid(name: str | None) -> bool:
    """Whether ``name`` is a full commit id rather than a ref."""
    return bool(name) and len(name) in (40, 64) and all(c in '0123456789abcdef' for c in name)


def known_history(path: str, commit: str, tip: str) -> bool | None:
    """``in_history``'s kept answer, without asking git; None when there is none."""
    return _ancestry.get((path, commit, tip))


def in_history(path: str, commit: str, tip: str, *, memo: dict | None = None) -> bool | None:
    """Whether ``commit`` is in ``tip``'s history (``tip`` a commit id), in one
    git call that also says whether ``commit`` is here at all: None when it is
    not, which is not kept for the process, so a fetch that brings it is seen
    next time; ``memo`` (one read's) keeps it for the read, so landing and the
    Blocker check ask it once (ADR 0303)."""
    from . import git
    key = (path, commit, tip)
    if key in _ancestry:
        return _ancestry[key]
    absent = ('absent', path, commit)
    if memo is not None and absent in memo:
        return None
    code, _, err = git.result(path, 'merge-base', '--is-ancestor', commit, tip)
    if code == 128:
        if memo is not None:
            memo[absent] = True
        return None  # not a commit here: the tip is one, so it is ``commit`` that is missing
    if code not in (0, 1):
        raise git.GitError((err or f'git exited with {code}').splitlines()[-1])
    if len(_ancestry) >= LANDING_KEPT:
        _ancestry.clear()
    _ancestry[key] = code == 0
    return code == 0


def work_commit(path: str, commit: str | None, branch: str | None, *,
                remote: str | None = None, fetch: bool = False, tip: str | None = None,
                memo: dict | None = None) -> str | None:
    """The commit to treat as the Task's work: ``commit`` when it is in this
    repository, else the tip of ``branch`` (fetched from ``remote`` when
    ``fetch``) so a rewritten or squash-merged history still has a tip to
    compare (ADR 0286). ``tip``: the base's commit the caller compares the
    work with next; whether ``commit`` is in its history then also says
    whether it is here, in the one git call ``landing`` would ask (ADR 0303).
    ``memo``: one read's, which keeps a missing ``commit`` for the read."""
    from . import git
    if commit and (in_history(path, commit, tip, memo=memo) is not None if tip else git.has_commit(path, commit)):
        return commit
    if not branch:
        return None
    if fetch and remote:
        try:
            git.fetch_branch(path, remote, branch)
        except git.GitError:
            pass
    for ref in ((f'refs/remotes/{remote}/{branch}', f'refs/heads/{branch}') if remote
                else (f'refs/heads/{branch}',)):
        tip = git.tip_of(path, ref)
        if tip:
            return tip
    return None


def _evidence_needles(task_id: str, branch: str | None) -> list[str]:
    """Strings a landing commit's message may carry: the Task id, its branch,
    and the ``Task/<id>`` form GitHub squash titles use."""
    needles = [task_id]
    if branch and branch not in MAINLINES:
        needles.append(branch)
    short = task_id[2:] if task_id.startswith('T-') else task_id
    if short:
        needles.append(f'Task/{short}')
        needles.append(f'task/{short}')
    return needles


def _reverts(message: str) -> bool:
    """Whether a commit's message says it reverts: ``Revert "…"``, a
    ``revert(…)`` subject, or git's ``This reverts commit``."""
    subject = (message.strip().splitlines() or [''])[0].lower()
    return subject.startswith('revert') or 'this reverts commit' in message.lower()


# How many commits naming a Task landing compares its work with, newest first.
EVIDENCE_KEPT = 3


def _merge_evidence(path: str, task_id: str, base: str, *, branch: str | None,
                    created_at: float | None, remote_url: str | None) -> list[str]:
    """Commits in ``base`` that name the Task, newest first, back to the
    newest one that reverts (what came before a revert is no longer in);
    else a merged GitHub PR's merge commit for its branch; empty when there
    is no such evidence."""
    from . import git, prs
    named = []
    for sha, message in git.naming_log(path, base, _evidence_needles(task_id, branch), since=created_at):
        if _reverts(message):
            return named[:EVIDENCE_KEPT]
        named.append(sha)
    if named:
        return named[:EVIDENCE_KEPT]
    if not remote_url or not branch or not prs.available():
        return []
    # Not optional (ADR 0326): a held answer would be kept as "not landed" until the base moves.
    pr = prs.pull_request(remote_url, branch, optional=False)
    if not pr or pr.get('state') != 'MERGED':
        return []
    oid = (pr.get('mergeCommit') or {}).get('oid') if isinstance(pr.get('mergeCommit'), dict) else None
    if oid and git.has_commit(path, oid) and git.is_ancestor(path, oid, base):
        return [oid]
    return []


def _own_starts(path: str, work: str, tip: str, made: str | None) -> list[str]:
    """Where the Task's own changes start: the commit its branch was made
    from, when that is in the work's history (another Task's branch it was
    stacked on included), then the work's merge base with ``tip`` (ADR 0306)."""
    from . import git
    starts = []
    if made and git.has_commit(path, made) and in_history(path, made, work):
        starts.append(git.run(path, 'rev-parse', '--verify', f'{made}^{{commit}}'))
    code, out, _ = git.result(path, 'merge-base', tip, work)
    if code == 0 and is_oid(out) and out not in starts:
        starts.append(out)
    return starts


def _already_in(path: str, task_id: str, work: str, tip: str, *, branch: str | None, created_at: float | None,
                remote_url: str | None, made: str | None, light: bool = False) -> tuple[str, str] | None:
    """How a Task's work that is not in ``tip``'s history is in it all the
    same, judged by the Task's own changes, not everything since the full
    merge base, which carries a stacked parent's commits (ADR 0306):
    ``evidence``, a commit naming the Task (or its merged pull request),
    back to the newest revert, at or after which the own changes keep its
    tree; ``content``, the own changes leave ``tip``'s tree as it is;
    ``rebased``, every own commit has a verified match in ``tip``.
    None when none holds. ``light`` (a Blocker check on a Board
    read): without a naming commit, ask nothing more about the work; the
    background's landing answer settles the rest (ADR 0303)."""
    from . import git
    evidence = _merge_evidence(path, task_id, tip, branch=branch, created_at=created_at, remote_url=remote_url)
    if light and not evidence:
        return None
    starts = _own_starts(path, work, tip, made)
    if not starts:
        return None
    for at in dict.fromkeys([tip, *evidence]):
        # At the tip, the evidence lets later changes to the same lines win; at a naming commit, it
        # finds the work as it landed before a later change moved its code elsewhere.
        if evidence and any(git.holds_changes(path, at, work, since=start, ours_wins=True) for start in starts):
            return 'evidence', evidence[0] if at == tip else at
    if any(git.holds_changes(path, tip, work, since=start) for start in starts):
        return 'content', tip
    needles = _evidence_needles(task_id, branch)
    if rebased := git.rebased_into(path, tip, work, start=starts[0], needles=needles, since=created_at):
        return 'rebased', rebased
    return None


def recorded_landing(path: str, task: dict, reviewed: str | None, target: str) -> str | None:
    """The recorded landing of this reviewed revision, when it is on this target.

    The reviewed commit itself may be absent here after isolation and branch
    removal. The system's landing note proves which revision it integrated.
    """
    from . import git
    record = task.get('landing_commit') or {}
    source, landed = record.get('reviewed'), record.get('commit')
    if not (reviewed and isinstance(source, str)
            and (source == reviewed or (len(reviewed) >= 7 and source.startswith(reviewed)))
            and isinstance(landed, str)):
        return None
    if is_oid(target):
        return landed if in_history(path, landed, target) else None
    return landed if git.has_commit(path, landed) and git.is_ancestor(path, landed, target) else None


def landing(path: str, task: str | dict, work: str, base: str, *,
            branch: str | None = None, created_at: float | None = None,
            remote_url: str | None = None, once: bool = False,
            made: str | None = None, light: bool = False) -> tuple[str, str] | None:
    """How ``work`` of ``task`` is already in ``base``, or None (ADRs 0286, 0306).

    Returns ``(kind, through)``: ``kind`` is ``ancestor`` when ``work`` (or a
    recorded landing commit) is in ``base``'s history; otherwise, judged by
    the Task's own changes since ``made`` (the commit its branch was made
    from) or its merge base, ``evidence`` when a commit naming the Task (or
    its merged PR) is in ``base`` and bringing them in with ``-Xours``
    changes nothing there or at that commit, ``content`` when bringing them
    in changes nothing in ``base``, and ``rebased`` when ``base`` holds a
    verified match for each own commit. ``through`` is the
    commit the note can cite. ``once`` (a Board read): ask git one question
    about ``work``, its ancestry, and raise ``Deferred`` rather than a
    second (ADR 0303). ``light``: judge work outside the history only through
    a commit naming the Task, and keep no "not landed" found that way.
    """
    from . import git
    task_id = task if isinstance(task, str) else task.get('id') or ''
    if not isinstance(task, str):
        branch = branch or (task.get('last_checkpoint') or {}).get('branch')
        created_at = created_at if created_at is not None else task.get('created_at')
        if landed := recorded_landing(path, task, work, base):
            return 'ancestor', landed
    if not work or not base:
        return None
    # Key by the tip OID, never a symbolic ref name: Deploy passes
    # refs/remotes/<remote>/<into>, and a later fetch that advances that tip
    # must recompute (ADR 0286). Caching None against the ref name stuck.
    tip = git.tip_of(path, base)
    if not tip:
        return None  # not cached: a fetch may bring it, so asked again next read
    key = (path, work, tip, task_id)
    if key in _landing_cache:
        return _landing_cache[key]  # both commits were here when it was answered
    here = in_history(path, work, tip)  # the one question, which also says whether ``work`` is here
    if here is None:
        return None  # not cached: a fetch may bring it, so asked again next read
    found: tuple[str, str] | None = None
    if here:
        found = ('ancestor', work)
    else:
        if once:
            raise Deferred(f'{task_id}: whether its own changes are in {tip[:12]}')
        found = _already_in(path, task_id, work, tip, branch=branch, created_at=created_at,
                            remote_url=remote_url, made=made, light=light)
        if light and found is None:
            return None  # not kept: the full check may still find it
    if len(_landing_cache) >= LANDING_KEPT:
        _landing_cache.clear()
    _landing_cache[key] = found
    return found


def landed(path: str, task: str | dict, work: str, base: str, *,
           branch: str | None = None, created_at: float | None = None,
           remote_url: str | None = None, made: str | None = None) -> bool:
    """Whether a Task's work is in ``base``, as ``landing`` judges it (ADRs 0286, 0306)."""
    return landing(path, task, work, base, branch=branch, created_at=created_at,
                   remote_url=remote_url, made=made) is not None


def remote_of(folder: dict, base: str | None = None) -> str | None:
    """The remote Task branches travel through (ADR 0238): the one ``base``
    tracks here, else the one the folder's checked-out branch tracks."""
    from . import git
    for branch in dict.fromkeys(b for b in (base, folder.get('branch')) if b):
        remote = git.upstream_remote(folder['path'], branch)
        if remote:
            return remote
    return None


def fetch_work(task: str, folder: dict, workspace: str, handoff: dict) -> str | None:
    """Fetch the Handoff's branch when its last commit is not here (ADR
    0238), at most once a pass for a branch. None when the commit is here
    or the fetch ran; otherwise why it could not (``NO_UPSTREAM`` when the
    base tracks no remote). A failed fetch is logged, and the caller goes on
    with what is here."""
    from . import git
    commit, branch = handoff.get('commit'), handoff.get('branch')
    if not commit or not branch or git.has_commit(folder['path'], commit):
        return None
    from . import feature_work
    base = recorded_base(task, workspace)
    remote = feature_work.upstream(folder, base, workspace) if is_feature_branch(base) else remote_of(folder, base)
    if not remote:
        return NO_UPSTREAM
    key, now = (folder['path'], branch), time.monotonic()
    if key in _fetched and now - _fetched[key] < FETCH_EVERY:
        return None
    _fetched[key] = now
    try:
        git.fetch_branch(folder['path'], remote, branch)
    except git.GitError as error:
        print(f'[imprint] dispatcher could not fetch {branch} from {remote}: {error}', file=sys.stderr, flush=True)
        return f'fetching {branch} from {remote} failed: {error}'
    return None


def refresh_branch(path: str, remote: str, branch: str) -> None:
    """Fetch ``branch`` from ``remote`` even when its known commits are here:
    its remote tip can be ahead of every checkpoint this device has (T-ef2d4,
    T-cyhks). At most once a ``FETCH_EVERY`` for a branch, and not right after
    ``fetch_work`` fetched it. A failed fetch is logged, and the caller goes
    on with the remote-tracking ref it has."""
    from . import git
    now = time.monotonic()
    own = (path, branch, 'refresh')
    if any(key in _fetched and now - _fetched[key] < FETCH_EVERY for key in ((path, branch), own)):
        return
    _fetched[own] = now
    try:
        git.fetch_branch(path, remote, branch)
    except git.GitError as error:
        print(f'[imprint] dispatcher could not fetch {branch} from {remote}: {error}', file=sys.stderr, flush=True)


def takeover(state: dict, folder: dict, workspace: str, *, doing: str = 'take this Stale Task over',
             wait_for_push: bool = False) -> tuple[bool, dict]:
    """Whether this device can take ``state`` over (ADR 0223): it has no
    commit yet, or its Handoff's last commit is here, fetched first from
    the remote when it is not (ADR 0238). When it cannot, the Task gets one
    comment saying so, and is left to the device that has the work.
    ``wait_for_push`` (a review): while the Task entered Review only
    minutes ago and this device can fetch, the comment waits, since the
    push may still follow (ADR 0340). Returns (whether to take it, its
    Handoff)."""
    from . import git
    handoff = tasks.handoff(state['id'], workspace=workspace)
    commit = handoff.get('commit')
    base = recorded_base(state['id'], workspace) if commit else None
    why = None
    if is_feature_branch(base):
        from . import feature_work
        try:
            feature_work.fetch_pair(folder, base, handoff, workspace)
        except git.GitError as error:
            return False, {**handoff, 'fetch_error': str(error)}
    elif commit:
        why = fetch_work(state['id'], folder, workspace, handoff)
    if not commit or git.has_commit(folder['path'], commit):
        return True, handoff
    if wait_for_push and why != NO_UPSTREAM and push_may_follow(state):
        return False, handoff  # a later pass fetches again
    marker = f'{commit[:12]} {MISSING_WORK}'
    said = any(e['kind'] == 'comment' and e['actor'] == 'system' and marker in e['data'].get('text', '')
               for e in tasks.history(state['id'], workspace=workspace))
    if not said:
        unpushed = (" This project's branch has no upstream here, so the work was not pushed anywhere this "
                    'device can fetch it from.' if why == NO_UPSTREAM else '')
        tasks.comment(state['id'], f"The Dispatcher on this device did not {doing}: its last commit "
                      f"{marker} (branch {handoff.get('branch') or 'unknown'}), so it is left to the device that has "
                      f"the work, or to you once that commit is pushed and fetched here.{unpushed}",
                      actor=SYSTEM, workspace=workspace)
    return False, handoff


# What the one comment and the Needs-you row of a quiet holder's Task say (ADR 0316).
QUIET_WORK = 'exists only on this device'


def quiet_work(state: dict, workspace: str | None, *, memo: dict | None = None) -> str | None:
    """The commit of a Stale Task's work when it exists only on this device:
    the Handoff's last commit, else the tip of its branch here, on no
    remote-tracking branch of the project's repository (ADR 0316). None when
    the project has no folder here, the work is on a remote-tracking branch,
    there is neither a commit nor a local branch, or the commit is not here
    (``takeover``'s rule then applies). Local reads only, never a fetch."""
    from . import folders, git
    memo = {} if memo is None else memo
    folder = _once(memo, ('folder', state['project'], workspace), lambda: folders.resolve(state['project'], workspace))
    if not folder['ok']:
        return None
    handoff = tasks.handoff(state['id'], workspace=workspace)
    commit, branch = handoff.get('commit'), handoff.get('branch')
    try:
        with git.local_reads(git.TIMEOUT):
            work = git.tip_of(folder['path'], commit) if commit else \
                git.tip_of(folder['path'], f'refs/heads/{branch}') if branch else None
            if not work:
                return None
            code, out, _ = git.result(folder['path'], 'for-each-ref', '--count=1', f'--contains={work}',
                                      '--format=%(refname)', 'refs/remotes')
    except git.GitError:
        return None
    return work if code == 0 and not out else None


def quiet_said(state: dict, workspace: str | None) -> bool:
    """Whether the Task has its one comment for its current Stale claim (ADR 0316)."""
    since = (state.get('previous_holder') or {}).get('since') or 0
    return any(e['kind'] == 'comment' and e['actor'] == 'system' and e['recorded_at'] >= since
               and QUIET_WORK in e['data'].get('text', '') for e in tasks.history(state['id'], workspace=workspace))


def leave_quiet_holder(state: dict, workspace: str | None, *, memo: dict | None = None) -> bool:
    """Whether agents taking work unasked leave a Stale Task to the person
    (ADR 0316): its holder runs on this device (the caller checks its
    lease) and its work exists only here. The Task then gets one comment
    to the person for this Stale claim, which Needs you shows."""
    work = quiet_work(state, workspace, memo=memo)
    if not work:
        return False
    if not quiet_said(state, workspace):
        holder = state.get('previous_holder') or {}
        branch = tasks.handoff(state['id'], workspace=workspace).get('branch') or 'no branch'
        try:
            tasks.comment(state['id'], f"{tasks.label(holder) if holder else 'Its holder'} still holds this Task in a "
                          f'session running on this device, quiet long enough for its claim to go Stale. Its work '
                          f'({branch} @ {work[:12]}) {QUIET_WORK}: no remote-tracking branch has it. Agents taking '
                          'work unasked leave it until that session pushes it or releases the Task, or you mark '
                          'the Task Ready for pickup; an agent you ask can still claim it.',
                          to=['user'], actor=SYSTEM, workspace=workspace)
        except (LookupError, PermissionError, ValueError):
            pass  # The Task changed meanwhile: it is still left alone this time.
    return True


def worker_client(state: dict, workspace: str) -> str | None:
    """The client of the session that did the Task's work."""
    worked_by = state.get('worked_by')
    if not worked_by:
        return None
    claims = [e for e in tasks.history(state['id'], workspace=workspace)
              if e['kind'] in ('claimed', 'moved') and e['session'] == worked_by and e.get('client')]
    return tasks.client_id(claims[-1]['client']) if claims else None


def reviewer(state: dict, choices: list[str], workspace: str, place: str | None = None) -> str | None:
    """The client that reviews ``state`` (ADR 0221): a Review pin when it is
    allowed and did not do the work; else the next allowed one in the
    Rotation of ``workspace`` at ``place`` other than the worker (ADR 0261,
    amended for per-role clients); else that client in a fresh session. An
    unavailable Review pin falls back to the Rotation with the same skip."""
    return choose_reviewer(worker_client(state, workspace), choices, workspace, place)


def choose_reviewer(did: str | None, choices: list[str], workspace: str, place: str | None = None) -> str | None:
    """Apply the same pin and Rotation to the principal worker of a Task or Feature."""
    from . import clients
    others = any(client != did for client in choices)
    pinned = clients.role_pin(workspace, 'review')
    if pinned:
        if pinned in choices and pinned != did:
            return pinned
        if pinned == did and others:
            return clients.default(choices, workspace=workspace, place=place, skip={did}, rotate_only=True)
        if pinned not in choices:
            if others:
                return clients.default(choices, workspace=workspace, place=place, skip={did}, rotate_only=True)
            return did if did in choices else None
        return pinned if pinned in choices else None
    if others:
        return clients.default(choices, workspace=workspace, place=place, skip={did})
    return did if did in choices else None


def after_review(run: dict, outcome: str) -> None:
    """A Task sent back by ``dispatch.review_rounds`` reviews, counted on
    every paired device, goes to the person (ADRs 0221, 0234, 0255).

    A late-recorded return still writes its round note and counts; the
    automatic hand-off is skipped when another session already holds the
    Task, it has left Ready, or the return being recorded is no longer the
    operative Board move that put it there (ADR 0304). Ready, no live
    holder, and that operative Ready placement are checked in the same
    write as the assignment, so a claim or a Done-then-Ready cycle between
    the count and the assign cannot still hand the Task over."""
    if outcome != 'returned':
        return
    returned = sum(1 for end in run_ends(run['task'], run['workspace']).values()
                   if end['role'] == 'review' and end['outcome'] == 'returned')
    if returned < max(1, limit('dispatch.review_rounds')):
        return

    # The Ready placement that put the Task in Ready (status_at): a later
    # Done→Ready updates it, and a same-status Ready move does not, so match
    # that event — not this run's latest Ready move (ADR 0304).
    from . import claimcheck
    from .dispatched import session_of
    history = tasks.history(run['task'], workspace=run['workspace'])
    ours = claimcheck.holders(history, session_of(run['id']))

    def still_operative_return(_conn, _uid, state):
        if 'user' in state['assignees'] or state.get('holder') or state['status'] != 'ready':
            raise PermissionError(f"{state['id']} is no longer at this return's Ready placement")
        status_at = state.get('status_at')
        if status_at is None:
            raise PermissionError(f"{state['id']} is no longer at this return's Ready placement")
        for event in history:
            if event['recorded_at'] != status_at:
                continue
            if (event['kind'] == 'moved' and event.get('session') in ours
                    and event['data'].get('status') == 'ready'
                    and event['recorded_at'] >= run['started_at']):
                return
            raise PermissionError(f"{state['id']} is no longer at this return's Ready placement")
        raise PermissionError(f"{state['id']} is no longer at this return's Ready placement")

    try:
        tasks.assign(run['task'], add=['user'], actor=SYSTEM, workspace=run['workspace'],
                     check=still_operative_return)
    except PermissionError:
        return
    tasks.comment(run['task'], f'Dispatched reviews sent this Task back {returned} times, so the Dispatcher leaves '
                  'it to you: the reviews above say what they found. Mark it ready for pickup, or unassign yourself, '
                  'to let agents take it again.',
                  to=['user'], actor=SYSTEM, workspace=run['workspace'])
