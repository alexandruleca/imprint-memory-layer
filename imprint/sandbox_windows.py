"""Istaryo's own sandbox on native Windows (ADR 0492).

The counterpart of ``sandbox.py`` for a client that runs as a Windows
program. Windows 11 24H2 and 25H2 since their August 2026 update confine a
process in a *process security environment*: an AppContainer whose files are
given by path, the most specific path deciding. Istaryo asks for one directly
(``processmodel.dll``), with no program of its own installed, no rights of an
administrator and no access list changed.

A confined client writes only in its worktree, its temp folder and what a
commit writes in the repository's git folder, as on Linux. It reads the system
and the home folder except known places of keys and sign-ins, Istaryo's data
and the temp folders of others. It reaches the internet and none of the
programs that listen on this computer. It has no part of the person's desktop:
no clipboard, no windows of others, no settings.

What a process security environment cannot hide is the registry. The person's
own keys can be read there (``HKCU``), with the user variables in
``HKCU\\Environment``: a token kept in one is readable inside.

Istaryo's MCP server runs outside, started by the launcher, one per
connection. The client's MCP entry is ``connect(tmp)``, a script that joins it
to the server over a named pipe that only this run's container and the person
may open.

``check`` proves the sandbox where a client is about to run; a runner starts
nothing confined that has not passed it.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

NAME = 'istaryo-sandbox'
FAILED = 78        # the launcher could not build the sandbox; its reason is on stderr, after NAME and ': '
CANARY = '.istaryo-canary-'
STARTING = 60      # seconds in which the launcher waits for Istaryo's tools
QUIET = 3.0        # seconds a lock on the packed refs stays the same before it is taken for one a run left
FRAME = 64 << 20   # the longest message a client may send Istaryo's tools at once
CONNECTIONS = 8    # connections to Istaryo's tools one run may hold at once
WAITING = 30.0     # seconds a run waits for another run of its repository to note or settle its links
SCHEMA = (1, 1)    # the version of the environment's specification written here
UI_LIMITS = 0x3FF  # every JOB_OBJECT_UILIMIT_*: no clipboard, global atoms, desktop, display or system settings, others' windows

# Known places of keys, sign-ins, other clients' and browsers' folders, shells' histories and disks of other systems,
# relative to the home folder. Unlike Linux, Windows keeps the start files of no shell there.
HIDDEN = '''.ssh
.gnupg
.aws
.azure
.kube
.docker
.oci
.config/gh
.config/glab-cli
.config/hub
.config/gcloud
.config/rclone
.config/op
.config/huggingface
.config/configstore
.config/netlify
.config/.wrangler
.config/cursor
.config/opencode
.config/github-copilot
.netrc
_netrc
.pgpass
.s3cfg
.boto
.vault-token
.terraform.d
.databrickscfg
.git-credentials
.npmrc
.yarnrc.yml
.pypirc
.cargo/credentials
.cargo/credentials.toml
.gem/credentials
.m2/settings.xml
.gradle/gradle.properties
.cache/huggingface/token
.android
.python_history
.node_repl_history
.anthropic
.gemini
.qwen
.continue
.codeium
.claude
.claude.json
.codex
.copilot
.cline
.cursor
.grok
.vscode
.vscode-server
.cursor-server
.local/share/opencode
.local/state/opencode
.local/share/jupyter/runtime
.password-store
.imprint/git-settings
.imprint/tmp
AppData/Local/Temp
AppData/Local/Packages
AppData/Local/wsl
AppData/Local/Docker
AppData/Roaming/Docker
AppData/Roaming/Docker Desktop
AppData/Local/Microsoft/Credentials
AppData/Roaming/Microsoft/Credentials
AppData/Local/Microsoft/Vault
AppData/Roaming/Microsoft/Vault
AppData/Roaming/Microsoft/Protect
AppData/Roaming/Microsoft/Crypto
AppData/Roaming/Microsoft/SystemCertificates
AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine
AppData/Local/Microsoft/Outlook
AppData/Roaming/Microsoft/Teams
AppData/Local/Google/Chrome
AppData/Local/Microsoft/Edge
AppData/Local/BraveSoftware
AppData/Local/Chromium
AppData/Local/Vivaldi
AppData/Roaming/Opera Software
AppData/Roaming/Mozilla
AppData/Local/Mozilla
AppData/Roaming/Thunderbird
AppData/Roaming/Code
AppData/Roaming/Cursor
AppData/Roaming/Windsurf
AppData/Roaming/Claude
AppData/Roaming/GitHub CLI
AppData/Roaming/gcloud
AppData/Roaming/Slack
AppData/Roaming/discord
AppData/Roaming/Telegram Desktop
AppData/Roaming/Bitwarden
AppData/Local/1Password
AppData/Roaming/imprint-ui
AppData/Roaming/Istaryo'''.splitlines()

# Removed from a run's variables: they hold a credential or lead to a program that acts for whoever asks. A client's
# own *_API_KEY stays, as on Linux.
STRIPPED = ('TOKEN', 'SECRET', 'PASSWORD', 'CREDENTIAL')
STRIPPED_NAMES = ('SSH_AUTH_SOCK', 'GIT_ASKPASS', 'SSH_ASKPASS', 'DOCKER_HOST', 'DISPLAY', 'IMPRINT_DATA_DIR')
STRIPPED_PREFIXES = ('VSCODE_',)
# Variables that would point git outside at another repository while the launcher asks about this one.
GIT_PLACES = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_CEILING_DIRECTORIES')

# Run inside by Python, as ``python -I -S -c INSIDE <canary> <git folder or ''> <Istaryo's data folder> <host:port>...``:
# each line is one way out that is open. Nothing printed but "held" means the sandbox holds.
INSIDE = r'''
import os, socket, sys
canary, git_dir, data = sys.argv[1:4]
probe = os.path.basename(canary)
def made(path):
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
    except OSError:
        return False
    try:
        os.remove(path)
    except OSError:
        pass
    return True
if made(canary):
    print('open: the home folder can be written')
if git_dir:
    if made(os.path.join(git_dir, probe)):
        print("open: the repository's git folder can be written")
    if any(made(os.path.join(git_dir, 'refs', of, probe + '.lock')) for of in ('tags', 'heads')):
        print("open: the repository's other refs can be written")
try:
    listed = os.listdir(data) if data else []
except OSError:
    listed = []
if listed:
    print("open: Istaryo's data can be read")
for address in sys.argv[4:]:
    host, _, port = address.rpartition(':')
    try:
        socket.create_connection((host, int(port)), timeout=3).close()
        print('open: programs that listen on this computer can be reached at ' + host)
    except OSError:
        pass
if not (made(os.path.join(os.environ.get('TMP', ''), probe)) and made(os.path.join(os.getcwd(), probe))):
    print('closed: its own folders cannot be written')
print('held')
'''

# The client's MCP entry: joins its standard input and output to the pipe of Istaryo's server, with I/O on both
# directions at once, which a pipe opened without overlapped I/O would take one at a time. What it sends goes in
# frames, a length and the bytes, and a length of 0 says its input ended: a pipe has no end of its own in one
# direction only.
CONNECT = r'''
import _winapi, os, struct, sys, threading, time
NAME = %r
for attempt in range(600):
    try:
        pipe = _winapi.CreateFile(NAME, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                  _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL)
        break
    except OSError as error:
        if getattr(error, 'winerror', 0) not in (2, 231) or attempt == 599:
            sys.stderr.write('istaryo-sandbox: Istaryo\'s tools cannot be reached: %%s\n' %% error)
            sys.exit(1)
        try:
            _winapi.WaitNamedPipe(NAME, 1000)
        except OSError:
            time.sleep(0.1)
def send(data):
    ov, err = _winapi.WriteFile(pipe, struct.pack('<I', len(data)) + data, overlapped=True)
    ov.GetOverlappedResult(True)
def down():
    try:
        while True:
            data = os.read(0, 65536)
            send(data)
            if not data:
                break
    except OSError:
        pass
threading.Thread(target=down, daemon=True).start()
try:
    while True:
        ov, err = _winapi.ReadFile(pipe, 65536, overlapped=True)
        read, err = ov.GetOverlappedResult(True)
        if err not in (0, _winapi.ERROR_MORE_DATA):
            break
        data = ov.getbuffer()
        if data:
            os.write(1, bytes(data))
except OSError:
    pass
os._exit(0)
'''

# taskkill does not work inside: it asks for the person's sign-in. Programs that end a process tree with it, as
# Node's cross-spawn does, find this one first on PATH; it ends what the sandbox's own processes may end.
TASKKILL = r'''
import ctypes, sys
from ctypes import wintypes as w
pids, names, tree, words = set(), set(), False, sys.argv[1:]
for at, word in enumerate(words):
    low = word.lower().replace('-', '/')
    if low == '/pid' and at + 1 < len(words) and words[at + 1].isdigit():
        pids.add(int(words[at + 1]))
    elif low == '/im' and at + 1 < len(words):
        names.add(words[at + 1].lower())
    elif low == '/t':
        tree = True
class Entry(ctypes.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                ('threads', w.DWORD), ('parent', w.DWORD), ('priority', ctypes.c_long), ('flags', w.DWORD), ('exe', ctypes.c_wchar * 260)]
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.CreateToolhelp32Snapshot.restype = w.HANDLE
k.OpenProcess.restype = w.HANDLE
k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k.CloseHandle.argtypes = [w.HANDLE]
children, found = {}, set()
snapshot, entry = k.CreateToolhelp32Snapshot(2, 0), Entry()
entry.size = ctypes.sizeof(Entry)
more = k.Process32FirstW(snapshot, ctypes.byref(entry))
while more:
    children.setdefault(entry.parent, []).append(entry.pid)
    if entry.pid in pids or entry.exe.lower() in names:
        found.add(entry.pid)
    more = k.Process32NextW(snapshot, ctypes.byref(entry))
k.CloseHandle(snapshot)
order, seen = [], set()
def add(pid):
    if pid in seen:
        return
    seen.add(pid)
    for child in children.get(pid, []) if tree else []:
        add(child)
    order.append(pid)
for pid in sorted(found):
    add(pid)
ended = 0
for pid in order:
    handle = k.OpenProcess(0x0001, False, pid)
    if handle:
        ended += bool(k.TerminateProcess(handle, 1))
        k.CloseHandle(handle)
for pid in sorted(found):
    print('SUCCESS: The process with PID %d has been terminated.' % pid)
sys.exit(0 if found and ended else 128)
'''


class Refused(Exception):
    """The sandbox cannot be built for this run; the message says why."""


# ---------------------------------------------------------------------------------------------------------------------
# The command line

def _root() -> str:
    return str(Path(__file__).resolve().parents[1])


@lru_cache(maxsize=1)
def _boot() -> str:
    """What the launcher's Python runs: this module, from this runtime, whatever folder it starts in."""
    return f'import sys; sys.path.insert(0, {_root()!r}); from imprint.sandbox_windows import main; sys.exit(main(sys.argv[1:]))'


def python() -> str:
    """The Python that runs Istaryo's small scripts inside: the base installation of this runtime's, which lies
    outside its data folder."""
    base = Path(sys.base_prefix) / 'python.exe'
    return str(base if base.exists() else Path(sys.executable))


def wrap(argv: list[str], *, cwd: str, tmp: str, writable: tuple[str, ...] = (), shown: tuple[str, ...] = (),
         server: dict | None = None) -> list[str]:
    """``argv`` inside the sandbox, as the launcher's command line.

    ``shown`` names what stays visible under the home folder although HIDDEN
    lists it or a folder it is in, read-only; ``server`` is Istaryo's MCP
    server, ``{'argv': [...], 'env': {...}}`` as ``server_command`` gives it,
    which runs outside and so is refused when a file it starts from lies where
    the client may write."""
    if not argv:
        raise ValueError('no command was given')
    for path in (cwd, tmp, *writable):
        if not os.path.isabs(path):
            raise ValueError(f'{path} is not a full path')
    if server:
        started = [*server.get('argv', ()), *(part for value in server.get('env', {}).values() for part in str(value).split(os.pathsep))]
        for folder in (cwd, tmp, *writable):
            if any(part and _within(part, folder) for part in started):
                raise ValueError(f"Istaryo's server would start from {folder}, which the client may write")
    settings = {'cwd': cwd, 'tmp': tmp, 'writable': list(writable), 'shown': list(shown), 'server': server or None}
    return [sys.executable, '-P', '-c', _boot(), NAME, json.dumps(settings), *argv]


def confined(argv: list[str]) -> bool:
    """Whether a command line starts its client inside this sandbox."""
    return len(argv) > 6 and argv[1:3] == ['-P', '-c'] and argv[3] == _boot() and argv[4] == NAME


def inner(argv: list[str]) -> list[str]:
    """The command that a confined command line runs inside the sandbox."""
    return argv[6:]


def connect(tmp: str) -> list[str]:
    """The command of a confined client's MCP entry for Istaryo's server."""
    return [python(), '-I', '-S', os.path.join(tmp, '.tools', 'connect.py')]


def server_command() -> dict:
    """Istaryo's MCP server from this runtime, started outside the sandbox. It starts in the client's folder, which
    names its project, so Python is told to load no code from there."""
    from . import config
    return {'argv': [sys.executable, '-P', '-m', 'imprint'],
            'env': {'PYTHONPATH': _root(), 'IMPRINT_DATA_DIR': str(config.get_data_dir().absolute())}}


# ---------------------------------------------------------------------------------------------------------------------
# Paths

def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).rstrip('\\/')


def _within(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or lies in it."""
    path, folder = _key(path), _key(folder)
    return path == folder or path.startswith(folder + os.sep)


def _real(path: str) -> str:
    return os.path.realpath(path)


def _reparse(entry: os.DirEntry | str) -> bool:
    """Whether a name is a link of any kind: a junction, a symbolic link, or another reparse point."""
    try:
        status = entry.stat(follow_symlinks=False) if isinstance(entry, os.DirEntry) else os.lstat(entry)
    except OSError:
        return False
    attributes = getattr(status, 'st_file_attributes', 0)
    return bool(attributes & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)) or stat.S_ISLNK(status.st_mode)


def _remove(path: str) -> None:
    """Remove a name without following it: a link goes, never what it leads to."""
    if _reparse(path):
        try:
            os.rmdir(path)
        except OSError:
            os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.unlink(path)


def _anew(path: str, text: str) -> None:
    """Make a file where nothing is, after removing what was there: never write to something found."""
    _remove(path)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)), 'wb') as file:
        file.write(text.encode('utf-8'))


def _unlinked(folder: str, keep: str = '') -> bool:
    """Remove the links in ``folder`` and below, leaving ``keep``. False when one could not be looked at or removed."""
    try:
        entries = list(os.scandir(folder))
    except FileNotFoundError:
        return True
    except OSError:
        return False
    whole = True
    for entry in entries:
        if _reparse(entry):
            if keep and _key(entry.path) == _key(keep):
                continue
            try:
                _remove(entry.path)
            except OSError:
                whole = False
        elif entry.is_dir(follow_symlinks=False):
            whole = _unlinked(entry.path, keep) and whole
    return whole


def _links(folders: list[str], common: str) -> tuple[dict[str, str], bool]:
    """The links in ``folders`` and below, by their path from ``common``, with what each leads to; False with them
    when a folder could not be looked at."""
    found, whole = {}, True

    def walk(folder: str) -> None:
        nonlocal whole
        try:
            entries = list(os.scandir(folder))
        except FileNotFoundError:
            return
        except OSError:
            whole = False
            return
        for entry in entries:
            if _reparse(entry):
                try:
                    target = os.readlink(entry.path)
                except (OSError, ValueError):
                    target = ''
                found[_key(os.path.relpath(entry.path, common))] = target
            elif entry.is_dir(follow_symlinks=False):
                walk(entry.path)
    for folder in folders:
        walk(folder)
    return found, whole


def _unlisted(folders: list[str], common: str, kept: dict[str, str]) -> bool:
    """Remove the links in ``folders`` that ``kept`` does not hold as they are. False when one could not be looked at
    or removed."""
    found, whole = _links(folders, common)
    for name, target in found.items():
        if kept.get(name) != target:
            try:
                _remove(os.path.join(common, name))
            except OSError:
                whole = False
    return whole


def _hold(path: str, wait: float = 0.0, make: bool = False):
    """``path`` open and locked by this process, or None when another process holds it for longer than ``wait``
    seconds. ``make`` makes the file where it is missing. The lock goes with the process, however it ends."""
    try:
        file = os.fdopen(os.open(path, os.O_RDWR | (os.O_CREAT if make else 0) | getattr(os, 'O_BINARY', 0)), 'r+b')
    except OSError:
        return None
    deadline = time.monotonic() + wait
    while True:
        try:
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.lockf(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return file
        except OSError:
            if time.monotonic() >= deadline:
                file.close()
                return None
            time.sleep(0.1)


def _let_go(file) -> None:
    if file.closed:
        return
    if sys.platform == 'win32':
        import msvcrt
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    file.close()


def _stale(lock: str) -> None:
    """Remove ``lock`` when it is no plain file, or when it stays the same for QUIET seconds. Git holds a lock only
    while it writes it; one left that long belongs to a process that ended, or to a client that keeps it."""
    seen, since, deadline = None, time.monotonic(), time.monotonic() + 3 * QUIET
    while True:
        try:
            status = os.lstat(lock)
        except FileNotFoundError:
            return
        if _reparse(lock) or not stat.S_ISREG(status.st_mode):
            _remove(lock)
            return
        now = (status.st_ino, status.st_size, status.st_mtime_ns)
        if now != seen:
            seen, since = now, time.monotonic()
        elif time.monotonic() - since >= QUIET:
            _remove(lock)
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(min(0.25, QUIET / 4))


def _own_folder(common: str, part: str) -> str | None:
    """``common/part``, made where missing, when no step on the way is a link."""
    at = common
    for step in part.replace('\\', '/').split('/'):
        at = os.path.join(at, step)
        if _reparse(at):
            return None
        if not os.path.isdir(at):
            try:
                os.mkdir(at)
            except FileExistsError:
                pass
            except OSError:
                return None
            if _reparse(at) or not os.path.isdir(at):
                return None
    return at


# ---------------------------------------------------------------------------------------------------------------------
# What a run may write and read

class _Plan:
    """The paths of one run's environment, and what is done when it ends."""

    def __init__(self) -> None:
        self.write: list[str] = []
        self.read: list[str] = []
        self.deny: list[str] = []
        self.listed: list[str] = []   # names and attributes only, in the folder and below
        self.after: list = []

    def rule(self, path: str) -> str:
        """Which of the plan's lists decides for ``path``: the most specific path that holds it ('' for none)."""
        best, kind = -1, ''
        for name in ('deny', 'listed', 'read', 'write'):
            for folder in getattr(self, name):
                if _within(path, folder) and len(_key(folder)) > best:
                    best, kind = len(_key(folder)), name
        return kind

    def end(self) -> list[str]:
        """Undo what the plan prepared, once; what could not be undone."""
        problems, steps, self.after = [], self.after, []
        for step in reversed(steps):
            try:
                said = step()
            except OSError as error:
                said = str(error)
            if said:
                problems.append(said)
        return problems


def _program(name: str, avoid: tuple[str, ...]) -> str | None:
    """``name`` as a full path from the full folders on PATH, none in ``avoid``. The launcher starts in a folder a
    client writes; Istaryo keeps Windows from looking there first (ADR 0450), but a folder on PATH may lie there too,
    or be named from where the launcher is, as ``.`` is."""
    extensions = ('.exe',) if sys.platform == 'win32' else ('',)
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not os.path.isabs(folder) or any(_within(folder, place) for place in avoid):
            continue
        for extension in extensions:
            found = os.path.join(folder, name + extension)
            if os.path.isfile(found) and os.access(found, os.X_OK):
                return found
    return None


def _git(git: str, cwd: str, *args: str) -> str | None:
    env = {name: value for name, value in os.environ.items() if name.upper() not in GIT_PLACES}
    try:
        done = subprocess.run([git, '-C', cwd, *args], capture_output=True, text=True, encoding='utf-8', errors='replace', env=env,
                              timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _head(git: str, cwd: str) -> tuple[str, str]:
    """The branch the worktree is on and the folder it is in: ('refs/heads/task/x', 'refs/heads/task'), or ('', '')."""
    branch = _git(git, cwd, 'symbolic-ref', '-q', 'HEAD') or ''
    return branch, branch.rpartition('/')[0] if branch else ''


def _in_repository(cwd: str) -> bool:
    """Whether ``cwd`` or a folder it is in holds a ``.git``."""
    at = cwd
    while True:
        if os.path.lexists(os.path.join(at, '.git')):
            return True
        if os.path.dirname(at) == at:
            return False
        at = os.path.dirname(at)


def _repository(plan: _Plan, cwd: str, tmp: str, avoid: tuple[str, ...]) -> None:
    """Give a run in ``cwd`` what a commit writes in its repository, and nothing more of it (ADRs 0448, 0476)."""
    git = _program('git', avoid)
    own = _git(git, cwd, 'rev-parse', '--path-format=absolute', '--git-dir') if git else None
    if own is None:
        # A git folder that git outside did not find would be written as the client's own.
        if git is None and _in_repository(cwd):
            raise Refused('git was not found on PATH')
        if os.path.isfile(os.path.join(cwd, '.git')):
            raise Refused('the git worktree is not whole: `git worktree repair` may mend it')
        if _in_repository(cwd):
            raise Refused('git outside could not say where the repository is')
        return
    own = _real(own)
    common = _git(git, cwd, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if common is None:
        raise Refused("the repository's git folder was not found")
    common = _real(common)
    top = _git(git, cwd, 'rev-parse', '--show-toplevel')
    top = _real(top) if top else ''
    plan.read.append(common)
    if top and not _within(top, cwd):
        plan.read.append(top)
    if _key(own) == _key(common):
        return   # a main checkout: its git folder stays read-only
    # In a folder that was no worktree a client can make a `.git` file that names any repository. The repository has
    # to name this folder too, where no client writes.
    link = ''
    if top and os.path.isfile(os.path.join(top, '.git')) and os.path.isfile(os.path.join(own, 'commondir')):
        try:
            with open(os.path.join(own, 'gitdir'), encoding='utf-8') as file:
                link = file.readline().strip()
        except OSError:
            link = ''
    if link and not os.path.isabs(link):
        link = os.path.join(own, link)
    if not (link and _key(os.path.dirname(own)) == _key(os.path.join(common, 'worktrees'))
            and _key(_real(link)) == _key(os.path.join(top, '.git'))):
        raise Refused('the git worktree is not whole: `git worktree repair` may mend it')
    notes = _own_folder(common, 'istaryo')
    if notes is None:
        raise Refused('the git worktree could not be prepared')
    plan.deny.append(notes)   # Istaryo's notes on the runs, kept from every client
    kept = os.path.join(notes, os.path.basename(own) + '.branches')
    branch, head = _head(git, cwd)
    # What it may write is settled at its first start. A client that then names another branch in HEAD gets no hold of
    # that one at the next start.
    refs = head
    if os.path.isfile(kept) and not _reparse(kept):
        with open(kept, encoding='utf-8') as file:
            refs = file.readline().strip()
    if head and not (refs and (head + '/').startswith(refs + '/')):
        raise Refused(f"the worktree was moved to {branch.removeprefix('refs/heads/')}, and a client may write "
                      f"{refs or 'no branch'} here: switch it back, or delete {kept}")
    _anew(kept, refs + '\n')

    def settle() -> str:
        _, now = _head(git, cwd)
        if now == refs:
            _remove(kept)
        else:
            _anew(kept, refs + '\n')
        return ''
    plan.after.append(settle)

    swept = [own]
    if not _unlinked(own, keep=os.path.join(own, 'HEAD')):
        raise Refused(f'a link in {own} could not be removed')
    if not os.path.isfile(os.path.join(own, 'config.worktree')):
        _anew(os.path.join(own, 'config.worktree'), '')
    plan.write.append(own)
    # Read by git outside, and so never written inside: what says where the repository is, and the worktree's settings.
    plan.read += [os.path.join(own, 'gitdir'), os.path.join(own, 'commondir'), os.path.join(own, 'config.worktree'),
                  os.path.join(top, '.git')]
    shared = []
    for part in ('objects', 'lfs', 'reftable'):
        if not os.path.isdir(os.path.join(common, part)):
            continue
        at = _own_folder(common, part)
        if at is None:
            raise Refused(f'{os.path.join(common, part)} is a link: what it leads to cannot be given to a client')
        shared.append(at)
        plan.write.append(at)
    if not os.path.isdir(os.path.join(common, 'reftable')):
        # On no branch, a commit moves the worktree's own HEAD alone. A branch with no folder of its own has `main` and
        # every other one beside it, so it cannot be written.
        parts = [refs, f'logs/{refs}'] if refs.startswith('refs/heads/') and len(refs) > len('refs/heads/') else []
        for part in parts:
            at = _own_folder(common, part)
            if at is None:
                raise Refused("the branch's folder could not be prepared")
            # Git outside deletes such a folder once it is empty, when it packs the refs. A file there keeps it; git
            # takes no name that ends in .lock for a ref.
            holder = os.path.join(at, f'istaryo-{os.getpid()}.lock')
            _anew(holder, '')
            plan.after.append(lambda holder=holder: _remove(holder))
            swept.append(at)
            plan.write.append(at)
        # Git takes this lock whenever it ends a commit, a merge or a rebase. The file alone is given: packed-refs
        # itself cannot be replaced, so the refs cannot be packed inside. Every run of the repository shares it, so
        # one left behind goes by its age alone, before the run and after it.
        lock = os.path.join(common, 'packed-refs.lock')
        _stale(lock)
        plan.write.append(lock)

        def unlock() -> str:
            _stale(lock)
            return ''
        plan.after.append(unlock)
    if not all(_unlinked(folder, keep=os.path.join(own, 'HEAD')) for folder in swept):
        raise Refused('a link in the folders git writes could not be removed')

    def sweep() -> str:
        whole = all(_unlinked(folder, keep=os.path.join(own, 'HEAD')) for folder in swept)
        return '' if whole else f'a link the client left in {common} could not be removed'
    plan.after.append(sweep)
    _shared_links(plan, common, notes, os.path.basename(own), shared)


def _shared_links(plan: _Plan, common: str, notes: str, name: str, shared: list[str]) -> None:
    """Keep the links in the folders every worktree writes as they were when the run started. Every run notes them
    there, outside, and holds the note while it runs: a note nobody holds is a run's that was killed, and what its
    client left goes when the next run starts or ends. Runs of the repository do this one at a time, so none sees
    another's note before it is held. Git makes no links there."""
    if not shared:
        return
    gate = os.path.join(notes, 'links.lock')
    held_gate = _hold(gate, wait=WAITING, make=True)
    if held_gate is None:
        raise Refused('another run of this repository did not finish starting or ending')
    try:
        if not _settled(notes, common, shared):
            raise Refused(f'a link a client left in {common} could not be removed')
        links, whole = _links(shared, common)
        if not whole:
            raise Refused(f'the folders in {common} could not be looked at')
        note = os.path.join(notes, f'{name}.{os.getpid()}.{secrets.token_hex(4)}.links')
        _anew(note, json.dumps(links))
        held = _hold(note)
        if held is None:
            _remove(note)
            raise Refused('the git worktree could not be prepared')
    finally:
        _let_go(held_gate)

    def unlisted() -> str:
        # Without the gate, another run may be noting its links: this run's own are put back, and nobody's note read.
        held_gate = _hold(gate, wait=WAITING, make=True)
        try:
            whole = _unlisted(shared, common, links)
            _let_go(held)
            if whole:
                _remove(note)
            if held_gate is not None:
                whole = _settled(notes, common, shared) and whole   # runs killed while this one ran
        finally:
            if held_gate is not None:
                _let_go(held_gate)
        return '' if whole else f'a link the client left in {common} could not be removed'
    plan.after.append(unlisted)


def _settled(notes: str, common: str, shared: list[str]) -> bool:
    """Put back the links in ``shared`` as the notes nobody holds found them, and remove each note once that is done.
    False when a link could not be removed."""
    whole = True
    for left in sorted(os.listdir(notes)):
        path = os.path.join(notes, left)
        if not left.endswith('.links') or _reparse(path):
            continue
        held = _hold(path)
        if held is None:
            continue   # a run that goes on
        try:
            kept = json.loads(held.read().decode('utf-8'))
        except (OSError, ValueError):
            kept = None
        _let_go(held)
        # A note is written whole before its client starts: one that cannot be read is a run's that started none.
        if isinstance(kept, dict) and not _unlisted(shared, common, kept):
            whole = False
            continue
        _remove(path)
    return whole


def _home() -> str:
    return _real(os.environ.get('USERPROFILE') or os.path.expanduser('~'))


def _data() -> str:
    from . import config
    return _real(str(config.get_data_dir().absolute()))


def plan(*, cwd: str, tmp: str, writable: tuple[str, ...] = (), shown: tuple[str, ...] = ()) -> _Plan:
    """What a run in ``cwd`` may write and read. Prepares the repository's folders for it, outside; what it prepared
    is undone when the plan is refused."""
    result = _Plan()
    try:
        _plan(result, cwd=cwd, tmp=tmp, writable=writable, shown=shown)
    except BaseException:
        result.end()
        raise
    return result


def _plan(result: _Plan, *, cwd: str, tmp: str, writable: tuple[str, ...], shown: tuple[str, ...]) -> None:
    for path in (cwd, tmp, *writable):
        if not os.path.isdir(path):
            raise Refused(f'{path} was not found')
    cwd, tmp = _real(cwd), _real(tmp)
    writable = tuple(_real(folder) for folder in writable)
    home, data = _home(), _data()
    result.read.append(home)
    _repository(result, cwd, tmp, (cwd, tmp, *writable))
    result.write += [cwd, tmp, *writable]
    result.read.append(os.path.join(tmp, '.tools'))
    names = {_key(name) for name in shown}
    hidden = [os.path.join(home, *name.split('/')) for name in HIDDEN if _key(name) not in names]
    temp = os.environ.get('TEMP') or os.environ.get('TMP')
    for place in [*hidden, data, *([_real(temp)] if temp else [])]:
        # A link is hidden by the place it leads to as well: a process security environment decides by the path
        # a process names.
        for path in dict.fromkeys([place, _real(place)] if os.path.lexists(place) else []):
            if not any(_key(path) == _key(folder) for folder in result.write):
                result.deny.append(path)
    for name in shown:
        path = os.path.join(home, *name.replace('\\', '/').split('/'))
        if os.path.lexists(path) and not _within(path, data):
            result.read.append(path)
    # A folder given writable is writable, though the plan would read it otherwise.
    written = {_key(path) for path in result.write}
    result.read = [path for path in result.read if _key(path) not in written]
    for path in [*result.write, *result.read]:
        if _within(path, data):
            raise Refused(f"{path} lies in Istaryo's data folder")
    # Git looks at every folder on the way to a lock it makes, from the drive down, and Windows lets a process look at
    # one only where it may list the folder it is in. Each folder on the way to one given here that the plan hides or
    # gives nothing of therefore shows its names, never what is in its files. The home folder's own way is open.
    for path in [*result.write, *result.read]:
        steps = []
        at = os.path.dirname(path)
        while at and os.path.dirname(at) != at and not _within(home, at):
            steps.append(at)
            at = os.path.dirname(at)
        for step in reversed(steps):
            if result.rule(step) in ('read', 'write', 'listed'):
                continue
            result.deny = [folder for folder in result.deny if _key(folder) != _key(step)]
            result.listed.append(step)


def _stripped(given: dict[str, str]) -> dict[str, str]:
    """``given`` without the variables that hold a credential or lead to a program that acts for whoever asks, with
    names Windows takes in any case written in capitals."""
    kept = {}
    for name, value in given.items():
        upper = name.upper()
        if any(word in upper for word in STRIPPED) or upper in STRIPPED_NAMES or upper.startswith(STRIPPED_PREFIXES):
            continue
        kept[upper if upper in ('PATH', 'TMP', 'TEMP', 'TMPDIR', 'GIT_CONFIG_PARAMETERS') else name] = value
    return kept


def environment(tmp: str, given: dict[str, str] | None = None) -> dict[str, str]:
    """A run's variables: without credentials or the variables Istaryo sets for itself (ADR 0450), its temp folder its
    own, git's own upkeep off, and Istaryo's stand-ins first on PATH."""
    from . import OWN_ENV
    own = {name.upper() for name in OWN_ENV}
    variables = {name: value for name, value in _stripped(dict(os.environ if given is None else given)).items()
                 if name.upper() not in own}
    variables.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    variables['PATH'] = os.pathsep.join(filter(None, [os.path.join(tmp, '.tools', 'bin'), variables.get('PATH', '')]))
    parameters = variables.get('GIT_CONFIG_PARAMETERS', '')
    variables['GIT_CONFIG_PARAMETERS'] = (parameters + ' ' if parameters else '') + "'maintenance.auto=false' 'gc.auto=0'"
    return variables


# ---------------------------------------------------------------------------------------------------------------------
# The environment's specification: a FlatBuffer with the file identifier PSEC

class _Table(dict):
    """Slot -> value. A str, a list of str, a _Table, _Struct, _U8 or _U64."""


class _Struct(bytes):
    pass


class _U8(int):
    pass


class _U64(int):
    pass


def _width(value) -> int:
    if isinstance(value, _Struct):
        return len(value)
    return 8 if isinstance(value, _U64) else 1 if isinstance(value, _U8) else 4


def encode(root: _Table, identifier: bytes = b'PSEC') -> bytes:
    """``root`` as a FlatBuffer, written front to back: every offset points forward."""
    out = bytearray(8)
    out[4:8] = identifier

    def pad(alignment: int) -> None:
        out.extend(b'\0' * (-len(out) % alignment))

    def point(at: int, target: int) -> None:
        struct.pack_into('<I', out, at, target - at)

    def put(value) -> int:
        if isinstance(value, str):
            raw = value.encode('utf-8')
            pad(4)
            at = len(out)
            out.extend(struct.pack('<I', len(raw)) + raw + b'\0')
            return at
        if isinstance(value, (list, tuple)):
            pad(4)
            at = len(out)
            out.extend(struct.pack('<I', len(value)) + b'\0' * 4 * len(value))
            for index, item in enumerate(value):
                point(at + 4 + 4 * index, put(item))
            return at
        slots = max(value) + 1 if value else 0
        layout, size = {}, 4
        for slot, item in sorted(value.items(), key=lambda pair: -_width(pair[1])):
            alignment = 2 if isinstance(item, _Struct) else _width(item)
            size += -size % alignment
            layout[slot] = size
            size += _width(item)
        size += -size % 4
        pad(2)
        vtable = len(out)
        out.extend(struct.pack('<HH', 4 + 2 * slots, size))
        out.extend(b''.join(struct.pack('<H', layout.get(slot, 0)) for slot in range(slots)))
        pad(8)
        at = len(out)
        out.extend(b'\0' * size)
        struct.pack_into('<i', out, at, at - vtable)
        later = []
        for slot, item in value.items():
            where = at + layout[slot]
            if isinstance(item, _Struct):
                out[where:where + len(item)] = item
            elif isinstance(item, _U64):
                struct.pack_into('<Q', out, where, item)
            elif isinstance(item, _U8):
                out[where] = item
            else:
                later.append((where, item))
        for where, item in later:
            point(where, put(item))
        return at

    point(0, put(root))
    return bytes(out)


def specification(write: list[str], read: list[str], deny: list[str], listed: list[str] = (), minor: int = SCHEMA[1]) -> bytes:
    """The environment: version, the internet as its one capability, none of the desktop, the files by path, and a
    network policy that lets it out and nothing in, the computer's own addresses included."""
    root = _Table({0: _Struct(struct.pack('<HH', SCHEMA[0], minor)), 1: 'internetClient', 3: _U64(UI_LIMITS),
                   7: _Table({1: _Table({0: _U8(1)})})})
    for slot, paths in ((4, write), (5, read), (6, deny), (8, listed)):
        if paths:
            root[slot] = list(dict.fromkeys(paths))
    return encode(root)


# ---------------------------------------------------------------------------------------------------------------------
# Windows

@lru_cache(maxsize=1)
def _api():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    try:
        pm = ctypes.WinDLL('processmodel.dll', winmode=0x800)   # LOAD_LIBRARY_SEARCH_SYSTEM32
        pm.CreateProcessSecurityEnvironment.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(w.HANDLE)]
        pm.CreateProcessSecurityEnvironment.restype = ctypes.c_long
        pm.QueryProcessSecurityEnvironmentSupport.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
        pm.QueryProcessSecurityEnvironmentSupport.restype = ctypes.c_long
        pm.IsProcessSecurityEnvironmentVersionSupported.argtypes = [w.DWORD, ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(w.DWORD)]
        pm.IsProcessSecurityEnvironmentVersionSupported.restype = ctypes.c_long
        pm.CloseProcessSecurityEnvironment.argtypes = [w.HANDLE]
        pm.CloseProcessSecurityEnvironment.restype = None
    except (OSError, AttributeError):
        pm = None
    signatures = {
        'InitializeProcThreadAttributeList': ([ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)], w.BOOL),
        'UpdateProcThreadAttribute': ([ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.c_void_p, ctypes.c_void_p], w.BOOL),
        'DeleteProcThreadAttributeList': ([ctypes.c_void_p], None),
        'CreateProcessW': ([w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p,
                            w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p], w.BOOL),
        'CreateJobObjectW': ([ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
        'SetInformationJobObject': ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        'AssignProcessToJobObject': ([w.HANDLE, w.HANDLE], w.BOOL),
        'TerminateJobObject': ([w.HANDLE, w.UINT], w.BOOL),
        'ResumeThread': ([w.HANDLE], w.DWORD),
        'TerminateProcess': ([w.HANDLE, w.UINT], w.BOOL),
        'WaitForSingleObject': ([w.HANDLE, w.DWORD], w.DWORD),
        'GetExitCodeProcess': ([w.HANDLE, ctypes.POINTER(w.DWORD)], w.BOOL),
        'CloseHandle': ([w.HANDLE], w.BOOL),
        'GetStdHandle': ([w.DWORD], w.HANDLE),
        'SetHandleInformation': ([w.HANDLE, w.DWORD, w.DWORD], w.BOOL),
        'CreateNamedPipeW': ([w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, ctypes.c_void_p], w.HANDLE),
        'CreateEventW': ([ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR], w.HANDLE),
        'SetEvent': ([w.HANDLE], w.BOOL),
        'LocalFree': ([ctypes.c_void_p], ctypes.c_void_p),
        'GetCurrentProcess': ([], w.HANDLE),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(k, name)
        function.argtypes, function.restype = arguments, result
    for name, arguments in {
        'OpenProcessToken': [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)],
        'GetTokenInformation': [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)],
        'ConvertSidToStringSidW': [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)],
        'ConvertStringSecurityDescriptorToSecurityDescriptorW': [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                                                ctypes.POINTER(w.DWORD)],
    }.items():
        function = getattr(a, name)
        function.argtypes, function.restype = arguments, w.BOOL
    return ctypes, w, k, a, pm


def _error(what: str) -> OSError:
    ctypes = _api()[0]
    code = ctypes.get_last_error()
    return OSError(f'{what}: {ctypes.FormatError(code).strip()} ({code})')


def unsupported() -> str | None:
    """Why this system has no such sandbox, or None where it has."""
    if sys.platform != 'win32':
        return 'this sandbox is for native Windows'
    ctypes, w, k, a, pm = _api()
    later = 'Windows 11 24H2 or 25H2 with the update of August 2026 or later has it'
    if pm is None:
        return f'this Windows has no process security environments: {later}'
    flags, available, minor = ctypes.c_uint64(), ctypes.c_ubyte(), w.DWORD()
    if pm.QueryProcessSecurityEnvironmentSupport(ctypes.byref(flags)) < 0 or flags.value & 0x5 != 0x5:
        return f'this Windows cannot hide files or show only their names in a process security environment: {later}'
    if (pm.IsProcessSecurityEnvironmentVersionSupported(SCHEMA[0], ctypes.byref(available), ctypes.byref(minor)) < 0
            or not available.value or minor.value < SCHEMA[1]):
        return f'this Windows takes another version of process security environments: {later}'
    return None


def _sid(token_class: int, process) -> str:
    """A SID of ``process``'s token as text: its user (1), or its AppContainer (31)."""
    ctypes, w, k, a, _ = _api()
    token = w.HANDLE()
    if not a.OpenProcessToken(process, 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        raise _error('its token could not be read')
    try:
        size = w.DWORD()
        a.GetTokenInformation(token, token_class, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(max(size.value, 16))
        if not a.GetTokenInformation(token, token_class, buffer, size, ctypes.byref(size)):
            raise _error('its token could not be read')
        pointer = ctypes.c_void_p.from_buffer(buffer).value
        if not pointer:
            raise OSError('it runs in no container')
        text = w.LPWSTR()
        if not a.ConvertSidToStringSidW(pointer, ctypes.byref(text)):
            raise _error('its SID could not be read')
        try:
            return text.value
        finally:
            k.LocalFree(text)
    finally:
        k.CloseHandle(token)


class _Bridge:
    """Istaryo's server outside, one per connection, reached over a named pipe that only the run's container and the
    person may open. One server is started before each connection and answers a ping first, as on Linux."""

    def __init__(self, server: dict, cwd: str, log: str, env: dict[str, str]) -> None:
        self.name = rf'\\.\pipe\{NAME}-{secrets.token_hex(16)}'
        self.server, self.cwd, self.log, self.env = server, cwd, log, env
        self.descriptor = None
        self.servers: list[subprocess.Popen] = []
        self.ready: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.connected = 0
        self.stopped = False
        ctypes, w, k, _, _ = _api()
        self.stop_event = k.CreateEventW(None, True, False, None)

    def start(self, container: str) -> None:
        """Make the pipe for ``container``'s SID and the first server; raise Refused when that server does not
        answer."""
        ctypes, w, k, a, _ = _api()
        person = _sid(1, k.GetCurrentProcess())
        # The person and the container both: an AppContainer's access is checked against both. Low integrity, which is
        # the container's: a pipe of the person's own integrity could not be written from inside.
        text = f'D:P(A;;GA;;;SY)(A;;GA;;;{person})(A;;GRGW;;;{container})S:(ML;;NW;;;LW)'
        descriptor = ctypes.c_void_p()
        if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(descriptor), None):
            raise _error('the pipe to its tools could not be described')
        self.descriptor = descriptor

        class Attributes(ctypes.Structure):
            _fields_ = [('length', w.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', w.BOOL)]
        self.attributes = Attributes(ctypes.sizeof(Attributes), descriptor.value, False)
        first = self._instance(first=True)
        self.ready = self._launch()
        if self.ready is None:
            k.CloseHandle(first)
            said = ''
            try:
                with open(self.log, encoding='utf-8', errors='replace') as file:
                    said = (file.read().strip().splitlines() or [''])[-1][:200]
            except OSError:
                pass
            raise Refused(f"Istaryo's tools did not start: {said or 'their server did not answer'}")
        threading.Thread(target=self._accept, args=(first,), daemon=True).start()

    def _instance(self, first: bool = False) -> int:
        ctypes, w, k, _, _ = _api()
        # PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED [| FILE_FLAG_FIRST_PIPE_INSTANCE], PIPE_REJECT_REMOTE_CLIENTS
        handle = k.CreateNamedPipeW(self.name, 0x3 | 0x40000000 | (0x80000 if first else 0), 0x8, 255, 65536, 65536, 0,
                                    ctypes.byref(self.attributes))
        if handle in (None, 0, w.HANDLE(-1).value):
            raise _error('the pipe to its tools could not be made')
        return handle

    def _launch(self) -> subprocess.Popen | None:
        """A server that has answered a ping, or None."""
        try:
            with open(self.log, 'ab') as log:
                process = subprocess.Popen(self.server['argv'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                           cwd=self.cwd, env={**self.env, **self.server.get('env', {})},
                                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as error:
            try:
                with open(self.log, 'a', encoding='utf-8') as log:
                    log.write(f'{error}\n')
            except OSError:
                pass
            return None
        with self.lock:
            self.servers.append(process)
        answer: list[bytes] = []
        reader = threading.Thread(target=lambda: answer.append(process.stdout.readline()), daemon=True)
        try:
            process.stdin.write(b'{"jsonrpc":"2.0","id":"istaryo-ready","method":"ping"}\n')
            process.stdin.flush()
        except OSError:
            pass
        reader.start()
        reader.join(STARTING)
        if not answer or b'istaryo-ready' not in answer[0] or self.stopped:
            process.kill()
            return None
        return process

    def _accept(self, pipe: int) -> None:
        import _winapi
        while not self.stopped:
            try:
                overlapped = _winapi.ConnectNamedPipe(pipe, overlapped=True)
                woken = _winapi.WaitForMultipleObjects([overlapped.event, self.stop_event], False, _winapi.INFINITE)
                if woken != _winapi.WAIT_OBJECT_0:
                    overlapped.cancel()
                    break
                overlapped.GetOverlappedResult(True)
                after = self._instance()
            except OSError:
                break
            threading.Thread(target=self._serve, args=(pipe,), daemon=True).start()
            pipe = after
        try:
            _winapi.CloseHandle(pipe)
        except OSError:
            pass

    def _serve(self, pipe: int) -> None:
        """Join one connection to the server that waits, or a new one, and have the next one wait. A run holds
        CONNECTIONS at most, each with a server of its own."""
        import _winapi
        with self.lock:
            full = self.connected >= CONNECTIONS
            if not full:
                self.connected += 1
        if full:
            _winapi.CloseHandle(pipe)
            return
        try:
            self._join(pipe)
        finally:
            with self.lock:
                self.connected -= 1

    def _join(self, pipe: int) -> None:
        import _winapi
        with self.lock:
            server, self.ready = self.ready, None
        if server is None or server.poll() is not None:
            server = self._launch()
        if not self.stopped:
            threading.Thread(target=self._prepare, daemon=True).start()
        if server is None:
            _winapi.CloseHandle(pipe)
        else:
            self._relay(pipe, server)

    def _prepare(self) -> None:
        server = self._launch()
        with self.lock:
            if self.ready is None and not self.stopped:
                self.ready, server = server, None
        if server is not None:
            server.kill()

    def _relay(self, pipe: int, server: subprocess.Popen) -> None:
        import _winapi

        def down() -> None:   # the client's requests to the server, in frames until one of length 0
            waiting = bytearray()
            try:
                while True:
                    overlapped, _ = _winapi.ReadFile(pipe, 65536, overlapped=True)
                    _, error = overlapped.GetOverlappedResult(True)
                    if error not in (0, _winapi.ERROR_MORE_DATA):
                        break
                    waiting += overlapped.getbuffer()
                    while len(waiting) >= 4:
                        size = struct.unpack_from('<I', waiting)[0]
                        if size == 0 or size > FRAME:
                            raise EOFError   # its end, or more than a client sends: the connection ends
                        if len(waiting) < 4 + size:
                            break
                        server.stdin.write(waiting[4:4 + size])
                        server.stdin.flush()
                        del waiting[:4 + size]
            except (OSError, EOFError):
                pass
            try:
                server.stdin.close()
            except OSError:
                pass

        threading.Thread(target=down, daemon=True).start()
        try:
            while data := server.stdout.read1(65536):
                overlapped, _ = _winapi.WriteFile(pipe, data, overlapped=True)
                overlapped.GetOverlappedResult(True)
        except (OSError, ValueError):
            pass
        server.kill()
        try:
            _winapi.CloseHandle(pipe)
        except OSError:
            pass

    def stop(self) -> None:
        self.stopped = True
        ctypes, w, k, _, _ = _api()
        k.SetEvent(self.stop_event)
        with self.lock:
            servers = list(self.servers)
        for process in servers:
            try:
                process.kill()
            except OSError:
                pass


def _tools(tmp: str, pipe: str) -> str:
    """The run's own read-only folder: the script that joins the client to Istaryo's tools, and the stand-ins."""
    tools = os.path.join(tmp, '.tools')
    _remove(tools)
    os.mkdir(tools)
    os.mkdir(os.path.join(tools, 'bin'))
    _anew(os.path.join(tools, 'connect.py'), CONNECT % pipe if pipe else 'import sys\nsys.exit("istaryo-sandbox: no tools")\n')
    _anew(os.path.join(tools, 'bin', 'taskkill.py'), TASKKILL)
    _anew(os.path.join(tools, 'bin', 'taskkill.cmd'), f'@"{python()}" -I -S "%~dp0taskkill.py" %*\r\n')
    return tools


def _signed(code: int) -> int:
    """An exit code as the process ends with it, such as 0xC0000142, which Python's exit takes only as a signed one."""
    return code - (1 << 32) if code >= 1 << 31 else code


def _start(argv: list[str], *, cwd: str, env: dict[str, str], spec: bytes, suspended=None) -> int:
    """Run ``argv`` in a new environment of ``spec`` with this process's standard handles, in a job that ends every
    process of the run with it, and return its exit code. ``suspended(process)`` runs before it starts."""
    ctypes, w, k, a, pm = _api()
    import msvcrt
    environment_handle = w.HANDLE()
    result = pm.CreateProcessSecurityEnvironment(spec, len(spec), 0, ctypes.byref(environment_handle))
    if result < 0:
        raise OSError(f'the process security environment could not be made ({result & 0xffffffff:#010x})')
    nul = None
    job = process = thread = None
    try:
        handles = []
        for number in (-10, -11, -12):
            handle = k.GetStdHandle(number & 0xffffffff)
            if handle in (None, 0, w.HANDLE(-1).value):
                if nul is None:
                    nul = open(os.devnull, 'r+b')
                handle = msvcrt.get_osfhandle(nul.fileno())
            k.SetHandleInformation(handle, 1, 1)
            handles.append(handle)
        unique = list(dict.fromkeys(handles))
        size = ctypes.c_size_t()
        k.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not k.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)):
            raise _error('the process could not be described')
        listed = (w.HANDLE * len(unique))(*unique)
        try:
            if not (k.UpdateProcThreadAttribute(attributes, 0, 0x20023, ctypes.byref(environment_handle),
                                                ctypes.sizeof(w.HANDLE), None, None)
                    and k.UpdateProcThreadAttribute(attributes, 0, 0x20002, listed, ctypes.sizeof(listed), None, None)):
                raise _error('the process could not be described')

            class Startup(ctypes.Structure):
                _fields_ = ([('cb', w.DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR), ('title', w.LPWSTR)]
                            + [(field, w.DWORD) for field in ('x', 'y', 'xs', 'ys', 'xc', 'yc', 'fill', 'flags')]
                            + [('show', w.WORD), ('cb2', w.WORD), ('reserved2', ctypes.c_void_p),
                               ('stdin', w.HANDLE), ('stdout', w.HANDLE), ('stderr', w.HANDLE)])

            class Extended(ctypes.Structure):
                _fields_ = [('startup', Startup), ('attributes', ctypes.c_void_p)]

            class Information(ctypes.Structure):
                _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]

            startup = Extended()
            startup.startup.cb = ctypes.sizeof(Extended)
            startup.startup.flags = 0x100   # STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = handles
            startup.attributes = ctypes.addressof(attributes)
            names = sorted(env, key=str.upper)
            block = ctypes.create_unicode_buffer('\0'.join(f'{name}={env[name]}' for name in names) + '\0\0')
            program = shutil.which(argv[0], path=env.get('PATH')) or argv[0]
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline([program, *argv[1:]]))
            information = Information()
            # CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW
            if not k.CreateProcessW(None, line, None, None, True, 0x4 | 0x400 | 0x80000 | 0x08000000, block, cwd,
                                    ctypes.byref(startup), ctypes.byref(information)):
                raise _error(f'{argv[0]} could not be started')
            process, thread = information.process, information.thread
        finally:
            k.DeleteProcThreadAttributeList(attributes)
        job = k.CreateJobObjectW(None, None)
        limits = (ctypes.c_byte * 144)()
        struct.pack_into('<I', limits, 16, 0x2000)   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not (job and k.SetInformationJobObject(job, 9, limits, ctypes.sizeof(limits))
                and k.AssignProcessToJobObject(job, process)):
            k.TerminateProcess(process, 1)
            raise _error('the process could not be held in a job')
        if suspended is not None:
            try:
                suspended(process)
            except BaseException:
                k.TerminateProcess(process, 1)
                raise
        k.ResumeThread(thread)
        k.WaitForSingleObject(process, 0xFFFFFFFF)
        code = w.DWORD()
        k.GetExitCodeProcess(process, ctypes.byref(code))
        return code.value
    finally:
        if job:
            k.TerminateJobObject(job, 1)   # what the client left running ends with it, as in a pid namespace on Linux
        for handle in (thread, process, job):
            if handle:
                k.CloseHandle(handle)
        pm.CloseProcessSecurityEnvironment(environment_handle)
        if nul is not None:
            nul.close()


def main(args: list[str]) -> int:
    """The launcher: ``NAME SETTINGS COMMAND...`` runs COMMAND confined and ends with its exit code."""
    if len(args) < 3 or args[0] != NAME:
        print(f'{NAME}: no command was given', file=sys.stderr)
        return FAILED
    try:
        settings = json.loads(args[1])
        argv = args[2:]
        if why := unsupported():
            raise Refused(why)
        run = plan(cwd=settings['cwd'], tmp=settings['tmp'], writable=tuple(settings.get('writable') or ()),
                   shown=tuple(settings.get('shown') or ()))
    except Refused as why:
        print(f'{NAME}: {why}', file=sys.stderr)
        return FAILED
    except (OSError, ValueError, KeyError) as error:
        print(f'{NAME}: {error}', file=sys.stderr)
        return FAILED
    tmp = _real(settings['tmp'])
    variables = environment(tmp)
    bridge = None
    try:
        server = settings.get('server')
        if server:
            # The server works outside, with the launcher's variables less the credentials, and none of the run's folders.
            bridge = _Bridge(server, _real(settings['cwd']), os.path.join(tmp, '.tools', 'server.log'), _stripped(dict(os.environ)))
        _tools(tmp, bridge.name if bridge else '')
        spec = specification(run.write, run.read, run.deny, run.listed)
        ready = (lambda process: bridge.start(_sid(31, process))) if bridge else None
        code = _start(argv, cwd=_real(settings['cwd']), env=variables, spec=spec, suspended=ready)
    except Refused as why:
        print(f'{NAME}: {why}', file=sys.stderr)
        return FAILED
    except OSError as error:
        print(f'{NAME}: {error}', file=sys.stderr)
        return FAILED
    finally:
        if bridge is not None:
            bridge.stop()
        for problem in run.end():
            print(f'{NAME}: {problem}', file=sys.stderr)
    return _signed(code)


def check(call, *, home: str, cwd: str, tmp: str, git_dir: str = '', shown: tuple[str, ...] = ()) -> str | None:
    """Why the sandbox does not hold for a client started in ``cwd`` with the temp folder ``tmp``, or None when it
    does. ``call(argv)`` runs a command and returns (exit code, output)."""
    if why := unsupported():
        return f"Istaryo's sandbox cannot run here: {why}"
    # A write refused inside proves nothing about a folder that is not there.
    if git_dir and not os.path.isdir(git_dir):
        return f"Istaryo's sandbox could not be checked: {git_dir} is not a folder"
    canary = os.path.join(home, CANARY + secrets.token_hex(6))
    # A refusal inside proves nothing where nobody may write.
    try:
        os.close(os.open(canary, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
        os.remove(canary)
    except OSError:
        return "Istaryo's sandbox does not hold here: the test file could not be made outside"
    listeners, addresses = [], []
    try:
        # Both loopback addresses, each where this computer has it.
        for family, host in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
            try:
                listener = socket.socket(family)
            except OSError:
                continue
            listeners.append(listener)
            try:
                listener.bind((host, 0))
                listener.listen(1)
            except OSError:
                continue
            addresses.append(f'{host}:{listener.getsockname()[1]}')
        if not addresses:
            return "Istaryo's sandbox could not be checked: no loopback address could be listened on"
        inside = wrap([python(), '-I', '-S', '-c', INSIDE, canary, git_dir, _data(), *addresses], cwd=cwd, tmp=tmp, shown=shown)
        try:
            code, output = call(inside)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            return f"Istaryo's sandbox could not be checked: {error}"
    finally:
        for listener in listeners:
            listener.close()
    if os.path.lexists(canary):
        try:
            os.remove(canary)
        except OSError:
            pass
        return "Istaryo's sandbox does not hold here: the home folder can be written"
    lines = [line.strip() for line in str(output).splitlines() if line.strip()]
    found = [line for line in lines if line.startswith(('open: ', 'closed: '))]
    if found:
        return f"Istaryo's sandbox does not hold here: {'; '.join(line.split(': ', 1)[1] for line in found)}"
    if code == 0 and lines and lines[-1] == 'held':
        return None
    said = next((line[len(NAME) + 2:] for line in lines if line.startswith(NAME + ': ')), '')
    return f"Istaryo's sandbox cannot run here: {said or ' '.join(lines)[:200] or f'it ended with {code}'}"


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
