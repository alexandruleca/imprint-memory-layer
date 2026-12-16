"""``imprint artifacts``: the workspace's Artifacts from a terminal (ADR 0406).

Usage:
    python -m imprint.cli_artifacts [list] [--project P] [--kind K] [--tag T] [--text T] [--json]
    python -m imprint.cli_artifacts show ARTIFACT [--version V] [--json]   (with its Comments)
    python -m imprint.cli_artifacts open ARTIFACT [--version V]
    python -m imprint.cli_artifacts export ARTIFACT [--version V] --to PATH
    python -m imprint.cli_artifacts delete ARTIFACT [--yes]

A Version is named by its id, ``v3`` or ``3``; without ``--version`` it is
the latest. ``export`` writes the Version's files into a folder, or into a
zip when PATH ends in ``.zip``, and never overwrites a file. ``delete`` asks
first unless ``--yes`` is given. Every command takes ``--workspace W``
(default: the active workspace) and ``--json``.

Agents publish Artifacts through MCP; this command reads, opens, exports and
deletes them, and its delete is the person's.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zipfile
from pathlib import Path

from . import artifacts, workspace_policy
from .artifacts import anchors, files as artifact_files, links as artifact_links
from .artifacts.deck import every_file
from .tasks.actors import label


def _utf8_output() -> None:
    """Titles and descriptions are Unicode, and Windows gives redirected
    output its ANSI code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def _print(value, as_json: bool, text: str) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2) if as_json else text, flush=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='istaryo artifacts', description="The workspace's Artifacts: what agents made for you to look at. "
        'Agents publish them through MCP; here you list, show, open, export and delete them.')
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--workspace', help='Workspace (default: the active one)')
    common.add_argument('--json', action='store_true', help='Print JSON')
    versioned = argparse.ArgumentParser(add_help=False)
    versioned.add_argument('artifact', help='The Artifact, e.g. A-7k2pq')
    versioned.add_argument('--version', default='', help='A Version by its id, v3 or 3 (default: the latest)')
    commands = parser.add_subparsers(dest='command')
    listing = commands.add_parser('list', parents=[common], help='Artifacts, pinned first, then the latest changed '
                                  '(the default)')
    listing.add_argument('--project', help='Only this project')
    listing.add_argument('--kind', type=str.lower, choices=(*artifacts.SHOWN_KINDS, *artifacts.RESERVED_KINDS),
                         help='Only this Kind')
    listing.add_argument('--tag', help='Only Artifacts with this tag')
    listing.add_argument('--text', help='Only Artifacts whose id, title, description, project or tags hold this')
    commands.add_parser('show', parents=[common, versioned],
                        help='One Artifact, a Version of it, its history and its Comments')
    commands.add_parser('open', parents=[common, versioned], help='Open it in the dashboard in your browser')
    export = commands.add_parser('export', parents=[common, versioned],
                                 help="Write a Version's files into a folder, or a zip when the path ends in .zip")
    export.add_argument('--to', required=True, help='A folder, or a file ending in .zip; existing files are never '
                        'overwritten')
    delete = commands.add_parser('delete', parents=[common], help='Delete it on every paired device')
    delete.add_argument('artifact', help='The Artifact, e.g. A-7k2pq')
    delete.add_argument('--yes', action='store_true', help='Delete without asking')
    return parser


# ── Text ──

def _when(seconds: float) -> str:
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(seconds)) if seconds else '?'


def _size(count: int) -> str:
    if count < 1024:
        return f'{count} B'
    return f'{count / 1024:.1f} KB' if count < 1024 * 1024 else f'{count / 1024 / 1024:.1f} MB'


def _who(by: dict) -> str:
    if by.get('kind') == 'user':
        return 'you'
    if by.get('kind') == 'system':
        return 'Istaryo'
    return label(by)


def _this_device() -> str:
    try:
        from .device import current
        return current()['id']
    except (OSError, ValueError):
        return ''


def _line(state: dict) -> str:
    where = ' '.join(part for part in (state.get('project') or '', *(f'#{tag}' for tag in state['tags'])) if part)
    parts = [state['title'], *([where] if where else []), _when(state['updated_at'])]
    pinned = ' · pinned' if state['pinned'] else ''
    return f"{state['id']}  v{state['number']:<3} {state.get('kind') or '?':<8} {' · '.join(parts)}{pinned}"


def _list_text(found: list[dict], workspace: str, filtered: bool) -> str:
    if not found:
        return f"No Artifacts in workspace {workspace}{' match' if filtered else ''}."
    return f"{len(found)} Artifact{'s' if len(found) != 1 else ''} in workspace {workspace}:\n" + \
        '\n'.join(map(_line, found))


def _history_line(version: dict, shown: dict, device: str, state: dict) -> str:
    by = version['by']
    on = by.get('device') or 'an unknown device'
    parts = [_when(version['at']), f"{_who(by)} on {on}{' (this device)' if device and on == device else ''}"]
    if version.get('task'):
        parts.append(version['task'])
    if version.get('note'):
        parts.append(version['note'])
    marks = [mark for mark in ('kept', 'pruned') if version[mark]]
    until = artifact_links.shared_until(state, version['id'])
    if until is not None:
        marks.append(f'shared until {_when(until)}')
    if version.get('restored_from'):
        marks.append(f"restored from {version['restored_from']}")
    pointer = '*' if version['id'] == shown['id'] else ' '
    return (f"{pointer} v{version['number']:<3} {version['id']}  " + ' · '.join(parts)
            + (f" [{', '.join(marks)}]" if marks else ''))


def _presents_line(version: dict, workspace: str) -> str:
    """What a Demo's Version replays (ADR 0419), or ''."""
    from .artifacts import demos
    if version['kind'] != demos.KIND:
        return ''
    found = demos.presented_of(workspace, version)
    if found is None:
        return 'A Demo of an Artifact that is not on this device; it carries the files it replays'
    presented, shown = found
    return f"A Demo of {presented['id']} v{shown['number']} ({shown['id']}) · {presented['title']}"


def _show_text(state: dict, shown: dict, workspace: str) -> str:
    facts = [f"Kind: {state.get('kind') or '?'}", f"Project: {state.get('project') or 'none'}",
             f"Tags: {', '.join(state['tags']) or 'none'}"]
    if state['pinned']:
        facts.append('Pinned')
    lines = [f"{state['id']} · {state['title']}", ' · '.join(facts), state['description'],
             f"Created {_when(state['created_at'])} by {_who(state['created_by'])}", '']
    files = every_file(shown)
    total = sum(item['size'] for item in files)
    latest = ' (the latest)' if shown['id'] == state['latest'] else ''
    lines.append(f"v{shown['number']} {shown['id']}{latest}: entry {shown['entry']} · {len(files)} "
                 f"file{'s' if len(files) != 1 else ''}, {_size(total)}"
                 + (' · pruned: only its line in the history is left' if shown['pruned'] else ''))
    width = max((len(item['path']) for item in files), default=0)
    lines += [f"  {item['path']:<{width}}  {_size(item['size']):>9}  {item.get('type') or ''}"
              for item in files]
    presents = _presents_line(shown, workspace)
    if presents:
        lines.append(presents)
    lines.append(f"Open: {artifacts.link(state, workspace=workspace)} (follows the latest Version)")
    if not latest:
        lines.append(f"This Version: {artifacts.link(state, shown, workspace)}")
    device = _this_device()
    lines += ['', f"History ({len(state['versions'])} Version{'s' if len(state['versions']) != 1 else ''}, "
                  'oldest first):']
    lines += [_history_line(version, shown, device, state) for version in state['versions']]
    lines += _comments_text(state)
    return '\n'.join(lines)


def _comment_by(comment: dict) -> str:
    author = comment['author']
    if author['kind'] == 'visitor':
        return f"visitor {author['name']!r} via a Public link (unverified)"
    return 'you'


def _comments_text(state: dict) -> list[str]:
    """The Artifact's Comments (ADR 0417), open ones first, each with its
    Version, spot and text."""
    found = state.get('comments') or []
    if not found:
        return []
    numbers = {version['id']: version['number'] for version in state['versions']}
    opened = sum(1 for comment in found if comment['state'] == 'open')
    lines = ['', f"Comments ({opened} open, {len(found) - opened} resolved):"]
    for comment in sorted(found, key=lambda c: (c['state'] != 'open', c['at'])):
        marks = [comment['state']]
        if comment['addressed']:
            marks.append('addressed by ' + ', '.join(f"v{item['number']}" for item in comment['addressed']))
        lines.append(f"  {comment['id']}  v{numbers.get(comment['version'], '?'):<3} {_when(comment['at'])} · "
                     f"{_comment_by(comment)} · {anchors.describe(comment['pin'])} [{', '.join(marks)}]")
        lines += [f"      {line}" for line in comment['text'].splitlines()]
    return lines


# ── Commands ──

def _open_in_browser(url: str) -> None:
    """Open ``url`` as `imprint ui open` falls back to: Chrome's app window
    where Chrome is installed (from WSL, the Windows one), else the default
    browser."""
    from .api import _launch_browser
    _launch_browser(url)


def _read_version(state: dict, version: dict, workspace: str) -> list[tuple[str, bytes]]:
    """Every file of a Version with its bytes, read before anything is
    written, so a file this device does not hold yet writes nothing."""
    if version['pruned']:
        raise LookupError(f"v{version['number']} of {state['id']} was pruned: only its line in the history is left")
    found = []
    for item in every_file(version):
        path = artifact_files.clean_path(item['path'])  # never a path that leaves the target
        found.append((path, artifacts.read_file(state['id'], version['id'], path, workspace)[3]))
    return found


def _export_zip(target: Path, files: list[tuple[str, bytes]], version: dict) -> None:
    stamp = time.localtime(max(version['at'], 315532800))[:6]  # a zip's dates start in 1980
    try:
        with open(target, 'xb') as stream, zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path, data in files:
                info = zipfile.ZipInfo(path, date_time=stamp)
                info.external_attr = 0o644 << 16  # rw-r--r-- where unzip keeps modes
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    except FileExistsError:
        raise FileExistsError(f'Not exported: {target} already exists') from None
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _export_folder(target: Path, files: list[tuple[str, bytes]]) -> None:
    if target.exists() and not target.is_dir():
        raise FileExistsError(f'Not exported: {target} is a file, not a folder')
    existing = [path for path, _ in files if (target / path).exists()]
    if existing:
        shown = ', '.join(existing[:5]) + (f' and {len(existing) - 5} more' if len(existing) > 5 else '')
        raise FileExistsError(f'Not exported: {target} already holds {shown}; export into an empty folder')
    written: list[Path] = []
    try:
        for path, data in files:
            destination = target / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with open(destination, 'xb') as stream:
                written.append(destination)
                stream.write(data)
    except BaseException:
        for destination in written:
            destination.unlink(missing_ok=True)
        raise


def _export(state: dict, version: dict, to: str, workspace: str) -> dict:
    files = _read_version(state, version, workspace)
    target = Path(to).expanduser().absolute()
    if target.suffix.lower() == '.zip':
        target.parent.mkdir(parents=True, exist_ok=True)
        _export_zip(target, files, version)
    else:
        _export_folder(target, files)
    return {'id': state['id'], 'version': version['id'], 'number': version['number'], 'to': str(target),
            'zip': target.suffix.lower() == '.zip', 'files': [path for path, _ in files]}


def _confirm(state: dict) -> None:
    """Ask the person at the terminal; without a terminal there is no one
    to ask, so only --yes deletes."""
    if not sys.stdin or not sys.stdin.isatty():
        raise PermissionError(f"Not deleted: no terminal to ask at. Pass --yes to delete {state['id']}")
    count = len(state['versions'])
    print(f"Delete {state['id']} {state['title']!r} and its {count} Version{'s' if count != 1 else ''} here and on "
          'every paired device? This cannot be undone. [y/N] ', end='', file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ('y', 'yes'):
        raise PermissionError(f"Not deleted: {state['id']} stays")


def _delete(args, workspace: str, as_json: bool) -> None:
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError('`istaryo artifacts delete` is refused inside a Dispatched session: only the person '
                              'deletes an Artifact')
    state = artifacts.get(args.artifact, workspace)
    if not args.yes:
        _confirm(state)
    gone = artifacts.delete(state['id'], workspace=workspace)
    _print({'id': gone['id'], 'deleted': True}, as_json,
           f"Deleted {gone['id']} {state['title']!r} here; paired devices remove it as the delete reaches them.")


def _run(args, workspace: str, as_json: bool) -> None:
    command = args.command
    if command == 'list':
        found = artifacts.listing(project=args.project, kind=args.kind, tag=args.tag, text=args.text,
                                  workspace=workspace)
        filtered = any((args.project, args.kind, args.tag, args.text))
        _print(found, as_json, _list_text(found, workspace, filtered))
        return
    if command == 'delete':
        _delete(args, workspace, as_json)
        return
    state = artifacts.get(args.artifact, workspace)
    version = artifacts.version_of(state, args.version or None)
    if command == 'show':
        shown = {**state, 'version': version, 'link': artifacts.link(state, workspace=workspace),
                 'version_link': artifacts.link(state, version, workspace)}
        _print(shown, as_json, _show_text(state, version, workspace))
    elif command == 'open':
        url = artifacts.link(state, version if args.version else None, workspace)
        _print({'id': state['id'], 'version': version['id'] if args.version else None, 'url': url}, as_json,
               f'Opening {url}')
        _open_in_browser(url)
    elif command == 'export':
        done = _export(state, version, args.to, workspace)
        count = len(done['files'])
        _print(done, as_json, f"Exported {state['id']} v{version['number']} ({count} file{'s' if count != 1 else ''})"
                              f" to {done['to']}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith('-') and argv[0] not in ('-h', '--help')):
        argv.insert(0, 'list')  # a bare `imprint artifacts` lists, with list's options
    args = _parser().parse_args(argv)
    _utf8_output()
    try:
        workspace = workspace_policy.workspace_name(args.workspace or None)
        _run(args, workspace, args.json)
    except (ValueError, LookupError, PermissionError, OSError) as error:
        print(f'istaryo artifacts: {error}', file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
