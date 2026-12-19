"""Land approved Tasks on their recorded base (ADRs 0239, 0291 and 0295).

Land uses Git to merge and push work a Dispatched review passed or the
person moved to Done. It requests a Dispatched landing session when that
work is stacked or conflicts with its base.

The merge happens in a throwaway detached worktree on ``<remote>/<base>``:
a fast-forward when the base has not moved, otherwise a merge commit made
with the repository's own git identity. The push is never forced, and the
person's checkout and local branches are never touched. A push the remote
rejects because the base moved meanwhile is tried again on the next pass.

A deploy that fails (the remote unreachable, the base gone from it) tells
the person once, with git's reason, on Needs you, and counts toward no
limit: it is no Dispatched session. The run records where the Task's
branch and its base stood, here and on the remote, and this device tries
that Task again only when one of them moves, the Task gets a checkpoint or
moves, or the person acts on it; never because time passed. A Task whose
base is another Task's branch is never deployed into it, and waits for the
person (ADR 0274), unless its work is already in the project's main base
through a squash, cherry-pick or pull-request merge (ADR 0286). A lasting
refusal (Task branch as base, no upstream remote, or a default branch not
allowed) is not tried again until the Task changes or
``dispatch.deploy_branches`` lists the base for Land (ADR 0280); a
Dispatcher pass re-checks a Task-branch base for that already-in landing.

Land can also take a GitHub pull request approved for the exact base and
head being merged. The remote's default branch requires explicit listing
in ``dispatch.deploy_branches``. A device migrated from Shepherd alone
lands only approved pull requests into non-default branches. A pass
resolves each project's remote once for PR lookup, and a merged, closed
or missing PR is not asked again until the Task changes (ADR 0280); until
then a pass checks nothing else about that Task either.

Where Land cannot push directly, a Task a Dispatched review passed gets
one pull request (ADR 0290). Without ``gh`` or on a non-GitHub host it waits
for the person with a link under Needs you.

Land waits for a Task's Blockers to land (ADR 0282): a Blocker not
Done, or Done in the same project with its last checkpoint commit not yet
in ``<remote>/<base>``, the branch the merge goes into (ADR 0254's rule).
Such a Task waits, with no run, no comment and no failure, and the
Dispatcher's status says what it waits for; it is merged on the first pass
that finds its Blockers there. This copy's refs are read every pass; the
remote is fetched for it at most every ``PROBE_EVERY``.
"""

from __future__ import annotations

import json
import sys
import time
import uuid

from .. import adr_landing, tasks
from ..tasks.actors import SYSTEM
from . import (base_ci, feature_trials, feature_work, folders, git, github, guards, landing_session, merge_repo,
               pr_landing, prs, store, worktrees)

# A branch's ADRs are numbered, and the index merged, as Land merges it (ADR 0305).
adr_landing.configure(git.command, git.GitError, network=git.inherited_network,
                      private=git.private_for)

NO_REMOTE = 'cannot deploy it: its base branch tracks no remote here'
PR_ONLY_REFUSED = 'will not land it without an approved pull request'
DEFAULT_REFUSED = "will not deploy it: its base is the remote's default branch"
NOT_HERE = 'cannot deploy it: its last commit is not in this copy of the repository'
TASK_BASE = "will not deploy it: its base is another Task's branch"
FEATURE_LANDS = 'will not deploy it: its Feature lands as a whole on a Feature branch'
BASE_GONE = 'cannot deploy it: its base branch is gone from the remote'
FAILED = 'could not deploy it'
# How often, at most, the Dispatcher asks a remote whether a held Task's branch or base moved there (ADR 0274).
PROBE_EVERY = 300.0
_probed: dict[str, float] = {}  # by failed deploy run: when the remote was last asked
_base_fetched: dict[tuple[str, str, str], float] = {}  # by (folder, remote, base): when a waiting Task last fetched it
_REJECTED = ('[rejected]', 'non-fast-forward', 'fetch first', 'failed to update ref', 'cannot lock ref', 'stale info')
# Lasting refusals: skip the Task in candidates until it, or deploy_branches, changes (ADRs 0280, 0290).
_LASTING = (TASK_BASE, FEATURE_LANDS, NO_REMOTE, DEFAULT_REFUSED, PR_ONLY_REFUSED, *pr_landing.LASTING)
# Settled pull requests (merged, closed, or none) remembered until the Task changes (ADR 0280).
_settled_prs: dict[str, tuple[float, str | None, dict | None]] = {}
# By Task id: its change stamp when a refusal said before pull requests were possible was let through once (ADR 0290).
_pr_retried: dict[str, float] = {}


def _tag(event: dict) -> dict | None:
    tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event['actor'] == 'system' else None
    return tag if isinstance(tag, dict) else None


def waiting(history: list[dict]) -> bool:
    """Whether a Done Task waits for Land: after its last move to Done, either
    a Dispatched review passed it or the person moved it to Done, and no
    deploy has landed it since (ADR 0295)."""
    done = [i for i, e in enumerate(history) if e['kind'] == 'moved' and e['data'].get('status') == 'done']
    if not done:
        return False
    last = done[-1]
    since = [_tag(e) for e in history[last:]]
    passed = any(t and t.get('role') == 'review' and t.get('outcome') == 'passed' for t in since)
    person = history[last]['actor'] == 'user'
    deployed = any(t and t.get('role') in store.LAND_ROLES and t.get('outcome') == 'deployed' for t in since)
    return (passed or person) and not deployed


def candidates(workspace: str, *, pull_requests: bool = False, probe: bool = False) -> list[dict]:
    """The workspace's Tasks waiting to be deployed, oldest first: Done ones a
    Dispatched review passed or the person moved to Done (``via`` review) and,
    with ``pull_requests``, Tasks in Review or Done whose GitHub pull request
    is approved (``via`` pr), leaving out blocked Tasks and those whose
    Blockers have not landed. ``probe``: the Dispatcher's pass, which may ask
    a remote whether a held Task's branch or base moved there, or fetch the base a
    waiting Task's Blockers should be in; a Board read never reaches the
    network."""
    return lined_up(workspace, pull_requests=pull_requests, probe=probe)[0]


def lined_up(workspace: str, *, pull_requests: bool = False,
             probe: bool = False) -> tuple[list[dict], list[dict]]:
    """``candidates``, and the Tasks held back by a block or by unlanded
    Blockers, oldest first, each with ``waits_for`` (the Blockers' ids, if
    any) and ``waits`` (what the status shows)."""
    found, held_back = [], []
    kept = tasks.keeping(workspace)
    pr_only = pull_requests and store.pr_only(workspace)
    # One folder resolve and remote URL per project for this pass (ADR 0280).
    remotes: dict[str, str | None] = {}
    for state in [*tasks.listing(status='done', workspace=workspace),
                  *(tasks.listing(status='review', workspace=workspace) if pull_requests else [])]:
        if state.get('kind') == 'feature':
            continue  # Features have no branch to land (ADR 0295)
        if state.get('holder') or tasks.kept_away(state, kept):
            continue
        try:
            history = tasks.history(state['id'], workspace=workspace)
        except LookupError:
            continue  # deleted meanwhile
        if state['status'] == 'done' and waiting(history):
            if not tasks.handoff(state['id'], workspace=workspace).get('commit'):
                continue  # nothing to land: no branch or checkpoint (ADR 0295)
            via = 'review'
        elif pull_requests and not state.get('holder') and not _deployed_since_moved(history):
            via = 'pr'
        else:
            continue
        shared = feature_work.destination(state)
        if shared and via == 'pr':
            continue  # approval of a pull request cannot replace a Feature Task's review
        if block := state.get('blocked'):
            held_back.append({**state, 'via': via, 'waits_for': [], 'waits': f"blocked: {block['reason']}"})
            continue
        if state['status'] == 'done' and 'user' in state['assignees'] and any(
                end['role'] == landing_session.ROLE and end['outcome'] == 'failed'
                for end in guards.run_ends(state['id'], workspace).values()):
            continue  # Land handed this Task back after a failed landing session.
        if via == 'pr' and _settled_without_pr(state, workspace, history):
            continue  # nothing to land until the Task changes: no Blocker, hold or git check (ADR 0280)
        blockers = unlanded(state, workspace, probe=probe)
        if blockers:
            held_back.append({**state, 'via': via, 'waits_for': blockers, 'waits': waits_text(blockers)})
            continue  # merged on the first pass that finds them in its base (ADR 0282)
        if _held(state, workspace, history, probe=probe) or \
                _lasting_hold(state, workspace, history, probe=probe, via=via, remotes=remotes):
            continue  # failed or lasting refusal, and nothing relevant changed (ADRs 0274, 0280)
        if shared:
            found.append({**state, 'via': via})
            continue  # any pull request belongs to the whole Feature
        noted = pr_landing.noted_head(history) if via == 'review' else None
        held_pr = noted and pr_landing.held(
            state, history, _remote_url(state['project'], workspace, remotes), _task_stamp(history))
        pr = None
        if pull_requests and (via == 'pr' or held_pr or (via == 'review' and not noted and pr_only)):
            answer = (prs.pull_request(_remote_url(state['project'], workspace, remotes), noted[1]) if held_pr
                      else _pull_request(state, workspace, history, remotes))
            if prs.approved(answer):
                pr = answer
        if (via == 'pr' or held_pr) and not pr:
            continue
        found.append({**state, 'via': via, **({'approved_pr': pr, 'held_pr': bool(held_pr),
                         'pr_remote': _remote_url(state['project'], workspace, remotes) or ''} if pr else {})})
    return sorted(found, key=lambda s: s['status_at']), sorted(held_back, key=lambda s: s['status_at'])


def waits_text(blockers: list[str]) -> str:
    """What the Dispatcher's status says of a Task deploy leaves for its Blockers."""
    names = blockers if len(blockers) < 3 else [', '.join(blockers[:-1]), blockers[-1]]
    return f"waits for {' and '.join(names)} to land"


def _feature_hold(state: dict, base: str | None, workspace: str) -> bool:
    """Never redirect a managed Task to the project base, even after opt-out."""
    if not guards.is_feature_branch(base):
        return tasks.feature_branches.blocks_task_landing(state, workspace)
    entry = feature_work.destination(state)
    return not (entry and entry['branch'] == base and entry.get('landing') != 'landed'
                and tasks.feature_branches.enabled())


def _target(state: dict, workspace: str, *, network: bool = True) -> tuple[str, str, str] | None:
    """The folder, base and remote a deploy of the Task merges into, found
    as ``deploy`` finds them; None where ``deploy`` would stop before
    merging (no folder here, no base, a Task's branch as base, no remote)
    and says why itself. Without ``network`` the remote is not asked for its
    default branch."""
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        return None
    try:
        base = guards.recorded_base(state['id'], workspace) or guards.project_base(folder, workspace, network=network)
    except (ValueError, git.GitError):
        return None
    # A new Feature with no branch yet checks its outside Blockers on the project base.
    if not base or guards.is_task_branch(base) or (guards.is_feature_branch(base)
                                                   and _feature_hold(state, base, workspace)):
        return None
    remote = (feature_work.upstream(folder, base, workspace) if guards.is_feature_branch(base)
              else guards.remote_of(folder, base))
    return (folder['path'], base, remote) if remote else None


def unlanded(state: dict, workspace: str, *, probe: bool = False,
             at: tuple[str, str, str] | None = None) -> list[str]:
    """The Task's Blockers that have not landed (ADR 0282, by ADR 0254's
    rule): those not Done, then the Done ones of its project whose last
    checkpoint commit is not in ``<remote>/<base>``, where a deploy would
    merge it. This copy's refs say, without the network; with ``probe``, a
    Blocker they do not show there fetches the base, at most every
    ``PROBE_EVERY`` for a base, and asks again. ``at``: the folder, base
    and remote ``deploy`` found and just fetched. A Task deploy could not
    merge anywhere waits only for Blockers not Done: ``deploy`` says why it
    cannot."""
    waits = list(state.get('open_blockers') or ())
    commits = {blocker: commit for blocker, commit in guards.blocker_commits(state, workspace).items()
               if blocker not in waits}
    if not commits:
        return waits
    scoped = feature_work.missing(state, commits, workspace, refresh=bool(at),
                                  probe=_fetch_base if probe and not at else None)
    if scoped is not None:
        return waits + scoped
    target = at or _target(state, workspace, network=probe)
    if target is None:
        return waits
    path, base, remote = target
    # Deploy / probe may fetch a vanished checkpoint's Task-branch tip so
    # evidence+noop can clear a squash-landed Blocker (ADR 0286); Board
    # reads leave fetch off.
    fetch = bool(probe or at)
    missing = _missing(path, f'refs/remotes/{remote}/{base}', commits,
                       workspace=workspace, remote=remote, fetch=fetch)
    if missing and probe and at is None and _fetch_base(path, remote, base):
        missing = _missing(path, f'refs/remotes/{remote}/{base}', commits,
                           workspace=workspace, remote=remote, fetch=fetch)
    return waits + missing


def _missing(path: str, ref: str, commits: dict[str, str], *,
             workspace: str | None = None, remote: str | None = None,
             fetch: bool = False) -> list[str]:
    """The Blockers whose work is not in ``ref``; all of them when git
    cannot tell (``ref`` not here yet). With ``fetch``, a missing
    checkpoint OID uses the Blocker's Task-branch tip after fetching it."""
    try:
        return guards.missing_from_base(path, ref, commits, workspace=workspace,
                                       remote=remote, fetch=fetch)
    except git.GitError:
        return list(commits)


def _fetch_base(path: str, remote: str, base: str) -> bool:
    """Fetch ``base`` from ``remote`` for Tasks that wait for their
    Blockers, at most every ``PROBE_EVERY``: whether it was fetched now. A
    failed fetch leaves them waiting and is tried at the next probe."""
    key, now = (path, remote, base), time.time()
    if now - _base_fetched.get(key, 0.0) < PROBE_EVERY:
        return False
    _base_fetched[key] = now
    try:
        git.fetch_branch(path, remote, base)
    except git.GitError as error:
        print(f'[imprint] dispatcher could not fetch {remote}/{base} to see whether Blockers landed: {error}',
              file=sys.stderr, flush=True)
        return False
    return True


def _held(state: dict, workspace: str, history: list[dict], *, probe: bool = False) -> bool:
    """Whether this device's last deploy of the Task failed and nothing moved
    since (ADR 0274): no checkpoint (a new reviewed commit), no move, nothing
    the person did, and neither the Task's branch nor its base moved, in
    this copy (read every time, without the network) or, with ``probe``, on
    the remote (asked at most every ``PROBE_EVERY``). A remote that could
    not be asked when the deploy failed and answers now counts as moved. A
    failure recorded before its refs were is tried once more."""
    last = next((run for run in store.runs_of(state['id'])
                 if run['role'] in store.LAND_ROLES and run['workspace'] == workspace and run['ended_at'] is not None), None)
    if last is None or last['outcome'] != 'failed':
        return False
    if _changed_since(history, last['ended_at']):
        return False
    try:
        stood = json.loads(last['refs'] or '')
    except ValueError:
        return False
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        return True  # no folder here: nothing to deploy from, nor to look at
    where = (folder['path'], stood['remote'], last['base'], last['branch'])
    here = _refs_here(*where)
    if here is not None and here != stood.get('here'):
        return False
    now = time.time()
    if not probe or now - max(last['ended_at'], _probed.get(last['id'], 0.0)) < PROBE_EVERY:
        return True
    _probed[last['id']] = now
    there = _refs_there(*where)
    return there is None or there == stood.get('there')


def _refs_here(path: str, remote: str, base: str, branch: str | None) -> dict[str, str] | None:
    """Where the base and the Task's branch stand in this copy: the base's
    remote-tracking ref and the branch's local and remote-tracking refs, by
    name (a missing ref is left out); None when git cannot tell. No network."""
    names = [f'refs/remotes/{remote}/{base}']
    if branch and branch != base:
        names += [f'refs/heads/{branch}', f'refs/remotes/{remote}/{branch}']
    try:
        code, out, _ = git.result(path, 'for-each-ref', '--format=%(refname) %(objectname)', *names)
    except git.GitError:
        return None
    found = dict(line.split(' ', 1) for line in out.splitlines() if ' ' in line) if code == 0 else None
    return None if found is None else {name: found[name] for name in names if name in found}


def _refs_there(path: str, remote: str, base: str, branch: str | None) -> dict[str, str] | None:
    """What ``remote`` says its base and the Task's branch point at, by name
    (a branch it does not have is left out); None when it cannot be asked."""
    names = [f'refs/heads/{base}', *([f'refs/heads/{branch}'] if branch and branch != base else [])]
    try:
        code, out, _ = git.result(path, 'ls-remote', remote, *names, network=True)
    except git.GitError:
        return None
    found = {ref: commit for commit, _, ref in (line.partition('\t') for line in out.splitlines())} \
        if code == 0 else None
    return None if found is None else {name: found[name] for name in names if name in found}


def _stood(path: str, remote: str, base: str, branch: str | None) -> str:
    """Where a failed deploy's base and branch stood, here and on the remote, for ``_held``."""
    return json.dumps({'remote': remote, 'here': _refs_here(path, remote, base, branch),
                       'there': _refs_there(path, remote, base, branch)})

def _changed_since(history: list[dict], since: float) -> bool:
    """Whether a checkpoint, a move or anything the person did came after ``since``."""
    return any(event['recorded_at'] > since
               and (event['actor'] == 'user' or event['kind'] in ('checkpoint', 'moved')) for event in history)

def _deploy_branches() -> str:
    from ..config_schema import resolve
    return str(resolve('dispatch.deploy_branches')[0] or '')

def _listed_branches() -> set[str]:
    return {b.strip() for b in _deploy_branches().split(',') if b.strip()}

def _lasting_hold(state: dict, workspace: str, history: list[dict], *, probe: bool = False,
                  via: str = 'review', remotes: dict[str, str | None] | None = None) -> bool:
    """Whether a lasting refusal was already said and nothing relevant changed
    (ADR 0280): Task branch as base, no upstream remote, a default branch
    not allowed, or what a pull request could not do (ADR 0290).
    ``dispatch.deploy_branches`` listing the base again lets Deploy retry;
    the Shepherd alone never clears that hold. A Dispatcher pass (``probe``)
    re-checks a Task-branch base for work already in the project's main base
    (ADR 0286). A reviewed Task refused for its base while no pull request
    could be opened gets one try once one can (``_pr_retry``)."""
    for event in reversed(history):
        if event['kind'] != 'comment' or event['actor'] != 'system':
            continue
        text = event['data'].get('text', '')
        marker = next((m for m in _LASTING if m in text), None)
        if marker is None:
            continue
        if _changed_since(history, event['recorded_at']):
            return False
        if marker == FEATURE_LANDS:
            # The person can opt out or disable branches without editing this Task.
            return _feature_hold(state, guards.recorded_base(state['id'], workspace), workspace)
        if marker == DEFAULT_REFUSED:
            # "(remote/base)" follows the marker in the comment deploy wrote.
            after = text.split(DEFAULT_REFUSED, 1)[-1]
            base = after[after.find('/') + 1:after.find(')')].strip() if '/' in after and ')' in after else ''
            if base and base in _listed_branches() and 'land' in store.roles(workspace) and not store.pr_only(workspace):
                return False
        if marker == TASK_BASE and probe and _already_in_project_base(state, workspace):
            return False
        if marker == PR_ONLY_REFUSED and not store.pr_only(workspace):
            return False
        if marker in (DEFAULT_REFUSED, PR_ONLY_REFUSED, TASK_BASE) and via == 'review' and \
                _pr_retry(state, workspace, history, remotes if remotes is not None else {}):
            return False
        return True
    return False


def _pr_retry(state: dict, workspace: str, history: list[dict], remotes: dict[str, str | None]) -> bool:
    """Whether a reviewed Task Deploy refused for its base, said when no pull
    request could be opened (before ADR 0290, or without ``gh`` then), is let
    through to ``deploy`` once at its present change now that one can: once a
    process, so a base Deploy still refuses costs one try, not one a pass."""
    if state.get('status') != 'done' or not prs.available():
        return False
    stamp = _task_stamp(history)
    if _pr_retried.get(state['id']) == stamp:
        return False
    if not pr_landing.possible({**state, 'via': 'review'}, _remote_url(state['project'], workspace, remotes)):
        return False
    _pr_retried[state['id']] = stamp
    return True


# How work outside the base's history is in it all the same, as the already-in note says (ADR 0306).
_ALREADY_IN = {'evidence': 'squash/cherry-pick', 'content': 'with the same changes', 'rebased': 'rebased'}


def _already_in_project_base(state: dict, workspace: str) -> bool:
    """Whether the Task's work is already in the project's main base, so a
    Task-branch recorded base can still get Deploy's already-in note
    (ADR 0286)."""
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        return False
    handoff = tasks.handoff(state['id'], workspace=workspace)
    branch, commit = handoff.get('branch'), handoff.get('commit')
    try:
        main = guards.project_base(folder, workspace)
    except ValueError:
        return False
    remote = guards.remote_of(folder, main)
    path = folder['path']
    try:
        if remote:
            git.fetch_branch(path, remote, main)
        if branch and branch != main:
            guards.fetch_work(state['id'], folder, workspace, handoff)
        work = guards.work_commit(path, commit, branch, remote=remote, fetch=bool(remote and branch))
        if not work:
            return False
        target = f'refs/remotes/{remote}/{main}' if remote else f'refs/heads/{main}'
        if not git.has_commit(path, target if remote else main):
            target = git.base_tip(path, main, refresh=False)[0]
        url = ''
        if remote:
            code, out, _ = git.result(path, 'remote', 'get-url', remote)
            url = out.strip() if code == 0 else ''
        return guards.landed(path, state, work, target, branch=branch, remote_url=url or None,
                             made=guards.made_from(state['id'], workspace))
    except git.GitError:
        return False


def _deployed_since_moved(history: list[dict]) -> bool:
    moved = [i for i, e in enumerate(history) if e['kind'] == 'moved']
    return any((t := _tag(e)) and t.get('role') in store.LAND_ROLES and t.get('outcome') == 'deployed'
               for e in history[moved[-1] if moved else 0:])


def _branch_of(history: list[dict]) -> str | None:
    """The Task's branch from its latest checkpoint, without another history read."""
    for event in reversed(history):
        if event['kind'] == 'checkpoint' and not event['data'].get('landing') and event['data'].get('branch'):
            return event['data']['branch']
    return None

def _task_stamp(history: list[dict]) -> float:
    """When the Task last changed in a way that should reopen a settled PR lookup."""
    return max((event['recorded_at'] for event in history
                if not event['data'].get('landing') and
                (event['actor'] == 'user' or event['kind'] in ('checkpoint', 'moved'))), default=0.0)

def _remote_url(project: str, workspace: str, remotes: dict[str, str | None]) -> str | None:
    """The project's upstream remote URL, resolved once per pass into ``remotes``."""
    if project in remotes:
        return remotes[project]
    folder = folders.resolve(project, workspace)
    if not folder.get('ok'):
        remotes[project] = None
        return None
    remote = git.upstream_remote(folder['path'], folder.get('branch')) or 'origin'
    code, url, _ = git.result(folder['path'], 'remote', 'get-url', remote)
    remotes[project] = url.strip() if code == 0 else None
    return remotes[project]

def _settled_without_pr(state: dict, workspace: str, history: list[dict]) -> bool:
    """Whether ``_pull_request`` settled the Task's lookup, at its current change
    stamp and branch, on no pull request or a merged or closed one. Until the
    Task changes it has no pull request to land, so a pass leaves it out before
    its Blocker, hold and git checks: hundreds of Done Tasks landed by hand or
    on a host without pull requests would otherwise cost each pass minutes."""
    held = _settled_prs.get(state['id'])
    if held is None or held[0] != _task_stamp(history):
        return False
    return held[1] == (_branch_of(history) or tasks.handoff(state['id'], workspace=workspace).get('branch'))


def _pull_request(state: dict, workspace: str, history: list[dict] | None = None,
                  remotes: dict[str, str | None] | None = None) -> dict | None:
    """The GitHub pull request of the Task's branch, asked of the project's remote.

    A merged or closed PR, or none, is remembered until the Task changes so the
    Shepherd's pass does not resolve the folder again (ADR 0280). Open ones keep
    ``prs.pull_request``'s short TTL. ``remotes`` caches one URL per project per pass.
    """
    history = history if history is not None else tasks.history(state['id'], workspace=workspace)
    branch = _branch_of(history) or tasks.handoff(state['id'], workspace=workspace).get('branch')
    if not branch:
        return None
    stamp = _task_stamp(history)
    held = _settled_prs.get(state['id'])
    if held and held[0] == stamp and held[1] == branch:
        return held[2]
    cache = remotes if remotes is not None else {}
    url = _remote_url(state['project'], workspace, cache)
    if not url:
        return None
    found = prs.pull_request(url, branch)
    if found is None and prs.unanswered(url, branch):
        return None  # GitHub did not answer, or the gate held it (ADR 0326): ask again, never settle it
    if found is None or found.get('state') in ('MERGED', 'CLOSED'):
        _settled_prs[state['id']] = (stamp, branch, found)
    else:
        _settled_prs.pop(state['id'], None)
    return found

def reset() -> None:
    """Forget settled pull requests, landing answers and when waiting Tasks fetched their base (tests)."""
    _settled_prs.clear()
    guards._landing_cache.clear()
    _base_fetched.clear()
    _pr_retried.clear()
    pr_landing.reset()


def _merge_link(folder: dict, remote: str | None, base: str, branch: str | None) -> str:
    """Where the person merges it: its pull request, else a GitHub compare page, else its branch."""
    url = ''
    if remote:
        code, out, _ = git.result(folder['path'], 'remote', 'get-url', remote)
        url = out.strip() if code == 0 else ''
    pr = prs.pull_request(url, branch) if url else None
    pr = pr if (pr or {}).get('state') == 'OPEN' else None
    link = (pr or {}).get('url') or (prs.compare_url(url, base, branch) if url else None)
    return f'Merge it: {link}' if link else f'Merge {branch or "its branch"} into {base}.'


def _allowed(base: str, default: str | None, *, never_default: bool = False) -> bool:
    """Deploy pushes to the remote's default branch only when the person lists
    it (ADR 0239); the Shepherd never does (``never_default``, ADR 0270)."""
    listed = _listed_branches()
    if base in listed and not never_default:
        return True
    if default is not None:
        return base != default
    return False  # an unknown default must never implicitly authorize a push


def _said(task: str, workspace: str, marker: str, *, since_moved: bool = False) -> bool:
    """Whether Imprint already wrote ``marker`` on the Task: ever, or with
    ``since_moved`` since the Task's last move."""
    history = tasks.history(task, workspace=workspace)
    moved = [i for i, e in enumerate(history) if e['kind'] == 'moved'] if since_moved else []
    return any(e['kind'] == 'comment' and e['actor'] == 'system' and marker in e['data'].get('text', '')
               for e in history[moved[-1] if moved else 0:])


def _say_once(task: str, workspace: str, marker: str, text) -> None:
    """Comment once to the person why a Task waits, until the reason changes.
    ``text`` may be a function, called only when the comment is written."""
    if not _said(task, workspace, marker):
        tasks.comment(task, text() if callable(text) else text, to=['user'], actor=SYSTEM, workspace=workspace)


def _note(task: str, workspace: str, run_id: str, outcome: str, text: str, *, to=(),
          reviewed: str | None = None, landed: str | None = None) -> None:
    dispatch = {'run': run_id, 'role': 'land', 'outcome': outcome, 'started': False}
    if reviewed and landed:
        dispatch['landing'] = {'reviewed': reviewed, 'commit': landed}
    tasks.comment(task, text, to=list(to), actor=SYSTEM, workspace=workspace, dispatch=dispatch)


def _record(run_id: str, state: dict, workspace: str, started: float, outcome: str, detail: str,
            branch: str | None, base: str | None, refs: str | None = None) -> dict:
    """A deploy in the device's run record, ended as it is written: it holds
    no session and counts toward neither concurrency, the daily limit nor
    ``dispatch.failure_limit``; a failed one keeps where its branch and base
    stood (``refs``, ADR 0274)."""
    return store.add({'id': run_id, 'workspace': workspace, 'task': state['id'], 'title': state['title'],
                      'project': state['project'], 'client': 'imprint', 'role': 'land', 'session': None,
                      'started_at': started, 'ended_at': time.time(), 'outcome': outcome, 'detail': detail,
                      'pid': None, 'branch': branch, 'base': base, 'refs': refs})


def _landing_plan(path: str, state: dict, history: list[dict], *, into: str, target: str, work: str,
                  stacked: list[str], own: list[dict], branch: str | None,
                  pr_remote: tuple[str, str] | None = None, merge: str | None = None) -> dict:
    """Retain an existing PR's head when its commits are an exact prefix of this plan."""
    if pr_remote and (noted := pr_landing.noted_head(history)):
        remote, url = pr_remote
        head = noted[1]
        pr = prs.find(url, head, optional=False)  # a landing in progress (ADR 0326)
        if pr and pr['state'] == 'OPEN' and pr.get('baseRefName') == into and not pr.get('isCrossRepository'):
            tip = pr_landing._remote_tip(path, remote, head)
            if tip and tip == pr.get('headRefOid'):
                if not stacked and head == branch and tip == work:
                    return landing_session.plan(into, target, work, stacked, own, pr_head=head, pr_tip=tip)
                if stacked and head == pr_landing.land_branch(state['id'], branch, state['title']):
                    sources = landing_session.picked_sources(path, target, tip)
                    if sources and sources == [commit['sha'] for commit in own[:len(sources)]]:
                        return landing_session.plan(into, target, work, stacked, own, pr_head=head, pr_tip=tip,
                                                    prefix=len(sources))
    return landing_session.plan(into, target, work, stacked, own, merge=merge)


def _message(branch: str, task: str) -> str:
    return f'Merge {branch} ({task})'


def _numbered(renumbered: dict[str, str]) -> str:
    return '; its ADRs numbered as they landed: ' + ', '.join(
        f'{old[:4]} → {new[:4]}' for old, new in renumbered.items()) if renumbered else ''


def _waiting_to_land(task: str, workspace: str, *, at: tuple[str, str, str]) -> bool:
    current = tasks.get(task, workspace=workspace)
    return bool(current.get('blocked') or unlanded(current, workspace, at=at))


def deploy(state: dict, workspace: str, *, pr_only: bool = False, start_landing=None,
           ci_deferred: set[tuple[str, str, str]] | None = None) -> dict | None:
    """Deploy one Task: its run record, or None when it was left for now
    (no folder here, nowhere to push, blocked, Blockers not in the base yet,
    a push to retry on the next pass).
    A device migrated from Shepherd alone may land only approved pull
    requests into non-default branches. A Task in Review it merges moves to Done."""
    task = state['id']
    if tasks.get(task, workspace=workspace).get('blocked'):
        return None
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        return None
    path = folder['path']
    handoff = tasks.handoff(task, workspace=workspace)
    branch, commit = handoff.get('branch'), handoff.get('commit')
    try:
        recorded = guards.recorded_base(task, workspace)
        base = recorded or guards.project_base(folder, workspace)
    except ValueError:
        base = None  # only a Task branch checked out there (ADR 0268)
    if not commit or not base:
        return None
    current = handoff['task']
    shared = guards.is_feature_branch(base)
    if _feature_hold(current, base, workspace):
        _say_once(task, workspace, FEATURE_LANDS,
                  f'The Dispatcher on this device {FEATURE_LANDS}. '
                  'Check the recorded Feature branch and the Feature branches setting.')
        return None
    if shared and (current['status'] != 'done' or current.get('holder') or current['project'] != state['project']
                   or state.get('via') == 'pr' or not waiting(tasks.history(task, workspace=workspace))):
        return None
    # A Task branch as recorded base is never merged into (ADR 0268/0274); when
    # the work is already in the project's main base, note it as already in
    # (ADR 0286). Otherwise tell the person once and wait.
    into = base
    if guards.is_task_branch(base):
        try:
            into = guards.project_base(folder, workspace)
        except ValueError:
            _say_once(task, workspace, TASK_BASE, lambda: _task_base_note(folder, workspace, base, branch))
            return None
    remote = feature_work.upstream(folder, into, workspace) if shared else guards.remote_of(folder, into)
    if not remote:
        _say_once(task, workspace, NO_REMOTE, f'The Dispatcher on this device {NO_REMOTE} ({into}). Merge it yourself, '
                  f'or give the branch an upstream. {_merge_link(folder, None, into, branch)}')
        return None
    spent_pr = None
    started, run_id = time.time(), uuid.uuid4().hex[:12]
    try:
        git.fetch_branch(path, remote, into)
        if branch and branch != into:
            guards.fetch_work(task, folder, workspace, handoff)
        work = guards.work_commit(path, commit, branch, remote=remote, fetch=bool(branch))
        if tasks.get(task, workspace=workspace).get('blocked'):
            return None
        if not work:
            _say_once(task, workspace, NOT_HERE, f'The Dispatcher on this device {NOT_HERE} ({commit[:12]} on '
                      f'{branch or "its branch"}). Push it, and deploy runs on the next pass, or merge it yourself. '
                      f'{_merge_link(folder, remote, into, branch)}')
            return None
        target = git.run(path, 'rev-parse', '--verify', f'refs/remotes/{remote}/{into}^{{commit}}')
        work = git.run(path, 'rev-parse', '--verify', f'{work}^{{commit}}')
        code, url, _ = git.result(path, 'remote', 'get-url', remote)
        remote_url = url.strip() if code == 0 else ''
        # Already-in (including squash/cherry-pick) is recorded even when this
        # device may not push to the base: it is not a merge (ADR 0286).
        found = guards.landing(path, state, work, target, branch=branch, remote_url=remote_url or None,
                               made=guards.made_from(task, workspace))
        if (not found and not recorded and into == 'main' and branch == 'dev' and work.startswith(commit)
                and state.get('via') != 'pr' and not state.get('approved_pr')):
            dev = guards.integration_tip(git.branches(path), into, remote, branch)
            if dev and guards.in_history(path, work, dev):
                # Before recording a manual landing, confirm the remote
                # still has it. Only an already-in result can name dev.
                fresh = git.fetch_branch(path, remote, 'dev') or git.remote_tip(path, remote, 'dev')
                if fresh and guards.in_history(path, work, fresh):
                    into, target, found = 'dev', fresh, ('ancestor', work)
        default = git.default_branch(path, remote, refresh=True) if not found else None
        can_push = _allowed(into, default, never_default=pr_only)
        approved = None if shared else state.get('approved_pr')
        pr_head = approved.get('headRefName') if approved else None
        pr_work = None
        if (pr_head and can_push and approved.get('baseRefName') == into
                and state.get('pr_remote') == remote_url and not guards.is_task_branch(base)):
            expected = approved.get('headRefOid')
            if pr_head == branch and expected == work:
                pr_work = work
            elif state.get('held_pr') and expected and (
                    pr_head == pr_landing.land_branch(task, branch, state['title']) or
                    expected == pr_landing.prepared_head(
                        pr_landing.noted_head(tasks.history(task, workspace=workspace)), pr_head)):
                tip = pr_landing._remote_tip(path, remote, pr_head)
                if tip == expected:
                    pr_work = tip
        direct = can_push and not pr_only and state.get('via') != 'pr' and not state.get('held_pr')
        history = None
        prepared = None
        adr_result = None
        can_open_pr = not (shared or direct or pr_work) and pr_landing.possible(state, remote_url)
        if not found and state['status'] == 'done' and (
                pr_work or (not state.get('held_pr') and (direct or can_open_pr))):
            current = tasks.get(task, workspace=workspace)
            if (current['status'] != 'done' or current.get('holder') or current.get('blocked')
                    or unlanded(current, workspace, at=(path, into, remote))):
                return None
            history = tasks.history(task, workspace=workspace)
            # Feature conflict resolutions travel on the Task branch for a new review.
            if not shared:
                prepared = landing_session.prepared(state, workspace, path, history, into, target, work)
            if pr_work and pr_landing.conflicts(path, target, pr_work):
                if approved.get('isCrossRepository'):
                    return None  # Land cannot update a branch in somebody else's fork
                noted = pr_landing.noted_head(history)
                if (noted and noted[1] == pr_head and pr_landing.ADR_PREPARED in noted[0]['data']['text']
                        and pr_work == pr_landing.prepared_head(noted, pr_head)):
                    adr_result = adr_landing.land(path, target, pr_work, _message(pr_head, task))
                if adr_result and adr_result.commit:
                    can_open_pr, pr_work, prepared = True, None, None
                elif prepared and prepared.get('pr_head') == pr_head and prepared.get('pr_tip') == pr_work:
                    can_open_pr, pr_work = True, None
                elif start_landing:
                    return start_landing(landing_session.plan(into, target, work, [], [],
                                                               merge=pr_work, pr_head=pr_head, pr_tip=pr_work))
                else:
                    return None
            elif prepared and not can_open_pr and git.is_ancestor(path, prepared['tip'], target):
                found = 'evidence', prepared['tip']
            elif not prepared and not pr_work:
                if commit and not work.startswith(commit):
                    # The reviewed commit is not readable here; work_commit fell back to
                    # the branch tip. That tip answers whether the work already landed,
                    # never what to land — including when it would conflict (ADR 0395).
                    _say_once(task, workspace, NOT_HERE, f'The Dispatcher on this device {NOT_HERE} ({commit[:12]} on '
                              f'{branch or "its branch"}). Push it, and deploy runs on the next pass, or merge it '
                              f'yourself. {_merge_link(folder, remote, into, branch)}')
                    return None
                stacked = pr_landing.stacked_on(path, state, workspace, base, work, target)
                conflicted, merge = [], None
                if not stacked:
                    # Direct Land only previews here. The published commits are made in its vault.
                    adr_result = adr_landing.land(path, target, work, _message(branch or work[:12], task),
                                                  sign=None if can_open_pr else ())
                    if adr_result is None:
                        conflicted = pr_landing.conflicts(path, target, work)
                    else:
                        conflicted = adr_result.conflicts
                        merge = adr_result.source if adr_result.renumbered else None
                if stacked or conflicted:
                    own, _ = pr_landing.naming(pr_landing.commits(path, target, work), task, branch) if stacked else ([], [])
                    if stacked and not own:
                        if guards.is_task_branch(base):
                            _say_once(task, workspace, TASK_BASE,
                                      lambda: _task_base_note(folder, workspace, base, branch))
                            return None
                        _say_once(task, workspace, pr_landing.UNNAMED,
                                  f'{pr_landing.UNNAMED} {task} in its stacked branch {branch}. '
                                  f'Identify its own commits before Land can bring them onto {into}.')
                        return None
                    if start_landing:
                        if direct and merge:
                            # This renumbered source becomes a parent of the resolved merge.
                            # Only the preview version can stay unsigned.
                            merge = adr_landing.land(path, target, work, _message(branch or work[:12], task)).source
                        return start_landing(_landing_plan(
                            path, state, history, into=into, target=target, work=work, stacked=stacked,
                            own=own, branch=branch, pr_remote=(remote, remote_url) if can_open_pr else None,
                            merge=merge))
                    return None
        if found:
            kind, through = found
            how = f'it was already in {remote}/{into}'
            if kind != 'ancestor':
                how += f' through {through[:12]}, {_ALREADY_IN[kind]}'
            pushed = through
            # The pull request Imprint opened for it, merged on GitHub, is named (ADR 0290).
            pr = None if shared else pr_landing.merged(path, remote_url, tasks.history(task, workspace=workspace), target)
            if pr:
                how = f"pull request #{pr['number']} merged as {pr['merge'][:12]}" + \
                    (f" ({pr['url']})" if pr.get('url') else '')
                pushed = pr['merge']
                spent_pr = pr['head']
        elif state.get('held_pr') and not (pr_work or can_open_pr):
            return None  # an unchanged PR still waits for the person
        # Where the role may not push, a pull request the person merges (ADR 0290), once its
        # Blockers are in the base just fetched (ADR 0282).
        elif can_open_pr:
            if _waiting_to_land(task, workspace, at=(path, into, remote)):
                return None
            return pr_landing.land(folder, state, workspace, history or tasks.history(task, workspace=workspace),
                                   remote=remote, remote_url=remote_url, into=into, target=target, base=base,
                                   branch=branch, work=work, prepared=prepared, adr_result=adr_result)
        elif guards.is_task_branch(base) and not prepared:
            _say_once(task, workspace, TASK_BASE, lambda: _task_base_note(folder, workspace, base, branch))
            return None
        elif not (direct or pr_work):
            if state.get('via') == 'pr':
                return None  # approval does not authorize a different base or checkpoint
            how = ('This device lands only approved pull requests into non-default branches' if pr_only else
                   'List it in dispatch.deploy_branches to let Land push there, or merge it yourself')
            marker = PR_ONLY_REFUSED if pr_only and into != default else DEFAULT_REFUSED
            _say_once(task, workspace, marker, f'The Dispatcher on this device {marker} '
                      f'({remote}/{into}). {how}. {_merge_link(folder, remote, into, branch)}')
            return None
        # Use the Board's latest block and Blockers and the base just fetched.
        elif _waiting_to_land(task, workspace, at=(path, into, remote)):
            return None
        else:
            if pr_work:
                latest = prs.pull_request(remote_url, pr_head, refresh=True, optional=False)
                if (not prs.approved(latest) or latest.get('number') != approved['number']
                        or latest.get('baseRefName') != into or latest.get('headRefOid') != pr_work):
                    return None  # the approval, base or head changed since this pass lined it up
                if _waiting_to_land(task, workspace, at=(path, into, remote)):
                    return None
            if not base_ci.permits(workspace, state['project'], path, remote, remote_url, into, target,
                                   deferred=ci_deferred):
                return None
            if not (pr_work or prepared) and commit and not work.startswith(commit):
                # The reviewed commit is not readable here, and work_commit fell back to its
                # branch's tip: that answers whether it already landed, never what to land
                # (ADR 0395).
                _say_once(task, workspace, NOT_HERE, f'The Dispatcher on this device {NOT_HERE} ({commit[:12]} on '
                          f'{branch or "its branch"}). Push it, and deploy runs on the next pass, or merge it '
                          f'yourself. {_merge_link(folder, remote, into, branch)}')
                return None
            if shared:
                latest = tasks.handoff(task, workspace=workspace)
                fresh = latest['task']
                if (latest.get('commit') != commit or latest.get('branch') != branch
                        or fresh['status'] != 'done' or fresh.get('holder') or fresh.get('blocked')
                        or fresh['project'] != state['project'] or _feature_hold(fresh, into, workspace)
                        or guards.recorded_base(task, workspace) != into):
                    return None
            outcome = _merge_and_push(folder, task, pr_head if pr_work else branch or work[:12],
                                      pr_work or (prepared or {}).get('tip') or work, remote, into, target)
            if outcome is None:
                return None  # the base moved meanwhile: the next pass tries again
            if outcome[0] == 'conflict':
                if pr_work:
                    _say_once(task, workspace, pr_landing.CONFLICTS,
                              f'The approved pull request {pr_landing.CONFLICTS}, {remote}/{into}. '
                              'Its head needs a resolution and a new approval.')
                return None
            how, pushed = outcome[1], outcome[2]
            base_ci.pushed(remote_url, into, task, pushed)
            if pr_work:
                spent_pr = pr_head
                how = f"pull request #{approved['number']} ({approved.get('url') or pr_head}); {how}"
    except github.Deferred as error:
        # The gate held a call GitHub asked it to (ADR 0326): nothing failed, the next pass tries again.
        print(f'[imprint] dispatcher waits to deploy {task}: {error}', file=sys.stderr, flush=True)
        return None
    except (git.GitError, prs.GitHubError) as error:
        detail = f'could not deploy to {remote}/{into}: {error}'
        run = _record(run_id, state, workspace, started, 'failed', detail, branch, into,
                      _stood(path, remote, into, branch))
        print(f'[imprint] dispatcher {detail} ({task})', file=sys.stderr, flush=True)
        _failed(task, workspace, run_id, folder, remote, into, branch, str(error))
        return run
    spent = (branch if branch and branch.startswith('task/') else None,
             spent_pr if spent_pr and spent_pr.startswith(pr_landing.LAND) else None)
    for name in dict.fromkeys(b for b in spent if b and b != into):
        if shared:
            # Delete only this Task's reviewed revision. A sibling device may
            # already have published another commit while Land was running.
            if not name.startswith(worktrees.branch_prefix(task)) or not work.startswith(commit):
                continue
            ref = f'refs/heads/{name}'
            code, out, err = git.result(path, 'push', '--quiet', f'--force-with-lease={ref}:{work}',
                                        '--delete', '--', remote, ref, timeout=git.NETWORK_TIMEOUT, network=True)
            if code and git.remote_tip(path, remote, name) != '':  # another device may have removed it first
                how += f'. Kept {name}: ' + git.diagnostic(out, err, 'could not remove the reviewed branch')
        else:
            git.result(path, 'push', '--quiet', remote, '--delete', name, timeout=git.NETWORK_TIMEOUT, network=True)
    if state['status'] == 'review':  # an approved pull request the Shepherd merged (ADR 0270)
        tasks.move(task, 'done', actor=SYSTEM, workspace=workspace)
    shown = commit if commit and git.has_commit(path, commit) else work
    _note(task, workspace, run_id, 'deployed',
          f'Deployed {shown[:12]} to {remote}/{into}: {how}' + (f' ({pushed[:12]}).' if pushed != shown else '.'),
          reviewed=work, landed=pushed)
    if shared:
        feature_trials.check(folder, workspace, remote, into)
    return _record(run_id, state, workspace, started, 'deployed', f'{how}; {remote}/{into} at {pushed[:12]}',
                   branch, into)


def _task_base_note(folder: dict, workspace: str, base: str, branch: str | None) -> str:
    """Why a Task made from another Task's branch waits, and where to merge it instead."""
    try:
        main = guards.project_base(folder, workspace)
    except ValueError:
        main = None
    into = main if main and not guards.is_task_branch(main) else None
    return (f"The Dispatcher on this device {TASK_BASE} ({base}): work goes into the project's main branch "
            f"(ADR 0268). Merge it yourself{f' into {into}' if into else ''}. "
            f"{_merge_link(folder, guards.remote_of(folder, into) if into else None, into or base, branch)}")


def _failed(task: str, workspace: str, run_id: str, folder: dict, remote: str, base: str, branch: str | None,
            error: str) -> None:
    """Tell the person why a deploy failed, once for each reason since the
    Task last moved: this device tries again when the Task's branch or its
    base moves, or the person acts on it (ADR 0274). A base the remote no
    longer has gets its own reason."""
    gone = "couldn't find remote ref" in error and f'refs/heads/{base}' in error
    first = f'{BASE_GONE} ({remote}/{base})' if gone else f'{FAILED} to {remote}/{base}: {error.rstrip(".")}'
    if _said(task, workspace, first, since_moved=True):
        return
    then = ('Merge it yourself into the branch it should land in.' if gone else
            'It tries again when its branch or its base moves, or when you act on this Task; '
            'merge it yourself if it should land now.')
    _note(task, workspace, run_id, 'failed',
          f'The Dispatcher on this device {first}. {then} {_merge_link(folder, remote, base, branch)}', to=['user'])


def _merge_and_push(folder: dict, task: str, branch: str, commit: str, remote: str, base: str,
                    target: str) -> tuple | None:
    """Merge ``commit`` onto ``<remote>/<base>`` in Imprint's own merge
    repository and push it: ('pushed', how, commit pushed), ('conflict',
    files), or None when the remote refused the push because the base moved
    meanwhile. The merge reads only objects whose content matches their id,
    never the project's shared object store (``merge_repo``, ADR 0395)."""
    path = folder['path']
    vault = merge_repo.ensure(folder)
    merge_repo.take(folder, vault, task, {'target': target, 'work': commit})
    try:
        if git.is_ancestor(vault, target, commit):
            how, pushed = f'a fast-forward of {remote}/{base}', commit
        else:
            sign = merge_repo.signing(folder, vault)
            if landed := adr_landing.land(vault, target, commit, _message(branch, task), sign=sign):
                if not landed.commit:
                    return ('conflict', landed.conflicts)
                how, pushed = f'merged into {remote}/{base}' + _numbered(landed.renumbered), landed.commit
            else:
                merged, conflicted = merge_repo.merge(vault, target, commit, _message(branch, task), sign)
                if conflicted:
                    return ('conflict', conflicted)
                how, pushed = f'merged into {remote}/{base}', merged
        # Require the exact base we evaluated, even if a competing push left
        # another ancestor of the proposed merge. Every update is a fast-forward:
        # the lease's push is forced, and a remote that does not refuse
        # non-fast-forward updates takes what it allows, so the ancestry is read
        # as the merge repository holds it.
        if not git.is_ancestor(vault, target, pushed):
            raise git.GitError('the proposed update does not descend from the fetched base')
        merge_repo.give(folder, vault, pushed)
        ref = f'refs/heads/{base}'
        code, _, err = git.push_ref(path, remote, pushed, ref, expected=target)
        if code:
            if any(word in err for word in _REJECTED):
                return None
            raise git.GitError((err or f'git push exited with {code}').splitlines()[-1])
        return ('pushed', how, pushed)
    finally:
        merge_repo.forget(vault, task)
