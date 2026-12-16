"""Workspace-scoped, compressed, redacted source snapshots and chunk manifests."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import math
import os
import sqlite3
import time
import zlib

from . import config, source_memory as sm
from .sqlite_rows import fetch

MAX_BYTES = 64 * 1024 * 1024
PART_BYTES = 48 * 1024
# When this device found the head's file gone from its disk (ADR 0196): epoch
# seconds in the head's metadata, outside its version and update time. A
# device-local mark, like ``source_path_local``: not exported, dropped on import.
MISSING = 'missing_since'


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute('''CREATE TABLE IF NOT EXISTS heads (
        workspace TEXT NOT NULL, project TEXT NOT NULL, source TEXT NOT NULL,
        version TEXT NOT NULL, updated_at REAL NOT NULL, metadata TEXT NOT NULL,
        body BLOB NOT NULL, PRIMARY KEY(workspace, project, source))''')
    # Heads removed because their memories were deleted here: an import of
    # the same source at or before that update time is refused, including a
    # differently redacted copy; a newer re-ingest still publishes (ADR 0374).
    conn.execute('''CREATE TABLE IF NOT EXISTS removed (
        workspace TEXT NOT NULL, project TEXT NOT NULL, source TEXT NOT NULL,
        updated_at REAL NOT NULL, PRIMARY KEY(workspace, project, source))''')


@contextmanager
def _db(*, immediate: bool = False):
    directory = config.get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'source-snapshots.sqlite3'
    # immediate=True owns BEGIN IMMEDIATE/COMMIT for publish/remove and other
    # read-then-write helpers (ADR 0374). Everyone else keeps sqlite3's default
    # isolation so plain readers stay deferred and do not take the write lock.
    conn = sqlite3.connect(path, timeout=30, isolation_level=None if immediate else '')
    os.chmod(path, 0o600)
    conn.row_factory = sqlite3.Row
    try:
        if immediate:
            conn.execute('BEGIN IMMEDIATE')
            try:
                _ensure_schema(conn)
                yield conn
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
        else:
            _ensure_schema(conn)
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
    finally:
        conn.close()


def _workspace(workspace):
    from .workspace_policy import workspace_name
    return workspace_name(workspace)


def _inflate(blob: bytes, limit=MAX_BYTES) -> bytes:
    if len(blob) > limit:
        raise ValueError('Source snapshot exceeds the compressed size limit')
    decoder = zlib.decompressobj()
    data = decoder.decompress(blob, limit + 1)
    if len(data) > limit or not decoder.eof or decoder.unused_data:
        raise ValueError('Source snapshot is oversized, incomplete or corrupt')
    return data


def _version(meta):
    shape = [{key: row[key] for key in ('index', 'start', 'end', 'prefix', 'content_hash')}
             for row in meta['manifest']]
    return sm.digest(json.dumps([sm.FORMAT_VERSION, meta['kind'], meta['content_hash'], meta.get('indexer_profile', ''), shape],
                                ensure_ascii=False, separators=(',', ':')))


def prepare(doc: dict, records: list[dict], source: str, project: str) -> dict:
    """Validate full coverage before any Qdrant write or snapshot publication."""
    text = doc['text']
    if len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Source exceeds the 64 MiB snapshot limit; prior source retained')
    if sm.reconstruct(records, len(text)) != text:
        raise ValueError('Chunks do not reconstruct their canonical source')
    from .vectorstore import _make_id
    manifest = []
    for index, record in enumerate(records):
        if record.get('chunk_index', index) != index:
            raise ValueError('Source chunk indices must be consecutive')
        manifest.append({'id': _make_id(record['content'], project, source, index),
                         'index': index, 'start': record['source_start'], 'end': record['source_end'],
                         'prefix': record.get('source_prefix', ''), 'content_hash': sm.digest(record['content'])})
    from . import device
    local_provenance = device.provenance(device.prepare(records[0])) if records else {}
    meta = {'schema': sm.FORMAT_VERSION, 'indexer_profile': sm.profile(), 'source': source, 'project': project,
            'kind': doc.get('kind', 'text'), 'content_hash': sm.digest(text), 'total_chars': len(text),
            'manifest': manifest, 'details': doc.get('metadata', {}), 'updated_at': time.time(),
            'provenance': {**local_provenance, **{key: records[0][key] for key in (
                'source_path', 'source_hash', 'source_size', 'source_mtime', 'source_device',
                'source_path_local', 'source_relative_path', 'origin_project') if records and key in records[0]}}}
    from .redaction import redact_all
    meta['details'] = json.loads(redact_all([json.dumps(meta['details'], ensure_ascii=False)])[0])
    meta['version'] = _version(meta)
    for record in records:
        record.update(source_version=meta['version'], source_content_hash=meta['content_hash'],
                      source_chunk_count=len(records), source_format=sm.FORMAT_VERSION, source_profile=meta['indexer_profile'])
    return {'metadata': meta, 'text': text}


def publish(snapshot: dict, workspace=None, *, imported=False):
    """Atomically replace one source head after its vector writes succeeded."""
    ws = _workspace(workspace)
    meta, text = dict(snapshot['metadata']), snapshot['text']
    _validate(meta, text)
    if imported:
        # Missing from the sender's disk says nothing about this device's.
        meta.pop(MISSING, None)
        from .workspace_policy import is_excluded
        # The sender's path is provenance only. Local path exclusions
        # cannot name the sender's file, but source exclusions still apply.
        if is_excluded(source=meta['source'], workspace=ws):
            return False
        meta['provenance'] = {**meta.get('provenance', {}), 'source_path_local': False}
        # Preserve the stricter redaction already held by this workspace, even
        # when the sending device/configuration now redacts less.
        from . import vectorstore as vs
        rows = [{'content': row['prefix'] + text[row['start']:row['end']],
                 'project': meta['project'], 'source': meta['source'], 'chunk_index': row['index'],
                 'source_start': row['start'], 'source_end': row['end'], 'source_prefix': row['prefix']}
                for row in meta['manifest']]
        if rows:
            doc, clean_rows = sm.tighten({'text': text, 'kind': meta['kind'], 'metadata': meta['details']}, vs._redacted(rows, ws))
            if doc['text'] != text:
                clean = prepare(doc, clean_rows, meta['source'], meta['project'])
                clean['metadata'].update(updated_at=meta['updated_at'], provenance=meta['provenance'])
                meta, text = clean['metadata'], clean['text']
        # Matching chunk ids (including retained refusals) refuse before the
        # write lock; the removed-source check runs in the same transaction as
        # the insert below so it cannot race a concurrent remove (ADR 0374).
        from . import sync_deletions
        tombstoned = sync_deletions.held(ws, refusals=True)
        if any(isinstance(row, dict) and row.get('id') in tombstoned for row in meta.get('manifest') or []):
            return False
    from .workspace_policy import write_guard
    guard_record = {'source': meta['source'], 'project': meta['project'], **meta.get('provenance', {})}
    with write_guard([guard_record], ws), _db(immediate=True) as conn:
        if imported:
            gone = conn.execute(
                'SELECT updated_at FROM removed WHERE workspace=? AND project=? AND source=?',
                (ws, meta['project'], meta['source'])).fetchone()
            if gone is not None and meta['updated_at'] <= gone['updated_at']:
                return False
        previous = conn.execute('SELECT updated_at FROM heads WHERE workspace=? AND project=? AND source=?',
                                (ws, meta['project'], meta['source'])).fetchone()
        if imported and previous and previous['updated_at'] > meta['updated_at']:
            return False
        if imported:
            _align_received_chunks(meta, text, ws)
        conn.execute('INSERT OR REPLACE INTO heads VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (ws, meta['project'], meta['source'], meta['version'], meta['updated_at'],
                      json.dumps(meta, ensure_ascii=False), zlib.compress(text.encode('utf-8'), 6)))
        # A local or newer peer publish clears the removal for this source.
        conn.execute('DELETE FROM removed WHERE workspace=? AND project=? AND source=?',
                     (ws, meta['project'], meta['source']))
    if config._get('associations.enabled'):
        # Classification is derived state. An unavailable helper/index must not
        # turn a durably published source into a failed import.
        try:
            from .project_associations import analyze
            analyze({'metadata': meta, 'text': text}, ws)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Project suggestions deferred; run project analysis to retry')
    return True


def _align_received_chunks(meta, text, workspace):
    """A newer manifest updates spans even when sync reused a stored vector.

    Only align chunks whose normalized content matches the validated source.
    Missing/conflicting points remain visible through the integrity report.
    The accepted head, rather than arrival order of point batches, selects
    which source version annotates reused chunks.
    """
    from . import note_journal, vectorstore as vs
    from qdrant_client import models as qm
    client, coll = vs._ensure_collection(workspace)
    for start in range(0, len(meta['manifest']), 256):
        rows = meta['manifest'][start:start + 256]
        points = client.retrieve(coll, ids=[vs._point_uuid(row['id']) for row in rows],
                                 with_payload=['content', '_mid', 'source_format'], with_vectors=False)
        existing = {point.id: point.payload or {} for point in points}
        operations, chunked = [], []
        for row in rows:
            point_id = vs._point_uuid(row['id'])
            stored = existing.get(point_id)
            content = row['prefix'] + text[row['start']:row['end']]
            if not stored or stored.get('_mid') != row['id'] or stored.get('content', '').strip() != content.strip():
                continue
            payload = {'content': content, 'source_version': meta['version'], 'source_start': row['start'],
                       'source_end': row['end'], 'source_prefix': row['prefix'], 'source_format': meta['schema'],
                       'source_profile': meta['indexer_profile'], 'source_chunk_count': len(meta['manifest']),
                       'source_content_hash': meta['content_hash']}
            operations.append(qm.SetPayloadOperation(set_payload=qm.SetPayload(payload=payload, points=[point_id])))
            if note_journal.is_note(stored):
                chunked.append(row['id'])
        if operations:
            client.batch_update_points(coll, update_operations=operations, wait=True)
            # A note that became a source's chunk leaves the journal (still under the guard).
            note_journal.forget(chunked, workspace)


def _validate(meta, text):
    if not isinstance(meta, dict) or meta.get('schema') != sm.FORMAT_VERSION or not isinstance(text, str):
        raise ValueError('Unsupported source snapshot format')
    if len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Source snapshot exceeds size limit')
    if not isinstance(meta.get('source'), str) or not 0 < len(meta['source']) <= 4096:
        raise ValueError('Invalid source snapshot key')
    if not isinstance(meta.get('project'), str) or len(meta['project']) > 256:
        raise ValueError('Invalid source snapshot project')
    if not isinstance(meta.get('updated_at'), (int, float)) or not math.isfinite(meta['updated_at']):
        raise ValueError('Invalid source snapshot timestamp')
    if meta.get('content_hash') != sm.digest(text) or meta.get('total_chars') != len(text):
        raise ValueError('Source snapshot checksum mismatch')
    if meta.get('kind') not in ('text', 'conversation', 'extracted', 'inline', 'url'):
        raise ValueError('Invalid source snapshot kind')
    if not isinstance(meta.get('details'), dict) or not isinstance(meta.get('provenance'), dict):
        raise ValueError('Invalid source snapshot metadata')
    if not isinstance(meta.get('indexer_profile'), str) or len(meta['indexer_profile']) != 64:
        raise ValueError('Invalid source snapshot indexer profile')
    manifest = meta.get('manifest')
    if not isinstance(manifest, list) or len(manifest) > 100000:
        raise ValueError('Invalid source snapshot manifest')
    from .vectorstore import _make_id
    chunks = []
    for index, row in enumerate(manifest):
        if not isinstance(row, dict):
            raise ValueError('Invalid source snapshot manifest entry')
        a, b, prefix = row.get('start'), row.get('end'), row.get('prefix')
        if (row.get('index') != index or not isinstance(a, int) or not isinstance(b, int)
                or not 0 <= a <= b <= len(text) or not isinstance(prefix, str) or len(prefix) > 8192):
            raise ValueError('Invalid snapshot chunk span')
        content = prefix + text[a:b]
        if row.get('content_hash') != sm.digest(content) or row.get('id') != _make_id(content, meta['project'], meta['source'], index):
            raise ValueError('Snapshot manifest content mismatch')
        chunks.append({'content': content, 'source_start': a, 'source_end': b, 'source_prefix': prefix})
    if sm.reconstruct(chunks, len(text)) != text or meta.get('version') != _version(meta):
        raise ValueError('Snapshot manifest coverage/version mismatch')


def get(source: str, project: str | None = None, workspace=None, version: str = '') -> dict | None:
    ws = _workspace(workspace)
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return None
    with _db() as conn:
        rows = conn.execute('SELECT * FROM heads WHERE workspace=? AND source=?' + (' AND project=?' if project is not None else ''),
                            (ws, source, project) if project is not None else (ws, source)).fetchall()
    if len(rows) > 1:
        raise ValueError('Source exists in multiple projects; specify project')
    if not rows:
        return None
    row = rows[0]
    meta = json.loads(row['metadata'])
    if version and version != meta['version']:
        raise ValueError('Source version changed; restart reading from start=0')
    text = _inflate(row['body']).decode('utf-8')
    _validate(meta, text)
    return {'metadata': meta, 'text': text}


HEAD_BYTES = 16 * 1024
HEAD_CHARS = 64 * 1024
_titles: list = [None, {}]


def learned(sources: list[str], workspace=None) -> dict[str, str]:
    """Which of these sources Imprint holds a snapshot of, with its project;
    reads nothing when there is no snapshot database yet."""
    path = config.get_data_dir() / 'source-snapshots.sqlite3'
    if not sources or not path.exists():
        return {}
    with _db() as conn:
        rows = conn.execute(f"SELECT source, project FROM heads WHERE workspace=? AND source IN ({','.join('?' * len(sources))})",
                            [_workspace(workspace), *sources]).fetchall()
    return {row['source']: row['project'] for row in rows}


def conversation_titles(workspace=None) -> dict[str, str]:
    """Each conversation's first question or audio filename, by source key.

    Only the start of each compressed body is read: a title never needs the
    whole conversation. A conversation whose start holds no question has none.
    """
    path = config.get_data_dir() / 'source-snapshots.sqlite3'
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {}
    ws = _workspace(workspace)
    # Every graph, topic and source listing names its conversations; the
    # titles change only when the snapshot database does.
    key = (str(path), ws, stat.st_mtime_ns, stat.st_size)
    if _titles[0] == key:
        return _titles[1]
    from .conversation_source import title
    with _db() as conn:
        rows = conn.execute("SELECT source, substr(body, 1, ?) AS head, metadata FROM heads WHERE workspace=? "
                            "AND json_extract(metadata, '$.kind')='conversation'",
                            (HEAD_BYTES, ws)).fetchall()
    titles = {}
    for row in rows:
        details = json.loads(row['metadata']).get('details', {})
        if details.get('media') == 'audio' and details.get('title'):
            titles.setdefault(row['source'], details['title'])
            continue
        try:
            head = zlib.decompressobj().decompress(row['head'], HEAD_CHARS)
        except zlib.error:
            continue
        name = title(head.decode('utf-8', 'ignore'))
        if name:
            titles.setdefault(row['source'], name)
    _titles[:] = [key, titles]
    return titles


def has_heads(workspace=None) -> bool:
    """Whether a workspace has a snapshot head, without opening absent storage."""
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return False
    with _db() as conn:
        return conn.execute('SELECT 1 FROM heads WHERE workspace=? LIMIT 1', (_workspace(workspace),)).fetchone() is not None


def list_metadata(workspace=None):
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return []
    with _db() as conn:
        # In one fetch, as ``sqlite_rows`` does; the manifests are JSON already.
        found = conn.execute("SELECT group_concat(metadata, ',') FROM (SELECT metadata FROM heads WHERE workspace=? "
                             'ORDER BY project, source)', (_workspace(workspace),)).fetchone()[0]
    return json.loads(f'[{found}]') if found else []


def list_versions(workspace=None) -> list[dict]:
    """What sync compares of every head: its project, source, update time and
    provenance, without parsing the rest of its manifest."""
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return []
    with _db() as conn:
        heads = fetch(conn, "SELECT project, source, updated_at, json_extract(metadata, '$.provenance') AS provenance "
                            'FROM heads WHERE workspace=? ORDER BY project, source', (_workspace(workspace),))
    return [{**head, 'provenance': json.loads(head['provenance'] or '{}')} for head in heads]


_heads: list = [None, []]


def list_heads(workspace=None) -> list[dict]:
    """Each head's source, project, kind, time and origin project, without
    parsing its manifest: a listing of every source needs only these.
    Treat the result as read-only; it is shared until the database changes."""
    path = config.get_data_dir() / 'source-snapshots.sqlite3'
    try:
        stat = path.stat()
    except FileNotFoundError:
        return []
    ws = _workspace(workspace)
    key = (str(path), ws, stat.st_mtime_ns, stat.st_size)
    if _heads[0] == key:
        return _heads[1]
    with _db() as conn:
        rows = conn.execute(
            "SELECT source, project, updated_at, json_extract(metadata, '$.kind') AS kind, "
            "json_extract(metadata, '$.provenance.origin_project') AS origin FROM heads "
            'WHERE workspace=? ORDER BY project, source', (ws,)).fetchall()
    # project_associations.origin: a recorded origin, even the empty project, else the project.
    heads = [{'source': row['source'], 'project': row['project'], 'updated_at': row['updated_at'],
              'kind': row['kind'] or '', 'origin': row['project'] if row['origin'] is None else row['origin']}
             for row in rows]
    _heads[:] = [key, heads]
    return heads


def list_files(workspace=None) -> list[dict]:
    """What ``imprint restore`` (ADR 0197) needs of every head, without
    parsing its manifest: source, project, update time, kind, provenance,
    the data-file format and media of its details, and the missing mark."""
    return _files(workspace)


def _suffixes(suffixes) -> tuple[str, list[str]]:
    return ' OR '.join(['source LIKE ?'] * len(suffixes)), ['%' + suffix for suffix in suffixes]


def files_ending(suffixes, workspace=None) -> list[dict]:
    """``list_files`` of the sources ending in one of ``suffixes`` (any
    case), without parsing every other head's metadata (upkeep, ADR 0201)."""
    return _files(workspace, suffixes)


def signature(suffixes, workspace=None) -> list:
    """[count, latest update] of the heads ending in ``suffixes``: it changes
    whenever one of them is stored, replaced or removed."""
    if not suffixes or not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return [0, 0.0]
    clause, args = _suffixes(suffixes)
    with _db() as conn:
        row = conn.execute(f'SELECT count(*), max(updated_at) FROM heads WHERE workspace=? AND ({clause})',
                           (_workspace(workspace), *args)).fetchone()
    return [int(row[0] or 0), float(row[1] or 0.0)]


def _files(workspace=None, suffixes=None) -> list[dict]:
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return []
    clause, args = _suffixes(suffixes) if suffixes else ('', [])
    with _db() as conn:
        rows = conn.execute(
            "SELECT source, project, version, updated_at, json_extract(metadata, '$.kind') AS kind, "
            "json_extract(metadata, '$.provenance') AS provenance, "
            "json_extract(metadata, '$.details.data_file.format') AS data_format, "
            "json_extract(metadata, '$.details.media') AS media, "
            f"json_extract(metadata, '$.{MISSING}') AS missing FROM heads WHERE workspace=? "
            + (f'AND ({clause}) ' if clause else '') + "ORDER BY project, source",
            (_workspace(workspace), *args)).fetchall()
    heads = []
    for row in rows:
        provenance = json.loads(row['provenance']) if row['provenance'] else {}
        heads.append({'source': row['source'], 'project': row['project'], 'version': row['version'],
                      'updated_at': row['updated_at'],
                      'kind': row['kind'] or '', 'provenance': provenance if isinstance(provenance, dict) else {},
                      'data_format': row['data_format'] or '', 'media': row['media'] or '', MISSING: row['missing']})
    return heads


def remove(source: str | None = None, project: str | None = None, workspace=None, *, preserve_associations=False):
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return
    clauses, args = ['workspace=?'], [_workspace(workspace)]
    for key, value in (('source', source), ('project', project)):
        if value is not None:
            clauses.append(key + '=?'); args.append(value)
    with _db(immediate=True) as conn:
        rows = conn.execute(
            'SELECT metadata, updated_at, project, source FROM heads WHERE ' + ' AND '.join(clauses), args).fetchall()
        metadata = [json.loads(row['metadata']) for row in rows]
        conn.execute('DELETE FROM heads WHERE ' + ' AND '.join(clauses), args)
        # Remember each removed head so an import cannot restore it (ADR 0374).
        # Same IMMEDIATE transaction as the DELETE so the marker matches the row removed.
        conn.executemany(
            'INSERT INTO removed(workspace, project, source, updated_at) VALUES (?, ?, ?, ?) '
            'ON CONFLICT(workspace, project, source) DO UPDATE SET '
            'updated_at=CASE WHEN excluded.updated_at > removed.updated_at '
            'THEN excluded.updated_at ELSE removed.updated_at END',
            [(_workspace(workspace), row['project'], row['source'], row['updated_at']) for row in rows])
    if not preserve_associations:
        from .project_associations import forget
        forget(metadata, workspace)


# ── Heads an interrupted move or purge left behind ────────────────────
#
# A move publishes a source's head under its new project, then removes the
# old one (projects._apply_rules); a purge deletes the chunks, then the head.
# Interrupted between the two, a head stays that no chunk backs: upkeep's
# ``orphan-heads`` step and ``vectorstore.replace_source`` remove it.

def _head_rows(rows) -> list[dict]:
    return [{'source': row['source'], 'project': row['project'], 'version': row['version'],
             'updated_at': row['updated_at'], MISSING: row['missing']} for row in rows]


def shared_heads(workspace=None) -> list[dict]:
    """The heads of every source held under more than one project, with
    their version, update time and missing mark. One query that reads
    only the heads it returns, so a due check may make it often."""
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return []
    ws = _workspace(workspace)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT source, project, version, updated_at, json_extract(metadata, '$.{MISSING}') AS missing "
            "FROM heads WHERE workspace=? AND source IN (SELECT source FROM heads WHERE workspace=? "
            "GROUP BY source HAVING count(*) > 1) ORDER BY source, project", (ws, ws)).fetchall()
    return _head_rows(rows)


def heads_of(source: str, workspace=None) -> list[dict]:
    """Every head of ``source``, one per project holding it."""
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return []
    with _db() as conn:
        rows = conn.execute(
            f"SELECT source, project, version, updated_at, json_extract(metadata, '$.{MISSING}') AS missing "
            'FROM heads WHERE workspace=? AND source=? ORDER BY project', (_workspace(workspace), source)).fetchall()
    return _head_rows(rows)


def discard(head: dict, workspace=None, *, forget_associations: bool) -> bool:
    """Remove one head, only while it is still the version ``head`` names:
    one published meanwhile (a sync, an ingest) stays. ``forget_associations``
    also drops its source's project associations, as a purge does; an
    orphan beside a live head of the same source shares them, so keeps them."""
    key = (_workspace(workspace), head['project'], head['source'], head['version'])
    with _db(immediate=True) as conn:
        row = conn.execute('SELECT metadata FROM heads WHERE workspace=? AND project=? AND source=? AND version=?',
                           key).fetchone()
        if row is None:
            return False
        conn.execute('DELETE FROM heads WHERE workspace=? AND project=? AND source=? AND version=?', key)
    if forget_associations:
        from .project_associations import forget
        forget([json.loads(row['metadata'])], workspace)
    return True


def shareable(metadata, workspace) -> list[dict]:
    """The heads of ``metadata`` that may leave this device: none of a
    source a purge excluded (ADR 0015), which an interrupted purge leaves
    behind until upkeep removes it."""
    from .workspace_policy import exclusion_rules, record_excluded
    rules = exclusion_rules(workspace)
    if not rules:
        return list(metadata)
    return [meta for meta in metadata
            if not record_excluded({**(meta.get('provenance') or {}), 'source': meta['source']}, rules)]


# ── Heads of files gone from disk (ADR 0196) ──────────────────────────
#
# Refresh removes a vanished file's chunks from search but keeps its head,
# marked with when the file was found missing. The mark changes neither the
# version nor ``updated_at``, so sync sees no newer head, and it is only
# metadata: older releases read and send such heads unchanged.

def mark_missing(source: str, project: str | None = None, workspace=None, *, now: float | None = None) -> int:
    """Mark the source's heads missing from disk, keeping an earlier mark."""
    return _set_missing(source, project, workspace, now if now is not None else time.time())


def unmark_missing(source: str, project: str | None = None, workspace=None) -> int:
    """The file is on disk again: its heads are no longer missing."""
    return _set_missing(source, project, workspace, None)


def _set_missing(source, project, workspace, when) -> int:
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return 0
    clauses, args = ['workspace=?', 'source=?'], [_workspace(workspace), source]
    if project is not None:
        clauses.append('project=?'); args.append(project)
    changed = 0
    with _db(immediate=True) as conn:
        for row in conn.execute('SELECT project, metadata FROM heads WHERE ' + ' AND '.join(clauses), args).fetchall():
            meta = json.loads(row['metadata'])
            if (when is None) == (MISSING not in meta):
                continue  # Already as asked; an earlier mark keeps its time.
            if when is None:
                meta.pop(MISSING)
            else:
                meta[MISSING] = when
            conn.execute('UPDATE heads SET metadata=? WHERE workspace=? AND project=? AND source=?',
                         (json.dumps(meta, ensure_ascii=False), args[0], row['project'], source))
            changed += 1
    return changed


def missing(workspace=None) -> dict[tuple[str, str], float]:
    """{(project, source): missing_since} of the heads whose file is gone from this device's disk."""
    if not (config.get_data_dir() / 'source-snapshots.sqlite3').exists():
        return {}
    with _db() as conn:
        rows = conn.execute(f"SELECT project, source, json_extract(metadata, '$.{MISSING}') AS since FROM heads "
                            f"WHERE workspace=? AND json_extract(metadata, '$.{MISSING}') IS NOT NULL",
                            (_workspace(workspace),)).fetchall()
    return {(row['project'], row['source']): row['since'] for row in rows
            if isinstance(row['since'], (int, float)) and math.isfinite(row['since'])}


def expire_missing(days: int, workspace=None, *, now: float | None = None) -> list[dict]:
    """Remove the heads missing longer than ``days`` (all of them at 0) whose
    file this device recorded and is still gone. Returns their metadata."""
    from . import device
    from .long_paths import os_path
    cutoff = (now if now is not None else time.time()) - max(0, days) * 86400
    expired = []
    for (project, source), since in missing(workspace).items():
        if since > cutoff:
            continue
        with _db() as conn:
            row = conn.execute('SELECT metadata FROM heads WHERE workspace=? AND project=? AND source=?',
                               (_workspace(workspace), project, source)).fetchone()
        meta = json.loads(row['metadata']) if row else {}
        provenance = meta.get('provenance') or {}
        path = provenance.get('source_path')
        # Another device's head, or a file that came back: not this rule's to remove.
        if not path or not device.local_source(provenance) or os.path.lexists(os_path(path)):
            continue
        remove(source, project, workspace)
        expired.append(meta)
    return expired


def integrity(snapshot: dict, workspace=None) -> dict:
    from . import vectorstore as vs
    from qdrant_client import models as qm
    meta = snapshot['metadata']
    client, coll = vs._ensure_collection(workspace)
    found, offset = {}, None
    while True:
        points, offset = client.scroll(collection_name=coll, scroll_filter=qm.Filter(must=[
            qm.FieldCondition(key='source', match=qm.MatchValue(value=meta['source'])),
            qm.FieldCondition(key='project', match=qm.MatchValue(value=meta['project']))]),
            offset=offset, limit=256, with_payload=['_mid', 'content', 'chunk_index', *sm.SPAN_FIELDS], with_vectors=False)
        for point in points:
            found[(point.payload or {}).get('_mid') or str(point.id)] = point.payload or {}
        if offset is None:
            break
    missing, changed = [], []
    for row in meta['manifest']:
        record = found.get(row['id'])
        if record is None:
            missing.append(row['index'])
        elif (sm.digest(record.get('content', '')) != row['content_hash']
              or record.get('source_start') != row['start'] or record.get('source_end') != row['end']
              or record.get('source_prefix') != row['prefix'] or record.get('chunk_index') != row['index']
              or record.get('source_chunk_count') != len(meta['manifest'])
              or record.get('source_content_hash') != meta['content_hash']
              or record.get('source_profile') != meta['indexer_profile']
              or record.get('source_version') != meta['version']):
            changed.append(row['index'])
    expected_ids = {row['id'] for row in meta['manifest']}
    extras = len(set(found) - expected_ids)
    return {'complete': not missing and not changed and not extras,
            'expected_chunks': len(expected_ids), 'present_chunks': len(set(found) & expected_ids),
            'missing_chunks': len(missing), 'changed_chunks': len(changed), 'extra_chunks': extras,
            'missing_indices': missing[:50], 'changed_indices': changed[:50]}


def rehome(snapshot, project):
    """Rebind IDs after project placement without changing source-span identity."""
    from .vectorstore import _make_id
    meta, text = dict(snapshot['metadata']), snapshot['text']
    meta['project'] = project
    meta['manifest'] = [{**row, 'id': _make_id(row['prefix'] + text[row['start']:row['end']], project, meta['source'], row['index'])}
                        for row in meta['manifest']]
    return {'metadata': meta, 'text': text}


def export_parts(workspace, metadata=None):
    """Transfer frames of the workspace's snapshots, or of ``metadata``'s,
    leaving out those of sources a purge excluded."""
    for meta in shareable(list_metadata(workspace) if metadata is None else metadata, _workspace(workspace)):
        snapshot = get(meta['source'], meta['project'], workspace)
        # Export redacts again, including snapshots created under an older policy.
        snapshot = sanitize(snapshot)
        # Whether the file is on this device's disk is this device's business (ADR 0196).
        snapshot = {**snapshot, 'metadata': {key: value for key, value in snapshot['metadata'].items() if key != MISSING}}
        blob = zlib.compress(json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 6)
        transfer = sm.digest(base64.b64encode(blob).decode('ascii'))
        parts = max(1, (len(blob) + PART_BYTES - 1) // PART_BYTES)
        for index in range(parts):
            yield {'kind': 'source_snapshot', 'transfer': transfer, 'part': index, 'parts': parts,
                   'data': base64.b64encode(blob[index * PART_BYTES:(index + 1) * PART_BYTES]).decode('ascii')}


def sanitize(snapshot):
    from .redaction import redact_all
    text = redact_all([snapshot['text']])[0]
    details = json.loads(redact_all([json.dumps(snapshot['metadata']['details'], ensure_ascii=False)])[0])
    if text == snapshot['text']:
        return {**snapshot, 'metadata': {**snapshot['metadata'], 'details': details}}
    from .source_memory import remap, redaction_edits
    edits = redaction_edits(text, snapshot['text'])
    meta = dict(snapshot['metadata'])
    chunks = []
    for row in meta['manifest']:
        start, end = remap(row['start'], edits), remap(row['end'], edits, right=True)
        chunks.append({'content': row['prefix'] + text[start:end], 'chunk_index': row['index'],
                       'source_start': start, 'source_end': end, 'source_prefix': row['prefix']})
    result = prepare({'text': text, 'kind': meta['kind'], 'metadata': details}, chunks, meta['source'], meta['project'])
    result['metadata']['provenance'] = meta.get('provenance', {})
    result['metadata']['updated_at'] = meta['updated_at']
    if MISSING in meta:
        result['metadata'][MISSING] = meta[MISSING]  # Scrub keeps the mark (ADR 0196).
    return result


class Importer:
    """Bounded, sequential snapshot frames; incomplete transfers never publish."""
    def __init__(self, workspace):
        self.workspace, self.transfer, self.parts, self.next = workspace, '', 0, 0
        self.blob = bytearray()
        self.imported = 0

    def feed(self, frame):
        if frame.get('part') == 0 and not self.blob:
            self.transfer, self.parts = frame.get('transfer'), frame.get('parts')
            if not isinstance(self.parts, int) or not 0 < self.parts <= 4096:
                raise ValueError('Invalid snapshot transfer size')
        if (frame.get('transfer') != self.transfer or frame.get('part') != self.next
                or frame.get('parts') != self.parts):
            raise ValueError('Out-of-order source snapshot transfer')
        data = base64.b64decode(frame.get('data', ''), validate=True)
        if len(data) > PART_BYTES or len(self.blob) + len(data) > MAX_BYTES:
            raise ValueError('Source snapshot transfer exceeds limits')
        self.blob.extend(data); self.next += 1
        if self.next == self.parts:
            if sm.digest(base64.b64encode(self.blob).decode('ascii')) != self.transfer:
                raise ValueError('Source snapshot transfer checksum mismatch')
            snapshot = json.loads(_inflate(bytes(self.blob), MAX_BYTES * 2))
            if not isinstance(snapshot, dict):
                raise ValueError('Invalid source snapshot envelope')
            _validate(snapshot.get('metadata'), snapshot.get('text'))
            snapshot = sanitize(snapshot)
            from .projects import place
            meta = snapshot['metadata']
            placed = place([{'project': meta['project'], 'source': meta['source'],
                             **meta.get('provenance', {})}], self.workspace)[0]
            snapshot = rehome(snapshot, placed['project'])
            if publish(snapshot, self.workspace, imported=True):
                self.imported += 1
            self.transfer, self.parts, self.next, self.blob = '', 0, 0, bytearray()

    def finish(self):
        if self.next:
            raise ValueError('Incomplete source snapshot transfer')
