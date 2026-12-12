"""The MCP tools ``artifacts`` and ``artifact_edit`` (ADR 0410): what an
agent session reads and changes, as text for the model."""

from __future__ import annotations

import time

from . import artifacts
from .artifacts import links as artifact_links, search as artifact_search


READ_CHARS = 40_000


def _when(seconds: float) -> str:
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds)) if seconds else '?'


def _by(who: dict) -> str:
    if who.get('kind') == 'user':
        return 'the person'
    if who.get('kind') == 'system':
        return 'Imprint'
    name, client = who.get('name') or '', who.get('client') or ''
    return f'{name} ({client})' if name and client else name or client or 'an agent'


def _size(count: int) -> str:
    if count < 1024:
        return f'{count} B'
    return f'{count / 1024:.1f} KB' if count < 1024 * 1024 else f'{count / 1024 / 1024:.1f} MB'


def _line(state: dict) -> str:
    parts = [state['id'], state['title'], state.get('kind') or '?', f'v{state["number"]}']
    if state.get('project'):
        parts.append(state['project'])
    parts.append(_when(state['updated_at']))
    if state['tags']:
        parts.append(' '.join(f'#{tag}' for tag in state['tags']))
    if state['pinned']:
        parts.append('pinned')
    return ' · '.join(parts)


def _version_line(version: dict, state: dict) -> str:
    parts = [f'v{version["number"]} {version["id"]}', _when(version['at']), _by(version['by'])]
    if version.get('task'):
        parts.append(version['task'])
    if version.get('note'):
        parts.append(version['note'])
    marks = [mark for mark, on in (('kept', version['kept']), ('pruned', version['pruned'])) if on]
    until = artifact_links.shared_until(state, version['id'])
    if until is not None:
        marks.append(f'shared by a Public link until {_when(until)}')
    if version.get('restored_from'):
        marks.append(f'restored from {version["restored_from"]}')
    if version.get('parent'):
        marks.append(f'made from {version["parent"]}')
    return ' · '.join(parts) + (f' [{", ".join(marks)}]' if marks else '')


def _links(state: dict, version: dict, workspace: str) -> str:
    return (f'Open: {artifacts.link(state, workspace=workspace)} (follows the latest Version)\n'
            f'This Version: {artifacts.link(state, version, workspace=workspace)}')


def _details(state: dict, workspace: str) -> str:
    latest = artifacts.version_of(state, None)
    head = [f'{state["id"]} · {state["title"]}',
            ' · '.join(part for part in (f'Kind: {state.get("kind")}', f'Project: {state.get("project") or "none"}',
                                         f'Tags: {", ".join(state["tags"]) or "none"}',
                                         'Pinned' if state['pinned'] else '') if part),
            f'Description: {state["description"]}',
            f'Latest: {_version_line(latest, state)}',
            f'Entry: {latest["entry"]} · Files: ' + ', '.join(f'{f["path"]} ({_size(f["size"])})'
                                                             for f in latest['files'][:40])
            + (f' and {len(latest["files"]) - 40} more' if len(latest['files']) > 40 else ''),
            _links(state, latest, workspace)]
    if len(state['versions']) > 1:
        head.append(f'{len(state["versions"])} Versions: artifacts(action="versions", artifact="{state["id"]}") '
                    'lists them.')
    return '\n'.join(head)


def read(action: str, *, artifact: str = '', version: str = '', path: str = '', project: str = '', kind: str = '',
         tag: str = '', text: str = '', start: int = 0, workspace: str) -> str:
    try:
        if action == 'list':
            found = artifacts.listing(project=project or None, kind=kind or None, tag=tag or None,
                                      text=text or None, workspace=workspace)
            if not found:
                return f'No Artifacts in workspace {workspace} match.'
            shown = found[:100]
            more = f'\n…and {len(found) - 100} more; narrow with project, kind, tag or text.' if len(found) > 100 else ''
            return f'{len(found)} Artifacts in workspace {workspace}:\n' + '\n'.join(map(_line, shown)) + more
        if not artifact:
            return 'Error: name the artifact, e.g. "A-7k2pq"'
        if action == 'get':
            return _details(artifacts.get(artifact, workspace), workspace)
        if action == 'versions':
            state = artifacts.get(artifact, workspace)
            return (f'{state["id"]} · {state["title"]}: {len(state["versions"])} Versions, newest last\n'
                    + '\n'.join(_version_line(v, state) for v in state['versions']))
        if action == 'read':
            state, found, item, data = artifacts.read_file(artifact, version or None, path, workspace)
            head = f'{state["id"]} v{found["number"]} ({found["id"]}) · {item["path"]} · {item["type"]} · {_size(item["size"])}'
            body = artifacts.files.as_text(data)
            if body is None:
                return head + '\nNot text: open it in the dashboard.\n' + artifacts.link(state, found, workspace)
            start = max(0, int(start or 0))
            part = body[start:start + READ_CHARS]
            end = start + len(part)
            tail = f'\n[characters {start}-{end} of {len(body)}; continue with start={end}]' if end < len(body) else ''
            return f'{head}\n{part}{tail}'
        return f'Error: unknown action {action!r}'
    except (LookupError, ValueError) as error:
        return f'Error: {error}'


def held_task(session: str, workspace: str) -> str | None:
    """The Task this agent session holds on the workspace's Board, if any."""
    from . import tasks
    try:
        claimed = tasks.claimed_by([session], workspace=workspace).get(session, [])
        for task in reversed(claimed):
            holder = tasks.get(task, workspace=workspace).get('holder') or {}
            if holder.get('session') == session:
                return task
    except (LookupError, ValueError, OSError):
        return None
    return None


def change(action: str, *, artifact: str = '', base: str = '', title: str = '', description: str = '',
           project: str = '', kind: str = '', entry: str = '', files: dict | None = None, paths: dict | None = None,
           path: str = '', edits: list | None = None, note: str = '', tags: list | None = None,
           pinned: bool | None = None, thumbnail: str = '', actor: dict, roots: list[str],
           session_project: str | None, workspace: str) -> str:
    task = held_task(actor['session'], workspace) if actor.get('session') else None
    try:
        if action == 'create':
            state = artifacts.create(title=title, description=description, files=files, paths=paths, entry=entry,
                                     kind=kind, project_name=project or session_project, tags=tags, task=task,
                                     roots=roots, actor=actor, workspace=workspace)
            verb = 'Created'
        elif not artifact:
            return 'Error: name the artifact, e.g. "A-7k2pq"'
        elif action == 'publish':
            state = artifacts.publish(artifact, base=base, files=files, paths=paths, entry=entry, kind=kind,
                                      note=note, task=task, roots=roots, actor=actor, workspace=workspace)
            verb = 'Published'
        elif action == 'edit':
            state = artifacts.edit(artifact, base=base, path=path, edits=edits, note=note, task=task, actor=actor,
                                   workspace=workspace)
            verb = 'Published'
        elif action == 'rename':
            state = artifacts.rename(artifact, title, actor=actor, workspace=workspace)
            artifact_search.index_later(workspace, state['id'])
            return f'Renamed {state["id"]}: {state["title"]}'
        elif action == 'describe':
            state = artifacts.describe(artifact, description, actor=actor, workspace=workspace)
            artifact_search.index_later(workspace, state['id'])
            return f'Described {state["id"]} anew.'
        elif action == 'tag':
            state = artifacts.tag(artifact, tags or [], actor=actor, workspace=workspace)
            return f'{state["id"]} tags: {", ".join(state["tags"]) or "none"}'
        elif action == 'pin':
            state = artifacts.pin(artifact, True if pinned is None else pinned, actor=actor, workspace=workspace)
            return f'{state["id"]} is {"pinned" if state["pinned"] else "no longer pinned"}.'
        elif action == 'move':
            state = artifacts.move(artifact, project or None, actor=actor, workspace=workspace)
            artifact_search.index_later(workspace, state['id'])
            return f'{state["id"]} belongs to {state.get("project") or "no project"}.'
        else:
            return f'Error: unknown action {action!r}'
    except artifacts.Conflict as error:
        return f'Conflict: {error}'
    except (LookupError, ValueError, PermissionError) as error:
        return f'Error: {error}'
    # Search holds the new Version once the background worker indexed it (ADR 0406).
    artifact_search.index_later(workspace, state['id'])
    latest = artifacts.version_of(state, None)
    if thumbnail:
        try:
            from .artifacts import files as F
            artifacts.set_thumbnail(state['id'], latest['id'], F.read_local(thumbnail, roots), actor=actor,
                                    workspace=workspace)
        except (LookupError, ValueError) as error:
            return (f'{verb} {state["id"]} v{latest["number"]} ({latest["id"]}) · {state["title"]}, but its '
                    f'thumbnail was refused: {error}\n{_links(state, latest, workspace)}')
    lines = [f'{verb} {state["id"]} v{latest["number"]} ({latest["id"]}) · {state["title"]} · {latest["kind"]}',
             _links(state, latest, workspace),
             f'Give the person the link. Next change: base="{latest["id"]}".']
    if task:
        lines.insert(1, f'Recorded with {task}.')
    return '\n'.join(lines)
