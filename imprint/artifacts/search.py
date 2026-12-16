"""Each Artifact's latest Version in memory search (ADR 0406).

The source ``artifact/<id>`` holds an Artifact's title, description and
Kind, and its latest Version's change note and readable text: an HTML or
SVG file's text without its markup, Markdown, Mermaid, and a code
Artifact's code; an image adds nothing. A Demo (ADR 0419) adds what it
presents, its length, its Chapters and the Comments made during it. It
lives in the Artifact's Workspace and Project (``artifacts`` when it has
none), stored with the origin ``artifact``, so ``search`` and ``recall``
find Artifacts and the library ranks them (``rank``) with the same hybrid
search. Indexing again replaces the source; a deleted Artifact's source is
purged.

Each device indexes its own store. The store's ``search_index`` table keeps
which state of each Artifact search holds (its latest Version, title,
description and Project), so ``pending`` finds what changed since without
reading the vector store: Versions a paired device published, the person's
changes, an index a process ended before it finished. Upkeep catches those
up in the idle slot, one Artifact at a time.

An agent's change never waits for embeddings and never fails for them:
``index_later`` hands the Artifact to this process's background worker
after the change committed, as MCP ``store`` and ``ingest_content`` embed in
the server's own process, without the command queue's lock. While the
embedding model is not on this device it leaves the Artifact to upkeep
rather than download the model during a publish.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import PurePosixPath

from . import canvas, demos, files as F
from .state import version_of
from .store import artifact_ref, get_file, has_file, reading, states, workspace_name, writing
from .view import get, link, listing

log = logging.getLogger(__name__)


SOURCE = 'artifact/'
SOURCE_TYPE = 'artifact'
# The project of an Artifact that belongs to none.
NO_PROJECT = 'artifacts'
# Raised when what is indexed changes, so every Artifact is indexed again.
FORMAT = 1
# How much of a Version's readable text is indexed: a report of a few
# hundred pages; more would keep the embedding model busy for minutes.
TEXT_CHARS = 200_000
# Indexing one Artifact holds one of these locks, so two processes indexing
# or purging it take turns and the last one leaves what it read.
LOCK_FILES = 64
LOCK_TIMEOUT = 30 * 60

_MARKUP = frozenset({'.html', '.htm', '.svg'})
_TEXT = frozenset({'.md', '.markdown', '.txt', '.mmd', '.mermaid'})

_TABLE = """
CREATE TABLE IF NOT EXISTS search_index (
    uid        TEXT PRIMARY KEY,
    id         TEXT NOT NULL,
    version    TEXT NOT NULL,
    key        TEXT NOT NULL,
    project    TEXT NOT NULL,
    indexed_at REAL NOT NULL
)"""


def source_of(artifact: str) -> str:
    return SOURCE + artifact_ref(artifact)


def artifact_of(source: str) -> str | None:
    """The Artifact id an ``artifact/<id>`` source names, else None."""
    text = str(source or '')
    return artifact_ref(text[len(SOURCE):]) if text.startswith(SOURCE) and len(text) > len(SOURCE) else None


def project_of(state: dict) -> str:
    return state.get('project') or NO_PROJECT


def _key(state: dict) -> str:
    """What search holds of an Artifact, in a few bytes: it changes with a
    new latest Version, title, description or Project, and with its id, which
    sync gives anew to one of two Artifacts that drew the same id."""
    parts = [FORMAT, state.get('latest'), state['title'], state['description'], project_of(state), state['id']]
    if state.get('kind') == canvas.KIND:
        parts.append('board.json')  # older devices only indexed markup
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]


# ── The text search holds ──

def _contributes(path: str, kind: str) -> bool:
    suffix = PurePosixPath(path).suffix.lower()
    return suffix in _MARKUP or suffix in _TEXT or kind == 'code'


def markup_text(markup: str) -> str:
    """The text a page or SVG shows, without its markup, scripts and styles.
    Every element's text counts, unlike ``ingest_url``'s readability
    extraction, which leaves out what looks like a site's navigation and
    footer: an agent wrote all of an Artifact's text for the person."""
    from ..extractors import html
    found = html._extract_with_bs4(markup)
    text = found[0] if found else html._stripping_fallback(markup)
    lines = (' '.join(line.split()) for line in text.splitlines())
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def readable(path: str, data: bytes, kind: str) -> str:
    """A file's readable text for search: '' for images, fonts, styles and
    scripts (beside a code Artifact's code)."""
    if not _contributes(path, kind):
        return ''
    text = F.as_text(data)
    if text is None:
        return ''
    return markup_text(text) if PurePosixPath(path).suffix.lower() in _MARKUP else text.strip()


def _indexed_files(version: dict) -> list[dict]:
    """The files of a Version that give text, its entry first: a Demo's
    own, which ``demos.search_text`` reads."""
    if version['kind'] == demos.KIND:
        return demos.own_files(version)
    ordered = sorted(version['files'], key=lambda item: (item['path'] != version['entry'], item['path']))
    if version['kind'] == canvas.KIND:
        return [item for item in ordered if item['path'] == canvas.ENTRY
                or PurePosixPath(item['path']).suffix.lower() in ('.html', '.htm')]
    return [item for item in ordered if _contributes(item['path'], version['kind'])]


def _canvas_text(version: dict, workspace: str) -> str:
    """Reserve room for every screen, even when the first is a long page."""
    from ..redaction import redact_all

    board = canvas.read(version, workspace)
    files = {f['path']: f for f in version['files']}
    parts = [f"{n['page']} · {n['text']}" for n in board.get('notes', [])]
    for screen in board['screens']:
        path = screen['file']
        text = readable(path, get_file(workspace, files[path]['sha256']), canvas.KIND)
        parts.append(f"{screen['page']} · {screen['title']}\n{text}")
    parts = redact_all(parts)
    room = TEXT_CHARS
    # Short entries give unused space back to long ones. Keep board order in the result.
    for i, index in enumerate(sorted(range(len(parts)), key=lambda j: len(parts[j]))):
        parts[index] = parts[index][:room // (len(parts) - i)]
        room -= len(parts[index])
    return '\n\n'.join(parts)


def text(state: dict, workspace: str | None = None) -> str:
    """What the source ``artifact/<id>`` holds for the Artifact's latest
    Version. LookupError when a file of it has not reached this device."""
    ws = workspace_name(workspace)
    version = version_of(state, None)
    lines = [f'# {state["title"]}', '', f'Artifact {state["id"]} · {version["kind"]}', '', state['description']]
    if version.get('note'):
        lines += ['', f'Latest change: {version["note"]}']
    if version['kind'] == canvas.KIND:
        lines += ['', _canvas_text(version, ws)]
        return '\n'.join(lines) + '\n'
    chosen = _indexed_files(version)
    if version['kind'] == demos.KIND:
        lines += ['', demos.search_text(ws, version)[:TEXT_CHARS]]
        return '\n'.join(lines) + '\n'
    parts, room = [], TEXT_CHARS
    for item in chosen:
        if room <= 0:
            parts.append('[The rest of this Version is not indexed.]')
            break
        body = readable(item['path'], get_file(ws, item['sha256']), version['kind'])
        if not body:
            continue
        if len(body) > room:
            body = body[:room] + '\n[The rest of this Version is not indexed.]'
        room -= len(body)
        parts.append((f'## {item["path"]}\n\n' if len(chosen) > 1 else '') + body)
    if parts:
        lines += ['', '\n\n'.join(parts)]
    return '\n'.join(lines) + '\n'


# ── What search holds, per Artifact ──

def _held(conn: sqlite3.Connection) -> dict[str, dict]:
    conn.execute(_TABLE)
    return {row['uid']: dict(row) for row in conn.execute('SELECT * FROM search_index')}


def _record(workspace: str, state: dict) -> None:
    with writing(workspace) as conn:
        conn.execute(_TABLE)
        conn.execute('INSERT INTO search_index (uid, id, version, key, project, indexed_at) VALUES (?, ?, ?, ?, ?, ?) '
                     'ON CONFLICT (uid) DO UPDATE SET id = excluded.id, version = excluded.version, '
                     'key = excluded.key, project = excluded.project, indexed_at = excluded.indexed_at',
                     (state['uid'], state['id'], state['latest'], _key(state), project_of(state), time.time()))


def _forget(workspace: str, artifact: str, *, keep: str | None = None) -> None:
    """Forget what search held under the id ``artifact``, except the record
    of the Artifact ``keep`` (a uid)."""
    from .. import config
    if not config.artifacts_db_path(workspace).exists():
        return
    with writing(workspace) as conn:
        conn.execute(_TABLE)
        conn.execute('DELETE FROM search_index WHERE id = ? AND uid IS NOT ?', (artifact, keep))


def _files_here(workspace: str, state: dict) -> bool:
    """Whether this device holds every file the latest Version's text needs;
    a Version a paired device published brings them after its events."""
    version = version_of(state, None)
    return all(has_file(workspace, item['sha256']) for item in _indexed_files(version))


def pending(workspace: str | None = None) -> list[tuple[str, str]]:
    """(Artifact id, key) of each Artifact search does not hold as it now
    is, whose files are all on this device, and (id, '') of each deleted
    one whose source search still holds. Reads the Artifacts' store and
    this device's files, never the vector store."""
    ws = workspace_name(workspace)
    with reading(ws) as conn:
        if conn is None:
            return []
        held = _held(conn)
        current = states(conn)
    found, live = [], set()
    for state in sorted(current, key=lambda s: -s['updated_at']):
        live.add(state['uid'])
        if not state.get('latest'):
            continue
        key = _key(state)
        if (held.get(state['uid']) or {}).get('key') != key and _files_here(ws, state):
            found.append((state['id'], key))
    found += [(row['id'], '') for uid, row in held.items() if uid not in live]
    return found


# ── Writing and purging the source ──

@contextmanager
def _locked(workspace: str, artifact: str):
    from ..qdrant_runner import _exclusive
    digest = hashlib.sha256(f'{workspace}\0{artifact}'.encode('utf-8')).digest()
    number = int.from_bytes(digest[:4], 'big') % LOCK_FILES
    with _exclusive(f'locks/artifact-{number:02d}.lock', f'index the Artifact {artifact} for search',
                    timeout=LOCK_TIMEOUT):
        yield


def index(workspace: str | None, artifact: str) -> int:
    """Make the source ``artifact/<id>`` hold the Artifact as it now is,
    replacing what it held, and record that; purge it when the Artifact is
    deleted or unknown here. Returns the chunks stored. Raises when a file
    has not reached this device (LookupError) or the store fails."""
    from .. import vectorstore as vs
    from ..ingest_core import store_inline_content
    ws = workspace_name(workspace)
    artifact = artifact_ref(artifact)
    with _locked(ws, artifact):
        try:
            state = get(artifact, ws)
        except LookupError:
            _purge(ws, artifact)
            return 0
        if not state.get('latest'):
            return 0
        body = text(state, ws)
        version = version_of(state, None)
        project, source = project_of(state), source_of(state['id'])
        with reading(ws) as conn:
            held = _held(conn) if conn is not None else {}
        before = held.get(state['uid'])
        others = [uid for uid, row in held.items() if row['id'] == state['id'] and uid != state['uid']]
        if others or (before and before['project'] != project):
            # What another Artifact held under this id before sync gave it a
            # new one, or this one's chunks in the Project it left: replacing
            # prunes only this Project's chunks of the source.
            vs.delete_by_source(source, ws, propagate='own')
            _forget(ws, state['id'], keep=state['uid'])
        code = version['kind'] == 'code'
        suffix = PurePosixPath(version['entry']).suffix.lower() if code else ''
        stored, status = store_inline_content(
            body, source_key=source, project=project, chunk_mode='code' if code else 'prose',
            source_type=SOURCE_TYPE, rel_path=source + (suffix or ('.txt' if code else '.md')), workspace=ws)
        if status != 'stored':
            raise RuntimeError(f'Storing {artifact} for search failed: {status}')
        _record(ws, state)
    if before and before['id'] != state['id']:
        _release(ws, before['id'], state['uid'])
    return stored


def _release(workspace: str, artifact: str, uid: str) -> None:
    """After sync gave the Artifact ``uid`` a new id, the source of its old
    one, ``artifact``, belongs to the Artifact that kept that id: drop this
    one's chunks there and forget the other's record, so it is indexed again
    on its own."""
    from .. import vectorstore as vs
    with _locked(workspace, artifact):
        vs.delete_by_source(source_of(artifact), workspace, propagate='own')
        _forget(workspace, artifact, keep=uid)


def _purge(workspace: str, artifact: str) -> None:
    from .. import vectorstore as vs
    vs.delete_by_source(source_of(artifact), workspace, propagate='all')
    _forget(workspace, artifact)


def purge(workspace: str | None, artifact: str) -> None:
    """Remove a deleted Artifact's source from search, here and on paired
    devices, and forget that it was indexed."""
    ws = workspace_name(workspace)
    artifact = artifact_ref(artifact)
    with _locked(ws, artifact):
        _purge(ws, artifact)


def catch_up(workspace: str | None = None) -> int:
    """Index every Artifact ``pending`` names, one at a time, logging each
    one that fails (it stays pending). Returns how many were brought up to
    date. Upkeep runs its own loop over ``pending`` with its ledger."""
    ws = workspace_name(workspace)
    done = 0
    for artifact, _ in pending(ws):
        try:
            index(ws, artifact)
            done += 1
        except Exception:  # noqa: BLE001 - one Artifact never stops the others
            log.warning('The Artifact %s was not indexed for search', artifact, exc_info=True)
    return done


# ── After a change, in the background ──

_queue: dict[tuple[str, str], None] = {}
_queue_lock = threading.Lock()
_worker: threading.Thread | None = None


def _model_here() -> bool:
    """Whether the embedding model is on this device, so indexing would not
    download it first."""
    from .. import config, embeddings, mlx_runtime
    if embeddings._model is not None:
        return True
    try:
        if mlx_runtime.enabled():
            return mlx_runtime.model_path(config.MODEL_NAME, config.MODEL_REVISION).is_dir()
        embeddings._model_file(False)
        return True
    except (embeddings.ModelNotDownloaded, ValueError, OSError):
        return False


def index_later(workspace: str, artifact: str) -> None:
    """Index the Artifact in this process's background worker; call it once
    the change committed. Never raises: what it cannot do, upkeep's
    catch-up does."""
    global _worker
    try:
        if not _model_here():
            log.info('The Artifact %s waits for upkeep to index it: the embedding model is not on this device',
                     artifact)
            return
        with _queue_lock:
            _queue[(workspace, artifact)] = None
            if _worker is None:
                _worker = threading.Thread(target=_work, name='imprint-artifact-index', daemon=True)
                _worker.start()
    except Exception:  # noqa: BLE001 - a publish never fails for search
        log.warning('The Artifact %s was not queued for search; upkeep indexes it', artifact, exc_info=True)


def _work() -> None:
    global _worker
    while True:
        with _queue_lock:
            if not _queue:
                _worker = None
                return
            workspace, artifact = next(iter(_queue))
            del _queue[(workspace, artifact)]
        try:
            index(workspace, artifact)
        except Exception:  # noqa: BLE001 - the worker goes on with the next one
            log.warning('The Artifact %s was not indexed for search; upkeep tries again', artifact, exc_info=True)


# ── Reading search for Artifacts ──

def hit_label(source: str, workspace: str | None = None) -> str:
    """How a search result in ``artifact/<id>`` names its Artifact: id,
    title and the dashboard link that follows its latest Version. Never
    raises: it is part of formatting results."""
    artifact = artifact_of(source) or str(source)
    try:
        ws = workspace_name(workspace)
    except ValueError:
        ws = None
    try:
        state = get(artifact, ws)
    except LookupError as error:
        if 'deleted' in str(error):
            return f'artifact:{artifact} (deleted)'
        return f'artifact:{artifact} {link({"id": artifact}, workspace=ws)}'
    except Exception:  # noqa: BLE001 - a result still shows without its title
        return f'artifact:{artifact} {link({"id": artifact}, workspace=ws)}'
    title = ' '.join(str(state.get('title') or '').split())[:80]
    return f'artifact:{artifact} "{title}" {link(state, workspace=ws)}'


def rank(query: str, workspace: str | None = None, limit: int = 20) -> list[tuple[str, float]]:
    """The library search box's order: the Workspace's Artifacts whose
    source matches ``query``, by the hybrid search ``search`` uses,
    restricted to their sources and kept by the same relevance rule, best
    first, as (Artifact id, score), the score being the fused retrieval
    score of its best chunk. Raises when the vector store does."""
    from .. import retrieval, vectorstore as vs
    from ..read_api import relevance_cut_off
    ws = workspace_name(workspace)
    query = (query or '').strip()
    limit = max(1, min(int(limit), 200))
    if not query:
        return []
    sources = [source_of(state['id']) for state in listing(workspace=ws)]
    if not sources:
        return []
    similarity_min, lexical_min = relevance_cut_off()
    best: dict[str, float] = {}
    page, offset = 50, 0
    while len(best) < limit and offset < retrieval.CANDIDATE_LIMIT:
        rows = vs.search(query, limit=page, offset=offset, workspace=ws, source=sources)
        for row in rows:
            artifact = artifact_of(row.get('source'))
            if artifact and artifact not in best and retrieval.relevant(row, similarity_min, lexical_min):
                best[artifact] = round(float(row.get('retrieval_score', row.get('similarity', 0.0))), 6)
        if len(rows) < page:
            break
        offset += page
    return list(best.items())[:limit]


__all__ = ['SOURCE', 'SOURCE_TYPE', 'NO_PROJECT', 'source_of', 'artifact_of', 'text', 'readable', 'markup_text',
           'pending', 'index', 'purge', 'catch_up', 'index_later', 'hit_label', 'rank']
