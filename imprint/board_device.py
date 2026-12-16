"""Whether this installation participates in Board work, across its workspaces."""
import json
import logging
import sqlite3

from . import config_schema

TOOLS = frozenset({'tasks', 'task_edit'})
SKILLS = frozenset({'imprint-tasks', 'imprint-dispatch'})
OFF = 'Board work is off on this device. Turn it on in Settings under Forge.'
log = logging.getLogger(__name__)


def enabled() -> bool:
    # Windows serves its WSL clients from this same installation.
    return config_schema.resolve('tasks.enabled')[0]


def _withdraw() -> None:
    """Shell hooks print prepared files without asking the server. Recompose
    mixed notices without marking any withdrawn sections as delivered."""
    from . import notices, tasks_tool
    for path in notices.folder().glob('*.notice'):
        session = f'conversation:{path.stem}'
        found = notices.files(session)
        if not found:
            continue
        with notices.deciding(found):
            try:
                keys = json.loads(found.keys.read_text(encoding='utf-8'))
                if not any(isinstance(k, str) and k.partition(':')[0] in tasks_tool.BOARD_KEYS for k in keys):
                    continue
                found.notice.unlink()
                found.keys.unlink(missing_ok=True)
                notices.poke([session])
            except FileNotFoundError:
                continue  # A hook took it. Only its server may settle the keys.
            except (OSError, ValueError, TypeError) as error:
                log.warning('Could not withdraw a prepared Board notice: %s', error)


def _stop_runs() -> None:
    """Record Stop even if a watcher misses a quick off/on transition."""
    from .dispatch import dispatched, store
    if not store._db_path().exists():
        return
    try:
        for run in store.unfinished():
            if run['role'] in store._SESSION_ROLES and not run.get('stop_reason'):
                try:
                    dispatched.request_stop(run['id'], reason=OFF)
                except (LookupError, ValueError):
                    continue  # Finished between the snapshot and Stop.
    except (OSError, sqlite3.Error) as error:
        log.warning('The Dispatcher will retry Stop on its next pass: %s', error)


def changed() -> None:
    """Apply a local change even when the dashboard is stopped."""
    from . import registry_files, tasks
    if not enabled():
        _stop_runs()
        _withdraw()
    tasks.announce_platform_everywhere()
    registry_files.apply_quietly()
