"""Transcripts Istaryo writes of the sessions a client keeps in a database
(ADR 0478): Grok's and OpenCode's.

Learning, Live, the conversation panel and History all read a session as a
file that only grows, as Claude Code and Codex write theirs. So a session is
exported to a JSONL file in Istaryo's data folder: a header that names the
session, then one record for each thing said or done. Each record carries a
key of its own. An export adds the records whose key the file does not have
yet and changes none that is there, so a reader that stopped at a byte goes on
from it, whoever wrote what follows: the dashboard, the learner or the CLI.

Stdlib only, as the hooks' learners are.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from . import queue_lock

FORMAT = 2                 # what a file holds; one of another format is written anew
WAIT = 30.0                # seconds an export waits for another process's
_KEY = re.compile(rb'^\{"key": "([^"]+)"')
_threads = threading.Lock()    # this process's threads write one at a time; the files' lock is between processes
_known: dict[str, tuple[int, set[str]]] = {}   # file → its size after this process's last look, and its keys

Event = tuple[str, dict]   # a record's key, and the record
# A Dispatched run's client works in the run's own temp folder, which goes when the run ends (ADR 0324).
_DISPATCHED = re.compile(r'[\\/]\.imprint[\\/]tmp[\\/][0-9a-f]{12}(?=[\\/]|$)')


def kept(root: Path, source: Path) -> Path:
    """The folder under ``root`` for exports of Dispatched runs on the system
    ``source`` is on. No later export clears it: what it was made from goes
    with the run."""
    from .wsl_paths import windows_to_linux
    located = windows_to_linux(str(source))
    return root / (f'dispatched-{located[0]}' if located else 'dispatched')


def of_run(source: Path) -> bool:
    """Whether a client keeps something for a Dispatched run there, where the run's commands can write too."""
    return bool(_DISPATCHED.search(str(source)))


def directory(root: Path, source: Path) -> Path:
    """The folder under ``root`` for exports of what a client keeps at ``source``."""
    if of_run(source):
        return kept(root, source)
    return root / hashlib.sha256(str(source.resolve()).encode('utf-8')).hexdigest()[:16]


class Gone(RuntimeError):
    """The file is not there any more, or not in this format: it is written
    anew only from the session's whole history."""


@contextmanager
def _locked(folder: Path, wait: bool) -> Iterator[bool]:
    """Hold the folder's lock; False when another process has it and the
    caller does not wait."""
    path, deadline = folder / '.lock', time.monotonic() + WAIT
    while (fd := queue_lock.try_lock(path)) is None:
        if not wait:
            yield False
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f'another process has been writing to {folder} for {WAIT:.0f} seconds')
        time.sleep(0.05)
    try:
        yield True
    finally:
        queue_lock._unlock(fd)
        os.close(fd)


def _keys(path: Path) -> set[str] | None:
    """The keys a file has; None when there is no file in this format."""
    try:
        size = path.stat().st_size
        known = _known.get(str(path))
        if known and known[0] == size:
            return known[1]
        keys: set[str] = set()
        with open(path, 'rb') as file:
            try:
                header = json.loads(file.readline())
            except ValueError:
                return None
            if not isinstance(header, dict) or header.get('format') != FORMAT:
                return None
            for line in file:
                if line.endswith(b'\n') and (found := _KEY.match(line)):  # one cut off is taken away and written again
                    keys.add(found[1].decode('utf-8'))
    except OSError:
        return None
    _known[str(path)] = size, keys
    return keys


def _lines(events: Iterable[Event]) -> bytes:
    return ''.join(json.dumps({'key': key, **record}, ensure_ascii=False) + '\n' for key, record in events).encode('utf-8', 'replace')


def _trim(file) -> None:
    """Take away a last line that a crash left unfinished."""
    end = file.seek(0, os.SEEK_END)
    while end:
        start = max(0, end - 65536)
        file.seek(start)
        newline = file.read(end - start).rfind(b'\n')
        if newline >= 0:
            end = start + newline + 1
            break
        end = start
    if end != file.seek(0, os.SEEK_END):
        file.truncate(end)
        file.seek(end)


def update(path: Path, header: dict, events: Iterable[Event], *, whole: bool, anew: bool = False, wait: bool = True) -> bool:
    """Bring a session's file up to date. ``events`` are the session's in
    order: all of them when ``whole``, else those since an earlier look, and
    :class:`Gone` is raised when the file they would follow is missing.
    ``anew`` writes the file again whatever it holds, for a source that does
    not say what is finished. False when another process is writing and the
    caller does not wait."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _threads, _locked(path.parent, wait) as held:
        if not held:
            return False
        keys = None if anew else _keys(path)
        if keys is None and not whole:
            raise Gone(str(path))
        fresh: dict[str, dict] = {}
        for key, record in events:
            if keys is None or key not in keys:
                fresh.setdefault(key, record)
        if keys is None:
            made = path.with_suffix('.tmp')
            with os.fdopen(os.open(made, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_BINARY', 0), 0o600), 'wb') as file:
                file.write(json.dumps({**header, 'format': FORMAT}, ensure_ascii=False).encode('utf-8', 'replace') + b'\n' + _lines(fresh.items()))
            os.replace(made, path)
        elif fresh:
            with open(path, 'r+b') as file:
                _trim(file)
                file.write(_lines(fresh.items()))
        _known[str(path)] = path.stat().st_size, (keys or set()) | fresh.keys()
        return True


def unread(what: str, error: Exception) -> None:
    """Say that a session could not be read while the others go on."""
    print(f'[imprint] could not read {what}: {type(error).__name__}: {error}', file=sys.stderr, flush=True)


def forget(path: Path) -> None:
    """Remove a session's file."""
    path.unlink(missing_ok=True)
    _known.pop(str(path), None)
