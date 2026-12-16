"""The full CI workflow of a Feature, never the Task's quick branch tests."""

from __future__ import annotations

import re

from . import base_ci, git, prs


def _matches(patterns: list, branch: str) -> bool:
    """Ordered GitHub branch patterns. Do not guess at unsupported filters."""
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ValueError('Expected a list of branches in the CI workflow')
    included = False
    for pattern in patterns:
        glob = pattern.removeprefix('!')
        if any(c in glob for c in '[]+?\\'):
            raise ValueError('Unsupported branch pattern in the CI workflow')
        regex = '.*'.join(re.escape(part).replace(r'\*', '[^/]*') for part in glob.split('**'))
        if re.fullmatch(regex, branch):
            included = not pattern.startswith('!')
    return included


def event_for(workflow: str, branch: str, base: str) -> str:
    """A pull request filters its target, a push filters its source."""
    import yaml
    try:
        triggers = yaml.load(workflow, Loader=yaml.BaseLoader)['on']
    except (yaml.YAMLError, KeyError, TypeError) as error:
        raise ValueError('Could not read the triggers of the full CI workflow') from error
    if isinstance(triggers, str):
        triggers = [triggers]
    if isinstance(triggers, list):
        triggers = dict.fromkeys(triggers)
    if not isinstance(triggers, dict):
        raise ValueError('Expected CI workflow events')
    for event, ref in [('push', branch), ('pull_request', base)]:
        if event not in triggers:
            continue
        filters = triggers[event] or {}
        if not isinstance(filters, dict):
            raise ValueError('Could not read the branch filters of the full CI workflow')
        if 'branches' in filters and not _matches(filters['branches'], ref):
            continue
        if 'branches-ignore' in filters and _matches(filters['branches-ignore'], ref):
            continue
        if ('tags' in filters or 'tags-ignore' in filters) and not any(k.startswith('branches') for k in filters):
            continue
        return event
    raise ValueError('The full CI workflow runs on neither this branch nor a pull request into its base')


def _pull(url: str, repo: str, branch: str, base: str, head: str, feature: dict, passed: bool) -> dict:
    pr = prs.find(url, branch, refresh=True, optional=False)
    if not pr:
        pr = prs.create(url, base=base, head=branch, title=f"{feature['title']} ({feature['id']})",
                        body=f"Combined work for {feature['id']}. Full CI and Feature review run on {branch}.",
                        draft=True)
    if (pr.get('state') != 'OPEN' or pr.get('isCrossRepository') or
            (pr.get('baseRefName'), pr.get('headRefName')) != (base, branch)):
        raise ValueError('The Feature needs an open pull request from its branch into its project base')
    if pr.get('headRefOid') != head:
        raise ValueError('Waiting for the pull request to show the current Feature commit')
    if passed and pr.get('isDraft'):
        prs._gh('pr', 'ready', str(int(pr['number'])), '--repo', repo, optional=False)
        prs.forget(url, branch)
    return {'pull': pr.get('url') or '', 'draft': bool(pr.get('isDraft') and not passed)}


def check(path: str, remote: str, branch: str, base: str, head: str, feature: dict, *, passed: bool) -> dict:
    """A missing workflow differs from a configured workflow we cannot read."""
    result = {}
    try:
        names = git.run(path, 'ls-tree', '-r', '--name-only', head, '--', '.github/workflows').splitlines()
        workflows = [name for name in names if name in (base_ci.WORKFLOW, '.github/workflows/ci.yaml')]
        if not workflows:
            if any(name.endswith(('.yml', '.yaml')) for name in names):
                raise ValueError('No full ci.yml or ci.yaml identified among the repository workflows')
            return {'ci': 'none', 'detail': 'No CI configured. No CI ran.'}
        if len(workflows) != 1:
            raise ValueError('More than one full CI workflow is configured')
        workflow = workflows[0]
        event = event_for(git.run(path, 'show', f'{head}:{workflow}'), branch, base)
        url = git.run(path, 'remote', 'get-url', remote)
        repo = prs.github_repo(url)
        if not repo or not prs.available():
            raise ValueError('Reading full CI requires a GitHub remote and the GitHub CLI (gh)')
        if event == 'pull_request':
            result.update(_pull(url, repo, branch, base, head, feature, passed))
        ci, detail = base_ci._verdict(repo, branch, head, event=event, workflow=workflow.split('/')[-1])
        return dict(result, ci=ci, detail=detail or f'Full CI on {head[:12]} is {ci}.')
    except (ImportError, ValueError, git.GitError, prs.GitHubError) as error:
        return dict(result, ci='unavailable', detail=f'Could not verify full CI. {error}'[:500])
