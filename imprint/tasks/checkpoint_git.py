"""Best-effort local Git observations for an agent's checkpoint."""

from __future__ import annotations

import os
import re

from .store import ID_ALPHABET, ID_LENGTH

_GIT_BUDGET = 3.0
_MAX_STACK_COMMITS = 64
_OBJECT_NAME = re.compile(r'[0-9a-fA-F]{4,64}')
_TASK_ID = re.compile(rf'task/([{ID_ALPHABET}]{{{ID_LENGTH}}})(?:-|$)')


def observe(state: dict, branch: str, commit: str, actor: dict, workspace: str | None) -> dict:
    from .. import tasks
    from ..dispatch import git

    if not tasks.clean_branch(branch) or not _OBJECT_NAME.fullmatch(commit):
        return {}

    outcome: dict = {}
    try:
        with git.local_reads(_GIT_BUDGET):
            _observe(state, branch, commit, actor, workspace, outcome)
    except (git.GitError, OSError, ValueError):
        pass
    return outcome


def _observe(
    state: dict, branch: str, commit: str, actor: dict, workspace: str | None, outcome: dict,
) -> None:
    from .. import tasks
    from ..dispatch import folders, git, guards

    folder = folders.resolve(state['project'], workspace)
    if not folder['ok']:
        return
    path = folder['path']
    revision = f'{commit}^{{commit}}'
    code, out, err = git.result(path, 'cat-file', '--batch-check=%(objectname) %(objecttype)',
                                stdin=f'{revision}\n')
    if code or err:
        return
    if out == f'{revision} missing':
        outcome['commit_missing'] = True
        return
    commit, _, kind = out.partition(' ')
    if kind != 'commit' or not guards.is_oid(commit):
        return
    outcome['commit'] = commit

    def comparison(*args: str) -> tuple[int, str]:
        code, out, err = git.result(path, 'merge-base', *args)
        if code not in (0, 1):
            raise git.GitError(git.diagnostic(out, err, f'git exited with {code}'))
        return code, out

    listing = git.branches(path)
    heads = listing['heads']
    remote_names = sorted(git.run(path, 'remote').splitlines(), key=len, reverse=True)
    tracking = []
    for ref, tip in listing['remotes'].items():
        if ref in listing['symrefs']:
            continue
        name = ref.removeprefix('refs/remotes/')
        remote = next((remote for remote in remote_names if name.startswith(f'{remote}/')), None)
        tracking.append((name[len(remote) + 1:] if remote else name.partition('/')[2], tip))

    if not (os.environ.get('IMPRINT_DISPATCH_RUN') or actor['session'] in tasks.dispatched_sessions(workspace)):
        # Nowhere to publish: leave pushed unknown instead of warning every time.
        if remote_names:
            outcome['pushed'] = any(
                comparison('--is-ancestor', commit, tip)[0] == 0
                for name, tip in tracking if name == branch
            )

    tip = heads.get(branch, (None,))[0]
    if tip is None:
        # There is no local branch to inspect. Use the checkpoint's history
        # when the named branch is present as a remote-tracking ref.
        if not any(name == branch for name, _ in tracking):
            return
        tip = commit

    base = guards.recorded_base(state['id'], workspace)
    recorded = base
    start = None
    if not base and state.get('feature') and outcome.get('pushed') and tasks.feature_branches.enabled():
        from .branch_guide import manual_start
        current = tasks.get(state['id'], workspace=workspace)
        start = manual_start(current, branch, commit, listing, folder, workspace)
    if start:
        outcome['manual_start'] = start
        base_tip = start[2]
    elif guards.is_feature_branch(base):
        from ..dispatch import feature_work
        remote = feature_work.upstream(folder, base, workspace)
        base_tip = listing['remotes'].get(f'refs/remotes/{remote}/{base}') if remote else None
    else:
        base = base or guards.project_base(folder, workspace, network=False, listing=listing)
        base_tip = git.listed_tip(listing, base)
    if base_tip is None:
        if not _OBJECT_NAME.fullmatch(base):
            return
        base_tip = git.run(path, 'rev-parse', '--verify', '--end-of-options', f'{base}^{{commit}}')

    integrated = [f'^{base_tip}']
    if not recorded and not start:
        dev = guards.integration_tip(listing, base, git.listed_remote(listing, base), branch)
        if dev and dev != base_tip:
            integrated.append(f'^{dev}')
    exclusive = git.run(
        path, 'rev-list', '--reverse', f'--max-count={_MAX_STACK_COMMITS}', tip, *integrated,
    ).splitlines()
    if not exclusive:
        outcome['stacked_on'] = []
        return

    checkpoint_tasks = {
        item['last_checkpoint']['branch']: item['id']
        for item in tasks.listing(project=state['project'], workspace=workspace, archived=True)
        if (item.get('last_checkpoint') or {}).get('branch')
    }

    shared = _task_refs_containing(path, exclusive, remote_names)
    with_tip = {name for name, _ in _task_refs_containing(path, [tip], remote_names)}

    stacked_on = set()
    for name, other_tip in shared:
        if name == branch:
            continue
        # A branch that extends this tip is built on us, not the other way around.
        if name in with_tip and other_tip != tip:
            continue
        match = _TASK_ID.match(name)
        task = checkpoint_tasks.get(name) or (f'T-{match[1]}' if match else None)
        if task is None or task == state['id']:
            continue
        stacked_on.add(task)
    outcome['stacked_on'] = sorted(stacked_on)


def _branch_from_ref(ref: str, remote_names: list[str]) -> str | None:
    if ref.startswith('refs/heads/'):
        return ref[len('refs/heads/'):]
    if ref.startswith('refs/remotes/'):
        name = ref[len('refs/remotes/'):]
        remote = next((remote for remote in remote_names if name.startswith(f'{remote}/')), None)
        return name[len(remote) + 1:] if remote else name.partition('/')[2]
    return None


def _task_refs_containing(path: str, commits: list[str], remote_names: list[str]) -> list[tuple[str, str]]:
    from ..dispatch import git, guards

    args = ['for-each-ref', '--format=%(refname)\t%(objectname)']
    args.extend(f'--contains={commit}' for commit in commits)
    # Heads under task/; every remote-tracking ref, filtered to task branches below
    # (remote names may contain slashes, so a single glob is not enough).
    args.extend(['refs/heads/task/', 'refs/remotes/'])
    found: list[tuple[str, str]] = []
    for line in git.run(path, *args).splitlines():
        ref, tip = line.split('\t', 1)
        name = _branch_from_ref(ref, remote_names)
        if name and guards.is_task_branch(name):
            found.append((name, tip))
    return found
