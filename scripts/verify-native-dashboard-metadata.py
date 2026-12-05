"""One-off native process-metadata check using disposable test processes."""

import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.error
import urllib.request

import psutil

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == 'win32'
ENTRY = Path(sysconfig.get_path('purelib')) / 'sitecustomize.py'
EARLY_CHECK = '''
import os
from pathlib import Path
import sys

file = os.environ.get('IMPRINT_DASHBOARD_SECRET_FILE')
if file and any('imprint.desktop_server' in arg or arg == 'imprint.api' for arg in sys.orig_argv):
    secret = Path(file).read_text(encoding='utf-8').strip()
    metadata = [*sys.orig_argv, *os.environ.values()]
    status = 'leaked' if any(secret in value for value in metadata) else 'clean'
    Path(os.environ['IMPRINT_DATA_DIR'], 'initial-' + str(os.getpid())).write_text(status)
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def status(url, headers=None, method='GET'):
    request = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def wait_ready(url, process):
    for _ in range(120):
        if process.poll() is not None:
            raise RuntimeError(f'launcher exited with status {process.returncode}')
        try:
            if status(url + '/api/ping') == 200:
                return
        except (OSError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError('API did not start')


def inspect(pid, secret, label, expected):
    process = psutil.Process(pid)
    argv = process.cmdline()
    env = process.environ()
    assert any(expected in value for value in argv), f'{label}: unexpected command line'
    assert env.get('IMPRINT_DATA_DIR'), f'{label}: expected environment marker missing'
    assert all(secret not in value for value in argv), f'{label}: command line leaked'
    assert all(secret not in value for value in env.values()), f'{label}: environment leaked'
    print(f'{label}: native argv and environment clean', flush=True)


def check(directory, desktop):
    directory.mkdir()
    port = free_port()
    url = f'http://127.0.0.1:{port}'
    secret = secrets.token_urlsafe(32)
    handoff = directory / 'incoming'
    with os.fdopen(os.open(handoff, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
        stream.write(secret)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('IMPRINT_')}
    env.update(IMPRINT_DATA_DIR=str(directory), IMPRINT_QDRANT_PORT=str(free_port()),
               IMPRINT_QDRANT_GRPC_PORT=str(free_port()))
    if desktop:
        binary = ROOT / 'ui-electron/node_modules/electron/dist'
        binary /= 'electron.exe' if WINDOWS else 'Electron.app/Contents/MacOS/Electron'
        expected = '--imprint-dashboard-secret-file='
        argv = [str(binary), str(ROOT / 'ui-electron'),
                f'--imprint-url={url}', f'--project-dir={ROOT}', f'--data-dir={directory}',
                f'--python={sys.executable}', f'--user-data-dir={directory / "profile"}',
                expected + str(handoff)]
    else:
        binary = ROOT / ('imprint-audit.exe' if WINDOWS else 'imprint-audit')
        env['IMPRINT_DASHBOARD_SECRET_FILE'] = str(handoff)
        argv = [str(binary), 'ui', 'serve', '--port', str(port)]
    with (directory / 'launcher.log').open('wb') as log:
        process = subprocess.Popen(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_ready(url, process)
            # A deliberately invalid Board request exercises the gate without a mutation.
            route = url + '/api/tasks/__metadata_check__'
            assert status(route, method='POST') == 403
            assert status(route, {'X-Imprint-Dashboard': secret}, method='POST') in (404, 405)
            assert not handoff.exists()
            assert not list(directory.glob('dashboard-secret.*'))
            pid = json.loads((directory / 'imprint_ui.json').read_text())['pid']
            label = 'Electron-owned API' if desktop else 'Go-supervised API'
            assert (directory / f'initial-{pid}').read_text() == 'clean', f'{label}: startup metadata'
            inspect(pid, secret, label, 'imprint.desktop_server' if desktop else 'imprint.api')
            if desktop:
                inspect(process.pid, secret, 'Electron main', expected)
            print(f'{label}: startup metadata clean, secret accepted, handoff files removed', flush=True)
        except Exception:
            for log_name in ('launcher.log', 'imprint_ui.log'):
                path = directory / log_name
                if path.exists():
                    tail = path.read_text(encoding='utf-8', errors='replace')[-4000:]
                    print(tail.replace(secret, '[redacted]'), flush=True)
            raise
        finally:
            parent = psutil.Process(process.pid) if process.poll() is None else None
            if parent:
                children = parent.children(recursive=True)
                parent.terminate()
                for child in children:
                    if child.is_running():
                        try:
                            child.terminate()
                        except psutil.NoSuchProcess:
                            pass
                for remaining in psutil.wait_procs([parent, *children], timeout=5)[1]:
                    remaining.kill()
            process.wait(timeout=10)


if __name__ == '__main__':
    print(f'{platform.system()} {platform.machine()} {platform.release()}', flush=True)
    with ENTRY.open('x') as stream:
        stream.write(EARLY_CHECK)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
            check(Path(scratch) / 'dashboard', desktop=False)
            check(Path(scratch) / 'desktop', desktop=True)
    finally:
        ENTRY.unlink()
