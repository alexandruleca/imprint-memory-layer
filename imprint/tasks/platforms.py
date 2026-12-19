"""Where a Task's work can be done (ADR 0438): its platform matched against
where an agent's session runs, and the platform each device publishes on
the Board.

A Task's platform is an OS (``windows``, ``linux``, ``macos``), optionally
with an architecture (``macos-arm64``); none means any platform. A session
is matched as ``platform_profile.task_platform()`` names it: one inside WSL
is ``linux`` on the device's architecture, only a native Windows session is
``windows`` (ADR 0436).

Each device publishes its own platform as the synced Board setting
``platform:<device id>``, a JSON object ``{"os", "arch", "name"}`` with
``"wsl": true`` on a Windows device with a WSL distribution, which counts
as Linux too. A Task whose platform no known device matches says so when
it is read.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time

from . import actors
from .store import _reading, _writing
from .text import BREAKS, one_line
from .validation import PLATFORM_ARCHES, PLATFORM_OSES

SETTING = 'platform:'
_KEY = re.compile(r'platform:[A-Za-z0-9_-]{8,128}')
VALUE_CHARS = 512
NAME_CHARS = 64


def parts(platform) -> tuple[str, str] | None:
    """(os, architecture or '') of a stored platform; None for a value this
    release cannot read, such as one a newer release wrote."""
    if not isinstance(platform, str):
        return None
    os_name, dash, arch = platform.partition('-')
    if os_name not in PLATFORM_OSES or (dash and arch not in PLATFORM_ARCHES):
        return None
    return os_name, arch


def matches(platform, where: tuple[str, str] | None) -> bool:
    """Whether a session on ``where`` (os, architecture) can do a Task that
    needs ``platform``: any session when it needs none; one of the OS for an
    OS alone; that OS on that architecture otherwise. A platform this release
    cannot read matches no session."""
    if not platform:
        return True
    need = parts(platform)
    if need is None or not where:
        return False
    return need[0] == where[0] and (not need[1] or need[1] == where[1])


def label(platform) -> str:
    """A Task's platform as the Board shows it: ``macos-arm64 (Apple Silicon)``."""
    text = one_line(platform or '')
    return f'{text} (Apple Silicon)' if text == 'macos-arm64' else text


# ── The platform each device publishes ─────────────────────────────

def device_record(value) -> dict | None:
    """A ``platform:<device>`` setting's value, checked:
    ``{'os', 'arch', 'name', 'wsl'}``, or None when it is malformed. Keys
    this release does not read are let through, for a newer release's."""
    if not isinstance(value, str) or len(value) > VALUE_CHARS:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    os_name, arch, name, wsl = parsed.get('os'), parsed.get('arch'), parsed.get('name'), parsed.get('wsl', False)
    if not isinstance(os_name, str) or os_name not in PLATFORM_OSES:
        return None
    if not isinstance(arch, str) or arch not in PLATFORM_ARCHES:
        return None
    if not isinstance(name, str) or not 0 < len(name) <= NAME_CHARS or BREAKS.search(name):
        return None
    if not isinstance(wsl, bool) or (wsl and os_name != 'windows'):
        return None
    if not isinstance(parsed.get('board', True), bool):
        return None
    record = {'os': os_name, 'arch': arch, 'name': name, 'wsl': wsl}
    if parsed.get('board') is False:
        record['board'] = False
    return record


def setting_ok(key: str, value) -> bool:
    """Whether a paired device's ``platform:<device>`` setting may be kept."""
    return bool(_KEY.fullmatch(key)) and device_record(value) is not None


def this_device() -> dict | None:
    """This device's platform as it publishes it, or None when its OS or
    architecture is one a Task cannot name. A Windows device asks WSL for
    its distributions, which starts none."""
    from .. import platform_profile
    facts = platform_profile.current()
    if facts['os'] not in PLATFORM_OSES or facts['arch'] not in PLATFORM_ARCHES:
        return None
    record = {'os': facts['os'], 'arch': facts['arch'], 'name': one_line(facts['device'])[:NAME_CHARS] or 'device'}
    from .. import board_device, satellite
    # A satellite shows the Board but runs no agents (ADR 0509).
    if not board_device.enabled() or satellite.enabled():
        record['board'] = False
    if facts['os'] == 'windows':
        from ..wsl_paths import distributions
        if distributions():
            record['wsl'] = True
    return record


def announce(workspace: str | None = None, record: dict | None = None) -> bool:
    """Publish this device's platform on the workspace's Board when it
    changed, as ``dispatching:<device>`` is written (ADR 0220). False when
    nothing changed or there is nothing to publish."""
    device = actors._device()
    record = this_device() if record is None else record
    if not device or record is None:
        return False
    key, value = f'{SETTING}{device}', json.dumps(record, sort_keys=True)
    if not setting_ok(key, value):
        return False
    with _writing(workspace) as conn:
        held = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
        if held and held['value'] == value:
            return False
        conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)', (key, value, time.time()))
    return True


def announce_everywhere() -> int:
    """Publish this device's platform on every Board it holds where it
    changed: the dashboard server does it as it starts. Returns on how many
    Boards it changed; never raises."""
    from .. import config
    try:
        boards = [ws for ws in config.get_known_workspaces() if config.tasks_db_path(ws).exists()]
        record = this_device() if boards else None
    except Exception as error:  # the dashboard starts without it
        print(f'[imprint] could not read this device\'s platform for the Board: {error}', file=sys.stderr, flush=True)
        return 0
    if record is None:
        return 0
    published = 0
    for workspace in boards:
        try:
            if announce(workspace, record):
                published += 1
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f'[imprint] could not publish this device\'s platform on the Board of {workspace}: {error}',
                  file=sys.stderr, flush=True)
    return published


def devices(workspace: str | None = None) -> list[dict]:
    """Every device that published its platform on the workspace's Board:
    ``{'device', 'name', 'os', 'arch', 'wsl', 'at'}``, by name."""
    with _reading(workspace) as conn:
        rows = conn.execute('SELECT key, value, updated_at FROM settings WHERE key LIKE ?',
                            (f'{SETTING}%',)).fetchall() if conn else []
    found = []
    for row in rows:
        record = device_record(row['value']) if _KEY.fullmatch(row['key']) else None
        if record:
            found.append({'device': row['key'][len(SETTING):], **record, 'at': float(row['updated_at'])})
    return sorted(found, key=lambda d: d['name'].lower())


def availability(platform, workspace: str | None = None) -> str:
    """Whether a known device runs ``platform``: one that published its
    platform on the Board, a Windows device with WSL counting as Linux too,
    or this device and this session as they run now."""
    from .. import board_device, satellite
    here = actors._device()
    local = board_device.enabled() and not satellite.enabled()
    active, paused = set(), set()
    for device in devices(workspace):
        enabled = local if device['device'] == here else device.get('board', True)
        places = active if enabled else paused
        places.add((device['os'], device['arch']))
        if device['wsl']:
            places.add(('linux', device['arch']))
    try:
        from .. import platform_profile
        facts = platform_profile.current()
        places = active if local else paused
        places |= {(facts['os'], facts['arch']), (facts['session_os'], facts['arch'])}
    except Exception:  # what the Board's devices published still answers
        pass
    if any(matches(platform, place) for place in active):
        return 'available'
    if any(matches(platform, place) for place in paused):
        return 'off'
    return 'unknown'


def served(platform, workspace: str | None = None) -> bool:
    return availability(platform, workspace) == 'available'
