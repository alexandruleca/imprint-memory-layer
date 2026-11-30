"""Best-effort local Git observations for an agent's checkpoint."""

from __future__ import annotations

import os
import re
import time

from .store import ID_ALPHABET, ID_LENGTH

_GIT_BUDGET = 3.0
_OBJECT_NAME = re.compile(r'[0-9a-fA-F]{4,64}')
_TASK_ID = re.compile(rf'task/([{ID_ALPHABET}]{{{ID_LENGTH}}})(?:-|$)')


def observe(state: dict, branch: str, commit: str, actor: dict, workspace: str | None) -> dict:
    from .. import tasks
    from ..dispatch import folders, git, guards

    if not tasks.clean_branch(branch) or not _OBJECT_NAME.fullmatch(commit):
        return {}

    deadline = time.monotonic() + _GIT_BUDGET

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise git.GitError('Checkpoint Git budget expired')
        return seconds

    try:
        folder = folders.resolve(state['project'], workspace, timeout=remaining())
        if not folder['ok']:
            return {}
        path = folder['path']

        def run(*args: str) -> str:
            return git.run(path, *args, timeout=remaining(), local_only=True)

        def comparison(*args: str) -> tuple[int, str]:
            code, out, err = git.result(path, 'merge-base', *args, timeout=remaining(), local_only=True)
            if code not in (0, 1):
                raise git.GitError(git.diagnostic(out, err, f'git exited with {code}'))
            return code, out

        listing = git.branches(path, timeout=remaining())
        heads = listing['heads']
        remote_names = sorted(run('remote').splitlines(), key=len, reverse=True)
        tracking = []
        for ref, tip in listing['remotes'].items():
            if ref in listing['symrefs']:
                continue
            name = ref.removeprefix('refs/remotes/')
            remote = next((remote for remote in remote_names if name.startswith(f'{remote}/')), None)
            tracking.append((name[len(remote) + 1:] if remote else name.partition('/')[2], tip))

        outcome = {}
        commit = run('rev-parse', '--verify', '--end-of-options', f'{commit}^{{commit}}')
        if not (os.environ.get('IMPRINT_DISPATCH_RUN') or actor['session'] in tasks.dispatched_sessions(workspace)):
            outcome['pushed'] = any(
                comparison('--is-ancestor', commit, tip)[0] == 0
                for name, tip in tracking if name == branch
            )

        tip = heads.get(branch, (None,))[0]
        if tip is None:
            # There is no local branch to inspect. Use the checkpoint's history
            # when the named branch is present as a remote-tracking ref.
            if not any(name == branch for name, _ in tracking):
                return outcome
            tip = commit
        branch_tips = [(name, info[0]) for name, info in heads.items()] + tracking
        candidates = {(name, head) for name, head in branch_tips
                      if guards.is_task_branch(name) and name != branch}
        if not candidates:
            return {**outcome, 'stacked_on': []}

        base = (guards.recorded_base(state['id'], workspace)
                or guards.project_base(folder, workspace, network=False, listing=listing))
        base_tip = git.listed_tip(listing, base)
        if base_tip is None:
            if not _OBJECT_NAME.fullmatch(base):
                return outcome
            base_tip = run('rev-parse', '--verify', '--end-of-options', f'{base}^{{commit}}')

        checkpoint_tasks = {
            item['last_checkpoint']['branch']: item['id']
            for item in tasks.listing(project=state['project'], workspace=workspace, archived=True)
            if (item.get('last_checkpoint') or {}).get('branch')
        }

        stacked_on = set()
        for name, other_tip in sorted(candidates):
            match = _TASK_ID.match(name)
            task = checkpoint_tasks.get(name) or (f'T-{match[1]}' if match else None)
            if task is None or task == state['id'] or task in stacked_on:
                continue
            _, shared = comparison('--all', tip, other_tip)
            # If the other branch extends this tip, it is the one built on this branch.
            if shared == tip and other_tip != tip:
                continue
            if any(comparison('--is-ancestor', common, base_tip)[0] == 1 for common in shared.splitlines()):
                stacked_on.add(task)
        outcome['stacked_on'] = sorted(stacked_on)
        return outcome
    except (git.GitError, OSError, ValueError):
        return {}
