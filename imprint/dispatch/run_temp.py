"""A temp folder of each Dispatched run's own (ADR 0323), and the free-space gate (ADR 0324).

Each run gets ``~/.imprint/tmp/<run id>``, in the home of the WSL
distribution its project lives in when it runs there, as ``TMPDIR``,
``TMP`` and ``TEMP``. What its client and the commands it runs put in
their temp folder (build copies, package caches, Claude Code's per-uid
scratch folder, Cursor CLI's sandbox folders) lands there, on disk rather
than in a RAM-backed ``/tmp``, and goes when the run ends however it ends
(``remove``, from ``dispatched.finish``). Upkeep sweeps what a crash left:
the folder of a run this device recorded that is no longer under way.

The Dispatcher starts no session while the filesystem of the run temp
folders, or ``/tmp``, has less than ``dispatch.min_free_percent`` free
(``full``, through ``guards.held``), so runs wait instead of failing with
ENOSPC.
"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

VARIABLES = ('TMPDIR', 'TMP', 'TEMP')
SETTING = 'dispatch.min_free_percent'
# A run's id (``dispatched.start``): only folders named like one are ever removed.
RUN_ID = re.compile(r'[0-9a-f]{12}')
CHECK_SECONDS = 60.0   # how long a free-space answer stands: the Board's strip asks every few seconds
REMOVE_SECONDS = 300   # how long removing a folder inside a WSL distribution may take
_checked: dict = {'at': 0.0, 'key': None, 'reason': None}


def root(distro: str | None = None) -> str:
    """Where run temp folders go: ``~/.imprint/tmp`` here, or in ``distro``'s home."""
    if distro:
        from . import wsl
        return posixpath.join(wsl.home(distro), '.imprint', 'tmp')
    return os.path.join(str(Path.home()), '.imprint', 'tmp')


def path(run_id: str, distro: str | None = None) -> str:
    """The run's own temp folder, as its client sees it."""
    return (posixpath.join if distro else os.path.join)(root(distro), run_id)


def variables(folder: str) -> dict[str, str]:
    """The variables that point a client and what it runs at ``folder``."""
    return {name: folder for name in VARIABLES}


def make(run_id: str, distro: str | None = None) -> str:
    """Create the run's temp folder, private to the person, and return its path as the client sees it."""
    if not RUN_ID.fullmatch(run_id):
        raise ValueError(f'not a run id: {run_id!r}')
    folder = path(run_id, distro)
    if distro:
        from . import wsl
        wsl.run(distro, ['mkdir', '-p', '-m', '700', '--', folder])
    else:
        os.makedirs(root(), exist_ok=True)
        os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def _remove_tree(folder: str, tried: set | None = None) -> None:
    """Remove ``folder`` and everything in it, read-only and unreadable
    folders too: Go's module cache makes its files and folders read-only,
    which stops a plain ``rmtree`` on Linux. A link is removed, never
    followed or changed; a folder made readable is tried once more."""
    tried = set() if tried is None else tried

    def writable_again(function, failed, *_):
        try:
            os.chmod(os.path.dirname(failed), stat.S_IRWXU)
            if os.path.islink(failed):
                os.unlink(failed)
                return
            os.chmod(failed, stat.S_IRWXU)
            if os.path.isdir(failed):
                if failed not in tried:
                    tried.add(failed)
                    _remove_tree(failed, tried)  # a folder it could not read before
            else:
                function(failed)
        except Exception:  # noqa: BLE001 - still in use (Windows keeps a file a process has open): Upkeep tries again
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=writable_again)
    else:
        shutil.rmtree(folder, onerror=writable_again)


def remove(run_id: str, distro: str | None = None) -> bool:
    """Remove the run's temp folder: True once it is gone. Inside a WSL
    distribution ``rm`` runs there, as reading the share file by file would
    take minutes for a dashboard build."""
    if not RUN_ID.fullmatch(run_id):
        return False
    folder = path(run_id, distro)
    if distro:
        from . import wsl
        script = '[ -L "$1" ] || chmod -R u+rwx -- "$1" 2>/dev/null; rm -rf -- "$1" && [ ! -e "$1" ]'
        try:
            code, _, _ = wsl.call(distro, ['sh', '-c', script, 'sh', folder], timeout=REMOVE_SECONDS)
        except RuntimeError:
            return False
        return code == 0
    if os.path.lexists(folder):
        _remove_tree(folder)
    return not os.path.lexists(folder)


def _listed(distro: str | None) -> list[str]:
    """The run temp folders there now, by run id: through the distribution's
    share, which is only read while it runs (``places``)."""
    folder = root(distro)
    if distro:
        from . import wsl
        folder = wsl.native(folder, distro)
    try:
        return sorted(name for name in os.listdir(folder) if RUN_ID.fullmatch(name))
    except OSError:
        return []


def places(*, starting: bool = False) -> list[str | None]:
    """Where run temp folders are: this system (None) and, on a Windows
    runtime, each running WSL distribution a run on this device was started
    in; with ``starting``, also each one a project here lives in, where the
    next run may start. A stopped distribution is left alone: looking into
    it starts it (ADR 0201)."""
    found: list[str | None] = [None]
    if sys.platform != 'win32':
        return found
    from . import folders, store
    names = set(store.distributions())
    if starting:
        from .. import config
        for workspace in config.get_known_workspaces():
            names.update(folders.distributions(workspace, max_age=folders.RUNNING_TTL))
    running = set(folders._running_distributions(folders.RUNNING_TTL))
    return found + sorted(name for name in names if name in running)


def _over(run: dict) -> bool:
    """Whether a recorded run is no longer under way: it ended, or its
    client is gone and no process is starting it (``dispatched.under_way``)."""
    if run.get('ended_at') is not None:
        return True
    from . import dispatched
    return not (dispatched.alive(run) or (not run.get('pid') and dispatched.watching(run)))


def leftovers() -> list[tuple[str | None, str]]:
    """(place, run id) of each run temp folder whose run this device
    recorded and is no longer under way: its end could not remove it, or a
    crash kept its end from running. A folder no run here recorded is left
    alone: another Imprint data folder on this machine may be running it."""
    from . import store
    found = []
    for place in places():
        for run_id in _listed(place):
            run = store.get(run_id)
            if run is not None and (run.get('distro') or None) == place and _over(run):
                found.append((place, run_id))
    return found


# ── Free space ─────────────────────────────────────────────────────────

def _threshold() -> int:
    from . import guards
    return guards.limit(SETTING)  # out of bounds (an env var, a hand edit): the default, with a warning


def _existing(folder: str) -> str:
    """``folder``, or its nearest parent that exists: the run temp folders' filesystem before the first run."""
    current = os.path.abspath(folder)
    while not os.path.exists(current) and os.path.dirname(current) != current:
        current = os.path.dirname(current)
    return current


def _here() -> list[tuple[str, int, int]]:
    """(folder, bytes free, bytes in all) of this system's run temp
    filesystem and its temp folder (``/tmp``), one entry a filesystem."""
    folders = [_existing(root()), '/tmp' if os.name == 'posix' and os.path.isdir('/tmp') else tempfile.gettempdir()]
    found, devices = [], set()
    for folder in folders:
        try:
            device = os.stat(folder).st_dev
            usage = shutil.disk_usage(folder)
        except OSError:
            continue
        if device not in devices:
            devices.add(device)
            found.append((folder, usage.free, usage.total))
    return found


def _inside(distro: str) -> list[tuple[str, int, int]]:
    """The same inside ``distro``: its home's filesystem, which holds the
    run temp folders, and ``/tmp``, a RAM-backed tmpfs on WSL."""
    from . import wsl
    try:
        code, out, _ = wsl.call(distro, ['df', '-P', '-k', wsl.home(distro), '/tmp'], timeout=10)
    except RuntimeError:
        return []
    if code:
        return []
    found, seen = [], set()
    for line in out.splitlines()[1:]:
        fields = line.split()
        # Filesystem, 1024-blocks, Used, Available, Capacity, Mounted on.
        if len(fields) < 6 or not fields[1].isdigit() or not fields[3].isdigit() or fields[0] in seen:
            continue
        seen.add(fields[0])
        found.append((fields[-1], int(fields[3]) * 1024, int(fields[1]) * 1024))
    return found


def _size(count: int) -> str:
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if count < 1024 or unit == 'GB':
            return f'{count:,.0f} {unit}' if unit == 'bytes' else f'{count:,.1f} {unit}'
        count /= 1024
    return f'{count:,.1f} TB'


def full(*, fresh: bool = False) -> str | None:
    """Why no Dispatched session may start for lack of temp space, or None:
    the first filesystem, here or in a WSL distribution runs start in, with
    less than ``dispatch.min_free_percent`` free (0 turns the check off).
    The answer stands for a minute unless ``fresh``; a place that cannot
    be asked holds nothing."""
    threshold = _threshold()
    if threshold <= 0:
        return None
    now = time.monotonic()
    if not fresh and _checked['key'] == threshold and now - _checked['at'] < CHECK_SECONDS:
        return _checked['reason']
    reason = None
    for place in places(starting=True):
        for folder, free, total in (_inside(place) if place else _here()):
            if total > 0 and free * 100 < threshold * total:
                where = f'{folder} in {place}' if place else folder
                reason = (f'the temp disk is nearly full: {where} has {_size(free)} free of {_size(total)}, '
                          f'under {threshold}% ({SETTING}); free space there')
                break
        if reason:
            break
    _checked.update(at=time.monotonic(), key=threshold, reason=reason)
    return reason


def reset() -> None:
    """Forget the last free-space answer (tests, and a setting just changed)."""
    _checked.update(at=0.0, key=None, reason=None)
