"""GitHub pull requests of Task branches for Land (ADRs 0270, 0290, 0291).

The device's own ``gh``, signed in by the person, finds the pull request of
a Task's branch by the repository its remote names, and opens or edits the
one Land keeps when it cannot push directly. Without ``gh``, or for another
host, there is no pull request and only Dispatched reviews count.

Every call goes through the GitHub gate (``github.gh``, ADR 0326). One list
of a repository's open pull requests, asked at most once per ``TTL``,
answers every open Task branch there; a branch with no open pull request is
asked about alone, for its merged or closed one.
"""

from __future__ import annotations

import json
import shutil
import time

from . import git, github

# How long one open branch's answer is kept. Merged, closed or missing PRs are
# remembered on the Task until it changes (deploy._settled_prs, ADR 0280).
TTL = 300.0
_FAILING = {'FAILURE', 'ERROR', 'CANCELLED', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE'}
_FIELDS = 'number,url,state,isDraft,isCrossRepository,reviewDecision,baseRefName,headRefName,headRefOid,statusCheckRollup,mergeCommit,body'
OPEN_LIMIT = 200  # open pull requests one list asks for; a branch beyond them is asked about alone
_cache: dict[tuple[str, str], tuple[float, dict | None]] = {}
# repository -> (when, its open pull requests by head), or None when the list failed: branches alone then
_open: dict[str, tuple[float, dict[str, dict] | None]] = {}
_unanswered: dict[tuple[str, str], float] = {}  # lookups gh could not answer, for pull_request alone

GitHubError = github.GitHubError


def github_repo(remote_url: str) -> str | None:
    """``owner/name`` of a GitHub remote, or None for any other host."""
    from .setup import repository
    found = repository(remote_url or '')
    host, _, path = found.partition('/')
    return path if host == 'github.com' and path.count('/') == 1 else None


def available() -> bool:
    return shutil.which('gh') is not None


def _gh(*args: str, body: str | None = None, timeout: float = git.NETWORK_TIMEOUT, optional: bool) -> str:
    """``gh``'s standard output through the GitHub gate; GitHubError with its
    reason when it cannot run, fails or is held. ``body`` goes to its standard
    input (``--body-file -``). ``optional``: background polling, which the
    gate holds below the budget's floor (ADR 0326)."""
    return github.gh(*args, body=body, timeout=timeout, optional=optional)


def _chosen(listed: list[dict]) -> dict | None:
    """The open pull request, else the last merged one, else the last closed one (gh lists newest first)."""
    for state in ('OPEN', 'MERGED', 'CLOSED'):
        found = next((pr for pr in listed if pr.get('state') == state), None)
        if found:
            return found
    return None


def open_pulls(repo: str, *, optional: bool = True) -> dict[str, dict]:
    """``repo``'s open pull requests by head branch, newest first for a head
    that has several: one ``gh`` call per ``TTL`` for every open Task branch of
    the repository (ADR 0326). GitHubError when it cannot be asked; a list
    that failed for another reason than the gate fails again until ``TTL``
    has passed, without asking."""
    held = _open.get(repo)
    if held and time.monotonic() - held[0] < TTL:
        if held[1] is None:
            raise GitHubError('gh: the list of open pull requests failed a moment ago')
        return held[1]
    try:
        listed = json.loads(_gh('pr', 'list', '--repo', repo, '--state', 'open', '--limit', str(OPEN_LIMIT),
                                '--json', _FIELDS, optional=optional) or '[]')
    except github.Deferred:
        raise
    except (GitHubError, ValueError) as error:
        _open[repo] = (time.monotonic(), None)
        raise GitHubError(f'gh: {error}' if isinstance(error, ValueError) else str(error)) from None
    by_head: dict[str, dict] = {}
    for pr in listed if isinstance(listed, list) else []:
        if isinstance(pr, dict) and pr.get('headRefName') and pr.get('state', 'OPEN') == 'OPEN':
            by_head.setdefault(pr['headRefName'], pr)
    _open[repo] = (time.monotonic(), by_head)
    return by_head


def find(remote_url: str, branch: str | None, *, refresh: bool = False, optional: bool = True) -> dict | None:
    """``pull_request``, but a lookup ``gh`` could not answer raises
    GitHubError instead of reading as no pull request, and is not kept.
    An open pull request comes from the repository's list (``open_pulls``);
    ``refresh``, or a branch with none open, asks about the branch alone."""
    repo = github_repo(remote_url)
    if not repo or not branch or not available():
        return None
    key = (repo, branch)
    held = _cache.get(key)
    if not refresh and held and time.monotonic() - held[0] < TTL:
        return held[1]
    if not refresh:
        try:
            opened = open_pulls(repo, optional=optional).get(branch)
        except github.Deferred:
            raise
        except GitHubError:
            opened = None  # the list failed: ask about this branch alone, as before ADR 0326
        if opened is not None:
            return opened
    try:
        listed = json.loads(_gh('pr', 'list', '--repo', repo, '--head', branch, '--state', 'all', '--limit', '5',
                                '--json', _FIELDS, optional=optional) or '[]')
    except ValueError:
        raise GitHubError('gh: its answer was not JSON') from None
    found = _chosen(listed if isinstance(listed, list) else [])
    _cache[key] = (time.monotonic(), found)
    return found


def pull_request(remote_url: str, branch: str | None, *, refresh: bool = False,
                 optional: bool = True) -> dict | None:
    """The pull request of ``branch`` on its GitHub repository: the open one,
    else the last merged one, else the last closed one, as ``{number, url,
    state, isDraft, reviewDecision, baseRefName, headRefName,
    statusCheckRollup, mergeCommit, body}``; None when there is none or it
    cannot be asked (that answer is kept for ``TTL`` too). ``optional``
    (the default) is background polling, which the GitHub gate may hold;
    a merge in progress passes ``optional=False``."""
    repo = github_repo(remote_url)
    key = (repo or '', branch or '')
    if not refresh and time.monotonic() - _unanswered.get(key, float('-inf')) < TTL:
        return None
    try:
        return find(remote_url, branch, refresh=refresh, optional=optional)
    except GitHubError:
        _unanswered[key] = time.monotonic()
        return None


def unanswered(remote_url: str, branch: str | None) -> bool:
    """Whether ``pull_request`` last found that gh could not answer for ``branch`` (within ``TTL``)."""
    key = (github_repo(remote_url) or '', branch or '')
    return time.monotonic() - _unanswered.get(key, float('-inf')) < TTL


def create(remote_url: str, *, base: str, head: str, title: str, body: str, draft: bool = False) -> dict:
    """Open a pull request from ``head`` into ``base``: it, as ``find`` gives
    it; GitHubError when it cannot be opened."""
    repo = github_repo(remote_url)
    if not repo or not available():
        raise GitHubError('gh is not available for this remote')
    out = _gh('pr', 'create', '--repo', repo, '--base', base, '--head', head, '--title', title, '--body-file', '-',
              *(['--draft'] if draft else []), body=body, optional=False)
    forget(remote_url, head)
    url = next((line.strip() for line in reversed(out.splitlines()) if '/pull/' in line), '')
    try:
        found = find(remote_url, head, optional=False)
    except GitHubError:  # it is open: what gh create printed is enough
        found = None
    if found and found.get('state') == 'OPEN':
        return found
    number = url.rstrip('/').rsplit('/', 1)[-1]
    return {'number': int(number) if number.isdigit() else None, 'url': url, 'state': 'OPEN', 'headRefName': head,
            'baseRefName': base, 'body': body}


def edit(remote_url: str, number: int, *, head: str, body: str) -> None:
    """Replace the body of pull request ``number``; GitHubError when it cannot."""
    repo = github_repo(remote_url)
    if not repo or not available():
        raise GitHubError('gh is not available for this remote')
    _gh('pr', 'edit', str(number), '--repo', repo, '--body-file', '-', body=body, optional=False)
    forget(remote_url, head)


def forget(remote_url: str, branch: str) -> None:
    """Ask GitHub afresh next time about ``branch``'s pull request."""
    repo = github_repo(remote_url)
    if repo:
        _cache.pop((repo, branch), None)
        _unanswered.pop((repo, branch), None)
        held = _open.get(repo)
        if held and held[1] is not None:
            held[1].pop(branch, None)


def approved(pr: dict | None) -> bool:
    """An open, non-draft pull request whose reviews approve it and none of whose checks failed."""
    if not pr or pr.get('state') != 'OPEN' or pr.get('isDraft') or pr.get('reviewDecision') != 'APPROVED':
        return False
    for check in pr.get('statusCheckRollup') or []:
        if str(check.get('conclusion') or '').upper() in _FAILING or str(check.get('state') or '').upper() in _FAILING:
            return False
    return True


def compare_url(remote_url: str, base: str, branch: str | None) -> str | None:
    """A GitHub page comparing ``branch`` with ``base``, where the person can open a pull request."""
    repo = github_repo(remote_url)
    return f'https://github.com/{repo}/compare/{base}...{branch}' if repo and branch and base else None


def reset() -> None:
    """Forget the answers (tests)."""
    _cache.clear()
    _open.clear()
    _unanswered.clear()
