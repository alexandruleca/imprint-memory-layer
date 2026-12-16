"""Process liveness without Windows' destructive os.kill(pid, 0) behavior."""
from __future__ import annotations

import os
import sys
from typing import Iterable


def alive(pids: Iterable[int | None]) -> set[int]:
    """Those of ``pids`` that are running. Windows is asked once which
    processes there are, and then only about those: each question takes three
    calls, and a caller's list can hold a thousand that ended long ago."""
    wanted = {pid for pid in pids if isinstance(pid, int) and pid > 0}
    if os.name == 'nt' and len(wanted) > 1:
        existing = _windows_pids()
        wanted = wanted if existing is None else wanted & existing
    return {pid for pid in wanted if is_alive(pid)}


def _windows_pids() -> set[int] | None:
    """Every process id on this computer, or None when Windows does not say."""
    import ctypes
    from ctypes import wintypes
    listed = ctypes.WinDLL('psapi').EnumProcesses
    listed.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    listed.restype = wintypes.BOOL
    room = 4096
    while True:
        found, used = (wintypes.DWORD * room)(), wintypes.DWORD()
        if not listed(found, ctypes.sizeof(found), ctypes.byref(used)):
            return None
        count = used.value // ctypes.sizeof(wintypes.DWORD)
        if count < room:  # a full array may have left some out
            return set(found[:count])
        room *= 2


def ancestors(limit: int = 6) -> list[int]:
    """The processes this one was started by, the nearest first, as its
    client's system numbers them: inside a WSL distribution those above the
    launcher that the bridge names (``IMPRINT_CLIENT_PID``), read from
    Windows. Empty or short where the system does not say."""
    proc, named = os.environ.get('IMPRINT_CLIENT_PROC'), os.environ.get('IMPRINT_CLIENT_PID', '')
    if proc and named.isdigit():
        pid, above = int(named), lambda pid: _proc_parent(proc, pid)
    elif sys.platform == 'win32':
        parents = _windows_parents()
        pid, above = parents.get(os.getpid(), 0), lambda pid: parents.get(pid, 0)
    else:
        pid, above = os.getppid(), (lambda pid: _proc_parent('/proc', pid)) if sys.platform.startswith('linux') else _ps_parent
    found: list[int] = []
    while pid > 1 and pid not in found and len(found) < limit:
        found.append(pid)
        pid = above(pid)
    return found


def _proc_parent(proc: str, pid: int) -> int:
    try:
        with open(os.path.join(proc, str(pid), 'stat'), encoding='utf-8', errors='replace') as stat:
            return int(stat.read().rsplit(')', 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _ps_parent(pid: int) -> int:
    import subprocess
    try:
        return int(subprocess.run(['ps', '-o', 'ppid=', '-p', str(pid)], capture_output=True, text=True, encoding='utf-8',
                                  errors='replace', timeout=2).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def _windows_parents() -> dict[int, int]:
    """Each process's parent, from one snapshot; empty when Windows does not say."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG), ('dwFlags', wintypes.DWORD),
                    ('szExeFile', wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for walk in (kernel.Process32FirstW, kernel.Process32NextW):
        walk.argtypes, walk.restype = [wintypes.HANDLE, ctypes.POINTER(Entry)], wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return {}
    entry, parents = Entry(dwSize=ctypes.sizeof(Entry)), {}
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return parents


def is_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    # The system that runs, not sys.platform, which tests set to another
    # platform's name: on Windows os.kill(pid, 0) sends Ctrl-C to every
    # process of the console, the caller's included.
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 5  # Access denied: assume alive.
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def started(pid: int | None) -> str | None:
    """An identity of the process that has ``pid`` now: when it started, as
    the system records it. A pid the system gives to a new process after
    the old one ended gets another identity. None when there is no such
    process or its start cannot be read (another user's protected process)."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if sys.platform.startswith('linux'):
        try:
            with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as stat:
                text = stat.read()
        except OSError:
            return None
        fields = text[text.rfind(')') + 2:].split()
        return f'linux:{fields[19]}' if len(fields) > 19 else None
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return None
            created = times[0]
            return f'win32:{(created.dwHighDateTime << 32) | created.dwLowDateTime}'
        finally:
            kernel.CloseHandle(handle)
    return _ps_start(pid, stable=True)


# BSD ps prints lstart in the caller's locale and time zone, so processes
# started from a terminal and from the desktop app would read one start
# differently. These pin it, so another process gets the same identity.
_STABLE_PS = {'LC_ALL': 'C', 'TZ': 'UTC0'}


def _ps_start(pid: int, *, stable: bool) -> str | None:
    """The start time ``ps`` reports for ``pid`` (macOS and other Unixes
    without /proc); ``stable=False`` reads it as releases before the pinned
    locale did, in this process's own locale and time zone."""
    import subprocess
    env = {**os.environ, **_STABLE_PS} if stable else None
    try:
        out = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True, encoding='utf-8', errors='replace',
                             timeout=5, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    text = out.stdout.strip()
    return f'{sys.platform}:{text}' if out.returncode == 0 and text else None


def same(pid: int | None, identity: str | None) -> bool:
    """Whether ``pid`` is still the running process whose identity
    (``started``) was ``identity``; False without an identity to compare.
    It must also be running: Windows answers for a process that ended as
    long as a handle to it stays open. Where ``ps`` gives the identity, one
    an earlier release recorded in its own locale still matches."""
    if not identity or not is_alive(pid):
        return False
    if started(pid) == identity:
        return True
    if sys.platform.startswith('linux') or sys.platform == 'win32':
        return False
    return _ps_start(pid, stable=False) == identity


def stopped(pid: int | None) -> bool:
    """Whether ``pid`` is suspended by job control (Ctrl-Z, SIGSTOP): it
    keeps its locks and does nothing until it is resumed. A process a
    debugger holds is not counted. Always False on Windows."""
    if not isinstance(pid, int) or pid <= 0 or sys.platform == 'win32':
        return False
    if sys.platform.startswith('linux'):
        try:
            with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as stat:
                text = stat.read()
        except OSError:
            return False
        return text[text.rfind(')') + 2:].startswith('T')
    import subprocess
    try:
        out = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.strip().startswith('T')
