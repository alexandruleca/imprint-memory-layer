"""Conversations this device tried to learn and could not.

The Stop hook's learner runs out of sight, so a conversation whose learning
fails turn after turn used to look learned. Each failed run is counted here
per conversation and step until that step succeeds, and Home says so once a
client has ``REPEATED`` failed runs. ``data/learning.json`` holds it: learners
take turns through the queue lock, so one process writes at a time.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

# Runs that failed since the last success before Home says so. One is common:
# the next turn's run repeats a run that a busy moment stopped.
REPEATED = 3
# A conversation nobody tried to learn for this long is no news any more.
KEEP_SECONDS = 7 * 86400
_REASON_CHARS = 300

# Where each client keeps its conversations (``cli_conversations.store_transcripts``).
_PLACES = (("cline", r"\.messages\.json$"), ("codex", r"/rollout-[^/]*\.jsonl$"), ("cursor", r"/agent-transcripts/"),
           ("copilot", r"/session-state/"), ("opencode", r"^opencode:|/opencode"), ("claude-code", r"/projects/"))


def client_of(transcript: str) -> str:
    """The client whose conversation ``transcript`` is, by where it is kept; '' when that does not tell."""
    place = transcript.replace("\\", "/")
    return next((client for client, pattern in _PLACES if re.search(pattern, place)), "")


def _path() -> Path:
    from .config import get_data_dir
    return get_data_dir() / "learning.json"


def _read() -> list[dict]:
    try:
        kept = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    oldest = time.time() - KEEP_SECONDS
    return [entry for entry in kept if entry["last"] > oldest] if isinstance(kept, list) else []


def _write(entries: list[dict]) -> None:
    path = _path()
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    for attempt in range(5):
        try:
            partial.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
            os.replace(partial, path)
            return
        except OSError as error:  # Windows refuses while a reader has it open for a moment.
            if attempt == 4:  # learning itself goes on; its log says what Home cannot
                print(f"  the learning record could not be written: {error}", file=sys.stderr, flush=True)
            else:
                time.sleep(0.2)


def failed(transcript: str, step: str, error: BaseException) -> None:
    """One more run of ``step`` ('conversation' or 'summary') that did not learn ``transcript``."""
    from .redaction import redact
    entries = _read()
    entry = next((e for e in entries if (e["transcript"], e["step"]) == (transcript, step)), None)
    now = time.time()
    if entry is None:
        entry = {"transcript": transcript, "step": step, "client": client_of(transcript), "runs": 0, "since": now}
        entries.append(entry)
    reason = " ".join(redact(f"{type(error).__name__}: {error}").split())
    entry.update(runs=entry["runs"] + 1, last=now, error=reason[:_REASON_CHARS])
    _write(entries)


def learned(transcript: str, step: str) -> None:
    """``step`` succeeded for ``transcript``: forget its failed runs."""
    entries = _read()
    left = [entry for entry in entries if (entry["transcript"], entry["step"]) != (transcript, step)]
    if len(left) != len(entries):
        _write(left)


def repeated() -> list[dict]:
    """What Home says: per client and step with at least ``REPEATED`` failed
    runs, how many conversations and runs, since when, and the latest reason."""
    from .cli_conversations import CLIENTS
    groups: dict[tuple[str, str], list[dict]] = {}
    for entry in _read():
        groups.setdefault((entry["client"], entry["step"]), []).append(entry)
    found = []
    for (client, step), entries in groups.items():
        runs = sum(entry["runs"] for entry in entries)
        if runs >= REPEATED:
            latest = max(entries, key=lambda entry: entry["last"])
            found.append({"client": client, "name": CLIENTS.get(client, ""), "step": step, "conversations": len(entries),
                          "runs": runs, "since": min(entry["since"] for entry in entries), "last": latest["last"],
                          "error": latest["error"]})
    return sorted(found, key=lambda group: group["since"])
