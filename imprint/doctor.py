"""Read-only installation diagnostics. Never provisions models or edits client profiles."""
from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Below this, Qdrant soon refuses writes: in the reliability runs it did so
# with 2 MiB left (docs/evaluation/reliability.md).
LOW_FREE_BYTES = 1 << 30


def _onnx_runtime_check() -> tuple[str, bool, str, str]:
    """ONNX Runtime, which OCR and the privacy filter use, is sound when one
    intact distribution provides ``onnxruntime`` and its bindings load."""
    from . import onnx_runtime
    providers = onnx_runtime.providers()
    action = 'Run istaryo bootstrap --non-interactive; it reinstalls ONNX Runtime.'
    if not providers:
        return 'runtime:onnxruntime', False, 'Missing', action
    detail = ', '.join(f"{name} {importlib.metadata.version(name)}{'' if intact else ' (files missing)'}"
                       for name, intact in providers.items())
    if len(providers) > 1:
        return 'runtime:onnxruntime', False, detail + ' share one package directory', action
    if not all(providers.values()):
        return 'runtime:onnxruntime', False, detail, action
    try:
        import onnxruntime
        onnxruntime.InferenceSession
    except Exception as error:
        return 'runtime:onnxruntime', False, f'{detail}: {type(error).__name__}: {error}', action
    return 'runtime:onnxruntime', True, detail, action


def _embedding_device_check() -> tuple[str, bool, str, str]:
    """Where llama.cpp runs embeddings here (ADR 0086)."""
    from . import config, llama_runtime, mlx_runtime
    if mlx_runtime.enabled():
        key = 'runtime:embedding-device'
        try:
            metal = mlx_runtime.check()
        except (ImportError, OSError, RuntimeError) as error:
            return key, False, f'MLX does not load: {error}', 'Run istaryo bootstrap --non-interactive.'
        if config.DEVICE == 'cpu':
            return key, True, 'MLX CPU (model.device cpu)', ''
        if metal:
            return key, True, 'MLX GPU (Apple Silicon)', ''
        return key, config.DEVICE != 'gpu', 'MLX CPU (Metal unavailable)', ''
    try:
        available = llama_runtime.gpus()
        gpu = llama_runtime.choose(str(config.GPU_DEVICE), available)
    except Exception as error:
        return ('runtime:embedding-device', False, f'llama.cpp does not load: {type(error).__name__}: {error}',
                'Run istaryo bootstrap --non-interactive; it reinstalls llama.cpp.')
    if config.DEVICE == 'cpu':
        return 'runtime:embedding-device', True, 'CPU (model.device cpu)', ''
    if gpu:
        return 'runtime:embedding-device', True, f'GPU: {gpu.name}', ''
    detail = 'CPU: ' + llama_runtime.why_cpu(str(config.GPU_DEVICE), available,
                                             "the cpu install profile installed llama.cpp's CPU build")
    if llama_runtime.cpu_profile():
        action = 'Run istaryo profile set auto to use a GPU when llama.cpp finds one.'
    elif available:
        action = 'Pick a GPU in Settings → GPU, or run istaryo config set model.gpu_device auto.'
    elif not llama_runtime.gpu_build():
        action = 'Update the GPU driver and run istaryo setup, which tries the GPU build again, or set model.device to auto.'
    else:
        action = 'Update the GPU driver (Vulkan on Windows and Linux) and run istaryo setup, or set model.device to auto.'
    if config.DEVICE == 'gpu':
        return 'runtime:embedding-device', False, detail, action
    return 'runtime:embedding-device', True, detail, ''


def _config_check() -> tuple[str, bool, str, str]:
    """Whether every setting Imprint looks up is readable (config_schema.problems)."""
    from . import config_schema
    found = config_schema.problems()
    action = ('Fix the values named, or run istaryo config reset <key>; '
              'istaryo config reset --all starts over and clears every setting.')
    return 'config', not found, '; '.join(found) or 'Every setting reads', action


def _free_space_check() -> tuple[str, bool, str, str]:
    """Free space on the disk that holds the data folder."""
    from . import config
    folder = config.get_data_dir()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free
    except OSError as error:
        return 'disk', False, f'{folder}: {error}', 'Check that the data folder is readable.'
    detail = f'{free / (1 << 30):.1f} GiB free on the disk holding {config.get_data_dir()}'
    return ('disk', free >= LOW_FREE_BYTES, detail,
            'Free space on that disk: Qdrant refuses writes when it runs out, and nothing more is stored.')


# How long doctor reads points before it reports what it read.
READ_BUDGET_S = 30.0


def _collections_check(client) -> tuple[str, bool, str, str]:
    """Whether Qdrant loaded every collection in the storage Imprint runs it
    on, and every point's payload reads. Qdrant skips a collection it cannot
    load, and lists one with a damaged payload file while each read that
    reaches the damaged segment fails; one point can read while ten others
    do not (docs/evaluation/reliability.md#corrupted-index)."""
    from . import qdrant_runner
    listed = sorted(collection.name for collection in client.get_collections().collections)
    problems = []
    folder = qdrant_runner._storage_dir() / 'collections'
    if not qdrant_runner.DISABLE_SPAWN and folder.is_dir():  # a remote server's storage is elsewhere
        problems += [f'Qdrant did not load {path.name} (its files are at {path})'
                     for path in sorted(folder.iterdir()) if path.is_dir() and path.name not in listed]
    deadline, read, finished = time.monotonic() + READ_BUDGET_S, 0, True
    for name in listed:
        offset = None
        try:
            while True:
                points, offset = client.scroll(collection_name=name, limit=1000, offset=offset,
                                               with_payload=['_mid'], with_vectors=False)
                read += len(points)
                if offset is None:
                    break
                if time.monotonic() > deadline:
                    finished = False
                    break
        except Exception as error:  # noqa: BLE001 - diagnostics report, never stop
            line = (str(error).strip().splitlines() or [type(error).__name__])[0][:200]
            problems.append(f'{name} cannot be read: {line}')
        if not finished:
            break
    action = (f'Check {qdrant_runner._log_file()} for why, and back up {folder} before repairing it. '
              'Ingested files come back with istaryo restore; stored notes have no other copy on this device.')
    loaded = f'{len(listed)} collection loads' if len(listed) == 1 else f'{len(listed)} collections load'
    reads = (f'all {read:,} points read' if finished
             else f'the first {read:,} points read in {READ_BUDGET_S:.0f} s; the rest were not checked')
    return 'qdrant:collections', not problems, '; '.join(problems) or f'{loaded}, and {reads}', action


def _artifact_origin_check() -> tuple[str, bool, str, str]:
    """Whether the running dashboard serves the Artifact origin (ADR 0407):
    a port another program holds leaves Artifacts without their views."""
    from . import config
    try:
        registered = json.loads((config.get_data_dir() / 'imprint_ui.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 'artifacts:origin', True, 'The dashboard is not running', ''
    served = registered.get('artifacts') or {}
    if served.get('error'):
        return ('artifacts:origin', False, served['error'],
                'Free the port, or set another with istaryo config set artifacts.port <port>, then istaryo ui restart.')
    port = served.get('port')
    return 'artifacts:origin', True, f'Serving on 127.0.0.1:{port}' if port else 'Not reported by this dashboard', ''


def _artifact_thumbnails_check() -> tuple[str, bool, str, str]:
    """What draws Artifact thumbnails on this device (ADR 0409): a headless
    Chrome or Edge, else the desktop app while it runs."""
    from .artifacts.thumbnails import browser_setting
    from .config_schema import resolve
    found, detail = browser_setting()
    named = resolve('artifacts.thumbnail_browser')[0] not in ('auto', 'off')
    return ('artifacts:thumbnails', found is not None or not named, detail,
            'Name a Chromium browser that exists, or istaryo config reset artifacts.thumbnail_browser.')


def report(project_dir: Path, probe_mcp: bool = False) -> dict:
    checks = []
    def check(name, ok, detail, action=''):
        checks.append({'name': name, 'status': 'ok' if ok else 'attention', 'detail': detail, 'action': action if not ok else ''})
    check('python', sys.version_info >= (3, 12), '.'.join(map(str, sys.version_info[:3])), 'Run istaryo bootstrap to provision managed Python 3.12.')
    for package in ('fastmcp', 'qdrant-client', 'fastapi', 'python-multipart'):
        try:
            check('dependency:' + package, True, importlib.metadata.version(package))
        except importlib.metadata.PackageNotFoundError:
            check('dependency:' + package, False, 'Missing', 'Run istaryo bootstrap --profile cpu --non-interactive.')
    check(*_onnx_runtime_check())
    check(*_embedding_device_check())
    check(*_config_check())
    check(*_free_space_check())
    from . import optional_tools
    for tool in optional_tools.SETTINGS:
        if optional_tools.enabled(tool):  # Turned on, so Imprint installs it (ADR 0121).
            reason = optional_tools.status(tool)
            check('tool:' + tool, not reason, reason or 'Installed',
                  'Run istaryo bootstrap --non-interactive; it installs the optional tools that are turned on.')
    check('dashboard', (project_dir / 'imprint/ui/out/index.html').is_file(), str(project_dir / 'imprint/ui/out'), 'Reinstall a complete release or run make dashboard-build in a checkout.')
    codex = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'config.toml'
    if codex.exists():
        try:
            import tomllib
            entry = tomllib.loads(codex.read_text(encoding='utf-8')).get('mcp_servers', {}).get('imprint')
            check('integration:codex', bool(entry and entry.get('enabled', True)), 'Registered' if entry else 'Not registered', 'Run istaryo setup codex, then reload the client and trust its hooks.')
        except (ValueError, OSError) as error:
            check('integration:codex', False, f'Invalid config: {type(error).__name__}', 'Repair the config syntax before running setup. Existing content was not changed.')
    else:
        checks.append({'name': 'integration:codex', 'status': 'not-detected', 'detail': str(codex), 'action': ''})
    from . import qdrant_runner
    running = qdrant_runner.is_running()
    checks.append({'name': 'qdrant', 'status': 'ok' if running else 'not-running',
                   'detail': 'Ready' if running else 'Not started; search can start the local daemon.', 'action': ''})
    if running and not qdrant_runner.DISABLE_SPAWN:
        # A daemon an earlier release started requires no key until it restarts (ADR 0345).
        access = qdrant_runner.access()
        check('qdrant:key', access == 'key', {'key': 'Requires Istaryo\'s key', 'open': 'Requires no key',
                                               'refused': 'Refuses Istaryo\'s key'}.get(access, 'Did not answer'),
              'Run istaryo server stop; the next Istaryo command starts Qdrant with its key.')
    if running:
        try:
            check(*_collections_check(qdrant_runner.client(timeout=10)))
        except Exception as error:  # noqa: BLE001 - diagnostics report, never stop
            check('qdrant:collections', False, f'Could not list collections: {type(error).__name__}: {error}',
                  f'Check {qdrant_runner._log_file()}.')
    check(*_artifact_origin_check())
    check(*_artifact_thumbnails_check())
    try:  # Whether agents still search first with the short rules block (ADR 0214).
        from . import search_first
        for row in search_first.comparison():
            checks.append({'name': 'search-first:' + row['client'], 'status': 'ok',
                           'detail': search_first.describe(row), 'action': ''})
    except Exception as error:  # noqa: BLE001 - diagnostics report, never stop
        check('search-first', False, f'Unreadable: {type(error).__name__}: {error}',
              'Check data/instructions.json and data/agent_activity.sqlite3.')
    if probe_mcp:
        async def probe():
            from fastmcp import Client
            from fastmcp.client.transports import StdioTransport
            with tempfile.TemporaryDirectory(prefix='imprint-doctor-') as directory:
                transport = StdioTransport(command=sys.executable, args=['-P', '-m', 'imprint'], cwd=str(project_dir),
                                           env={**os.environ, 'PYTHONPATH': str(project_dir)}, log_file=Path(directory) / 'mcp.log')
                async with Client(transport) as client:
                    return len(await client.list_tools())
        try:
            count = asyncio.run(asyncio.wait_for(probe(), timeout=15))
            check('mcp', True, f'Initialized stdio and discovered {count} tools')
        except Exception as error:
            check('mcp', False, f'Initialization failed: {type(error).__name__}', 'Run istaryo bootstrap and inspect the backend dependencies and paths.')
    return {'ok': all(item['status'] != 'attention' for item in checks), 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--probe-mcp', action='store_true')
    args = parser.parse_args()
    result = report(Path(__file__).resolve().parents[1], args.probe_mcp)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for item in result['checks']:
            print(f"[{item['status']}] {item['name']}: {item['detail']}")
            if item['action']:
                print('  ' + item['action'])
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
