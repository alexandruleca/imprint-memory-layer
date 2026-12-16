"""Repair a conflict or failed full CI on a Feature, never on its base."""

from __future__ import annotations

import json

from .. import tasks
from . import feature_review, folders, git, landing_session


def hand_back(feature: dict, project: str, proof: dict, reason: str, workspace: str) -> None:
    result = dict(proof, review='needs_user', detail=reason)
    tasks.feature_branches.verification(feature, project, 'returned', result, workspace=workspace,
                                        findings=[(proof['repair'], reason)])


def start(feature: dict, group: list, proof: dict, workspace: str, launch):
    if (not feature_review._complete(group) or proof.get('members') != feature_review._revisions(group)
            or any(t.get('holder') for t in group) or proof.get('review') == 'needs_user'):
        return None
    if proof.get('attempts', 0) >= 2:
        hand_back(feature, group[0]['project'], proof,
                  f"Two attempts did not resolve {proof['repair']}. {proof['detail']}", workspace)
        return None
    anchor = next((t for t in group if feature_review._merged(t) and 'user' not in t['assignees']), None)
    if not anchor:
        return None
    entry = anchor['feature_branch']
    work = anchor['landing_commit']['reviewed']
    plan = landing_session.plan(entry['branch'], proof['head'], work, [], [], merge=proof['base'])
    plan.update(feature=feature['id'], repair=proof['repair'], reason=proof['detail'])
    return launch(anchor, plan)


def _current(state: dict, plan: dict, workspace: str):
    for feature, entry, group in feature_review._groups(workspace, plan['feature']):
        proof = entry.get('verification') or {}
        if (group[0]['project'] == state['project'] and state.get('feature') == feature['id']
                and entry['branch'] == plan['base'] and feature_review._complete(group)
                and feature_review._revisions(group) == proof.get('members')
                and proof.get('review') != 'needs_user' and proof.get('repair') == plan['repair']
                and proof.get('head') == plan['target'] and proof.get('base') == plan['merge']):
            return feature, entry, proof
    raise ValueError('The Feature changed or was paused during the repair')


def publish(state: dict, plan: dict, workspace: str):
    """The detached landing worktree has been checked by landing_session.complete."""
    folder = folders.resolve(state['project'], workspace)
    if not folder['ok']:
        raise git.GitError(folder['reason'])
    feature, entry, proof = _current(state, plan, workspace)
    remote, base = feature_review._remote(folder, entry)
    path, branch = folder['path'], entry['branch']
    default = git.default_branch(path, remote, refresh=True)
    if (not default or default == branch or git.remote_tip(path, remote, base) != plan['merge']
            or git.remote_tip(path, remote, branch) != plan['target']):
        raise git.GitError('The remote changed during the Feature repair')
    _current(state, plan, workspace)
    code, out, err = git.push_ref(path, remote, plan['tip'], f'refs/heads/{branch}')
    if code:
        raise git.GitError(git.diagnostic(out, err, 'could not publish the Feature repair'))
    result = dict(proof, head=plan['tip'], attempts=proof.get('attempts', 0) + 1,
                  review='waiting', ci='pending', detail='Recheck the repaired Feature')
    result.pop('repair', None)
    tasks.feature_branches.verification(feature, state['project'], 'open', result, workspace=workspace)


def failed(run: dict, state: dict, reason: str) -> bool:
    """Only the repair of these same two revisions consumes an attempt."""
    plan = json.loads(run['refs'] or '{}')
    if not plan.get('repair'):
        return False
    try:
        feature, entry, proof = _current(state, plan, run['workspace'])
    except ValueError:
        return True  # superseded by a new revision or the person's pause
    project, workspace = state['project'], run['workspace']
    result = dict(proof, attempts=proof.get('attempts', 0) + 1)
    if result['attempts'] >= 2:
        hand_back(feature, project, result, f"Two attempts to repair {plan['repair']} failed. {reason}", workspace)
    else:
        tasks.feature_branches.verification(feature, project, entry['landing'], result, workspace=workspace)
    return True
