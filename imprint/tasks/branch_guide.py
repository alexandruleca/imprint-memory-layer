"""One starting point for the Board, manual checkpoints and the Dispatcher."""
from __future__ import annotations

from . import feature_branches
from .text import one_line


def _shared(state: dict, workspace: str | None) -> tuple[str, bool] | None:
    from ..dispatch import feature_work

    feature = state.get('feature')
    if not feature:
        return None
    entry = feature_work.destination(state)
    if entry:
        return entry['branch'], False
    from .view import get
    parent = get(feature, workspace=workspace)
    if not feature_branches.lands_as_branch(parent, state['project'], workspace):
        return None
    if state.get('feature_branch') or parent['status'] == 'cancelled':
        raise ValueError('The Feature branch is unavailable')
    entry = feature_branches.repo_entry(parent, state['project'])
    return feature_work.branch_name(feature, workspace, entry), not entry.get('branch')


def _project_upstream(project: str, workspace: str | None) -> str | None:
    from ..dispatch import folders, git, guards
    from .work import project_source

    with git.local_reads(3):
        folder = folders.resolve(project, workspace)
        if not folder['ok']:
            return (project_source(project, workspace) or {}).get('base')
        listing = git.branches(folder['path'])
        local = guards.project_base(folder, workspace, network=False, listing=listing)
        ref = git.upstream_ref(listing, local)
        remote = git.listed_remote(listing, local)
        return ref.removeprefix(f'refs/remotes/{remote}/') if ref and remote else local


def instructions(state: dict, workspace: str | None) -> list[str]:
    """Local reads only. A recorded base travels with a Task across checkouts."""
    from ..dispatch import git, guards
    from .work import clean_branch

    if state.get('kind') == 'feature':
        return []
    if (state.get('feature_branch') or {}).get('cancelled'):
        return ['The Feature was cancelled. Leave its branch in place.']
    try:
        recorded = guards.recorded_base(state['id'], workspace)
        if guards.is_task_branch(recorded):
            return [f'The recorded base {one_line(recorded)} belongs to another Task. Resolve it before landing.']
        shared = None if recorded else _shared(state, workspace)
        base = recorded or (shared[0] if shared else _project_upstream(state['project'], workspace))
        if not clean_branch(base) or guards.is_oid(base):
            return ['Base branch unknown. Check the project mapping and upstream before starting Git work.']
        guide = [f'Start from and land on {base}.']
        if shared and shared[1]:
            source = _project_upstream(state['project'], workspace)
            if clean_branch(source) and not guards.is_oid(source):
                guide.append(f'Create it from {source} on the project remote only if it does not exist yet.')
            else:
                guide.append('Resolve the project base before creating the shared branch.')
        return guide
    except (LookupError, ValueError, OSError, git.GitError):
        return ['Could not verify the Task base. Check the project mapping and Feature before starting Git work.']


def manual_start(state: dict, branch: str, commit: str, listing: dict, folder: dict,
                 workspace: str | None) -> tuple[str, str, str] | None:
    """Prove the published Task includes the fetched shared tip before recording its base."""
    from ..dispatch import git, guards, worktrees

    shared = _shared(state, workspace)
    if not shared or not branch.startswith(worktrees.branch_prefix(state['id'])):
        return None
    name, first = shared
    base = (state.get('feature_branch') or {}).get('base') or guards.project_base(
        folder, workspace, network=False, listing=listing)
    remote = git.listed_remote(listing, base)
    if not remote:
        return None
    refs = listing['remotes']
    start = refs.get(f'refs/remotes/{remote}/{name}')
    if not start or refs.get(f'refs/remotes/{remote}/{branch}') != commit:
        return None
    if first and start != git.listed_tip(listing, base):
        return None
    if not git.is_ancestor(folder['path'], start, commit):
        return None
    return name, base, start
