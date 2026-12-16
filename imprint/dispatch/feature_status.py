"""One Board snapshot for progress cards and the local landing queue.

Reads never refresh a branch or start Land. The Dispatcher checks the remote
again when it takes its turn. The dashboard alone offers these person actions.
"""
from __future__ import annotations

from .. import config, tasks
from . import feature_queue, feature_review, feature_work, store


def _stage(feature, entry, group, children, workspace, kept, enabled):
    proof = entry.get('verification') or {}
    if feature['status'] == 'cancelled':
        return 'cancelled'
    if entry.get('landing') == 'landed':
        return 'landed'
    if not enabled:
        return 'disabled'
    if group and feature_queue.publishing(workspace, feature['id'], group[0]['project']):
        return 'landing'
    if entry.get('paused'):
        return 'paused'
    if (proof.get('review') == 'needs_user' or 'user' in feature['assignees']
            or any(t.get('blocked') or ('user' in t['assignees'] and t['status'] != 'done') for t in group)):
        return 'person'
    if not group or any(t['status'] != 'done' for t in group):
        return 'tasks'
    if not any((t.get('last_checkpoint') or {}).get('commit') for t in group):
        return 'no_changes'
    if not feature.get('dispatch'):
        return 'manual'
    if tasks.kept_away(feature, kept) or any(tasks.kept_away(t, kept) for t in group):
        return 'device'
    if not feature_review._complete(group):
        return 'merging'
    if not feature_work.destination(group[0]):
        return 'merging'
    if proof.get('members') != feature_review._revisions(group):
        return 'review'
    if proof.get('repair') == 'conflict':
        return 'conflict'
    if proof.get('ci') == 'red':
        return 'failed'
    if proof.get('review') != 'passed':
        return 'review'
    if feature_review._blocked(group, children, workspace):
        return 'dependency'
    if proof.get('ci') not in ('green', 'none') or proof.get('draft'):
        return 'checks'
    if proof.get('pull') and proof.get('requested'):
        return 'pull'
    if not feature_queue._ready(feature, entry, group):
        return 'refresh'
    if 'land' not in store.roles(workspace):
        return 'land_off'
    return 'queued'


def _projects(feature, children):
    return ({t['project'] for t in children if t['status'] != 'cancelled'}
            or {feature['project']}) | set(feature.get('branches') or {})


def attach(entries: list[dict], workspace: str) -> None:
    """Add a per-repository progress report, using Land's order, never title order."""
    enabled = tasks.feature_branches.enabled()
    kept = tasks.keeping(workspace) if enabled else set()
    queue = []
    for row in entries:
        feature, children = row['feature'], row['tasks']
        if not enabled and not feature.get('branches'):
            continue
        reports = []
        for project in sorted(_projects(feature, children)):
            entry = tasks.feature_branches.repo_entry(feature, project)
            if entry.get('mode') != 'branch' and not tasks.feature_branches.lands_as_branch(feature, project, workspace):
                continue
            group = [t for t in children if t['project'] == project and t['status'] != 'cancelled'
                     and (entry.get('landing') == 'landed' or (t.get('feature_branch') or {}).get('landing') != 'landed')]
            stage = _stage(feature, entry, group, children, workspace, kept, enabled)
            merged = sum(feature_review._merged(t) for t in group)
            report = dict(project=project, stage=stage, merged=merged, total=len(group),
                          remaining=sum(t['status'] != 'done' for t in group),
                          can_opt_out=enabled and feature['status'] != 'cancelled' and not entry.get('branch')
                          and not feature.get('branch_default')
                          and not tasks.feature_branches.feature_has_started(feature, workspace))
            reports.append(report)
            if stage in ('landing', 'queued'):
                queue.append((stage != 'landing', feature_queue.order(feature, project), report))
        if reports:
            row['repositories'] = reports
    for position, (_, _, report) in enumerate(sorted(queue), 1):
        report['position'] = position


def change(task_id: str, body: dict) -> dict:
    """The authenticated dashboard's explicit action, scoped to the displayed workspace."""
    project, action = body.get('project'), body.get('action')
    workspace = config.get_active_workspace()
    if body.get('workspace') != workspace:
        raise ValueError('The workspace changed. Reload the Features tab.')
    feature = tasks.get(task_id, workspace=workspace)
    if feature['kind'] != 'feature' or not isinstance(project, str):
        raise ValueError('Choose a Feature and a project.')
    children = tasks.listing(feature=task_id, archived=True, workspace=workspace)
    if project not in _projects(feature, children):
        raise ValueError('This project does not belong to this Feature.')
    if action == 'delete':
        return feature_work.delete_cancelled(task_id, project, body.get('confirm'), workspace)
    entry = tasks.feature_branches.repo_entry(feature, project)
    if (feature['status'] == 'cancelled' or entry.get('landing') == 'landed'
            or not tasks.feature_branches.lands_as_branch(feature, project, workspace)):
        raise ValueError('This Feature has no active branch workflow in this project.')
    if action == 'opt-out' and not entry.get('branch'):
        return tasks.feature_branches.set_mode(task_id, project, 'per-task', workspace=workspace, before_start=True)
    if action in ('pause', 'resume'):
        return tasks.feature_branches.set_paused(task_id, project, action == 'pause', workspace=workspace)
    raise ValueError('Choose an available Feature action.')
