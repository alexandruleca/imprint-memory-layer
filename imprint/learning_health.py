"""Conversations this device tried to learn and could not.

The Stop hook's learner runs out of sight, so a conversation whose learning
fails turn after turn used to look learned. Each failed run is counted here
per conversation and step until that step succeeds, and Home says so once a
client has ``REPEATED`` failed runs in a workspace. ``data/learning.json`` holds it: learners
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

# Where each client keeps its conversations (``cli_conversations.store_transcripts``;
# Grok's hooks name a transcript in Cursor's format in its own home).
_PLACES = (("grok", r"/agent-host/projects/|/daemon/run/[^/]+/projects/|/grok_sessions/"), ("cline", r"\.messages\.json$"), ("codex", r"/rollout-[^/]*\.jsonl$"), ("cursor", r"/agent-transcripts/"),
           ("copilot", r"/session-state/"), ("opencode", r"^opencode:|/opencode"), ("claude-code", r"/projects/"))


def client_of(transcript: str) -> str:
    """The client whose conversation ``transcript`` is, by where it is kept; '' when that does not tell."""
    place = transcript.replace("\\", "/")
    return next((client for client, pattern in _PLACES if re.search(pattern, place)), "")


def _same(transcript: str) -> str:
    """One spelling for a conversation the Stop hook and ``istaryo learn`` name
    differently: a WSL share's two names, a drive's letter, slashes, and an
    OpenCode or Grok session against the transcript exported from it."""
    place = transcript.replace("\\", "/").casefold()
    if exported := re.search(r"/opencode_sessions/.*?([^/]+)\.jsonl$", place):
        return f"opencode:{exported[1]}"
    if client_of(place) == "grok":
        return f"grok:{place.rsplit('/', 1)[-1]}"
    return re.sub(r"^//wsl\$/", "//wsl.localhost/", place)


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


def _reason(error: BaseException) -> str:
    from . import redaction
    said = f"{type(error).__name__}: {error}"
    try:
        said = redaction.redact(said)
    except RuntimeError as refused:  # the Privacy Filter cannot run: say that, and keep nothing it did not read
        said = redaction.apply(str(refused), redaction.rule_spans(str(refused)))
    return " ".join(said.split())[:_REASON_CHARS]


def _write(entries: list[dict]) -> None:
    path = _path()
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    for attempt in range(5):
        try:
            partial.write_text(json.dumps(entries), encoding="utf-8")
            os.replace(partial, path)
            return
        except OSError as error:  # Windows refuses while a reader has it open for a moment.
            if attempt == 4:  # learning itself goes on; its log says what Home cannot
                print(f"  the learning record could not be written: {error}", file=sys.stderr, flush=True)
            else:
                time.sleep(0.2)


def failed(transcript: str, step: str, error: BaseException) -> None:
    """One more run of ``step`` ('conversation', 'extraction' or 'summary') that did not learn ``transcript``."""
    from .config import get_active_workspace
    entries = _read()
    entry = next((e for e in entries if (_same(e["transcript"]), e["step"]) == (_same(transcript), step)), None)
    now = time.time()
    if entry is None:
        entry = {"transcript": transcript, "step": step, "client": client_of(transcript), "runs": 0, "since": now}
        entries.append(entry)
    entry.update(runs=entry["runs"] + 1, last=now, error=_reason(error), workspace=get_active_workspace())
    _write(entries)


def learned(transcript: str, step: str) -> None:
    """``step`` succeeded for ``transcript``: forget its failed runs. The steps
    after the first run only when a turn ends, so a conversation that is over
    never has another: a success with any of the client's ends theirs."""
    client = client_of(transcript)

    def over(entry: dict) -> bool:
        return entry["step"] == step and (_same(entry["transcript"]) == _same(transcript)
                                          or (step != "conversation" and entry["client"] == client))
    entries = _read()
    left = [entry for entry in entries if not over(entry)]
    if len(left) != len(entries):
        _write(left)


def repeated() -> list[dict]:
    """What Home says: per client, step and workspace with at least
    ``REPEATED`` failed runs, how many conversations and runs, since when, and
    the latest reason."""
    from .cli_conversations import CLIENTS
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for entry in _read():
        groups.setdefault((entry["client"], entry["step"], entry["workspace"]), []).append(entry)
    found = []
    for (client, step, workspace), entries in groups.items():
        runs = sum(entry["runs"] for entry in entries)
        if runs >= REPEATED:
            latest = max(entries, key=lambda entry: entry["last"])
            found.append({"client": client, "name": {"grok": "Grok", **CLIENTS}.get(client, ""), "step": step, "workspace": workspace,
                          "conversations": len(entries), "runs": runs, "since": min(entry["since"] for entry in entries), "last": latest["last"],
                          "error": latest["error"]})
    return sorted(found, key=lambda group: group["since"])
