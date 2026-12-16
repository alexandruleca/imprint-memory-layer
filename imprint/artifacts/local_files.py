"""Reads the files a publish names by path, each exactly the file that was
checked (ADRs 0410, 0453).

A session may change its folders while the server works. A path that was
checked and is then opened by its name can lead somewhere else by that time:
one folder on the way has become a link. So each path is resolved and
checked once, and the resolved path is opened through no link at all.

This file uses the standard library alone and keeps to Python 3.8: for
folders in a WSL distribution the Windows runtime runs its text inside that
distribution (``files._read_inside``).
"""

from __future__ import annotations

import base64
import errno
import fnmatch
import os
import stat
import sys
from pathlib import Path


# Files a path may never name, by their name: keys, certificates, password
# stores and environment files.
SECRET_NAMES = ('.env', '.env.*', '*.env', '*.pem', '*.key', '*.p12', '*.pfx', '*.jks', '*.keystore',
                '*.kdbx', 'id_rsa*', 'id_dsa*', 'id_ecdsa*', 'id_ed25519*', 'credentials', 'credentials.*',
                '*.ovpn', '.netrc', '.npmrc', '.pypirc', '.git-credentials')


def read(files, roots, file_limit, total_limit):
    """The bytes of each of ``files``, pairs of the name to say in a message
    and the path, or ValueError: each must be a regular file inside one of
    ``roots``, in no hidden folder, and not named like a secret. The roots
    are the resolved paths they had when the session started."""
    bases = [base for base in map(_base, roots) if base is not None]
    found, total = [], 0
    for name, path in files:
        target = _checked(name, path, bases)
        try:
            handle = _open(target)
        except PermissionError as error:
            raise ValueError(f'{name} cannot be read ({error.strerror or error})') from None
        except OSError:
            raise ValueError(f'{name} changed while Istaryo was reading it, so nothing was read; '
                             'publish it again') from None
        found.append(_content(handle, name, file_limit))
        total += len(found[-1])
        if total > total_limit:
            raise ValueError(f'The files given by path hold more than {total_limit:,} bytes, '
                             'the most a Version may hold')
    return found


def answer(request):
    """``read`` for a request that came as JSON from another process."""
    try:
        found = read(request['files'], request['roots'], request['file_limit'], request['total_limit'])
    except ValueError as error:
        return {'refused': str(error)}
    return {'files': [base64.b64encode(data).decode('ascii') for data in found]}


def _base(root):
    """A root as a folder; None when it is missing, too wide, or its path now
    leads elsewhere: a session that may write around a root can put a link
    in its place."""
    base = Path(root)
    try:
        if base.resolve(strict=True) != base:
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return None if too_wide(base) else base


def _checked(name, path, bases):
    """The resolved path of a file a publish may read."""
    try:
        target = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError(f'{name}: no such file ({error})') from None
    for base in bases:
        try:
            relative = target.relative_to(base)
        except ValueError:
            continue
        if any(part.startswith('.') for part in relative.parts):
            raise ValueError(f'{name} is inside a hidden folder or is a hidden file; publish it from elsewhere')
        if any(fnmatch.fnmatchcase(target.name.lower(), pattern) for pattern in SECRET_NAMES):
            raise ValueError(f'{name} is named like a file that holds secrets; it cannot be published')
        if not os.path.isfile(target):
            raise ValueError(f'{name} is not a file')
        return target
    raise ValueError(f'{name} is outside this session\'s project folder and the temp folder')


def too_wide(root):
    """A filesystem or drive root, a home folder or one holding the home
    folder: a session started there (a desktop app starts servers in /)
    would open every file of the person's to a publish. The usual home
    layouts count too, so a WSL distribution's home reached as a
    \\\\wsl.localhost path is one."""
    parts = [part.lower() for part in root.relative_to(root.anchor).parts]
    if not parts or parts == ['root'] or (parts[0] in ('home', 'users') and len(parts) <= 2):
        return True
    try:
        Path.home().resolve().relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return False
    return True


def _open(target):
    """A descriptor of the file at exactly the resolved path ``target``;
    OSError when any part of that path has become a link."""
    # O_NONBLOCK: a pipe put in the file's place must not hold the server.
    reading = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOCTTY', 0) | getattr(os, 'O_BINARY', 0)
    if os.name == 'nt':
        handle = os.open(target, reading)
        try:
            if not _is_opened_from(handle, target):
                raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(target))
        except BaseException:
            os.close(handle)
            raise
        return handle
    if hasattr(os, 'O_NOFOLLOW_ANY'):  # macOS: the system refuses a link anywhere on the path
        return os.open(target, reading | os.O_NOFOLLOW_ANY)
    entering = os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, 'O_PATH', os.O_RDONLY)
    folder = os.open(target.anchor, entering)
    try:
        for part in target.parts[1:-1]:
            inner = os.open(part, entering, dir_fd=folder)
            os.close(folder)
            folder = inner
        return os.open(target.name, reading | os.O_NOFOLLOW, dir_fd=folder)
    finally:
        os.close(folder)


def _is_opened_from(handle, target):
    """Whether an open file on Windows is the one at ``target``. Windows says
    where an open file really is, except on a WSL distribution's share
    (``9P``): there it repeats the path it was asked for, whichever file the
    distribution opened (ADR 0453)."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.GetVolumeInformationByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
                                                     wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
                                                     wintypes.LPWSTR, wintypes.DWORD]
    opened = wintypes.HANDLE(msvcrt.get_osfhandle(handle))
    system = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeInformationByHandleW(opened, None, 0, None, None, None, system, len(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    if system.value.upper() == '9P':
        return False
    path = ctypes.create_unicode_buffer(32768)
    if not kernel.GetFinalPathNameByHandleW(opened, path, len(path), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return _plain(path.value) == _plain(str(target))


def _on_windows_drive(device):
    """Whether a device number on Linux is a Windows drive in WSL. Windows
    opens what is named inside an open folder by that folder's path, so it
    follows a junction that took the folder's place since (ADR 0453)."""
    if 'microsoft' not in os.uname().release.lower():
        return False
    number = f'{os.major(device)}:{os.minor(device)}'
    with open('/proc/self/mountinfo', encoding='utf-8', errors='replace') as mounts:
        return any(fields[2] == number and fields[fields.index('-') + 1] in ('9p', 'drvfs', 'virtiofs')
                   for fields in map(str.split, mounts))


def _plain(path):
    """A Windows path without the prefix that marks it as a full one."""
    if path.startswith('\\\\?\\UNC\\'):
        return '\\\\' + path[8:]
    return path[4:] if path.startswith('\\\\?\\') else path


def _content(handle, name, limit):
    """An open file's bytes, at most ``limit``; closes it."""
    try:
        opened = os.fstat(handle)
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError(f'{name} is not a file')
        if sys.platform.startswith('linux') and _on_windows_drive(opened.st_dev):
            raise ValueError(f'{name} is on a Windows drive, where Istaryo inside WSL cannot tell which file it '
                             'opened; copy it to /tmp and publish that')
        with os.fdopen(handle, 'rb', closefd=False) as file:
            data = file.read(limit + 1)
    except OSError as error:
        raise ValueError(f'{name} cannot be read ({error.strerror or error})') from None
    finally:
        os.close(handle)
    if len(data) > limit:
        raise ValueError(f'{name} holds more than {limit:,} bytes, the most a file may hold')
    return data
