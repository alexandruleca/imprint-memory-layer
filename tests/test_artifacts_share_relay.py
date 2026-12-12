"""Public links end to end (ADR 0412): the relay built from this checkout
forwards a visitor's request to this device's share provider, which the
dashboard server runs, and the visitor's bundle opens with the key from the
link's fragment; a relay with a tokens file serves only devices holding a
token it lists (ADR 0413). Needs Go to build the relay, as CI has; skipped
without it unless IMPRINT_TEST_RELAY names a built `imprint` binary."""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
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

from imprint import artifacts, config_schema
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


_built: tempfile.TemporaryDirectory | None = None


def relay_binary() -> str:
    """The relay built from this checkout, once for the module."""
    global _built
    if GIVEN:
        return GIVEN
    if _built is None:
        _built = tempfile.TemporaryDirectory()
        subprocess.run([GO, 'build', '-o', str(Path(_built.name) / 'imprint'), '.'], cwd=ROOT, check=True,
                       timeout=900, env={**os.environ, 'CGO_ENABLED': '0'})
    return str(Path(_built.name) / 'imprint')


def tearDownModule():
    if _built is not None:
        _built.cleanup()


class RelayCase(ProviderTestCase):
    """The relay built from this checkout, on a port of its own, and this
    device syncing the default workspace through it."""

    def setUp(self):
        super().setUp()
        self.binary = relay_binary()
        self.port = free_port()
        self.host = f'share.localhost:{self.port}'
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.relay_log = self.folder / 'relay.log'
        with self.relay_log.open('wb') as log:
            relay = subprocess.Popen([self.binary, 'relay', '--port', str(self.port), '--public-links', self.host,
                                      *self.access()], stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(relay.wait, 10)
        self.addCleanup(relay.terminate)
        for _ in range(200):
            if self.request('127.0.0.1', '/health')[0] == 200:
                break
            time.sleep(0.05)
        else:
            self.fail(f'the relay did not start: {self.relay_log.read_text()}')
        # This device syncs the workspace through that relay.
        pairs = patch('imprint.sync_pairs.pairs',
                      return_value=[{'workspace': 'default', 'relay': f'ws://127.0.0.1:{self.port}'}])
        pairs.start()
        self.addCleanup(pairs.stop)

    def access(self) -> list[str]:
        raise NotImplementedError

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



@unittest.skipUnless(GO or GIVEN, 'building the relay needs Go')
class RelayEndToEndTests(RelayCase):
    def access(self) -> list[str]:
        return ['--public-links-open']

    def test_a_visitor_opens_the_shared_version_and_a_revoked_link_answers_410(self):
        self.assertEqual(json.loads(self.request('127.0.0.1', '/health')[1])['public_links_access'], 'open')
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


TOKEN = 'q5Yv3Jx2mWnR8sKdT0bLhPzA7uEgC1oFiN4yVwX6eQ9'
WRONG = 'Zk8_Ue2-Wq5Lr1Xc9Vb3Nm7Ah0Sd4Fg6Jh2Kl8Pt1Qy'
BOB = 'M3n_B7v-C1x5Z9a2S6d0F4g8H3j7K1l5Q9w2E6r0Ty4'


@unittest.skipUnless(GO or GIVEN, 'building the relay needs Go')
class TokenRelayEndToEndTests(RelayCase):
    """ADR 0413: the relay started with a tokens file."""

    def access(self) -> list[str]:
        self.tokens = self.folder / 'share-tokens'
        self.tokens.write_text(f'# who may share\nalice {TOKEN}\n')
        return ['--public-links-tokens', str(self.tokens)]

    async def answering(self, created: dict, want: int) -> None:
        """Run the dashboard's share provider until a visitor of the link
        gets ``want``."""
        manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
        try:
            await self.visit(created['link'], want)
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)

    def test_only_a_device_with_a_listed_token_answers_and_share_says_why(self):
        self.assertEqual(json.loads(self.request('127.0.0.1', '/health')[1])['public_links_access'], 'token')
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>'})
        with self.assertLogs(level='DEBUG') as logs:
            logging.getLogger('imprint').debug('captured')
            # No token: Share says how to set one, and no device answers.
            self.assertEqual(links.share_host('default'), (None, links.TOKEN_MISSING))
            with self.assertRaises(links.Unavailable):
                links.create(state['id'])
            created = links.create(state['id'], host=self.host)  # as made on a device that had the token
            key = bundle.unb64(urlsplit(created['url']).fragment)
            self.run_async(self.answering(created, 503))

            # A token the relay does not list: refused when Share asks, and by the provider's connection.
            config_schema.set_value('share.token', WRONG)
            self.assertEqual(links.share_host('default', fresh=True), (None, links.TOKEN_REFUSED))
            links._verdicts.clear()

            async def refused():
                manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
                try:
                    for _ in range(200):
                        if links._verdict(self.pairs_relay(), WRONG) is False:
                            break
                        await asyncio.sleep(0.05)
                    self.assertIs(links._verdict(self.pairs_relay(), WRONG), False)
                    await self.visit(created['link'], 503)
                finally:
                    manager.cancel()
                    await asyncio.gather(manager, return_exceptions=True)
            self.run_async(refused())
            self.assertEqual(links.share_host('default'), (None, links.TOKEN_REFUSED))

            # The listed token: Share works, and visitors get the page.
            config_schema.set_value('share.token', TOKEN)
            self.assertEqual(links.share_host('default'), (self.host, ''))

            async def withdrawn():
                manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
                try:
                    sealed = await self.visit(created['link'], 200)
                    _, contents = bundle.unpack(bundle.open_sealed(sealed, key))
                    self.assertEqual(contents, {'index.html': b'<!DOCTYPE html><h1>Plans</h1>'})
                    # The operator removes the token: the next upgrade rereads the file, and the
                    # provider's connection is closed.
                    self.tokens.write_text(f'bob {BOB}\n')
                    later = time.time() + 2
                    os.utime(self.tokens, (later, later))
                    self.assertEqual(await asyncio.to_thread(links.share_host, 'default', fresh=True),
                                     (None, links.TOKEN_REFUSED))
                    await self.visit(created['link'], 503)
                finally:
                    manager.cancel()
                    await asyncio.gather(manager, return_exceptions=True)
            self.run_async(withdrawn())
        relay_log = self.relay_log.read_text()
        self.assertIn('closing a connection of alice', relay_log)
        for secret in (TOKEN, WRONG, BOB):
            self.assertNotIn(secret, '\n'.join(logs.output))
            self.assertNotIn(secret, relay_log)

    def pairs_relay(self):
        [relay] = links._relays('default')
        return relay


@unittest.skipUnless(GO or GIVEN, 'building the relay needs Go')
class BlockRelayEndToEndTests(RelayCase):
    """ADR 0414: the relay's operator takes a link down and puts it back."""

    def access(self) -> list[str]:
        self.blocks = self.folder / 'share-block'
        self.blocks.write_text('# taken down\n')
        return ['--public-links-open', '--public-links-block', str(self.blocks)]

    def head(self, link: str) -> tuple[int, str | None]:
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request('GET', '/bundle', headers={'Host': f'{link}.{self.host}'})
            response = connection.getresponse()
            response.read()
            return response.status, response.getheader('Imprint-Share-Ended')
        finally:
            connection.close()

    def test_a_link_taken_down_answers_410_until_its_id_leaves_the_list(self):
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>'})
        created = links.create(state['id'])
        key = bundle.unb64(urlsplit(created['url']).fragment)

        async def scenario():
            manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
            try:
                await self.visit(created['link'], 200)
                self.blocks.write_text(f'# taken down\n{created["link"]}  # reported\n')
                self.assertEqual(await asyncio.to_thread(self.head, created['link']), (410, 'taken-down'))
                # The sharer's device still holds the link as live: it is not told.
                self.assertIsNone((await asyncio.to_thread(artifacts.get, state['id']))['links'][0]['ended'])
                self.blocks.write_text('# taken down\n')
                sealed = await self.visit(created['link'], 200)
                _, contents = bundle.unpack(bundle.open_sealed(sealed, key))
                self.assertEqual(contents, {'index.html': b'<!DOCTYPE html><h1>Plans</h1>'})
            finally:
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)

        self.run_async(scenario())


@unittest.skipUnless(GO or GIVEN, 'building the relay needs Go')
class RelayStartTests(unittest.TestCase):
    def test_public_links_without_an_access_rule_refuse_to_start(self):
        for flags, problem in ((['--public-links', 'share.localhost'], '--public-links needs to know who may share'),
                               (['--public-links', 'share.localhost', '--public-links-tokens', '/nonexistent/tokens'],
                                '--public-links-tokens: open /nonexistent/tokens'),
                               (['--public-links-block', '/nonexistent/block'],
                                '--public-links-block applies only with --public-links'),
                               (['--public-links', 'share.localhost', '--public-links-open',
                                 '--public-links-block', '/nonexistent/block'],
                                '--public-links-block: open /nonexistent/block')):
            with self.subTest(flags=flags):
                ran = subprocess.run([relay_binary(), 'relay', '--port', str(free_port()), *flags],
                                     capture_output=True, text=True, timeout=30)
                self.assertNotEqual(ran.returncode, 0)
                self.assertIn(problem, ran.stdout + ran.stderr)
