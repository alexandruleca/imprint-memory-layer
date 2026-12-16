"""Upkeep: what is already stored, brought up to date while nothing else
runs (ADR 0201).

When a release changes how memories are stored, the memories stored before
it keep the old form until something writes them again. Upkeep is the
background job's last step (after LLM tagging and Organize, ADRs 0067 and
0132): in the queue's idle slot it works through a list of steps, a piece at
a time, until only new memories are left to handle as they arrive. It runs
below the priority of everything else, rests between pieces, steps aside for
any queued job and stops after its share of a run; the next idle run goes
on where it stopped.

Steps, each finite, resumable and safe to repeat:

- ``timestamps`` (ADR 0200): memories received from a paired device before
  that fix were dated when they arrived; each takes back the time its origin
  device recorded it. Once per workspace.
- ``origins`` (ADR 0372): memories stored before write-path origin was stamped
  get an ``origin`` derived from ``source_type`` and ``source``. Once per
  workspace; does not need a sync history.
- ``note-journal``: back up pre-upgrade notes in the workspace journal.
  Once per workspace.
- ``provisional-vectors`` (ADR 0437): while ``sync.reembed_received`` is on,
  replace vectors from the other shipped runtime, one embedding call's worth
  at a time, so a queued job waits for that call at most (ADR 0471).
  Imports mark the workspace locally so polling never opens Qdrant.
- ``data-files`` (ADR 0195): data files this device indexed, still held as
  record chunks although ingest now keeps them whole, are indexed again from
  disk, one file at a time, as a refresh would. A file in a WSL distribution
  that is not running waits for it: reading the share would start it.
- ``search-first`` (ADR 0214): for each client that got the short rules
  block, whether its agents still search Imprint first, and the decision to
  keep the block or restore the full one (``search_first``). It belongs to
  the device, not a workspace, and never reads the vector store.
- ``board-projects`` (ADR 0226): Board Tasks whose project was stored as a
  folder (an agent's working directory) take the name of the project it
  holds, as one change by Imprint that syncs like any other. A folder this
  device cannot name waits a week, or until the Task's project changes. It
  reads the Board, never the vector store.
- ``run-temp`` (ADR 0324): the temp folders of Dispatched runs that are no
  longer under way, which the run's end did not remove (a crash, a file
  still in use), here and in each running WSL distribution runs started
  in. It belongs to the device and never reads the vector store.
- ``orphan-heads``: source snapshot heads no chunk backs that an
  interrupted move or purge left behind: a head of a source a purge
  excluded, and a head beside one of the same source under another
  project that chunks back, unless marked missing from disk (ADR 0196).
  Due when the sources held under several projects or the purge
  exclusions changed since its last pass.
- ``artifacts`` (ADR 0406): Artifacts whose latest Version, title,
  description or Project search does not hold yet (a Version a paired
  device published, the person's restore, an index a process ended before
  it finished) are indexed as ``artifact/<id>``, and a deleted one's source
  purged, one at a time. A Version waits until its files have all arrived;
  one that fails waits a week, or until the Artifact changes. It reads the
  Artifacts' stores, never the vector store, to know what is due.

A device-local ledger, ``data/upkeep.json``, keeps each workspace's finished
step versions, a step's resume point and the files a step could not handle
(retried after a week, or when the file changes), so no pass repeats work.
A later change to how memories are stored adds a step here, or raises a
step's version to run it once more everywhere.

``imprint upkeep`` runs what is due in the foreground; ``--dry-run`` says
what it would change.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from typing import Callable

from . import config

LEDGER = 'upkeep.json'
BUDGET_SECONDS = 600.0   # one background run's share; the next idle run goes on
REST = 1.0               # after each piece, rest this share of the time it took
REST_MAX = 30.0          # so a store slowed by upkeep's own writes gets time back (ADR 0205)
TIMEOUTS_BEFORE_FAILING = 3  # runs in a row the store may time out before a step counts as failed
RETRY_DAYS = 7           # a file a step could not handle is tried again after this
TOLERANCE = 60.0         # seconds an arrival may follow its origin's record time unrepaired
TIMESTAMPS_VERSION = 1
ORIGINS_VERSION = 1
NOTE_JOURNAL_VERSION = 1
PROVISIONAL = 'provisional-vectors'
_PAGE = 1000
_WRITE = 200             # points per payload write: each rewrites a point Qdrant may have to copy
_DUE_TTL = 30.0
_RUNNING_TTL = 60.0


# ── The ledger ────────────────────────────────────────────────────────

def _ledger_path():
    return config.get_data_dir() / LEDGER


def read() -> dict:
    try:
        data = json.loads(_ledger_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(LEDGER + '.tmp')
    temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding='utf-8')
    for attempt in range(5):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            # Windows refuses while a reader has the file open for a moment.
            if attempt == 4:
                raise
            time.sleep(0.2)


def _entry(ledger: dict, workspace: str, step: str) -> dict:
    return ledger.setdefault('workspaces', {}).setdefault(workspace, {}).setdefault(step, {})


def _time(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return float(value)
    return None


# ── A pass ────────────────────────────────────────────────────────────

class Pass:
    """One run over what is due: when to stop, the ledger, and resting."""

    def __init__(self, stop: Callable[[], bool] | None = None, *, budget: float | None = None,
                 dry_run: bool = False, background: bool = False, command: str = 'upkeep'):
        self._stop = stop or (lambda: False)
        self.command = command
        self.started = time.time()
        self._reported = 0.0
        self.deadline = time.monotonic() + budget if budget else None
        self.dry_run = dry_run
        self.background = background
        self.ledger = read()
        self.stopped = False       # a queued job, or the setting turned off
        self.out_of_time = False   # this run's share is used

    def halt(self) -> bool:
        if self._stop():
            self.stopped = True
        elif self.deadline is not None and time.monotonic() > self.deadline:
            self.out_of_time = True
        return self.stopped or self.out_of_time

    def rest(self, took: float) -> None:
        """In the background, pause as long as the piece took (a few seconds
        at most), so upkeep uses at most about half of what it could."""
        if not self.background:
            return
        end = time.monotonic() + min(REST_MAX, max(0.0, took) * REST)
        while time.monotonic() < end and not self._stop():
            time.sleep(min(0.5, max(0.0, end - time.monotonic())))

    def save(self) -> None:
        if not self.dry_run:
            _write(self.ledger)

    def progress(self, processed: int, total: int, unit: str, workspace: str) -> None:
        """The progress record the Queue page shows, at most once a second."""
        now = time.monotonic()
        if self.dry_run or (now - self._reported < 1.0 and processed < total):
            return
        self._reported = now
        from .progress import write_progress
        write_progress(self.command, processed, max(total, processed), processed, 0, self.started, [workspace],
                       phase='upkeep', unit=unit)


@dataclass(frozen=True)
class Step:
    name: str
    label: str
    due: Callable[[str, dict], bool]
    run: Callable[[str, dict, Pass], bool]   # True once finished; False when halted
    device: bool = False                     # once per device, with the active workspace's name
    vectors: bool = True                     # works on the workspace's collection, so needs it to exist


# ── timestamps (ADR 0200) ─────────────────────────────────────────────

_wal_scan: dict[tuple[str, tuple[bytes, ...]], tuple[int, bool]] = {}


def _paired(path) -> bool:
    """Whether the pairing store holds a pair. Read only: the API creates
    the store empty, so the file alone says nothing."""
    import sqlite3
    if not path.exists():
        return False
    try:
        conn = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=5)
        try:
            return conn.execute('SELECT 1 FROM pairs LIMIT 1').fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _logged(workspace: str, markers: tuple[bytes, ...]) -> bool:
    """Whether ``workspace``'s write log holds any of ``markers``. The log is
    read once per process, then only what was added to it."""
    path = config.wal_path(workspace)
    key = (str(path), markers)
    offset, found = _wal_scan.get(key, (0, False))
    if found:
        return True
    back = max(len(marker) for marker in markers)
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0  # the log was replaced
        with open(path, 'rb') as stream:
            stream.seek(max(0, offset - back))
            while not found:
                block = stream.read(1 << 20)
                if not block:
                    break
                found = any(marker in block for marker in markers)
                if not found and len(block) == 1 << 20:
                    stream.seek(stream.tell() - back)
    except OSError:
        return False
    _wal_scan[key] = (size, found)
    return found


def _received(workspace: str) -> bool:
    """Whether this device may hold memories live sync brought into
    ``workspace``: it paired with or trusted a device, or the workspace's
    write log records a sync import. A fresh store has nothing to date back,
    so it starts no background run for this step."""
    data = config.get_data_dir()
    if _paired(data / 'sync-pairs.sqlite3') or (data / 'trusted_devices.json').exists():
        return True
    return _logged(workspace, (b'"store_batch_precomputed"',))


# Every write that adds memories: store, store_batch, store_batch_precomputed, replace_source.
_STORE_MARKERS = (b'"op": "store', b'"op": "replace_source"', b'"op": "migrate"', b'"op": "import_snapshot"')


def _timestamps_due(workspace: str, entry: dict) -> bool:
    return int(entry.get('version') or 0) < TIMESTAMPS_VERSION and _received(workspace)


def _writes(changes: dict, size: int, key: str = 'timestamp'):
    """One page's writes of ``key``, a value per list of points, in requests
    of at most ``size`` points."""
    from qdrant_client import models as qm
    batch, count = [], 0
    for first, ids in changes.items():
        for start in range(0, len(ids), size):
            part = ids[start:start + size]
            if batch and count + len(part) > size:
                yield batch, count
                batch, count = [], 0
            batch.append(qm.SetPayloadOperation(set_payload=qm.SetPayload(payload={key: first}, points=part)))
            count += len(part)
    if batch:
        yield batch, count


def _timestamps_run(workspace: str, entry: dict, run: Pass) -> bool:
    from qdrant_client import models as qm
    from . import device, vectorstore as vs
    client, coll = vs._ensure_collection(workspace)
    me = device.current()['id']
    received = qm.Filter(must_not=[qm.FieldCondition(key='recorded_device.id', match=qm.MatchValue(value=me))])
    offset = entry.get('cursor')
    fixed = int(entry.get('fixed') or 0)
    total = int(client.count(coll, count_filter=received, exact=False).count or 0)
    seen = 0
    while True:
        if run.halt():
            entry.update(cursor=offset, fixed=fixed)
            run.save()
            return False
        started = time.monotonic()
        points, following = client.scroll(coll, scroll_filter=received, limit=_PAGE, offset=offset,
                                          with_payload=['timestamp', 'recorded_at', 'recorded_device'],
                                          with_vectors=False)
        now = time.time()
        changes: dict[float, list] = {}
        for point in points:
            payload = point.payload or {}
            origin = payload.get('recorded_device')
            recorded = _time(payload.get('recorded_at'))
            # Without an origin it was stored here before provenance existed.
            if not isinstance(origin, dict) or not origin.get('id') or recorded is None:
                continue
            first = min(recorded, now)
            stamp = _time(payload.get('timestamp'))
            if stamp is not None and stamp - first <= TOLERANCE:
                continue
            changes.setdefault(first, []).append(point.id)
        if run.dry_run:
            fixed += sum(len(ids) for ids in changes.values())
        for number, (operations, count) in enumerate(_writes(changes, _WRITE) if not run.dry_run else ()):
            # Between writes it may step aside; the page is read again from its
            # start, and the points already dated are passed over.
            if number and run.halt():
                entry.update(fixed=fixed)
                run.save()
                return False
            client.batch_update_points(coll, operations, wait=True)
            fixed += count
            entry.update(fixed=fixed)
        seen += len(points)
        run.progress(seen, total, 'memories', workspace)
        offset = following
        entry.update(cursor=offset, fixed=fixed)
        run.save()
        if offset is None:
            break
        run.rest(time.monotonic() - started)
    if run.dry_run:
        print(f'  would date {fixed:,} memories from paired devices to when they were first stored', flush=True)
        return True
    if fixed:
        vs._wal_log('upkeep_timestamps', workspace=workspace, count=fixed)
    entry.update(version=TIMESTAMPS_VERSION, cursor=None, fixed=fixed, done_at=time.time())
    run.save()
    print(f'  {fixed:,} memories from paired devices dated to when they were first stored', flush=True)
    return True


# ── data-files (ADR 0195) ─────────────────────────────────────────────

def _suffixes() -> tuple[str, ...]:
    from .data_files import FORMATS
    return tuple(FORMATS)


_running_cache: dict = {'at': 0.0, 'names': None}


def _running() -> set[str]:
    """Lower-case names of the WSL distributions running now (Windows only)."""
    if sys.platform != 'win32':
        return set()
    now = time.monotonic()
    if _running_cache['names'] is None or now - _running_cache['at'] > _RUNNING_TTL:
        from .wsl_paths import running_distributions
        _running_cache.update(at=now, names={name.lower() for name in running_distributions() or []})
    return _running_cache['names']


def _distribution(path: str) -> str | None:
    """The WSL distribution whose share holds ``path`` on a Windows runtime."""
    if sys.platform != 'win32':
        return None
    from .wsl_paths import windows_to_linux
    located = windows_to_linux(path)
    return located[0] if located else None


def _candidates(workspace: str, entry: dict, now: float) -> list[dict]:
    """This device's data files held as record chunks that ingest now keeps
    whole, from the snapshots alone: nothing on disk is read."""
    from . import data_files, device, source_snapshots
    me = device.current()['id']
    skipped = entry.get('skipped') or {}
    cutoff = now - RETRY_DAYS * 86400
    found = []
    for head in source_snapshots.files_ending(_suffixes(), workspace):
        origin = head['provenance']
        path = origin.get('source_path') or ''
        if head.get(source_snapshots.MISSING) or not path or not origin.get('source_path_local'):
            continue
        if (origin.get('source_device') or {}).get('id') != me:
            continue
        rel = origin.get('source_relative_path') or head['source'].split('/', 1)[-1]
        if head['data_format'] or not data_files.reason(rel, int(origin.get('source_size') or 0)):
            continue
        held = skipped.get(head['source'])
        if held and held.get('hash') == origin.get('source_hash') and float(held.get('at') or 0) >= cutoff:
            continue
        found.append({'source': head['source'], 'project': head['project'], 'path': path, 'rel': rel,
                      'hash': origin.get('source_hash') or ''})
    return found


def _data_signature(workspace: str) -> list:
    """What the candidates depend on: the data-file snapshots' count and
    latest update, and the settings that say which files are kept whole."""
    from . import source_snapshots
    from .config_schema import resolve
    return [*source_snapshots.signature(_suffixes(), workspace),
            str(resolve('ingest.data_files')[0]), int(resolve('ingest.data_file_min_kb')[0])]


def _data_due(workspace: str, entry: dict) -> bool:
    signature = _data_signature(workspace)
    if not signature[0]:
        return False  # no data file indexed in this workspace
    if signature != entry.get('checked'):
        return True
    waiting = {name.lower() for name in entry.get('waiting') or []}
    if waiting and waiting & _running():
        return True
    cutoff = time.time() - RETRY_DAYS * 86400
    return any(float(item.get('at') or 0) < cutoff for item in (entry.get('skipped') or {}).values())


def _chunks(workspace: str, source: str) -> int:
    from qdrant_client import models as qm
    from . import vectorstore as vs
    client, coll = vs._ensure_collection(workspace)
    return int(client.count(coll, count_filter=qm.Filter(must=[qm.FieldCondition(
        key='source', match=qm.MatchValue(value=source))]), exact=True).count)


def _data_run(workspace: str, entry: dict, run: Pass) -> bool:
    from . import data_files
    from .long_paths import os_path
    now = time.time()
    candidates = _candidates(workspace, entry, now)
    running = _running()
    waiting: set[str] = set()
    skipped = entry.setdefault('skipped', {})
    if candidates:
        print(f'  {len(candidates):,} data files to keep whole', flush=True)
    for index, candidate in enumerate(candidates):
        run.progress(index, len(candidates), 'files', workspace)
        if run.halt():
            run.save()
            return False
        source = candidate['source']
        distribution = _distribution(candidate['path'])
        if distribution and distribution.lower() not in running:
            waiting.add(distribution)
            continue
        started = time.monotonic()
        before = _chunks(workspace, source)
        try:
            if not os.path.isfile(os_path(candidate['path'])):
                raise FileNotFoundError('not on disk; a refresh marks it missing and keeps its snapshot')
            if run.dry_run:
                print(f'  would keep whole: {source} ({before:,} chunks now)', flush=True)
                continue
            stored = data_files.reindex(candidate['path'], candidate['rel'], candidate['project'], source, workspace)
        except Exception as error:  # noqa: BLE001 - one file never stops the others
            skipped[source] = {'hash': candidate['hash'], 'at': time.time(), 'why': str(error)[:300]}
            print(f'  {source}: left as it is: {error}', flush=True)
        else:
            skipped.pop(source, None)
            print(f'  {source}: {before:,} chunks -> {stored:,}, kept whole', flush=True)
        run.save()
        run.rest(time.monotonic() - started)
    if waiting:
        print(f'  Files in {", ".join(sorted(waiting))} wait until WSL runs it.', flush=True)
    # The scan retried every expired candidate or recorded its stopped WSL
    # distribution. Missing or ineligible heads must not wake every poll.
    cutoff = now - RETRY_DAYS * 86400
    entry['skipped'] = {key: item for key, item in skipped.items() if float(item.get('at') or 0) >= cutoff}
    entry['waiting'] = sorted(waiting)
    entry['checked'] = _data_signature(workspace)
    run.save()
    return True


# ── search-first (ADR 0214) ───────────────────────────────────────────

def _search_first_due(workspace: str, entry: dict) -> bool:
    from . import search_first
    return search_first.due()


def _search_first_run(workspace: str, entry: dict, run: Pass) -> bool:
    from . import search_first
    if run.dry_run:
        print('  would compare how often agents search Istaryo Imprint first', flush=True)
        return True
    for line in search_first.step():
        print(f'  {line}', flush=True)
    return True


# ── board-projects (ADR 0226) ─────────────────────────────────────────

def _board_folders(workspace: str, entry: dict) -> list[dict]:
    """The workspace's Tasks whose project is a folder, less those this
    device could not name in the last week, unless their project changed."""
    from . import tasks
    from .tasks.validation import is_folder
    now, waiting = time.time(), entry.get('waiting') or {}
    found = []
    for state in tasks.listing(archived=True, workspace=workspace):
        if not is_folder(state['project']):
            continue
        tried = waiting.get(state['id'])
        if (isinstance(tried, dict) and tried.get('project') == state['project']
                and now - (_time(tried.get('at')) or 0) < RETRY_DAYS * 86400):
            continue
        found.append(state)
    return found


def _board_due(workspace: str, entry: dict) -> bool:
    return bool(_board_folders(workspace, entry))


def _board_run(workspace: str, entry: dict, run: Pass) -> bool:
    from . import tasks
    from .tasks.actors import SYSTEM
    from .tasks.validation import folder_project
    waiting = entry.setdefault('waiting', {})
    for state in _board_folders(workspace, entry):
        if run.halt():
            return False
        name = folder_project(state['project'])
        if not name:
            waiting[state['id']] = {'project': state['project'], 'at': time.time()}
            print(f"  {state['id']}: no project found for {state['project']} on this device", flush=True)
        elif run.dry_run:
            print(f"  would name {state['id']}'s project {name}, not {state['project']}", flush=True)
        else:
            tasks.edit(state['id'], project=name, actor=SYSTEM, workspace=workspace)
            waiting.pop(state['id'], None)
            print(f"  {state['id']}: project {name}, not {state['project']}", flush=True)
        run.save()
    return True


# ── run-temp (ADR 0324) ───────────────────────────────────────────────

TEMP_RETRY_SECONDS = 6 * 3600  # a run temp folder that could not go is tried again after this


def _run_temp_leftovers(entry: dict) -> list:
    """The leftover run temp folders, less those that could not go within
    ``TEMP_RETRY_SECONDS``: one that keeps failing must not keep the
    background job starting again every poll."""
    from .dispatch import run_temp
    tried = entry.get('failed') or {}
    now = time.time()
    return [(place, run_id) for place, run_id in run_temp.leftovers()
            if now - (_time(tried.get(run_id)) or 0) >= TEMP_RETRY_SECONDS]


def _run_temp_due(workspace: str, entry: dict) -> bool:
    return bool(_run_temp_leftovers(entry))


def _run_temp_run(workspace: str, entry: dict, run: Pass) -> bool:
    from .dispatch import run_temp
    failed = entry.setdefault('failed', {})
    for place, run_id in _run_temp_leftovers(entry):
        if run.halt():
            return False
        where = f' in {place}' if place else ''
        if run.dry_run:
            print(f'  would remove the temp folder of ended run {run_id}{where}', flush=True)
            continue
        started = time.monotonic()
        if run_temp.remove(run_id, place):
            failed.pop(run_id, None)
            print(f'  removed the temp folder of ended run {run_id}{where}', flush=True)
        else:
            failed[run_id] = time.time()
            print(f'  could not remove the temp folder of ended run {run_id}{where}; '
                  f'tried again in {TEMP_RETRY_SECONDS // 3600} hours', flush=True)
        run.save()
        run.rest(time.monotonic() - started)
    return True


# ── orphan-heads ──────────────────────────────────────────────────────

ORPHANS = 'orphan-heads'


def _orphan_state(workspace: str) -> tuple[list[dict], list[dict]]:
    """The heads of sources held under more than one project, and the
    workspace's purge exclusions: the snapshot and policy databases alone."""
    from . import source_snapshots
    from .workspace_policy import exclusion_rules
    return source_snapshots.shared_heads(workspace), exclusion_rules(workspace)


def _orphan_signature(shared: list[dict], rules: list[dict]) -> str:
    """'' when no source is held twice and nothing is excluded; otherwise a
    digest that changes whenever either does."""
    if not shared and not rules:
        return ''
    return hashlib.sha256(json.dumps([shared, rules], sort_keys=True).encode('utf-8')).hexdigest()


def _orphans_due(workspace: str, entry: dict) -> bool:
    return _orphan_signature(*_orphan_state(workspace)) != (entry.get('checked') or '')


def _orphans_run(workspace: str, entry: dict, run: Pass) -> bool:
    """Remove the snapshot heads no chunk backs that an interrupted move or
    purge left: a head of a source a purge excluded, and a head beside one
    of the same source under another project that chunks do back, unless
    it is marked missing from disk (ADR 0196). Nothing else: a head without
    chunks on its own may be a paired device's copy of a file gone from its
    disk, which arrives without the mark and keeps it restorable here."""
    from . import source_snapshots as ss, vectorstore as vs
    from .workspace_policy import record_excluded
    shared, rules = _orphan_state(workspace)
    excluded = [head for head in ss.list_files(workspace)
                if record_excluded({**head['provenance'], 'source': head['source']}, rules)] if rules else []
    groups: dict[str, list[dict]] = {}
    for head in shared:
        groups.setdefault(head['source'], []).append(head)
    removed: set[tuple[str, str]] = set()
    total, done = len(excluded) + len(groups), 0

    def remove(head: dict, why: str, *, purged: bool) -> None:
        where = f"{head['source']} in {head['project'] or '(no project)'}"
        if run.dry_run:
            print(f'  would remove the snapshot of {where}: {why}', flush=True)
        elif ss.discard(head, workspace, forget_associations=purged):
            removed.add((head['project'], head['source']))
            print(f'  removed the snapshot of {where}: {why}', flush=True)

    for head in excluded:
        if run.halt():
            return False
        started = time.monotonic()
        held = vs.source_chunk_count(head['project'], head['source'], workspace)
        if held:
            print(f"  {head['source']} in {head['project'] or '(no project)'} is excluded but still has "
                  f'{held:,} chunks; purging it again removes them', flush=True)
        else:
            remove(head, 'its source was purged', purged=True)
        done += 1
        run.progress(done, total, 'sources', workspace)
        run.save()
        run.rest(time.monotonic() - started)
    for source, heads in groups.items():
        if run.halt():
            return False
        started = time.monotonic()
        held = {head['project']: vs.source_chunk_count(head['project'], source, workspace) for head in heads}
        if any(held.values()):
            for head in heads:
                if not held[head['project']] and head[ss.MISSING] is None \
                        and (head['project'], source) not in removed:
                    remove(head, 'its chunks are in ' + ', '.join(sorted(
                        project or '(no project)' for project, count in held.items() if count)), purged=False)
        done += 1
        run.progress(done, total, 'sources', workspace)
        run.save()
        run.rest(time.monotonic() - started)
    if run.dry_run:
        return True
    # What this pass checked, as the due check will read it: a head that
    # arrived meanwhile changes the signature and is checked next time.
    left = []
    for heads in groups.values():
        kept = [head for head in heads if (head['project'], head['source']) not in removed]
        if len(kept) > 1:
            left += kept
    entry['checked'] = _orphan_signature(left, rules)
    run.save()
    return True


def _origins_due(workspace: str, entry: dict) -> bool:
    """Schedule a one-time scan for a workspace with evidence of a write."""
    from . import source_snapshots

    return int(entry.get('version') or 0) < ORIGINS_VERSION and (
        _logged(workspace, _STORE_MARKERS) or source_snapshots.has_heads(workspace))


def _origins_run(workspace: str, entry: dict, run: Pass) -> bool:
    """Stamp ``origin`` on memories that lack it (ADR 0372)."""
    from qdrant_client import models as qm
    from . import origin as write_origin, vectorstore as vs
    client, coll = vs._ensure_collection(workspace)
    missing = qm.Filter(should=[
        qm.IsEmptyCondition(is_empty=qm.PayloadField(key='origin')),
        qm.FieldCondition(key='origin', match=qm.MatchValue(value='')),
    ])
    offset = entry.get('cursor')
    fixed = int(entry.get('fixed') or 0)
    total = int(client.count(coll, count_filter=missing, exact=False).count or 0)
    seen = 0
    while True:
        if run.halt():
            entry.update(cursor=offset, fixed=fixed)
            run.save()
            return False
        started = time.monotonic()
        points, following = client.scroll(
            coll, scroll_filter=missing, limit=_PAGE, offset=offset,
            with_payload=['origin', 'source_type', 'source', 'type'],
            with_vectors=False)
        by_origin: dict[str, list] = {}
        for point in points:
            payload = point.payload or {}
            if isinstance(payload.get('origin'), str) and payload['origin'] in write_origin.ORIGINS:
                continue
            by_origin.setdefault(write_origin.for_write(payload), []).append(point.id)
        if run.dry_run:
            fixed += sum(len(ids) for ids in by_origin.values())
        for number, (operations, count) in enumerate(_writes(by_origin, _WRITE, 'origin') if not run.dry_run else ()):
            # Between writes it may step aside; the page is read again from its
            # start, and the points already stamped no longer match.
            if number and run.halt():
                entry.update(fixed=fixed)
                run.save()
                return False
            client.batch_update_points(coll, operations, wait=True)
            fixed += count
            entry.update(fixed=fixed)
        seen += len(points)
        run.progress(seen, max(total, seen), 'memories', workspace)
        offset = following
        entry.update(cursor=offset, fixed=fixed)
        run.save()
        if offset is None:
            break
        run.rest(time.monotonic() - started)
    if run.dry_run:
        print(f'  would stamp write-path origin on {fixed:,} memories', flush=True)
        return True
    if fixed:
        vs._wal_log('upkeep_origins', workspace=workspace, count=fixed)
    entry.update(version=ORIGINS_VERSION, cursor=None, fixed=fixed, done_at=time.time())
    run.save()
    print(f'  {fixed:,} memories stamped with write-path origin', flush=True)
    return True


def _notes_due(workspace: str, entry: dict) -> bool:
    from . import qdrant_runner

    if int(entry.get('version') or 0) >= NOTE_JOURNAL_VERSION:
        return False
    # Fresh managed installations should not start Qdrant for an empty backfill.
    folder = qdrant_runner._storage_dir() / 'collections' / config.collection_name(workspace)
    return qdrant_runner.DISABLE_SPAWN or folder.is_dir() or _logged(workspace, _STORE_MARKERS)


def _notes_run(workspace: str, entry: dict, run: Pass) -> bool:
    from . import note_journal, vectorstore as vs

    client = vs._get_client()
    coll = config.collection_name(workspace)
    if not client.collection_exists(coll):
        unloaded = vs._unloaded_on_disk(coll)
        # A folder whose creation stopped before it held a point has no note to
        # back up, and the next write sets it aside; failing here would pause
        # every background job for a workspace nobody may write to again.
        if unloaded is not None and not vs._never_written(unloaded):
            raise vs.CollectionUnavailableError(coll, unloaded)
        entry.update(version=NOTE_JOURNAL_VERSION, cursor=None, fixed=0, done_at=time.time())
        run.save()
        return True
    client, coll = vs._ensure_collection(workspace)
    offset = entry.get('cursor')
    fixed = int(entry.get('fixed') or 0)
    total = client.count(coll, exact=False).count
    seen = 0
    while not run.halt():
        started = time.monotonic()
        points, offset = client.scroll(
            coll, limit=_WRITE, offset=offset, with_payload=['_mid', 'source_format'], with_vectors=False)
        fixed += note_journal.backfill_page(
            (point.payload['_mid'] for point in points if note_journal.is_note(point.payload)),
            workspace, dry_run=run.dry_run)
        seen += len(points)
        run.progress(seen, max(total, seen), 'memories', workspace)
        entry.update(cursor=offset, fixed=fixed)
        if offset is None:
            entry.update(version=NOTE_JOURNAL_VERSION, done_at=time.time())
            run.save()
            verb = 'would journal' if run.dry_run else 'journaled'
            print(f'  {verb} {fixed:,} existing notes', flush=True)
            return True
        run.save()
        run.rest(time.monotonic() - started)
    return False


# ── provisional-vectors (ADR 0437) ────────────────────────────────────

def _provisional_path(workspace: str):
    return config.get_data_dir() / f'provisional-vectors-{workspace}'


def received_provisional(workspace: str) -> None:
    """Signal a new batch without racing a pass writing its copy of the ledger."""
    path = _provisional_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(os.urandom(16).hex(), encoding='ascii')
    reset()


def _provisional_marker(workspace: str) -> str:
    try:
        return _provisional_path(workspace).read_text(encoding='ascii')
    except FileNotFoundError:
        return ''


def _provisional_due(workspace: str, entry: dict) -> bool:
    from .config_schema import resolve
    marker = _provisional_marker(workspace)
    return bool(marker and marker != entry.get('checked') and resolve('sync.reembed_received')[0])


def _provisional_run(workspace: str, entry: dict, run: Pass) -> bool:
    from . import embeddings, vectorstore as vs
    from .config_schema import resolve

    # A concurrent import may sort before our cursor. Acknowledge only
    # the marker we saw before starting, so that import gets another pass.
    marker = _provisional_marker(workspace)
    client, coll = vs._ensure_collection(workspace)
    pending = vs.provisional_filter()
    total = client.count(coll, count_filter=pending, exact=run.dry_run).count
    if run.dry_run:
        print(f'  would re-embed {total:,} provisional vectors', flush=True)
        return True

    # Completed points no longer match. After a stop or failure a fresh
    # scroll resumes at the first point still marked, without a saved cursor.
    offset = None
    done = 0
    while not run.halt():
        points, offset = client.scroll(
            coll, scroll_filter=pending, limit=32, offset=offset, with_vectors=True,
            with_payload=['content', *vs.PROVISIONAL_FIELDS])
        # A queued job waits for the piece in hand, and 32 memories took over
        # four minutes on a busy PC without a GPU (ADR 0471).
        size = embeddings.default_batch_size() if points else 1
        for start in range(0, len(points), size):
            if start and run.halt():
                return False
            if not resolve('sync.reembed_received')[0]:
                return True
            started = time.monotonic()
            piece = points[start:start + size]
            vs.reembed_points(client, coll, piece)
            done += len(piece)
            run.progress(done, max(total, done), 'memories', workspace)
            if offset is not None or start + size < len(points):
                run.rest(time.monotonic() - started)
        if offset is None:
            entry.update(checked=marker, done_at=time.time())
            run.save()
            print(f'  re-embedded {done:,} provisional vectors', flush=True)
            return True
    return False


# ── artifacts (ADR 0406) ──────────────────────────────────────────────

def _artifacts_pending(workspace: str, entry: dict) -> list[tuple[str, str]]:
    """The Artifacts search does not hold as they are, less those that
    failed in the last week unless they changed since."""
    from .artifacts import search
    failed, cutoff = entry.get('failed') or {}, time.time() - RETRY_DAYS * 86400
    return [(artifact, key) for artifact, key in search.pending(workspace)
            if not (isinstance(failed.get(artifact), dict) and failed[artifact].get('key') == key
                    and float(failed[artifact].get('at') or 0) >= cutoff)]


def _artifacts_due(workspace: str, entry: dict) -> bool:
    return bool(_artifacts_pending(workspace, entry))


def _artifacts_run(workspace: str, entry: dict, run: Pass) -> bool:
    from .artifacts import search
    failed = entry.setdefault('failed', {})
    found = _artifacts_pending(workspace, entry)
    for done, (artifact, key) in enumerate(found):
        run.progress(done, len(found), 'artifacts', workspace)
        if run.halt():
            return False
        if run.dry_run:
            print(f'  would {"index" if key else "purge the source of deleted"} {artifact} for search', flush=True)
            continue
        started = time.monotonic()
        try:
            stored = search.index(workspace, artifact)
        except Exception as error:  # noqa: BLE001 - one Artifact never stops the others
            if _timed_out(error):
                raise  # the store was busy: the next idle run goes on (ADR 0205)
            failed[artifact] = {'key': key, 'at': time.time(), 'why': str(error)[:300]}
            print(f'  {artifact}: not indexed: {error}', flush=True)
        else:
            failed.pop(artifact, None)
            print(f'  {artifact}: ' + (f'{stored:,} chunks in search' if key else 'deleted; its source purged'),
                  flush=True)
        run.save()
        run.rest(time.monotonic() - started)
    return True


STEPS: tuple[Step, ...] = (
    Step('timestamps', 'memories from paired devices dated to when they were first stored',
         _timestamps_due, _timestamps_run),
    Step('origins', 'write-path origin on memories stored before it was stamped',
         _origins_due, _origins_run),
    Step('note-journal', 'existing notes backed up for recovery', _notes_due, _notes_run, vectors=False),
    Step(PROVISIONAL, "vectors received from the other embedding runtime replaced with this device's own",
         _provisional_due, _provisional_run),
    Step('data-files', 'large data files kept whole', _data_due, _data_run),
    Step('search-first', 'whether agents still search Istaryo Imprint first with the short rules block',
         _search_first_due, _search_first_run, device=True),
    Step('board-projects', 'Board Tasks named by a folder take its project\'s name',
         _board_due, _board_run, vectors=False),
    Step('run-temp', 'temp folders of Dispatched runs that ended', _run_temp_due, _run_temp_run,
         device=True, vectors=False),
    Step(ORPHANS, 'snapshots an interrupted move or purge left without chunks', _orphans_due, _orphans_run),
    Step('artifacts', 'Artifacts in memory search as they now are', _artifacts_due, _artifacts_run, vectors=False),
)
_BY_NAME = {step.name: step for step in STEPS}


# ── What is due, and running it ───────────────────────────────────────

def enabled() -> bool:
    from .config_schema import resolve
    return bool(resolve('upkeep.background')[0])


def _workspaces() -> list[str]:
    """Known workspaces, the active one first. Checking what is due reads
    only device-local records, never the vector store, so the
    dispatcher's polls cannot start one."""
    active = config.get_active_workspace()
    return [active, *(name for name in config.get_known_workspaces() if name != active)]


def _settle(name: str, workspace: str, entry: dict) -> None:
    """A workspace without a collection has nothing to bring up to date."""
    if name == 'timestamps':
        entry.update(version=TIMESTAMPS_VERSION, cursor=None, fixed=0, done_at=time.time())
    elif name == 'origins':
        entry.update(version=ORIGINS_VERSION, cursor=None, fixed=0, done_at=time.time())
    elif name == PROVISIONAL:
        entry.update(checked=_provisional_marker(workspace))
    elif name == ORPHANS:
        entry.update(checked=_orphan_signature(*_orphan_state(workspace)))
    else:
        entry.update(checked=_data_signature(workspace), waiting=[])


_due_cache: dict = {'at': 0.0, 'value': None}


def reset() -> None:
    _due_cache.update(at=0.0, value=None)
    _running_cache.update(at=0.0, names=None)


def due(*, fresh: bool = False) -> list[tuple[str, str]]:
    """(workspace, step) pairs with work to do, cached for half a minute."""
    now = time.monotonic()
    if not fresh and _due_cache['value'] is not None and now - _due_cache['at'] < _DUE_TTL:
        return _due_cache['value']
    ledger = read()
    found = []
    for position, workspace in enumerate(_workspaces()):
        for step in STEPS:
            if step.device and position:
                continue
            try:
                if step.due(workspace, _entry(ledger, workspace, step.name)):
                    found.append((workspace, step.name))
            except Exception as error:  # noqa: BLE001 - one unreadable workspace leaves the rest
                print(f'Upkeep cannot check {step.name} in {workspace}: {error}', file=sys.stderr)
    _due_cache.update(at=now, value=found)
    return found


def due_count() -> int:
    """Steps due across workspaces while background upkeep is on; else 0."""
    try:
        return len(due()) if enabled() else 0
    except Exception:  # noqa: BLE001 - the dispatcher keeps going
        return 0


def _lower_priority() -> None:
    """Background upkeep runs below everything the person is doing: Windows'
    background mode (lower CPU, disk and memory priority), elsewhere nice."""
    try:
        if sys.platform == 'win32':
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x00100000)  # PROCESS_MODE_BACKGROUND_BEGIN
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - priority is a courtesy
        pass


def run(stop: Callable[[], bool] | None = None, *, budget: float | None = None, dry_run: bool = False,
        background: bool = False, lower_priority: bool = False) -> int:
    """Each due step of each workspace, in order. Returns 0 when all of it
    is done or this run's share is used, ``tag_backlog.YIELDED`` when
    ``stop`` asked it to step aside, 1 when a step failed (the others still
    ran). ``background`` rests between pieces and reports as the background
    job, which clears its own progress record; ``lower_priority`` drops the
    whole process below everything else, so only the job's own process
    passes it."""
    try:
        return _run(stop, budget=budget, dry_run=dry_run, background=background, lower_priority=lower_priority)
    finally:
        # A dry run writes no record, and may run without the lock.
        if not background and not dry_run:
            from .progress import clear_progress
            clear_progress()


def _timed_out(error: BaseException) -> bool:
    """Whether ``error`` is the store not answering in time: the client's
    read timeout, however qdrant-client wraps it."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, TimeoutError) or type(error).__name__ in ('ReadTimeout', 'WriteTimeout', 'TimeoutException',
                                                                      'PoolTimeout', 'ConnectTimeout'):
            return True
        error = getattr(error, 'source', None) or error.__cause__ or error.__context__
    return False


def _run(stop, *, budget, dry_run, background, lower_priority) -> int:
    from .tag_backlog import YIELDED
    pending = due(fresh=True)
    if not pending:
        print('Upkeep: everything stored is up to date.', flush=True)
        return 0
    if lower_priority:
        _lower_priority()
    from . import vectorstore as vs
    work = Pass(stop, budget=budget, dry_run=dry_run, background=background,
                command='tag-backlog' if background else 'upkeep')
    client = None
    code = 0
    for workspace, name in pending:
        step = _BY_NAME[name]
        entry = _entry(work.ledger, workspace, name)
        needs_vectors = step.vectors and not step.device
        if needs_vectors:
            client = client or vs._get_client()
        if needs_vectors and not client.collection_exists(config.collection_name(workspace)):
            _settle(name, workspace, entry)
            work.save()
            continue
        print(f'Upkeep in {workspace}: {step.label}', flush=True)
        try:
            finished = step.run(workspace, entry, work)
        except Exception as error:  # noqa: BLE001 - the run's log says why
            if _timed_out(error) and not dry_run:
                # Qdrant finishes the write it was slow to answer; what was
                # done is in the ledger, and the next idle run goes on.
                entry['timeouts'] = int(entry.get('timeouts') or 0) + 1
                work.save()
                if entry['timeouts'] < TIMEOUTS_BEFORE_FAILING:
                    reset()
                    print(f'  the store was too busy to answer in time ({error}); the next idle run goes on', flush=True)
                    return code
            print(f'  failed: {error}', flush=True)
            code = 1
            continue
        if entry.pop('timeouts', None) is not None:
            work.save()
        if not finished:
            reset()
            if work.stopped:
                print('Upkeep stepped aside; it goes on when the queue is idle.', flush=True)
                return YIELDED
            print('Upkeep used its share of this run; the next idle run goes on.', flush=True)
            return code
    reset()
    return code


USAGE = 'Usage: istaryo upkeep [--dry-run]'


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(arg in ('-h', '--help') for arg in args):
        print(USAGE)
        return 0
    if [arg for arg in args if arg != '--dry-run']:
        print(USAGE, file=sys.stderr)
        return 2
    return run(dry_run='--dry-run' in args)


if __name__ == '__main__':
    sys.exit(main())
