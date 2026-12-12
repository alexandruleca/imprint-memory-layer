"""Public links end to end (ADR 0412): the relay built from this checkout
forwards a visitor's request to this device's share provider, which the
dashboard server runs, and the visitor's bundle opens with the key from the
link's fragment. Needs Go to build the relay, as CI has; skipped without it
unless IMPRINT_TEST_RELAY names a built `imprint` binary."""

from __future__ import annotations

import asyncio
import http.client
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from imprint import artifacts
from imprint.artifacts import bundle, links, share_provider

from test_artifacts import AGENT, DESCRIPTION
from test_artifacts_share_provider import ProviderTestCase

ROOT = Path(__file__).resolve().parents[1]
GO = shutil.which('go')
GIVEN = os.environ.get('IMPRINT_TEST_RELAY')


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


@unittest.skipUnless(GO or GIVEN, 'building the relay needs Go')
class RelayEndToEndTests(ProviderTestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = tempfile.TemporaryDirectory()
        cls.binary = GIVEN or str(Path(cls.built.name) / 'imprint')
        if not GIVEN:
            subprocess.run([GO, 'build', '-o', cls.binary, '.'], cwd=ROOT, check=True, timeout=900,
                           env={**os.environ, 'CGO_ENABLED': '0'})

    @classmethod
    def tearDownClass(cls):
        cls.built.cleanup()

    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.host = f'share.localhost:{self.port}'
        relay = subprocess.Popen([self.binary, 'relay', '--port', str(self.port), '--public-links', self.host],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(relay.wait, 10)
        self.addCleanup(relay.terminate)
        for _ in range(200):
            if self.request('127.0.0.1', '/health')[0] == 200:
                break
            time.sleep(0.05)
        else:
            self.fail('the relay did not start')
        # This device syncs the workspace through that relay.
        pairs = patch('imprint.sync_pairs.pairs',
                      return_value=[{'workspace': 'default', 'relay': f'ws://127.0.0.1:{self.port}'}])
        pairs.start()
        self.addCleanup(pairs.stop)

    def request(self, host: str, path: str) -> tuple[int | None, bytes]:
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request('GET', path, headers={'Host': host})
            response = connection.getresponse()
            return response.status, response.read()
        except OSError:
            return None, b''
        finally:
            connection.close()

    async def visit(self, link: str, want: int) -> bytes:
        """The viewer's request for a link's bundle, until the device
        answers it with ``want``."""
        for _ in range(200):
            status, body = await asyncio.to_thread(self.request, f'{link}.{self.host}', '/bundle')
            if status == want:
                return body
            await asyncio.sleep(0.05)
        self.fail(f'{link} never answered {want} (last {status})')

    def test_a_visitor_opens_the_shared_version_and_a_revoked_link_answers_410(self):
        self.assertEqual(links.share_host('default'), (self.host, ''))
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'})
        created = links.create(state['id'])  # through the host the relay reports
        address = urlsplit(created['url'])
        self.assertEqual((address.scheme, address.netloc), ('http', f'{created["link"]}.{self.host}'))
        key = bundle.unb64(address.fragment)

        async def scenario():
            manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
            try:
                sealed = await self.visit(created['link'], 200)
                header, contents = bundle.unpack(bundle.open_sealed(sealed, key))
                self.assertEqual((header['entry'], header['number']), ('index.html', 1))
                self.assertEqual(contents, {'index.html': b'<!DOCTYPE html><h1>Plans</h1>', 'style.css': b'h1{}'})
                # The relay serves the viewer on the link's name; the key never reaches it.
                status, page = await asyncio.to_thread(self.request, f'{created["link"]}.{self.host}', '/')
                self.assertEqual(status, 200)
                self.assertNotIn(address.fragment.encode(), page)
                await self.visit('a' * 24, 503)  # no device answers for it
                await asyncio.to_thread(links.revoke, state['id'], created['link'])
                await self.visit(created['link'], 410)
                for _ in range(100):
                    if (await asyncio.to_thread(artifacts.get, state['id']))['links'][0]['views']:
                        break
                    await asyncio.sleep(0.05)
                self.assertGreaterEqual(artifacts.get(state['id'])['links'][0]['views'], 1)
            finally:
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)

        self.run_async(scenario())
