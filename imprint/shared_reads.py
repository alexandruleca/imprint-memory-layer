"""One computation at a time of what a dashboard page shows.

The dashboard, the desktop app and other windows ask for the same report at
the same time, and a caller that gives up leaves its request running: FastAPI
finishes it all the same. Each copy made every other one slower, so a page
that took 3 seconds alone took minutes. A request for a report that is being
computed now waits for that one.

It answers as the report's start saw things, so a request the dashboard makes
after a change must not join an earlier one: every write through the API
counts (``changed``), and only requests with no write between them share.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future
from typing import Callable

from . import config

_lock = threading.Lock()
_running: dict[tuple, Future] = {}
_changes = 0


def changed() -> None:
    """Note a write: a report asked for from now on is computed afresh."""
    global _changes
    with _lock:
        _changes += 1


def shared(name: str, compute: Callable[[], object]):
    """``compute()``, or the answer of the same report for the active
    workspace that another request is computing now. Callers share the
    answer, so they do not change it."""
    workspace = config.get_active_workspace()
    with _lock:
        key = (name, workspace, _changes)
        report = _running.get(key)
        mine = report is None
        if mine:
            report = _running[key] = Future()
    if not mine:
        return report.result()
    try:
        report.set_result(compute())
    except BaseException as error:
        report.set_exception(error)
    finally:
        with _lock:
            _running.pop(key, None)
    return report.result()
