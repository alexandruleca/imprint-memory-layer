"""Publish a reviewed Feature once, in base order, from any paired device."""

from __future__ import annotations

import sys
import time
import uuid

from .. import tasks
from . import base_ci, deploy, feature_repair, feature_review, feature_work, folders, git, guards, merge_repo, store, worktrees


def _ready(feature: dict, entry: dict, group: list) -> bool:
    proof = entry.get('verification') or {}
    return (entry.get('landing') == 'queued' and not entry.get('paused')
            and feature.get('dispatch') and proof.get('review') == 'passed'
            and proof.get('ci') in ('green', 'none') and not proof.get('draft')
            and proof.get('members') == feature_review._revisions(group)
            and all(guards.is_oid(proof.get(key)) for key in ('base', 'head'))
            and feature_review._complete(group) and not any(t.get('holder') for t in group))


def _build(folder: dict, feature: str, branch: str, base: str, head: str) -> str:
    """Make the two-parent record of the tested tree without changing a file."""
    vault = merge_repo.ensure(folder)
    try:
        merge_repo.take(folder, vault, feature, {'target': base, 'work': head})
        if not git.is_ancestor(vault, base, head):
            raise git.GitError('The Feature must be reviewed with the current base')
        commit = git.run(vault, 'commit-tree', git.tree_id(vault, head), '-p', base, '-p', head,
                         *merge_repo.signing(folder, vault), '-m', f'Merge {branch} ({feature})')
        merge_repo.give(folder, vault, commit)
        return commit
    finally:
        merge_repo.forget(vault, feature)


def _cleanup(path: str, remote: str, entry: dict, group: list, default: str) -> None:
    """Only retire managed refs still at the revision Land consumed."""
    names = {entry['branch']: entry['verification']['head']}
    for child in group:
        name = (child.get('last_checkpoint') or {}).get('branch') or ''
        if name.startswith(worktrees.branch_prefix(child['id'])) and tasks.clean_branch(name):
            names[name] = (child.get('landing_commit') or {}).get('reviewed')
    for name, tip in names.items():
        if not tip or name == default or git.remote_tip(path, remote, name) != tip:
            continue
        ref = f'refs/heads/{name}'
        # Same compare-and-delete as Task cleanup. No forced branch update.
        code, out, err = git.result(path, 'push', '--quiet', f'--force-with-lease={ref}:{tip}',
                                    '--delete', '--', remote, ref, timeout=git.NETWORK_TIMEOUT, network=True)
        if code:
            print(f"[imprint] kept {name}: {git.diagnostic(out, err, 'could not retire branch')}", file=sys.stderr)


def _record(feature, entry, group, workspace, folder, remote, base, commit, default):
    project, run_id, now = group[0]['project'], uuid.uuid4().hex[:12], time.time()
    tasks.feature_branches.landed(feature, project, commit, run_id, workspace)
    run = deploy._record(run_id, dict(feature, project=project), workspace, now, 'deployed',
                         f"Feature {feature['id']} landed at {commit}", entry['branch'], base)
    try:
        _cleanup(folder['path'], remote, entry, group, default)
    except git.GitError as error:
        print(f"[imprint] Feature {feature['id']} landed, but cleanup stopped: {error}", file=sys.stderr)
    return run


def _publish(workspace: str, feature: dict, entry: dict, group: list, deferred: set):
    project, proof = group[0]['project'], entry['verification']
    folder = folders.resolve(project, workspace)
    if not folder['ok']:
        return None
    path = folder['path']
    remote, base = feature_review._remote(folder, entry)
    default = git.default_branch(path, remote, refresh=True)
    if not default or not deploy._allowed(base, default):
        return None
    target, head = proof['base'], proof['head']
    url = git.run(path, 'remote', 'get-url', remote)
    if not base_ci.permits(workspace, project, path, remote, url, base, target, deferred=deferred):
        return None
    commit = _build(folder, feature['id'], entry['branch'], target, head)
    # A pause, new child, changed remote or another device's landing wins.
    if git.remote_tip(path, remote, entry['branch']) != head or git.remote_tip(path, remote, base) != target:
        return None
    default = git.default_branch(path, remote, refresh=True)
    if (not default or default == entry['branch'] or not deploy._allowed(base, default)
            or 'land' not in store.roles(workspace) or store.pr_only(workspace)):
        return None
    if not any(observed == entry and _ready(parent, observed, live)
               for parent, observed, live in feature_review._groups(workspace, feature['id'])
               if live[0]['project'] == project):
        return None
    code, out, err = git.push_ref(path, remote, commit, f'refs/heads/{base}')
    if code:
        if git.remote_tip(path, remote, base) != target:
            return None  # a competing fast-forward won, the next pass refreshes review and CI
        raise git.GitError(git.diagnostic(out, err, 'could not publish the Feature'))
    base_ci.pushed(url, base, feature['id'], commit)
    return _record(feature, entry, group, workspace, folder, remote, base, commit, default)


def land(workspace: str, *, pr_only: bool, deferred: set, start_landing):
    if pr_only or not tasks.feature_branches.enabled():
        return None
    groups = sorted(feature_review._groups(workspace),
                    key=lambda item: (item[0]['status_at'], item[0]['id'], item[2][0]['project']))
    for feature, entry, group in groups:
        try:
            proof = entry.get('verification') or {}
            if proof.get('repair'):
                run = feature_repair.start(feature, group, proof, workspace, start_landing)
                if run:
                    return run
            elif _ready(feature, entry, group):
                run = _publish(workspace, feature, entry, group, deferred)
                if run:
                    return run
        except (git.GitError, OSError, LookupError, ValueError) as error:
            print(f"[imprint] could not land Feature {feature['id']}: {error}", file=sys.stderr, flush=True)
    return None


def recover(feature: dict, entry: dict, group: list, workspace: str, folder: dict,
            remote: str, base: str, default: str) -> bool:
    """A peer may have published and retired the branch before its Board event arrived."""
    proof = entry['verification']
    path = folder['path']
    tip = feature_work._fetch(path, remote, base)
    if (not tip or tip == proof['base'] or not git.has_commit(path, proof['head'])
            or not git.is_ancestor(path, proof['head'], tip)):
        return False
    merge = git.landing_merge(path, proof['head'], tip)
    if (not merge or git.run(path, 'rev-list', '--parents', '-1', merge).split()
            != [merge, proof['base'], proof['head']] or git.tree_id(path, merge) != git.tree_id(path, proof['head'])):
        return False
    _record(feature, entry, group, workspace, folder, remote, base, merge, default)
    return True
