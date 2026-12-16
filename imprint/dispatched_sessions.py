"""The conversation of a Dispatched Grok or OpenCode run, kept when the run
ends (ADR 0467).

Such a run's client keeps its database in the run's own temp folder, which
goes with the run (ADRs 0324, 0455, 0463). :func:`keep` exports the
conversation first, records where, so that History finds it, and starts the
learner on it. A run of the other clients writes its transcript where the
person's own sessions do, and its Stop hook has it learned.
"""
from __future__ import annotations

from pathlib import Path

from . import agent_activity, grok_sessions, opencode_sessions
from .wsl_paths import linux_to_windows

CLIENTS = ('grok', 'opencode')


def _export(client: str, conversation: str, temp: Path) -> Path | None:
    if client == 'grok':
        folder = grok_sessions.folder_of(temp / '.grok', conversation)
        return grok_sessions.export_session(folder) if folder else None
    store = temp / '.opencode' / 'data' / 'opencode'
    return opencode_sessions.export_session(opencode_sessions.dispatched_id(conversation), store) if store.is_dir() else None


def keep(run: dict) -> Path | None:
    """Keep the conversation of a run that ended, before its temp folder goes;
    its transcript, or None when the run had none, as when its client could
    not start."""
    from . import hook_entry
    from .dispatch import run_temp
    client, conversation, distro = run.get('client'), run.get('conversation'), run.get('distro')
    if client not in CLIENTS or not conversation:
        return None
    seen = run_temp.path(run['id'], distro)
    path = _export(client, conversation, Path(linux_to_windows(seen, distro) if distro else seen))
    if path is None:
        return None
    agent_activity.record_transcript(conversation, client, run.get('worktree'), str(path))
    # What the run's own hooks would have had: its workspace, and in a distribution how its paths are read.
    hook_entry.learn_later(str(path), IMPRINT_WORKSPACE=run['workspace'], **({'IMPRINT_WSL_DISTRO': distro} if distro else {}))
    return path
