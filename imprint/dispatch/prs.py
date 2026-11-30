"""GitHub pull requests of Task branches, for the Shepherd (ADR 0270).

The device's own ``gh``, signed in by the person, finds the pull request of
a Task's branch by the repository its remote names. Nothing else reads
GitHub: without ``gh``, or for another host, there is no pull request and
only Dispatched reviews count.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time

from . import git

# How long one open branch's answer is kept. Merged, closed or missing PRs are
# remembered on the Task until it changes (deploy._settled_prs, ADR 0280).
TTL = 300.0
_FAILING = {'FAILURE', 'ERROR', 'CANCELLED', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE'}
_cache: dict[tuple[str, str], tuple[float, dict | None]] = {}


def github_repo(remote_url: str) -> str | None:
    """``owner/name`` of a GitHub remote, or None for any other host."""
    from .setup import repository
    found = repository(remote_url or '')
    host, _, path = found.partition('/')
    return path if host == 'github.com' and path.count('/') == 1 else None


def available() -> bool:
    return shutil.which('gh') is not None


def pull_request(remote_url: str, branch: str | None) -> dict | None:
    """The pull request of ``branch`` on its GitHub repository: the open one,
    else the last merged one, as ``{number, url, state, isDraft,
    reviewDecision, baseRefName, statusCheckRollup}``; None when there is
    none or it cannot be asked."""
    repo = github_repo(remote_url)
    if not repo or not branch or not available():
        return None
    key = (repo, branch)
    held = _cache.get(key)
    if held and time.monotonic() - held[0] < TTL:
        return held[1]
    found = None
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run(['gh', 'pr', 'list', '--repo', repo, '--head', branch, '--state', 'all', '--limit', '5',
                               '--json', 'number,url,state,isDraft,reviewDecision,baseRefName,statusCheckRollup,mergeCommit'],
                              capture_output=True, text=True, timeout=git.NETWORK_TIMEOUT, check=False,
                              stdin=subprocess.DEVNULL, **options)
        if done.returncode == 0:
            listed = json.loads(done.stdout or '[]')
            found = next((pr for pr in listed if pr.get('state') == 'OPEN'), None) or \
                next((pr for pr in listed if pr.get('state') == 'MERGED'), None)
    except (OSError, subprocess.SubprocessError, ValueError):
        found = None
    _cache[key] = (time.monotonic(), found)
    return found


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
