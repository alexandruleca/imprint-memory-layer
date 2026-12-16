"""Text files people and other programs write, read whatever their encoding."""

from __future__ import annotations

import locale
import os
import sys


def read_text(path: str | os.PathLike, newline: str | None = None) -> str:
    """A text file's words: UTF-8, or the system's own encoding for a file
    that is not (an older Windows program's), leaving out what neither reads."""
    try:
        with open(path, "r", encoding="utf-8", newline=newline) as f:
            return f.read()
    except UnicodeDecodeError:
        # In Python's UTF-8 mode, which the dashboard's jobs run in, only getencoding names the system's own.
        own = locale.getencoding() if sys.version_info >= (3, 11) else locale.getpreferredencoding(False)
        with open(path, "r", encoding=own, errors="ignore", newline=newline) as f:
            return f.read()
