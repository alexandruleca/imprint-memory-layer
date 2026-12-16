"""Skills and personas in the folders the clients read (ADRs 0169, 0171).

The CLI's clients table says, for each client, the folders it reads skills
and personas from, in the order it prefers them, and how its persona folders
hold one (``imprint clients --json``: ``skills``, ``personas`` and
``persona_format``). ``apply`` writes every active item into the fewest
folders that reach every connected client: a client that already reads a
chosen folder gets nothing more, so an item shows up once in it wherever
possible. Folders listed as ``require_skills`` (Cursor's own) are written
too, even when another chosen folder already reaches that client. A persona
sits in Codex's folder as a TOML agent file and everywhere else as it is
kept (``registry_formats``).

A folder Imprint writes into holds ``.imprint-managed.json``: the items it
wrote there, by name, with the content hash of what it wrote, and
``builtin`` for a built-in skill of the release (ADR 0213). That makes
three rules hold:

- Imprint never writes over or removes what it did not write. A folder of
  the same name it did not write is reported, and can be adopted.
- An item changed in the client (by hand, or by a client's own skill tools)
  is taken back into the registry, so it reaches every device. When the
  registry changed meanwhile too, the newer change wins and the other stays
  in this device's history. An edit that does not validate is left in place,
  untouched, until it does. A built-in changed there becomes its fork.
- An item removed in Imprint, or a folder no connected client reads any
  more, is removed from that folder only while it still holds what Imprint
  wrote. One removed in the client is written again: Imprint is where items
  are removed.

On a Windows runtime, a client registered in a WSL profile (``imprint wsl
setup``) is a client of its own here, reading the same folders in that
profile's home (``wsl`` in the clients table; ADR 0301). Reading a stopped
distribution's files starts it, so its folders are left as they are, and
remembered, until it runs. A profile registered for a named Linux user is
read and written as that user inside the distribution: a UNC path alone
runs as the default user and cannot reach a private home.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

from . import config, registry
from .registry_formats import FORMATS, MARKDOWN, SUFFIX, parsed, rendered
from .wsl_user_fs import UserFS

MANIFEST = '.imprint-managed.json'
# The folders this device wrote into, so one no client reads any more is
# cleaned even after the client that read it is gone.
KNOWN = 'registry-folders.json'
REPORT = 'registry-report.json'
LOCK = 'registry-files.lock'
LOCK_WAIT = 60.0
# How often the dashboard takes back edits made in the clients' folders.
INTERVAL = 300.0
_TEMPORARY = '.imprint-tmp'
_LOCK = threading.Lock()
log = logging.getLogger(__name__)


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _runtime() -> str:
    return str(config.get_data_dir().resolve())


def place(kind: str, folder, name: str, fmt: str = MARKDOWN) -> Path:
    """Where an item of that name sits in a folder: a skill's folder, or a
    persona's ``<name>.md`` (``<name>.toml`` in Codex's)."""
    return Path(folder) / (name if kind == 'skill' else f'{name}{SUFFIX[fmt]}')


# ── Which folders ─────────────────────────────────────────────────

def _folders(kind: str, client: dict) -> list[str]:
    """The folders a client reads items of a kind from, preferred first. A
    client whose persona format this runtime does not know reads none."""
    if kind == 'skill':
        return [f for f in client.get('skills') or [] if f]
    if (client.get('persona_format') or MARKDOWN) not in FORMATS:
        return []
    folders = client.get('personas') or []
    return [folders] if isinstance(folders, str) else [f for f in folders if f]


def formats(clients: list[dict]) -> dict[str, str]:
    """The format of each persona folder the clients read, by folder key."""
    found: dict[str, str] = {}
    for client in clients:
        for folder in _folders('persona', client):
            found.setdefault(_key(folder), client.get('persona_format') or MARKDOWN)
    return found


def plan(clients: list[dict]) -> dict[str, list[str]]:
    """The folders to write each kind into, for the connected clients.

    Clients that read the fewest folders choose first; a client that reads a
    folder already chosen adds none, and otherwise its preferred one. Folders
    in ``require_skills`` are always added too (Cursor's own; ADR 0300)."""
    connected = [c for c in clients if c.get('connected')]
    targets: dict[str, list[str]] = {}
    for kind in registry.KINDS:
        chosen: list[str] = []
        for client in sorted((c for c in connected if _folders(kind, c)), key=lambda c: len(_folders(kind, c))):
            keys = {_key(folder) for folder in chosen}
            if not any(_key(folder) in keys for folder in _folders(kind, client)):
                chosen.append(_folders(kind, client)[0])
        if kind == 'skill':
            keys = {_key(folder) for folder in chosen}
            for client in connected:
                for folder in client.get('require_skills') or []:
                    if folder and _key(folder) not in keys:
                        chosen.append(folder)
                        keys.add(_key(folder))
        targets[kind] = chosen
    return targets


def readers(kind: str, folder, clients: list[dict]) -> list[str]:
    """The connected clients that read this folder, by label."""
    key = _key(folder)
    return [client.get('label') or client.get('name') for client in clients
            if client.get('connected') and key in {_key(f) for f in _folders(kind, client)}]


def expand(clients: list[dict]) -> list[dict]:
    """The clients, and each WSL profile a client is registered in as a
    connected client of its own, with its ``distribution`` and ``user``
    (ADR 0301). Expanding twice changes nothing."""
    expanded = []
    for client in clients:
        expanded.append({key: value for key, value in client.items() if key != 'wsl'})
        for profile in client.get('wsl') or []:
            distribution = profile.get('distribution') if isinstance(profile, dict) else None
            if not distribution:
                continue
            entry = {'name': client.get('name'), 'connected': True, 'distribution': distribution,
                     'label': profile.get('label') or f"{client.get('label') or client.get('name')} "
                                                       f'in WSL {distribution}',
                     'skills': profile.get('skills') or [], 'personas': profile.get('personas') or [],
                     'require_skills': profile.get('require_skills') or [],
                     'persona_format': client.get('persona_format') or ''}
            if profile.get('user'):
                entry['user'] = profile['user']
            expanded.append(entry)
    return expanded


def _places(clients: list[dict]) -> dict[str, str]:
    """The WSL distribution of each folder the clients read in one, by folder key."""
    return {key: distro for key, (distro, _) in _identities(clients).items()}


def _identities(clients: list[dict]) -> dict[str, tuple[str, str]]:
    """``(distribution, user)`` of each WSL folder the clients read, by folder
    key. ``user`` is empty when the registration is the distribution's default."""
    found: dict[str, tuple[str, str]] = {}
    for client in clients:
        if client.get('distribution'):
            identity = (client['distribution'], client.get('user') or '')
            for kind in registry.KINDS:
                for folder in _folders(kind, client):
                    found[_key(folder)] = identity
            for folder in client.get('require_skills') or []:
                if folder:
                    found[_key(folder)] = identity
    return found


def _distribution(folder, places: dict[str, str]) -> str | None:
    """The WSL distribution a folder is in; None for this computer's own."""
    from .wsl_paths import windows_to_linux
    located = windows_to_linux(str(folder))
    return places.get(_key(folder)) or (located[0] if located else None)


def _access(folder, identities: dict[str, tuple[str, str]]) -> UserFS | None:
    """Filesystem access as the folder's registered Linux user, when it has one.
    The default user's folders keep ordinary path I/O (UNC is that user)."""
    identity = identities.get(_key(folder))
    if not identity or not identity[1]:
        return None
    return UserFS(identity[0], identity[1], str(folder))


def _running() -> list[str] | None:
    from .wsl_paths import running_distributions
    return running_distributions()


def _stopped(distributions) -> set[str]:
    """Those of the distributions that are not running, or all of them when
    WSL cannot say: looking into a stopped one starts it."""
    distributions = {d for d in distributions if d}
    if not distributions:
        return set()
    running = _running()
    if running is None:
        return distributions
    running = {name.lower() for name in running}
    return {d for d in distributions if d.lower() not in running}


def _clients() -> list[dict]:
    from .commands import clients
    return expand(clients())


# ── Reading and writing items on disk ─────────────────────────────

def _text(data: bytes, name: str) -> str:
    if len(data) > registry.MAX_FILE:
        raise ValueError(f'{name} is {len(data):,} bytes; a file may have at most {registry.MAX_FILE:,}')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f'{name} is not UTF-8 text: Istaryo keeps text files only') from None


def _read_bytes(path: Path, fs: UserFS | None) -> bytes:
    return fs.read_bytes(path) if fs else path.read_bytes()


def _is_file(path: Path, fs: UserFS | None) -> bool:
    return fs.is_file(path) if fs else path.is_file()


def _is_dir(path: Path, fs: UserFS | None) -> bool:
    return fs.is_dir(path) if fs else path.is_dir()


def _mtime(path: Path, fs: UserFS | None) -> float:
    if fs:
        value = fs.mtime(path)
        if value is None:
            raise FileNotFoundError(path)
        return value
    return path.stat().st_mtime


def read(kind: str, path, fs: UserFS | None = None) -> dict[str, str] | None:
    """An item's files as the registry keeps them, read from a client's
    folder; None when it is not there. ValueError when it cannot be kept."""
    path = Path(path)
    if kind == 'persona':
        return {registry.MAIN['persona']: _text(_read_bytes(path, fs), path.name)} if _is_file(path, fs) else None
    if not _is_dir(path, fs):
        return None
    files: dict[str, str] = {}
    if fs:
        relatives = fs.walk_files(path)
        for relative in relatives:
            name = Path(relative).name
            if any(part in registry.IGNORED for part in Path(relative).parts) or name.endswith(_TEMPORARY):
                continue
            if len(files) >= registry.MAX_FILES:
                raise ValueError(f'{path.name} holds more than {registry.MAX_FILES} files')
            files[relative] = _text(_read_bytes(path / relative, fs), name)
        return files
    for file in sorted(path.rglob('*')):
        relative = file.relative_to(path)
        if (any(part in registry.IGNORED for part in relative.parts) or not file.is_file()
                or file.name.endswith(_TEMPORARY)):
            continue
        if len(files) >= registry.MAX_FILES:
            raise ValueError(f'{path.name} holds more than {registry.MAX_FILES} files')
        files[relative.as_posix()] = _text(file.read_bytes(), file.name)
    return files


def _write_file(path: Path, text: str, fs: UserFS | None = None) -> None:
    if fs:
        fs.write_bytes(path, text.encode('utf-8'))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}{_TEMPORARY}')
    temporary.write_bytes(text.encode('utf-8'))
    os.replace(temporary, path)


def _write(kind: str, path: Path, files: dict[str, str], fs: UserFS | None = None) -> None:
    if kind == 'persona':
        _write_file(path, files[registry.MAIN['persona']], fs)
        return
    if fs:
        fs.mkdir(path)
        for relative, text in files.items():
            _write_file(path / relative, text, fs)
        existing = fs.walk_files(path)
        removed_dirs: set[str] = set()
        for relative in existing:
            parts = Path(relative).parts
            if any(part in registry.IGNORED for part in parts):
                continue
            if relative not in files:
                fs.unlink(path / relative)
                for depth in range(len(parts) - 1, 0, -1):
                    removed_dirs.add(str(Path(*parts[:depth])))
        for relative in sorted(removed_dirs, key=lambda p: p.count('/'), reverse=True):
            fs.rmdir_empty(path / relative)
        return
    path.mkdir(parents=True, exist_ok=True)
    for relative, text in files.items():
        _write_file(path / relative, text)
    # Files the item no longer has go, then the folders they leave empty.
    for file in sorted(path.rglob('*'), reverse=True):
        relative = file.relative_to(path)
        if any(part in registry.IGNORED for part in relative.parts):
            continue
        if file.is_file() and relative.as_posix() not in files:
            file.unlink()
        elif file.is_dir() and not any(file.iterdir()):
            file.rmdir()


def _remove(kind: str, path: Path, fs: UserFS | None = None) -> None:
    if fs:
        if kind == 'persona':
            fs.unlink(path)
        elif fs.is_dir(path):
            fs.rmtree(path)
        return
    if kind == 'persona':
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _load(kind: str, folder, fs: UserFS | None = None) -> dict:
    """The folder's manifest; a fresh one when there is none. ValueError
    when it cannot be read or another runtime of Imprint wrote it."""
    path = Path(folder) / MANIFEST
    try:
        if fs is not None and not fs.is_file(path):
            return {'imprint': 1, 'kind': kind, 'runtime': _runtime(), 'items': {}}
        doc = json.loads(_text(_read_bytes(path, fs), MANIFEST))
    except FileNotFoundError:
        return {'imprint': 1, 'kind': kind, 'runtime': _runtime(), 'items': {}}
    except OSError as error:
        raise ValueError(f'{path} cannot be read ({error})') from None
    except ValueError as error:
        raise ValueError(f'{path} cannot be read ({error})') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('items'), dict):
        raise ValueError(f'{path} is not an Istaryo manifest')
    if doc.get('runtime') != _runtime():
        raise ValueError(f'{folder} is managed by another Istaryo installation ({doc.get("runtime")})')
    items = {}
    for name, entry in doc['items'].items():
        # A name is a path segment here: only valid item names are kept.
        if (isinstance(name, str) and registry.NAME.fullmatch(name) and isinstance(entry, dict)
                and registry._ID.fullmatch(str(entry.get('id'))) and isinstance(entry.get('hash'), str)):
            items[name] = _entry(entry['id'], entry['hash'], entry.get('builtin') is True)
    return {**doc, 'kind': kind, 'items': items}


def _entry(item_id: str, digest: str, builtin: bool) -> dict:
    """A manifest's record of one item it wrote; a built-in is marked."""
    return {'id': item_id, 'hash': digest, **({'builtin': True} if builtin else {})}


def _save(folder, doc: dict, fs: UserFS | None = None) -> None:
    path = Path(folder) / MANIFEST
    if not doc['items']:
        if fs:
            fs.unlink(path)
        else:
            path.unlink(missing_ok=True)
        return
    _write_file(path, json.dumps({'imprint': 1, 'kind': doc['kind'], 'runtime': doc['runtime'],
                                  'items': dict(sorted(doc['items'].items()))}, indent=2) + '\n', fs)


def _known_entries() -> list[dict]:
    try:
        entries = json.loads((config.get_data_dir() / KNOWN).read_text(encoding='utf-8'))
        return [e for e in entries if isinstance(e, dict) and e.get('kind') in registry.KINDS
                and isinstance(e.get('folder'), str) and e['folder'] and (e.get('format') or MARKDOWN) in FORMATS]
    except (OSError, ValueError, TypeError):
        return []


def _known() -> list[tuple[str, str, str]]:
    """``(kind, folder, format)`` of each folder this device wrote into."""
    return [(e['kind'], e['folder'], e.get('format') or MARKDOWN) for e in _known_entries()]


def _known_places() -> dict[str, str]:
    """The WSL distribution of each folder written into in one, by folder key."""
    return {_key(e['folder']): e['wsl'] for e in _known_entries() if isinstance(e.get('wsl'), str) and e['wsl']}


def _known_identities() -> dict[str, tuple[str, str]]:
    """``(distribution, user)`` of each WSL folder written into, by folder key."""
    found: dict[str, tuple[str, str]] = {}
    for entry in _known_entries():
        if isinstance(entry.get('wsl'), str) and entry['wsl']:
            found[_key(entry['folder'])] = (entry['wsl'], entry['user'] if isinstance(entry.get('user'), str) else '')
    return found


def _save_known(folders, identities: dict[str, tuple[str, str]] | None = None) -> None:
    path = config.get_data_dir() / KNOWN
    identities = identities or {}
    if folders:
        entries = []
        for kind, folder, fmt in folders:
            entry = {'kind': kind, 'folder': folder, **({'format': fmt} if fmt != MARKDOWN else {})}
            if identity := identities.get(_key(folder)):
                entry['wsl'] = identity[0]
                if identity[1]:
                    entry['user'] = identity[1]
            entries.append(entry)
        _write_file(path, json.dumps(entries, indent=2) + '\n')
    else:
        path.unlink(missing_ok=True)


class _FileLock:
    """Excludes other processes applying at the same time (the dashboard,
    the CLI and connect)."""

    def __enter__(self):
        from .queue_lock import try_lock
        self.path = config.get_data_dir() / LOCK
        deadline = time.monotonic() + LOCK_WAIT
        while (fd := try_lock(self.path)) is None:
            if time.monotonic() > deadline:
                raise RuntimeError('Another Istaryo process is writing skills; try again shortly')
            time.sleep(0.2)
        self.fd = fd
        return self

    def __exit__(self, *exc):
        from .queue_lock import unlock
        unlock(self.fd, self.path)


# ── Apply ─────────────────────────────────────────────────────────

def _take(item_id: str, files: dict[str, str], at: float, report: dict, path: Path) -> None:
    """Take an edit made in a client's folder into the registry: the newer
    of it and the registry's own change wins; the other is kept in history.
    ValueError when the edit is not a valid item."""
    item = registry.get(item_id)
    if item is None:
        raise LookupError(item_id)
    if at > item['updated_at']:
        registry.update(item_id, files=files, at=at)
        report['taken'].append(str(path))
    else:
        registry.keep_version(item_id, files, at)
        report['kept'].append(str(path))


def _fork(kind: str, name: str, files: dict[str, str], at: float, report: dict, path: Path) -> str:
    """Take an edit of a built-in made in a client's folder as its fork (ADR
    0213), or into the fork that holds its name already; returns the id the
    edit went to. ValueError when the edit is not a valid item."""
    holder = registry.find(name, kind)
    if holder['origin'] != registry.BUILTIN:
        _take(holder['id'], files, at, report, path)
        return holder['id']
    made = registry.create(kind, files)
    report['taken'].append(str(path))
    return made['id']


def apply(clients: list[dict] | None = None) -> dict:
    """Write the registry into the clients' folders and take back what was
    changed there. Returns what it did, the folders it left alone and why
    (``problems``), and those that wait for their WSL distribution to run
    (``waiting``). When the clients cannot be listed it raises, and nothing
    is written or removed."""
    with _LOCK, _FileLock():
        clients = expand(_clients() if clients is None else clients)
        targets = plan(clients)
        shapes = formats(clients)

        def shape(kind: str, folder: str) -> str:
            return shapes.get(_key(folder), MARKDOWN) if kind == 'persona' else MARKDOWN

        known = _known()
        identities = {**_known_identities(), **_identities(clients)}
        places = {key: distro for key, (distro, _) in identities.items()}
        report = {'folders': [{'kind': kind, 'folder': folder, 'clients': readers(kind, folder, clients),
                               **({'format': shape(kind, folder)} if shape(kind, folder) != MARKDOWN else {}),
                               **({'distribution': d} if (d := _distribution(folder, places)) else {}),
                               **({'user': identities[_key(folder)][1]}
                                  if identities.get(_key(folder), ('', ''))[1] else {})}
                              for kind in registry.KINDS for folder in targets[kind]],
                  'written': [], 'removed': [], 'taken': [], 'kept': [], 'problems': [], 'waiting': [],
                  'at': time.time()}
        wanted = {(kind, _key(folder)) for kind in registry.KINDS for folder in targets[kind]}
        folders: dict[tuple[str, str], tuple[str, str, str]] = {}
        for kind, folder, fmt in [(k, f, shape(k, f)) for k in registry.KINDS for f in targets[k]] + known:
            folders.setdefault((kind, _key(folder)), (kind, folder, fmt))
        # A stopped distribution's folders wait, untouched and remembered, until it runs.
        stopped = _stopped(_distribution(folder, places) for _, folder, _ in folders.values())
        paused = {key for key, (_, folder, _) in folders.items() if _distribution(folder, places) in stopped}
        for key in paused:
            kind, folder, _ = folders[key]
            report['waiting'].append({'kind': kind, 'folder': folder, 'distribution': _distribution(folder, places)})
        manifests: dict[tuple[str, str], dict] = {}
        unreadable: list[tuple[str, str, str]] = []
        access: dict[str, UserFS | None] = {}
        for key, (kind, folder, fmt) in folders.items():
            if key in paused:
                continue
            fs = access.setdefault(_key(folder), _access(folder, identities))
            try:
                manifests[key] = _load(kind, folder, fs)
            except ValueError as error:
                report['problems'].append({'path': folder, 'problem': str(error)})
                if (kind, folder, fmt) in known:
                    unreadable.append((kind, folder, fmt))
        held: set[tuple[str, str]] = set()

        # 1. Edits made in the clients come back first. A manifest records
        # what was written in the folder's own format.
        from . import board_device
        hidden = board_device.SKILLS if not board_device.enabled() else ()
        for key, doc in manifests.items():
            kind, folder, fmt = folders[key]
            fs = access.get(_key(folder))
            for name, entry in list(doc['items'].items()):
                path = place(kind, folder, name, fmt)
                try:
                    files = read(kind, path, fs)
                    if files is None or registry.MAIN[kind] not in files:
                        continue  # Removed in the client: written again below.
                    digest = registry.content_hash(kind, files)
                    if digest == entry['hash']:
                        continue
                    if kind == 'skill' and name in hidden:
                        # Do not turn a local edit into a synced fork while
                        # withdrawing managed Board skills from this device.
                        held.add((key[1], name))
                        continue
                    item = registry.get(entry['id'])
                    if item is None:
                        raise LookupError(entry['id'])
                    edited = parsed(kind, fmt, files, item['files'])
                    if kind == 'persona':
                        at = _mtime(path, fs)
                    elif fs:
                        at = max((_mtime(path / relative, fs) for relative in fs.walk_files(path)),
                                 default=_mtime(path, fs))
                    else:
                        at = max(f.stat().st_mtime for f in [path, *path.rglob('*')])
                    if item['origin'] == registry.BUILTIN:
                        doc['items'][name] = entry = _entry(_fork(kind, name, edited, at, report, path), digest, False)
                    else:
                        _take(entry['id'], edited, at, report, path)
                    entry['hash'] = digest
                except LookupError:
                    del doc['items'][name]  # Its item is unknown here: the folder is the user's now.
                except (OSError, ValueError) as error:
                    held.add((key[1], name))
                    report['problems'].append({'path': str(path), 'problem': f'{error}. Istaryo leaves it as it is '
                                                                             'until it is valid.'})

        # 2. Then each folder gets what its clients should have.
        active = {kind: registry.active(kind) for kind in registry.KINDS}
        for key, doc in manifests.items():
            kind, folder, fmt = folders[key]
            fs = access.get(_key(folder))
            _settle(kind, folder, fmt, doc, active[kind] if key in wanted else [], held, report, fs)
            try:
                _save(folder, doc, fs)
            except OSError as error:
                report['problems'].append({'path': folder, 'problem': f'The manifest could not be written: {error}'})
        _save_known([folders[key] for key, doc in manifests.items() if doc['items']] + unreadable
                    + [entry for entry in known if (entry[0], _key(entry[1])) in paused], identities)
        try:
            _write_file(config.get_data_dir() / REPORT, json.dumps(report, indent=2) + '\n')
        except OSError:
            pass
        return report


def _settle(kind: str, folder: str, fmt: str, doc: dict, items: list[dict], held: set, report: dict,
            fs: UserFS | None = None) -> None:
    managed = doc['items']
    by_name = {item['name']: item for item in items}
    folder_key = _key(folder)
    for name, entry in list(managed.items()):
        item = by_name.get(name)
        if (folder_key, name) in held or (item is not None and item['id'] == entry['id']):
            continue
        path = place(kind, folder, name, fmt)
        try:
            files = read(kind, path, fs)
            if files is not None and registry.content_hash(kind, files) == entry['hash']:
                _remove(kind, path, fs)
                report['removed'].append(str(path))
        except (OSError, ValueError) as error:
            report['problems'].append({'path': str(path), 'problem': f'Could not be removed: {error}'})
            continue
        del managed[name]
    for item in items:
        name = item['name']
        if (folder_key, name) in held:
            continue
        path = place(kind, folder, name, fmt)
        entry = managed.get(name)
        builtin = item['origin'] == registry.BUILTIN
        try:
            want = rendered(kind, fmt, item['files'])
            want_hash = registry.content_hash(kind, want)
            files = read(kind, path, fs)
            if files is not None:
                digest = registry.content_hash(kind, files)
                if digest == want_hash:
                    managed[name] = _entry(item['id'], want_hash, builtin)
                    continue
                if entry is None:
                    # What Imprint did not write may still be the item itself,
                    # in that folder's format: it is managed from then on.
                    try:
                        same = registry.content_hash(kind, parsed(kind, fmt, files, item['files'])) == item['hash']
                    except ValueError:
                        same = False
                    if same:
                        managed[name] = _entry(item['id'], digest, builtin)
                        continue
                    report['problems'].append({'path': str(path), 'problem': f'Istaryo did not write this {kind}, so it '
                                               'is left as it is: adopt it, or rename one of the two'})
                    continue
            _write(kind, path, want, fs)
        except (OSError, ValueError) as error:
            report['problems'].append({'path': str(path), 'problem': f'Could not be written: {error}'})
            continue
        managed[name] = _entry(item['id'], want_hash, builtin)
        report['written'].append(str(path))


def needed() -> bool:
    """Whether there is anything to apply: items, the release's built-in
    skills, or folders written before."""
    return (registry.exists() and bool(registry.manifest())) or bool(registry.builtins()) or bool(_known())


def apply_quietly(clients: list[dict] | None = None) -> dict | None:
    """``apply`` when there is anything to apply, logging instead of raising:
    for the dashboard's background pass and after a sync."""
    try:
        return apply(clients) if needed() else None
    except Exception as error:  # noqa: BLE001 - a background pass must not stop its caller
        log.warning('Skills and personas were not written to the clients: %s', error)
        return None


def last_report() -> dict | None:
    try:
        return json.loads((config.get_data_dir() / REPORT).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


async def loop() -> None:
    """The dashboard's pass: at start, then every INTERVAL seconds."""
    import asyncio
    while True:
        await asyncio.to_thread(apply_quietly)
        await asyncio.sleep(INTERVAL)


# ── Items found in the clients' folders ───────────────────────────

def found(clients: list[dict] | None = None) -> list[dict]:
    """Skills and personas in the connected clients' folders that Imprint
    did not write and does not hold, for the user to adopt."""
    clients = expand(_clients() if clients is None else clients)
    held = {(item['kind'], item['hash']) for item in registry.list_all(with_files=False)}
    shapes = formats(clients)
    identities = _identities(clients)
    places = {key: distro for key, (distro, _) in identities.items()}
    folders: dict[tuple[str, str], tuple[str, str, str]] = {}
    for client in clients:
        if not client.get('connected'):
            continue
        for kind in registry.KINDS:
            for folder in _folders(kind, client):
                fmt = shapes.get(_key(folder), MARKDOWN) if kind == 'persona' else MARKDOWN
                folders.setdefault((kind, _key(folder)), (kind, folder, fmt))
    results = []
    stopped = _stopped(_distribution(folder, places) for _, folder, _ in folders.values())
    for kind, folder, fmt in folders.values():
        if _distribution(folder, places) in stopped:
            continue  # Looking would start the distribution.
        fs = _access(folder, identities)
        try:
            managed = _load(kind, folder, fs)['items']
        except ValueError:
            managed = {}
        except OSError:
            continue  # its WSL helper could not read the folder: the other folders are still listed
        try:
            if fs:
                names = fs.listdir(folder) if fs.is_dir(folder) else []
                children = [Path(folder) / name for name in names]
            else:
                base = Path(folder)
                children = sorted(base.iterdir()) if base.is_dir() else []
        except OSError:
            continue
        for child in children:
            try:
                if kind == 'skill':
                    if not (_is_dir(child, fs) and _is_file(child / registry.MAIN['skill'], fs)) or child.name in managed:
                        continue
                    name = child.name
                else:
                    if not (_is_file(child, fs) and child.suffix == SUFFIX[fmt]) or child.stem in managed:
                        continue
                    name = child.stem
            except OSError:
                continue  # one candidate its WSL helper could not probe: the rest are still listed
            entry = {'kind': kind, 'name': name, 'path': str(child), 'folder': folder,
                     'clients': readers(kind, folder, clients), 'description': '', 'problem': '', 'format': fmt}
            try:
                files = parsed(kind, fmt, read(kind, child, fs))
                if (kind, registry.content_hash(kind, files)) in held:
                    continue
                valid = registry.validate(kind, files)
                entry.update(name=valid['name'], description=valid['description'])
            except (OSError, ValueError) as error:
                entry['problem'] = str(error)
            results.append(entry)
    return results


def adopt(path: str, kind: str, clients: list[dict] | None = None) -> dict:
    """Keep a skill or persona found in a client's folder in the registry.
    Only what ``found`` lists can be adopted; the folder stays where it is,
    and Imprint manages it from then on where it writes that kind."""
    clients = expand(_clients() if clients is None else clients)
    match = next((f for f in found(clients) if f['kind'] == kind and _key(f['path']) == _key(path)), None)
    if match is None:
        raise KeyError(path)
    if match['problem']:
        raise ValueError(match['problem'])
    fs = _access(match['folder'], _identities(clients))
    item = registry.create(kind, parsed(kind, match['format'], read(kind, path, fs)), origin='adopted')
    apply(clients)
    return item
