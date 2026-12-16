"""One GitHub pull request per publication, shared by CI and the person doing the merge."""
from __future__ import annotations

from html import escape

from . import git, guards, prs


def _body(feature: dict, group: list, existing: str) -> str:
    """Replace only the managed Task list, preserving any notes from the person."""
    start = f"<!-- istaryo {feature['id']} -->"
    end = f"<!-- /istaryo {feature['id']} -->"
    tasks = [f"- {t['id']} · {escape(' '.join(t['title'].split()), quote=False)}" for t in group]
    block = '\n'.join([start, f"Tasks in {feature['id']}", '', *tasks, end])
    prefix, found, rest = existing.partition(start)
    if found and end in rest:
        return prefix + block + rest.partition(end)[2]
    return (existing.rstrip() + '\n\n' if existing else '') + block


def _matches(pr: dict, branch: str, base: str, head: str) -> bool:
    return (not pr.get('isCrossRepository') and pr.get('baseRefName') == base
            and pr.get('headRefName') == branch and pr.get('headRefOid') == head)


def ensure(url: str, repo: str, branch: str, base: str, head: str, feature: dict, group: list,
           *, ready: bool, known: str | None = None) -> dict:
    pr = prs.find(url, branch, refresh=True, optional=False)
    if known and (pr or {}).get('url') != known:
        raise ValueError('Cannot confirm the original Feature pull request')
    existing = (pr or {}).get('body') or ''
    body = _body(feature, group, existing)
    if not pr:
        pr = prs.create(url, base=base, head=branch, title=f"{feature['title']} ({feature['id']})",
                        body=body, draft=not ready)
        existing = body
    if pr.get('state') != 'OPEN' or not _matches(pr, branch, base, head):
        raise ValueError('Waiting for an open pull request from this Feature commit into its project base')
    if group and existing != body:
        prs.edit(url, int(pr['number']), head=branch, body=body)
    if ready and pr.get('isDraft'):
        prs._gh('pr', 'ready', str(int(pr['number'])), '--repo', repo, optional=False)
        prs.forget(url, branch)
    return {'pull': pr.get('url') or '', 'draft': bool(pr.get('isDraft') and not ready)}


def merged(path: str, remote: str, entry: dict, base: str, tip: str) -> str | None:
    """A squash or rebase may leave no Feature parent and no remote head."""
    proof = entry['verification']
    url = git.run(path, 'remote', 'get-url', remote)
    pr = prs.find(url, entry['branch'], refresh=True, optional=False)
    if not pr or pr.get('state') != 'MERGED':
        return None
    commit = (pr.get('mergeCommit') or {}).get('oid')
    if (pr.get('url') != proof['pull'] or not _matches(pr, entry['branch'], base, proof['head'])
            or not guards.is_oid(commit) or commit == proof['base'] or not git.has_commit(path, commit)
            or not git.is_ancestor(path, commit, tip) or not git.is_ancestor(path, proof['base'], commit)):
        raise git.GitError('Cannot verify the merged Feature pull request on the current upstream base')
    return commit
