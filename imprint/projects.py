"""Project detection — finds real project roots and extracts canonical names.

Instead of using top-level directory names, this scans for manifest files
(package.json, go.mod, pyproject.toml, etc.) to identify actual projects.
The canonical name is used for cross-machine identity — the same project
at different paths on different machines gets the same project name.
"""

import json
import os
import posixpath
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path

# Manifest files that indicate a project root, in priority order
MANIFESTS = [
    "package.json",
    "go.mod",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Cargo.toml",
    "composer.json",
    "pom.xml",
    "build.gradle",
    "Gemfile",
    "mix.exs",
    "requirements.txt",  # Python fallback — no name extraction, uses dir name
]

# Directories to skip entirely
SKIP_DIRS = {
    "node_modules", "__pycache__", ".venv", "dist", "build", ".git",
    ".next", ".nuxt", "vendor", "coverage", ".cache", ".turbo",
    ".idea", ".vscode", ".gitlab", "target", ".cargo",
}


# A user's home as it begins a folder name: Linux /home/<user>, macOS
# /Users/<user>, Windows <drive>:\Users\<user>.
_HOME_FOLDER = re.compile(r"-home-|-Users-|[A-Za-z]--Users-")
_DISPATCH_WORKTREE = re.compile(
    r"^(?:[A-Za-z]:)?/(?:.*/)?\.imprint/worktrees/(?P<project>[A-Za-z0-9_][A-Za-z0-9._-]*)/(?P<task>[^/]+)(?:/|$)"
)


def worktree_folder_name(project: str) -> str:
    """The project directory name used in the Dispatcher worktree path."""
    return re.sub(r'[^A-Za-z0-9._-]+', '-', project).strip('-.') or 'project'


def _task_project(task_id: str, workspace: str | None) -> str | None:
    from .tasks.view import project_of

    try:
        return project_of(task_id, workspace)
    except LookupError:
        return None


def _known_projects(workspace: str | None) -> set[str]:
    from . import workspace_policy as policy
    from .tasks.view import project_names

    known = project_names(workspace)
    with policy._db(immediate=False) as conn:
        known.update(name for name, in conn.execute('SELECT project FROM project_roots WHERE workspace=?',
                                                   (policy.workspace_name(workspace),)))
    return known


_worktree_reads = ContextVar('worktree_project_reads', default=(_task_project, _known_projects))


@contextmanager
def reuse_worktree_projects():
    """Share Board lookups within one transcript batch."""
    token = _worktree_reads.set((cache(_task_project), cache(_known_projects)))
    try:
        yield
    finally:
        _worktree_reads.reset(token)


def worktree_project(cwd: str, workspace: str | None = None) -> str | None:
    """Project of a recorded Dispatcher worktree, including removed worktrees.

    Return None for ordinary paths and an empty name for ambiguous matches.
    A task id can resolve two known projects that share one folder name.
    """
    worktree = _DISPATCH_WORKTREE.match(posixpath.normpath(cwd.replace('\\', '/')))
    if not worktree:
        return None
    task_project, known_projects = _worktree_reads.get()
    slug = worktree['project']
    task_id = worktree['task'].partition('.')[0]
    if re.fullmatch(r'T-[A-Za-z0-9]+', task_id):
        project = task_project(task_id, workspace)
        if project is not None and worktree_folder_name(project) == slug:
            return project
    candidates = {name for name in known_projects(workspace) if worktree_folder_name(name) == slug}
    if len(candidates) > 1:
        return ''
    return next(iter(candidates), slug)


def derive_project(cwd: str) -> str:
    """Derive the project name from a recorded working directory.

    Dispatcher worktree paths use the canonical project when known, even
    after the worktree has been removed.

    The name is read from Claude Code's folder name for that directory (every
    character other than a letter or digit becomes "-"), as learning always
    has: -home-user-code-node-my-web-app gives my-web-app and
    -home-user-code-imprint gives imprint. Using the recorded cwd instead of
    the path a transcript was found at gives a conversation one name however
    its store is reached (natively or through \\\\wsl.localhost), and gives
    Codex, Cursor, Copilot and Cline sessions the same names as Claude Code
    sessions. A home on macOS (/Users/user/code/imprint) or Windows
    (C:\\Users\\user\\code\\imprint) names projects as a Linux home does.
    """
    if (worktree := worktree_project(cwd)) is not None:
        return worktree
    folder = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    if not _HOME_FOLDER.match(folder) or "code-" not in folder:
        # Keep established names stable. For other layouts use approved project
        # mappings first, then the nearest actual project manifest, not a home
        # directory or an arbitrary host cwd.
        if not cwd:
            return ''
        from . import workspace_policy as policy
        from .wsl_paths import native_path
        path = Path(native_path(cwd))
        if not path.is_absolute() or not path.is_dir():
            return ''
        path = path.resolve()
        with policy._db(immediate=False) as conn:
            mappings = list(conn.execute('SELECT project, path FROM project_roots WHERE workspace=?', (policy.workspace_name(),)))
        for name, root in sorted(mappings, key=lambda row: -len(row[1])):
            if path == Path(root) or Path(root) in path.parents:
                return name
        for parent in [path, *list(path.parents)[:8]]:
            if parent == Path.home() or parent == Path(parent.anchor):
                break
            for manifest in MANIFESTS:
                if (parent / manifest).is_file():
                    return _extract_name(parent / manifest, manifest, parent)
        return ''
    remainder = folder[folder.index("code-") + 5:]
    # Skip known group prefixes (org dirs, language dirs, etc.) up to the
    # first segment that starts the project name.
    skip = {"node", "python", "php", "personal", "workspaces"}
    segments = remainder.split("-")
    while segments and segments[0] in skip:
        segments.pop(0)
    return "-".join(segments) or remainder


def find_projects(root_dir: str, max_depth: int = 4) -> list[dict]:
    """Recursively find project roots under root_dir.

    Returns list of {name, path, manifest, type} dicts.
    Name is the canonical project identity (from manifest, not path).
    """
    root = Path(root_dir).resolve()
    projects = []
    seen_paths = set()

    def _walk(current: Path, depth: int):
        if depth > max_depth:
            return
        if not current.is_dir():
            return
        if current.name in SKIP_DIRS or current.name.startswith("."):
            return

        # Check for manifest files at this level
        for manifest in MANIFESTS:
            manifest_path = current / manifest
            if manifest_path.exists():
                name = _extract_name(manifest_path, manifest, current)
                real = str(current.resolve())
                if real not in seen_paths:
                    seen_paths.add(real)
                    projects.append({
                        "name": name,
                        "path": str(current),
                        "manifest": manifest,
                        "type": _project_type(manifest),
                    })
                return  # Don't recurse into sub-projects (e.g. monorepo packages)

        # No manifest here — recurse into subdirs
        try:
            for child in sorted(current.iterdir()):
                if child.is_dir():
                    _walk(child, depth + 1)
        except PermissionError:
            pass

    _walk(root, 0)

    # Always register the root as a fallback project when it isn't already
    # one (i.e. no manifest at root). This ensures manifest-less sibling
    # directories — a folder of HTML files, a docs-only dir, a data export —
    # still get indexed when ingesting a mixed parent directory. The root
    # fallback scan excludes paths already claimed by manifested sub-projects
    # via the `exclude_paths` field so files aren't double-indexed.
    root_is_project = any(Path(p["path"]).resolve() == root for p in projects)
    if not root_is_project:
        projects.append({
            "name": _sanitize_name(root.name) or "data",
            "path": str(root),
            "manifest": "",
            "type": "data",
            "exclude_paths": [p["path"] for p in projects],
        })

    return projects


def _sanitize_name(name: str) -> str:
    """Lowercase, strip leading dots, replace spaces with hyphens."""
    name = (name or "").strip().lstrip(".")
    return re.sub(r"\s+", "-", name)


def _extract_name(manifest_path: Path, manifest: str, project_dir: Path) -> str:
    """Extract canonical project name from a manifest file."""
    try:
        if manifest == "package.json":
            data = json.loads(manifest_path.read_text(encoding='utf-8'))
            name = data.get("name", "")
            # Strip npm scope prefix (@org/name → name)
            if "/" in name:
                name = name.split("/")[-1]
            return name or project_dir.name

        if manifest == "go.mod":
            content = manifest_path.read_text(encoding='utf-8')
            match = re.search(r"^module\s+(.+)$", content, re.MULTILINE)
            if match:
                # Use last path segment: github.com/user/repo → repo
                return match.group(1).strip().rsplit("/", 1)[-1]

        if manifest == "pyproject.toml":
            content = manifest_path.read_text(encoding='utf-8')
            match = re.search(r'name\s*=\s*"([^"]+)"', content)
            if match:
                return match.group(1)

        if manifest == "Cargo.toml":
            content = manifest_path.read_text(encoding='utf-8')
            match = re.search(r'name\s*=\s*"([^"]+)"', content)
            if match:
                return match.group(1)

        if manifest == "composer.json":
            data = json.loads(manifest_path.read_text(encoding='utf-8'))
            name = data.get("name", "")
            if "/" in name:
                name = name.split("/")[-1]
            return name or project_dir.name

    except Exception:
        pass

    return project_dir.name


def _project_type(manifest: str) -> str:
    """Infer project type from manifest."""
    return {
        "package.json": "node",
        "go.mod": "go",
        "pyproject.toml": "python",
        "setup.py": "python",
        "setup.cfg": "python",
        "Cargo.toml": "rust",
        "composer.json": "php",
        "pom.xml": "java",
        "build.gradle": "java",
        "Gemfile": "ruby",
        "mix.exs": "elixir",
        "requirements.txt": "python",
    }.get(manifest, "unknown")


# ── Moving memories between projects (ADR 0036) ─────────────────
#
# A writer names each memory's project: ingestion from the directory layout,
# learning from the conversation's working directory, MCP and URL ingestion
# from their argument, sync from the peer. That name is the memory's origin
# project (payload ``origin_project``). The workspace's placement rules map an
# origin project, either whole or narrowed to one source key, to the project
# the memory is placed in. vectorstore applies them on every write, as it
# applies purge exclusions, so a move outlives refresh, learning and sync.
# Rules are this device's policy for one workspace, like roots, exclusions
# and project mappings, and are never synced.

def _placement_rules(conn, workspace: str) -> dict[tuple[str, str], str]:
    return {(project, source): target for project, source, target in conn.execute(
        "SELECT project, source, target FROM placements WHERE workspace=? AND target!=''", (workspace,))}


def _save_rules(conn, workspace: str, old: dict, new: dict) -> None:
    """Write the rules that changed between ``old`` and ``new``. A removed
    rule stays as an empty target with its time, so the removal reaches
    paired devices like any other change (ADR 0134). Each change is stamped
    after the one it replaces, even within one tick of a coarse clock, so
    a peer always takes it."""
    import time
    now = time.time()
    for key in set(old) | set(new):
        if old.get(key) != new.get(key):
            held = conn.execute("SELECT updated_at FROM placements WHERE workspace=? AND project=? AND source=?",
                                (workspace, *key)).fetchone()
            stamp = max(now, float(held[0] or 0) + 0.001) if held else now
            conn.execute("INSERT OR REPLACE INTO placements (workspace, project, source, target, updated_at) "
                         "VALUES (?, ?, ?, ?, ?)", (workspace, *key, new.get(key, ""), stamp))


def placement(origin: str, source: str, rules: dict[tuple[str, str], str]) -> str:
    """The project for memories that ``origin`` names with ``source``:
    a rule for that source, else one for the whole origin, else the origin."""
    return rules.get((origin, source)) or rules.get((origin, "")) or origin


def place(records: list[dict], workspace: str | None = None) -> list[dict]:
    """``records`` in the projects this workspace's rules place them in.

    Placement always starts from the origin, so placing a placed record again
    (a nested store, or a record coming back from a peer) changes nothing. A
    record that carries a logical ID (sync) gets the same kind of ID under
    its placed project.
    """
    from . import workspace_policy as policy
    from .device import origin_project
    ws = policy.workspace_name(workspace)
    with policy._db(immediate=False) as conn:
        rules = _placement_rules(conn, ws)
    from .project_associations import accepted
    associations = accepted(ws)
    placed = []
    for record in records:
        origin = origin_project(record)
        project = placement(origin, record.get("source", ""), rules)
        moved = {**record, "project": project, "origin_project": origin}
        # Local decisions are authoritative, including when a peer sends links.
        moved['related_projects'] = sorted(set(associations.get((origin, record.get('source', '')), [])) - {project})
        if record.get("id") and project != record.get("project", ""):
            from .vectorstore import relabeled_id
            moved["id"] = relabeled_id(record["id"], record, project=project)
        placed.append(moved)
    return placed


def _moved_rules(rules: dict, project: str, target: str, pairs: set[tuple[str, str]],
                 whole: bool) -> dict:
    """Rules after moving ``pairs`` ((origin, source) of the moved memories) from
    ``project`` to ``target``. Moving the whole project also sends whatever was
    placed in it, and its own name, to ``target``. Rules that only restate the
    default are dropped, so moving something back leaves no rule behind."""
    new = dict(rules)
    if whole:
        new = {key: target if value == project else value for key, value in new.items()}
        new.setdefault((project, ""), target)
    for origin, source in pairs:
        if placement(origin, source, new) != target:
            new[(origin, source)] = target
    new = {key: value for key, value in new.items() if key[1] or value != key[0]}
    return {key: value for key, value in new.items()
            if not key[1] or value != new.get((key[0], ""), key[0])}


def project_name(value) -> str:
    if (not isinstance(value, str) or not value or value != value.strip() or len(value) > 256
            or not value.isprintable()):
        raise ValueError("A project name of 1-256 printable characters, without surrounding spaces, is required")
    return value


def move(project: str, target: str, sources: list[str] | None = None, *,
         workspace: str | None = None, apply: bool = False) -> dict:
    """Preview, or apply, moving a project's memories to ``target``.

    ``sources`` selects source keys; None moves the whole project, merging it
    into ``target`` when that project exists. Applying records the placement
    rules first, then rewrites each memory under ``target`` with its vector,
    source key and provenance unchanged, and removes the old copy. Graph
    facts reference source keys, which do not change. An interrupted apply
    leaves duplicates, never losses; applying again finishes it.
    """
    from qdrant_client import models as qm
    from . import vectorstore as vs, workspace_policy as policy
    from .device import origin_project
    ws = policy.workspace_name(workspace)
    # Memories stored without a project can leave it source by source (ADR
    # 0130); "no project" as a whole is not a project to merge.
    if project != "" or sources is None:
        project = project_name(project)
    target = project_name(target)
    if project == target:
        raise ValueError("Choose a different target project")
    if sources is not None:
        if not sources or not all(isinstance(source, str) and source for source in sources):
            raise ValueError("Select at least one source")
        sources = sorted(set(sources))
    must = [qm.FieldCondition(key="project", match=qm.MatchValue(value=project))]
    if sources is not None:
        must.append(qm.FieldCondition(key="source", match=qm.MatchAny(any=sources)))
    selection = qm.Filter(must=must)
    client, coll = vs._ensure_collection(ws)

    def scan(**options):
        offset = None
        while True:
            points, offset = client.scroll(collection_name=coll, scroll_filter=selection, limit=256,
                                           offset=offset, **options)
            yield points
            if offset is None:
                return

    pairs, moved_sources, chunks = set(), set(), 0
    for points in scan(with_payload=["project", "source", "origin_project"], with_vectors=False):
        for point in points:
            payload = point.payload or {}
            pairs.add((origin_project(payload), payload.get("source", "")))
            moved_sources.add(payload.get("source", ""))
            chunks += 1
    result = {"workspace": ws, "project": project, "target": target, "whole": sources is None,
              "chunks": chunks, "sources": len(moved_sources - {""}),
              "target_exists": bool(client.count(coll, count_filter=qm.Filter(must=[
                  qm.FieldCondition(key="project", match=qm.MatchValue(value=target))]), exact=True).count),
              "sample": sorted(moved_sources - {""})[:20], "applied": apply}
    if not apply:
        return result
    # Rules first, like purge's exclusion: a write that lands while points are
    # rewritten is already placed in the target.
    with policy._db() as conn:
        old = _placement_rules(conn, ws)
        rules = _moved_rules(old, project, target, pairs, sources is None)
        _save_rules(conn, ws, old, rules)
    _apply_rules(ws, rules, {project}, sources)
    vs._wal_log("move", workspace=ws, project=project, target=target, chunks=chunks,
                sources=len(moved_sources))
    return result


def _apply_rules(workspace: str, rules: dict, projects: set[str] | None = None,
                 sources: list[str] | None = None) -> int:
    """Rewrite the memories, and source snapshots, that ``rules`` place in
    another project than the one they sit in: those in ``projects`` (every
    project when None), narrowed to ``sources``. Each memory keeps its
    vector, source key and provenance and takes the ID of its new project;
    the old copy goes. Graph facts reference source keys, which do not
    change. An interrupted run leaves duplicates, never losses, and running
    again finishes it. Returns how many memories moved."""
    from qdrant_client import models as qm
    from . import config, note_journal, person_notes, source_snapshots, vectorstore as vs
    from .device import origin_project
    from .project_associations import accepted
    from .workspace_policy import exclusion_rules, record_excluded, write_guard
    if projects is not None and not projects:
        return 0
    must = []
    if projects is not None:
        must.append(qm.FieldCondition(key="project", match=qm.MatchAny(any=sorted(projects))))
    if sources is not None:
        must.append(qm.FieldCondition(key="source", match=qm.MatchAny(any=sorted(sources))))
    client, coll = vs._ensure_collection(workspace)
    # A purge records its exclusion before it deletes the points. Leave
    # those points and heads in place for the purge to finish.
    excluded = exclusion_rules(workspace)
    fields = ["project", "source", "origin_project"]
    if any(rule['kind'] == 'path' for rule in excluded):
        fields.extend(["source_path", "source_path_local"])
    stale, origins, moved, offset = [], {}, set(), None
    while True:
        points, offset = client.scroll(collection_name=coll, scroll_filter=qm.Filter(must=must) if must else None,
                                       limit=256, offset=offset, with_payload=fields, with_vectors=False)
        for point in points:
            payload = point.payload or {}
            origin, source = origin_project(payload), payload.get("source", "")
            if excluded and record_excluded(payload, excluded):
                continue
            origins.setdefault((payload.get("project", ""), source), origin)
            if placement(origin, source, rules) != payload.get("project", ""):
                stale.append(point.id)
                moved.add(source)
        if offset is None:
            break
    associations = accepted(workspace) if stale else {}
    for start in range(0, len(stale), 256):
        rewritten = []
        retired = []
        for point in client.retrieve(collection_name=coll, ids=stale[start:start + 256], with_payload=True,
                                     with_vectors=True):
            payload = point.payload or {}
            origin = origin_project(payload)
            placed = placement(origin, payload.get("source", ""), rules)
            memory_id = vs.relabeled_id(payload.get("_mid") or "", payload, project=placed)
            vector = point.vector if isinstance(point.vector, dict) else {config.QDRANT_VECTOR_NAME: point.vector}
            rewritten.append(qm.PointStruct(id=vs._point_uuid(memory_id), vector=vector, payload={
                **payload, "_mid": memory_id, "project": placed, "origin_project": origin,
                "related_projects": sorted(set(associations.get((origin, payload.get('source', '')), [])) - {placed})}))
            if payload.get('_mid') and payload['_mid'] != memory_id:
                retired.append(payload['_mid'])
        if not rewritten:
            continue
        vs._persist_points(client, coll, rewritten, workspace)
        kept = {point.id for point in rewritten}
        # Forget and delete under the guard, as every delete does: an import
        # rebuild between them would journal the retired note again.
        with write_guard([], workspace):
            note_journal.forget(retired, workspace)
            client.delete(collection_name=coll, wait=True, points_selector=qm.PointIdsList(
                points=[point_id for point_id in stale[start:start + 256] if point_id not in kept]))
    if stale:
        with vs._cache_lock:
            vs._id_caches.pop(coll, None)
    for metadata in source_snapshots.shareable(source_snapshots.list_metadata(workspace), workspace):
        if (projects is not None and metadata['project'] not in projects) or (
                sources is not None and metadata['source'] not in sources):
            continue
        origin = (origins.get((metadata['project'], metadata['source']))
                  or (metadata.get('provenance') or {}).get('origin_project') or metadata['project'])
        placed = placement(origin, metadata['source'], rules)
        if placed != metadata['project']:
            snapshot = source_snapshots.get(metadata['source'], metadata['project'], workspace)
            source_snapshots.publish(source_snapshots.rehome(snapshot, placed), workspace)
            source_snapshots.remove(metadata['source'], metadata['project'], workspace, preserve_associations=True)
            moved.add(metadata['source'])
    person_notes.renew(workspace, moved)
    return len(stale)


def unplace(origin: str, source: str, *, workspace: str | None = None) -> dict:
    """Drop the rule that places one source of ``origin`` on its own: its
    memories go back where the origin's other memories are. Organize's undo
    of a move it made itself (ADR 0133)."""
    from . import vectorstore as vs, workspace_policy as policy
    ws = policy.workspace_name(workspace)
    with policy._db() as conn:
        old = _placement_rules(conn, ws)
        if (origin, source) not in old:
            return {"workspace": ws, "moved": 0}
        rules = {key: value for key, value in old.items() if key != (origin, source)}
        _save_rules(conn, ws, old, rules)
    moved = _apply_rules(ws, rules, {old[(origin, source)]}, [source])
    vs._wal_log("move", workspace=ws, project=old[(origin, source)], target=placement(origin, source, rules),
                chunks=moved, sources=1)
    return {"workspace": ws, "moved": moved, "project": placement(origin, source, rules)}


def assign(origin: str, source: str, target: str, *, workspace: str | None = None, stored: bool = True) -> dict:
    """Place one source of ``origin`` in ``target`` from now on. The rule is
    saved at once, so every later write follows it. The memories already
    stored move now, or in the queue's next ``apply-placements`` job when an
    ingestion or maintenance job holds the lock or the vector store does not
    answer. ``target`` may be where the origin's other memories are, which
    drops the source's own rule. ``stored=False``: nothing of the source is
    stored yet, so there is nothing to move."""
    import logging
    from . import placement_sync, queue, workspace_policy as policy
    ws = policy.workspace_name(workspace)
    target = project_name(target)
    with policy._db() as conn:
        old = _placement_rules(conn, ws)
        before = placement(origin, source, old)
        rules = {key: value for key, value in old.items() if key != (origin, source)}
        if placement(origin, source, rules) != target:
            rules[(origin, source)] = target
        _save_rules(conn, ws, old, rules)
    moved = 0
    if before != target and stored:
        try:
            moved = placement_sync.apply(ws, {before}, [source])
        except Exception as error:
            logging.getLogger(__name__).warning('Placing %s in %s waits for the queue: %s', source, target, error)
            queue.submit(placement_sync.COMMAND, {"workspace": ws})
    return {"workspace": ws, "project": target, "from": before, "moved": moved}


def placed(origin: str, sources: list[str], workspace: str | None = None) -> dict[str, str]:
    """The project each of ``origin``'s ``sources`` is placed in."""
    from . import workspace_policy as policy
    ws = policy.workspace_name(workspace)
    with policy._db(immediate=False) as conn:
        rules = _placement_rules(conn, ws)
    return {source: placement(origin, source, rules) for source in sources}


def locked(action: str, function, *args, **options):
    """Run ``function`` holding the ingestion lock, as moves and purges do."""
    from . import queue_lock
    fd = queue_lock.acquire(action, "", block=False)
    if fd is None:
        raise ValueError("An ingestion or maintenance job is running; retry after it finishes")
    try:
        return function(*args, **options)
    finally:
        queue_lock.release(fd)


def run_move(project: str, target: str, sources: list[str] | None = None, **options) -> dict:
    """API entry point; shares the ingestion lock like purge."""
    return locked("move", move, project, target, sources, **options)


def main():
    """``imprint move``: the CLI holds the ingestion lock, as for purge."""
    import argparse
    import json
    parser = argparse.ArgumentParser(
        prog="istaryo move",
        description="Move a project's memories, or some of its sources, to another project. "
                    "Previews unless --apply.")
    parser.add_argument("project", help="Project to move from")
    parser.add_argument("target", help="Project to move to; created if new, merged into if it exists")
    parser.add_argument("--source", action="append", dest="sources", metavar="KEY",
                        help="Move only this source key (repeatable); default: the whole project")
    parser.add_argument("--workspace")
    parser.add_argument("--apply", action="store_true", help="Move the memories and keep later writes there")
    args = parser.parse_args()
    try:
        result = move(args.project, args.target, args.sources, workspace=args.workspace, apply=args.apply)
    except ValueError as error:
        parser.exit(2, f"error: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
