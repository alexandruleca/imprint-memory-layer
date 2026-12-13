"""Artifacts: what agents make for the person to look at rather than to keep
in a codebase, kept by each Workspace as a series of Versions (ADR 0406).

An Artifact's history is a log of events that are never changed afterwards,
stamped with the same hybrid logical clock as the Board's, so devices merge
them by union and compute the same state. Its files are kept once each by
their SHA-256 under the Workspace's folder in ``data/artifacts/``.

The package is split by reason to change: ``files`` (what a Version may
hold and how its files come in, ADR 0410), ``store`` (events, projection,
files on disk), ``state`` (folding events into an Artifact's state),
``changes`` (what agents and the person do) and ``view`` (reading them and
their links). Callers use the names below.

``comments`` keeps the person's and visitors' Comments on Versions, and
``anchors`` the spots they are pinned to (ADR 0417).

``demos`` saves a Presentation as an Artifact of Kind demo and reads one
back (ADR 0419).

``search`` keeps each Artifact's latest Version in memory search as the
source ``artifact/<id>``, and ``bundle`` seals a Version into the encrypted
bundle a Public link serves (ADR 0412); callers import each as a module of
its own.
"""

from __future__ import annotations

from .files import CDNS, KINDS, MAX_FILE, MAX_FILES, MAX_VERSION, RESERVED_KINDS, SHOWN_KINDS, session_roots
from .state import KEEP_VERSIONS, version_of
from .store import artifact_ref
from .changes import Conflict, create, publish, edit, rename, describe, move, tag, pin, keep, restore, delete, \
    set_thumbnail
from .view import get, listing, read_file, link

__all__ = ['CDNS', 'KINDS', 'MAX_FILE', 'MAX_FILES', 'MAX_VERSION', 'RESERVED_KINDS', 'SHOWN_KINDS', 'session_roots', 'KEEP_VERSIONS',
           'version_of', 'artifact_ref', 'Conflict', 'create', 'publish', 'edit', 'rename', 'describe', 'move',
           'tag', 'pin', 'keep', 'restore', 'delete', 'set_thumbnail', 'get', 'listing', 'read_file', 'link']
