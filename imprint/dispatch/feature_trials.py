"""Advisory merge trials after a Feature branch moves (ADRs 0453, 0464).

Only the published tips matter. The trial writes unreachable Git objects,
never a commit, index, working tree or ref. Land makes its own merge later.
"""
from __future__ import annotations

import re
import sys

from ..tasks import feature_branches, feature_trials
from . import git


def _tips(path: str, remote: str, names: list[str]) -> dict[str, str]:
    refs = [f'refs/heads/{name}' for name in names]
    heads = git.run(path, 'ls-remote', '--refs', '--', remote, *refs, network=True, timeout=git.NETWORK_TIMEOUT)
    tips = {}
    for line in heads.splitlines():
        oid, _, ref = line.partition('\t')
        if ref in refs and re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', oid):
            tips[ref.removeprefix('refs/heads/')] = oid
    return tips


def _merge(path: str, first: str, second: str) -> list[str]:
    code, out, err = git.result(path, 'merge-tree', '--write-tree', '--name-only', '--no-messages',
                                '-z', first, second)
    if code == 0:
        return []
    files = [name for name in out.split('\0')[1:] if name]
    if code != 1 or not files:
        raise git.GitError(git.diagnostic(out, err, f'git merge-tree exited with {code}'))
    return files


def _changed(path: str, branch: feature_trials.Branch, tip: str, other: str, files: set[str]) -> set[str]:
    """Attribute paths to the Task whose landing brought them onto this side.

    Walk back from each recorded landing to the preceding landing. A fast-forward
    may include several commits. A merge shows its changes from its first parent.
    Changes above the last landing (e.g. bringing in dev) have no Task to name.
    """
    if not branch.commits:
        return set()
    log = git.run(path, 'log', '--first-parent', '--diff-merges=first-parent', '--no-renames',
                  '--format=%x00%H %P', '--name-only', '-z', f'{other}..{tip}', '--')
    changed = set()
    task = None
    for entry in log.lstrip('\0').split('\0\0'):
        header, _, paths = entry.lstrip('\0').partition('\0')
        commit, _, parents = header.partition(' ')
        if commit in branch.commits:
            task = branch.commits[commit]
        elif ' ' in parents:
            task = None  # a merge of the project base belongs to no Task
        if task and not files.isdisjoint(paths.removeprefix('\n').split('\0')):
            changed.add(task)
    return changed


def _check(folder: dict, workspace: str, remote: str, branch: str) -> None:
    project, path = folder['project'], folder['path']
    candidates = feature_trials.branches(project, workspace)
    if len(candidates) < 2:
        return
    upstream = {base: git.upstream_remote(path, base) for base in {b.base for b in candidates}}
    branches = [b for b in candidates if upstream[b.base] == remote]
    current = next((b for b in branches if b.name == branch), None)
    if not current or len(branches) < 2:
        return
    tips = _tips(path, remote, [b.name for b in branches])
    if branch not in tips:
        return
    pairs = []
    for peer in branches:
        if peer is current or peer.name not in tips:
            continue
        a, b = sorted((current, peer), key=lambda side: side.uid)
        heads = [tips[a.name], tips[b.name]]
        previous = a.trials.get(b.uid)
        if previous and previous['tips'] == heads and previous['branches'] == [a.name, b.name]:
            continue
        pairs.append((a, b, heads))
    if not pairs:
        return
    # Ask for the exact advertised objects once. Do not update tracking refs or FETCH_HEAD.
    wanted = {oid for _, _, heads in pairs for oid in heads}
    missing = [oid for oid in wanted if not git.has_commit(path, oid)]
    if missing:
        git.run(path, 'fetch', '--no-tags', '--no-write-fetch-head', '--refmap=', '--', remote, *missing,
                network=True, timeout=git.NETWORK_TIMEOUT)
    results = []
    for a, b, heads in pairs:
        try:
            files = _merge(path, *heads)
            tasks = set()
            if files:
                tasks = (_changed(path, a, heads[0], heads[1], set(files))
                         | _changed(path, b, heads[1], heads[0], set(files)))
            results.append((a, {
                'project': project, 'peer': b.uid, 'branches': [a.name, b.name], 'tips': heads,
                'files': files, 'tasks': sorted(tasks),
            }))
        except git.GitError as error:
            print(f'[imprint] could not compare {a.name} and {b.name}: {error}', file=sys.stderr)
    feature_trials.record(workspace, results)


def check(folder: dict, workspace: str, remote: str, branch: str) -> None:
    """A failed observation never changes the outcome of an already published merge."""
    try:
        if feature_branches.enabled():
            _check(folder, workspace, remote, branch)
    except Exception as error:
        print(f'[imprint] could not check Feature conflicts for {branch}: {error}', file=sys.stderr)
