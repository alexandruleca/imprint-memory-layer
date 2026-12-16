"""Deterministic Dispatcher symptoms, shown whether or not Mend is on (ADR 0299).

The Dispatcher computes these without an agent from the state it already
keeps: pass-over reasons, run records, landing answers, and a cached ``gh``
check of each project's base. Each symptom has a ``dispatch.mend.*``
threshold. They clear themselves when their cause ends.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from urllib.parse import quote

from .. import config, landing, tasks
from ..device import current
from . import base_ci, folders, github, guards, landing_session, loop, pr_ci, prs, releases, store

# Symptom kinds, stable ids for Needs you and the strip.
PASS_OVER = 'pass_over'
FAILURES = 'failures'
SWITCH_OFF = 'switch_off'
NOT_LANDED = 'not_landed'
DEPLOY_CONFLICTS = 'deploy_conflicts'
CI_FAILED = 'ci_failed'
BASE_CI_KEY = 'symptom:ci_failed:'
# Failing checks on Task pull requests, and the same failure on several of one base (ADR 0327).
PR_CI_FAILED = pr_ci.PR_CI_FAILED
BASE_FLAKE = pr_ci.BASE_FLAKE
# A pull request that passed, then fails only after taking in its base's newer work (ADR 0328).
BASE_MOVED_BROKE = pr_ci.BASE_MOVED_BROKE

STOPGAP_DUE = 'stopgap_due'
# Landed work waits for a release that a green base commit could carry (ADR 0332).
RELEASE_DUE = releases.RELEASE_DUE
# Imprint's git stopped: a git failed the check of its private settings folder,
# or a folder was kept after a command (ADR 0424).
GIT_ISOLATION = 'git_isolation'

KINDS = (PASS_OVER, FAILURES, SWITCH_OFF, NOT_LANDED, DEPLOY_CONFLICTS, CI_FAILED, PR_CI_FAILED, BASE_FLAKE,
         BASE_MOVED_BROKE, STOPGAP_DUE, RELEASE_DUE, GIT_ISOLATION)

# Defaults match the Mend grill of 2026-12-01; 0 / false turns a check off.
DEFAULTS = {
    'dispatch.mend.pass_over_minutes': 30,
    'dispatch.mend.failures_in_a_row': 2,
    'dispatch.mend.switch_off': True,
    'dispatch.mend.not_landed_hours': 2,
    'dispatch.mend.deploy_conflicts': 2,
    'dispatch.mend.deploy_conflict_hours': 24,
    'dispatch.mend.ci_failed': True,
    'dispatch.mend.stopgap_due': True,
    **pr_ci.DEFAULTS,
    **releases.DEFAULTS,
}

CI_TTL = 300.0  # seconds a finished-base CI answer is kept
CI_RUN_LIMIT = 50
_ci_cache: dict[tuple[str, str], tuple[float, str, dict[int, dict]]] = {}
# workspace -> (when, [(project, repo, base, latest decided run per workflow)]): what the last check that
# asked found, which Needs you reads without asking GitHub or git itself (ADR 0299).
_ci_found: dict[str, tuple[float, list[tuple[str | None, str, str, dict]]]] = {}
_ci_checking: set[str] = set()  # workspaces whose check runs in the background now
_ci_lock = threading.Lock()
# How a read gets the CI answer: ask now (the CLI, the strip's refresh), start a check in the
# background and show the last answer (the strip), or only the last answer (Needs you).
ASK, SOON, CACHED = 'ask', 'soon', 'cached'


def _setting(key: str):
    from ..config_schema import resolve
    try:
        return resolve(key)[0]
    except (ValueError, TypeError, KeyError):
        return DEFAULTS[key]


def reset() -> None:
    """Forget the CI cache (tests)."""
    _ci_cache.clear()
    _ci_found.clear()
    pr_ci.reset()
    releases.reset()


def _row(*, kind: str, key: str, title: str, facts: str, since: float | None,
         workspace: str, task: str | None = None, project: str | None = None,
         device: str | None = None, now: float | None = None, **detail: str | list[dict] | None) -> dict:
    """One symptom. ``detail`` holds fields a kind adds, such as a not-landed Task's
    ``cause`` and ``action``, by which the strip groups alike symptoms."""
    at = now if now is not None else time.time()
    age = max(0.0, at - since) if since else 0.0
    return {
        'kind': kind, 'id': key, 'task': task, 'title': title, 'facts': facts,
        'reason': facts,  # Needs you reads reason; strip and status prefer facts
        'since': since, 'age': age, 'workspace': workspace, 'project': project,
        'device': device or current().get('id'),
        **detail,
    }


def pass_over_active(role: str | None, state: dict) -> bool:
    """Mend can run before the Dispatcher refreshes the role's candidate list."""
    if state['status'] in ('done', 'cancelled'):
        return False
    return role != 'review' or state['status'] == 'review'


def _pass_overs(workspace: str, *, now: float) -> list[dict]:
    minutes = int(_setting('dispatch.mend.pass_over_minutes'))
    if minutes <= 0:
        return []
    threshold = minutes * 60.0
    found = []
    for entry in loop.pass_overs(workspace):
        since = entry['since']
        if now - since < threshold:
            continue
        task = entry['task']
        # A refused mending must never become a pass_over symptom (mend:… is not a Task id).
        if isinstance(task, str) and task.startswith('mend:'):
            continue
        try:
            state = tasks.get(task, workspace=workspace)
            title = state['title']
            project = state.get('project')
        except LookupError:
            continue
        if not pass_over_active(entry['role'], state):
            continue
        facts = (f"Passed over for the same reason for {minutes}+ minutes: {entry['reason']}")
        found.append(_row(kind=PASS_OVER, key=f'symptom:pass_over:{workspace}:{task}:{since:.3f}',
                          title=title, facts=facts, since=since, workspace=workspace,
                          task=task, project=project, now=now, passed_role=entry['role']))
    return found


def _failures(*, now: float, workspace: str) -> list[dict]:
    threshold = int(_setting('dispatch.mend.failures_in_a_row'))
    if threshold <= 0:
        return []
    count = guards.failures_in_a_row()
    if count < threshold:
        return []
    runs = [run for run in store.recent(100) if not guards.outside_failure_row(run)]
    recent = [run for run in runs if run['outcome'] == 'failed']
    since = recent[0]['ended_at'] if recent else now
    # The streak's oldest failure among the consecutive ones, read as failures_in_a_row
    # reads them: a mending of this symptom must not change its facts (ADR 0311).
    streak = []
    switched_on = store.last_switched_on()
    for run in runs:
        if run['started_at'] < switched_on or run['outcome'] != 'failed':
            break
        streak.append(run)
    if streak:
        since = min(r['ended_at'] or r['started_at'] for r in streak)
    device = current()
    latest = ''
    if streak:
        latest = f" (latest: {streak[0].get('task') or 'a Task'})"
    facts = f"{count} Dispatched sessions failed in a row on this device{latest}."
    return [_row(kind=FAILURES, key=f'symptom:failures:{device["id"]}:{since:.3f}',
                 title=f"{device.get('name') or 'This device'}'s Dispatcher",
                 facts=facts, since=since, workspace=workspace, device=device['id'], now=now)]


def _switch_off(*, now: float, workspace: str) -> list[dict]:
    """The failure limit switched this workspace's Dispatcher off, and its flow roles are still off: only a
    switch-off the Dispatcher recorded counts, never the person's own off (ADR 0299)."""
    if not _setting('dispatch.mend.switch_off'):
        return []
    off = store.switch_off(workspace)
    if not off or store.roles(workspace) - {'mend'}:
        return []
    device = current()
    last = f" The last was on {off['task']}." if off.get('task') else ''
    facts = (f"Switched itself off after {off['failures']} Dispatched sessions failed in a row "
             f"(the limit is {off['failure_limit']}).{last} Tick its roles again when that is fixed.")
    return [_row(kind=SWITCH_OFF, key=f"symptom:switch_off:{workspace}:{off['at']:.3f}",
                 title=f"{device.get('name') or 'This device'}'s Dispatcher",
                 facts=facts, since=off['at'], workspace=workspace, device=device['id'], now=now)]


def _stopgaps_due(*, now: float, workspace: str) -> list[dict]:
    """A recorded stopgap whose restore condition holds on this device (Mend 5.4)."""
    if not _setting('dispatch.mend.stopgap_due'):
        return []
    from . import stopgaps
    device = current()
    found = []
    for entry in stopgaps.due(workspace, now=now):
        facts = (f"Stopgap due: {stopgaps.label(entry)} is {entry['current']} "
                 f"(was {entry['previous']}), {stopgaps.condition_text(entry)}.")
        found.append(_row(
            kind=STOPGAP_DUE, key=f"symptom:stopgap_due:{entry['id']}",
            title=f"Restore {stopgaps.label(entry)}",
            facts=facts, since=entry['at'], workspace=workspace,
            device=device['id'], now=now, stopgap=entry['id'],
            setting=entry['key'] if entry['kind'] == stopgaps.KIND_SETTING else None,
            role=entry['key'] if entry['kind'] == stopgaps.KIND_ROLE else None))
    return found


def _git_isolation(*, now: float, workspace: str) -> list[dict]:
    """Imprint's git on this device: a git that failed the check of the
    private settings folder, which runs none of the commands that read a
    repository's settings, and folders kept after a command, while they are
    there (ADR 0424). Shown whatever the thresholds; no Mend session can
    change git."""
    from .. import git_private
    device = current()
    title = f"Istaryo's git on {device.get('name') or 'this device'}"
    found = git_private.problems()
    rows = []
    for place, failure in sorted(found['failures'].items()):
        if isinstance(failure, dict) and failure.get('message'):
            rows.append(_row(kind=GIT_ISOLATION, key=f"symptom:git_isolation:{device['id']}:{place}",
                             title=title, facts=failure['message'], since=failure.get('at'), workspace=workspace,
                             device=device['id'], now=now))
    for kept in found['kept']:
        where = f" in {kept['distro']}" if kept.get('distro') else ''
        facts = (f"Istaryo's git kept {kept['folder']}{where}: after git {kept.get('command') or 'a command'} that "
                 'private settings folder held what Istaryo had not put there, and the command failed. '
                 'Look at it, then delete it.')
        rows.append(_row(kind=GIT_ISOLATION, key=f"symptom:git_isolation:{device['id']}:{kept['folder']}",
                         title=title, facts=facts, since=kept.get('at'), workspace=workspace,
                         device=device['id'], now=now))
    return rows


def _not_landed(workspace: str, by_id: dict, *, now: float, show_unknown: bool,
                show_merge_waits: bool) -> list[dict]:
    hours = float(_setting('dispatch.mend.not_landed_hours'))
    if hours <= 0:
        return []
    threshold = hours * 3600.0
    found = []
    for state in tasks.listing(status='done', workspace=workspace):
        if state.get('kind') == 'feature':
            continue
        answer = by_id.get(state['id'])
        unknown_here = (show_unknown and answer and answer.get('unknown') and answer.get('has_checkout'))
        if not landing.waits(answer) and not unknown_here:
            continue
        since = answer.get('since') or state.get('status_at') or state.get('updated_at') or now
        if now - since < threshold:
            continue
        reason = landing.label(answer.get('reason'))
        action = answer.get('action') or None
        links = landing.pull_request_links(answer)
        kind = NOT_LANDED
        if answer.get('reason') == landing.WAITING_MERGE:
            # A person's turn to merge is healthy. Keep the PR chips on the strip (ADR 0373).
            if not (show_merge_waits and links):
                continue
            kind = landing.WAITING_MERGE
            merge_action = landing.ACTIONS[landing.WAITING_MERGE]
            if isinstance(action, str) and action.startswith(merge_action):
                action = merge_action
            facts = f'Waiting for your merge. {action or ""}'
        elif unknown_here:
            facts = f'Landing status is {reason}. {action or ""}'.strip()
            action = None  # all unknown-here tasks share the last strip group
        else:
            facts = (f'Done but not landed for {hours:g}+ hours: {reason}.'
                     + (f' {action}' if action else ''))
        found.append(_row(kind=kind,
                          key=f'symptom:{kind}:{state["id"]}:{since:.3f}',
                          title=state['title'], facts=facts.strip(), since=since,
                          workspace=workspace, task=state['id'],
                          project=state.get('project'), now=now,
                          cause=reason, action=action, links=links))
    return found


def _conflicts_of(task: str, workspace: str) -> list[tuple[float, list[str]]]:
    """When Land met conflicts on ``task``, newest first, with the files: each landing
    session that began with Git stopped on conflicts, this device's from its runs and a
    paired device's from the note at its end, each run once, since the person last took
    the Task back (ADR 0292)."""
    try:
        history = tasks.history(task, workspace=workspace)
    except LookupError:
        return []
    after = guards.handed_back_at(history)
    found, seen = [], set()
    for run in store.runs_of(task):
        files = landing_session.conflict_files(run)
        if run.get('workspace') == workspace and files and run['started_at'] > after:
            seen.add(run['id'])
            found.append((float(run['started_at']), files))
    for event in history:
        tag = event['data'].get('dispatch') if event['kind'] == 'comment' and event['actor'] == 'system' else None
        if (isinstance(tag, dict) and tag.get('role') == store.LANDING_ROLE and tag.get('conflicts')
                and tag.get('run') not in seen and event['recorded_at'] > after):
            seen.add(tag.get('run'))
            found.append((float(event['recorded_at']), [str(name) for name in tag['conflicts']]))
    # Newest first; of two recorded in the same clock tick, the later one in history.
    return [pair for _, pair in sorted(enumerate(found), key=lambda item: (-item[1][0], -item[0]))]


def _deploy_conflicts(workspace: str, by_id: dict, *, now: float) -> list[dict]:
    """A Done Task, not landed, on which Land met conflicts ``dispatch.mend.deploy_conflicts``
    times within ``deploy_conflict_hours`` (ADR 0299). Under ADR 0292 a conflict starts a
    landing session and the Task stays Done, so each landing that began with conflicts is
    one; the symptom ends when the Task lands or the conflicts leave the window."""
    count_needed = int(_setting('dispatch.mend.deploy_conflicts'))
    window_hours = float(_setting('dispatch.mend.deploy_conflict_hours'))
    if count_needed <= 0 or window_hours <= 0:
        return []
    window = window_hours * 3600.0
    found = []
    # The landing map contains current Done Tasks, including ones only a peer tried to land.
    for task_id, answer in sorted(by_id.items()):
        if answer.get('landed'):
            continue
        met = [(at, files) for at, files in _conflicts_of(task_id, workspace) if now - at <= window]
        if len(met) < count_needed:
            continue
        since = met[count_needed - 1][0]  # when the threshold was crossed
        try:
            state = tasks.get(task_id, workspace=workspace)
            title, project = state['title'], state.get('project')
        except LookupError:
            title, project = task_id, None
        latest = met[0][1]
        files = ', '.join(latest[:5]) + (f' and {len(latest) - 5} more' if len(latest) > 5 else '')
        facts = (f"Land met conflicts on it {len(met)} times in the last {window_hours:g} hours, "
                 f"most recently in {files}.")
        found.append(_row(kind=DEPLOY_CONFLICTS,
                          key=f'symptom:deploy_conflicts:{task_id}:{since:.3f}',
                          title=title, facts=facts, since=since,
                          workspace=workspace, task=task_id, project=project, now=now))
    return found


def _ci_answer(repo: str, branch: str, head: str, *, refresh: bool = False) -> dict[int, dict]:
    """The latest push-run success or failure on the current branch head, keyed by workflow ID."""
    key = (repo, branch)
    held = _ci_cache.get(key)
    if held and held[1] != head:
        held = None
    if not refresh and held and time.monotonic() - held[0] < CI_TTL:
        return held[2]
    if not prs.available():
        _ci_cache[key] = (time.monotonic(), head, {})
        return {}
    try:
        raw = prs._gh(  # noqa: SLF001 — shared gh runner
            'run', 'list', '--repo', repo, '--branch', branch,
            '--event', 'push', '--commit', head, '--status', 'completed', '--limit', str(CI_RUN_LIMIT),
            '--json', 'conclusion,url,displayTitle,headSha,updatedAt,workflowName,workflowDatabaseId',
            optional=True)
        listed = json.loads(raw or '[]')
        if not isinstance(listed, list) or any(not isinstance(run, dict) for run in listed):
            raise ValueError('unexpected GitHub CI response')
    except github.Deferred:
        # The gate holds optional polling and says so once (ADR 0326): keep the last answer.
        answer = held[2] if held else {}
        _ci_cache[key] = (time.monotonic(), head, answer)
        return answer
    except (prs.GitHubError, ValueError, TypeError) as error:
        print(f'[imprint] mend could not read CI for {repo}@{branch}: {error}', file=sys.stderr, flush=True)
        _ci_cache[key] = (time.monotonic(), head, {})
        return {}
    answer, undecided = {}, set()
    for run in listed:  # GitHub lists runs newest first.
        workflow = run.get('workflowDatabaseId')
        if not isinstance(workflow, int) or run.get('headSha') != head:
            continue
        conclusion = run.get('conclusion')
        if isinstance(conclusion, str) and (conclusion == 'success' or conclusion in base_ci._FAILURES):
            answer.setdefault(workflow, run)
        else:
            undecided.add(workflow)
    if held:
        for workflow in undecided.intersection(held[2]):
            answer.setdefault(workflow, held[2][workflow])
    _ci_cache[key] = (time.monotonic(), head, answer)
    return answer


def _ci_runs(workspace: str, *, ci: str) -> list[tuple[str | None, str, str, dict]]:
    """The latest decided push run per workflow on each project's GitHub base.
    When the last answer is older than ``CI_TTL``: ``ASK`` checks the projects and ``gh``
    now; ``SOON`` starts that check in the background and returns the last answer;
    ``CACHED`` returns the last answer however old. Needs you never waits on the network
    or git for it, and the strip waits only on the first check (ADR 0299)."""
    held = _ci_found.get(workspace)
    if held and time.monotonic() - held[0] < CI_TTL:
        return held[1]
    if ci == SOON:
        _check_soon(workspace)
    if ci != ASK:
        return held[1] if held else []
    return _check_ci(workspace)


def _check_soon(workspace: str) -> None:
    with _ci_lock:
        if workspace in _ci_checking:
            return
        _ci_checking.add(workspace)

    def check():
        try:
            _check_ci(workspace)
        except Exception as error:  # a background check must never take the server down
            print(f'[imprint] mend could not check CI in {workspace}: {error}', file=sys.stderr, flush=True)
        finally:
            with _ci_lock:
                _ci_checking.discard(workspace)
    threading.Thread(target=check, name=f'mend-ci-{workspace}', daemon=True).start()


def _ci_head(repo: str, base: str) -> str:
    branch = quote(base, safe='')
    head = prs._gh('api', f'repos/{repo}/branches/{branch}', '--jq', '.commit.sha', optional=True).strip()
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', head):
        raise ValueError('GitHub did not return a branch commit')
    return head


def _check_ci(workspace: str) -> list[tuple[str | None, str, str, dict]]:
    if not prs.available():
        _ci_found[workspace] = (time.monotonic(), [])
        pr_ci.check(workspace)
        releases.check(workspace)
        return []
    pr_ci.check(workspace)  # failing checks of Task pull requests, from the batched list (ADR 0327)
    try:  # landed work that waits for a release (ADR 0332)
        releases.check(workspace)
    except Exception as error:  # the base's own CI check must still run
        print(f'[imprint] mend could not check for a release in {workspace}: {error}', file=sys.stderr, flush=True)
    if not _setting('dispatch.mend.ci_failed'):
        _ci_found[workspace] = (time.monotonic(), [])  # no base CI asked for: only the pull requests'
        return []
    from . import git
    found, seen = [], set()
    land = {(state['repo'], state['base']) for state in store.base_ci_rows(workspace)
            if state.get('failure') or state['verdict'] != 'unavailable'}
    for project in folders.open_projects(workspace):
        if not project.get('ok'):
            continue
        try:
            base = guards.project_base(project, workspace)
        except (ValueError, OSError):
            continue
        remote = guards.remote_of(project, base) or 'origin'
        try:
            url = git.run(project['path'], 'remote', 'get-url', remote)
        except git.GitError:
            continue
        repo = (prs.github_repo(url) or '').lower()
        key = repo, base
        if not repo or key in land or key in seen:
            continue
        seen.add(key)
        try:
            head = _ci_head(repo, base)
        except github.Deferred:
            held = _ci_cache.get(key)
            runs = held[2] if held else {}
        except (prs.GitHubError, ValueError) as error:
            print(f'[imprint] mend could not read the remote head of {repo}@{base}: {error}',
                  file=sys.stderr, flush=True)
            continue
        else:
            runs = _ci_answer(repo, base, head)
        found.extend((project.get('project'), repo, base, run) for run in runs.values())
    _ci_found[workspace] = (time.monotonic(), found)
    return found


def _ci_failed(workspace: str, *, now: float, ci: str = ASK) -> list[dict]:
    found = []
    managed = {(state['repo'], state['base']): state for state in store.base_ci_rows(workspace)}
    for (repo, base), state in managed.items():
        failure = state.get('failure')
        if not failure:
            continue
        since = failure['since']
        merges = ', '.join(f"{merge['task']} ({merge['head'][:12]})" for merge in state['merges'])
        facts = f"Land is held by failed CI at {failure['head']}. "
        facts += f"Land updates since the last known green result: {merges or 'none recorded'}."
        row = _row(kind=CI_FAILED, key=f'symptom:land_ci:{repo}:{base}:{since:.6f}',
                   title=f'{repo}@{base}', facts=facts, since=since, workspace=workspace,
                   project=state['project'], now=now)
        url = failure['url']
        if re.fullmatch(r'https://github\.com/[^/]+/[^/]+/actions/runs/[0-9]+(?:/attempts/[0-9]+)?', url):
            row['links'] = [{'label': 'Failed CI run', 'url': url}]
        found.append(row)
    if not _setting('dispatch.mend.ci_failed'):
        return found
    failures: dict[tuple[str | None, str, str, str], list[dict]] = {}
    for project, repo, base, run in _ci_runs(workspace, ci=ci):
        state = managed.get((repo.lower(), base))
        if state and (state.get('failure') or state['verdict'] != 'unavailable'):
            continue  # Land's exact-head verdict owns this destination's CI symptom.
        if run.get('conclusion') in base_ci._FAILURES:
            head = run.get('headSha')
            if not isinstance(head, str) or not head:
                continue
            failures.setdefault((project, repo, base, head), []).append(run)
    for (project, repo, base, head), runs in failures.items():
        since = min((stamp for run in runs if (stamp := pr_ci._when(run.get('updatedAt'))) is not None),
                    default=now)
        names = [run.get('workflowName') or run.get('displayTitle') or f'{repo} CI' for run in runs]
        reports = [f"{name} ({run['conclusion']}) {run.get('url') or ''}".rstrip()
                   for name, run in zip(names, runs)]
        facts = f"CI failed on {base} at {head[:12]}. " + '. '.join(reports)
        found.append(_row(kind=CI_FAILED, key=f'{BASE_CI_KEY}{repo.lower()}:{base}:{head}',
                          title=names[0] if len(names) == 1 else f'{repo}@{base}',
                          facts=facts, since=since, workspace=workspace, project=project, now=now))
    return found


def _pull_requests(workspace: str, *, now: float, ci: str) -> list[dict]:
    """``base_flake`` and ``pr_ci_failed`` (ADR 0327), from the check that also reads the base's CI:
    asked, started or read as ``ci`` says."""
    if not _setting('dispatch.mend.pr_ci_failed'):
        return []
    runs = _ci_runs(workspace, ci=ci)
    # A base whose own CI fails explains its pull requests' failures as well as their moves do (ADR 0328).
    base_red = {(repo.lower(), base) for _, repo, base, run in runs
                if run.get('conclusion') in base_ci._FAILURES}
    base_red |= {(state['repo'], state['base']) for state in store.base_ci_rows(workspace) if state.get('failure')}
    return pr_ci.rows(workspace, now=now, row=_row, base_red=base_red)


def _releases(workspace: str, *, now: float, ci: str) -> list[dict]:
    """``release_due`` (ADR 0332), found with the base's CI check: asked, started or read as ``ci`` says."""
    if not _setting('dispatch.mend.release_due'):
        return []
    _ci_runs(workspace, ci=ci)
    return releases.rows(workspace, now=now, row=_row)


def compute(workspace: str | None = None, *, now: float | None = None, ci: str = ASK,
            show_unknown_landing: bool = False, show_merge_waits: bool = False) -> list[dict]:
    """Active symptoms for ``workspace`` on this device, newest first.

    Shown whether or not the Mend role is on. Each entry names its Task or
    device and the facts that make it a symptom. ``ci`` is how the CI answer
    is read when it is older than ``CI_TTL``: ``ASK``, ``SOON`` or ``CACHED``.
    Only the Dispatcher strip requests local unknown checks and human merge links.
    """
    active = workspace or config.get_active_workspace()
    at = now if now is not None else time.time()
    by_id = landing.refresh(active)  # the landing state the Board already keeps, cached per device
    found = [
        *_pass_overs(active, now=at),
        *_failures(now=at, workspace=active),
        *_switch_off(now=at, workspace=active),
        *_stopgaps_due(now=at, workspace=active),
        *_git_isolation(now=at, workspace=active),
        *_not_landed(active, by_id, now=at, show_unknown=show_unknown_landing,
                     show_merge_waits=show_merge_waits),
        *_deploy_conflicts(active, by_id, now=at),
        *_ci_failed(active, now=at, ci=ci),
        *_pull_requests(active, now=at, ci=ci),
        *_releases(active, now=at, ci=ci),
    ]
    found.sort(key=lambda row: (row.get('cause') == landing.label(landing.UNKNOWN), -(row['since'] or 0)))
    return found


def needs_you_rows(workspace: str, *, now: float | None = None) -> list[dict]:
    """Needs-you rows for the Symptoms group (kind ``symptom``). Needs you answers
    in about a second, so its CI symptom is what the strip or status last found."""
    from . import mending

    rows = []
    for item in compute(workspace, now=now, ci=CACHED):
        diagnoses = mending.failed_diagnoses(item)
        reason = item['facts']
        row_id = item['id']
        if len(diagnoses) >= 2:
            row_id = f'mend-failed:{item.get("task") or item["device"]}:{mending.board_key(item)}'
            reason += '\n\nTwo mendings failed. ' + ' '.join(
                f'Attempt {number}: {diagnosis}' for number, diagnosis in enumerate(diagnoses[:2], 1))

        rows.append({
            'kind': 'symptom',
            'id': row_id,
            'task': item.get('task'),
            'title': item['title'],
            'reason': reason,
            'since': item.get('since'),
            'workspace': workspace,
            'project': item.get('project'),
            'symptom': item['kind'],
            'facts': reason,
            'age': item.get('age'),
            'device': item.get('device'),
            **({'links': item['links']} if item.get('links') else {}),
        })
    return rows
