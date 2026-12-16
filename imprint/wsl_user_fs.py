"""Filesystem access to a WSL profile as its registered Linux user (ADR 0301).

A Windows UNC path into a distribution runs as that distribution's default
user. A registration that names another user (``imprint wsl setup --user``)
needs that user's rights: a private home is unreachable through UNC, and
files written as the default user may not be editable by the registered
one. The registry keeps ``\\wsl.localhost`` paths as folder identities and
performs every read and write for a named user inside the distribution as
that user, the same way ``imprint wsl`` and learn already do.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .wsl_paths import valid_distribution, windows_to_linux

# One Python process inside the distribution runs the op the registry needs.
# Stdin is the request; stdout is the JSON result. Paths in the request are
# Linux paths under the profile's home. File bodies travel as base64 so a
# non-UTF-8 file cannot crash the helper; the caller does the text check.
_HELPER = r"""
import base64, json, os, shutil, sys
from pathlib import Path
req = json.load(sys.stdin)
op, path = req['op'], Path(req['path'])
out = {}
try:
    if op == 'read_bytes':
        out['data'] = base64.b64encode(path.read_bytes()).decode('ascii')
    elif op == 'write_bytes':
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name('.' + path.name + '.imprint-tmp')
        temporary.write_bytes(base64.b64decode(req['data']))
        os.replace(temporary, path)
    elif op == 'is_file':
        out['value'] = path.is_file()
    elif op == 'is_dir':
        out['value'] = path.is_dir()
    elif op == 'mkdir':
        path.mkdir(parents=True, exist_ok=True)
    elif op == 'unlink':
        path.unlink(missing_ok=True)
    elif op == 'rmtree':
        if path.is_dir():
            shutil.rmtree(path)
    elif op == 'listdir':
        out['names'] = sorted(p.name for p in path.iterdir()) if path.is_dir() else []
    elif op == 'walk_files':
        files = []
        if path.is_dir():
            for file in sorted(path.rglob('*')):
                if file.is_file():
                    files.append(file.relative_to(path).as_posix())
        out['files'] = files
    elif op == 'mtime':
        out['value'] = path.stat().st_mtime if path.exists() else None
    elif op == 'rmdir_empty':
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    else:
        raise ValueError(f'unknown op {op!r}')
except (OSError, ValueError) as error:
    out['error'] = str(error)
print(json.dumps(out), end='')
"""


def linux_path(folder: str) -> str | None:
    """The Linux path of a ``\\wsl.localhost`` folder; None when it is not one."""
    located = windows_to_linux(folder)
    return located[1] if located else None


def run(distribution: str, user: str, request: dict) -> dict:
    """Run one filesystem request as ``user`` in ``distribution``.

    On a Windows runtime this is ``wsl.exe --user``. Elsewhere (tests) a
    caller patches this, or ``local_roots`` maps the distribution to a
    directory that stands in for its filesystem.
    """
    if not valid_distribution(distribution):
        raise ValueError(f'invalid WSL distribution: {distribution!r}')
    if sys.platform == 'win32':
        return _run_wsl(distribution, user, request)
    return _run_local(distribution, user, request)


# Tests point a distribution at a local tree that mirrors its Linux paths.
local_roots: dict[str, Path] = {}


def _run_local(distribution: str, user: str, request: dict) -> dict:
    """Apply the helper against ``local_roots[distribution]`` (tests)."""
    del user  # Identity is asserted by callers; the tree is already the user's.
    root = local_roots.get(distribution)
    if root is None:
        raise RuntimeError(f'no local WSL root for {distribution}: patch wsl_user_fs.run in tests')
    linux = request['path']
    if not isinstance(linux, str) or not linux.startswith('/'):
        raise ValueError(f'WSL path must be absolute: {linux!r}')
    mapped = root.joinpath(*Path(linux).parts[1:])  # drop the leading /
    local_req = {**request, 'path': str(mapped)}
    return _apply_helper(local_req)


def _helper_failure(distribution: str, user: str, done: subprocess.CompletedProcess) -> OSError:
    """The OSError apply and found catch when the helper process fails."""
    detail = (done.stderr or done.stdout).decode('utf-8', 'replace').strip()
    who = user or 'default'
    return OSError(detail or f'filesystem op failed in {distribution} as {who}')


def _run_wsl(distribution: str, user: str, request: dict) -> dict:
    args = ['wsl.exe', '--distribution', distribution]
    if user:
        args.extend(['--user', user])
    args.extend(['--exec', 'python3', '-I', '-c', _HELPER])
    options = {'env': {**os.environ, 'WSL_UTF8': '1'}, 'creationflags': subprocess.CREATE_NO_WINDOW}
    try:
        done = subprocess.run(args, input=json.dumps(request).encode('utf-8'), capture_output=True,
                              timeout=30, check=False, **options)
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError(f'wsl.exe could not run in {distribution}: {error}') from None
    if done.returncode:
        raise _helper_failure(distribution, user, done)
    try:
        return json.loads(done.stdout.decode('utf-8'))
    except ValueError as error:
        raise OSError(f'invalid filesystem reply from {distribution}') from error


def run_helper(request: dict) -> dict:
    """Run the real ``_HELPER`` in this process's Python (tests for the WSL path)."""
    done = subprocess.run([sys.executable, '-I', '-c', _HELPER], input=json.dumps(request).encode('utf-8'),
                          capture_output=True, timeout=30, check=False)
    if done.returncode:
        raise _helper_failure('test', '', done)
    try:
        return json.loads(done.stdout.decode('utf-8'))
    except ValueError as error:
        raise OSError('invalid filesystem reply from helper') from error


def _apply_helper(request: dict) -> dict:
    """The helper's ops against a real local path (shared by tests)."""
    path = Path(request['path'])
    op = request['op']
    out: dict = {}
    try:
        if op == 'read_bytes':
            out['data'] = base64.b64encode(path.read_bytes()).decode('ascii')
        elif op == 'write_bytes':
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name('.' + path.name + '.imprint-tmp')
            temporary.write_bytes(base64.b64decode(request['data']))
            os.replace(temporary, path)
        elif op == 'is_file':
            out['value'] = path.is_file()
        elif op == 'is_dir':
            out['value'] = path.is_dir()
        elif op == 'mkdir':
            path.mkdir(parents=True, exist_ok=True)
        elif op == 'unlink':
            path.unlink(missing_ok=True)
        elif op == 'rmtree':
            if path.is_dir():
                shutil.rmtree(path)
        elif op == 'listdir':
            out['names'] = sorted(p.name for p in path.iterdir()) if path.is_dir() else []
        elif op == 'walk_files':
            files = []
            if path.is_dir():
                for file in sorted(path.rglob('*')):
                    if file.is_file():
                        files.append(file.relative_to(path).as_posix())
            out['files'] = files
        elif op == 'mtime':
            out['value'] = path.stat().st_mtime if path.exists() else None
        elif op == 'rmdir_empty':
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        else:
            raise ValueError(f'unknown op {op!r}')
    except (OSError, ValueError) as error:
        out['error'] = str(error)
    return out


def _result(payload: dict):
    if 'error' in payload:
        raise OSError(payload['error'])
    return payload


class UserFS:
    """Folder operations for one WSL profile folder as its registered user."""

    def __init__(self, distribution: str, user: str, folder: str):
        self.distribution = distribution
        self.user = user
        linux = linux_path(folder)
        if linux is None:
            raise ValueError(f'{folder} is not a \\\\wsl.localhost path')
        self.root = linux
        self.folder = folder

    def _linux(self, path: Path | str) -> str:
        path = str(path)
        located = windows_to_linux(path)
        if located and located[0].lower() == self.distribution.lower():
            return located[1]
        # place() builds Path(folder)/name; on Linux that keeps the UNC string.
        folder = self.folder.rstrip('\\/')
        if path.replace('/', '\\').lower().startswith(folder.replace('/', '\\').lower()):
            rest = path[len(folder):].lstrip('\\/')
            return self.root if not rest else self.root + '/' + rest.replace('\\', '/')
        raise ValueError(f'{path} is outside WSL folder {self.folder}')

    def _call(self, op: str, path: Path | str, **extra) -> dict:
        return _result(run(self.distribution, self.user, {'op': op, 'path': self._linux(path), **extra}))

    def read_bytes(self, path: Path | str) -> bytes:
        return base64.b64decode(self._call('read_bytes', path)['data'])

    def write_bytes(self, path: Path | str, data: bytes) -> None:
        self._call('write_bytes', path, data=base64.b64encode(data).decode('ascii'))

    def is_file(self, path: Path | str) -> bool:
        return bool(self._call('is_file', path)['value'])

    def is_dir(self, path: Path | str) -> bool:
        return bool(self._call('is_dir', path)['value'])

    def mkdir(self, path: Path | str) -> None:
        self._call('mkdir', path)

    def unlink(self, path: Path | str) -> None:
        self._call('unlink', path)

    def rmtree(self, path: Path | str) -> None:
        self._call('rmtree', path)

    def listdir(self, path: Path | str) -> list[str]:
        return list(self._call('listdir', path).get('names') or [])

    def walk_files(self, path: Path | str) -> list[str]:
        return list(self._call('walk_files', path).get('files') or [])

    def mtime(self, path: Path | str) -> float | None:
        return self._call('mtime', path).get('value')

    def rmdir_empty(self, path: Path | str) -> None:
        self._call('rmdir_empty', path)
