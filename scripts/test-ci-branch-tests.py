#!/usr/bin/env python3
"""Regression checks for scripts/ci_branch_tests.py (no GitHub API)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

path = Path(__file__).resolve().parent / 'ci_branch_tests.py'
spec = importlib.util.spec_from_file_location('ci_branch_tests', path)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(mod)


def ancestors(edges: set[tuple[str, str]]):
    """``is_ancestor(older, newer)`` from explicit older→newer edges plus equality."""

    def is_ancestor(older: str, newer: str) -> bool:
        if older == newer:
            return True
        seen = {older}
        stack = [older]
        while stack:
            node = stack.pop()
            for a, b in edges:
                if a == node and b not in seen:
                    if b == newer:
                        return True
                    seen.add(b)
                    stack.append(b)
        return False

    return is_ancestor


# tip_is_landed
landed = ancestors({('task', 'dev'), ('dev', 'main')})
assert mod.tip_is_landed(landed, 'task', ['dev'])
assert mod.tip_is_landed(landed, 'dev', ['dev'])
assert not mod.tip_is_landed(landed, 'other', ['dev'])
assert not mod.tip_is_landed(landed, '', ['dev'])

# should_skip_suite
assert mod.should_skip_suite(landed=True, ci_queued=False)[0] is True
assert mod.should_skip_suite(landed=False, ci_queued=True)[0] is True
assert mod.should_skip_suite(landed=False, ci_queued=False) == (False, 'run the suite')

# runs_to_cancel: while CI waits, cancel landed and every active (queued + in_progress)
is_anc = ancestors({('landed', 'online'), ('fresh', 'fresh-only')})
runs = [
    {'id': 1, 'status': 'in_progress', 'head_sha': 'landed', 'head_branch': 'task/a'},
    {'id': 2, 'status': 'queued', 'head_sha': 'fresh', 'head_branch': 'task/b'},
    {'id': 3, 'status': 'in_progress', 'head_sha': 'fresh', 'head_branch': 'task/c'},
    {'id': 4, 'status': 'queued', 'head_sha': 'landed', 'head_branch': 'task/d'},
]
cancelled = {int(r['id']) for r in mod.runs_to_cancel(
    runs, online_sha='online', is_ancestor=is_anc, ci_queued=True,
)}
assert cancelled == {1, 2, 3, 4}, cancelled

cancelled_idle = {int(r['id']) for r in mod.runs_to_cancel(
    runs, online_sha='online', is_ancestor=is_anc, ci_queued=False,
)}
assert cancelled_idle == {1, 4}, cancelled_idle

# all-runners-busy: four non-landed in_progress runs must yield when CI waits
busy = [
    {'id': 10 + i, 'status': 'in_progress', 'head_sha': f'tip{i}', 'head_branch': f'task/{i}'}
    for i in range(4)
]
busy_anc = ancestors(set())
busy_cancelled = {int(r['id']) for r in mod.runs_to_cancel(
    busy, online_sha='online', is_ancestor=busy_anc, ci_queued=True,
)}
assert busy_cancelled == {10, 11, 12, 13}, busy_cancelled
assert not mod.runs_to_cancel(
    busy, online_sha='online', is_ancestor=busy_anc, ci_queued=False,
)

print('test-ci-branch-tests: ok')
