"""A linked checkout owned by one confined hosted Task session."""

from __future__ import annotations

import os
import posixpath
import sys

from .. import tasks
from ..dispatch import folders, git, guards, worktrees


def _entry(folder, path):
    return next((row for name, row in worktrees.listing(folder).items()
                 if worktrees._same(folder, name, path)), None)


def open_tree(place: dict, task: dict, workspace: str, session: str, previous: dict | None) -> tuple[dict, dict]:
    """Reuse only this session's own tree. Never use a Dispatcher checkout."""
    folder = folders.resolve(place['project'], workspace)
    if not folder['ok']:
        raise LookupError(folder['reason'])
    ref = task['id']
    path = worktrees.location(folder, f'{ref}.hosted-{session}')
    prefix = worktrees.branch_prefix(ref)
    source = folder['path']
    if place['distro'] != folder['distro'] or (previous and (
            previous.get('path') != path or previous.get('source') != source
            or previous.get('distro') != folder['distro'])):
        raise LookupError(f'The project folder of {ref} changed. Check its mapping before starting.')
    join = posixpath.join if folder['distro'] else os.path.join
    cwd = join(path, folder['subfolder']) if folder['subfolder'] else path
    here = {**place, 'cwd': cwd, 'path': worktrees.wsl_native(folder, cwd)}
    try:
        existing = _entry(folder, path)
        if existing:
            if (not previous or 'locked' in existing
                    or existing.get('branch') != 'refs/heads/' + previous['branch']
                    or not previous['branch'].startswith(prefix)):
                raise LookupError(f'The checkout at {path} is occupied or locked')
            return here, previous
        handoff = tasks.handoff(ref, workspace=workspace)
        prior = tasks.clean_branch(handoff.get('branch')) or ''
        branch = ((previous or {}).get('branch') or (prior if prior.startswith(prefix) else None)
                  or worktrees._task_branch(folder, ref) or worktrees.branch_name(ref, task['title']))
        if not branch.startswith(prefix) or not tasks.clean_branch(branch):
            raise LookupError(f'Cannot verify the branch of {ref}')
        base = guards.recorded_base(ref, workspace) or guards.project_base(folder, workspace)
        remote = guards.remote_of(folder, base)
        local = git.tip_of(source, f'refs/heads/{branch}')
        start = handoff.get('commit') if prior == branch else None
        if start and not git.has_commit(source, start):
            guards.fetch_work(ref, folder, workspace, handoff)
        if start and (not git.has_commit(source, start) or (local and not git.is_ancestor(source, start, local))):
            raise LookupError(f'Check the handoff of {ref} before starting. {branch} needs {start}.')
        if local:
            initial = branch
        elif start:
            initial = start
        elif guards.is_feature_branch(base):
            from ..dispatch import feature_work
            initial, _ = feature_work.fetch_pair(folder, base, handoff, workspace)
        else:
            initial = worktrees._fresh_base(folder, base)[0]
        # A session reopened on its untouched branch still has no work to publish.
        untouched = (previous or {}).get('base') if local else (None if start else initial)
        worktrees._make_parent(folder, path)
        worktrees.add(folder, path, initial, *(() if local else ('-b', branch)))
        tree = {'path': path, 'branch': branch, 'source': source, 'remote': remote,
                'distro': folder['distro'], 'base': untouched}
        return here, tree
    except git.GitError as error:
        raise LookupError(f'Cannot prepare the worktree of {ref}: {error}') from error


def close(tree: dict | None) -> str | None:
    """Keep ambiguous, changed or unpublished work. Never force or delete a branch."""
    if not tree:
        return None
    path, branch = tree['path'], tree['branch']
    folder = {'path': tree['source'], 'distro': tree['distro']}
    here = worktrees.wsl_native(folder, path)
    kept = f'Kept {branch} at {path}'
    try:
        entry = _entry(folder, path)
        if not entry or 'locked' in entry or entry.get('branch') != 'refs/heads/' + branch:
            return kept + ' because its checkout changed or is locked.'
        if git.run(here, 'status', '--porcelain', '--untracked-files=all', '--ignored'):
            return kept + ' with local changes.'
        head = git.run(here, 'rev-parse', 'HEAD')
        if head != tree['base']:
            remote = git.upstream_remote(tree['source'], branch) or tree['remote']
            published = git.remote_tip(tree['source'], remote, branch) if remote else None
            if not published or not git.is_ancestor(here, head, published):
                return kept + ' because publishing its commits could not be verified.'
        if _entry(folder, path) != entry:
            return kept + ' because it changed during the check.'
        git.run(tree['source'], 'worktree', 'remove', path)
    except (OSError, git.GitError) as error:
        print(f'[imprint] {kept}: {error}', file=sys.stderr, flush=True)
        return kept + ' because Git could not safely remove it.'
    return None
