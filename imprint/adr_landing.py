"""The merge path owns ADR landing (ADR 0305).

A branch writes its decision records as ``docs/adr/NNNN-slug.md`` with the
next number free on its base, and adds them to ``docs/adr/README.md``, so
branches worked in parallel take the same numbers and append to the same
rows of the index. Whoever merges a branch into its base fixes both, with
this module: Land's deploy (``deploy._merge_and_push``) and a person merging
by hand (``scripts/land-adrs.py``).

- The branch's new records are numbered after the base's highest, in their
  own order, by a commit on top of the branch that renames them and rewrites
  their titles, links and ``ADR NNNN`` mentions in the files the branch
  changed. Records the base already has never change.
- The merge resolves the index: entries of *Current decisions* and *Open
  proposals* are merged record by record, and the *Decision log* is rebuilt
  from the records. Any other conflict, or an index that still does not
  match the records, is left to a person or a landing session.

Everything is built with Git's plumbing, without a working tree, so the
result is a commit the caller can push or fast-forward to.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field

FOLDER = 'docs/adr'
INDEX = f'{FOLDER}/README.md'
RECORD = re.compile(r'^(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$')
ENTRY = re.compile(r'^- \[ADR (\d{4})\]\(')
LOG_ROW = re.compile(r'^\| \[\d{4}\]\(')
LINK = re.compile(r'\[ADR (\d{4})\]\((\d{4}-[a-z0-9-]+\.md)\)')
# "ADR 0305", "ADRs 0305 and 0306", "ADRs 0305-0307, 0310": every number in such a run.
MENTION = re.compile(r'\bADRs?(?:\s|&nbsp;)+\d{4}\b(?!-[a-z])'
                     r'(?:(?:\s*[-–,/]\s*|\s+(?:and|or|to)\s+)\d{4}\b(?!-[a-z]))*')
NUMBER = re.compile(r'\b\d{4}\b')
IN_FORCE = ('Accepted', 'Amended')
TIMEOUT = 60


class GitFailed(RuntimeError):
    """git could not run, or refused."""


def _plain(path: str, *args: str) -> tuple[list[str], dict]:
    return ['git', '-C', path, *args], {}


_command, _error = _plain, GitFailed


def configure(command, error: type[Exception]) -> None:
    """Run git through ``command(path, *args) -> (argv, options)`` and raise
    ``error`` when it fails: the Dispatcher's, which runs git where a folder
    lives (inside its WSL distribution on a Windows runtime)."""
    global _command, _error
    _command, _error = command, error


@dataclass
class Landing:
    """How a branch lands on a base: ``source`` is the commit to merge (the
    branch's own, or its records numbered on top of it), ``renumbered`` its
    records' old and new filenames, ``commit`` the merge when Git's only
    conflicts were the index, else ``conflicts`` what is left to resolve and
    ``index`` the index as resolved, when it could be."""
    source: str
    renumbered: dict[str, str] = field(default_factory=dict)
    commit: str | None = None
    conflicts: list[str] = field(default_factory=list)
    index: str | None = None


def land(path: str, target: str, work: str, message: str) -> Landing | None:
    """Land ``work`` on ``target`` in the repository at ``path``; None when
    ``target`` keeps no ADR index or ``work`` changed nothing in its folder,
    for an ordinary merge."""
    if _blob(path, target, INDEX) is None:
        return None
    base = _merge_base(path, target, work)
    if base and not _run(path, 'diff', '--name-only', base, work, '--', FOLDER).strip():
        return None
    renumbered = numbering(path, target, work, base)
    source = renumber(path, work, base, renumbered) if renumbered else work
    landing = Landing(source=source, renumbered=renumbered)
    code, out = _git(path, 'merge-tree', '--write-tree', '--name-only', '--no-messages', target, source, ok=(0, 1))
    tree, *conflicted = [line for line in out.decode().splitlines() if line.strip()]
    others = [name for name in conflicted if name != INDEX]
    records = _record_texts(path, tree)
    if INDEX in conflicted:
        merged_base = _merge_base(path, target, source)
        text = merge_index(path, (_blob(path, merged_base, INDEX) or '') if merged_base else '',
                           _blob(path, target, INDEX) or '', _blob(path, source, INDEX) or '')
    else:
        text = _blob(path, tree, INDEX)
    sides = [_blob(path, target, INDEX) or '', _blob(path, source, INDEX) or '']
    index = rebuild_log(text, records, *sides) if text is not None and not others else None
    if index is not None and mismatches(index, records):
        index = None
    landing.index = index
    if others or index is None:
        landing.conflicts = conflicted if code else [INDEX]
        return landing
    if index != _blob(path, tree, INDEX):
        tree = _edit_tree(path, tree, {INDEX: ('100644', _write_blob(path, index))})
    landing.commit = _run(path, 'commit-tree', tree, '-p', target, '-p', source, '-m', message).strip()
    return landing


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
    numbers = {old[:4]: new[:4] for old, new in renumbered.items()}
    text = MENTION.sub(lambda match: NUMBER.sub(lambda n: numbers.get(n.group(0), n.group(0)), match.group(0)),
                       text)
    names = re.compile(r'(?<![\w-])(' + '|'.join(map(re.escape, renumbered)) + r')')
    return names.sub(lambda match: renumbered[match.group(1)], text)


def renumber(path: str, work: str, base: str | None, renumbered: dict[str, str]) -> str:
    """A commit on top of ``work`` that gives its records their landing
    numbers. Only files ``work`` changed since ``base`` are rewritten: a
    number new on the branch can be mentioned only by the branch's lines."""
    changed = _run(path, 'diff', '--name-only', '-z', '--no-renames', '--diff-filter=d', base, work).split('\0') \
        if base else _run(path, 'ls-tree', '-r', '--name-only', '-z', work).split('\0')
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
    tree = _edit_tree(path, _run(path, 'rev-parse', f'{work}^{{tree}}').strip(), edits)
    moves = ', '.join(f'{old[:4]} → {new[:4]}' for old, new in renumbered.items())
    return _run(path, 'commit-tree', tree, '-p', work, '-m',
                f'docs(adr): number the records as they land ({moves})').strip()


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
    return {'title': title.split(' — ', 1)[-1], 'status': (fields.get('Status') or [''])[0],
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


def merge_index(path: str, base: str, ours: str, theirs: str) -> str | None:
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
            resolved = _merge_entries(*hunk)
            if resolved is None:
                return None
            out.extend(resolved)
            hunk = None
        elif hunk is not None:
            hunk[part].append(line)
        else:
            out.append(line)
    return None if hunk is not None else '\n'.join(out)


def _merge_entries(ours: list[str], base: list[str], theirs: list[str]) -> list[str] | None:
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
            if mine.get(key) != before[key]:
                if mine.get(key) == line:
                    continue
                return None
            result[result.index(before[key])] = line
    for key, line in before.items():
        if key not in other:
            if key in mine and mine[key] != line:
                return None
            if key in mine:
                result.remove(line)
    return result


# Git plumbing


def _git(path: str, *args: str, data: bytes | None = None, ok=(0,)) -> tuple[int, bytes]:
    argv, options = _command(path, *args)
    try:
        proc = subprocess.run(argv, input=data, capture_output=True, timeout=TIMEOUT, check=False, **options)
    except FileNotFoundError:
        raise _error(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise _error(f'git did not answer within {TIMEOUT:g} seconds on {path}') from None
    if proc.returncode not in ok:
        lines = (proc.stderr or proc.stdout).decode('utf-8', 'replace').strip().splitlines()
        raise _error(lines[-1] if lines else f'git {args[0]} exited with {proc.returncode}')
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
