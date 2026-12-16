"""Reading a Workspace's Artifacts: one, a list, a Version's files, and the
links the person opens them by (ADR 0406)."""

from __future__ import annotations

from urllib.parse import quote

from .deck import every_file
from .state import version_of
from .store import get_file, reading, state_of, states, uid_of, workspace_name


DASHBOARD = 'http://127.0.0.1:8420/artifacts/'


def link(state: dict, version: dict | str | None = None, workspace: str | None = None) -> str:
    """The dashboard's link to an Artifact, which follows its latest Version,
    or to one Version, which never moves."""
    url = f'{DASHBOARD}?id={quote(state["id"])}'
    if version:
        url += f'&v={quote(version["id"] if isinstance(version, dict) else version)}'
    if workspace and workspace != 'default':
        url += f'&workspace={quote(workspace)}'
    return url


def get(artifact: str, workspace: str | None = None) -> dict:
    with reading(workspace) as conn:
        uid = uid_of(conn, artifact)
        return state_of(conn, uid)


def _matches(state: dict, text: str) -> bool:
    needle = text.lower()
    fields = [state['id'], state['title'], state['description'], state.get('project') or '', *state['tags']]
    return any(needle in str(field).lower() for field in fields)


def listing(*, project: str | None = None, kind: str | None = None, tag: str | None = None, text: str | None = None,
            pinned: bool | None = None, workspace: str | None = None) -> list[dict]:
    """The Workspace's Artifacts, pinned first, then the most recently
    changed. One whose first Version has not reached this device yet, as
    sync can leave it between two streams, waits for it."""
    with reading(workspace) as conn:
        found = [s for s in states(conn) if s['versions']]
    if project:
        found = [s for s in found if (s.get('project') or '').lower() == project.lower()]
    if kind:
        found = [s for s in found if s.get('kind') == kind.lower()]
    if tag:
        found = [s for s in found if tag.lower() in s['tags']]
    if pinned is not None:
        found = [s for s in found if s['pinned'] == pinned]
    if text:
        found = [s for s in found if _matches(s, text)]
    return sorted(found, key=lambda s: (not s['pinned'], -s['updated_at'], s['id']))


def read_file(artifact: str, version: str | None = None, path: str = '',
              workspace: str | None = None) -> tuple[dict, dict, dict, bytes]:
    """(state, version, file entry, bytes) of one file of a Version: the
    entry file when ``path`` is empty."""
    ws = workspace_name(workspace)
    state = get(artifact, ws)
    found = version_of(state, version)
    if found['pruned']:
        raise LookupError(f'v{found["number"]} of {state["id"]} was pruned: only its line in the history is left')
    target = path or found['entry']
    item = next((f for f in every_file(found) if f['path'] == target), None)
    if item is None:
        raise LookupError(f'v{found["number"]} of {state["id"]} has no file {target}')
    return state, found, item, get_file(ws, item['sha256'])
