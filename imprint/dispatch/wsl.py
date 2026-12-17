"""Dispatched sessions for projects in a WSL distribution (ADR 0222, "Where it runs").

On a Windows runtime, a project whose folder is in a WSL distribution runs
inside that distribution: its worktree goes in the distribution's home, git
and the client run there, and the client is found there (its setting when
it names a Linux path, the login shell's PATH, then the binary its VS Code
Server extension bundles). The client runs under ``setsid --wait`` with its
process group written to a file, so Stop and the time limit end the
session inside the distribution, not only the ``wsl.exe`` that started it.
``WSLENV`` carries the Task's workspace to the client and on to the Imprint
server its WSL profile starts on Windows.
"""

from __future__ import annotations

import os
import posixpath
import shlex
import subprocess
import sys
from functools import lru_cache

from ..wsl_paths import linux_to_windows
from . import keeper

TIMEOUT = 30
# The variables Dispatched sessions get, carried into the distribution and back to Windows.
CARRIED = ('IMPRINT_WORKSPACE', 'IMPRINT_DISPATCH_RUN', 'GIT_NO_REPLACE_OBJECTS', 'GIT_GRAFT_FILE')
# Carried into the distribution only: a Linux path that names another file on Windows (git_isolation).
INTO_ONLY = frozenset({'GIT_GRAFT_FILE'})
# The variable that marks a run's processes, whatever group they end up in; hosted sessions have their own (ADR 0278).
MARKER = 'IMPRINT_DISPATCH_RUN'


def _options() -> dict:
    options = {'env': {**os.environ, 'WSL_UTF8': '1'}}
    if sys.platform == 'win32':
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
    return options


def call(distro: str, argv: list[str], timeout: float = TIMEOUT, cwd: str | None = None, given: bytes = b'') -> tuple[int, str, str]:
    """An argv inside ``distro``, in its Linux folder ``cwd`` when given, with
    ``given`` on its standard input: (exit code, standard output, standard
    error); RuntimeError when ``wsl.exe`` itself cannot run it."""
    where = ['--cd', cwd] if cwd else []
    try:
        done = subprocess.run(['wsl.exe', '-d', distro, *where, '--exec', *argv], capture_output=True, timeout=timeout,
                              check=False, input=given, **_options())
    except subprocess.TimeoutExpired:  # whose text would hold the whole command
        raise RuntimeError(f'wsl.exe did not answer within {timeout:g} seconds in {distro}') from None
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f'wsl.exe could not run in {distro}: {error}') from None
    return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')


def run(distro: str, argv: list[str], timeout: float = TIMEOUT) -> str:
    """An argv's standard output inside ``distro``; RuntimeError when it fails."""
    code, out, err = call(distro, argv, timeout)
    if code:
        raise RuntimeError((err or out).strip() or f'{argv[0]} exited with {code} in {distro}')
    return out


@lru_cache(maxsize=8)
def home(distro: str) -> str:
    """The distribution's home folder, as a Linux path."""
    found = run(distro, ['sh', '-c', 'printf %s "$HOME"']).strip()
    if not found.startswith('/'):
        raise RuntimeError(f'{distro} reported no home folder')
    return found


def native(path: str, distro: str) -> str:
    """A Linux path of ``distro`` as this runtime opens it (its \\\\wsl.localhost share)."""
    return linux_to_windows(path, distro)


def which(distro: str, name: str) -> str | None:
    """A command on the login shell's PATH in ``distro``."""
    try:
        found = run(distro, ['sh', '-lc', f'command -v {shlex.quote(name)}']).strip().splitlines()
    except RuntimeError:
        return None
    return found[-1] if found and found[-1].startswith('/') else None


def lookup(distro: str, runner):
    """``runner``'s binary in ``distro`` (a ``runners.Found``), as
    ``runners.lookup`` finds it here: on the login shell's PATH, passing over
    another program that holds its name, else the newest version its installer
    keeps (ADR 0440)."""
    from .runners import Found, lookup_script, read_lookup
    try:
        return read_lookup(run(distro, ['sh', '-lc', lookup_script(runner)]))
    except RuntimeError:
        return Found(None)


def find(distro: str, name: str, folders: tuple[str, ...] = ()) -> str | None:
    """A command in ``distro``: on the login shell's PATH, else in the first
    of ``folders`` under its home (a folder may hold a ``*``) that has it."""
    look = ' '.join(f'"$HOME"/{folder}/{shlex.quote(name)}' for folder in folders)
    # A Windows program that WSL puts on PATH is none of the distribution's.
    script = f'found=$(command -v {shlex.quote(name)}); case $found in /mnt/[a-z]/*) ;; /*) printf "%s\\n" "$found"; exit ;; esac'
    if look:
        script += f'; for f in {look}; do if [ -f "$f" ] && [ -x "$f" ]; then printf "%s\\n" "$f"; break; fi; done'
    try:
        found = run(distro, ['sh', '-lc', script]).strip().splitlines()
    except RuntimeError:
        return None
    return found[-1] if found and found[-1].startswith('/') else None


def bundled(distro: str, runner) -> list[str]:
    """Binaries VS Code Server extensions installed for ``runner``'s client in ``distro``, newest first."""
    found = []
    for system in ('linux-x64', 'linux-arm64'):
        bundle = runner.bundle(system)
        if not bundle:
            return []
        pattern, inside = bundle
        script = (f'for f in "$HOME"/.vscode-server/extensions/{pattern}/{inside}; '
                  'do [ -x "$f" ] && printf "%s\\n" "$f"; done; true')
        try:
            found += run(distro, ['sh', '-c', script]).split()
        except RuntimeError:
            continue
    from .runners import _version_key
    return sorted(found, key=_version_key, reverse=True)


def linux_path(distro: str, windows_path: str) -> str:
    """A Windows path as programs in ``distro`` reach it (``wslpath -u``)."""
    return run(distro, ['wslpath', '-u', windows_path]).strip()


def is_program(distro: str, path: str) -> bool:
    """Whether ``path`` is an executable file in ``distro``, asked there:
    the \\\\wsl.localhost share cannot follow a symbolic link to an absolute
    Linux path, such as the one Cursor's installer puts on PATH."""
    try:
        code, _, _ = call(distro, ['sh', '-c', 'test -f "$1" && test -x "$1"', 'sh', path])
    except RuntimeError:
        return False
    return code == 0


def read(distro: str, path: str) -> str | None:
    try:
        with open(native(path, distro), encoding='utf-8') as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def pid_file(run_id: str) -> str:
    return f'/tmp/imprint-dispatch-{run_id}.pid'


def launch(distro: str, cwd: str, argv: list[str], run_id: str, variables: dict[str, str] | None = None) -> list[str]:
    """The ``wsl.exe`` command line that starts ``argv`` in ``cwd`` inside
    ``distro`` as the leader of its own process group, whose id it writes
    to ``pid_file(run_id)``; ``setsid --wait`` keeps ``wsl.exe`` running
    until the client ends and passes its exit code back. The client runs
    under a keeper, which ends what it leaves running (ADR 0501), where the
    distribution has a Python to run it. ``variables`` are
    set inside the distribution only (the run's temp folder, ADR 0324):
    on ``wsl.exe``'s own environment a Linux ``TMP`` would be wrong."""
    settings = ['env', *(f'{name}={value}' for name, value in variables.items())] if variables else []
    return ['wsl.exe', '-d', distro, '--cd', cwd, '--exec', 'setsid', '--wait', 'sh', '-c',
            'echo $$ > "$0"; keeper=$1; shift; python=$(command -v python3) && "$python" -I -S -c "from __future__ import annotations; import ctypes" 2>/dev/null '
            '&& exec "$python" -I -S -c "$keeper" "$@"; exec "$@"', pid_file(run_id), keeper.source(), *settings, *argv]


def launch_env(env: dict, carry: tuple[str, ...] = ()) -> dict:
    """``env`` with WSLENV naming the carried variables, so they reach the
    client in the distribution and, through its WSL profile, Imprint's
    server on Windows; ``carry`` names a runner's own (Linux values, passed as they are)."""
    names = [part for part in env.get('WSLENV', '').split(':') if part]
    for name in (*CARRIED, *carry):
        if name in env and name not in {n.split('/')[0] for n in names}:
            names.append(f'{name}/u' if name in INTO_ONLY else name)
    return {**env, 'WSLENV': ':'.join(names)}


def _group(run_id: str) -> str:
    return f'pgid=$(cat {shlex.quote(pid_file(run_id))} 2>/dev/null) && [ -n "$pgid" ] || exit 1; '


def _marked(run_id: str, variable: str = MARKER) -> str:
    """Shell that sets ``$marked``: the processes, this shell aside, whose
    environment carries the run's ``IMPRINT_DISPATCH_RUN`` (``variable``). A
    client may run commands in sessions of their own, which outlive its
    group: Cursor CLI's sandboxed shell, re-parented once the client ends (ADR 0247)."""
    marker = shlex.quote(f'{variable}={run_id}')
    return (f'marked=$(grep -lzxF {marker} /proc/[0-9]*/environ 2>/dev/null | '
            "sed -n 's#^/proc/\\([0-9]*\\)/environ$#\\1#p' | grep -vx \"$$\"); ")


def kill(distro: str, run_id: str, *, force: bool, variable: str = MARKER) -> bool:
    """Signal the session's process group inside ``distro``, and every
    process there that carries its run's marker (``variable``); False when
    none is left. procps' kill takes ``--`` before a group; dash's builtin,
    Ubuntu's sh, does not."""
    signal = 'KILL' if force else 'TERM'
    script = (_marked(run_id, variable) + f'pgid=$(cat {shlex.quote(pid_file(run_id))} 2>/dev/null); found=; '
              f'if [ -n "$pgid" ] && {{ if [ -x /bin/kill ]; then /bin/kill -s {signal} -- "-$pgid"; '
              f'else kill -{signal} "-$pgid"; fi; }} 2>/dev/null; then found=1; fi; '
              f'if [ -n "$marked" ]; then kill -{signal} $marked 2>/dev/null; found=1; fi; [ -n "$found" ]')
    try:
        run(distro, ['sh', '-c', script], timeout=10)
        return True
    except RuntimeError:
        return False


def group_alive(distro: str, run_id: str, variable: str = MARKER) -> bool:
    """Whether any process of the session's group, or any carrying its run's
    marker (``variable``), still runs inside ``distro``."""
    script = (_marked(run_id, variable) + '[ -n "$marked" ] && exit 0; ' + _group(run_id) + 'ps -o pid= -g "$pgid" >/dev/null')
    try:
        run(distro, ['sh', '-c', script], timeout=10)
        return True
    except RuntimeError:
        return False


def worktree_root(distro: str) -> str:
    return posixpath.join(home(distro), '.imprint', 'worktrees')
