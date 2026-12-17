"""Device-local CI verdicts for the remote branches Land can push to."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from urllib.parse import urlencode

from ..config_schema import resolve
from . import folders, git, github, prs, store

WORKFLOW = '.github/workflows/ci.yml'
_NO_GH = 'GitHub CLI (gh) is missing'
PROBE_EVERY = 30
_MAX_CHECKS = 4
_FAILURES = {'failure', 'timed_out', 'action_required', 'startup_failure'}
_lock = threading.Lock()
_checking: set[tuple[str, str]] = set()
_last_probe: dict[tuple[str, str], tuple[str, float]] = {}


def _unsupported(path: str, head: str) -> str:
    if not prs.available():
        return _NO_GH
    if not git.run(path, 'ls-tree', head, '--', WORKFLOW):
        return f'{WORKFLOW} is absent'
    return ''


def _verdict(repo: str, base: str, head: str, *, event: str = 'push', workflow: str = 'ci.yml') -> tuple[str, str]:
    # GitHub's API, since `gh run list` finds a disabled workflow's runs only with
    # --all, which the gh of Ubuntu 24.04 (2.45) does not know.
    query = urlencode({'branch': base, 'event': event, 'head_sha': head, 'per_page': 1})
    raw = prs._gh('api', f'repos/{repo}/actions/workflows/{workflow}/runs?{query}',
                  optional=False)  # it gates Land's merges: the floor never holds it (ADR 0326)
    answer = json.loads(raw)
    runs = answer.get('workflow_runs') if isinstance(answer, dict) else None
    if not isinstance(runs, list) or (runs and not isinstance(runs[0], dict)):
        raise ValueError('unexpected GitHub CI response')
    if not runs:
        return 'pending', ''
    run = runs[0]
    if (run.get('head_sha'), run.get('head_branch'), run.get('event'), run.get('status')) != (
            head, base, event, 'completed'):
        return 'pending', ''
    conclusion = run.get('conclusion')
    if conclusion == 'success':
        return 'green', ''
    if isinstance(conclusion, str) and conclusion in _FAILURES:
        return 'red', str(run.get('html_url') or '')
    return 'pending', ''


def _report(text: str) -> None:
    print(f'[imprint] dispatcher {text}', file=sys.stderr, flush=True)


def _observe(state: dict, head: str, verdict: str, detail: str) -> None:
    if state['head'] != head or (verdict == 'pending' and state['verdict'] in ('green', 'unavailable')):
        state.update(head=head, since=time.time(), verdict='pending', notice='')
    if verdict == 'green':
        state.pop('failure', None)
        state.update(checked_at=time.time(), merges=[], notice='', unavailable_reason='')
    elif verdict == 'red':
        failure = state.get('failure') or {'since': time.time()}
        state['failure'] = {**failure, 'head': head, 'url': detail}
        state['notice'] = ''
    elif verdict == 'unavailable' and not state.get('failure'):
        notice = f"CI gate unavailable for {state['repository']}@{state['base']}: {detail}."
        if state.get('unavailable_reason') != detail:
            _report(notice)
        state.update(notice=notice, unavailable_reason=detail)
    state['verdict'] = verdict
    store.save_base_ci(state)


def _remote_head(path: str, remote: str, base: str) -> str:
    ref = f'refs/heads/{base}'
    result = git.run(path, 'ls-remote', remote, ref, network=True, timeout=git.NETWORK_TIMEOUT)
    head, _, shown = result.partition('\t')
    return head if shown == ref else ''


def _check(state: dict, path: str, *, follow_remote: bool) -> None:
    repo, base, expected = state['repo'], state['base'], state['head']
    remote = state['remote']
    key = repo, base
    try:
        head = expected
        if follow_remote:
            folder = folders.resolve(state['project'], state['workspace'])
            if not folder.get('ok'):
                return
            path = folder['path']
            if (prs.github_repo(git.run(path, 'remote', 'get-url', remote)) or '').lower() != repo:
                return
            head = _remote_head(path, remote, base)
            if not head:
                return
            if not git.has_commit(path, head):
                # Get the tree without racing the landing pass's remote-tracking ref or FETCH_HEAD.
                git.run(path, 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--refmap=',
                        remote, head, network=True, timeout=git.NETWORK_TIMEOUT)
        unsupported = _unsupported(path, head) if follow_remote else ''
        verdict, detail = ('unavailable', unsupported) if unsupported else _verdict(repo, base, head)
        # Ignore a verdict if an external push superseded its head during the check.
        if verdict in ('green', 'red') and _remote_head(path, remote, base) != head:
            return
        with _lock:
            current = store.base_ci(*key)
            if current and current['head'] == expected:
                _observe(current, head, verdict, detail)
    except github.Deferred:
        pass  # GitHub asked to wait, which the gate says once (ADR 0326); the next probe asks again
    except (git.GitError, prs.GitHubError, ValueError) as error:
        _report(f'could not check CI for {repo}@{base}: {error}')
    finally:
        with _lock:
            _checking.discard(key)


def _probe(state: dict, path: str = '', *, follow_remote: bool = False) -> None:
    """Schedule at most one check per destination. Called with the lock held."""
    key = state['repo'], state['base']
    previous_head, at = _last_probe.get(key, ('', 0))
    now = time.monotonic()
    if key in _checking or len(_checking) >= _MAX_CHECKS:
        return
    if previous_head == state['head'] and now - at < PROBE_EVERY:
        return
    _checking.add(key)
    _last_probe[key] = state['head'], now
    threading.Thread(target=_check, args=(state, path), kwargs={'follow_remote': follow_remote},
                     name='land-base-ci', daemon=True).start()


def refresh(workspace: str) -> None:
    """Follow pushes made by Land and active failures even with no queued Task."""
    with _lock:
        for state in store.base_ci_rows(workspace):
            if state.get('failure') or (state.get('merges') and state['verdict'] == 'pending'):
                _probe(state, follow_remote=True)


def permits(workspace: str, project: str, path: str, remote: str, url: str, base: str, head: str,
            *, deferred: set[tuple[str, str, str]] | None = None) -> bool:
    github_repo = prs.github_repo(url)
    repo = github_repo.lower() if github_repo else 'local:' + hashlib.sha256(url.encode()).hexdigest()
    key = repo, base, head
    if deferred is not None and key in deferred:
        return False
    unsupported = _unsupported(path, head) if github_repo else 'the remote is outside github.com'
    with _lock:
        state = store.base_ci(repo, base)
        if not github_repo:
            if not state:
                state = {'repo': repo, 'repository': project, 'base': base, 'head': head,
                         'workspace': workspace, 'verdict': 'pending'}
                _observe(state, head, 'unavailable', unsupported)
            return True
        if not state:
            state = {'repo': repo, 'repository': repo, 'base': base, 'head': '', 'merges': []}
        # Keep recovery pointed at the checkout currently trying to land.
        route = {'workspace': workspace, 'project': project, 'remote': remote}
        if state['head'] != head:
            state.update(route)
            _observe(state, head, 'pending', '')
        elif any(state.get(field) != value for field, value in route.items()):
            state.update(route)
            store.save_base_ci(state)
        failure = state.get('failure')
        if unsupported:
            if state['verdict'] != 'unavailable' or (not failure and state.get('unavailable_reason') != unsupported):
                _observe(state, head, 'unavailable', unsupported)
            if not failure:
                return True
        else:
            stale_green = (state['verdict'] == 'green'
                           and time.time() - state.get('checked_at', 0) >= PROBE_EVERY)
            if state['verdict'] == 'unavailable' or stale_green:
                _observe(state, head, 'pending', '')
            _probe(state, path)
        if not failure and state['verdict'] == 'green':
            return True
        if failure or time.time() - state['since'] < 60 * resolve('dispatch.ci_wait_minutes')[0]:
            if deferred is not None:
                deferred.add(key)  # let the oldest Task recheck before younger Tasks use the answer
            return False
        if not state['notice']:
            state['notice'] = f'CI wait timed out for {repo}@{base} at {head}. Land may continue.'
            store.save_base_ci(state)
            _report(state['notice'])
        return True


def pushed(url: str, base: str, task: str, head: str) -> None:
    """Keep the exact pushed commit and the merges made after the last green result."""
    repo = prs.github_repo(url)
    if not repo:
        return
    with _lock:
        state = store.base_ci(repo.lower(), base)
        if state:
            state['merges'].append({'task': task, 'head': head})
            if state['verdict'] == 'unavailable' and state.get('unavailable_reason') == _NO_GH:
                _observe(state, head, 'unavailable', _NO_GH)
            else:
                _observe(state, head, 'pending', '')


def status_notes(workspace: str) -> list[str]:
    notes = []
    for state in store.base_ci_rows(workspace):
        if state.get('notice'):
            notes.append(state['notice'])
        elif state['verdict'] == 'pending' and not state.get('failure'):
            notes.append(f"Land waits for CI on {state['repository']}@{state['base']} at {state['head']}.")
    return notes
