"""Checked Mend repairs: a mending asks, Imprint re-checks and acts (ADR 0312).

Only a running mending may ask. Each request is logged; Imprint performs the
repair only when its own check holds. Nothing else is repairable, and no
repair touches a Task a live interactive session holds.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Callable

from .. import processes, tasks
from ..tasks.actors import SYSTEM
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
         evidence: str = '') -> dict:
    diagnosis = (f"{'Performed' if performed else 'Refused'} {repair}"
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
    folder = _folder_for(state, workspace)
    missing = guards.unlanded_blockers(state, workspace, commits={blocker: commit})
    if blocker in missing:
        return False, f"{blocker}'s work is not proven on {state['id']}'s base (ADR 0286)"
    tasks.link(state['id'], remove_blockers=[blocker], actor=SYSTEM, workspace=workspace)
    note = (f"Mend removed Blocker {blocker} from {state['id']}: its work is on the base"
            + (f" ({evidence.strip()[:300]})" if evidence.strip() else '') + '.')
    tasks.comment(state['id'], note, actor=SYSTEM, workspace=workspace)
    return True, f"removed {blocker} from {state['id']}'s Blockers"


def _commit_on_remote(path: str, commit: str, remote: str) -> bool:
    """Whether ``commit`` is reachable from any tip on ``remote``."""
    try:
        listed = git.run(path, 'ls-remote', '--heads', remote, network=True, timeout=git.NETWORK_TIMEOUT)
    except git.GitError:
        return False
    tips = [line.split('\t', 1)[0] for line in listed.splitlines() if '\t' in line]
    for tip in tips:
        try:
            if tip == commit or git.is_ancestor(path, commit, tip):
                return True
        except git.GitError:
            continue
    # The commit may be here only as a remote-tracking tip we already have.
    try:
        contained = git.run(path, 'branch', '-r', '--contains', commit)
    except git.GitError:
        return False
    prefix = f'{remote}/'
    return any(line.strip().startswith(prefix) or f' {prefix}' in line
               for line in contained.splitlines() if line.strip())


def _remote_branch_tip(path: str, remote: str, branch: str) -> str | None:
    try:
        listed = git.run(path, 'ls-remote', remote, f'refs/heads/{branch}',
                         network=True, timeout=git.NETWORK_TIMEOUT)
    except git.GitError:
        return None
    for line in listed.splitlines():
        oid, _, ref = line.partition('\t')
        if ref == f'refs/heads/{branch}' and oid:
            return oid
    return None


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
    if _commit_on_remote(path, recorded, remote):
        return False, (f"handoff commit {recorded[:12]} is already on a reachable remote "
                       f"({remote}): nothing to repoint")
    tip = _remote_branch_tip(path, remote, branch)
    if not tip:
        return False, f"{branch} has no tip on {remote} to repoint the handoff to"
    if tip == recorded:
        return False, f"handoff commit {recorded[:12]} is already the tip of {remote}/{branch}"
    text = (f"Mend repointed the handoff to {remote}/{branch}'s tip {tip[:12]} "
            f"(recorded {recorded[:12]} was on no reachable remote"
            + (f"; {evidence.strip()[:200]}" if evidence.strip() else '') + ').')
    tasks.system_checkpoint(state['id'], text, branch=branch, commit=tip,
                            next_step='Continue from the pushed tip', workspace=workspace)
    tasks.comment(state['id'], text, actor=SYSTEM, workspace=workspace)
    return True, f"repointed {state['id']}'s handoff to {tip[:12]} on {remote}/{branch}"


def _holder_lease(state: dict, workspace: str) -> dict:
    """The claim's lease row and raw holder (public() drops claim id when Stale)."""
    from ..tasks.store import _reading
    from ..tasks.view import _view
    with _reading(workspace) as conn:
        view = _view(conn)
        uid = next((s['uid'] for s in view.by_uid.values() if s['id'] == state['id']), None)
        if uid is None:
            return {}
        held = view.by_uid[uid].get('holder')
        if not held:
            return {}
        claim_id = held.get('claim')
        return {'claim': claim_id, 'lease': view.leases.get(claim_id) or {}, 'holder': held}


def _process_alive(pid: int | None) -> bool:
    """Whether ``pid`` still runs; tests patch this without changing Board staleness."""
    return bool(pid) and processes.is_alive(pid)


def _release_claim(run: dict, *, task: str, evidence: str, workspace: str) -> tuple[bool, str]:
    state = _task_state(task, workspace)
    info = _holder_lease(state, workspace)
    holder = info.get('holder')
    # A live interactive holder (Board shows a live claim) is never released.
    if reason := _live_interactive(state):
        return False, reason
    if not state.get('stale'):
        return False, f"{state['id']} has no Stale claim to release"
    if not holder:
        return False, f"{state['id']} has no holder record for its Stale claim"
    lease = info.get('lease') or {}
    pid = lease.get('pid')
    device = lease.get('device')
    from ..device import current
    here = current().get('id')
    if device and device != here:
        return False, (f"the Stale claim's lease is on another device ({device}): "
                       'this device cannot prove its process is gone')
    if _process_alive(pid):
        return False, (f"the Stale claim's holder process (pid {pid}) is still alive: "
                       'Mend releases only when the process is gone')
    session = holder.get('session')
    tasks.release(state['id'], actor=SYSTEM, workspace=workspace, expected_session=session)
    note = (f"Mend released the Stale claim on {state['id']}"
            + (f" ({evidence.strip()[:300]})" if evidence.strip() else '') + '.')
    tasks.comment(state['id'], note, actor=SYSTEM, workspace=workspace)
    return True, f"released the Stale claim on {state['id']}"


def _ci_reruns(conn) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS mend_ci_reruns ('
        ' run_key TEXT PRIMARY KEY, at REAL NOT NULL, gh_run TEXT NOT NULL, mend_run TEXT)')


def _already_rerun(gh_run: str) -> bool:
    with store._connect() as conn:  # noqa: SLF001 — same store as mend_log
        _ci_reruns(conn)
        row = conn.execute('SELECT 1 FROM mend_ci_reruns WHERE run_key = ?', (str(gh_run),)).fetchone()
    return row is not None


def _remember_rerun(gh_run: str, mend_run: str) -> None:
    with store._connect() as conn, conn:  # noqa: SLF001
        _ci_reruns(conn)
        conn.execute(
            'INSERT OR REPLACE INTO mend_ci_reruns (run_key, at, gh_run, mend_run) VALUES (?, ?, ?, ?)',
            (str(gh_run), time.time(), str(gh_run), mend_run))


def _parse_ci_run(run_id: str, evidence: str) -> str | None:
    text = (run_id or '').strip() or (evidence or '')
    if not text:
        return None
    if text.isdigit():
        return text
    match = re.search(r'/actions/runs/(\d+)', text)
    return match.group(1) if match else None


def _rerun_ci(run: dict, *, run_id: str, evidence: str, workspace: str) -> tuple[bool, str]:
    gh_run = _parse_ci_run(run_id, evidence)
    if not gh_run:
        return False, 'rerun_ci needs a GitHub Actions run id (or a run URL in evidence)'
    if not prs.available():
        return False, 'GitHub CLI (gh) is missing'
    if _already_rerun(gh_run):
        return False, f"CI run {gh_run} was already re-run once by Mend: refused a second re-run"
    try:
        raw = prs._gh('run', 'view', gh_run, '--json', 'databaseId,status,conclusion,url,name')  # noqa: SLF001
        viewed = json.loads(raw or '{}')
    except (prs.GitHubError, ValueError, TypeError) as error:
        return False, f'could not read CI run {gh_run}: {error}'
    status = (viewed.get('status') or '').lower()
    conclusion = (viewed.get('conclusion') or '').lower()
    if status != 'completed':
        return False, f"CI run {gh_run} is not finished (status {status or 'unknown'})"
    if conclusion not in ('failure', 'cancelled', 'timed_out', 'startup_failure'):
        return False, f"CI run {gh_run} concluded {conclusion or 'unknown'}: only failed or cancelled runs are re-run"
    try:
        prs._gh('run', 'rerun', gh_run)  # noqa: SLF001
    except prs.GitHubError as error:
        return False, f'gh run rerun failed: {error}'
    _remember_rerun(gh_run, run['id'])
    return True, f"re-ran CI run {gh_run}" + (f" ({viewed.get('url')})" if viewed.get('url') else '')


def _comment_instructions(run: dict, *, task: str, instructions: str, evidence: str,
                          workspace: str, actor: dict | None) -> tuple[bool, str]:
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
    who = actor or SYSTEM
    tasks.comment(state['id'], body, actor=who, workspace=workspace)
    return True, f"commented numbered instructions on {state['id']}"


_HANDLERS: dict[str, Callable[..., tuple[bool, str]]] = {
    'remove_blocker': lambda run, **kw: _remove_blocker(run, task=kw['task'], blocker=kw['blocker'],
                                                        evidence=kw['evidence'], workspace=kw['workspace']),
    'repoint_handoff': lambda run, **kw: _repoint_handoff(run, task=kw['task'], evidence=kw['evidence'],
                                                         workspace=kw['workspace']),
    'release_claim': lambda run, **kw: _release_claim(run, task=kw['task'], evidence=kw['evidence'],
                                                      workspace=kw['workspace']),
    'rerun_ci': lambda run, **kw: _rerun_ci(run, run_id=kw['run_id'], evidence=kw['evidence'],
                                            workspace=kw['workspace']),
    'comment_instructions': lambda run, **kw: _comment_instructions(
        run, task=kw['task'], instructions=kw['instructions'], evidence=kw['evidence'],
        workspace=kw['workspace'], actor=kw.get('actor')),
}


def request(repair: str, *, task: str = '', blocker: str = '', evidence: str = '',
            run_id: str = '', instructions: str = '', workspace: str = '',
            actor: dict | None = None) -> dict:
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
        performed, reason = _HANDLERS[name](
            run, task=task, blocker=blocker, evidence=evidence or '',
            run_id=run_id, instructions=instructions or '', workspace=workspace, actor=actor)
    except (ValueError, LookupError, PermissionError, git.GitError) as error:
        performed, reason = False, str(error)
    entry = _log(run, name, performed=performed, reason=reason,
                 task=(task or run.get('task') or None), evidence=evidence or '')
    if not performed and (task or run.get('task')):
        target = task or run.get('task')
        try:
            who = actor or SYSTEM
            held = mending.live_holder(tasks.get(target, workspace=workspace))
            tasks.comment(
                target,
                f"Mend refused {name}: {reason}",
                actor=who, workspace=workspace,
                to=['holder'] if held else ())
        except (LookupError, ValueError, PermissionError):
            pass
    return {'performed': performed, 'repair': name, 'reason': reason, 'log': entry}


def refusals_for(run_id: str) -> list[dict]:
    """Mend log entries for refused repairs of ``run_id``, oldest first."""
    found = [entry for entry in mending.list_log(limit=200)
             if entry.get('run_id') == run_id and entry.get('outcome') == 'refused'
             and (entry.get('detail') or '').split(':', 1)[0] in REPAIRS]
    return sorted(found, key=lambda e: e.get('at') or 0)
