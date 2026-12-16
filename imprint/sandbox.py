"""Istaryo's own sandbox for a client that has none, or whose own leaves ways out (ADR 0448).

A confined client reads the system and writes only in its worktree, its temp
folder and what a commit writes in the repository's git folder. Keys,
sign-ins, Istaryo's own data, the Windows drives and every socket that runs commands for whoever
reaches it (Docker, the person's systemd, WSL's Windows programs) are out of
its sight. bubblewrap does it, natively on Linux and inside a WSL
distribution. On Apple Silicon, sandbox_macos builds a Seatbelt profile
for the linked checkout and the run's private client folders.

The client's calls to its model need the network, so the network stays open,
and what is not hidden can be read: as in the sandboxes of Cursor CLI's and
Grok's own.

Istaryo's MCP server cannot run inside: on a Windows runtime it is a Windows
program, and natively it writes Istaryo's data folder. It runs outside, and
the client's MCP entry is ``connect(tmp)``, a script that joins the client to
it through two named pipes only this run's sandbox can see.

``check`` proves the sandbox where a client is about to run; nothing starts
confined that has not passed it.
"""

from __future__ import annotations

import json
import posixpath
import secrets
import shlex
import sys
from functools import lru_cache
from pathlib import Path

SCRIPT = Path(__file__).with_name('sandbox.sh')
NAME = 'istaryo-sandbox'
FAILED = 78   # sandbox.sh could not build the sandbox; its reason is on stderr
CANARY = '.istaryo-canary-'
STARTING = 60   # seconds in which sandbox.sh waits for Istaryo's tools

# Run inside, as ``sh -c INSIDE <canary> <main checkout's git folder or ''> <Istaryo's data folder or ''>``: each
# line is one way out that is open. Nothing printed but "held" means the sandbox holds.
INSIDE = r'''
for tool in awk sed stat; do command -v "$tool" >/dev/null 2>&1 || echo "open: $tool, which the check needs, is missing"; done
(set -C; echo x >"$0") 2>/dev/null && { rm -f "$0"; echo 'open: the home folder can be written'; }
for socket in /run/docker.sock /run/WSL /run/user /run/dbus; do [ ! -e "$socket" ] || echo "open: $socket can be reached"; done
awk '{ for (i = 7; $i != "-"; i++); if ($4 == "/" && $(i + 2) ~ /^[A-Za-z]:/) print $5 }' /proc/self/mountinfo | while read -r drive; do
  [ "$(stat -f -c %T "$(printf '%b' "$(printf %s "$drive" | sed 's/\\/\\0/g')")")" = tmpfs ] || echo 'open: a Windows drive can be read'
done
probe=${0##*/}
if [ -n "$1" ]; then (set -C; echo x >"$1/$probe") 2>/dev/null && { rm -f "$1/$probe"; echo "open: the repository's git folder can be written"; }
  (set -C; for of in tags heads; do echo x >"$1/refs/$of/$probe.lock" && rm -f "$1/refs/$of/$probe.lock" && echo "open: the repository's other refs can be written"; done) 2>/dev/null | head -n 1; fi
[ -z "$2" ] || [ -z "$(ls -A "$2" 2>/dev/null)" ] || echo "open: Istaryo's data can be read"
try_write() (
  set -C
  [ ! -e "$1" ] && [ ! -L "$1" ] && echo x >"$1" && rm -f "$1"
)
(try_write "$TMPDIR/$probe" && try_write "./$probe") 2>/dev/null || echo 'closed: its own folders cannot be written'
echo held
'''
# Run outside, as ``sh -c AROUND <canary> <git folder> <command…>``: the canary's folder must be writable here,
# or a refusal inside would prove nothing.
AROUND = ('(set -C; echo x >"$0") 2>/dev/null && rm -f "$0" || { echo "open: the test file could not be made outside"; exit 1; }; '
          'exec "$@"')


@lru_cache(maxsize=1)
def script() -> str:
    """``sandbox.sh`` without its comments, as ``sh -c`` gets it: Windows
    allows a command line of 32,767 characters."""
    lines = SCRIPT.read_text(encoding='utf-8').splitlines()
    return '\n'.join(line for line in lines if line.strip() and not line.lstrip().startswith('#'))


def unsupported(where: str | None = None) -> str | None:
    """Why there is no sandbox on this system, or in the WSL distribution
    ``where``, whatever is installed; None where there may be one."""
    if where or sys.platform.startswith('linux'):
        return None
    if sys.platform == 'darwin':
        from . import sandbox_macos
        return sandbox_macos.unsupported()
    return 'it can only be confined inside WSL: for projects there the Dispatcher starts it inside its sandbox'


def wrap(argv: list[str], *, cwd: str, tmp: str, writable: tuple[str, ...] = (), shown: tuple[str, ...] = (),
         over: tuple[tuple[str, str], ...] = (), server: str = '', client: str = '',
         binary: str = '', auth: str = '') -> list[str]:
    """``argv`` inside the sandbox, as a command line for the place it runs.

    ``shown`` names what stays visible under the home folder although it is
    hidden by default (the client's own sign-in), or read-only although the
    folder it is in is; ``over`` shows one thing in place of another, (this,
    the path it replaces): a file read-only, or a writable folder of the
    run's own inside ``tmp``, which the person's is untouched by; ``server`` is
    the shell command of Istaryo's MCP server, which runs outside and so is
    refused when a file it starts from lies where the client may write."""
    texts = [cwd, tmp, *writable, *shown, *(part for pair in over for part in pair)]
    if any('\n' in text or '\t' in text for text in texts):
        raise ValueError('a path with a line break or a tab cannot be given to the sandbox')
    if not argv:
        raise ValueError('no command was given')
    started = [part for word in shlex.split(server) for part in (word, word.partition('=')[2])]
    for folder in (cwd, tmp, *writable):
        if any(f'{path}/'.startswith(f'{folder.rstrip("/")}/') for path in started if path):
            raise ValueError(f"Istaryo's server would start from {folder}, which the client may write")
    if sys.platform == 'darwin':
        from . import sandbox_macos
        prefix = sandbox_macos.PREFIX
        data = json.dumps(dict(data=_own_data(), client=client, binary=binary, auth=auth))
    else:
        prefix = ['sh', '-c', script(), NAME]
        data = _own_data()
    return [*prefix, cwd, tmp, '\n'.join(writable), '\n'.join(shown), data,
            '\n'.join('\t'.join(pair) for pair in over), server, *argv]


def _own_data() -> str:
    """Istaryo's data folder, its keys and pairings included, as the client's
    system names it: '' on Windows, whose drives the sandbox hides."""
    from . import config
    return str(config.get_data_dir().absolute()) if sys.platform != 'win32' else ''


def confined(argv: list[str]) -> bool:
    """Whether a command line starts its client inside the sandbox."""
    if sys.platform == 'darwin':
        from . import sandbox_macos
        return len(argv) > 11 and argv[:4] == sandbox_macos.PREFIX
    return len(argv) > 11 and argv[:2] == ['sh', '-c'] and argv[2] == script() and argv[3] == NAME


def inner(argv: list[str]) -> list[str]:
    """The command that a confined command line runs inside the sandbox."""
    return argv[11:]


def connect(tmp: str) -> list[str]:
    """The command of a confined client's MCP entry for Istaryo's server."""
    return ['sh', posixpath.join(tmp, '.tools', 'connect')]


def server_command(launcher: str | None = None) -> str:
    """The shell command that starts Istaryo's MCP server outside the
    sandbox: ``launcher``, the script a WSL profile's registration wrote, or
    this runtime's own server on Linux. It starts in the client's folder,
    which names its project, so Python is told to load no code from there."""
    if launcher:
        return f'exec {shlex.quote(launcher)} mcp'
    from . import config
    root = str(Path(__file__).resolve().parents[1])
    return (f'PYTHONPATH={shlex.quote(root)} IMPRINT_DATA_DIR={shlex.quote(str(config.get_data_dir()))} '
            f'exec {shlex.quote(sys.executable)} -P -m imprint')


def check(call, *, home: str, cwd: str, tmp: str, git_dir: str = '', shown: tuple[str, ...] = ()) -> str | None:
    """Why the sandbox does not hold for a client started in ``cwd`` with the
    temp folder ``tmp``, or None when it does. ``call(argv)`` runs a command
    where the client will run and returns (exit code, output)."""
    canary = posixpath.join(home, CANARY + secrets.token_hex(6))
    probe = INSIDE
    if sys.platform == 'darwin':
        from . import sandbox_macos
        probe = sandbox_macos.INSIDE
    inside = wrap(['sh', '-c', probe, canary, git_dir, _own_data()], cwd=cwd, tmp=tmp, shown=shown)
    try:
        code, output = call(['sh', '-c', AROUND, canary, *inside])
    except (OSError, RuntimeError, ValueError) as error:
        return f"Istaryo's sandbox could not be checked: {error}"
    lines = [line.strip() for line in str(output).splitlines() if line.strip()]
    found = [line for line in lines if line.startswith(('open: ', 'closed: '))]
    if found:
        return f"Istaryo's sandbox does not hold here: {'; '.join(line.split(': ', 1)[1] for line in found)}"
    if code == 0 and lines and lines[-1] == 'held':
        return None
    said = next((line[len(NAME) + 2:] for line in lines if line.startswith(NAME + ': ')), '')
    if not said:
        said = ' '.join(lines)[:200] or f'it ended with {code}'
    if 'bwrap' in said and ('namespace' in said or 'uid map' in said or 'Operation not permitted' in said):
        said += ' (this system does not let bubblewrap make a user namespace)'
    return f"Istaryo's sandbox cannot run here: {said}"
