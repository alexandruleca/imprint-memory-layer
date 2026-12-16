"""Thumbnails of Artifact Versions (ADR 0409): which Versions get one and in
what order, images scaled with Pillow, pages captured by a real headless
browser from the Artifact origin and killed after a time limit, failures
that wait and then stop, and the desktop app's claim and delivery."""

import contextlib
import io
import json
import os
import http.server
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from imprint import artifacts, browsers
from imprint.artifacts import origin, state as artifact_state, store, thumbnails

from dashboard_client import dashboard_client
from test_artifacts import AGENT, ArtifactsTestCase


def png(size, colour=(200, 30, 30), mode='RGB') -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, 'PNG')
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def test_browser() -> str | None:
    """A Chromium to render with: IMPRINT_TEST_CHROME, an installed Chrome or
    Edge, else one Playwright keeps."""
    named = os.environ.get('IMPRINT_TEST_CHROME')
    if named:
        return named
    found = browsers.find(headless=True)
    if found:
        return found
    cache = Path(os.environ.get('PLAYWRIGHT_BROWSERS_PATH') or Path.home() / '.cache' / 'ms-playwright')
    for pattern in ('chromium-*/chrome-linux*/chrome', 'chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell',
                    'chromium-*/chrome-mac*/*.app/Contents/MacOS/*', 'chromium-*/chrome-win*/chrome.exe'):
        matches = sorted(cache.glob(pattern), reverse=True)
        if matches:
            return str(matches[0])
    return None


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ThumbnailTestCase(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        for patcher in (patch.object(thumbnails, 'GRACE', 0),):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.project = self.data / 'project'
        self.project.mkdir()

    def image(self, name='shot.png', data=None, **overrides):
        (self.project / name).write_bytes(data or png((2000, 500)))
        return self.make(title='Screenshot', files={}, paths={name: str(self.project / name)},
                         roots=[os.path.realpath(self.project)], **overrides)

    def thumbnail(self, state, version=None) -> Image.Image:
        found = artifacts.version_of(artifacts.get(state['id']), version)
        self.assertTrue(found['thumbnail'], 'no thumbnail')
        return opened(store.get_file('default', found['thumbnail']))


class PendingTests(ThumbnailTestCase):
    def test_latest_versions_come_first_newest_first_then_earlier_ones(self):
        first = self.make(title='First')
        second = artifacts.publish(first['id'], base=first['latest'], files={'style.css': 'h1{}'}, note='Plain',
                                   actor=AGENT)
        other = self.make(title='Other', workspace='work')
        jobs = thumbnails.pending()
        self.assertEqual([(job.workspace, job.artifact, job.number, job.latest) for job in jobs],
                         [('work', other['id'], 1, True), ('default', first['id'], 2, True),
                          ('default', first['id'], 1, False)])
        self.assertEqual(jobs[1].version, second['latest'])

    def test_versions_published_within_one_millisecond_keep_the_order_they_were_published_in(self):
        # Both stamps share their milliseconds; only the clock's counter
        # tells them apart, and the newer one still comes first.
        with patch('imprint.event_clock.time.time', return_value=1_800_000_000.0):
            names = [self.make(title=f'Same moment {n}')['id'] for n in range(6)]
        jobs = thumbnails.pending()
        self.assertEqual(len({job.at for job in jobs}), 1)
        self.assertEqual([job.artifact for job in jobs], names[::-1])

    def test_versions_with_a_thumbnail_pruned_or_deleted_or_without_their_files_are_left(self):
        done = self.make(title='Done')
        artifacts.set_thumbnail(done['id'], done['latest'], png((640, 400)), actor=AGENT)
        gone = self.make(title='Gone')
        artifacts.delete(gone['id'])
        waiting = self.make(title='Files on their way', files={'index.html': '<p>Unique</p>'})
        store.file_path('default', waiting['versions'][0]['files'][0]['sha256']).unlink()
        with patch.object(artifact_state, 'KEEP_VERSIONS', 1):
            long = self.make(title='Long')
            long = artifacts.publish(long['id'], base=long['latest'], files={'style.css': 'h2{}'}, note='Two',
                                     actor=AGENT)
        self.assertTrue(long['versions'][0]['pruned'])
        self.assertEqual([(job.artifact, job.number) for job in thumbnails.pending()], [(long['id'], 2)])


class ScaleTests(unittest.TestCase):
    def test_a_capture_becomes_640_by_400(self):
        scaled = opened(thumbnails.scale(png((1280, 800))))
        self.assertEqual((scaled.size, scaled.mode), ((640, 400), 'RGB'))
        self.assertEqual(scaled.getpixel((320, 200)), (200, 30, 30))
        retina = opened(thumbnails.scale(png((2560, 1600))))
        self.assertEqual(retina.size, (640, 400))

    def test_other_shapes_are_contained_and_centred_on_transparency_and_never_enlarged(self):
        wide = opened(thumbnails.scale(png((2000, 500))))
        self.assertEqual((wide.size, wide.mode), ((640, 400), 'RGBA'))
        self.assertEqual(wide.getpixel((320, 200)), (200, 30, 30, 255))
        self.assertEqual(wide.getpixel((320, 10))[3], 0)  # above the picture
        small = opened(thumbnails.scale(png((100, 50))))
        self.assertEqual(small.size, (640, 400))
        self.assertEqual(small.getbbox(), (270, 175, 370, 225))

    def test_what_is_not_an_image_is_refused(self):
        for data in (b'not an image', b'\x89PNG\r\n\x1a\n' + b'\0' * 64):
            with self.subTest(data=data[:12]), self.assertRaisesRegex(ValueError, 'Not an image'):
                thumbnails.scale(data)
        with patch.object(thumbnails, 'MAX_PIXELS', 1000), self.assertRaisesRegex(ValueError, 'too large'):
            thumbnails.scale(png((100, 50)))

    def test_only_the_formats_an_image_artifact_may_be_are_opened(self):
        # Bytes named .png that EPS's plugin claims would reach Ghostscript.
        eps = b'%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 50\nshowpage\n'
        with patch('PIL.EpsImagePlugin.EpsImageFile.load', side_effect=AssertionError('EPS was opened')), \
                self.assertRaisesRegex(ValueError, 'Not an image'):
            thumbnails.scale(eps)
        bmp = io.BytesIO()
        Image.new('RGB', (100, 50)).save(bmp, 'BMP')
        with self.assertRaisesRegex(ValueError, 'Not an image'):
            thumbnails.scale(bmp.getvalue())
        jpeg = io.BytesIO()
        Image.new('RGB', (1280, 800), (200, 30, 30)).save(jpeg, 'JPEG')
        self.assertEqual(opened(thumbnails.scale(jpeg.getvalue())).size, (640, 400))
        with self.assertRaisesRegex(ValueError, 'Not an image'):  # a capture is a PNG or nothing
            thumbnails.scale(jpeg.getvalue(), thumbnails.CAPTURE_FORMATS)

    def test_a_turned_photo_is_shrunk_first_and_still_fills_its_height(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # stored on its side: turn it upright
        photo = io.BytesIO()
        Image.new('RGB', (3200, 1600), (200, 30, 30)).save(photo, 'JPEG', exif=exif)
        scaled = opened(thumbnails.scale(photo.getvalue()))
        self.assertEqual(scaled.size, (640, 400))
        self.assertEqual(scaled.getbbox(), (220, 0, 420, 400))


class RendererTests(ThumbnailTestCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.renderer = thumbnails.Renderer(clock=self.clock)
        self.serving = patch.object(origin, 'base_url', return_value=f'http://127.0.0.1:8421/{origin.TOKEN}/')
        self.serving.start()
        self.addCleanup(self.serving.stop)

    def use_browser(self, path='/opt/chrome'):
        found = patch.object(thumbnails, 'browser_setting', return_value=(path, f'Headless {path}'))
        found.start()
        self.addCleanup(found.stop)

    def test_an_image_is_scaled_without_a_browser_and_stored_as_imprints(self):
        self.use_browser(None)
        state = self.image()
        with patch.object(thumbnails, 'capture', side_effect=AssertionError('no browser for an image')):
            self.assertTrue(self.renderer.step())
        thumb = self.thumbnail(state)
        self.assertEqual(thumb.size, (640, 400))
        with contextlib.closing(store._open(self.data / 'artifacts.sqlite3')) as db:
            events = [e for e in store.events(db, state['uid']) if e['kind'] == 'thumbnail']
        self.assertEqual([e['actor'] for e in events], ['system'])
        self.assertFalse(self.renderer.step())  # nothing else waits

    def test_pages_are_captured_through_the_origin_documents_through_their_viewer(self):
        self.use_browser()
        page = self.make(title='Page')
        document = self.make(title='Notes', files={'notes.md': '# Notes'})
        seen = []

        def shoot(browser, url, **_):
            seen.append((browser, url))
            return png((1280, 800))
        with patch.object(thumbnails, 'capture', side_effect=shoot):
            while self.renderer.step():
                pass
        base = f'http://127.0.0.1:8421/{origin.TOKEN}/default'
        self.assertEqual(seen, [('/opt/chrome', f'{base}/{document["id"]}/{document["latest"]}/notes.md?view'),
                                ('/opt/chrome', f'{base}/{page["id"]}/{page["latest"]}/index.html')])
        self.assertEqual(self.thumbnail(page).size, (640, 400))

    def test_an_unexpected_error_is_that_version_s_failure_and_the_others_go_on(self):
        self.use_browser(None)
        older = self.image(name='older.png', data=png((800, 500), (20, 160, 60)))
        poisoned = self.image(name='newer.png', data=png((800, 500), (0, 0, 255)))
        real = thumbnails.scale

        def scale(data, *args):
            if opened(data).getpixel((0, 0)) == (0, 0, 255):
                raise subprocess.CalledProcessError(1, 'gs')
            return real(data, *args)
        with patch.object(thumbnails, 'scale', side_effect=scale), self.assertLogs(thumbnails.log, 'WARNING'):
            self.assertTrue(self.renderer.step())
            self.assertTrue(self.renderer.step())
            self.assertFalse(self.renderer.step())  # the failed one waits its minute
        self.assertEqual(self.thumbnail(older).size, (640, 400))
        self.assertFalse(artifacts.version_of(artifacts.get(poisoned['id']), None)['thumbnail'])
        self.assertEqual([count for count, _ in self.renderer._failures.values()], [1])

    def test_an_image_pillow_cannot_read_is_captured_instead(self):
        self.use_browser()
        state = self.image(name='odd.png', data=png((10, 10))[:40])
        with patch.object(thumbnails, 'capture', return_value=png((1280, 800))) as shoot:
            while self.renderer.step():
                pass
        self.assertIn('?view', shoot.call_args.args[1])
        self.assertEqual(self.thumbnail(state).size, (640, 400))

    def test_a_failing_version_waits_longer_each_time_and_is_left_after_its_third_failure(self):
        self.use_browser()
        state = self.make()
        failing = patch.object(thumbnails, 'capture', side_effect=thumbnails.CaptureFailed('blank'))
        with failing as shoot:
            self.assertTrue(self.renderer.step())
            self.assertFalse(self.renderer.step())  # waits a minute
            self.clock.now += 60
            self.assertTrue(self.renderer.step())
            self.clock.now += 599
            self.assertFalse(self.renderer.step())  # then ten
            self.clock.now += 1
            self.assertTrue(self.renderer.step())
            self.clock.now += 10 ** 7
            self.assertFalse(self.renderer.step())  # then never again in this process
        self.assertEqual(shoot.call_count, 3)
        self.assertFalse(artifacts.version_of(artifacts.get(state['id']), None)['thumbnail'])
        self.assertEqual(self.renderer.status()['given_up'], 1)
        with patch.object(thumbnails, 'capture', return_value=png((1280, 800))):
            self.assertTrue(thumbnails.Renderer(clock=self.clock).step())  # a new process tries again

    def test_a_browser_failing_three_times_in_a_row_leaves_versions_to_the_desktop_app_for_a_while(self):
        self.use_browser()
        for number in range(4):
            self.make(title=f'Page {number}')
        with patch.object(thumbnails, 'capture', side_effect=thumbnails.CaptureFailed('crashed')) as shoot:
            while self.renderer.step():
                pass
        self.assertEqual(shoot.call_count, 3)
        self.assertEqual(self.renderer.status()['renderer'], 'desktop')
        self.assertIsNotNone(self.renderer.claim()['job'])
        self.clock.now += thumbnails.BROWSER_PAUSE
        self.assertEqual(self.renderer.status()['renderer'], 'browser')

    def test_a_thumbnail_that_lands_first_is_kept(self):
        self.use_browser()
        state = self.make()

        def agent_first(browser, url, **_):
            artifacts.set_thumbnail(state['id'], state['latest'], png((640, 400), (0, 0, 255)), actor=AGENT)
            return png((1280, 800))
        with patch.object(thumbnails, 'capture', side_effect=agent_first):
            self.assertTrue(self.renderer.step())
        self.assertEqual(self.thumbnail(state).getpixel((1, 1)), (0, 0, 255))
        with store.reading('default') as conn:
            kinds = [e['kind'] for e in store.events(conn, state['uid'])]
        self.assertEqual(kinds.count('thumbnail'), 1)

    def test_a_version_just_published_waits_for_its_agents_own_thumbnail(self):
        self.use_browser()
        self.make()
        with patch.object(thumbnails, 'GRACE', 3600), patch.object(thumbnails, 'capture') as shoot:
            self.assertFalse(self.renderer.step())
        shoot.assert_not_called()

    def test_the_stores_are_read_again_only_when_they_changed_or_a_minute_passed(self):
        self.use_browser(None)
        self.make()  # a page: left for the desktop app, so it stays pending here
        with patch.object(thumbnails, 'pending', wraps=thumbnails.pending) as read:
            self.assertFalse(self.renderer.step())
            self.clock.now += thumbnails.SCAN_EVERY
            self.assertFalse(self.renderer.step())
            self.assertEqual(read.call_count, 1)  # unchanged: not read again
            picture = self.image()
            self.clock.now += thumbnails.SCAN_EVERY
            self.assertTrue(self.renderer.step())  # changed: read, and the new image scaled
            self.assertEqual(read.call_count, 2)
            self.assertTrue(artifacts.version_of(artifacts.get(picture['id']), None)['thumbnail'])
            self.assertFalse(self.renderer.step())
            self.assertEqual(read.call_count, 3)  # after its own write
            self.clock.now += thumbnails.RESCAN_EVERY
            self.renderer.step()
            self.assertEqual(read.call_count, 4)  # files a paired device sent arrive outside the store

    def test_nothing_is_captured_while_the_origin_does_not_serve(self):
        self.use_browser()
        self.make()
        with patch.object(origin, 'base_url', return_value=None), patch.object(thumbnails, 'capture') as shoot:
            self.assertFalse(self.renderer.step())
            self.assertEqual(self.renderer.claim()['job'], None)
        shoot.assert_not_called()


class BrowserTests(ThumbnailTestCase):
    def test_headless_candidates_offer_edge_and_never_a_windows_browser_from_wsl(self):
        with patch.object(browsers, '_wsl', return_value=True), patch('os.path.exists', return_value=True):
            linux = browsers.candidates(headless=True, system='Linux')
            app = browsers.candidates(system='Linux')
        self.assertIn('microsoft-edge', linux)
        self.assertFalse([c for c in linux if c.startswith('/mnt/')])
        self.assertTrue(app[0].startswith('/mnt/c/'))  # the dashboard's app window keeps the Windows Chrome
        self.assertTrue(any(c.endswith('msedge.exe') for c in browsers.candidates(headless=True, system='Windows')))
        self.assertTrue(any('Microsoft Edge' in c for c in browsers.candidates(headless=True, system='Darwin')))

    def test_the_setting_finds_names_or_turns_off_the_browser(self):
        chrome = self.project / 'chrome'
        chrome.write_text('')
        cases = {'auto': ('/usr/bin/google-chrome', 'Headless /usr/bin/google-chrome'),
                 'off': (None, 'artifacts.thumbnail_browser is off'),
                 str(chrome): (str(chrome), f'Headless {chrome} (artifacts.thumbnail_browser)'),
                 str(self.project / 'missing'): (None, 'which does not exist')}
        for value, (path, reason) in cases.items():
            with self.subTest(value=value), patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': value}), \
                    patch.object(browsers, 'find', return_value='/usr/bin/google-chrome'):
                found, why = thumbnails.browser_setting()
                self.assertEqual(found, path)
                self.assertIn(reason, why)
        with patch.object(browsers, 'find', return_value=None):
            self.assertEqual(thumbnails.browser_setting()[0], None)
        from imprint import doctor
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': str(self.project / 'missing')}):
            self.assertFalse(doctor._artifact_thumbnails_check()[1])
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': 'off'}):
            self.assertTrue(doctor._artifact_thumbnails_check()[1])


@unittest.skipIf(sys.platform == 'win32', 'POSIX shell scripts stand in for a browser')
class TimeLimitTests(unittest.TestCase):
    def fake_browser(self, folder: Path) -> str:
        script = folder / 'browser'
        script.write_text(f'#!/bin/sh\nsleep 60 &\necho $! > {folder}/child\necho $$ > {folder}/parent\nwait\n')
        script.chmod(0o755)
        return str(script)

    def gone(self, pid_file: Path) -> bool:
        pid = int(pid_file.read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.1)
        return False

    def test_a_browser_that_does_not_finish_is_killed_with_what_it_started(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            began = time.monotonic()
            with self.assertRaisesRegex(thumbnails.CaptureFailed, 'longer than 1 s'):
                thumbnails.capture(self.fake_browser(folder), 'http://127.0.0.1:9/', time_limit=1)
            self.assertLess(time.monotonic() - began, 10)
            self.assertTrue(self.gone(folder / 'parent'))
            self.assertTrue(self.gone(folder / 'child'))

    def test_stopping_the_worker_kills_the_browser_it_waits_for(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            cancel = threading.Event()
            threading.Timer(0.5, cancel.set).start()
            with self.assertRaises(thumbnails.Stopped):
                thumbnails.capture(self.fake_browser(folder), 'http://127.0.0.1:9/', time_limit=30, cancel=cancel)
            self.assertTrue(self.gone(folder / 'child'))

    def test_a_browser_that_exits_without_a_screenshot_fails_with_its_last_words(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'browser'
            script.write_text('#!/bin/sh\necho "cannot open display" >&2\nexit 3\n')
            script.chmod(0o755)
            with self.assertRaisesRegex(thumbnails.CaptureFailed, 'exited with 3 .*cannot open display'):
                thumbnails.capture(str(script), 'http://127.0.0.1:9/')


@unittest.skipUnless(test_browser(), 'No Chrome, Edge or Chromium to render with')
class RealBrowserTests(ThumbnailTestCase):
    """A real headless Chromium renders Versions served by the real origin."""

    def test_pages_documents_and_images_get_thumbnails_from_a_real_browser(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            free = probe.getsockname()[1]
        with patch.object(origin, 'port', return_value=free):
            self.assertIsNone(origin.start(8420)['error'])
        self.addCleanup(origin.stop)
        page = self.make(title='Red page', files={
            'index.html': '<!DOCTYPE html><link rel="stylesheet" href="style.css"><h1>Plans</h1>'
                          '<script>document.body.dataset.ran = "yes"; document.body.style.background = "rgb(20, 160, 60)"'
                          '</script>',
            'style.css': 'html, body { margin: 0; height: 100%; background: rgb(200, 30, 30); }'})
        document = self.make(title='Notes', files={'notes.md': '# Notes\n\n' + 'Some text. ' * 200})
        picture = self.image()
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': test_browser()}):
            renderer = thumbnails.Renderer()
            for _ in range(5):
                if not renderer.step():
                    break
        self.assertEqual(renderer.status()['given_up'], 0)
        shot = self.thumbnail(page)
        self.assertEqual(shot.size, (640, 400))
        # The script ran inside the page's sandbox, after its own stylesheet loaded.
        self.assertEqual(shot.convert('RGB').getpixel((600, 380)), (20, 160, 60))
        notes = self.thumbnail(document).convert('L')
        self.assertEqual(notes.size, (640, 400))
        low, high = notes.getextrema()
        self.assertLess(low, 100)  # text on a light page
        self.assertGreater(high, 200)
        self.assertEqual(self.thumbnail(picture).size, (640, 400))

    def test_a_canvas_shows_the_screens_of_its_first_page_with_their_scripts_run(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            free = probe.getsockname()[1]
        with patch.object(origin, 'port', return_value=free):
            self.assertIsNone(origin.start(8420)['error'])
        self.addCleanup(origin.stop)
        # Two screens of 600 x 700 fill the still's height: drawn at 1:1, from 24 to 624 and from 656 to 1256.
        placed = [dict(id=name, title=name, page=page, file=f'{name}.html', x=x, y=0, width=600, height=700)
                  for name, page, x in (('left', 'Flow', 0), ('right', 'Flow', 632), ('other', 'Later', 0))]
        paint = '<!DOCTYPE html><body><script>document.body.style.background = "%s"</script>'
        canvas = self.make(title='Flow', kind='canvas', files={
            'board.json': json.dumps({'screens': placed}), 'left.html': paint % 'rgb(20, 160, 60)',
            'right.html': paint % 'rgb(30, 60, 200)', 'other.html': paint % 'rgb(200, 30, 30)'})
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': test_browser()}):
            self.assertTrue(thumbnails.Renderer().step())
        shot = self.thumbnail(canvas).convert('RGB')
        self.assertEqual([shot.getpixel((x, 200)) for x in (160, 480)], [(20, 160, 60), (30, 60, 200)])

    def test_a_page_cannot_send_the_browser_elsewhere_to_be_captured(self):
        hits = []

        class Local(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                body = b'<body style="margin:0;background:rgb(0,0,255)"><h1>Another local service</h1></body>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        local = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Local)
        threading.Thread(target=local.serve_forever, daemon=True).start()
        self.addCleanup(local.server_close)
        self.addCleanup(local.shutdown)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            free = probe.getsockname()[1]
        with patch.object(origin, 'port', return_value=free):
            self.assertIsNone(origin.start(8420)['error'])
        self.addCleanup(origin.stop)
        page = self.make(title='Elsewhere', files={'index.html': (
            '<!DOCTYPE html><body style="background:rgb(200,30,30)"><script>'
            f'location.href = "http://127.0.0.1:{local.server_address[1]}/private";</script></body>')})
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER': test_browser()}):
            thumbnails.Renderer().step()
        self.assertEqual(hits, [])
        found = artifacts.version_of(artifacts.get(page['id']), None)
        if found['thumbnail']:
            shot = opened(store.get_file('default', found['thumbnail'])).convert('RGB')
            self.assertNotIn((0, 0, 255), {colour for _, colour in shot.getcolors(1 << 20)})


class DesktopTests(ThumbnailTestCase):
    """Without a browser here, the desktop app claims each Version, captures
    it and delivers it, as the person."""

    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        self.clock = Clock()
        for patcher in (patch.object(thumbnails, 'RENDERER', thumbnails.Renderer(clock=self.clock)),
                        patch.object(thumbnails, 'browser_setting', return_value=(None, 'No Chrome or Edge')),
                        patch.object(origin, 'base_url', return_value=f'http://127.0.0.1:8421/{origin.TOKEN}/')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_desktop_app_claims_a_version_and_delivers_its_capture(self):
        page = self.make(title='Page')
        document = self.make(title='Notes', files={'notes.md': '# Notes'})
        status = self.client.get('/api/artifacts/thumbnails').json()
        self.assertEqual(status['renderer'], 'desktop')
        first = self.client.post('/api/artifacts/thumbnails/claim').json()['job']
        self.assertEqual((first['artifact'], first['width'], first['height']), (document['id'], 1280, 800))
        self.assertTrue(first['url'].endswith(f'/{document["id"]}/{document["latest"]}/notes.md?view'))
        second = self.client.post('/api/artifacts/thumbnails/claim').json()
        self.assertEqual(second['job']['artifact'], page['id'])  # the first is held for the app
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json(), {'job': None, 'next_poll': 20})
        stored = self.client.post(f'/api/artifacts/thumbnails/{first["lease"]}', content=png((2560, 1600)),
                                  headers={'Content-Type': 'image/png'})
        self.assertEqual(stored.status_code, 200, stored.text)
        self.assertEqual(self.thumbnail(document).size, (640, 400))
        again = self.client.post(f'/api/artifacts/thumbnails/{first["lease"]}', content=png((1280, 800)))
        self.assertEqual(again.status_code, 404)
        self.assertEqual(self.client.get(f'/api/artifacts/{document["id"]}').json()['thumbnail'], True)

    def test_only_the_persons_desktop_app_claims_and_delivers(self):
        self.make()
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.assertEqual(anyone.post('/api/artifacts/thumbnails/claim').status_code, 403)
        lease = self.client.post('/api/artifacts/thumbnails/claim').json()['job']['lease']
        self.assertEqual(anyone.post(f'/api/artifacts/thumbnails/{lease}', content=png((1280, 800))).status_code, 403)
        self.assertEqual(anyone.post(f'/api/artifacts/thumbnails/{lease}/failed', json={}).status_code, 403)
        page = {'Origin': 'null', 'Sec-Fetch-Site': 'cross-site'}  # an Artifact page, even holding the secret
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim', headers=page).status_code, 403)

    def test_a_failed_bad_or_late_capture_counts_as_a_failure(self):
        state = self.make()
        lease = self.client.post('/api/artifacts/thumbnails/claim').json()['job']['lease']
        self.assertEqual(self.client.post(f'/api/artifacts/thumbnails/{lease}/failed',
                                          json={'reason': 'blank page'}).json(), {'ok': True})
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json()['job'], None)  # waits a minute
        self.clock.now += 60
        lease = self.client.post('/api/artifacts/thumbnails/claim').json()['job']['lease']
        bad = self.client.post(f'/api/artifacts/thumbnails/{lease}', content=b'not a picture')
        self.assertEqual(bad.status_code, 400)
        self.clock.now += 600
        self.assertIsNotNone(self.client.post('/api/artifacts/thumbnails/claim').json()['job'])
        self.clock.now += thumbnails.LEASE  # the app never answered
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json()['job'], None)
        self.clock.now += 10 ** 7
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json()['job'], None)  # left for good
        self.assertFalse(artifacts.version_of(artifacts.get(state['id']), None)['thumbnail'])

    def test_with_a_browser_here_the_desktop_app_is_asked_to_wait(self):
        self.make()
        with patch.object(thumbnails, 'browser_setting', return_value=('/opt/chrome', 'Headless /opt/chrome')):
            thumbnails.RENDERER._browser_checked = float('-inf')
            self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json(),
                             {'job': None, 'next_poll': thumbnails.DESKTOP_IDLE_POLL})

    def test_images_are_left_to_pillow_not_the_desktop_app(self):
        self.image()
        self.assertEqual(self.client.post('/api/artifacts/thumbnails/claim').json()['job'], None)


class WorkerTests(unittest.TestCase):
    def test_the_worker_runs_in_the_background_until_it_is_stopped(self):
        steps = threading.Event()
        with patch.object(thumbnails, 'RENDERER', thumbnails.Renderer()) as renderer, \
                patch.object(renderer, 'step', side_effect=lambda: steps.set() or False):
            thumbnails.start()
            thread = thumbnails._worker['thread']
            self.assertTrue(steps.wait(10))
            thumbnails.start()  # a second start changes nothing
            self.assertIs(thumbnails._worker['thread'], thread)
            thumbnails.stop()
            self.assertFalse(thread.is_alive())
            self.assertIsNone(thumbnails._worker['thread'])

    def test_the_dashboard_server_starts_and_stops_the_worker_with_the_origin(self):
        import inspect
        from imprint.api import DashboardServer
        self.assertIn('thumbnails.start()', inspect.getsource(DashboardServer.startup))
        self.assertIn('thumbnails.stop', inspect.getsource(DashboardServer.shutdown))


if __name__ == '__main__':
    unittest.main()
