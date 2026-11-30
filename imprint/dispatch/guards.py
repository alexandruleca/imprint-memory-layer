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
    next pass; its default when the value set is out of its bounds (an
    earlier release accepted any number), with a warning."""
    from ..config_schema import SETTINGS_BY_KEY, resolve
    try:
        return int(resolve(key)[0])
    except (ValueError, TypeError) as error:
        default = int(SETTINGS_BY_KEY[key].default)
        print(f'[imprint] dispatcher uses {key} = {default}, its default: {error}', file=sys.stderr, flush=True)
        return default


_setting = limit


def started_today(now: float | None = None) -> int:
    """Sessions started on this device since local midnight: runs whose
    client started, and runs still starting. A run refused, lost, stopped
    or failed before its client started spent no session (T-2tsmh)."""
    midnight = datetime.datetime.combine(datetime.date.fromtimestamp(now or time.time()), datetime.time()).timestamp()
    return sum(1 for run in store.recent(500)
               if run['started_at'] >= midnight and (run['pid'] is not None or run['ended_at'] is None))


def held() -> str | None:
    """Why the Dispatcher starts nothing now despite being on, or None."""
    limit = _setting('dispatch.daily_limit')
    if started_today() >= limit:
        return (f'{limit} Dispatched sessions started today, the daily limit (dispatch.daily_limit): '
                'more start tomorrow')
    return None


def failures_in_a_row() -> int:
    """Failed runs since the last success, counting only runs started after
    the Dispatcher was last switched on; stopped and refused runs do not
    count. A failed start counts once per Task in that row. A deploy
    neither counts nor ends the row (ADR 0274)."""
    since = store.last_switched_on()
    count = 0
    failed_starts = set()
    for run in store.recent(100):
        if run['ended_at'] is None or run['outcome'] in ('stopped', 'refused') or run['role'] == 'deploy':
            continue
        if run['started_at'] < since or run['outcome'] != 'failed':
            break
        if run['pid'] is None:
            failed_starts.add((run['workspace'], run['task']))
        else:
            count += 1
    return count + len(failed_starts)


def _handed_back(event: dict) -> bool:
    """The person taken off a Task by themselves, or by Imprint on a Shepherd's verdict (ADR 0271)."""
    return event['kind'] == 'assigned' and 'user' in (event['data'].get('remove') or []) and (
        event['actor'] == 'user' or (event['actor'] == 'system' and event['data'].get('by') == 'shepherd'))


def handed_back_at(history: list[dict]) -> float:
    """When the person last took themselves off the Task, by Ready for
    pickup or by hand, or the Shepherd handed it back: what the Dispatcher
    counted before that handed the Task to them, and is settled (ADRs 0266,
    0271). 0 when it never was."""
    return max((event['recorded_at'] for event in history if _handed_back(event)), default=0.0)


# How often the Shepherd hands one Task back before it stays with the person (ADR 0271).
SHEPHERD_HANDBACKS = 2
# The note after_review leaves when the review-round limit hands a Task to the person.
ROUNDS_HANDOFF = 'Dispatched reviews sent this Task back'


def shepherd_handbacks(history: list[dict]) -> int:
    return sum(1 for event in history if _handed_back(event) and event['actor'] == 'system')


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
        tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event['actor'] == 'system' else None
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
                     if r['workspace'] == workspace and r['role'] != 'deploy'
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
    tasks.comment(run['task'], f'Dispatched sessions failed on this Task {failed} times, so the Dispatcher leaves it '
                  'to you: their comments above say where each stopped. Mark it ready for pickup, or unassign '
                  'yourself, to let agents take it again.', to=['user'], actor=SYSTEM, workspace=run['workspace'])


def switch_off_after_failures(run: dict) -> bool:
    """Switch every role of every workspace's Dispatcher on this device off
    after ``dispatch.failure_limit`` failures in a row (ADR 0237), and tell
    the person once, on the last failed Task. True when it switched off."""
    limit = _setting('dispatch.failure_limit')
    if limit <= 0 or failures_in_a_row() < limit:
        return False
    from . import status
    for workspace in store.switched_on_workspaces():
        status.set_roles(workspace, set())
    tasks.comment(run['task'], f'The Dispatcher on this device switched itself off, every role, after {limit} '
                  'Dispatched sessions failed in a row; the comments on their Tasks say why. Switch its roles on '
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


# How often one Task's branch is fetched at most: about once a pass (ADR 0238).
FETCH_EVERY = 60.0
_fetched: dict[tuple[str, str], float] = {}
NO_UPSTREAM = 'no upstream'
_BASE_BRANCH = re.compile(r', (?:made from|base) (\S+) at [0-9a-f]{7,64}\.$')


def recorded_base(task: str, workspace: str | None) -> str | None:
    """The branch the Dispatcher made the Task's branch from, as its first
    checkpoint says (ADR 0223); None when it did not make it."""
    for event in tasks.history(task, workspace=workspace):
        if event['kind'] == 'checkpoint' and (event['session'] or '').startswith('dispatch:'):
            made = _BASE_BRANCH.search(event['data'].get('text') or '')
            if made:
                return made.group(1)
    return None


# The branches a project's work goes into, whatever the repository calls its
# integration branch; a Task's own branch is never one (ADR 0268).
MAINLINES = ('dev', 'develop', 'main', 'master', 'trunk')
TASK_BRANCH = 'task/'


def is_task_branch(branch: str | None) -> bool:
    return bool(branch) and branch.startswith(TASK_BRANCH)


def _local_branch(path: str, name: str) -> bool:
    from . import git
    return git.result(path, 'rev-parse', '--verify', '--quiet', f'refs/heads/{name}')[0] == 0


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
    if source:
        candidates.append(source['base'])
    tracked = git.listed_remote(listing, checked) if listing is not None else git.upstream_remote(path, checked)
    default = git.default_branch(path, (checked and tracked) or 'origin', network=network, listing=listing)
    if default:
        candidates.append(default)
    for name in dict.fromkeys([*candidates, *MAINLINES]):
        if not is_task_branch(name) and (name in listing['heads'] if listing is not None else _local_branch(path, name)):
            return name
    if checked is None:
        return folder['commit']
    if not is_task_branch(checked):
        return checked
    raise ValueError(f"{folder.get('project') or path}: its folder {path} is on {checked}, a Task's branch, and it has "
                     f"no main branch ({', '.join(MAINLINES)}) to start new work from: check one out there")


def task_base(state: dict, folder: dict, workspace: str | None) -> str:
    """The base of a Task's branch: the one its first dispatch made it from,
    or for a new one the project's base (``project_base``)."""
    return recorded_base(state['id'], workspace) or project_base(folder, workspace)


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


def missing_from_base(path: str, target: str, commits: dict[str, str]) -> list[str]:
    from . import git
    return [blocker for blocker, commit in commits.items()
            if not git.has_commit(path, commit) or not git.is_ancestor(path, commit, target)]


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
                      commits: dict[str, str] | None = None) -> list[str]:
    """Done Blockers whose commits this device cannot verify in the Task base.
    Board reads use local refs and never reach the network; dispatch
    refreshes the upstream before a run. ``memo``: one read's answers,
    shared by its calls, so a read of every open Task (Needs you) runs git
    once per folder, base and commit. ``commits``: only these of the Task's
    Blockers (``blocker_commits``) are checked."""
    from . import folders, git
    commits = blocker_commits(state, workspace) if commits is None else commits
    if not commits:
        return []
    memo = {} if memo is None else memo
    folder = _once(memo, ('folder', state['project'], workspace), lambda: folders.resolve(state['project'], workspace))
    if not folder['ok']:
        return list(commits)
    path = folder['path']
    try:
        base = recorded_base(state['id'], workspace) or _once(
            memo, ('base', path, folder['project'], workspace),
            lambda: project_base(folder, workspace, network=False, listing=_listing(memo, path)))
        target = _once(memo, ('tip', path, base), lambda: _tip(memo, path, base))
        return [blocker for blocker, commit in commits.items() if not _landed(memo, path, commit, target)]
    except git.GitError:
        return list(commits)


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


# Whether a commit is in a base's history, by (folder, commit, the base tip's
# commit): once both commits are here the answer never changes, so it is
# kept for the process, and a read asks git again only when the base moves.
_ancestry: dict[tuple[str, str, str], bool] = {}
ANCESTRY_KEPT = 5000


def _landed(memo: dict, path: str, commit: str, target: str) -> bool:
    from . import git
    key = (path, commit, target)
    if key not in _ancestry:
        if not _once(memo, ('here', path, commit), lambda: git.has_commit(path, commit)):
            return False  # not on this device yet: a fetch may bring it, so asked again next read
        if len(_ancestry) >= ANCESTRY_KEPT:
            _ancestry.clear()
        _ancestry[key] = git.is_ancestor(path, commit, target)
    return _ancestry[key]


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
    remote = remote_of(folder, recorded_base(task, workspace))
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


def takeover(state: dict, folder: dict, workspace: str, *, doing: str = 'take this Stale Task over') -> tuple[bool, dict]:
    """Whether this device can take ``state`` over (ADR 0223): it has no
    commit yet, or its Handoff's last commit is here, fetched first from
    the remote when it is not (ADR 0238). When it cannot, the Task gets one
    comment saying so, and is left to the device that has the work.
    Returns (whether to take it, its Handoff)."""
    from . import git
    handoff = tasks.handoff(state['id'], workspace=workspace)
    commit = handoff.get('commit')
    why = fetch_work(state['id'], folder, workspace, handoff) if commit else None
    if not commit or git.has_commit(folder['path'], commit):
        return True, handoff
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


def worker_client(state: dict, workspace: str) -> str | None:
    """The client of the session that did the Task's work."""
    worked_by = state.get('worked_by')
    if not worked_by:
        return None
    claims = [e for e in tasks.history(state['id'], workspace=workspace)
              if e['kind'] in ('claimed', 'moved') and e['session'] == worked_by and e.get('client')]
    return tasks.client_id(claims[-1]['client']) if claims else None


def reviewer(state: dict, choices: list[str], workspace: str, place: str | None = None) -> str | None:
    """The client that reviews ``state`` (ADR 0221): the next allowed one in
    the Rotation of ``workspace`` at ``place`` other than the client that
    did the work (ADR 0261), else that client in a fresh session."""
    from . import clients
    did = worker_client(state, workspace)
    if any(client != did for client in choices):
        return clients.default(choices, workspace=workspace, place=place, skip={did})
    return did if did in choices else None


def after_review(run: dict, outcome: str) -> None:
    """A Task sent back by ``dispatch.review_rounds`` reviews, counted on
    every paired device, goes to the person (ADRs 0221, 0234, 0255)."""
    if outcome != 'returned':
        return
    returned = sum(1 for end in run_ends(run['task'], run['workspace']).values()
                   if end['role'] == 'review' and end['outcome'] == 'returned')
    if returned < max(1, limit('dispatch.review_rounds')):
        return
    state = tasks.get(run['task'], workspace=run['workspace'])
    if 'user' not in state['assignees']:
        tasks.assign(run['task'], add=['user'], actor=SYSTEM, workspace=run['workspace'])
        tasks.comment(run['task'], f'Dispatched reviews sent this Task back {returned} times, so the Dispatcher leaves '
                      'it to you: the reviews above say what they found. Mark it ready for pickup, or unassign yourself, '
                      'to let agents take it again.',
                      to=['user'], actor=SYSTEM, workspace=run['workspace'])
