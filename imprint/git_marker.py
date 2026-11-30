"""Whether a ``.git`` entry marks a repository, decided as git does when it
looks upward for one, without running git (ADR 0263)."""

import os
import stat


def is_repository_marker(path) -> bool:
    """``path`` names a ``.git`` entry git may take for a repository's: the
    file of a worktree or submodule (git follows it, and fails if the link is
    broken), or a directory holding ``HEAD``. git passes over a ``.git``
    directory without ``HEAD``, such as a stray empty one, and a link to
    nothing, and keeps looking upward; so do the scan and a session's
    project. One filesystem call where there is no ``.git``."""
    try:
        found = os.stat(path)
    except OSError:
        return False
    return not stat.S_ISDIR(found.st_mode) or os.path.lexists(os.path.join(path, "HEAD"))
