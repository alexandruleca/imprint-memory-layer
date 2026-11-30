"""Deploying the Tasks a Dispatched review passed (ADR 0239).

On a device whose Deploy role is on, Imprint's own git code merges the
branch of each such Task into the branch its work started from and pushes
it to that branch's remote. No client session is started, so a deploy
counts toward neither ``dispatch.concurrency`` nor ``dispatch.daily_limit``.

The merge happens in a throwaway detached worktree on ``<remote>/<base>``:
a fast-forward when the base has not moved, otherwise a merge commit made
with the repository's own git identity. The push is never forced, and the
person's checkout and local branches are never touched. A conflict sends
the Task back to Ready for a worker to resolve; a second one hands it to
the person. A push the remote rejects because the base moved meanwhile is
tried again on the next pass.

A deploy that fails (the remote unreachable, the base gone from it) tells
the person once, with git's reason, on Needs you, and counts toward no
limit: it is no Dispatched session. The run records where the Task's
branch and its base stood, here and on the remote, and this device tries
that Task again only when one of them moves, the Task gets a checkpoint or
moves, or the person acts on it; never because time passed. A Task whose
base is another Task's branch is never deployed into it, and waits for the
person (ADR 0274), unless its work is already in the project's main base
through a squash, cherry-pick or pull-request merge (ADR 0282). A lasting
refusal (Task branch as base, no upstream remote, or a default branch not
allowed) is not tried again until the Task changes or
``dispatch.deploy_branches`` lists the base for Deploy (ADR 0280); a
Dispatcher pass re-checks a Task-branch base for that already-in landing.

The Shepherd role (ADR 0270) merges the same way: Tasks a Dispatched review
passed, and Tasks in Review or Done whose GitHub pull request is approved,
but never into the remote's default branch, whatever
``dispatch.deploy_branches`` says. What either role may not merge waits
for the person with a link to merge it, which Needs you shows. Pull-request
lookups resolve each project's remote once per pass, and a merged, closed
or missing PR is not asked again until the Task changes (ADR 0280).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid

from .. import tasks
from ..tasks.actors import SYSTEM
from . import folders, git, guards, prs, store, worktrees

CONFLICTS_TO_PERSON = 2
NO_REMOTE = 'cannot deploy it: its base branch tracks no remote here'
DEFAULT_REFUSED = "will not deploy it: its base is the remote's default branch"
NOT_HERE = 'cannot deploy it: its last commit is not in this copy of the repository'
TASK_BASE = "will not deploy it: its base is another Task's branch"
BASE_GONE = 'cannot deploy it: its base branch is gone from the remote'
FAILED = 'could not deploy it'
# How often, at most, the Dispatcher asks a remote whether a held Task's branch or base moved there (ADR 0274).
PROBE_EVERY = 300.0
_probed: dict[str, float] = {}  # by failed deploy run: when the remote was last asked
_REJECTED = ('[rejected]', 'non-fast-forward', 'fetch first', 'failed to update ref', 'cannot lock ref')
# Lasting refusals: skip the Task in candidates until it, or deploy_branches, changes (ADR 0280).
_LASTING = (TASK_BASE, NO_REMOTE, DEFAULT_REFUSED)
# Settled pull requests (merged, closed, or none) remembered until the Task changes (ADR 0280).
_settled_prs: dict[str, tuple[float, str | None, dict | None]] = {}


def _tag(event: dict) -> dict | None:
    tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event['actor'] == 'system' else None
    return tag if isinstance(tag, dict) else None


def waiting(history: list[dict]) -> bool:
    """Whether a Done Task waits to be deployed: a Dispatched review passed
    it after its last move to Done, and no deploy came since. A Task the
    person moved to Done has no passing review after that move."""
    done = [i for i, e in enumerate(history) if e['kind'] == 'moved' and e['data'].get('status') == 'done']
    if not done:
        return False
    since = [_tag(e) for e in history[done[-1]:]]
    passed = any(t and t.get('role') == 'review' and t.get('outcome') == 'passed' for t in since)
    deployed = any(t and t.get('role') == 'deploy' and t.get('outcome') == 'deployed' for t in since)
    return passed and not deployed


def candidates(workspace: str, *, pull_requests: bool = False, probe: bool = False) -> list[dict]:
    """The workspace's Tasks waiting to be deployed, oldest first: Done ones a
    Dispatched review passed (``via`` review) and, with ``pull_requests``
    (the Shepherd, ADR 0270), Tasks in Review or Done whose GitHub pull
    request is approved (``via`` pr). ``probe``: the Dispatcher's pass,
    which may ask a remote whether a held Task's branch or base moved there;
    a Board read never reaches the network."""
    found = []
    kept = tasks.keeping(workspace)
    # One folder resolve and remote URL per project for this pass (ADR 0280).
    remotes: dict[str, str | None] = {}
    for state in [*tasks.listing(status='done', workspace=workspace),
                  *(tasks.listing(status='review', workspace=workspace) if pull_requests else [])]:
        if tasks.kept_away(state, kept):
            continue  # made on, or for, a device that keeps to itself (ADR 0272)
        try:
            history = tasks.history(state['id'], workspace=workspace)
        except LookupError:
            continue  # deleted meanwhile
        if state['status'] == 'done' and waiting(history):
            via = 'review'
        elif pull_requests and not state.get('holder') and not _deployed_since_moved(history):
            via = 'pr'
        else:
            continue
        if _held(state, workspace, history, probe=probe) or \
                _lasting_hold(state, workspace, history, probe=probe):
            continue  # failed or lasting refusal, and nothing relevant changed (ADRs 0274, 0280)
        if via == 'pr' and not prs.approved(_pull_request(state, workspace, history, remotes)):
            continue
        found.append({**state, 'via': via})
    return sorted(found, key=lambda s: s['status_at'])


def _held(state: dict, workspace: str, history: list[dict], *, probe: bool = False) -> bool:
    """Whether this device's last deploy of the Task failed and nothing moved
    since (ADR 0274): no checkpoint (a new reviewed commit), no move, nothing
    the person did, and neither the Task's branch nor its base moved, in
    this copy (read every time, without the network) or, with ``probe``, on
    the remote (asked at most every ``PROBE_EVERY``). A remote that could
    not be asked when the deploy failed and answers now counts as moved. A
    failure recorded before its refs were is tried once more."""
    last = next((run for run in store.runs_of(state['id'])
                 if run['role'] == 'deploy' and run['workspace'] == workspace and run['ended_at'] is not None), None)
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

def _lasting_hold(state: dict, workspace: str, history: list[dict], *, probe: bool = False) -> bool:
    """Whether a lasting refusal was already said and nothing relevant changed
    (ADR 0280): Task branch as base, no upstream remote, or a default branch
    not allowed. ``dispatch.deploy_branches`` listing the base again lets
    Deploy retry; the Shepherd alone never clears that hold. A Dispatcher
    pass (``probe``) re-checks a Task-branch base for work already in the
    project's main base (ADR 0282)."""
    for event in reversed(history):
        if event['kind'] != 'comment' or event['actor'] != 'system':
            continue
        text = event['data'].get('text', '')
        marker = next((m for m in _LASTING if m in text), None)
        if marker is None:
            continue
        if _changed_since(history, event['recorded_at']):
            return False
        if marker == DEFAULT_REFUSED:
            # "(remote/base)" follows the marker in the comment deploy wrote.
            after = text.split(DEFAULT_REFUSED, 1)[-1]
            base = after[after.find('/') + 1:after.find(')')].strip() if '/' in after and ')' in after else ''
            if base and base in _listed_branches() and 'deploy' in store.roles(workspace):
                return False
        if marker == TASK_BASE and probe and _already_in_project_base(state, workspace):
            return False
        return True
    return False


def _already_in_project_base(state: dict, workspace: str) -> bool:
    """Whether the Task's work is already in the project's main base, so a
    Task-branch recorded base can still get Deploy's already-in note
    (ADR 0282)."""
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
        return guards.landed(path, state, work, target, branch=branch, remote_url=url or None)
    except git.GitError:
        return False


def _deployed_since_moved(history: list[dict]) -> bool:
    moved = [i for i, e in enumerate(history) if e['kind'] == 'moved']
    return any((t := _tag(e)) and t.get('role') == 'deploy' and t.get('outcome') == 'deployed'
               for e in history[moved[-1] if moved else 0:])


def _branch_of(history: list[dict]) -> str | None:
    """The Task's branch from its latest checkpoint, without another history read."""
    for event in reversed(history):
        if event['kind'] == 'checkpoint' and event['data'].get('branch'):
            return event['data']['branch']
    return None

def _task_stamp(history: list[dict]) -> float:
    """When the Task last changed in a way that should reopen a settled PR lookup."""
    return max((event['recorded_at'] for event in history
                if event['actor'] == 'user' or event['kind'] in ('checkpoint', 'moved')), default=0.0)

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
    if found is None or found.get('state') in ('MERGED', 'CLOSED'):
        _settled_prs[state['id']] = (stamp, branch, found)
    else:
        _settled_prs.pop(state['id'], None)
    return found

def reset() -> None:
    """Forget settled pull requests and landing answers (tests)."""
    _settled_prs.clear()
    guards._landing_cache.clear()


def _merge_link(folder: dict, remote: str | None, base: str, branch: str | None) -> str:
    """Where the person merges it: its pull request, else a GitHub compare page, else its branch."""
    url = ''
    if remote:
        code, out, _ = git.result(folder['path'], 'remote', 'get-url', remote)
        url = out.strip() if code == 0 else ''
    pr = prs.pull_request(url, branch) if url else None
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
    return base not in ('main', 'master')  # the default is unknown: the usual defaults wait for the list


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


def _note(task: str, workspace: str, run_id: str, outcome: str, text: str, *, to=()) -> None:
    tasks.comment(task, text, to=list(to), actor=SYSTEM, workspace=workspace,
                  dispatch={'run': run_id, 'role': 'deploy', 'outcome': outcome, 'started': False})


def _record(run_id: str, state: dict, workspace: str, started: float, outcome: str, detail: str,
            branch: str | None, base: str | None, refs: str | None = None) -> dict:
    """A deploy in the device's run record, ended as it is written: it holds
    no session and counts toward neither concurrency, the daily limit nor
    ``dispatch.failure_limit``; a failed one keeps where its branch and base
    stood (``refs``, ADR 0274)."""
    return store.add({'id': run_id, 'workspace': workspace, 'task': state['id'], 'title': state['title'],
                      'project': state['project'], 'client': 'imprint', 'role': 'deploy', 'session': None,
                      'started_at': started, 'ended_at': time.time(), 'outcome': outcome, 'detail': detail,
                      'pid': None, 'branch': branch, 'base': base, 'refs': refs})


def _worktree(folder: dict, task_id: str) -> str:
    return worktrees.location(folder, task_id) + '.deploy'


def _remove(folder: dict, path: str) -> None:
    try:
        git.run(folder['path'], 'worktree', 'remove', '--force', path)
    except git.GitError:
        native = worktrees.wsl_native(folder, path)
        if os.path.isdir(native):
            shutil.rmtree(native, ignore_errors=True)
        try:
            git.run(folder['path'], 'worktree', 'prune')
        except git.GitError:
            pass


def deploy(state: dict, workspace: str, *, never_default: bool = False) -> dict | None:
    """Deploy one Task: its run record, or None when it was left for now
    (no folder here, nowhere to push, a push to retry on the next pass).
    ``never_default``: the Shepherd's merge, never into the remote's default
    branch (ADR 0270). A Task in Review it merges moves to Done."""
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        return None
    task, path = state['id'], folder['path']
    handoff = tasks.handoff(task, workspace=workspace)
    branch, commit = handoff.get('branch'), handoff.get('commit')
    try:
        base = guards.recorded_base(task, workspace) or guards.project_base(folder, workspace)
    except ValueError:
        base = None  # only a Task branch checked out there (ADR 0268)
    if not commit or not base:
        return None
    # A Task branch as recorded base is never merged into (ADR 0268/0274); when
    # the work is already in the project's main base, note it as already in
    # (ADR 0282). Otherwise tell the person once and wait.
    into = base
    if guards.is_task_branch(base):
        try:
            into = guards.project_base(folder, workspace)
        except ValueError:
            _say_once(task, workspace, TASK_BASE, lambda: _task_base_note(folder, workspace, base, branch))
            return None
    remote = guards.remote_of(folder, into)
    if not remote:
        _say_once(task, workspace, NO_REMOTE, f'The Dispatcher on this device {NO_REMOTE} ({into}). Merge it yourself, '
                  f'or give the branch an upstream. {_merge_link(folder, None, into, branch)}')
        return None
    started, run_id = time.time(), uuid.uuid4().hex[:12]
    try:
        git.fetch_branch(path, remote, into)
        if branch and branch != into:
            guards.fetch_work(task, folder, workspace, handoff)
        work = guards.work_commit(path, commit, branch, remote=remote, fetch=bool(branch))
        if not work:
            _say_once(task, workspace, NOT_HERE, f'The Dispatcher on this device {NOT_HERE} ({commit[:12]} on '
                      f'{branch or "its branch"}). Push it, and deploy runs on the next pass, or merge it yourself. '
                      f'{_merge_link(folder, remote, into, branch)}')
            return None
        target = f'refs/remotes/{remote}/{into}'
        code, url, _ = git.result(path, 'remote', 'get-url', remote)
        remote_url = url.strip() if code == 0 else ''
        # Already-in (including squash/cherry-pick) is recorded even when this
        # device may not push to the base: it is not a merge (ADR 0282).
        found = guards.landing(path, state, work, target, branch=branch, remote_url=remote_url or None)
        if found:
            kind, through = found
            how = f'it was already in {remote}/{into}'
            if kind == 'evidence':
                how += f' through {through[:12]}, squash/cherry-pick'
            pushed = through
        elif guards.is_task_branch(base):
            _say_once(task, workspace, TASK_BASE, lambda: _task_base_note(folder, workspace, base, branch))
            return None
        elif not _allowed(into, git.default_branch(path, remote), never_default=never_default):
            how = ('The Shepherd never merges into it' if never_default else
                   'List it in dispatch.deploy_branches to let deploy push there, or merge it yourself')
            _say_once(task, workspace, DEFAULT_REFUSED, f'The Dispatcher on this device {DEFAULT_REFUSED} '
                      f'({remote}/{into}). {how}. {_merge_link(folder, remote, into, branch)}')
            return None
        else:
            outcome = _merge_and_push(folder, task, branch or work[:12], work, remote, into, target)
            if outcome is None:
                return None  # the base moved meanwhile: the next pass tries again
            if outcome[0] == 'conflict':
                return _conflict(state, workspace, run_id, started, branch, into, remote, outcome[1])
            how, pushed = outcome[1], outcome[2]
    except git.GitError as error:
        detail = f'could not deploy to {remote}/{into}: {error}'
        run = _record(run_id, state, workspace, started, 'failed', detail, branch, into,
                      _stood(path, remote, into, branch))
        print(f'[imprint] dispatcher {detail} ({task})', file=sys.stderr, flush=True)
        _failed(task, workspace, run_id, folder, remote, into, branch, str(error))
        return run
    if branch and branch.startswith('task/') and branch != into:
        git.result(path, 'push', '--quiet', remote, '--delete', branch, timeout=git.NETWORK_TIMEOUT, network=True)
    if state['status'] == 'review':  # an approved pull request the Shepherd merged (ADR 0270)
        tasks.move(task, 'done', actor=SYSTEM, workspace=workspace)
    shown = commit if commit and git.has_commit(path, commit) else work
    _note(task, workspace, run_id, 'deployed',
          f'Deployed {shown[:12]} to {remote}/{into}: {how}' + (f' ({pushed[:12]}).' if pushed != shown else '.'))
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
    """Merge ``commit`` onto ``<remote>/<base>`` in a throwaway worktree and
    push it: ('pushed', how, commit pushed), ('conflict', files), or None
    when the remote refused the push because the base moved meanwhile."""
    path = folder['path']
    worktree = _worktree(folder, task)
    if worktrees._exists(folder, worktree):
        _remove(folder, worktree)
    worktrees._make_parent(folder, worktree)
    git.run(path, 'worktree', 'add', '--detach', worktree, target)
    where = worktrees.wsl_native(folder, worktree)
    try:
        if git.is_ancestor(path, target, commit):
            how, pushed = f'a fast-forward of {remote}/{base}', commit
        else:
            code, _, err = git.result(where, 'merge', '--no-ff', '--no-edit', '-m', f'Merge {branch} ({task})', commit)
            if code:
                _, conflicted, _ = git.result(where, 'diff', '--name-only', '--diff-filter=U')
                git.result(where, 'merge', '--abort')
                if conflicted:
                    return ('conflict', conflicted.split())
                raise git.GitError((err or f'git merge exited with {code}').splitlines()[-1])
            how, pushed = f'merged into {remote}/{base}', git.run(where, 'rev-parse', 'HEAD')
        code, _, err = git.result(path, 'push', '--quiet', remote, f'{pushed}:refs/heads/{base}',
                                  timeout=git.NETWORK_TIMEOUT, network=True)
        if code:
            if any(word in err for word in _REJECTED):
                return None
            raise git.GitError((err or f'git push exited with {code}').splitlines()[-1])
        return ('pushed', how, pushed)
    finally:
        _remove(folder, worktree)


def _conflict(state: dict, workspace: str, run_id: str, started: float, branch: str | None, base: str,
              remote: str, files: list[str]) -> dict:
    """A conflict sends the Task back to Ready for a worker to resolve; the
    second, counted on every paired device, hands it to the person."""
    task = state['id']
    shown = ', '.join(files[:8]) + (f' and {len(files) - 8} more' if len(files) > 8 else '')
    tasks.move(task, 'ready', actor=SYSTEM, workspace=workspace)
    _note(task, workspace, run_id, 'conflict',
          f'Imprint could not deploy this Task: {branch or "its branch"} conflicts with {remote}/{base} in {shown}. '
          f'Merge {remote}/{base} into {branch or "the branch"}, resolve the conflicts, and move it to Review again.')
    run = _record(run_id, state, workspace, started, 'conflict', f'conflicts with {remote}/{base} in {shown}',
                  branch, base)
    conflicts = sum(1 for end in guards.run_ends(task, workspace).values()
                    if end['role'] == 'deploy' and end['outcome'] == 'conflict')
    if conflicts >= CONFLICTS_TO_PERSON and 'user' not in tasks.get(task, workspace=workspace)['assignees']:
        tasks.assign(task, add=['user'], actor=SYSTEM, workspace=workspace)
        tasks.comment(task, f'Deploying this Task met conflicts {conflicts} times, so the Dispatcher leaves it to you. '
                      'Mark it ready for pickup, or unassign yourself, to let agents take it again.', to=['user'],
                      actor=SYSTEM, workspace=workspace)
    return run
