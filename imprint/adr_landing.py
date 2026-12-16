"""Integrate numbered ADRs into a landing tree (ADRs 0305 and 0321).

Number incoming records after the base's highest, rewrite their references,
and merge the index by record. Combine additive amendments of an otherwise
identical published record. The ordinary merge and stacked replay paths use
the same tree integration without editing the project's checked-out files.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from dataclasses import dataclass, field

from . import git_isolation, git_private

FOLDER = 'docs/adr'
INDEX = f'{FOLDER}/README.md'
RECORD = re.compile(r'^(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$')
ENTRY = re.compile(r'^- \[ADR (\d{4})\]\(')
LOG_ROW = re.compile(r'^\| \[\d{4}\]\(')
LINK = re.compile(r'\[ADR (\d{4})\]\((\d{4}-[a-z0-9-]+\.md)\)')
# "ADR 0305", "ADRs 0305 and 0306", "ADRs 0305-0307, 0310": every number in such a run.
MENTION = re.compile(r'\bADRs?(?:\s|&nbsp;)+\d{4}\b(?!-[a-z])'
                     r'(?:(?:\s*[-–,/]\s*|\s+(?:and|or|to)\s+)\d{4}\b(?!-[a-z]))*')
NUMBER_LINK = re.compile(r'\[\d{4}\](?=\((?:[^)\s]*/)?(\d{4}-[a-z0-9-]+\.md)[#)])')
NUMBER = re.compile(r'\b\d{4}\b')
IN_FORCE = ('Accepted', 'Amended')
TIMEOUT = 60


class GitFailed(RuntimeError):
    """git could not run, or refused."""


def _plain(path: str, *args: str, env: dict | None = None,
           private: git_private.Private | None = None) -> tuple[list[str], dict]:
    """As Imprint's own git: history as the remote has it, and no hook or
    fsmonitor program the repository's settings name (``git_isolation``);
    ``git_private.run`` runs it in ``private``'s folder."""
    return git_private.native_command(path, *args, env=env)


def _native_private(path: str, args, listing: bytes) -> git_private.Private | None:
    """The private settings folder ``args`` run in, on this machine (ADR 0424)."""
    if git_isolation.subcommand(args) in ('clone', 'init'):
        return None
    common = git_private.common_dir(path, distro=None, runtime=Path)
    if common is None:
        code, out = _git(path, 'rev-parse', '--path-format=absolute', '--git-common-dir', ok=range(256))
        if code or not out.strip():
            return None
        common = os.path.normpath(out.decode('utf-8', 'surrogateescape').strip())
    try:
        key = git_private.native_self_check(command=_command)
    except git_private.Refused as error:
        raise _error(str(error)) from None
    return git_private.Private(common=common, copy=git_private.settings_copy(listing),
                               root=git_private.native_root(), lfs=git_private.uses_lfs(listing), key=key)


def _execute(path: str, args, *, env: dict | None, stdin: bytes | None,
             private: git_private.Private | None) -> subprocess.CompletedProcess:
    """Run git through ``_command``, in ``private``'s folder when given."""
    argv, options = _command(path, *args, **({'env': env} if env else {}), private=private)
    try:
        return git_private.run(argv, options, private, timeout=TIMEOUT, input=stdin)
    except FileNotFoundError:
        raise _error(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise _error(f'git did not answer within {TIMEOUT:g} seconds on {path}') from None
    except git_private.Refused as error:
        raise _error(str(error)) from None


_command, _error, _network, _private = _plain, GitFailed, None, _native_private


def configure(command, error: type[Exception], network=None, private=None) -> None:
    """Run git through ``command(path, *args, env=None, private=None) ->
    (argv, options)`` and raise ``error`` when it fails: the Dispatcher's,
    which runs git where a folder lives (inside its WSL distribution on a
    Windows runtime). ``network(path)`` gives the SSH and askpass variables
    git inherits there, None for this process's own (ADRs 0422, 0423).
    ``private(path, args, listing)`` gives the private settings folder a
    command runs in there (ADR 0424)."""
    global _command, _error, _network, _private
    _command, _error, _network = command, error, network
    _private = private or _native_private


@dataclass
class Landing:
    """How a branch lands on a base: ``source`` is the commit to merge (the
    branch's own, or its records numbered on top of it), ``renumbered`` its
    records' old and new filenames, ``commit`` the merge when all conflicts
    were resolved mechanically, else ``conflicts`` what is left to resolve and
    ``index`` the index as resolved, when it could be."""
    source: str
    renumbered: dict[str, str] = field(default_factory=dict)
    commit: str | None = None
    conflicts: list[str] = field(default_factory=list)
    index: str | None = None


def land(path: str, target: str, work: str, message: str, *,
         sign: tuple[str, ...] | None = None) -> Landing | None:
    """Land ``work`` on ``target`` in the repository at ``path``; None when
    ``target`` keeps no ADR index or ``work`` changed nothing in its folder,
    for an ordinary merge."""
    if _blob(path, target, INDEX) is None:
        return None
    base = _merge_base(path, target, work)
    if base and not _run(path, 'diff', '--name-only', base, work, '--', FOLDER).strip():
        return None
    renumbered = numbering(path, target, work, base)
    sign = _sign(path) if sign is None else sign
    source = renumber(path, work, base, renumbered, sign=sign) if renumbered else work
    landing = Landing(source=source, renumbered=renumbered)
    tree, landing.conflicts, landing.index = _merge_tree(path, target, source)
    if not landing.conflicts:
        landing.commit = _run(path, 'commit-tree', tree, '-p', target, '-p', source,
                              *sign, '-m', message).strip()
    return landing


def _merge_tree(path: str, target: str, source: str, base: str | None = None,
                *, validate_index: bool = True) -> tuple[str, list[str], str | None]:
    args = [f'--merge-base={base}'] if base else []
    code, out = _git(path, 'merge-tree', '--write-tree', '--name-only', '--no-messages', *args,
                  target, source, ok=(0, 1))
    tree, *conflicted = [line for line in out.decode().splitlines() if line.strip()]
    if code and not conflicted:
        return tree, ['(unknown files)'], None
    base = base or _merge_base(path, target, source)

    def sides(name):
        return tuple(_blob(path, ref, name) if ref else None for ref in (base, target, source))

    edits = {}
    amendments = {}
    for filename in conflicted:
        folder, _, name = filename.rpartition('/')
        if folder != FOLDER or not RECORD.fullmatch(name):
            continue
        before, ours, theirs = sides(filename)
        if all(text is not None for text in (before, ours, theirs)):
            merged = merge_amendments(before, ours, theirs)
            if merged is not None:
                edits[filename] = ('100644', _write_blob(path, merged))
                amendments[name[:4]] = set(parse(merged)['links']['Amended by'])
    others = [name for name in conflicted if name != INDEX and name not in edits]
    if others:
        return tree, [name for name in conflicted if name not in edits], None
    if edits:
        tree = _edit_tree(path, tree, edits)
    if INDEX in conflicted:
        before, ours, theirs = sides(INDEX)
        text = merge_index(path, before or '', ours or '', theirs or '', amendments=amendments)
    else:
        text = _blob(path, tree, INDEX)
    records = _record_texts(path, tree)
    _, ours, theirs = sides(INDEX)
    index = rebuild_log(text, records, ours or '', theirs or '') if text is not None else None
    if index is None or (validate_index and mismatches(index, records)):
        return tree, [INDEX], None
    if index != _blob(path, tree, INDEX):
        tree = _edit_tree(path, tree, {INDEX: ('100644', _write_blob(path, index))})
    return tree, [], index


_AMENDMENTS = re.compile(r'^- Amended by:(?: [^\n]+|\n(?:  - [^\n]+\n?)+)\n?', re.MULTILINE)


def merge_amendments(base: str, ours: str, theirs: str) -> str | None:
    """Combine additive amendment links in otherwise identical published records."""
    versions = []
    for text in (base, ours, theirs):
        header, separator, body = text.partition('\n## ')
        status = re.search(r'^- Status: (Accepted|Amended)$', header, re.MULTILINE)
        match = _AMENDMENTS.search(header)
        entries = [] if match is None else [
            line for line in match[0].removeprefix('- Amended by:').strip().splitlines()]
        entries = [line.strip().removeprefix('- ') for line in entries]
        if not status or status[1] != ('Amended' if entries else 'Accepted'):
            return None
        links = {}
        for entry in entries:
            link = LINK.match(entry)
            if not link or link[0] in links:
                return None
            links[link[0]] = entry
        stripped = _AMENDMENTS.sub('', header).replace(status[0], '- Status: Accepted', 1)
        versions.append((stripped + separator + body, links))
    (original, existing), (left, added_here), (right, added_there) = versions
    if original != left or original != right or not all(
            links.get(key) == value for key, value in existing.items() for links in (added_here, added_there)):
        return None
    if any(key in added_here and added_here[key] != value for key, value in added_there.items()):
        return None
    first = _AMENDMENTS.search(ours.partition('\n## ')[0])
    if not first or not added_there.keys() - added_here.keys():
        return None
    combined = {**added_here, **added_there}
    return ours[:first.start()] + '- Amended by:\n' + ''.join(
        f'  - {combined[key]}\n' for key in sorted(combined)) + ours[first.end():]


def numbering(path: str, target: str, work: str, base: str | None) -> dict[str, str]:
    """{old filename: new filename} for ``work``'s new records, numbered from
    the one after ``target``'s highest in their own order. A record whose
    number its own branch already had is left alone: its mentions are
    ambiguous, and the branch's own checks fail on it."""
    before = _records(path, base) if base else []
    ours = _records(path, target)
    used = {name[:4] for name in before}
    incoming = sorted(name for name in _records(path, work)
                      if name not in before and name not in ours and name[:4] not in used)
    following = max((int(name[:4]) for name in ours), default=0) + 1
    mapping = {}
    for offset, name in enumerate(incoming):
        number = f'{following + offset:04d}'
        if number != name[:4]:
            mapping[name] = number + name[4:]
    return mapping


def rewrite(text: str, renumbered: dict[str, str]) -> str:
    """``text`` with each renumbered record's filename and ``ADR NNNN`` mentions changed."""
    if not renumbered:
        return text
    # Resolve labels against the original targets before replacing filenames.
    # A branch may move 0448 to 0449 and 0449 to 0450 in the same pass.
    def label(match: re.Match) -> str:
        replacement = renumbered.get(match[1])
        return f'[{replacement[:4]}]' if replacement else match[0]

    text = NUMBER_LINK.sub(label, text)
    numbers = {old[:4]: new[:4] for old, new in renumbered.items()}
    text = MENTION.sub(lambda match: NUMBER.sub(lambda n: numbers.get(n.group(0), n.group(0)), match.group(0)),
                       text)
    names = re.compile(r'(?<![\w-])(' + '|'.join(map(re.escape, renumbered)) + r')')
    return names.sub(lambda match: renumbered[match.group(1)], text)


def renumber(path: str, work: str, base: str | None, renumbered: dict[str, str], *,
             sign: tuple[str, ...] | None = None) -> str:
    """A commit on top of ``work`` that gives its records their landing
    numbers. Only files ``work`` changed since ``base`` are rewritten: a
    number new on the branch can be mentioned only by the branch's lines."""
    changed = _run(path, 'diff', '--name-only', '-z', '--no-renames', '--diff-filter=d', base, work).split('\0') \
        if base else _run(path, 'ls-tree', '-r', '--name-only', '-z', work).split('\0')
    tree = _rewrite_tree(path, work, changed, renumbered)
    moves = ', '.join(f'{old[:4]} → {new[:4]}' for old, new in renumbered.items())
    return _run(path, 'commit-tree', tree, '-p', work, *(_sign(path) if sign is None else sign), '-m',
                f'docs(adr): number the records as they land ({moves})').strip()


def _rewrite_tree(path: str, work: str, changed: list[str], renumbered: dict[str, str]) -> str:
    edits: dict[str, tuple[str, str] | None] = {}
    for name in filter(None, changed):
        text = _blob(path, work, name)
        if text is None:
            continue  # binary, or not UTF-8
        new = rewrite(text, renumbered)
        folder, _, file = name.rpartition('/')
        if folder == FOLDER and file in renumbered:
            edits[name] = None
            edits[f'{FOLDER}/{renumbered[file]}'] = ('100644', _write_blob(path, new))
        elif new != text:
            edits[name] = (_mode(path, work, name), _write_blob(path, new))
    return _edit_tree(path, _run(path, 'rev-parse', f'{work}^{{tree}}').strip(), edits)


@dataclass
class Replay:
    tip: str
    pending: list[str] = field(default_factory=list)


def pick_series(path: str, target: str, picks: list[str], *, prefix: int = 0,
                tip: str | None = None) -> Replay | None:
    """Apply the Task's selected patches against their original parents.

    Number the selected additions together so later picks can refer to an
    earlier record. If one patch needs human resolution, pass that patch and
    the rest to Git's sequencer with their filenames and provenance set.
    """
    if not picks or _blob(path, target, INDEX) is None:
        return None
    changes = [_run(path, 'diff', '--name-only', '-z', '--no-renames', f'{pick}^', pick).split('\0')
               for pick in picks]
    if not any(name.startswith(f'{FOLDER}/') for files in changes for name in files):
        return None
    published = _records(path, target)
    added = set()
    for pick in picks:
        added.update(set(_records(path, pick)) - set(_records(path, f'{pick}^')))
    incoming = sorted(added - set(published))
    if len({name[:4] for name in incoming}) != len(incoming):
        return None  # the selected patch history does not identify a unique record for each number
    following = max((int(name[:4]) for name in published), default=0) + 1
    mapping = {name: f'{number:04d}' + name[4:] for number, name in enumerate(incoming, following)
               if int(name[:4]) != number}
    replay = Replay(tip or target)
    for i, pick in enumerate(picks[prefix:], prefix):
        base, source = f'{pick}^', pick
        if mapping:
            # Rewrite the same paths on both sides. A change to a previously
            # picked record must address that record by its landing filename.
            base = _run(path, *_SCRATCH_IDENTITY, 'commit-tree',
                        _rewrite_tree(path, base, changes[i], mapping), '-m', 'Number a pick parent').strip()
            source = _picked_commit(path, pick, base, _rewrite_tree(path, source, changes[i], mapping))
        if not replay.pending:
            tree, conflicts, _ = _merge_tree(path, replay.tip, source, base, validate_index=i == len(picks) - 1)
            if not conflicts:
                replay.tip = _picked_commit(path, pick, replay.tip, tree, sign=_sign(path))
                continue
        if not mapping:
            source = _picked_commit(path, pick, base, _run(path, 'rev-parse', f'{source}^{{tree}}').strip())
        replay.pending.append(source)
    return replay


def _picked_commit(path: str, original: str, parent: str, tree: str, *,
                   sign: tuple[str, ...] = ()) -> str:
    name, email, date = _run(path, 'show', '-s', '--format=%an%x00%ae%x00%aI', original).strip().split('\0')
    message = _run(path, 'show', '-s', '--format=%B', original).rstrip()
    message += f'\n\n(cherry picked from commit {original})\n'
    env = {'GIT_AUTHOR_NAME': name, 'GIT_AUTHOR_EMAIL': email, 'GIT_AUTHOR_DATE': date}
    return _git(path, 'commit-tree', tree, '-p', parent, *sign,
                data=message.encode(), env=env)[1].decode().strip()


def consistent(path: str, target: str, tip: str) -> bool:
    """Check the final numbered records and index of a manually resolved ADR landing."""
    if _blob(path, target, INDEX) is None or not _run(path, 'diff', '--name-only', target, tip, '--', FOLDER):
        return True
    records = _record_texts(path, tip)
    index = _blob(path, tip, INDEX)
    return (set(_records(path, target)).issubset(records)
            and [int(name[:4]) for name in sorted(records)] == list(range(1, len(records) + 1))
            and all(parse(text)['number'] == name[:4] for name, text in records.items())
            and index is not None
            and not mismatches(index, records)
            and rebuild_log(index, records) == index)


# The index: docs/adr/README.md


def _sections(text: str) -> list[tuple[str, int, int]]:
    """(heading, first line, end line) of each ``## `` section, by line numbers."""
    lines = text.split('\n')
    heads = [i for i, line in enumerate(lines) if line.startswith('## ')]
    return [(lines[i][3:].strip(), i, (heads + [len(lines)])[n + 1]) for n, i in enumerate(heads)]


def _without_log_rows(text: str) -> str:
    lines = text.split('\n')
    for heading, start, end in _sections(text):
        if heading == 'Decision log':
            return '\n'.join(lines[:start] + [line for line in lines[start:end] if not LOG_ROW.match(line)]
                             + lines[end:])
    return text


def rebuild_log(text: str, records: dict[str, str], *sources: str) -> str:
    """``text`` with one Decision log row for each record, in number order:
    a row ``text`` or ``sources`` already has while it still matches its
    record (rows are written by hand, links in any order), else a new one."""
    kept: dict[str, list[str]] = {}
    for source in (text, *sources):
        for line in _log_rows(source):
            kept.setdefault(line[3:7], []).append(line)
    text = _without_log_rows(text)
    lines = text.split('\n')
    for heading, start, end in _sections(text):
        if heading != 'Decision log':
            continue
        rule = next((i for i in range(start, end) if lines[i].startswith('| ---')), None)
        if rule is None:
            raise ValueError('the Decision log has no table')
        rows = []
        for name in sorted(records):
            record = parse(records[name])
            rows.append(next((row for row in kept.get(name[:4], []) if _matches(row, name, record)),
                             _log_row(name, record)))
        return '\n'.join(lines[:rule + 1] + rows + lines[rule + 1:])
    raise ValueError('docs/adr/README.md has no Decision log')


def _log_rows(text: str) -> list[str]:
    lines = text.split('\n')
    for heading, start, end in _sections(text):
        if heading == 'Decision log':
            return [line for line in lines[start:end] if LOG_ROW.match(line)]
    return []


def _matches(row: str, name: str, record: dict) -> bool:
    """Whether a Decision log row says what ``tests/test_adr_records.py`` checks of its record."""
    match = re.match(r'^\| \[(\d{4})\]\(([^)]+)\) \| ([^|]+) \| ([^|]+) \| ([^|]+) \|$', row)
    if not match:
        return False
    _, target, date, status, title = match.groups()
    linked = {int(n) for n, _ in LINK.findall(status)}
    wanted = {int(n) for item in record['links'].get('Superseded by', []) + record['links'].get('Amended by', [])
              for n, _ in LINK.findall(item)}
    return (target == name and date == record['date'] and title == record['title']
            and status.split()[0] == record['status'] and linked == wanted)


def _log_row(name: str, record: dict) -> str:
    status = record['status']
    superseded, amended = record['links'].get('Superseded by', []), record['links'].get('Amended by', [])
    if superseded:
        status = 'Superseded by ' + ', '.join(superseded) + ('; amended by ' + ', '.join(amended) if amended else '')
    elif amended:
        status = 'Amended by ' + ', '.join(amended)
    return f"| [{name[:4]}]({name}) | {record['date']} | {status} | {record['title']} |"


def parse(text: str) -> dict:
    """A record's title, status, date and the links of its header fields."""
    if not text.startswith('---\n'):
        raise ValueError('a record starts with front matter')
    end = text.index('\n---\n', 4)
    title = next((line[6:].strip() for line in text[4:end].split('\n') if line.startswith('title:')), '')
    if title[:1] == '"':
        title = json.loads(title)
    elif title[:1] == "'":
        title = title[1:-1].replace("''", "'")
    fields: dict[str, list[str]] = {}
    current = None
    for line in text[end + 5:].lstrip('\n').split('\n'):
        if line.startswith('- ') and ':' in line:
            current, _, value = line[2:].partition(':')
            fields[current] = [value.strip()] if value.strip() else []
        elif line.startswith('  - ') and current:
            fields[current].append(line[4:])
        else:
            break
    links = {key: [match.group(0) for item in values if (match := LINK.match(item))]
             for key, values in fields.items()}
    label, _, decision = title.partition(' — ')
    return {'title': decision or title, 'number': label.removeprefix('ADR '), 'status': (fields.get('Status') or [''])[0],
            'date': (fields.get('Date') or [''])[0], 'links': links}


def mismatches(text: str, records: dict[str, str]) -> list[str]:
    """What the index says that its records do not: an empty list when
    *Current decisions* lists exactly the records in force, *Open
    proposals* exactly those proposed, each once."""
    statuses = {int(name[:4]): parse(body)['status'] for name, body in records.items()}
    lines = text.split('\n')
    found = []
    for heading, wanted in (('Current decisions', IN_FORCE), ('Open proposals', ('Proposed',))):
        span = next(((start, end) for title, start, end in _sections(text) if title == heading), None)
        if span is None:
            found.append(f'no {heading} section')
            continue
        listed = [int(match.group(1)) for line in lines[span[0]:span[1]] if (match := ENTRY.match(line))]
        expected = {number for number, status in statuses.items() if status in wanted}
        twice = sorted({n for n in listed if listed.count(n) > 1})
        if twice:
            found.append(f'{heading} lists ' + ', '.join(f'ADR {n:04d}' for n in twice) + ' twice')
        if missing := sorted(expected - set(listed)):
            found.append(f'{heading} misses ' + ', '.join(f'ADR {n:04d}' for n in missing))
        if extra := sorted(set(listed) - expected):
            found.append(f'{heading} lists ' + ', '.join(f'ADR {n:04d}' for n in extra) + ' it should not')
    return found


def merge_index(path: str, base: str, ours: str, theirs: str,
                *, amendments: dict[str, set[str]] | None = None) -> str | None:
    """The three-way merge of the index, its Decision log rows left out (the
    caller rebuilds them): Git's line merge, then each conflict whose lines
    are all index entries merged entry by entry. None when a conflict is
    anything else, or both sides changed the same entry differently."""
    texts = [_without_log_rows(text) for text in (ours, base, theirs)]
    merged = _merge_file(path, *texts)
    out, hunk, part = [], None, 0
    for line in merged.split('\n'):
        if line.startswith('<<<<<<< ') and hunk is None:
            hunk, part = ([], [], []), 0
        elif hunk is not None and line.startswith('||||||| ') and part == 0:
            part = 1
        elif hunk is not None and line == '=======' and part == 1:
            part = 2
        elif hunk is not None and line.startswith('>>>>>>> ') and part == 2:
            resolved = _merge_entries(*hunk, amendments=amendments or {})
            if resolved is None:
                return None
            out.extend(resolved)
            hunk = None
        elif hunk is not None:
            hunk[part].append(line)
        else:
            out.append(line)
    return None if hunk is not None else '\n'.join(out)


def _merge_entries(ours: list[str], base: list[str], theirs: list[str],
                   *, amendments: dict[str, set[str]]) -> list[str] | None:
    def keyed(lines):
        entries = {}
        for line in lines:
            match = ENTRY.match(line)
            if not match and line.strip():
                return None
            if match:
                if match.group(1) in entries:
                    return None
                entries[match.group(1)] = line
        return entries
    mine, before, other = keyed(ours), keyed(base), keyed(theirs)
    if mine is None or before is None or other is None:
        return None
    result = list(ours)
    for key, line in other.items():
        if key not in before:
            if key in mine and mine[key] != line:
                return None
            if key not in mine:
                last = max((i for i, kept in enumerate(result) if ENTRY.match(kept)), default=len(result) - 1)
                result.insert(last + 1, line)
                mine[key] = line
        elif line != before[key]:
            original, current = before[key], mine.get(key)
            if current == line:
                continue
            if current is None:
                return None
            if current != original:
                line = _merge_entry_amendments(original, current, line, amendments.get(key, set()))
                if line is None:
                    return None
            result[result.index(current)] = line
    for key, line in before.items():
        if key not in other:
            if key in mine and mine[key] != line:
                return None
            if key in mine:
                result.remove(line)
    return result


def _merge_entry_amendments(base: str, ours: str, theirs: str, allowed: set[str]) -> str | None:
    """Combine appended summaries only when the corresponding header links merged."""
    if not allowed or not ours.startswith(base) or not theirs.startswith(base):
        return None
    existing = {match[0] for match in LINK.finditer(base)}
    additions = [{match[0] for match in LINK.finditer(side[len(base):])} for side in (ours, theirs)]
    if not all(additions) or additions[0] & additions[1] or set.union(*additions) != allowed - existing:
        return None
    return ours + theirs[len(base):]


# Git plumbing


def _git(path: str, *args: str, data: bytes | None = None, ok=(0,),
         env: dict | None = None) -> tuple[int, bytes]:
    if (foreign := git_isolation.foreign_pack_option(args)) is not None:
        raise _error(f'{path}: refusing {foreign!r}: only Istaryo names the program at the other end '
                     'of a fetch or push')
    args = git_isolation.out_of_submodules(args)
    private = None
    if git_isolation.needs_drivers_off(args):
        # The repository's own settings only from a private copy (ADR 0424), and
        # no merge driver, filter or diff program they define (ADR 0387).
        _, listing = _git(path, *git_isolation.DRIVERS_QUERY, ok=(0, 1))

        def read(*query: str, stdin: bytes | None = None) -> tuple[int, bytes]:
            return _git(path, *query, data=stdin, ok=range(256))

        try:
            submodules = git_isolation.submodules_by_commit_settings(args, listing, read)
            # Counted after this process's own; the Dispatcher's command
            # numbers them from 0 again for git inside a WSL distribution,
            # whose own SSH and askpass variables count there (``_network``).
            inherited = _network(path) if _network else None
            env = {**(env or {}), **git_isolation.drivers_env(listing, args, {**os.environ, **(env or {})},
                                                              submodules, inherited_network=inherited)}
            args = git_isolation.pack_programs(args, listing)
        except git_isolation.SettingsRefused as error:
            raise _error(f'{path}: {error}') from None
        private = _private(path, args, listing)
        if private is None:  # no repository: its settings are the person's alone
            env.update(git_isolation.lazy_fetch_env(listing))
    elif args != git_isolation.DRIVERS_QUERY:
        env = {**(env or {}), **git_isolation.lazy_fetch_env(None)}
    try:
        proc = _execute(path, args, env=env or None, stdin=data, private=private)
    except git_isolation.NoHooksFileReplaced as error:
        raise _error(str(error)) from None
    if proc.returncode not in ok:
        lines = (proc.stderr or proc.stdout).decode('utf-8', 'replace').strip().splitlines()
        raise _error(lines[-1] if lines else f'git {git_isolation.subcommand(args)} exited with {proc.returncode}')
    return proc.returncode, proc.stdout


def _run(path: str, *args: str, data: bytes | None = None) -> str:
    return _git(path, *args, data=data)[1].decode('utf-8')


def _merge_base(path: str, one: str, other: str) -> str | None:
    code, out = _git(path, 'merge-base', one, other, ok=(0, 1))
    return out.decode().strip() if code == 0 else None


def _blob(path: str, commit: str, name: str) -> str | None:
    code, out = _git(path, 'cat-file', 'blob', f'{commit}:{name}', ok=(0, 128))
    if code or b'\0' in out:
        return None
    try:
        return out.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _mode(path: str, commit: str, name: str) -> str:
    return _run(path, 'ls-tree', commit, '--', name).split()[0]


def _write_blob(path: str, text: str) -> str:
    return _run(path, 'hash-object', '-w', '--stdin', data=text.encode('utf-8')).strip()


def _records(path: str, commit: str) -> list[str]:
    out = _run(path, 'ls-tree', '--name-only', '-z', commit, f'{FOLDER}/')
    return [name.rpartition('/')[2] for name in out.split('\0') if RECORD.match(name.rpartition('/')[2])]


def _record_texts(path: str, commit: str) -> dict[str, str]:
    """Every record's text at ``commit``, read with one ``git cat-file --batch``."""
    names = _records(path, commit)
    if not names:
        return {}
    out = _git(path, 'cat-file', '--batch', data=''.join(f'{commit}:{FOLDER}/{n}\n' for n in names).encode())[1]
    texts, at = {}, 0
    for name in names:
        newline = out.index(b'\n', at)
        header = out[at:newline].split()
        if len(header) < 3 or header[1] != b'blob':
            raise _error(f'could not read {FOLDER}/{name}')
        size = int(header[2])
        texts[name] = out[newline + 1:newline + 1 + size].decode('utf-8', 'replace')
        at = newline + 1 + size + 1
    return texts


# Identity for the one-file commits ``_merge_file`` writes and leaves for git's gc.
_SCRATCH_IDENTITY = ('-c', 'user.name=Imprint', '-c', 'user.email=imprint@localhost')


def _sign(path: str) -> tuple[str, ...]:
    """``commit-tree`` options that sign a published landing commit the way the
    project's own merges are signed: by its ``commit.gpgSign`` and key, with
    the person's signing program (ADRs 0394, 0395). Scratch commits omit this."""
    from .dispatch.merge_repo import signing
    return signing({'path': path}, path)


def _merge_file(path: str, ours: str, base: str, theirs: str) -> str:
    """Git's three-way line merge of three texts, conflicts in diff3 style:
    ``merge-tree`` on three one-file commits, the same line merge as
    ``git merge-file``. ``merge-file --object-id`` aborts in a linked
    worktree (git 2.53: "cannot reinitialize an already-initialized object
    directory"), where Land merges, and plain files would have to be written
    where a WSL distribution's git can read them (T-03cb9)."""
    commits = []
    for text in (ours, base, theirs):
        tree = _run(path, 'mktree', data=f'100644 blob {_write_blob(path, text)}\tfile\n'.encode()).strip()
        commits.append(_run(path, *_SCRATCH_IDENTITY, 'commit-tree', tree, '-m', 'merge-file').strip())
    code, out = _git(path, '-c', 'merge.conflictStyle=diff3', 'merge-tree', '--write-tree',
                     f'--merge-base={commits[1]}', commits[0], commits[2], ok=(0, 1))
    tree = out.decode('utf-8').split('\n', 1)[0].strip()
    return _run(path, 'cat-file', 'blob', f'{tree}:file')


def _edit_tree(path: str, tree: str | None, edits: dict[str, tuple[str, str] | None]) -> str | None:
    """``tree`` with each path set to (mode, blob) or removed (None); None for a tree left empty."""
    here, deeper = {}, {}
    for name, value in edits.items():
        head, _, rest = name.partition('/')
        if rest:
            deeper.setdefault(head, {})[rest] = value
        else:
            here[head] = value
    entries = {}
    if tree:
        for item in _git(path, 'ls-tree', '-z', tree)[1].split(b'\0'):
            if item:
                meta, name = item.split(b'\t', 1)
                mode, kind, oid = meta.decode().split()
                entries[name.decode('utf-8', 'surrogateescape')] = (mode, kind, oid)
    for name, value in here.items():
        if value is None:
            entries.pop(name, None)
        else:
            entries[name] = (value[0], 'blob', value[1])
    for name, sub in deeper.items():
        current = entries.get(name)
        subtree = _edit_tree(path, current[2] if current and current[1] == 'tree' else None, sub)
        if subtree:
            entries[name] = ('040000', 'tree', subtree)
        else:
            entries.pop(name, None)
    if not entries:
        return None
    data = b''.join(f'{mode} {kind} {oid}\t'.encode() + name.encode('utf-8', 'surrogateescape') + b'\0'
                    for name, (mode, kind, oid) in entries.items())
    return _run(path, 'mktree', '-z', data=data).strip()
