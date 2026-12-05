"""What a Dispatched run leaves where it was: the repository's branches,
tags and replace refs other than the ones Imprint and its sessions make,
the main checkout's HEAD, and its grafts file.

A client's sandbox may let a session write the repository's refs, which live
in the git folder its commits need. Imprint records them when the run starts
and compares them when it ends; a change it did not make is the person's to
judge, so it tells them on the Task rather than undoing work the person may
have done in their own checkout meanwhile.
"""

from __future__ import annotations

import json

from . import git

# Branches Imprint and its sessions make and move while runs are under way:
# every Task's branch (the run's own among them) and Land's.
MANAGED = ('refs/heads/task/', 'refs/heads/land/')
# Replace refs change what git shows for an object everywhere in the repository.
WATCHED = ('refs/heads', 'refs/tags', 'refs/replace')


def snapshot(path: str) -> dict:
    """The refs a run must leave alone, read in the main checkout at ``path``.
    GitError when git cannot read them."""
    listed = git.run(path, 'for-each-ref', '--format=%(objectname) %(refname)', *WATCHED)
    refs = {}
    for line in listed.splitlines():
        oid, _, ref = line.partition(' ')
        if ref and not ref.startswith(MANAGED):
            refs[ref] = oid
    return {'path': path, 'refs': refs, 'head': _head(path), 'grafts': _grafts(path)}


def _grafts(path: str) -> str:
    """The digest of the repository's grafts file, which changes the history
    the person's own git shows; '' when it has none. Imprint's git reads none."""
    common = git.run(path, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    code, digest, _ = git.result(path, 'hash-object', '--no-filters', '--', f'{common}/info/grafts')
    return digest if code == 0 else ''


def _head(path: str) -> str:
    code, ref, _ = git.result(path, 'symbolic-ref', '-q', 'HEAD')
    if code == 0 and ref:
        return ref
    code, oid, _ = git.result(path, 'rev-parse', '--verify', '-q', 'HEAD')
    return oid if code == 0 else ''


def changes(before: dict, after: dict) -> list[str]:
    """How ``after`` differs from ``before``, one line per ref."""
    lines = []
    old, new = before.get('refs') or {}, after.get('refs') or {}
    for ref in sorted(set(old) | set(new)):
        if old.get(ref) == new.get(ref):
            continue
        if ref not in new:
            lines.append(f'{ref} was deleted; it was at {old[ref][:12]}')
        elif ref not in old:
            lines.append(f'{ref} was created at {new[ref][:12]}')
        else:
            lines.append(f'{ref} moved from {old[ref][:12]} to {new[ref][:12]}')
    if 'grafts' in before and before['grafts'] != after.get('grafts'):  # a record of an earlier build has none
        lines.append(f"the repository's grafts file (info/grafts) was {_grafts_change(before['grafts'], after.get('grafts'))}")
    if before.get('head') != after.get('head'):
        lines.append(f"the main checkout's HEAD changed from {_named(before.get('head'))} "
                     f"to {_named(after.get('head'))}")
    return lines


def _grafts_change(before: str, after: str | None) -> str:
    return 'created' if not before else 'deleted' if not after else 'changed'


def _named(head: str | None) -> str:
    if not head:
        return 'nothing'
    return head if head.startswith('refs/') else f'commit {head[:12]}'


def check(recorded: str | None) -> list[str]:
    """What changed since the snapshot ``recorded`` (as JSON); none without one.
    GitError when git cannot read the refs now."""
    if not recorded:
        return []
    before = json.loads(recorded)
    return changes(before, snapshot(before['path']))


# The most changes one note lists, and the most characters of each: the rest is counted, so
# any number of refs fits in one comment.
LISTED = 50
LINE_CHARS = 300


def notice(moved: list[str], path: str) -> str:
    """The person's note: what moved, and that Imprint did not move it.
    Ref names and the path are shown in code blocks, so nothing in them
    addresses anyone or formats the note. Tildes fence them: git refuses
    ``~`` in a ref name, and no line here is tildes alone."""
    # What is not a ref (the main checkout's HEAD) first: a long list of refs never hides it.
    moved = [line for line in moved if not line.startswith('refs/')] + [line for line in moved
                                                                         if line.startswith('refs/')]
    shown = [line if len(line) <= LINE_CHARS else line[:LINE_CHARS - 1] + '…' for line in moved[:LISTED]]
    if len(moved) > LISTED:
        shown.append(f'and {len(moved) - LISTED} more')
    listed = '\n'.join(shown)
    return ('While this Dispatched run was under way, the repository changed outside the branches Imprint '
            f'and its sessions work on:\n\n~~~\n{listed}\n~~~\n\n'
            'Imprint did not make these changes. If you did not make them either, check them before you '
            f'pull, push or commit in the repository at:\n\n~~~\n{path}\n~~~')
