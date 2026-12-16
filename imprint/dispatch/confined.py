"""What the clients that run inside Istaryo's sandbox share (ADR 0455):
commands that run where the client does, and the try before any session."""

from __future__ import annotations

import posixpath
import subprocess
from pathlib import Path

from .. import sandbox

TIMEOUT = 60
# ``sh -c CLEAR sh <folder>...``: away with folders whose copies of the person's may be read-only.
CLEAR = 'chmod -R u+rwx -- "$@" 2>/dev/null; rm -rf -- "$@"'
# A folder for trying the sandbox, beside the runs' own temp folders; prints the home folder and the new one. It gets a
# copy of what a run gets, so one that a crash left goes first.
SCRATCH = ('umask 077; mkdir -p -- "$HOME/.imprint/tmp" && '
           f"find \"$HOME/.imprint/tmp\" -maxdepth 1 -name 'check-*' -mmin +15 -exec sh -c '{CLEAR}' sh {{}} + ; "
           'made=$(mktemp -d -- "$HOME/.imprint/tmp/check-XXXXXX") && '
           'mkdir -- "$made/work" "$made/tmp" && printf "%s\\n" "@scratch" "$HOME" "$made"')
# ``sh -c STORE sh <file>``, with what goes into it on standard input.
STORE = 'umask 077; cat >"$1"'


class Unready(RuntimeError):
    """Why a client cannot work here, as people read it."""


def run(where: str | None, argv: list[str], given: str = '', limit: int = TIMEOUT) -> str:
    """The standard output of ``argv`` where the client runs; Unready when it
    fails. ``given`` goes to its standard input, and may hold a sign-in.
    ``timeout`` ends all that ``argv`` started, also inside a distribution."""
    argv = ['timeout', '-k', '5', str(limit), *argv]
    if where:
        from . import wsl
        code, out, err = wsl.call(where, argv, timeout=limit + 30, given=given.encode())
    else:
        try:
            done = subprocess.run(argv, input=given.encode(), capture_output=True, timeout=limit + 30, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise Unready(f'it did not run: {type(error).__name__}') from None
        code, out, err = done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')
    if code in (124, 137):
        raise Unready(f'it did not answer within {limit} seconds')
    if code:
        raise Unready(' '.join(err.split())[:300] or f'it ended with exit code {code}')
    return out


def text(path: str, where: str | None) -> str:
    """What is in the person's file ``path``, '' without one; an error when
    it is there and cannot be read. Read inside the distribution, since its
    share follows no link to an absolute path."""
    if where:
        return run(where, ['sh', '-c', '[ ! -e "$1" ] || cat -- "$1"', 'sh', path])
    try:
        return Path(path).read_text(encoding='utf-8')
    except FileNotFoundError:
        return ''


def home(where: str | None) -> str:
    if where:
        from . import wsl
        return wsl.home(where)
    return str(Path.home())


def tried(call, shown: tuple[str, ...], attempt) -> str | None:
    """Why a client cannot work unattended here, or None: the sandbox is
    checked, then ``attempt(work, tmp)`` has the client do something harmless
    in it as a session would, and returns or raises the reason."""
    try:
        code, said = call(['sh', '-c', SCRATCH])
        folder, scratch = said.partition('@scratch\n')[2].split('\n')[:2]
    except (OSError, RuntimeError, ValueError) as error:
        return f'its sandbox could not be tried: {error}'
    if code or not scratch.startswith('/'):
        return "its sandbox could not be tried: ~/.imprint/tmp cannot be written"
    work, tmp = posixpath.join(scratch, 'work'), posixpath.join(scratch, 'tmp')
    try:
        return sandbox.check(call, home=folder, cwd=work, tmp=tmp, shown=shown) or attempt(work, tmp)
    except (Unready, RuntimeError, ValueError) as error:
        return str(error)
    finally:
        try:
            call(['sh', '-c', CLEAR, 'sh', scratch])
        except (OSError, RuntimeError):
            pass  # the next try removes it
