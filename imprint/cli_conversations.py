"""Learn coding-client conversations into imprint memory.

Reads Claude Code session transcripts (plus Claude's auto-memory files), Codex
rollouts, Cursor agent conversations, GitHub Copilot sessions, Cline sessions,
OpenCode sessions and Grok sessions, extracts Q+A exchange pairs, classifies
each by type, and stores them as searchable memories. A conversation's
recorded working directory decides its workspace (ADR 0034) and its project
name.

A store is the directory a client keeps its conversations in: Claude Code's
CLAUDE_CONFIG_DIR (default ~/.claude), Codex's CODEX_HOME (default ~/.codex),
Cursor's ~/.cursor, Copilot's COPILOT_HOME (default ~/.copilot), Cline's
sessions directory (default ~/.cline/data/sessions), OpenCode's data directory
(default ~/.local/share/opencode) or Grok's GROK_HOME (default ~/.grok). The
Go CLI's client table names them. In a WSL path context (IMPRINT_WSL_DISTRO,
as the WSL bridge sets it) Linux paths, the store's and the recorded cwds,
resolve the way the bridge resolves them (ADR 0026, ADR 0037).

Usage:
  python -m imprint.cli_conversations --store claude-code|codex|cursor|copilot|cline|opencode|grok <dir> [--store ...]
  python -m imprint.cli_conversations --transcript <path>
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from imprint import chunker, tagger, transcripts, vectorstore as vs
from imprint.classifier import classify
from imprint.projects import derive_project, reuse_worktree_projects, worktree_project
from imprint._cli_signals import install as _install_signals

_install_signals()

C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_CYAN = "\033[0;36m"
C_GREEN = "\033[0;32m"
C_YELLOW = "\033[1;33m"

# Legacy exchange helper keeps brief messages; learning uses readable events.
MIN_EXCHANGE_LEN = 1

# What reading a transcript makes of it. Bump it when a change gives a
# transcript different memories: each conversation is then learned again,
# once, by `imprint learn` or its session's Stop hook (ADR 0080).
# 2: Claude Code messages the client wrote itself are not questions (ADR 0079).
# 3: Complete readable event evidence with source spans (ADRs 0081 and 0082).
LEARNER_VERSION = 3

CLIENTS = {"claude-code": "Claude Code", "codex": "Codex", "cursor": "Cursor", "copilot": "GitHub Copilot", "cline": "Cline",
           "opencode": "OpenCode", "grok": "Grok"}


def parse_exchanges(transcript_path: str) -> list[dict]:
    """Parse a transcript JSONL into Q+A exchange pairs."""
    try:
        entries = list(transcripts.records(transcript_path))
    except (OSError, ValueError):
        return []

    # Get session title if available (Claude Code)
    title = ""
    for e in entries:
        if e.get("type") == "ai-title":
            title = e.get("aiTitle", "")
            break

    # Pair user messages with following assistant responses
    exchanges = []
    user_msgs = []
    assistant_msgs = []

    for e in entries:
        role, text = transcripts.message(e) or (None, "")
        if not text:
            continue
        if role == "user":
            # If we have a pending pair, save it
            if user_msgs and assistant_msgs:
                exchanges.append(_build_exchange(user_msgs, assistant_msgs, title))
            user_msgs = [text]
            assistant_msgs = []
        else:
            assistant_msgs.append(text)

    # Save last pair
    if user_msgs and assistant_msgs:
        exchanges.append(_build_exchange(user_msgs, assistant_msgs, title))

    return exchanges


def _clean_user_text(text: str) -> str:
    """Preserve user markup in the legacy exchange representation."""
    # The transcript adapter identifies client-written context by metadata.
    # Human markup/code is source material, never a system-tag heuristic.
    return text.strip()


def _build_exchange(user_msgs: list[str], assistant_msgs: list[str], title: str) -> dict:
    """Build a single exchange from user + assistant messages.

    Concats ALL assistant messages between user turns (preserves multi-turn
    flow + tool-call narration). No line cap, no code-heavy skip, no
    truncation — long exchanges are split downstream into source spans.
    """
    user_text = _clean_user_text("\n".join(user_msgs))

    # Skip if user message is empty after cleaning (was just system noise).
    if not user_text:
        return {"text": "", "user_text": "", "title": title}

    # Preserve brief acknowledgements as well as long answer blocks.
    parts = [m for m in assistant_msgs if m]
    if not parts:
        return {"text": "", "user_text": "", "title": title}
    assistant_text = "\n\n".join(parts)

    exchange_text = f"Q: {user_text}\n\nA: {assistant_text}"

    return {
        "text": exchange_text,
        "user_text": user_text[:500],
        "title": title,
    }


def identify(transcript_path: str) -> tuple[str, str]:
    """(source key, project) of a transcript, from what it records.

    Claude Code and Cursor name a transcript after its random session id, and
    its first eight characters are the source key. Codex and Cline session
    ids begin with a timestamp, which sessions started close together share,
    and Copilot's can be any string its caller chose, so those are keyed by
    the whole id (transcripts.session).
    """
    cwd = _recorded_cwd(transcript_path)
    return _transcript_source(transcript_path), derive_project(cwd) if cwd else ""


def _transcript_source(transcript_path: str) -> str:
    session = transcripts.session(transcript_path)
    return f"conversation/{session or Path(transcript_path).stem[:8]}"


def _recorded_cwd(transcript_path: str) -> str:
    return next((cwd for cwd in transcripts.cwds(transcript_path) if isinstance(cwd, str)), "")


def store_transcripts(client: str, root: Path) -> list[Path]:
    """Conversation files in a client store."""
    if client == "claude-code":
        # One folder per project; subagent transcripts sit a level deeper.
        return list(root.glob("projects/*/*.jsonl"))
    if client == "cursor":
        # One folder per conversation; its subagents' transcripts sit a level deeper.
        return list(root.glob("projects/*/agent-transcripts/*/*.jsonl"))
    if client == "copilot":
        # One folder per session, named after it.
        return list(root.glob("session-state/*/events.jsonl"))
    if client == "cline":
        # One folder per session, named after it; its subagents' and teammates'
        # messages files there have other names. An imported session belongs
        # to the store it was imported from.
        return [path for path in root.glob("*/*.messages.json")
                if path.name == f"{path.parent.name}.messages.json" and not transcripts.cline_imported(path)]
    if client == "opencode":
        # One SQLite database holds every session: each is exported to a
        # transcript in Imprint's data directory (ADR 0124).
        from . import opencode_sessions
        return opencode_sessions.export(root)
    if client == "grok":
        # One SQLite database per session, exported likewise (ADR 0478).
        from . import grok_sessions
        return grok_sessions.export(root)
    return [*root.glob("sessions/**/rollout-*.jsonl"), *root.glob("archived_sessions/rollout-*.jsonl")]


def owned(transcript_path: str) -> bool:
    """Whether a transcript belongs to this workspace (ADR 0034).

    Like the WSL bridge's Stop check, an unreadable transcript, or one whose
    recorded cwd has no Windows representation (ADR 0026), belongs nowhere.
    """
    from .workspace_policy import transcript_allowed
    try:
        return transcript_allowed(transcript_path)
    except (OSError, ValueError):
        return False


_ROLLOUT_ID = re.compile(r'^rollout-.*-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$', re.I)


def _unreadable_source(client: str, path: Path) -> str:
    """Recover a source key from the naming convention when no record can be read."""
    if client == 'codex' and (rollout := _ROLLOUT_ID.fullmatch(path.stem)):
        session = rollout.group(1)
    elif client == 'opencode':
        session = path.stem
    else:
        session = path.stem[:8]
    return f"conversation/{session}"


def worktree_evidence(stores: list[tuple[str, str]]) -> dict[str, list[str | None]]:
    """Find worktree assignments in one client path context."""
    from .wsl_paths import native_path

    targets: dict[str, list[str | None]] = defaultdict(list)
    with reuse_worktree_projects():
        for client, directory in stores:
            root = Path(native_path(directory))
            try:
                os.listdir(root)  # distinguish an absent client store from an unreadable one
            except FileNotFoundError:
                continue
            for path in store_transcripts(client, root):
                transcript = str(path)
                source = _unreadable_source(client, path)
                try:
                    recorded_source = _transcript_source(transcript)
                    if source != recorded_source == f"conversation/{path.stem[:8]}":
                        targets[source].append("")  # Filename identity survives missing or truncated metadata.
                    source = recorded_source
                    project = worktree_project(_recorded_cwd(transcript))
                except (OSError, ValueError):
                    project = ""  # Keep a readable copy elsewhere from overriding an uncertain source.
                targets[source].append(project)
    return dict(targets)


def repair_worktrees(evidence: list[dict[str, list[str | None]]], *, apply: bool = False) -> list[dict]:
    """Plan or apply source-specific project moves using every registered path context."""
    from . import projects
    from .workspace_policy import workspace_name

    workspace = workspace_name()
    targets: dict[str, set[str | None]] = defaultdict(set)
    for context in evidence:
        for source, candidates in context.items():
            targets[source].update(candidates)
    if not any(len(candidates) == 1 and next(iter(candidates)) for candidates in targets.values()):
        return []

    stored: dict[str, set[str]] = defaultdict(set)
    for row in vs._scroll_all(['source', 'project'], workspace=workspace):
        if source := row.get('source'):
            if source in targets:
                stored[source].add(row.get('project') or '')

    # A source key can be seen in several stores. Leave conflicting evidence alone.
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    for source, old_projects in sorted(stored.items()):
        candidates = targets[source]
        if len(candidates) != 1 or not (target := next(iter(candidates))):
            continue
        for old in old_projects - {target}:
            grouped[old, target].append(source)

    return [{**projects.move(old, target, sources, workspace=workspace, apply=apply), 'source_keys': sources}
            for (old, target), sources in sorted(grouped.items())]


def learn_auto_memory(root: Path) -> int:
    """Import a Claude Code profile's auto-memory files. Returns files stored.

    Claude's folder encoding is ambiguous: a folder's memory files are
    imported only when every transcript beside them belongs to this
    workspace (ADR 0034).
    """
    from .workspace_policy import is_excluded
    stored = 0
    for memory in root.glob("projects/*/memory"):
        folder = memory.parent
        sessions = list(folder.glob("*.jsonl"))
        if not sessions or not all(owned(str(path)) for path in sessions):
            continue

        name = folder.name
        project = "general"
        if "personal" in name:
            project = "personal"
        elif "imprint" in name:
            project = "imprint"

        for f in memory.glob("*.md"):
            try:
                content = f.read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            if not content or is_excluded(path=str(f), source=f"memory/{f.name}"):
                continue
            vs.store(content=content, project=project, type="decision", source=f"memory/{f.name}",
                     source_path=str(f.resolve()), source_type="memory", origin="learned")
            stored += 1
    return stored


def index_transcript(transcript_path: str, source_mtime: float = 0.0,
                     progress: Callable[[int, int], None] | None = None) -> tuple[int, int]:
    """Index a single transcript. Returns (stored chunks, skipped exchanges).

    Prepares exchanges without model inference and replaces the transcript's
    memories with them through vs.replace_source() in small batches, so the
    embedding model sees grouped inputs and only chunks not stored yet are
    embedded.
    """
    from .workspace_policy import is_excluded
    source, project = identify(transcript_path)
    if not owned(transcript_path) or is_excluded(path=transcript_path, source=source):
        return 0, 0
    from . import source_snapshots
    # Retain existing origin identity when improved detection names an old
    # source differently; avoid leaving its old IDs behind.
    old = [meta for meta in source_snapshots.list_metadata() if meta['source'] == source]
    if len(old) == 1:
        project = old[0].get('provenance', {}).get('origin_project', old[0]['project'])
    elif not project and not any(transcripts.cwds(transcript_path)):
        project = 'unassigned'
    from . import conversation_source, source_memory
    from .source_state import fingerprint
    before = fingerprint(transcript_path)
    document = conversation_source.prepare(transcript_path)
    after = fingerprint(transcript_path)
    if before != after:
        raise OSError('Transcript changed while reading; prior snapshot retained')
    source_mtime = source_mtime or before['source_mtime']
    from .tag_backlog import marking
    pending = marking()
    # A long tool output or call is one chunk, embedded from a reduced view (ADR 0162).
    from .long_events import chunk_spans
    records = source_memory.records(document, cuts=chunk_spans(document['text'], document.get('events', [])))
    for record in records:
        relevant = [event for event in document.get('events', [])
                    if event['end'] > record['source_start'] and event['start'] < record['source_end']]
        kinds = sorted({event['kind'] for event in relevant})
        roles = sorted({event['role'] for event in relevant})
        tags = tagger.build_payload_tags(record['content'], llm=False)
        tags.pop('_llm_type', None)
        tags.update(lang='conversation', layer='session', kind=kinds[0] if len(kinds) == 1 else 'conversation')
        mem_type, confidence = classify(record['content'])
        record.update(**{key: value for key, value in before.items() if key != 'source_mtime'},
                      project=project, source=source, source_type='conversation', source_mtime=0.0,
                      type=mem_type if confidence >= 0.2 else 'finding', tags=tags,
                      event_roles=roles, event_kinds=kinds,
                      tag_pending=pending and any(event['kind'] in ('message', 'analysis') and
                                                 event['role'] in ('user', 'assistant') for event in relevant))
    if records:
        records[0]['_source_document'] = document
    stored = 0
    skipped = 0

    if records:
        if progress:
            progress(0, len(records))
        # The transcript's memories become exactly these chunks: those already
        # stored stay as they are, and those its reading no longer gives go
        # (ADR 0080). Small sub-batches move progress after each one, and a
        # transcript with hundreds of exchanges never forms one giant batch.
        from .embeddings import default_batch_size
        stored, _ = vs.replace_source(records, source, project, batch_size=min(8, default_batch_size()),
                                      progress=progress)
        vs.complete_conversation(source, source_mtime, LEARNER_VERSION)

    return stored, skipped


def learn(stores: list[tuple[str, str]]) -> int:
    """Learn every conversation in the given client stores.

    Returns 1 when a store could not be read; the other stores are still
    learned. A conversation reachable through more than one store is learned
    once: its source key is the state, and the newest copy is read.
    """
    from .wsl_paths import native_path

    print()
    found: dict[str, tuple[str, float]] = {}
    unreadable = []
    memory_files = 0
    for client, directory in stores:
        root = Path(native_path(directory))
        label = f"{CLIENTS[client]} {root}"
        try:
            # Globbing skips unreadable folders silently: list the profile
            # itself so a store that cannot be reached is reported.
            os.listdir(root)
        except FileNotFoundError:
            print(f"  {C_DIM}{label}: no profile directory{C_RESET}")
            continue
        except OSError as error:
            unreadable.append(label)
            print(f"  {C_YELLOW}{label}: could not be read ({error}){C_RESET}")
            continue
        try:
            paths = store_transcripts(client, root)
        except Exception as error:  # one client's store must not keep the others from being learned
            unreadable.append(label)
            print(f"  {C_YELLOW}{label}: could not be read ({type(error).__name__}: {error}){C_RESET}")
            continue
        print(f"  {C_CYAN}{label}: {len(paths)} conversations{C_RESET}", flush=True)
        if client == "claude-code":
            memory_files += learn_auto_memory(root)
        for path in paths:
            try:
                mtime = path.stat().st_mtime
                source = _transcript_source(str(path))
            except (OSError, ValueError):
                continue
            if source not in found or found[source][1] < mtime:
                found[source] = (str(path), mtime)

    # Pre-filter unchanged transcripts via stored mtime (same logic as cli_index),
    # before reading any conversation in full. Another learner version's
    # memories have no watermark, so their transcripts are learned again.
    from .source_memory import profile as source_profile
    known_mtimes = vs.get_source_mtimes(learner_version=LEARNER_VERSION, source_profile=source_profile())
    filtered = []
    pre_skipped = 0
    not_owned = 0
    for source, (path, fmtime) in found.items():
        stored_mtime = known_mtimes.get(source, 0)
        if stored_mtime and abs(stored_mtime - fmtime) < 1.0:
            pre_skipped += 1
            continue
        if not owned(path):
            not_owned += 1
            continue
        filtered.append((path, source, fmtime, bool(stored_mtime)))

    print()
    print(f"  {C_CYAN}Found {len(found)} conversations"
          f" ({pre_skipped} unchanged, {not_owned} not this workspace's, {len(filtered)} to index){C_RESET}")
    print(flush=True)

    total_stored = 0
    total_skipped = 0
    reindexed = 0

    from . import learning_health
    from .progress import Task
    errors = 0
    cancelled = False
    completed = 0
    # Reading counts conversations; embedding counts one conversation's chunks.
    with reuse_worktree_projects(), Task("learn", phase="reading", unit="conversations", total=len(filtered)) as task:
        for idx, (path, source, fmtime, stale) in enumerate(filtered):
            where = f"{idx + 1}/{len(filtered)} {source}"
            task.update(idx, total=len(filtered), phase="reading", unit="conversations",
                        stored=total_stored, skipped=total_skipped, detail=where)

            def batch_progress(done, total):
                task.update(done, total=total, phase="embedding", unit="chunks", stored=total_stored + done)

            try:
                # A modified transcript's chunks are replaced by index_transcript.
                reindexed += stale
                stored, skipped = index_transcript(path, source_mtime=fmtime, progress=batch_progress)
                learning_health.learned(path, "conversation")
                total_stored += stored
                total_skipped += skipped
                completed += 1
            except KeyboardInterrupt:
                task.note(f"\n  {C_YELLOW}Cancelled{C_RESET} — progress saved. Re-run to continue.")
                cancelled = True
                break
            except Exception as error:
                errors += 1
                task.note(f"  {C_YELLOW}Failed {source}: {type(error).__name__}: {error}{C_RESET}")
                learning_health.failed(path, "conversation", error)

        task.update(completed, total=len(filtered), phase="reading", unit="conversations",
                    stored=total_stored, skipped=total_skipped, detail="")
        print(flush=True)
        task.finish(f"{C_GREEN}═══ Conversations Indexed ═══{C_RESET} {completed}/{len(filtered)} completed")

    print(f"  Stored:   {total_stored} chunks")
    if memory_files:
        print(f"  Memory:   {memory_files} auto-memory files")
    if pre_skipped:
        print(f"  Unchanged:{pre_skipped} transcripts (skipped)")
    if reindexed:
        print(f"  Re-indexed:{reindexed} modified transcripts")
    print(f"  Skipped:  {total_skipped}")
    if errors:
        print(f"  Errors:   {errors} transcripts (re-run to retry)")
    from .tag_backlog import report
    report(total_stored)
    for label in unreadable:
        print(f"  {C_YELLOW}Not learned: {label} could not be read{C_RESET}")
    print()
    return 130 if cancelled else (1 if unreadable or errors else 0)


def main():
    parser = argparse.ArgumentParser(description="Learn coding-client conversations.")
    parser.add_argument("--store", nargs=2, action="append", default=[], metavar=("CLIENT", "DIR"),
                        help="client store to learn (claude-code, codex, cursor, copilot, cline, opencode or grok); repeatable")
    parser.add_argument("--transcript", help="index a single transcript")
    parser.add_argument("--repair-worktrees", action="store_true", help="preview project moves for indexed worktree conversations")
    parser.add_argument("--apply", action="store_true", help="apply the worktree conversation repair")
    parser.add_argument("--worktree-evidence", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.apply and not args.repair_worktrees:
        parser.error("--apply requires --repair-worktrees")
    if args.transcript and (args.repair_worktrees or args.worktree_evidence):
        parser.error("worktree repair uses client stores, not --transcript")

    if args.transcript:
        stored, skipped = index_transcript(args.transcript)
        print(f"  Stored {stored}, skipped {skipped} exchanges")
        return 0
    if not args.store and not args.repair_worktrees and not args.worktree_evidence:
        parser.error("give --store or --transcript")
    for client, _ in args.store:
        if client not in CLIENTS:
            parser.error(f"unknown client {client!r}; expected one of {', '.join(CLIENTS)}")
    stores = [tuple(store) for store in args.store]
    if args.worktree_evidence:
        try:
            print(json.dumps(worktree_evidence(stores)))
        except (OSError, sqlite3.Error, ValueError) as error:
            parser.exit(2, f"Could not check the client stores: {error}\n")
        return 0
    if args.repair_worktrees:
        try:
            evidence = [worktree_evidence(stores)] if stores else json.load(sys.stdin)
            result = repair_worktrees(evidence, apply=args.apply)
        except (OSError, sqlite3.Error, ValueError) as error:
            parser.exit(2, f"Worktree conversation repair failed: {error}\n")
        print(json.dumps({"applied": args.apply, "moves": result}, indent=2))
        return 0
    return learn(stores)


if __name__ == "__main__":
    sys.exit(main())
