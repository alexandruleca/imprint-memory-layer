"""Checked Mend repairs: a mending asks, Imprint re-checks and acts (ADR 0313).

Only a running mending may ask. Each request is logged; Imprint performs the
repair only when its own check holds. Nothing else is repairable, and no
repair touches a Task a live interactive session holds.
"""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import closing, nullcontext
from typing import Callable

from .. import git_isolation, processes, tasks
from ..tasks.actors import SYSTEM
from ..tasks.settlements import DECISIONS
from ..tasks.store import _events, _state, _uid, _writing
from ..tasks.view import _view
from . import folders, git, guards, mending, prs, store

REPAIRS = (
    'remove_blocker',
    'repoint_handoff',
    'release_claim',
    'rerun_ci',
    'comment_instructions',
)

_NUMBERED = re.compile(r'(?m)^\s*\d+[.)]\s+\S')


class RepairError(ValueError):
    """The caller is not a running mending, or the repair name is unknown."""


def running_mending() -> dict | None:
    """The unfinished Mend run this process belongs to, or None."""
    run_id = (os.environ.get('IMPRINT_DISPATCH_RUN') or '').strip()
    if not run_id:
        return None
    run = store.get(run_id)
    if not run or run.get('role') != mending.ROLE or run.get('ended_at') is not None:
        return None
    return run


def _symptom(run: dict) -> dict:
    refs = {}
    raw = run.get('refs')
    if raw:
        try:
            refs = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, json.JSONDecodeError):
            refs = {}
    if not isinstance(refs, dict):
        refs = {}
    return refs.get('symptom') or mending.symptom_of(run) or {
        'kind': 'mend', 'id': None, 'task': run.get('task'), 'workspace': run['workspace'],
        'project': run.get('project'), 'device': None,
    }


def _log(run: dict, repair: str, *, performed: bool, reason: str, task: str | None = None,
         evidence: str = '', words: str = '') -> dict:
    diagnosis = ((words or f"{'Performed' if performed else 'Refused'} {repair}")
                 + (f" on {task}" if task else '')
                 + (f": {evidence.strip()[:500]}" if evidence and evidence.strip() else ''))
    return mending.add_log(
        workspace=run['workspace'], symptom={**_symptom(run), 'task': task or _symptom(run).get('task')},
        diagnosis=diagnosis[:4000], run_id=run['id'],
        live_holder=bool((_refs(run) or {}).get('live_holder')),
        outcome='performed' if performed else 'refused',
        detail=f'{repair}: {reason}'[:2000])


def _refs(run: dict) -> dict:
    raw = run.get('refs')
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _live_interactive(state: dict) -> str | None:
    holder = mending.live_holder(state)
    if holder:
        return (f"{state['id']} is held by a live interactive session "
                f"({tasks.label(holder)}): Mend only diagnoses and comments")
    return None


def _check_holder(conn, uid, state) -> None:
    if reason := _live_interactive(_view(conn).public(state)):
        raise PermissionError(reason)


def _task_state(task: str, workspace: str) -> dict:
    if not (task or '').strip():
        raise ValueError('This repair needs a Task id')
    return tasks.get(task, workspace=workspace)


def _folder_for(state: dict, workspace: str) -> dict:
    folder = folders.resolve(state['project'], workspace)
    if not folder.get('ok'):
        raise ValueError(f"{state['project']}: no folder on this device to check the repair")
    return folder


def _remove_blocker(run: dict, *, task: str, blocker: str, evidence: str, workspace: str) -> tuple[bool, str]:
    if not (blocker or '').strip():
        return False, 'remove_blocker needs the Blocker Task id'
    state = _task_state(task, workspace)
    if reason := _live_interactive(state):
        return False, reason
    if blocker not in state.get('blockers', []):
        return False, f"{blocker} is not a Blocker of {state['id']}"
    try:
        prerequisite = tasks.get(blocker, workspace=workspace)
    except LookupError:
        return False, f"{blocker} is not on the Board"
    if prerequisite['status'] != 'done':
        return False, f"{blocker} is not Done"
    commit = (prerequisite.get('last_checkpoint') or {}).get('commit')
    if not commit:
        return False, f"{blocker} has no checkpoint commit to prove landed"
    missing = guards.unlanded_blockers(state, workspace, commits={blocker: commit})
    if blocker in missing:
        return False, f"{blocker}'s work is not proven on {state['id']}'s base (ADR 0286)"
    def check(conn, uid, current):
        _check_holder(conn, uid, current)
        blocker_uid = _uid(conn, prerequisite['id'])
        current_blocker = _view(conn).public(_state(conn, blocker_uid))
        if (blocker_uid not in current['blockers'] or current['project'] != state['project']
                or current_blocker['status'] != 'done'
                or current_blocker['last_checkpoint'] != prerequisite['last_checkpoint']):
            raise ValueError(f"{blocker} or its link changed while Istaryo checked the base")

    tasks.link(state['id'], remove_blockers=[blocker], actor=SYSTEM, workspace=workspace, check=check)
    return True, f"removed {blocker} from {state['id']}'s Blockers"


def _remote_refs(path: str, remote: str) -> dict[str, str]:
    listed = git.run(path, 'ls-remote', remote, network=True, timeout=git.NETWORK_TIMEOUT)
    refs = {}
    for line in listed.splitlines():
        oid, sep, ref = line.partition('\t')
        if sep:
            refs[ref] = oid
    return refs


def _verify_remote_absence(path: str, commit: str, remotes: dict[str, dict[str, str]]) -> None:
    """Refuse if the commit is present or if local history cannot prove absence."""
    if git.run(path, 'rev-parse', '--is-shallow-repository') == 'true':
        raise ValueError('Cannot prove remote reachability from a shallow checkout')
    known, _, _ = git.result(path, 'cat-file', '-e', f'{commit}^{{commit}}')
    for remote, refs in remotes.items():
        for tip in sorted(set(refs.values())):
            if tip == commit:
                raise ValueError(f"handoff commit {commit[:12]} is already on a reachable remote ({remote})")
            kind = git.run(path, 'cat-file', '-t', f'{tip}^{{}}')
            if kind != 'commit':
                continue
            if known == 0:
                present = git.is_ancestor(path, commit, f'{tip}^{{commit}}')
            else:
                # A checkpoint from another device may be absent locally.
                # Walk the advertised history to prove it is complete.
                present = commit in git.run(path, 'rev-list', f'{tip}^{{commit}}').splitlines()
            if present:
                raise ValueError(f"handoff commit {commit[:12]} is already on a reachable remote ({remote})")


def _repoint_handoff(run: dict, *, task: str, evidence: str, workspace: str) -> tuple[bool, str]:
    state = _task_state(task, workspace)
    if reason := _live_interactive(state):
        return False, reason
    handoff = tasks.handoff(state['id'], workspace=workspace)
    recorded = handoff.get('commit')
    branch = handoff.get('branch') or (state.get('last_checkpoint') or {}).get('branch')
    if not recorded or not branch:
        return False, f"{state['id']} has no handoff commit and branch to repoint"
    folder = _folder_for(state, workspace)
    path = folder['path']
    remote = guards.remote_of(folder, guards.recorded_base(state['id'], workspace) or guards.project_base(folder, workspace))
    if not remote:
        return False, f"{state['id']}'s project has no remote to check the handoff against"
    names = git.run(path, 'remote').splitlines()
    if odd := [name for name in names if not git_isolation.remote_name_ok(name)]:
        # Named like an option, it would reach git as one (ADR 0394); and leaving it out
        # would leave the handoff's absence from it unproven.
        return False, f"{state['id']}'s project has a remote whose name git would read as an option: {odd[0]!r}"
    try:
        remotes = {name: _remote_refs(path, name) for name in names}
        with git.local_reads(git.TIMEOUT):
            _verify_remote_absence(path, recorded, remotes)
    except git.GitError as error:
        return False, f"could not prove the handoff commit is absent from the remotes: {error}"
    tip = remotes.get(remote, {}).get(f'refs/heads/{branch}')
    if not tip:
        return False, f"{branch} has no tip on {remote} to repoint the handoff to"

    def check(conn, uid, current):
        _check_holder(conn, uid, current)
        latest = next((event for event in reversed(_events(conn, uid))
                       if event['kind'] == 'checkpoint' and not event['data'].get('landing')), None)
        if (latest is None or latest['recorded_at'] != handoff['last_checkpoint']['at']
                or latest['data'].get('commit') != recorded or latest['data'].get('branch') != branch
                or current['project'] != state['project']):
            raise ValueError(f"{state['id']}'s handoff changed while Istaryo checked the remotes")

    text = (f"Mend repointed the handoff to {remote}/{branch}'s tip {tip[:12]} "
            f"(recorded {recorded[:12]} was on no reachable remote"
            + (f"; {evidence.strip()[:200]}" if evidence.strip() else '') + ').')
    tasks.system_checkpoint(state['id'], text, branch=branch, commit=tip,
                            next_step='Continue from the pushed tip', workspace=workspace, check=check)
    return True, f"repointed {state['id']}'s handoff to {tip[:12]} on {remote}/{branch}"


def _process_alive(pid: int | None) -> bool:
    """Whether ``pid`` still runs; tests patch this without changing Board staleness."""
    return bool(pid) and processes.is_alive(pid)


def _release_claim(run: dict, *, task: str, evidence: str, workspace: str) -> tuple[bool, str]:
    state = _task_state(task, workspace)
    if reason := _live_interactive(state):
        return False, reason

    def check(conn, uid, current_state):
        view = _view(conn)
        shown = view.public(current_state)
        if reason := _live_interactive(shown):
            raise PermissionError(reason)
        if not shown.get('stale'):
            raise ValueError(f"{state['id']} has no Stale claim to release")
        lease = view.leases.get(current_state['holder']['claim']) or {}
        from ..device import current
        if lease.get('device') != current().get('id') or not lease.get('pid'):
            raise ValueError("the Stale claim has no local process Istaryo can check")
        pid = lease['pid']
        if _process_alive(pid):
            raise ValueError(f"the Stale claim's holder process (pid {pid}) is still alive")

    tasks.release(state['id'], actor=SYSTEM, workspace=workspace, preserve_status=True, check=check)
    return True, f"released the Stale claim on {state['id']}"


def _ci_reruns(conn) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS mend_ci_reruns ('
        ' run_key TEXT PRIMARY KEY, at REAL NOT NULL, gh_run TEXT NOT NULL, mend_run TEXT)')


def _reserve_rerun(gh_run: str, mend_run: str) -> bool:
    # Persist before submission. An uncertain submission may have reached GitHub.
    with closing(store._connect()) as conn, conn:
        _ci_reruns(conn)
        inserted = conn.execute(
            'INSERT OR IGNORE INTO mend_ci_reruns (run_key, at, gh_run, mend_run) VALUES (?, ?, ?, ?)',
            (gh_run, time.time(), gh_run, mend_run))
        return inserted.rowcount == 1


_CI_URL = re.compile(r'https://github\.com/([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)/actions/runs/([0-9]+)')


def _parse_ci_run(run_id: str, evidence: str, symptom: dict) -> tuple[str | None, str | None]:
    text = run_id.strip()
    urls = (text, evidence, *(link.get('url', '') for link in symptom.get('links', [])),
            symptom.get('facts', ''))
    numeric = text.lstrip('0') if re.fullmatch(r'[0-9]+', text) else None
    for value in urls:
        match = _CI_URL.search(value or '')
        if match:
            repo, number = match.groups()
            number = number.lstrip('0')
            if not text or number == numeric or value == text:
                return number or None, repo
    return numeric or None, None


def _rerun_ci(run: dict, *, task: str, run_id: str, evidence: str, workspace: str) -> tuple[bool, str]:
    symptom = _symptom(run)
    gh_run, repo = _parse_ci_run(run_id, evidence, symptom)
    if not gh_run:
        return False, 'rerun_ci needs a GitHub Actions run id (or a run URL in evidence)'
    targets = sorted({tasks.task_ref(ref) for ref in (task, run.get('task'), symptom.get('task')) if ref})
    return rerun(gh_run, repo, targets=targets, workspace=workspace, reserved_by=run['id'])


def rerun(gh_run: str, repo: str | None, *, targets: list[str], workspace: str, reserved_by: str) -> tuple[bool, str]:
    """Rerun GitHub Actions run ``gh_run`` once, when it finished failed or
    cancelled, no live interactive session holds one of ``targets``, and Mend
    has not re-run it before on this device (ADR 0313): ``rerun_ci``'s check,
    for a mending's request and for Imprint's own rerun after a base fix
    lands (ADR 0327). Returns (performed, reason)."""
    for ref in targets:
        if reason := _live_interactive(_task_state(ref, workspace)):
            return False, reason
    if not prs.available():
        return False, 'GitHub CLI (gh) is missing'
    repo_args = ('--repo', repo) if repo else ()
    try:
        raw = prs._gh('run', 'view', gh_run, '--json', 'databaseId,status,conclusion,url,name', *repo_args,
                      optional=False)
        viewed = json.loads(raw or '{}')
    except (prs.GitHubError, ValueError, TypeError) as error:
        return False, f'could not read CI run {gh_run}: {error}'
    if not isinstance(viewed, dict) or str(viewed.get('databaseId')) != gh_run:
        return False, f'GitHub did not confirm the identity of CI run {gh_run}'
    status = (viewed.get('status') or '').lower()
    conclusion = (viewed.get('conclusion') or '').lower()
    if status != 'completed':
        return False, f"CI run {gh_run} is not finished (status {status or 'unknown'})"
    if conclusion not in ('failure', 'cancelled', 'timed_out', 'startup_failure'):
        return False, f"CI run {gh_run} concluded {conclusion or 'unknown'}: only failed or cancelled runs are re-run"
    # Keep claims from changing between the final check and submission.
    with (_writing(workspace) if targets else nullcontext()) as conn:
        for ref in targets:
            uid = _uid(conn, ref)
            _check_holder(conn, uid, _state(conn, uid))
        if not _reserve_rerun(gh_run, reserved_by):
            return False, f"CI run {gh_run} was already re-run or reserved by Mend"
        try:
            # Board writers have a ten-second SQLite busy timeout.
            timeout = 5 if targets else git.NETWORK_TIMEOUT
            prs._gh('run', 'rerun', gh_run, *repo_args, timeout=timeout, optional=False)
        except prs.GitHubError as error:
            return False, f'CI rerun submission failed or could not be confirmed; reservation kept: {error}'
    return True, f"re-ran CI run {gh_run}" + (f" ({viewed.get('url')})" if viewed.get('url') else '')


def _comment_instructions(run: dict, *, task: str, instructions: str, evidence: str,
                          workspace: str) -> tuple[bool, str]:
    state = _task_state(task, workspace)
    if reason := _live_interactive(state):
        return False, reason
    text = (instructions or evidence or '').strip()
    if not text:
        return False, 'comment_instructions needs the numbered instructions'
    if not _NUMBERED.search(text):
        return False, 'instructions must include numbered steps (1. … or 1) …)'
    body = text if text.lower().startswith(('for the next', 'next worker', 'next reviewer', 'mend')) \
        else f"Mend's instructions for the next worker or reviewer:\n\n{text}"
    tasks.comment(state['id'], body, actor=SYSTEM, workspace=workspace, check=_check_holder)
    return True, f"commented numbered instructions on {state['id']}"


_HANDLERS: dict[str, Callable[..., tuple[bool, str]]] = {
    'remove_blocker': lambda run, **kw: _remove_blocker(run, task=kw['task'], blocker=kw['blocker'],
                                                        evidence=kw['evidence'], workspace=kw['workspace']),
    'repoint_handoff': lambda run, **kw: _repoint_handoff(run, task=kw['task'], evidence=kw['evidence'],
                                                         workspace=kw['workspace']),
    'release_claim': lambda run, **kw: _release_claim(run, task=kw['task'], evidence=kw['evidence'],
                                                      workspace=kw['workspace']),
    'rerun_ci': lambda run, **kw: _rerun_ci(run, task=kw['task'], run_id=kw['run_id'], evidence=kw['evidence'],
                                            workspace=kw['workspace']),
    'comment_instructions': lambda run, **kw: _comment_instructions(
        run, task=kw['task'], instructions=kw['instructions'], evidence=kw['evidence'],
        workspace=kw['workspace']),
}


def request(repair: str, *, task: str = '', blocker: str = '', evidence: str = '',
            run_id: str = '', instructions: str = '', workspace: str = '') -> dict:
    """Ask for one of the five repairs from a running mending.

    Returns ``{performed, repair, reason, log}``. Raises RepairError when the
    caller is not a running mending or the repair name is unknown.
    """
    run = running_mending()
    if run is None:
        raise RepairError('mend_repair is only for a running mending session')
    name = (repair or '').strip()
    if name not in REPAIRS:
        raise RepairError(f"unknown repair {repair!r}: choose one of {', '.join(REPAIRS)}")
    workspace = workspace or run['workspace']
    try:
        if workspace != run['workspace']:
            raise ValueError('A mending can repair only in its own workspace')
        performed, reason = _HANDLERS[name](
            run, task=task, blocker=blocker, evidence=evidence or '',
            run_id=run_id, instructions=instructions or '', workspace=workspace)
    except (ValueError, LookupError, PermissionError, git.GitError) as error:
        performed, reason = False, str(error)
    entry = _log(run, name, performed=performed, reason=reason,
                 task=(task or run.get('task') or None), evidence=evidence or '')
    return {'performed': performed, 'repair': name, 'reason': reason, 'log': entry}


def refusals_for(run_id: str) -> list[dict]:
    """Mend log entries for what ``run_id`` was refused, repairs and decisions
    (ADR 0491), oldest first."""
    with closing(store._connect()) as conn:
        mending._ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM mend_log WHERE run_id = ? AND outcome = 'refused' ORDER BY at",
            (run_id,)).fetchall()
    asked = {*REPAIRS, *DECISIONS}
    return [dict(row) for row in rows if (row['detail'] or '').split(':', 1)[0] in asked]
