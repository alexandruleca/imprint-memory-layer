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
    if not feature_branches.lands_as_branch(feature, state['project'], workspace):
        return None
    if state.get('feature_branch'):
        raise ValueError('The Feature branch is unavailable')
    return feature_work.branch_name(feature, workspace), True


def instructions(state: dict, workspace: str | None) -> list[str]:
    """Local reads only. A recorded base travels with a Task across checkouts."""
    from ..dispatch import folders, git, guards
    from .work import project_source

    if state.get('kind') == 'feature':
        return []
    try:
        recorded = guards.recorded_base(state['id'], workspace)
        shared = _shared(state, workspace) if not recorded else None
        if recorded or (shared and not shared[1]):
            return [f'Start from and land on {one_line(recorded or shared[0])}.']
        with git.local_reads(3):
            folder = folders.resolve(state['project'], workspace)
            if folder['ok']:
                listing = git.branches(folder['path'])
                local = guards.project_base(folder, workspace, network=False, listing=listing)
                ref = git.upstream_ref(listing, local)
                base = (ref.split('/', 3)[-1] if ref and ref.startswith('refs/remotes/') else local)
            else:
                base = (project_source(state['project'], workspace) or {}).get('base')
        if shared:
            guide = [f'Start from and land on {shared[0]}.']
            if base and not guards.is_oid(base):
                guide.append(f'Create it from {one_line(base)} on the project remote only if it does not exist yet.')
            else:
                guide.append('Resolve the project base before creating the shared branch.')
            return guide
        if base and not guards.is_oid(base):
            return [f'Start from and land on {one_line(base)}.']
    except (LookupError, ValueError, OSError, git.GitError):
        pass
    return ['Base branch unknown. Check the project mapping and upstream before starting Git work.']


def manual_start(state, branch, commit, listing, folder, workspace):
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
