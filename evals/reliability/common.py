"""Isolation and process helpers for the reliability experiments (run.py runs them).

The harness process never imports ``imprint``. Every Imprint process runs as a
child with its own data dir under ``ROOT/<experiment>/`` and its own Qdrant
port pair in 17700-17799, so the user's install and data are never touched.
Children are tracked by PID; only those, and Qdrant daemons whose environment
names a storage path under ``ROOT``, are ever signalled.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.request
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
PYTHON = os.environ.get('REL_PYTHON', sys.executable)
# Real disk, not /tmp: Qdrant preallocates hundreds of MB per collection, and /tmp is often a shared
# RAM-backed tmpfs. Disk-exhaustion experiments mount their own size-limited tmpfs (exp6).
ROOT = Path(os.environ.get('REL_ROOT', str(Path.home() / '.cache' / 'imprint-eval' / 'rel')))


def _main_checkout() -> Path:
    """The repository's main working tree, which holds the downloaded models
    when this runs from a linked worktree."""
    common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=WORKTREE,
                            capture_output=True, text=True).stdout.strip()
    return Path(common).parent if common else WORKTREE


# The embedding model and Qdrant binary the LongMemEval harness downloaded; sandboxes link them.
SHARED = Path(os.environ.get('REL_SHARED', str(_main_checkout() / 'evals' / 'longmemeval' / '.data')))
PORT_RANGE = range(17700, 17800)

# Code every child runs first. REL_FAKE_EMBED=1 swaps the embedding model for
# deterministic unit vectors (seeded by the text's sha256), the pattern of
# evals/memory/vectors.py; every store/search path above _embed_raw is unchanged.
PRELUDE = textwrap.dedent('''
    import os, sys, json, time, hashlib
    sys.path.insert(0, os.environ['REL_WORKTREE'])
    if os.environ.get('REL_FAKE_EMBED') == '1':
        import numpy as _np
        from imprint import config as _cfg, embeddings as _emb
        def _fake(texts, download=True):
            rows = []
            for t in texts:
                seed = int(hashlib.sha256(t.encode('utf-8')).hexdigest()[:8], 16)
                v = _np.random.default_rng(seed).standard_normal(_cfg.EMBEDDING_DIM).astype(_np.float32)
                rows.append(v / _np.linalg.norm(v))
            return _np.stack(rows)
        _emb._embed_raw = _fake
    def emit(**kw):
        print('REL-RESULT ' + json.dumps(kw, default=str), flush=True)
    def tool(name):
        from imprint import server
        f = getattr(server, name)
        return getattr(f, 'fn', f)
''')


def now() -> float:
    return time.perf_counter()


def trim(text: str | bytes | None, limit: int = 1500) -> str:
    if text is None:
        return ''
    if isinstance(text, bytes):
        text = text.decode('utf-8', 'replace')
    text = text.strip()
    if len(text) <= limit:
        return text
    head = limit // 3
    return f'{text[:head]}\n...[{len(text) - limit} chars trimmed]...\n{text[-(limit - head):]}'


def port_free(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


class Sandbox:
    """One experiment's data dir, Qdrant port pair and child processes."""

    def __init__(self, name: str, port: int, *, fresh: bool = True):
        if port not in PORT_RANGE or port + 1 not in PORT_RANGE:
            raise ValueError(f'port {port} outside {PORT_RANGE}')
        self.name, self.port = name, port
        self.dir = ROOT / name
        if fresh and self.dir.exists():
            self._kill_own_qdrants()
            shutil.rmtree(self.dir)
        self.data = self.dir / 'data'
        self.cwd = self.dir / 'cwd'
        self.data.mkdir(parents=True, exist_ok=True)
        self.cwd.mkdir(parents=True, exist_ok=True)
        for link in ('models', 'qdrant-bin'):
            target = self.data / link
            if not target.exists() and not target.is_symlink():
                target.symlink_to(SHARED / link)
        self.children: list[subprocess.Popen] = []

    # ── environment ──
    def env(self, *, fake_embed: bool = False, data: Path | None = None, **extra) -> dict:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('IMPRINT_') and k != 'CLAUDE_CODE_SESSION_ID' and not k.startswith('QDRANT__')}
        env.update(IMPRINT_DATA_DIR=str(data or self.data), IMPRINT_QDRANT_PORT=str(self.port),
                   IMPRINT_QDRANT_GRPC_PORT=str(self.port + 1), IMPRINT_LLM_TAGS='0', HF_HUB_OFFLINE='1',
                   PYTHONPATH=str(WORKTREE), REL_WORKTREE=str(WORKTREE), PYTHONUNBUFFERED='1',
                   REL_FAKE_EMBED='1' if fake_embed else '0')
        env.update({k: str(v) for k, v in extra.items()})
        return env

    # ── children ──
    def py(self, code: str, *, timeout: float = 600, fake_embed: bool = False, env: dict | None = None,
           preexec=None, data: Path | None = None) -> dict:
        """Run PRELUDE + code in a child; returns rc, timing, stdout/stderr and REL-RESULT records."""
        script = PRELUDE + '\n' + textwrap.dedent(code)
        started = now()
        proc = subprocess.Popen([PYTHON, '-c', script], cwd=self.cwd, env=env or self.env(fake_embed=fake_embed, data=data),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                preexec_fn=preexec)
        self.children.append(proc)
        timed_out = False
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self.kill(proc)
            out, err = proc.communicate()
        return self._result(proc.returncode, out, err, now() - started, timed_out)

    @staticmethod
    def _result(rc, out, err, seconds, timed_out=False) -> dict:
        out = out.decode('utf-8', 'replace') if isinstance(out, bytes) else (out or '')
        records = [json.loads(line[len('REL-RESULT '):]) for line in out.splitlines() if line.startswith('REL-RESULT ')]
        plain = '\n'.join(line for line in out.splitlines() if not line.startswith('REL-RESULT '))
        return {'rc': rc, 'seconds': round(seconds, 2), 'timed_out': timed_out, 'records': records,
                'stdout': trim(plain), 'stderr': trim(err)}

    def popen(self, code: str, *, fake_embed: bool = False, env: dict | None = None, stdout=None, stderr=None,
              stdin=None, preexec=None) -> subprocess.Popen:
        script = PRELUDE + '\n' + textwrap.dedent(code)
        proc = subprocess.Popen([PYTHON, '-c', script], cwd=self.cwd, env=env or self.env(fake_embed=fake_embed),
                                stdout=stdout or subprocess.PIPE, stderr=stderr or subprocess.PIPE,
                                stdin=stdin or subprocess.DEVNULL, start_new_session=True, preexec_fn=preexec)
        self.children.append(proc)
        return proc

    def kill(self, proc: subprocess.Popen, sig=signal.SIGKILL) -> None:
        """Signal a child we started (its own session: its process group)."""
        if proc not in self.children or proc.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        with contextlib.suppress(ProcessLookupError):
            proc.send_signal(sig)

    # ── qdrant ──
    def qdrant_pids(self) -> list[int]:
        """Qdrant daemons serving a storage path under this sandbox (by their environment)."""
        return own_qdrants(self.dir)

    def qdrant_pid(self) -> int | None:
        pids = self.qdrant_pids()
        return pids[0] if pids else None

    def ready(self) -> bool:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/readyz', timeout=1) as r:
                return r.status == 200
        except Exception:
            return False

    def http(self, method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
        headers = {'Content-Type': 'application/json'}
        key = self.data / 'qdrant.key'  # Imprint's Qdrant requires its key once it has one
        if key.exists():
            headers['api-key'] = key.read_text().strip()
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method,
                                     data=None if body is None else json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def count(self, collection: str = 'memories') -> int | None:
        try:
            return self.http('POST', f'/collections/{collection}/points/count', {'exact': True})['result']['count']
        except Exception:
            return None

    def payloads(self, collection: str = 'memories', fields=('_mid', 'source', 'chunk_index', 'project')) -> list[dict] | None:
        rows, offset = [], None
        try:
            while True:
                body = {'limit': 1000, 'with_payload': list(fields), 'with_vector': False}
                if offset is not None:
                    body['offset'] = offset
                res = self.http('POST', f'/collections/{collection}/points/scroll', body)['result']
                rows += [{'point': p['id'], **(p.get('payload') or {})} for p in res['points']]
                offset = res.get('next_page_offset')
                if offset is None:
                    return rows
        except Exception:
            return None

    def start_qdrant(self, timeout: float = 120) -> dict:
        return self.py('from imprint import qdrant_runner\nemit(host_port=qdrant_runner.ensure_running())',
                       timeout=timeout)

    def stop_qdrant(self) -> dict:
        r = self.py('from imprint import qdrant_runner\nemit(stopped=qdrant_runner.stop())', timeout=60)
        leftover = self.qdrant_pids()
        for pid in leftover:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        r['force_killed'] = leftover
        return r

    def log_tail(self, lines: int = 25, data: Path | None = None) -> str:
        path = (data or self.data) / 'qdrant.log'
        if not path.exists():
            return ''
        text = path.read_bytes()[-20000:].decode('utf-8', 'replace')
        import re
        text = re.sub(r'\x1b\[[0-9;]*m', '', text)
        return '\n'.join(text.splitlines()[-lines:])

    def _kill_own_qdrants(self) -> None:
        for pid in own_qdrants(self.dir):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)

    def cleanup(self, purge: bool = True) -> dict:
        """Stop our children and Qdrant; with ``purge``, delete the Qdrant storage
        (it preallocates hundreds of MB per collection on a tmpfs scratch dir)."""
        killed = []
        for proc in self.children:
            if proc.poll() is None:
                self.kill(proc)
                killed.append(proc.pid)
            with contextlib.suppress(Exception):
                proc.wait(timeout=5)
        stop = self.stop_qdrant() if self.qdrant_pids() else {'force_killed': []}
        self._kill_own_qdrants()
        if purge:
            for name in ('qdrant_storage', 'qdrant_snapshots'):
                shutil.rmtree(self.data / name, ignore_errors=True)
        return {'children_killed': killed, 'qdrant_force_killed': stop.get('force_killed', []),
                'qdrant_left': self.qdrant_pids()}


def own_qdrants(under: Path) -> list[int]:
    """PIDs of Qdrant processes (this user's) whose QDRANT__STORAGE__STORAGE_PATH is under ``under``."""
    found = []
    under = str(under)
    for pid in filter(str.isdigit, os.listdir('/proc')):
        try:
            exe = os.readlink(f'/proc/{pid}/exe')
            if not exe.endswith('/qdrant'):
                continue
            environ = open(f'/proc/{pid}/environ', 'rb').read().split(b'\0')
        except OSError:
            continue
        for item in environ:
            if item.startswith(b'QDRANT__STORAGE__STORAGE_PATH='):
                path = item.split(b'=', 1)[1].decode('utf-8', 'replace')
                if path == under or path.startswith(under.rstrip('/') + '/'):
                    found.append(int(pid))
    return found


def rss_mib(pid: int) -> dict:
    out = {}
    with contextlib.suppress(OSError):
        for line in open(f'/proc/{pid}/status'):
            if line.startswith(('VmRSS', 'VmHWM')):
                out[line.split(':')[0]] = round(int(line.split()[1]) / 1024, 1)
    return out


class McpClient:
    """Minimal newline-delimited JSON-RPC client for ``python -m imprint`` over stdio."""

    def __init__(self, box: Sandbox, *, fake_embed: bool = False, env: dict | None = None):
        self.box = box
        self.stderr_path = box.dir / f'mcp-stderr-{int(time.time() * 1000)}.log'
        self.stderr = open(self.stderr_path, 'wb')
        env = env or box.env(fake_embed=fake_embed)
        # The server is `python -m imprint`; a fake-embedding run goes through
        # a -c wrapper that patches the model, then runs the module.
        code = PRELUDE + '\nimport runpy\nsys.argv = ["imprint"]\nrunpy.run_module("imprint", run_name="__main__")\n'
        self.proc = subprocess.Popen([PYTHON, '-c', code], cwd=box.cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.stderr, start_new_session=True)
        box.children.append(self.proc)
        self.lines: list[dict] = []
        self.cond = threading.Condition()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.next_id = 1

    def _read(self):
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            with self.cond:
                self.lines.append(msg)
                self.cond.notify_all()
        with self.cond:
            self.lines.append({'_eof': True})
            self.cond.notify_all()

    def send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps(msg) + '\n').encode())
        self.proc.stdin.flush()

    def request(self, method: str, params: dict, timeout: float = 120) -> dict:
        rid = self.next_id
        self.next_id += 1
        started = now()
        try:
            self.send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
        except (BrokenPipeError, OSError) as error:
            return {'error': f'send failed: {error}', 'seconds': round(now() - started, 2), 'eof': True}
        deadline = time.monotonic() + timeout
        with self.cond:
            while True:
                for msg in self.lines:
                    if msg.get('id') == rid:
                        self.lines.remove(msg)
                        return {**msg, 'seconds': round(now() - started, 2)}
                    if msg.get('_eof'):
                        return {'error': 'server closed stdout', 'seconds': round(now() - started, 2), 'eof': True}
                left = deadline - time.monotonic()
                if left <= 0:
                    return {'error': f'no response within {timeout}s', 'seconds': round(now() - started, 2),
                            'timed_out': True}
                self.cond.wait(left)

    def initialize(self, timeout: float = 120) -> dict:
        r = self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                        'clientInfo': {'name': 'reliability-eval', 'version': '0'}}, timeout)
        if 'result' in r:
            self.send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        return r

    def call(self, name: str, arguments: dict, timeout: float = 120) -> dict:
        r = self.request('tools/call', {'name': name, 'arguments': arguments}, timeout)
        text = ''
        if 'result' in r:
            text = '\n'.join(c.get('text', '') for c in r['result'].get('content', []))
        return {'seconds': r.get('seconds'), 'is_error': bool(r.get('result', {}).get('isError')) or 'error' in r,
                'text': trim(text or json.dumps(r.get('error', '')), 1200), 'timed_out': r.get('timed_out', False),
                'eof': r.get('eof', False)}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.box.kill(self.proc)
            self.proc.wait(timeout=5)
        self.stderr.close()

    def stderr_tail(self, limit: int = 1500) -> str:
        with contextlib.suppress(OSError):
            return trim(self.stderr_path.read_bytes()[-20000:], limit)
        return ''


def write_corpus(directory: Path, small: int = 30, large: int = 0, large_chars: int = 20000, tag: str = 'v1') -> list[Path]:
    """Small distinct text files (one chunk each) plus optional multi-chunk files."""
    directory.mkdir(parents=True, exist_ok=True)
    files = []
    for i in range(small):
        p = directory / f'note_{i:02d}.md'
        p.write_text(f'# Note {i} ({tag})\n\nReliability corpus note number {i}. '
                     f'It records fact {i * 7919 % 1000} about subsystem s{i % 5} and why it matters.\n')
        files.append(p)
    for i in range(large):
        p = directory / f'long_{i:02d}.md'
        paras = [f'## Section {j} of long file {i} ({tag})\n\n' + (f'Paragraph {j} sentence about topic {i}-{j}. ' * 40)
                 for j in range(max(1, large_chars // 1700))]
        p.write_text('\n\n'.join(paras) + '\n')
        files.append(p)
    return files
