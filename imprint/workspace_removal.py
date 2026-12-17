"""What deleting a workspace still has to do around its files: end its
pairings first, and clear the stores another process keeps open.

On Windows an open file cannot be deleted, and the dashboard, like every MCP
server, keeps the facts store of each workspace it has read open. Deleting a
workspace therefore empties such a store at once and notes its files, and the
dashboard deletes those when it next starts.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import config

_SUFFIXES = ('', '-shm', '-wal')


def _noted() -> Path:
    return config.get_data_dir() / 'removed-workspaces.json'


def _read() -> dict[str, list[str]]:
    try:
        noted = json.loads(_noted().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {name: [str(store) for store in stores] for name, stores in noted.items()
            if isinstance(stores, list)} if isinstance(noted, dict) else {}


def _write(noted: dict[str, list[str]]) -> None:
    path = _noted()
    if not noted:
        path.unlink(missing_ok=True)
        return
    fresh = path.with_suffix('.tmp')
    fresh.write_text(json.dumps(noted, indent=2) + '\n', encoding='utf-8')
    os.replace(fresh, path)


def stores(workspace: str) -> list[Path]:
    """The workspace's SQLite stores (``workspaceDatabases`` in cmd/tasks.go)."""
    return [find(workspace) for find in (config.graph_db_path, config.tasks_db_path, config.notes_db_path,
                                         config.artifacts_db_path, config.person_notes_db_path)]


def _delete(store: Path) -> bool:
    """Delete a store with its -shm and -wal; False when one of them stays."""
    gone = True
    for suffix in _SUFFIXES:
        try:
            Path(f'{store}{suffix}').unlink(missing_ok=True)
        except OSError:
            gone = False
    return gone


def _empty(store: Path) -> None:
    """Delete every row and give the space back, so nothing readable stays in
    a file that has to wait. Its tables stay: whoever has it open uses them."""
    with closing(sqlite3.connect(str(store), timeout=10)) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"
                                                 " AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")]
        with conn:
            for table in tables:
                conn.execute('DELETE FROM "{}"'.format(table.replace('"', '""')))
        with contextlib.suppress(sqlite3.OperationalError):  # a reader in the way only delays this
            conn.execute('VACUUM')
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')


def leave(workspace: str) -> list[str]:
    """Empty the stores of a deleted workspace that could not be deleted and
    note them for ``finish``; returns their file names."""
    left = [store for store in stores(workspace) if any(Path(f'{store}{suffix}').exists() for suffix in _SUFFIXES)]
    left = [store for store in left if not _delete(store)]
    if not left:
        return []
    noted = _read()
    noted[workspace] = [store.name for store in left]
    _write(noted)
    for store in left:
        if store.exists():
            _empty(store)
    return noted[workspace]


def finish() -> None:
    """Delete what ``leave`` noted. The dashboard calls it as it starts, before
    it opens a store. A workspace made again under the same name keeps its files."""
    noted = _read()
    if not noted:
        return
    known = config.get_known_workspaces()
    still = {}
    for workspace, names in noted.items():
        if workspace in known or config.validate_workspace_name(workspace):
            continue
        if left := [store.name for store in stores(workspace) if store.name in names and not _delete(store)]:
            still[workspace] = left
    if still != noted:
        _write(still)


def main() -> None:
    """``python -m imprint.workspace_removal unpair|leave <workspace>``, for ``istaryo workspace delete``."""
    action, workspace = sys.argv[1:]
    if action == 'unpair':
        from .sync_pairs import end_workspace
        lines = [record['peer'].get('hostname') or record['id'] for record in end_workspace(workspace)]
    elif action == 'leave':
        lines = leave(workspace)
    else:
        raise SystemExit(f'unknown action {action!r}')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
