"""How soon a waiting thread gets Python's lock in the dashboard server.

A thread that comes back from SQLite, a file or a socket asks the one holding
the lock to give it up after ``sys.getswitchinterval()``, 5 ms. Windows rounds
each such wait up to its timer, about 15 ms, and other waiting threads can be
served first. Measured on Windows 11 with Python 3.13, a SQLite row read took
11 ms beside one busy thread and 66 ms beside three, and the event loop woke
41 ms late, so a page that reads a thousand rows took a minute. With a 1 ms
timer and a 1 ms interval the same row took 6 ms, the loop woke 2 ms late,
and four busy threads together did as much work as before.

Linux and macOS wait the 5 ms they are told, and are left as they are.
"""

from __future__ import annotations

import sys

TIMER_MS = 1


def answer_sooner() -> bool:
    """Ask Windows for a 1 ms timer for this process and switch threads every
    millisecond. Whether it was done: never outside Windows, and not when
    Windows refuses the timer, since a shorter interval alone makes a row
    read slower."""
    if sys.platform != 'win32':
        return False
    import ctypes
    if ctypes.WinDLL('winmm').timeBeginPeriod(TIMER_MS) != 0:
        return False
    sys.setswitchinterval(TIMER_MS / 1000)
    return True
