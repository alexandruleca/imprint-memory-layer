"""Thumbnails of Artifact Versions (ADR 0409).

The dashboard server gives every Version this device holds without a
thumbnail one, in the background, one at a time:

- an image Version is scaled with Pillow, without a browser;
- any other Version is loaded from the Artifact origin (ADR 0407), through
  its viewer page when it is not a page (a Demo's player at its first frame,
  ADR 0419), and captured at 1280x800 CSS pixels
  by an installed Chrome or Edge in headless mode, which is killed after a
  time limit (``artifacts.thumbnail_browser`` names another or turns it off);
- without such a browser, the desktop app captures it in a hidden offscreen
  window while the app runs: it claims the next Version (``claim``) and sends
  the capture back (``deliver``), both as the person.

Every capture is scaled to 640x400 with Pillow and stored by
``set_thumbnail`` as Imprint's own; the earliest thumbnail of a Version wins
on every device. Latest Versions come first, newest first, then earlier ones;
pruned Versions and deleted Artifacts are left. A Version that fails waits a
minute, then ten, and after its third failure is left for the life of the
process.
"""

from __future__ import annotations

import io
import logging
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .. import browsers, config, event_clock
from ..tasks.actors import SYSTEM
from . import files as F, origin
from .changes import set_thumbnail
from .store import get_file, has_file, reading, state_of, states, uid_of

log = logging.getLogger(__name__)

# The size a Version is rendered at, in CSS pixels, and its thumbnail's.
VIEWPORT = (1280, 800)
SIZE = (640, 400)
# How long a page may settle (virtual time, in milliseconds) before its
# capture, and how long a browser may run before it is killed (seconds).
SETTLE_MS = 3000
TIME_LIMIT = 30
# A Version just published waits this long, so a thumbnail its agent gives
# with the publish lands first (seconds).
GRACE = 5
# Waits after a Version's first and second failure; the third is its last.
RETRY_AFTER = (60, 600)
ATTEMPTS = len(RETRY_AFTER) + 1
# After this many browser failures in a row, Versions go to the desktop app
# for a while.
BROWSER_FAILURES = 3
BROWSER_PAUSE = 1800
# How long the desktop app has for a Version it claimed (seconds).
LEASE = TIME_LIMIT + 30
# How often the worker looks for Versions without a thumbnail: the stores
# are read again when they changed, and at least every RESCAN_EVERY seconds
# (files a paired device sends arrive outside the store). How long the worker
# rests between two renders, and how often the browser is looked up.
SCAN_EVERY = 5
RESCAN_EVERY = 60
REST = 1.0
BROWSER_RECHECK = 60
# How long the desktop app waits before it asks again (seconds): while this
# server renders with a browser of its own, and while nothing waits for it.
DESKTOP_IDLE_POLL = 300
DESKTOP_POLL = 20
# The largest image Pillow decodes, in pixels.
MAX_PIXELS = 64_000_000
# Image Versions are opened only as the formats an image Artifact may be
# (`files.py`), and captures only as PNG: Pillow would otherwise hand bytes
# named .png to any plugin that claims them, EPS's Ghostscript among them.
IMAGE_FORMATS = ('PNG', 'JPEG', 'GIF', 'WEBP', 'AVIF')
CAPTURE_FORMATS = ('PNG',)
MAX_CAPTURE_BYTES = 16 * 1024 * 1024

_FLAGS = ('--headless=new', '--hide-scrollbars', '--mute-audio', '--no-first-run', '--no-default-browser-check',
          '--disable-extensions', '--disable-default-apps', '--disable-sync', '--disable-background-networking',
          '--disable-component-update', '--disable-gpu', '--force-device-scale-factor=1',
          '--force-color-profile=srgb')


class CaptureFailed(RuntimeError):
    """A browser gave no screenshot, or no usable one."""


class Stopped(RuntimeError):
    """The worker was asked to stop while a browser rendered."""


@dataclass(frozen=True)
class Job:
    workspace: str
    uid: str
    artifact: str
    version: str
    number: int
    kind: str
    entry: str
    entry_sha: str
    at: float
    latest: bool
    # The publication's clock stamp: it orders Versions published within one
    # millisecond, where `at` ties.
    hlc: str = ''

    @property
    def key(self) -> tuple[str, str, str]:
        return self.workspace, self.uid, self.version

    def url(self) -> str | None:
        """Where the Artifact origin serves it, through the viewer page when
        it is not a page; None while the origin does not serve. A Demo's
        player shows its first frame without its controls (``still``)."""
        from . import deck as D
        found = origin.version_url(self.workspace, self.artifact, self.version, self.entry,
                                   view=not D.shows_itself(self.kind))
        return found + '&still' if found and self.kind == 'demo' else found


def _order(hlc: str, at: float) -> int:
    """A Version's place in time, counter included: the stamp's 13 digits of
    milliseconds and 4 of counter as one number, or `at` without one."""
    found = event_clock.HLC.match(hlc)
    return int(found.group(1) + found.group(2)) if found else int(at * 1000) * 10000


def pending(workspaces: list[str] | None = None) -> list[Job]:
    """Every Version without a thumbnail whose files this device holds:
    each Artifact's latest Version first, newest first, then the earlier
    ones, newest first. Pruned Versions and deleted Artifacts are left."""
    jobs: list[Job] = []
    for workspace in workspaces if workspaces is not None else config.get_known_workspaces():
        try:
            with reading(workspace) as conn:
                found = states(conn)
        except (OSError, ValueError) as error:  # one workspace's store does not stop the others
            log.warning('Could not read the Artifacts of %s for thumbnails: %s', workspace, error)
            continue
        for state in found:
            if state.get('deleted'):
                continue
            for version in state.get('versions') or []:
                if version.get('thumbnail') or version.get('pruned'):
                    continue
                if not all(has_file(workspace, item['sha256']) for item in version['files']):
                    continue  # its files are still on their way from a paired device
                entry = next((f['sha256'] for f in version['files'] if f['path'] == version['entry']), '')
                jobs.append(Job(workspace, state['uid'], state['id'], version['id'], version['number'],
                                version['kind'], version['entry'], entry, version['at'],
                                version['id'] == state.get('latest'), version.get('hlc') or ''))
    jobs.sort(key=lambda job: (not job.latest, -_order(job.hlc, job.at), job.artifact, job.version))
    return jobs


def _stores() -> tuple:
    """When each workspace's Artifact store last changed, by its files."""
    found = []
    for workspace in config.get_known_workspaces():
        path = config.artifacts_db_path(workspace)
        for part in (path, path.with_name(path.name + '-wal')):
            try:
                stat = part.stat()
                found.append((str(part), stat.st_mtime_ns, stat.st_size))
            except OSError:
                found.append((str(part), None, None))
    return tuple(found)


# ── Pictures ──

def scale(data: bytes, formats: tuple[str, ...] = IMAGE_FORMATS) -> bytes:
    """A 640x400 PNG of an image in one of ``formats``: contained and
    centred, shrunk but never enlarged, on a transparent background where it
    does not fill it. ValueError when Pillow cannot read it."""
    from PIL import Image, ImageOps
    Image.init()
    try:
        with Image.open(io.BytesIO(data), formats=[f for f in formats if f in Image.OPEN]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError(f'{image.width}x{image.height} is too large to scale')
            image.draft('RGB', SIZE)  # a JPEG decodes at a fraction of its size
            alpha = image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info
            # Shrink before the copies turning and converting make: within
            # twice the size either way up, so a turned image still fills it.
            image.thumbnail((2 * max(SIZE), 2 * max(SIZE)))
            frame = ImageOps.exif_transpose(image).convert('RGBA' if alpha else 'RGB')
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(f'Not an image Pillow can read: {error}') from None
    frame.thumbnail(SIZE, Image.LANCZOS)
    if frame.size != SIZE:
        canvas = Image.new('RGBA', SIZE, (0, 0, 0, 0))
        canvas.paste(frame, ((SIZE[0] - frame.width) // 2, (SIZE[1] - frame.height) // 2))
        frame = canvas
    out = io.BytesIO()
    frame.save(out, 'PNG', optimize=True)
    return out.getvalue()


def _kill(process: subprocess.Popen) -> None:
    """End a browser and the processes it started."""
    if sys.platform == 'win32':
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        log.warning('A thumbnail browser (pid %s) did not end after it was killed', process.pid)


@contextmanager
def _refusing_port():
    """A loopback port that refuses every connection while held: bound,
    never listening, so no other program can take it meanwhile."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1', 0))
        yield sock.getsockname()[1]
    finally:
        sock.close()


def confined(url: str, proxy_port: int) -> list[str]:
    """Flags that keep a capture's network to its own Version's origin and
    the CDNs Artifacts may load from. The policy limits what a page fetches,
    not where it navigates: without these, a page could send the browser to
    another local service, the dashboard or the network around it and have
    that rendered as its thumbnail. Every other request goes to a proxy that
    refuses it, loopback included (``<-loopback>``)."""
    parts = urlsplit(url)
    allowed = [f'{parts.hostname}:{parts.port}', *F.CDNS]
    return [f'--proxy-server=http://127.0.0.1:{proxy_port}', '--proxy-bypass-list=' + ';'.join(['<-loopback>', *allowed])]


def capture(browser: str, url: str, *, time_limit: float = TIME_LIMIT, settle_ms: int = SETTLE_MS,
            cancel: threading.Event | None = None) -> bytes:
    """A screenshot of ``url`` at 1280x800 by ``browser`` in headless mode,
    with a profile of its own that is removed afterwards, below normal
    priority, reaching nothing but ``url``'s origin and the CDNs. The browser
    and everything it started is killed after ``time_limit`` seconds, or at
    once when ``cancel`` is set (``Stopped``)."""
    with tempfile.TemporaryDirectory(prefix='imprint-thumbnail-', ignore_cleanup_errors=True) as folder, \
            _refusing_port() as proxy_port:
        shot = Path(folder) / 'shot.png'
        command = [browser, *_FLAGS, *confined(url, proxy_port), f'--window-size={VIEWPORT[0]},{VIEWPORT[1]}',
                   f'--user-data-dir={Path(folder) / "profile"}', f'--screenshot={shot}',
                   f'--virtual-time-budget={int(settle_ms)}', url]
        options: dict = {}
        if sys.platform == 'win32':
            options['creationflags'] = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                                        | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            options['start_new_session'] = True  # its own process group, killed whole
            nice = browsers.locate('nice')
            if nice:
                command = [nice, '-n', '10', *command]
        with open(Path(folder) / 'browser.log', 'wb') as log_file:
            try:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=log_file, **options)
            except OSError as error:
                raise CaptureFailed(f'{browser} could not start: {error}') from None
            deadline = time.monotonic() + time_limit
            code = None
            while code is None:
                try:
                    code = process.wait(0.2)
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel.is_set():
                        _kill(process)
                        raise Stopped('The dashboard server is stopping') from None
                    if time.monotonic() >= deadline:
                        _kill(process)
                        raise CaptureFailed(f'The page took longer than {time_limit:g} s to render') from None
            if sys.platform != 'win32':
                try:
                    os.killpg(process.pid, signal.SIGKILL)  # helpers it left behind
                except (ProcessLookupError, PermissionError):
                    pass
        if not shot.is_file() or shot.stat().st_size == 0:
            raise CaptureFailed(f'The browser exited with {code} without a screenshot: {_last_line(folder)}')
        return shot.read_bytes()


def _last_line(folder: str) -> str:
    try:
        lines = (Path(folder) / 'browser.log').read_text(encoding='utf-8', errors='replace').strip().splitlines()
    except OSError:
        return 'no log'
    return lines[-1][:300] if lines else 'no log'


def browser_setting() -> tuple[str | None, str]:
    """The browser that renders thumbnails here, or None, and why."""
    from ..config_schema import resolve
    value = str(resolve('artifacts.thumbnail_browser')[0])
    if value == 'off':
        return None, 'artifacts.thumbnail_browser is off: the desktop app renders thumbnails while it runs'
    if value == 'auto':
        found = browsers.find(headless=True)
        if found:
            return found, f'Headless {found}'
        return None, 'No Chrome or Edge is installed: the desktop app renders thumbnails while it runs'
    found = browsers.locate(value)
    if found:
        return found, f'Headless {found} (artifacts.thumbnail_browser)'
    return None, f'artifacts.thumbnail_browser names {value}, which does not exist: the desktop app renders ' \
                 f'thumbnails while it runs'


# ── The renderer ──

class Renderer:
    """Which Version is next, what failed, and the Versions the desktop app
    holds. ``step`` does one Version on the calling thread; the worker
    thread calls it in a loop, the API calls ``claim``, ``deliver`` and
    ``fail`` for the desktop app."""

    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._jobs: list[Job] = []
        self._scanned = self._looked = float('-inf')
        self._signature: tuple = ()
        self._failures: dict[tuple, tuple[int, float]] = {}
        self._capture_only: set[tuple] = set()  # images Pillow could not read
        self._leases: dict[str, tuple[Job, float]] = {}
        self._browser: tuple[str | None, str] = (None, '')
        self._browser_checked = float('-inf')
        self._browser_failures = 0
        self._browser_paused_until = float('-inf')
        self.rendered = 0
        self.stopping = threading.Event()  # set while the worker stops: a browser rendering is killed

    # What is next

    def _scan(self) -> list[Job]:
        """Versions without a thumbnail, read again when a store changed."""
        now = self.clock()
        with self._lock:
            self._expire_leases()
            if now - self._looked < SCAN_EVERY:
                return list(self._jobs)
            self._looked = now
        signature = _stores()
        with self._lock:
            if signature == self._signature and now - self._scanned < RESCAN_EVERY:
                return list(self._jobs)
        jobs = pending()
        with self._lock:
            self._jobs, self._scanned, self._signature = jobs, now, signature
            return list(jobs)

    def _changed(self) -> None:
        """Read the stores again at the next look: what is next has changed."""
        self._looked = self._scanned = float('-inf')

    def _expire_leases(self) -> None:
        now = self.clock()
        for lease, (job, until) in list(self._leases.items()):
            if until <= now:
                del self._leases[lease]
                self._failed(job, 'The desktop app sent no capture in time')

    def _ready(self, job: Job, now: float) -> bool:
        if any(held.key == job.key for held, _ in self._leases.values()):
            return False
        count, after = self._failures.get(job.key, (0, float('-inf')))
        if count >= ATTEMPTS or now < after:
            return False
        return time.time() - job.at >= GRACE

    def _failed(self, job: Job, reason: str) -> None:
        count = self._failures.get(job.key, (0, 0.0))[0] + 1
        wait = RETRY_AFTER[count - 1] if count <= len(RETRY_AFTER) else float('inf')
        self._failures[job.key] = (count, self.clock() + wait)
        final = ' for good' if count >= ATTEMPTS else f'; trying again in {wait:g} s'
        log.warning('No thumbnail for %s v%s (%s)%s: %s', job.artifact, job.number, job.workspace, final, reason)

    def _needs_browser(self, job: Job) -> bool:
        return job.kind != 'image' or job.key in self._capture_only

    def browser(self) -> str | None:
        """The browser to render with now: none while the origin does not
        serve or after browser failures in a row."""
        now = self.clock()
        with self._lock:
            if now - self._browser_checked >= BROWSER_RECHECK:
                self._browser, self._browser_checked = browser_setting(), now
            if now < self._browser_paused_until or origin.base_url() is None:
                return None
            return self._browser[0]

    def status(self) -> dict:
        """What renders thumbnails here and how many wait, for the dashboard
        and ``imprint doctor``."""
        browser = self.browser()
        jobs = self._scan()
        with self._lock:
            waiting = len(jobs)
            failed = sum(1 for count, _ in self._failures.values() if count >= ATTEMPTS)
            reason = self._browser[1]
            if self._browser[0] and browser is None:
                reason = ('The Artifact origin does not serve' if origin.base_url() is None
                          else f'{self._browser[0]} failed {BROWSER_FAILURES} times in a row: the desktop app '
                               f'renders thumbnails for a while')
        return {'renderer': 'browser' if browser else 'desktop', 'detail': reason, 'waiting': waiting,
                'given_up': failed, 'rendered': self.rendered}

    # Doing one

    def step(self) -> bool:
        """Render the next Version this process can do itself; whether there
        was one."""
        jobs = self._scan()
        browser = None
        now = self.clock()
        for job in jobs:
            with self._lock:
                if not self._ready(job, now):
                    continue
                needs_browser = self._needs_browser(job)
            if needs_browser:
                browser = browser or self.browser()
                if browser is None or job.url() is None:
                    continue  # left for the desktop app
            self._render(job, browser if needs_browser else None)
            return True
        return False

    def _render(self, job: Job, browser: str | None) -> None:
        if not self._still_wanted(job):  # a thumbnail arrived, or the Artifact went, since the last look
            with self._lock:
                self._changed()
            return
        try:
            if browser is None:
                try:
                    png = scale(get_file(job.workspace, job.entry_sha))
                except ValueError as error:
                    log.info('%s v%s is captured instead: %s', job.artifact, job.number, error)
                    with self._lock:
                        self._capture_only.add(job.key)
                    return
            else:
                url = job.url()
                if url is None:
                    return
                try:
                    png = scale(capture(browser, url, cancel=self.stopping), CAPTURE_FORMATS)
                except Stopped:
                    return
                except (CaptureFailed, ValueError) as error:
                    with self._lock:
                        self._browser_failures += 1
                        if self._browser_failures >= BROWSER_FAILURES:
                            self._browser_paused_until = self.clock() + BROWSER_PAUSE
                            self._browser_failures = 0
                        self._failed(job, str(error))
                    return
                with self._lock:
                    self._browser_failures = 0
            self._store(job, png)
        except LookupError:
            pass  # deleted, or its files went, meanwhile
        except Exception as error:  # noqa: BLE001 - one Version never stops the others
            log.warning('%s v%s got no thumbnail', job.artifact, job.number, exc_info=True)
            with self._lock:
                self._failed(job, f'{type(error).__name__}: {error}')
        with self._lock:
            self._changed()

    def _still_wanted(self, job: Job) -> bool:
        """Whether the Version still has no thumbnail and its Artifact still exists."""
        try:
            with reading(job.workspace) as conn:
                state = state_of(conn, uid_of(conn, job.artifact))
        except (LookupError, ValueError, TypeError):
            return False
        version = next((v for v in state['versions'] if v['id'] == job.version), None)
        return version is not None and not version['thumbnail'] and not version['pruned']

    def _store(self, job: Job, png: bytes) -> None:
        if not self._still_wanted(job):
            return  # an agent's or another device's thumbnail came first
        set_thumbnail(job.artifact, job.version, png, actor=SYSTEM, workspace=job.workspace)
        self.rendered += 1

    # The desktop app

    def claim(self) -> dict:
        """The next Version for the desktop app to capture, held for it for
        ``LEASE`` seconds, and when to ask again. None while this server
        renders with a browser of its own."""
        if self.browser() is not None:
            return {'job': None, 'next_poll': DESKTOP_IDLE_POLL}
        jobs = self._scan()
        now = self.clock()
        with self._lock:
            self._expire_leases()
            for job in jobs:
                if not self._ready(job, now) or not self._needs_browser(job):
                    continue
                url = job.url()
                if url is None:
                    break  # the origin does not serve: nothing can be captured
                lease = secrets.token_urlsafe(16)
                self._leases[lease] = (job, now + LEASE)
                return {'job': {'lease': lease, 'url': url, 'width': VIEWPORT[0], 'height': VIEWPORT[1],
                                'settle_ms': SETTLE_MS, 'time_limit': TIME_LIMIT,
                                'artifact': job.artifact, 'version': job.version, 'workspace': job.workspace},
                        'next_poll': 0}
        return {'job': None, 'next_poll': DESKTOP_POLL}

    def _take(self, lease: str) -> Job:
        with self._lock:
            self._expire_leases()
            held = self._leases.pop(lease, None)
        if held is None:
            raise LookupError('No Version is held under this lease: it was delivered, or its time ran out')
        return held[0]

    def deliver(self, lease: str, data: bytes) -> dict:
        """Store the desktop app's capture of a Version it claimed."""
        job = self._take(lease)
        try:
            png = scale(data, CAPTURE_FORMATS)
        except ValueError as error:
            with self._lock:
                self._failed(job, f'The desktop app sent no usable capture: {error}')
            raise
        self._store(job, png)
        with self._lock:
            self._changed()
        return {'artifact': job.artifact, 'version': job.version, 'workspace': job.workspace}

    def fail(self, lease: str, reason: str) -> None:
        """The desktop app could not capture a Version it claimed."""
        job = self._take(lease)
        with self._lock:
            self._failed(job, f'The desktop app could not capture it: {reason[:300] or "no reason given"}')


RENDERER = Renderer()
_worker: dict = {'thread': None}


def _lower_thread_priority() -> None:
    """On Linux a thread has a nice value of its own: this one runs below
    the requests the dashboard answers. Its browsers run niced (Windows:
    below normal) wherever they run."""
    if sys.platform.startswith('linux'):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        except OSError:
            pass


def _run(stop: threading.Event) -> None:
    _lower_thread_priority()
    while not stop.is_set():
        try:
            busy = RENDERER.step()
        except Exception:  # noqa: BLE001 - the worker outlives one Version's surprise
            log.exception('Rendering an Artifact thumbnail failed')
            busy = False
        stop.wait(REST if busy else SCAN_EVERY)


def start() -> None:
    """Render thumbnails in a background thread of this process until ``stop``."""
    if _worker['thread'] is not None:
        return
    RENDERER.stopping.clear()
    thread = threading.Thread(target=_run, args=(RENDERER.stopping,), name='imprint-artifact-thumbnails',
                              daemon=True)
    _worker['thread'] = thread
    thread.start()


def stop(timeout: float = 10.0) -> None:
    """Stop the worker: a browser that renders is killed, and the thread
    is waited for up to ``timeout`` seconds."""
    thread = _worker['thread']
    if thread is None:
        return
    RENDERER.stopping.set()
    thread.join(timeout)
    _worker['thread'] = None
