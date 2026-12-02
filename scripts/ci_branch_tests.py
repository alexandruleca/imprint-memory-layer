#!/usr/bin/env python3
"""Gate and cancel Branch tests so landed tips and CI on dev and main do not hold runners.

Branch tests share the trusted Linux runners with ci.yml. A Task branch often
lands in dev or main before its Branch tests start or finish, and while those runs
hold every runner a ci.yml push stays queued (T-z4zy5). This module:

- ``gate``: skip the suite when HEAD is already on origin/dev or origin/main,
  or when a CI run for those branches is queued waiting for a runner.
- ``cancel``: cancel Branch tests whose tip is already on the pushed dev or main
  commit, and while CI for dev or main needs a runner cancel every queued *and*
  in-progress Branch tests run so a trusted runner frees within minutes.

The canceler runs on a GitHub-hosted runner so it never waits on the trusted
pool it frees.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterable


BRANCH_TESTS_WORKFLOW = 'branch-tests.yml'
CI_WORKFLOW = 'ci.yml'


def tip_is_landed(is_ancestor: Callable[[str, str], bool], tip: str, base_tips: Iterable[str]) -> bool:
    """True when ``tip`` is an ancestor of (or equal to) any dev or main tip."""
    tip = tip.strip()
    if not tip:
        return False
    for base in base_tips:
        base = base.strip()
        if base and is_ancestor(tip, base):
            return True
    return False


def should_skip_suite(*, landed: bool, ci_queued: bool) -> tuple[bool, str]:
    """Whether Branch tests should exit before the suite, and why."""
    if landed:
        return True, 'tip already on origin/dev or origin/main'
    if ci_queued:
        return True, 'CI for dev or main is queued; yielding the runner'
    return False, 'run the suite'


def runs_to_cancel(
    runs: Iterable[dict[str, Any]],
    *,
    base_sha: str,
    is_ancestor: Callable[[str, str], bool],
    ci_queued: bool,
) -> list[dict[str, Any]]:
    """Branch-tests runs to cancel: landed tips, or every active run while CI waits.

    Leaving non-landed in-progress runs alone lets four of them occupy every
    trusted runner for up to the Branch tests timeout, so CI on dev and main can wait
    far longer than minutes (T-z4zy5 review). When CI needs a runner, cancel
    queued and in-progress Branch tests alike.
    """
    base_sha = base_sha.strip()
    chosen: list[dict[str, Any]] = []
    seen: set[int] = set()
    for run in runs:
        run_id = int(run['id'])
        if run_id in seen:
            continue
        status = run.get('status') or ''
        head = (run.get('head_sha') or '').strip()
        landed = bool(head and base_sha and is_ancestor(head, base_sha))
        if landed or (ci_queued and status in ('queued', 'in_progress')):
            chosen.append(run)
            seen.add(run_id)
    return chosen


def _git(*args: str, check: bool = True) -> str:
    result = subprocess.run(['git', *args], check=False, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f'git {" ".join(args)} failed')
    return result.stdout.strip()


def _api_is_ancestor(older: str, newer: str, *, repo: str, token: str) -> bool:
    """True when ``older`` is an ancestor of ``newer`` (or they are equal).

    Uses the compare API: ``behind_by == 0`` means ``older`` reaches ``newer``.
    """
    if older == newer:
        return True
    path = f'/repos/{repo}/compare/{urllib.parse.quote(older)}...{urllib.parse.quote(newer)}'
    payload = _gh_api(path, token=token)
    return int(payload.get('behind_by') or 0) == 0


class GitHubAPIError(RuntimeError):
    """GitHub refused a request; ``code`` is its HTTP status."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def cancel_runs(targets: list[dict[str, Any]], cancel: Callable[[int], Any]) -> int:
    """Cancel each target run with ``cancel(run_id)``; the number cancelled.

    A run that finished between listing and its cancel request answers 409:
    there is nothing left to cancel, so it is reported and the rest go on.
    Any other refusal still fails the command.
    """
    cancelled = 0
    for run in targets:
        run_id = int(run['id'])
        head = (run.get('head_sha') or '')[:8]
        branch = run.get('head_branch') or ''
        print(f'cancel: run {run_id} {branch}@{head} status={run.get("status")}', file=sys.stderr)
        try:
            cancel(run_id)
        except GitHubAPIError as error:
            if error.code != 409:
                raise
            print(f'cancel: run {run_id} had already finished', file=sys.stderr)
            continue
        cancelled += 1
    return cancelled


def _gh_api(path: str, *, token: str, method: str = 'GET', data: dict[str, Any] | None = None) -> Any:
    url = f'https://api.github.com{path}'
    body = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            'Accept': 'application/vnd.github+json',
            'Authorization': f'Bearer {token}',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'imprint-ci-branch-tests',
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode()
    except urllib.error.HTTPError as err:
        detail = err.read().decode() if err.fp else ''
        raise GitHubAPIError(err.code, f'GitHub API {method} {path} -> {err.code}: {detail}') from err
    return json.loads(raw) if raw else {}


def _list_runs(repo: str, token: str, workflow: str, *, status: str) -> list[dict[str, Any]]:
    path = (
        f'/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs'
        f'?{urllib.parse.urlencode({"status": status, "per_page": "100"})}'
    )
    payload = _gh_api(path, token=token)
    return list(payload.get('workflow_runs') or [])


def _ci_queued_for_base(repo: str, token: str) -> bool:
    for run in _list_runs(repo, token, CI_WORKFLOW, status='queued'):
        # Push runs set head_branch to the branch name (dev / main).
        if (run.get('head_branch') or '') in ('dev', 'main'):
            return True
    return False


def _resolve_repo() -> str:
    repo = os.environ.get('GITHUB_REPOSITORY', '').strip()
    if repo:
        return repo
    url = _git('config', '--get', 'remote.origin.url', check=False)
    if url.endswith('.git'):
        url = url[:-4]
    if 'github.com' in url:
        return url.rstrip('/').split('github.com')[-1].lstrip('/:').replace(':', '/')
    raise RuntimeError('GITHUB_REPOSITORY is unset and origin is not a GitHub URL')


def _base_tips_via_api(repo: str, token: str) -> list[str]:
    tips: list[str] = []
    for name in ('dev', 'main'):
        try:
            payload = _gh_api(f'/repos/{repo}/git/ref/heads/{name}', token=token)
        except RuntimeError as err:
            print(f'gate: could not read origin/{name}: {err}', file=sys.stderr)
            continue
        sha = ((payload.get('object') or {}).get('sha') or '').strip()
        if sha:
            tips.append(sha)
    return tips


def cmd_gate(args: argparse.Namespace) -> int:
    tip = args.sha or _git('rev-parse', 'HEAD')
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or ''
    repo = _resolve_repo() if token else ''
    landed = False
    ci_queued = False
    if token:
        # Compare API, not a shallow fetch: merge-base needs the dev and main history.
        bases = _base_tips_via_api(repo, token)

        def is_ancestor(older: str, newer: str) -> bool:
            return _api_is_ancestor(older, newer, repo=repo, token=token)

        landed = tip_is_landed(is_ancestor, tip, bases)
        ci_queued = _ci_queued_for_base(repo, token)
    else:
        print('gate: no GH_TOKEN/GITHUB_TOKEN; cannot detect landed tip or queued CI', file=sys.stderr)
    skip, reason = should_skip_suite(landed=landed, ci_queued=ci_queued)
    print(f'skip={"true" if skip else "false"}')
    print(f'reason={reason}')
    print(f'gate: {reason}', file=sys.stderr)
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or ''
    if not token:
        raise RuntimeError('GH_TOKEN or GITHUB_TOKEN is required to cancel runs')
    repo = _resolve_repo()
    base_sha = args.sha or os.environ.get('GITHUB_SHA', '').strip()
    if not base_sha:
        raise RuntimeError('dev or main SHA missing: pass --sha or set GITHUB_SHA')

    def is_ancestor(older: str, newer: str) -> bool:
        return _api_is_ancestor(older, newer, repo=repo, token=token)

    active: list[dict[str, Any]] = []
    for status in ('queued', 'in_progress'):
        active.extend(_list_runs(repo, token, BRANCH_TESTS_WORKFLOW, status=status))
    # A push to dev or main always starts ci.yml, so treat CI as needing the runners
    # even if its run row is not visible as queued yet (same-event race).
    ci_queued = True
    targets = runs_to_cancel(active, base_sha=base_sha, is_ancestor=is_ancestor, ci_queued=ci_queued)
    cancelled = cancel_runs(
        targets, lambda run_id: _gh_api(f'/repos/{repo}/actions/runs/{run_id}/cancel', token=token, method='POST'))
    print(f'cancelled={cancelled}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    gate = sub.add_parser('gate', help='Print skip= for Branch tests')
    gate.add_argument('--sha', default='', help='Tip to check (default: HEAD)')
    gate.set_defaults(func=cmd_gate)

    cancel = sub.add_parser('cancel', help='Cancel obsolete or yielding Branch tests')
    cancel.add_argument('--sha', default='', help='Pushed dev or main tip (default: GITHUB_SHA)')
    cancel.set_defaults(func=cmd_cancel)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as err:  # noqa: BLE001 — CLI surface
        print(f'ci_branch_tests: {err}', file=sys.stderr)
        raise SystemExit(1) from err
