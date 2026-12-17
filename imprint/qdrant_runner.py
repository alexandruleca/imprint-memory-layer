"""Auto-spawn local Qdrant server.

Replaces embedded mode (single-writer, lock collisions) with a long-running
local server on 127.0.0.1:6333. All clients (MCP, CLI, hooks) connect via
HTTP — Qdrant supports unlimited concurrent readers + serializes writes
internally.

Lifecycle:
  ensure_running() →
    1. If server already reachable on configured host:port, return.
    2. Else if a binary is on PATH or in data/qdrant-bin/, spawn daemon.
    3. Else download a pinned binary from GitHub releases, then spawn.
    4. Wait until /readyz responds 200 (timeout: 30s).

The daemon survives the parent process (start_new_session=True). Stops when
the user runs `imprint stop` or when the OS kills it. PID file at
data/qdrant.pid lets us restart cleanly without orphaning processes;
data/qdrant.started records when that process started, so a PID the system
gave to another process since is never signalled.

The daemon requires an API key, kept in data/qdrant.key, on every request
except its health probes; `client()` connects with it (ADR 0345).
"""

from __future__ import annotations

import contextlib
import http.client
import json
import logging
import tempfile
import os
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from pathlib import Path

from . import config, processes
from . import processes
from .processes import is_alive
from .downloads import expected_digest, verify_archive
from .http_security import loopback_address

log = logging.getLogger("imprint.qdrant_runner")

# All qdrant settings resolved through config (env > config.json > default).
QDRANT_VERSION = config.QDRANT_VERSION
QDRANT_HOST = config.QDRANT_HOST
QDRANT_PORT = config.QDRANT_PORT
QDRANT_GRPC_PORT = config.QDRANT_GRPC_PORT
DISABLE_SPAWN = config.QDRANT_NO_SPAWN

_READY_TIMEOUT_S = float(os.environ.get("IMPRINT_QDRANT_READY_TIMEOUT_S", "30"))
# The whole binary download, not each read: a server that sends a byte a
# minute would otherwise hold the start lock, and every Imprint process, forever.
_DOWNLOAD_TIMEOUT_S = 900.0
# Connecting, and each read. Offline behind a proxy that never answers, the
# earlier 120 s made every call wait two minutes (docs/evaluation/reliability.md).
_DOWNLOAD_CONNECT_TIMEOUT_S = 30.0
# After a failed download, calls fail at once for this long, saying why.
_DOWNLOAD_RETRY_S = 300.0
# Overrides data/qdrant.key, for a server shared with another data folder.
KEY_ENV = "IMPRINT_QDRANT_API_KEY"


def _bin_dir() -> Path:
    return config.get_data_dir() / "qdrant-bin"


def _binary_path() -> Path:
    name = "qdrant.exe" if sys.platform == "win32" else "qdrant"
    return _bin_dir() / name


def _pid_file() -> Path:
    return config.get_data_dir() / "qdrant.pid"


def _started_file() -> Path:
    return config.get_data_dir() / "qdrant.started"


def _stopped_file() -> Path:
    """Present from a stop (`imprint server stop`, wipe, disable) until the
    next start: a running client then does not start the daemon again."""
    return config.get_data_dir() / "qdrant.stopped"


def _recorded_pid() -> int | None:
    try:
        return int(_pid_file().read_text(encoding='utf-8').strip())
    except (OSError, ValueError):
        return None


def _is_ours(pid: int) -> bool:
    """Whether ``pid`` is the daemon this data folder started: the same
    process when its start was recorded, else (a daemon an earlier release
    started) a process whose program is Qdrant."""
    try:
        identity = _started_file().read_text(encoding='utf-8').strip()
    except OSError:
        identity = ""
    if identity:
        return processes.same(pid, identity)
    name = _program_name(pid)
    return name is not None and name.lower().removesuffix(".exe").startswith("qdrant")


def _program_name(pid: int) -> str | None:
    """The file name of the program ``pid`` runs; None when it cannot be read."""
    if sys.platform.startswith("linux"):
        try:
            return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                      wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            return Path(buffer.value).name
        finally:
            kernel.CloseHandle(handle)
    try:
        out = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    text = out.stdout.strip()
    return Path(text).name if out.returncode == 0 and text else None


def _forget_daemon() -> None:
    _pid_file().unlink(missing_ok=True)
    _started_file().unlink(missing_ok=True)


def _log_file() -> Path:
    return config.get_data_dir() / "qdrant.log"


# qdrant.log stays bounded (ADR 0204): past LOG_LIMIT its last LOG_KEEP bytes
# become qdrant.log.1 and it starts again empty.
LOG_LIMIT = 10 * 1024 * 1024
LOG_KEEP = 1024 * 1024


def _trim_log(running: bool) -> bool:
    """Trim qdrant.log when it has outgrown LOG_LIMIT; True when it did.

    The daemon writes through a descriptor opened for appending, so on POSIX
    emptying the file under a running daemon is safe: its next line lands at
    the new end. On Windows the handle it inherited keeps its own position,
    and emptying the file would leave a gap of zeros, so a running daemon's
    log waits for the next start."""
    path = _log_file()
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size <= LOG_LIMIT or (running and sys.platform == "win32"):
        return False
    try:
        with open(path, "rb") as source:
            source.seek(max(0, size - LOG_KEEP))
            tail = source.read(LOG_KEEP)
        newline = tail.find(b"\n")
        if 0 <= newline < len(tail) - 1:
            tail = tail[newline + 1:]  # from the first whole line
        previous = path.with_name(path.name + ".1")
        staged = path.with_name(path.name + ".1.part")
        staged.write_bytes(tail)
        os.replace(staged, previous)
        os.truncate(path, 0)
    except OSError as error:
        log.warning("Could not trim %s: %s", path, error)
        return False
    return True


def _storage_dir() -> Path:
    return config.get_data_dir() / "qdrant_storage"


def _key_file() -> Path:
    return config.get_data_dir() / "qdrant.key"


def _read_key(path: Path) -> str:
    # Windows refuses to open a file while another process replaces it, as
    # processes starting together do when the first one creates the key.
    for attempt in range(50):
        try:
            return path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return ""
        except PermissionError:
            if os.name != "nt" or attempt == 49:
                raise
            time.sleep(.02)
    return ""


def api_key() -> str | None:
    """The key Imprint's clients send, and its managed daemon requires.

    IMPRINT_QDRANT_API_KEY when set, else data/qdrant.key. The managed
    daemon's key is made on first use, readable by this user only; for an
    external server (qdrant.no_spawn) put its key in that file or the
    variable, or leave both out when it needs none."""
    configured = os.environ.get(KEY_ENV, "").strip()
    if configured:
        return configured
    path = _key_file()
    key = _read_key(path)
    if key or DISABLE_SPAWN:
        return key or None
    with _exclusive("qdrant-key.lock", "create Qdrant's key"):
        key = _read_key(path)
        if not key:
            key = secrets.token_urlsafe(32)
            temporary = path.with_name(f".qdrant.key.{os.getpid()}.tmp")
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(key + "\n")
            os.replace(temporary, path)
    return key


def headers() -> dict[str, str]:
    """HTTP headers for a request Imprint makes to Qdrant itself."""
    key = api_key()
    return {"api-key": key} if key else {}


def _snapshots_dir() -> Path:
    return config.get_data_dir() / "qdrant_snapshots"


# ── Health probe ───────────────────────────────────────────────
def _server_url() -> str:
    host = f"[{QDRANT_HOST}]" if ":" in QDRANT_HOST else QDRANT_HOST
    return f"http://{host}:{QDRANT_PORT}"


def is_running() -> bool:
    """Cheap HTTP probe — returns True if /readyz responds 200."""
    url = f"{_server_url()}/readyz"
    try:
        with urllib.request.urlopen(url, timeout=1.0) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def access() -> str:
    """How the running server treats Imprint: "key" when it requires the key
    Imprint holds, "open" when it requires none (a daemon an earlier release
    started, or an external server without one), "refused" when it refuses
    Imprint's key, "unknown" when it did not answer."""
    def probe(extra: dict[str, str]) -> int | None:
        request = urllib.request.Request(f"{_server_url()}/collections", headers=extra)
        try:
            with urllib.request.urlopen(request, timeout=2.0) as resp:
                return resp.status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            return None
    bare = probe({})
    if bare is not None and 200 <= bare < 300:
        return "open"
    if bare not in (401, 403):
        return "unknown"
    key = headers()
    answer = probe(key) if key else bare
    if answer is not None and 200 <= answer < 300:
        return "key"
    return "refused" if answer in (401, 403) else "unknown"


def client(timeout: float = 30.0, **options):
    """A client of the running server, started first when it is managed and
    down, that sends Imprint's key. Raises when the server refuses it."""
    from qdrant_client import QdrantClient
    host, port = ensure_running()
    if access() == "refused":
        where = f"{KEY_ENV}" if os.environ.get(KEY_ENV, "").strip() else str(_key_file())
        pid = _recorded_pid()
        if DISABLE_SPAWN:
            hint = "Give Istaryo the server's key in that file or the variable."
        elif pid is not None and _is_pid_alive(pid) and _is_ours(pid):
            hint = "Run `istaryo server stop`; the next Istaryo command starts it with this key."
        else:
            # Not the daemon this data folder started: another installation's,
            # whose data `imprint server stop` here would not reach.
            hint = (f"It is not the server this data folder ({config.get_data_dir()}) started: "
                    "stop the other Istaryo installation's server, or give this one another port "
                    "(`istaryo config set qdrant.port <port>`).")
        raise RuntimeError(f"Qdrant at {_server_url()} refuses the key in {where}. {hint}")
    options.setdefault("prefer_grpc", False)
    with warnings.catch_warnings():
        # Plain HTTP to a loopback daemon is the design: the key keeps other
        # local programs and web pages out, not eavesdroppers on the wire.
        warnings.filterwarnings("ignore", message="Api key is used with an insecure connection")
        made = QdrantClient(host=host, port=port, api_key=api_key(), https=False, timeout=timeout, **options)
    return Restarting(made)


def _unreachable(error: BaseException) -> bool:
    """The request never reached a server: nothing listened on the port."""
    import httpx
    from qdrant_client.http.exceptions import ResponseHandlingException
    if isinstance(error, ResponseHandlingException):
        error = error.source
    return isinstance(error, httpx.ConnectError)


def _dropped(error: BaseException) -> bool:
    """The connection closed under the request, as it does on a kept-alive
    connection to a daemon that died since the last call."""
    import httpx
    from qdrant_client.http.exceptions import ResponseHandlingException
    if isinstance(error, ResponseHandlingException):
        error = error.source
    return isinstance(error, (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError))


class DiskFullError(RuntimeError):
    """Qdrant refused a write because the disk holding its storage is full."""


def _disk_full(error: BaseException) -> bool:
    from qdrant_client.http.exceptions import UnexpectedResponse
    return isinstance(error, UnexpectedResponse) and b'No space left on device' in (error.content or b'')


def _disk_full_error() -> DiskFullError:
    if DISABLE_SPAWN:
        return DiskFullError(
            f'Qdrant refused the write: the server at {_server_url()} reported no space left on device. '
            'Free space on that server and try again.')
    storage = folder = _storage_dir()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = f'{shutil.disk_usage(folder).free / (1 << 20):.0f} MiB free'
    except OSError:
        free = 'free space unknown'
    return DiskFullError(f'Qdrant refused the write: the disk holding {storage} is full ({free}). '
                         'Free space on that disk and try again.')


class Restarting:
    """A Qdrant client that starts the managed daemon again when it stopped.

    A process keeps its client for its lifetime; without this, a daemon that
    stopped (killed, `imprint server stop`, a crash) left every later call of
    a running MCP server or dashboard failing until something else started
    it. A call whose connection was refused never reached a server, so it is
    made again, once, after `ensure_running()`. So is a call whose connection
    dropped when the daemon is no longer running: it never ran, or ran and was
    cut short, and Imprint's writes by id or filter leave the same state when
    made twice. A daemon stopped on purpose (`imprint server stop`, `imprint
    wipe`, `imprint disable`) stays down until a command starts it: the call
    fails instead. A write refused for a full disk says so, naming the disk."""

    def __init__(self, client):
        self._client = client

    def __getattr__(self, name: str):
        attribute = getattr(self._client, name)
        if not callable(attribute):
            return attribute

        def call(*args, **kwargs):
            try:
                return attribute(*args, **kwargs)
            except Exception as error:
                if _disk_full(error):
                    raise _disk_full_error() from error
                if not _unreachable(error) and not (_dropped(error) and not is_running()):
                    raise
                if _stopped_file().exists() and not is_running():
                    raise RuntimeError("Qdrant was stopped on purpose; any Istaryo command, such as "
                                       "`istaryo server start`, starts it again.") from error
                ensure_running()
                return attribute(*args, **kwargs)
        return call


def _wait_until_ready(timeout: float = _READY_TIMEOUT_S, process: subprocess.Popen | None = None) -> bool:
    """Whether the server answers within ``timeout``; False at once when
    ``process``, the daemon just started, exits first."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process is not None and process.poll() is not None:
            return False
        if is_running():
            return True
        time.sleep(0.25)
    return False


def _log_tail(lines: int = 8) -> str:
    try:
        with _log_file().open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 4096))
            text = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


# ── Binary discovery / download ───────────────────────────────
def _platform_asset() -> str:
    """Return the Qdrant release asset filename for the current platform."""
    sysname = platform.system().lower()
    machine = platform.machine().lower()

    if sysname == "linux":
        if machine in ("x86_64", "amd64"):
            return f"qdrant-x86_64-unknown-linux-gnu.tar.gz"
        if machine in ("aarch64", "arm64"):
            return f"qdrant-aarch64-unknown-linux-musl.tar.gz"
    elif sysname == "darwin":
        if machine in ("arm64", "aarch64"):
            return f"qdrant-aarch64-apple-darwin.tar.gz"
        if machine in ("x86_64", "amd64"):
            raise RuntimeError("Intel Macs are not supported (ADR 0111); Istaryo runs on Apple silicon Macs")
    elif sysname == "windows":
        return f"qdrant-x86_64-pc-windows-msvc.zip"

    raise RuntimeError(f"Unsupported platform for auto-download: {sysname}/{machine}")


def _find_or_download_binary(download_now: bool = False) -> Path:
    """Locate qdrant binary. Search order:
    1. IMPRINT_QDRANT_BIN env var (explicit path)
    2. data/qdrant-bin/qdrant (previously downloaded)
    3. `qdrant` on PATH (system install)
    4. Download pinned version from GitHub releases, unless a download failed
       in the last _DOWNLOAD_RETRY_S and ``download_now`` is False.
    """
    env_path = os.environ.get("IMPRINT_QDRANT_BIN")
    if env_path and Path(env_path).is_file():
        return Path(env_path)

    local = _binary_path()
    if local.is_file():
        return local

    onpath = shutil.which("qdrant")
    if onpath:
        return Path(onpath)

    failure = None if download_now else _recent_download_failure()
    if failure is not None:
        again = time.strftime("%H:%M:%S", time.localtime(failure["at"] + _DOWNLOAD_RETRY_S))
        raise RuntimeError(
            f"Qdrant is not installed in {_bin_dir()}, and downloading it failed "
            f"{time.time() - failure['at']:.0f} s ago: {failure['error']}. Istaryo tries again from {again}, "
            f"and `istaryo server start` at once. To install it by hand, put the binary at {_binary_path()} or set IMPRINT_QDRANT_BIN to its path.")
    return _download_binary()


def _download_failure_file() -> Path:
    return config.get_data_dir() / "qdrant-download-failed.json"


def _recent_download_failure() -> dict | None:
    """The last failed download, while calls should not try again."""
    try:
        failure = json.loads(_download_failure_file().read_text(encoding="utf-8"))
        at, error = float(failure["at"]), str(failure["error"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return {"at": at, "error": error} if 0 <= time.time() - at < _DOWNLOAD_RETRY_S else None


def _download_binary() -> Path:
    """Download the pinned Qdrant. A failure is remembered for
    _DOWNLOAD_RETRY_S, so the calls after it fail at once with its cause
    instead of each waiting on the network again."""
    try:
        target = _fetch_binary()
    except (OSError, http.client.HTTPException) as error:
        with contextlib.suppress(OSError):
            _download_failure_file().write_text(json.dumps({"at": time.time(), "error": str(error)}),
                                                encoding="utf-8")
        raise RuntimeError(f"Could not download Qdrant {QDRANT_VERSION}: {error}") from error
    with contextlib.suppress(OSError):
        _download_failure_file().unlink()
    return target


def _fetch_binary() -> Path:
    asset = _platform_asset()
    url = f"https://github.com/qdrant/qdrant/releases/download/{QDRANT_VERSION}/{asset}"
    bin_dir = _bin_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)
    checksum = expected_digest("qdrant", QDRANT_VERSION, asset)
    # A unique download/extraction directory prevents interrupted or concurrent
    # downloads from leaving a partially written executable at the cache path.
    with tempfile.TemporaryDirectory(prefix="download-", dir=bin_dir) as directory:
        staging = Path(directory)
        archive_path = staging / asset
        log.info("Downloading Qdrant %s from %s", QDRANT_VERSION, url)
        print(f"  Downloading Qdrant {QDRANT_VERSION} ({asset}) ...", file=sys.stderr)
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_CONNECT_TIMEOUT_S) as resp, \
                archive_path.open("wb") as stream:
            _copy_before(resp, stream, time.monotonic() + _DOWNLOAD_TIMEOUT_S)
        verify_archive(archive_path, checksum)
        if asset.endswith(".tar.gz"):
            with tarfile.open(archive_path, "r:gz") as tar:
                tar.extractall(staging, filter="data")
        elif asset.endswith(".zip"):
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(staging)
        target = _binary_path()
        found = next(staging.rglob(target.name), None)
        if found is None or not found.is_file() or found.is_symlink():
            raise RuntimeError(f"Qdrant binary not found after extracting {asset}")
        found.chmod(0o755)
        os.replace(found, target)
    return target


def _copy_before(source, target, deadline: float) -> None:
    """Copy ``source`` into ``target``, raising once ``deadline`` (monotonic) passes."""
    while chunk := source.read(1 << 16):
        if time.monotonic() > deadline:
            raise TimeoutError(f"Downloading Qdrant took longer than {_DOWNLOAD_TIMEOUT_S:.0f}s")
        target.write(chunk)


# ── Daemon spawn ──────────────────────────────────────────────
def _validate_managed_host() -> None:
    if QDRANT_HOST != "localhost" and not loopback_address(QDRANT_HOST):
        raise ValueError(
            "Auto-spawned Qdrant requires a loopback host (127.0.0.1 or ::1). "
            "For an independently secured external server, set qdrant.no_spawn=true."
        )


def _spawn(binary: Path) -> subprocess.Popen:
    """Launch qdrant detached from this process, recording its PID and start."""
    _validate_managed_host()
    storage = _storage_dir()
    snapshots = _snapshots_dir()
    storage.mkdir(parents=True, exist_ok=True)
    snapshots.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    # The daemon serves everyone: a Dispatched session's server that starts
    # it must not pass on its run's marker, or stopping the run would end it (ADR 0247).
    env.pop("IMPRINT_DISPATCH_RUN", None)
    env["IMPRINT_OUTLIVES_SESSION"] = "1"  # nor may the keeper its client runs under (ADR 0501)
    # Configure via env so we don't ship a YAML file.
    env["QDRANT__SERVICE__HOST"] = "127.0.0.1" if QDRANT_HOST == "localhost" else QDRANT_HOST
    env["QDRANT__SERVICE__HTTP_PORT"] = str(QDRANT_PORT)
    env["QDRANT__SERVICE__GRPC_PORT"] = str(QDRANT_GRPC_PORT)
    env["QDRANT__STORAGE__STORAGE_PATH"] = str(storage)
    env["QDRANT__STORAGE__SNAPSHOTS_PATH"] = str(snapshots)
    # Don't print bright ANSI banner to log file
    env["QDRANT__SERVICE__ENABLE_TLS"] = "false"
    # This managed daemon is single-node and is not a browser API. Inherited
    # Qdrant settings must not open a cluster listener or enable wildcard CORS.
    env["QDRANT__CLUSTER__ENABLED"] = "false"
    env["QDRANT__SERVICE__ENABLE_CORS"] = "false"
    # Every request but the health probes needs Imprint's key (ADR 0345); an
    # inherited read-only key would let its holder read every memory.
    env["QDRANT__SERVICE__API_KEY"] = api_key()
    env.pop("QDRANT__SERVICE__READ_ONLY_API_KEY", None)
    # Qdrant takes its log filter from QDRANT__LOG_LEVEL, not RUST_LOG. At
    # info, actix logs every HTTP request: 1.26 GB in three days on a device
    # with background tagging. Qdrant's own events stay at info (ADR 0204).
    env.setdefault("QDRANT__LOG_LEVEL", "info,actix_web=warn")

    _trim_log(running=False)
    log_path = _log_file()
    log_fp = open(log_path, "ab", buffering=0)

    kwargs: dict = {
        "stdout": log_fp,
        "stderr": log_fp,
        "stdin": subprocess.DEVNULL,
        "env": env,
        "cwd": str(config.get_data_dir()),
    }
    if sys.platform == "win32":
        # New process group + detached so it survives parent.
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen([str(binary)], **kwargs)
    finally:
        log_fp.close()  # the daemon holds its own copy
    _stopped_file().unlink(missing_ok=True)
    _pid_file().write_text(str(proc.pid), encoding='utf-8')
    identity = processes.started(proc.pid)
    if identity:
        _started_file().write_text(identity, encoding='utf-8')
    else:
        _started_file().unlink(missing_ok=True)
    return proc


def _is_pid_alive(pid: int) -> bool:
    return is_alive(pid)


# ── Public API ────────────────────────────────────────────────
def ensure_running(download_now: bool = False) -> tuple[str, int]:
    """Serialize first startup across CLI, API and MCP processes.
    ``download_now``, for a start the person asked for, downloads a missing
    binary even shortly after a failed download."""
    if not DISABLE_SPAWN:
        _validate_managed_host()
    if is_running():
        if not DISABLE_SPAWN:
            _trim_log(running=True)
        return QDRANT_HOST, QDRANT_PORT
    with _exclusive("qdrant-start.lock", "start Qdrant"):
        return _ensure_running_locked(download_now)


def creating_collections():
    """Serialize collection creation across Imprint's processes and threads.

    Qdrant lists a collection, and answers 409 to a second create, as soon as
    creation starts, but fails reads of it until that create returns. Callers
    check for and create a collection inside this lock, so none of them reads
    one mid-creation."""
    return _exclusive("qdrant-collections.lock", "create a Qdrant collection")


class LockHolderStopped(TimeoutError):
    """The process holding one of these locks is suspended (Ctrl-Z): it
    keeps the lock and does nothing until it is resumed or ends."""


# How often a waiter looks at the holder, and how many looks in a row must
# find it stopped: a holder stopped and resumed at once is waited for.
_HOLDER_CHECK_S = 1.0
_STOPPED_LOOKS = 2


@contextlib.contextmanager
def _exclusive(name: str, purpose: str, timeout: float = 180):
    """Hold an exclusive lock on data/<name>. Each holder opens its own
    descriptor, so the lock also excludes threads of one process.

    The holder writes its PID into the file. A waiter that finds that process
    stopped stops waiting and says how to resume it (LockHolderStopped):
    otherwise every Imprint process waited the whole timeout behind it and
    then failed without a reason (docs/evaluation/reliability.md)."""
    from .queue_lock import _lock, _unlock
    path = config.get_data_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    acquired = False
    deadline = time.monotonic() + timeout
    look, looks = time.monotonic() + _HOLDER_CHECK_S, 0
    try:
        while not acquired:
            acquired = _lock(descriptor, False)
            if acquired:
                break
            now = time.monotonic()
            if now >= look:
                look = now + _HOLDER_CHECK_S
                holder = _holder(path)
                looks = looks + 1 if holder is not None and processes.stopped(holder) else 0
                if looks >= _STOPPED_LOOKS:
                    raise LockHolderStopped(
                        f"Istaryo process {holder} holds the lock to {purpose} but is stopped (suspended, "
                        f"as Ctrl-Z does). Resume it (fg in its terminal, or kill -CONT {holder}) or end it, "
                        "then try again.")
            if now >= deadline:
                raise TimeoutError(f"Timed out waiting for another Istaryo process to {purpose}")
            time.sleep(0.1)
        _write_holder(descriptor)
        yield
    finally:
        if acquired:
            with contextlib.suppress(OSError):
                os.ftruncate(descriptor, 0)
            _unlock(descriptor)
        os.close(descriptor)


def _write_holder(descriptor: int) -> None:
    """Name this process in a lock file it holds. Windows locks a byte past
    this text (queue_lock), so waiters can read it."""
    with contextlib.suppress(OSError):
        os.ftruncate(descriptor, 0)
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.write(descriptor, json.dumps({"pid": os.getpid()}).encode())


def _holder(path: Path) -> int | None:
    """The PID a lock file names, when another process holds it. A thread of
    this process may hold it, and this process is not stopped."""
    try:
        pid = json.loads(path.read_text(encoding="utf-8") or "{}").get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    return pid if isinstance(pid, int) and pid != os.getpid() else None


def _ensure_running_locked(download_now: bool = False) -> tuple[str, int]:
    """Make sure a Qdrant server is reachable on the configured host:port.
    Spawns one (downloading the binary if needed) when nothing answers.
    Returns (host, port) suitable for QdrantClient(host=..., port=...).
    """
    if not DISABLE_SPAWN:
        _validate_managed_host()
    if is_running():
        return QDRANT_HOST, QDRANT_PORT

    if DISABLE_SPAWN:
        raise RuntimeError(
            f"Qdrant server not reachable at {_server_url()} "
            "and IMPRINT_QDRANT_NO_SPAWN=1 disables auto-spawn. "
            "Start the server manually or unset the flag."
        )

    # Stale PID file? Clear it before spawning.
    old_pid = _recorded_pid()
    if old_pid is None or not _is_pid_alive(old_pid):
        _forget_daemon()

    binary = _find_or_download_binary(download_now)
    process = _spawn(binary)

    if not _wait_until_ready(process=process):
        code = process.poll() if isinstance(process, subprocess.Popen) else None
        what = (f"Qdrant exited with code {code} while starting" if code is not None
                else f"Qdrant server failed to become ready within {_READY_TIMEOUT_S}s")
        tail = _log_tail()
        raise RuntimeError(f"{what}. Check {_log_file()} for errors." + (f"\n{tail}" if tail else ""))
    return QDRANT_HOST, QDRANT_PORT


def stop() -> bool:
    """Terminate the daemon this data folder started, when its PID still
    names it. Returns True if a process was signalled. Running clients leave
    it stopped until a command starts it (``Restarting``)."""
    _stopped_file().parent.mkdir(parents=True, exist_ok=True)
    _stopped_file().touch()
    pid = _recorded_pid()
    if pid is None or not _is_pid_alive(pid) or not _is_ours(pid):
        # A PID the system gave to another process since is never signalled.
        _forget_daemon()
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    # Wait briefly for shutdown
    for _ in range(20):
        if not _is_pid_alive(pid):
            break
        time.sleep(0.25)
    _forget_daemon()
    return True


def status() -> dict:
    running = is_running()
    pid = _recorded_pid()
    return {
        "host": QDRANT_HOST,
        "port": QDRANT_PORT,
        "running": running,
        "pid": pid,
        "pid_alive": pid is not None and _is_pid_alive(pid),
        "access": access() if running else None,
        "log": str(_log_file()),
        "storage": str(_storage_dir()),
    }
