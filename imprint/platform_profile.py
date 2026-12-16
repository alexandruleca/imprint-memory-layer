"""The platform this device and this session run on, as agents and the Board
name it (ADR 0436).

An agent learns it from one line of the MCP handshake (:func:`note`), from
``device_context`` (:func:`current`) and from a Dispatched session's prompt.
Part 2 of the Feature matches a Task's platform against
:func:`task_platform`.

The facts are the operating system and its version, the architecture,
whether it is Apple Silicon, the WSL distribution a session runs in, the
device name and where embeddings run. Nothing here reaches the network or
probes a GPU: the accelerator is the label the embedding runtime recorded
when it last loaded (:func:`record_accelerator`), read from
``data/platform.json``.

A session inside WSL counts as ``linux``, whether its server runs in the
same distribution or on the Windows host for a WSL client
(``IMPRINT_WSL_DISTRO``); only a native Windows session counts as
``windows``.
"""
from __future__ import annotations

import functools
import json
import os
import platform
import socket
import subprocess

from . import config

FILE = 'platform.json'
PROC_VERSION = '/proc/version'  # names Microsoft's kernel inside WSL
OS_NAMES = {'windows': 'Windows', 'linux': 'Linux', 'macos': 'macOS'}
_ARCHES = {'amd64': 'x64', 'x86_64': 'x64', 'x64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64',
           'armv8': 'arm64', 'armv8l': 'arm64'}


def _os() -> str:
    """``windows``, ``linux``, ``macos``, or the lower-cased system name."""
    system = platform.system().lower()
    return {'darwin': 'macos'}.get(system, system)


def _version(os_name: str) -> str:
    """The OS version people say: ``11 (10.0.26100)``, ``15.2``, ``Ubuntu 24.04.1 LTS``."""
    if os_name == 'windows':
        build = platform.version()
        parts = build.split('.')
        release = platform.release()
        # Python before 3.12 calls Windows 11 release 10; its builds start at
        # 22000. A server names its own release (2025Server) and keeps it.
        if release == '10' and len(parts) >= 3 and parts[2].isdigit() and int(parts[2]) >= 22000:
            release = '11'
        return f'{release} ({build})' if build else release
    if os_name == 'macos':
        return platform.mac_ver()[0]
    if os_name == 'linux':
        try:
            release = platform.freedesktop_os_release()
        except OSError:
            return platform.release()
        return release.get('PRETTY_NAME') or release.get('NAME') or platform.release()
    return platform.release()


@functools.lru_cache(maxsize=1)
def _translated_on_arm() -> bool:
    """Whether this x64 process runs on an Apple Silicon Mac through Rosetta."""
    try:
        found = subprocess.run(['sysctl', '-n', 'hw.optional.arm64'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    return found.stdout.strip() == '1'


def _arch(os_name: str) -> str:
    """``x64``, ``arm64``, or the lower-cased machine name of another CPU.
    The machine's own architecture, not the emulated one of an x64 build
    under Rosetta."""
    machine = platform.machine().lower()
    arch = _ARCHES.get(machine, machine)
    if os_name == 'macos' and arch == 'x64' and _translated_on_arm():
        return 'arm64'
    return arch


def _wsl_distribution(os_name: str) -> str:
    """The WSL distribution this session runs in, or ''. A server on the
    Windows host serving a WSL client knows it from ``IMPRINT_WSL_DISTRO``;
    one inside the distribution from ``WSL_DISTRO_NAME``, or only that it is
    WSL from the kernel's version."""
    if os_name == 'windows':
        return os.environ.get('IMPRINT_WSL_DISTRO', '').strip()
    if os_name != 'linux':
        return ''
    for key in ('IMPRINT_WSL_DISTRO', 'WSL_DISTRO_NAME'):
        if value := os.environ.get(key, '').strip():
            return value
    try:
        with open(PROC_VERSION, encoding='utf-8', errors='replace') as stream:
            return 'WSL' if 'microsoft' in stream.read().lower() else ''
    except OSError:
        return ''


def _name() -> str:
    try:
        from .device import current
        return current()['name']
    except (OSError, ValueError, KeyError):
        return socket.gethostname()


def _path():
    return config.get_data_dir() / FILE


def accelerator() -> str:
    """Where embeddings ran when the runtime last loaded on this device, in
    the doctor's words (``GPU: NVIDIA GeForce RTX 4080``, ``MLX GPU (Apple
    Silicon)``, ``CPU``), or '' before it ever loaded."""
    try:
        value = json.loads(_path().read_text(encoding='utf-8')).get('accelerator')
    except (OSError, ValueError, AttributeError):
        return ''
    return value.strip()[:80] if isinstance(value, str) else ''


def record_accelerator(label: str) -> None:
    """Save where embeddings run, when it changed. Called once per process
    as the embedding model loads; a failure to save is not the model's."""
    label = (label or '').strip()[:80]
    if not label or label == accelerator():
        return
    try:
        directory = config.get_data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / f'{FILE}.{os.getpid()}.tmp'
        temporary.write_text(json.dumps({'accelerator': label}), encoding='utf-8')
        os.replace(temporary, _path())
    except OSError:
        pass


def current() -> dict:
    """This device's platform and this session's place on it.

    ``os``/``arch`` are the device's own; ``session_os`` is where the
    session's tools run (``linux`` inside WSL, P6)."""
    os_name = _os()
    arch = _arch(os_name)
    distribution = _wsl_distribution(os_name)
    return {
        'device': _name(),
        'os': os_name,
        'os_version': _version(os_name),
        'arch': arch,
        'apple_silicon': os_name == 'macos' and arch == 'arm64',
        'wsl_distribution': distribution,
        'session_os': 'linux' if distribution else os_name,
        'accelerator': accelerator(),
    }


def task_platform() -> tuple[str, str]:
    """(os, arch) a Task's platform is matched against for this session:
    a WSL session is ``linux`` on the device's architecture."""
    facts = current()
    return facts['session_os'], facts['arch']


def describe(facts: dict | None = None) -> str:
    """The platform in a few words: ``macOS 15.2, arm64 (Apple Silicon)``,
    ``Windows 11 (10.0.26100), x64; this session runs in WSL (Ubuntu), Linux``."""
    facts = facts or current()
    os_name = facts['os']
    words = ' '.join(part for part in (OS_NAMES.get(os_name, os_name or 'unknown OS'), facts['os_version']) if part)
    text = f"{words}, {facts['arch'] or 'unknown architecture'}"
    if facts['apple_silicon']:
        text += ' (Apple Silicon)'
    if facts['wsl_distribution']:
        if os_name == 'linux':
            text += f" in WSL ({facts['wsl_distribution']})"
        else:
            text += f"; this session runs in WSL ({facts['wsl_distribution']}), Linux"
    return text


def note(facts: dict | None = None) -> str:
    """The handshake's one line about this device, at most 200 characters."""
    facts = facts or current()
    line = f"This device: {facts['device']}, {describe(facts)}"
    if facts['accelerator']:
        line += f"; embeddings on {facts['accelerator']}"
    line += '.'
    return line if len(line) <= 200 else line[:199] + '…'
