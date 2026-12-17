"""Runs a session's client and ends what it leaves running (ADR 0501).

A client starts processes in sessions of their own, and some hide their
environment, so neither the client's process group nor its run's marker finds
them once their parent has ended. On Linux a process can ask for the orphans
below it: each session's client runs under this one, so whatever it started
stays below it, however it was started. When the client has ended, or a stop
was asked for and its time is up, this ends the rest and then ends as the
client did.

This file runs alone, with nothing but Python's standard library: inside a WSL
distribution it is given to that system's own Python as text (``wsl.launch``).
``keeper.py <program> [argument...]``
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
import time

# Carried by what Istaryo starts to outlive a session: the Stop hook's learner and the Qdrant daemon.
OUTLIVES = 'IMPRINT_OUTLIVES_SESSION'
SETTLE = 2.0   # seconds for what a client that ended by itself leaves to end too
GRACE = 3.0    # seconds between asking a process to end and ending it
_ASKS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP) if os.name == 'posix' else ()


def command(argv: list[str]) -> list[str]:
    """``argv`` under a keeper; as it is where the system has no such thing.
    OSError, as starting it would raise, when its program cannot be run."""
    if not sys.platform.startswith('linux'):
        return argv
    program = argv[0] if '/' in argv[0] else shutil.which(argv[0]) or argv[0]   # a confined client starts with sh
    if not os.path.isfile(program):
        raise FileNotFoundError(2, 'No such file', argv[0])
    if not os.access(program, os.X_OK):
        raise PermissionError(13, 'It is not a program this user may run', argv[0])
    return [sys.executable, '-I', '-S', os.path.abspath(__file__), *argv]


def source() -> str:
    with open(__file__, encoding='utf-8') as text:
        return text.read()


def below(top: int) -> list[int]:
    """The running processes under ``top``, without those meant to outlive the
    session and what is under them."""
    children: dict[int, list[int]] = {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open(f'/proc/{name}/stat', 'rb') as stat:
                state, parent = stat.read().rpartition(b')')[2].split()[:2]
        except (OSError, ValueError):
            continue
        if state not in (b'Z', b'X'):
            children.setdefault(int(parent), []).append(int(name))
    found, look = [], [top]
    while look:
        for pid in children.get(look.pop(), ()):
            if not _outlives(pid):
                found.append(pid)
                look.append(pid)
    return found


def _outlives(pid: int) -> bool:
    try:
        with open(f'/proc/{pid}/environ', 'rb') as environ:
            return f'{OUTLIVES}=1'.encode() in environ.read().split(b'\0')
    except OSError:
        return False


def _prctl(option: int, value: int) -> bool:
    try:
        import ctypes
        return ctypes.CDLL(None).prctl(option, value, 0, 0, 0) == 0
    except (ImportError, OSError, AttributeError):
        return False


def _signal(pids, sign: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sign)
        except OSError:
            pass


def _environment() -> dict:
    """The environment this was started with: Python adds LC_CTYPE to its own in the C locale."""
    try:
        with open('/proc/self/environ', 'rb') as environ:
            return dict(entry.split(b'=', 1) for entry in environ.read().split(b'\0') if b'=' in entry)
    except OSError:
        return dict(os.environ)


def _start(argv: list[str], mask) -> int:
    keeper = os.getpid()
    client = os.fork()
    if client:
        return client
    try:
        _prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG: a client nobody keeps would work on after its run is over
        if os.getppid() != keeper:
            os._exit(127)
        for sign in (signal.SIGPIPE, signal.SIGXFSZ):   # Python ignores them; a program expects them
            signal.signal(sign, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        os.execvpe(argv[0], argv, _environment())
    except OSError as error:
        print(f'{argv[0]} could not be started: {error.strerror}', file=sys.stderr, flush=True)
    finally:
        os._exit(127)


def _keep(client: int) -> int:
    """Wait for the client, end what it leaves, and return its wait status."""
    status = ended = asked = None
    told: set[int] = set()
    while True:
        while True:
            try:
                pid, got = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if not pid:
                break
            if pid == client:
                status, ended = got, time.monotonic()
        now = time.monotonic()
        if ended is None:
            if asked is not None and now >= asked + GRACE:
                _signal(below(os.getpid()), signal.SIGKILL)
        else:
            left = below(os.getpid())
            since = now - (ended if asked is not None else ended + SETTLE)
            if not left or since >= 2 * GRACE:   # the second: one the kernel itself cannot end yet
                return status
            if since >= GRACE:
                _signal(left, signal.SIGKILL)
            elif since >= 0:
                _signal(set(left) - told, signal.SIGTERM)
                told.update(left)
        wait = 3600 if ended is None and asked is None else 0.05
        got = signal.sigtimedwait((signal.SIGCHLD, *_ASKS), wait)
        if got and got.si_signo in _ASKS and asked is None:
            asked = time.monotonic()


def main(argv: list[str]) -> None:
    if not _prctl(36, 1):   # PR_SET_CHILD_SUBREAPER
        os.execvpe(argv[0], argv, _environment())   # the process group and the run's marker still find most of it
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGCHLD, *_ASKS))
    client = _start(argv, mask)
    null = os.open(os.devnull, os.O_RDWR)
    for stream in (0, 1, 2):   # the client's alone now: whoever reads them sees them end with it
        os.dup2(null, stream)
    status = _keep(client)
    if os.WIFEXITED(status):
        os._exit(os.WEXITSTATUS(status))
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))   # the client's core was written, if any
    sign = os.WTERMSIG(status)
    if sign != signal.SIGKILL:
        signal.signal(sign, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, (sign,))
    os.kill(os.getpid(), sign)
    os._exit(128 + sign)


if __name__ == '__main__':
    main(sys.argv[1:])
