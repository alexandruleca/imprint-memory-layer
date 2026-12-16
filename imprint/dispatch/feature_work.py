"""Shared Feature branches for Work, Review and Land (ADR 0453).

Only the remote owns this branch. No local branch, checkout or tracking
configuration is needed. A Task's first checkpoint names the shared ref.
"""
from __future__ import annotations

from .. import adr_landing, tasks
from ..tasks.actors import SYSTEM
from . import git, guards, merge_repo, worktrees


def branch_name(feature: str, workspace: str | None, entry: dict) -> str:
    """The same repository and round must select the same name on every device."""
    if entry.get('branch'):
        return entry['branch']
    # A rename may have reached only one device. The creation event is common to both.
    title = next(e['data']['title'] for e in tasks.history(feature, workspace=workspace)
                 if e['kind'] == 'created')
    name = f'feature/{feature[2:].lower()}-{worktrees.slug(title)}'
    previous = entry.get('reopened_from')
    return f'{name}-{previous[:12]}' if previous else name


def destination(state: dict) -> dict | None:
    """Only the repository's own managed ref can receive this Feature's Tasks."""
    entry = state.get('feature_branch') or {}
    branch, feature = entry.get('branch'), state.get('feature')
    if (feature and entry.get('mode') == 'branch' and not entry.get('cancelled')
            and guards.is_feature_branch(branch) and branch.startswith(f'feature/{feature[2:]}-')
            and tasks.work._project_base(entry.get('base'))):
        return entry
    return None


def upstream(folder: dict, branch: str | None, workspace: str) -> str | None:
    """The Task travels through the Feature's project base, even after a checkout switch."""
    if not guards.is_feature_branch(branch):
        return git.upstream_remote(folder['path'], branch)
    feature = 'T-' + branch.split('/', 1)[1].split('-', 1)[0]
    try:
        entry = tasks.feature_branches.repo_entry(feature, folder['project'], workspace=workspace)
    except LookupError:
        return None
    base = tasks.work._project_base(entry.get('base'))
    if entry.get('branch') != branch or not base:
        return None
    return git.upstream_remote(folder['path'], base)


def retire(path: str, remote: str, name: str, tip: str) -> None:
    """Compare and delete one remote ref. A later push must survive."""
    ref = f'refs/heads/{name}'
    code, out, err = git.result(path, 'push', '--quiet', f'--force-with-lease={ref}:{tip}',
                                '--delete', '--', remote, ref, timeout=git.NETWORK_TIMEOUT, network=True)
    if code:
        raise git.GitError(git.diagnostic(out, err, f'Could not retire {name}'))


def _fetch(path: str, remote: str, branch: str) -> str:
    """Require a successful fetch. A stale local ref cannot seed a shared branch."""
    tip = git.fetch_branch(path, remote, branch)
    if not tip:  # Older git has no fetch --porcelain.
        tip = git.remote_tip(path, remote, branch)
        if not tip or not git.has_commit(path, tip):
            raise git.GitError(f'Could not verify the fetched tip of {remote}/{branch}')
    return tip


def fetch_pair(folder: dict, base: str, handoff: dict, workspace: str) -> tuple[str, str | None]:
    """Fetch both refs before a review or takeover, even when the checkpoint is here."""
    path = folder['path']
    remote = upstream(folder, base, workspace)
    if not remote:
        raise git.GitError(f'No project upstream for the recorded Feature branch {base}')
    target = _fetch(path, remote, base)
    branch = tasks.clean_branch(handoff.get('branch'))
    if not branch or not guards.is_task_branch(branch):
        return target, None
    # A session interrupted before its first commit has no branch to push.
    if (handoff.get('commit') and git.has_commit(path, handoff['commit'])
            and git.is_ancestor(path, handoff['commit'], target) and git.remote_tip(path, remote, branch) == ''):
        return target, None
    return target, _fetch(path, remote, branch)


def _merge(folder: dict, task: str, tip: str, base: str, latest: str) -> tuple[str | None, list[str]]:
    """Always keep both parents. Read the objects in the isolated merge repository (ADR 0395)."""
    vault = merge_repo.ensure(folder)
    try:
        merge_repo.take(folder, vault, task, {'target': tip, 'work': latest})
        if git.is_ancestor(vault, latest, tip):
            return tip, []
        sign = merge_repo.signing(folder, vault)
        message = f'Merge {base} into Feature branch'
        # Number the Feature's records after the latest base before Review or CI sees them.
        numbered = adr_landing.land(vault, latest, tip, message, sign=sign)
        if numbered:
            commit, conflicts = numbered.commit, numbered.conflicts
        else:
            commit, conflicts = merge_repo.merge(vault, tip, latest, message, sign)
        if commit:
            merge_repo.give(folder, vault, commit)
        return commit, conflicts
    finally:
        merge_repo.forget(vault, task)


def _conflict(feature: str, workspace: str, branch: str, tip: str, base: str, latest: str,
              files: list[str]) -> None:
    marker = f'Merge conflict bringing {base} at {latest[:12]} into {branch} at {tip[:12]}.'
    if any(e['kind'] == 'comment' and e['actor'] == 'system' and e['data']['text'].startswith(marker)
           for e in tasks.history(feature, workspace=workspace)):
        return
    names = ', '.join(files)[:1000]
    tasks.comment(feature, f'{marker} The run starts on the unchanged branch. Resolve before landing. '
                  f'Conflicting files: `{names}`.', actor=SYSTEM, workspace=workspace)


def project_upstream(path: str, base: str) -> str:
    """Resolve the actual project branch even when its local name differs."""
    upstream_ref = git.run(path, 'config', '--get', f'branch.{base}.merge')
    upstream_branch = upstream_ref.removeprefix('refs/heads/')
    if upstream_branch == upstream_ref or not tasks.work._project_base(upstream_branch):
        raise git.GitError(f'{base} must track a project branch')
    return upstream_branch


def missing(state: dict, commits: dict[str, str], workspace: str | None, *, memo: dict | None = None,
            refresh: bool = False, probe=None) -> list[str] | None:
    """Check siblings on the shared ref and all other prerequisites on its project upstream.

    None leaves the ordinary per-Task rule in charge. A new sibling has no
    checkpoint yet. The Feature tells us where to look even before its claim.
    Board reads use remote-tracking refs only. Work refreshes them at launch
    and Land can provide its rate-limited probe.
    """
    entry = destination(state)
    if not entry or not commits:
        return None
    from . import folders
    memo = {} if memo is None else memo
    project, base = state['project'], entry['base']
    try:
        folder = guards._once(memo, ('folder', project, workspace), lambda: folders.resolve(project, workspace))
        if not folder.get('ok'):
            return list(commits)
        path = folder['path']
        remote = guards._once(memo, ('upstream', path, base), lambda: git.upstream_remote(path, base))
        if not remote:
            return list(commits)
        groups: dict[str, dict[str, str]] = {}
        known = {}
        for task, commit in commits.items():
            known[task] = guards._once(memo, ('prerequisite', workspace, task),
                                       lambda: tasks.get(task, workspace=workspace))
            if known[task].get('feature') == state['feature']:
                branch = entry['branch']
            else:
                branch = guards._once(memo, ('upstream_branch', path, base), lambda: project_upstream(path, base))
            groups.setdefault(branch, {})[task] = commit
        def check(target, group):
            if not target:
                return list(group)
            return guards.missing_from_base(path, target, group, workspace=workspace, known=known, remote=remote,
                                            fetch=refresh or bool(probe))

        missing_ids = []
        for branch, group in groups.items():
            ref = f'refs/remotes/{remote}/{branch}'
            tip = (_fetch(path, remote, branch) if refresh else
                   guards._once(memo, ('ref', path, ref), lambda: git.tip_of(path, ref)))

            absent = check(tip, group)
            if absent and probe and probe(path, remote, branch):
                absent = check(git.tip_of(path, ref), group)
            missing_ids.extend(absent)
        return missing_ids
    except (git.GitError, LookupError):
        if refresh:
            raise
        return list(commits)


def review_resolution(state: dict, result: dict, workspace: str, session: str) -> None:
    """Publish the validated merge to the Task only. Never rewrite another reviewer's push."""
    from . import folders
    entry = destination(state)
    folder = folders.resolve(state['project'], workspace)
    last = state.get('last_checkpoint') or {}
    branch = tasks.clean_branch(last.get('branch'))
    if (not entry or entry['branch'] != result['base'] or not folder.get('ok')
            or not branch or not branch.startswith(worktrees.branch_prefix(state['id']))
            or not last.get('commit') or not result['work'].startswith(last['commit'])):
        raise ValueError('The Task or its Feature changed during conflict resolution')
    remote = upstream(folder, result['base'], workspace)
    path, tip = folder['path'], result['tip']
    if not remote or not git.is_ancestor(path, result['work'], tip):
        raise git.GitError('Cannot fast-forward the reviewed Task branch with the resolution')
    published = git.remote_tip(path, remote, branch)
    if published != tip:
        if published != result['work']:
            raise git.GitError('The remote Task branch changed during conflict resolution')
        code, out, err = git.push_ref(path, remote, tip, f'refs/heads/{branch}')
        if code:
            raise git.GitError(git.diagnostic(out, err, f'Could not publish the resolution on {branch}'))
    tasks.claims.review_resolution(state['id'], session, branch=branch, reviewed=result['work'],
                                   tip=tip, workspace=workspace)


def prepare(folder: dict, state: dict, workspace: str, recorded: str | None) -> tuple[str, str]:
    """After claim confirmation create or refresh the Feature and return its remote branch and tip."""
    project, feature, path = state['project'], state.get('feature'), folder['path']
    if not feature:
        raise git.GitError('The Task no longer belongs to its recorded Feature')
    entry = tasks.feature_branches.repo_entry(feature, project, workspace=workspace)
    branch = branch_name(feature, workspace, entry)
    if (not guards.is_feature_branch(branch) or not branch.startswith(f'feature/{feature[2:]}-')
            or (recorded and recorded != branch)):
        raise git.GitError(f'The recorded Task base does not match the branch of {feature}')
    base = entry.get('base') or guards.project_base(folder, workspace)
    if not tasks.work._project_base(base):
        raise git.GitError(f'{feature} needs a project base, not {base}')
    remote = git.upstream_remote(path, base)
    if not remote:
        raise git.GitError(f'{feature} needs a remote upstream for {base} to share its branch')
    upstream_branch = project_upstream(path, base)
    latest = _fetch(path, remote, upstream_branch)
    ref = f'refs/heads/{branch}'
    if not recorded and not entry.get('branch') and not git.run(
            path, 'ls-remote', remote, ref, network=True, timeout=git.NETWORK_TIMEOUT):
        code, out, err = git.push_ref(path, remote, latest, ref)
        # Another device may have published the same name between the check and the push.
        if code and not git.remote_tip(path, remote, branch):
            raise git.GitError(git.diagnostic(out, err, f'Could not create {branch}'))
    tip = _fetch(path, remote, branch)
    if not entry.get('branch') or not entry.get('base'):
        tasks.feature_branches.record(feature, project, branch=branch, base=base,
                                      landing=entry.get('landing') or 'open', workspace=workspace)
    for _ in range(3):
        if git.is_ancestor(path, latest, tip):
            return branch, tip
        merged, conflicts = _merge(folder, state['id'], tip, base, latest)
        if conflicts:
            _conflict(feature, workspace, branch, tip, base, latest, conflicts)
            return branch, tip
        code, out, err = git.push_ref(path, remote, merged, ref)
        newer = _fetch(path, remote, branch)
        if not code:
            if not git.is_ancestor(path, merged, newer):
                raise git.GitError(f'{remote}/{branch} does not contain the published merge')
            from . import feature_trials
            feature_trials.check(folder, workspace, remote, branch)
            return branch, newer
        if newer == tip:
            raise git.GitError(git.diagnostic(out, err, f'Could not update {branch}'))
        tip = newer  # a sibling advanced the branch, so merge again on its new tip
    raise git.GitError(f'{branch} kept moving while merging {base}. Try again.')


def delete_cancelled(task: str, project: str, confirm: str | None, workspace: str | None) -> dict:
    """The person has named the exact cancelled branch to retire on this project."""
    from . import folders

    state = tasks.get(task, workspace=workspace)
    entry = tasks.feature_branches.repo_entry(state, project)
    name = entry.get('branch')
    if state['kind'] != 'feature' or state['status'] != 'cancelled':
        raise ValueError('Only a cancelled Feature can have its branch deleted')
    if (not tasks.feature_branches.is_feature_branch(name) or not name.startswith(f"feature/{state['id'][2:]}-")
            or not tasks.work._project_base(entry.get('base')) or entry.get('landing') == 'landed'):
        raise ValueError('No unlanded managed Feature branch for this project')
    if confirm != name:
        raise ValueError(f'To delete this branch, pass --confirm {name}')
    folder = folders.resolve(project, workspace)
    if not folder['ok']:
        raise ValueError(folder['reason'])
    path = folder['path']
    try:
        remote = git.upstream_remote(path, entry['base'])
        default = git.default_branch(path, remote, refresh=True) if remote else None
        if not default or name == default or name == project_upstream(path, entry['base']):
            raise ValueError('Cannot safely delete this remote branch')
        tip = git.remote_tip(path, remote, name)
        if not tip:
            raise ValueError(f'Cannot verify the remote tip of {name}')
        current = tasks.get(task, workspace=workspace)
        if current['status'] != 'cancelled' or tasks.feature_branches.repo_entry(current, project) != entry:
            raise ValueError('The Feature changed before deletion')
        retire(path, remote, name, tip)
    except git.GitError as error:
        raise ValueError(str(error)) from error
    return current
