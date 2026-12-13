"""Presentations end to end (ADR 0418): this device presents a Public link
through the relay built from this checkout, and raw visitor WebSockets on
the link's name open the pieces they receive with the Python opener. Needs
Go to build the relay, as CI has; skipped without it unless
IMPRINT_TEST_RELAY names a built `imprint` binary."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import unittest
from urllib.parse import urlsplit

from websockets.asyncio.client import connect as ws_connect

from imprint import artifacts
from imprint.artifacts import bundle, links, present_seal as P, presentations, share_provider

from test_artifacts import AGENT, DESCRIPTION
from test_artifacts_share_relay import GIVEN, GO, NO_RELAY, RelayCase

PRESENT = '/.imprint/present'


class Visitor:
    """A visitor's WebSocket at /.imprint/present on a link's name, reached
    through one relay port, that opens what it receives."""

    def __init__(self, ws, key: bytes, link: str, number: int):
        self.ws, self.key, self.link, self.number = ws, key, link, number

    @classmethod
    async def follow(cls, port: int, share_host: str, link: str, key: bytes) -> 'Visitor':
        """Connect, and take the relay's welcome, which comes first with this
        connection's number (ADR 0425)."""
        sock = socket.create_connection(('127.0.0.1', port))
        ws = await ws_connect(f'ws://{link}.{share_host}{PRESENT}', sock=sock, max_size=None, compression=None)
        welcome = json.loads(await asyncio.wait_for(ws.recv(), 20))
        assert welcome['type'] == 'welcome' and 1 <= welcome['id'] <= 2**31 - 1, welcome
        return cls(ws, P.present_key(key), link, welcome['id'])

    async def next(self) -> dict:
        return json.loads(await asyncio.wait_for(self.ws.recv(), 20))

    async def state(self) -> bool:
        message = await self.next()
        assert message['type'] == 'state', message
        return message['presenting']

    async def batch(self) -> tuple[bool, int, dict]:
        """The next batch: whether it is a key batch, its first counter and
        the dashboard's events, opened from its pieces. A key batch ends with
        everyone present and every pointer shown (ADR 0425): nobody here,
        since these visitors say no hello."""
        pieces, key = [], None
        while True:
            message = await self.next()
            assert message['type'] == 'frame', message
            if key is None:
                key = message['key']
            else:
                assert not message['key'], message
            pieces.append(message['data'])
            if not message['more']:
                _, counter, batch = P.open_batch(self.key, self.link, pieces)
                if key:
                    *events, roster, shown = batch['events']
                    assert (roster['k'], roster['visitors'], shown['k'], shown['p']) == ('presence', [], 'pointers', []), \
                        (roster, shown)
                    batch = {**batch, 'events': events}
                return key, counter, batch

    async def end(self) -> str:
        message = await self.next()
        assert message['type'] == 'end', message
        assert await self.state() is False
        return message['reason']


async def announced(link: str) -> None:
    for _ in range(400):
        if share_provider.announcing(link) is not None:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f'no share connection announced {link}')


class Dashboard:
    """The dashboard's reading of a Presentation's events."""

    def __init__(self, artifact: str, link: str):
        _, self.queue = presentations.listen(artifact, link)
        self.counts: list[int] = []

    async def next(self, kind: str) -> dict:
        """The next event of ``kind``, noting the visitors' counts on the way."""
        while True:
            event = await asyncio.wait_for(self.queue.get(), 20)
            if event['type'] == kind:
                return event
            assert event['type'] == 'visitors', event
            self.counts.append(event['count'])


async def present_to_visitors(case, artifact: str, link: str, key: bytes, ports: list[int], share_host: str) -> None:
    """Present ``link`` to a visitor on ports[0] from the start and one on
    ports[-1] who joins later, as the dashboard would, and check what each
    opens."""
    first = await Visitor.follow(ports[0], share_host, link, key)
    case.assertFalse(await first.state())
    session = await presentations.start(artifact, link)
    dashboard = Dashboard(artifact, link)
    case.assertTrue(await first.state())
    meta = [{'k': 'meta', 'name': 'Alex', 'version': 'v-1', 'base': 'https://version.imprint.invalid/'},
            {'k': 'rr', 'e': {'type': 4, 'data': {'width': 1280, 'height': 800}, 'timestamp': 1}}]
    await presentations.post(artifact, link, True, meta)
    case.assertEqual(await first.batch(), (True, 0, {'events': meta}))

    # A visitor joins: the device is asked for a key batch, a large one in
    # several pieces, from which the newcomer follows.
    late = await Visitor.follow(ports[-1], share_host, link, key)
    case.assertTrue(await late.state())
    await dashboard.next('snapshot')
    large = meta + [{'k': 'rr', 'e': base64.b64encode(os.urandom(900 * 1024)).decode()}]
    await presentations.post(artifact, link, True, large)
    counter = 1
    for visitor in (first, late):
        is_key, at, batch = await visitor.batch()
        case.assertEqual((is_key, at, batch), (True, counter, {'events': large}))
    counter += 2  # 900 KiB of random text deflates to two pieces
    chapter = [{'k': 'chapter', 'title': 'Pricing', 't': 2}]
    await presentations.post(artifact, link, False, chapter)
    for visitor in (first, late):
        case.assertEqual(await visitor.batch(), (False, counter, {'events': chapter}))

    presentations.stop(artifact, link)
    for visitor in (first, late):
        case.assertEqual(await visitor.end(), 'stopped')
        await visitor.ws.close()
    case.assertEqual(await dashboard.next('end'), {'type': 'end', 'reason': 'stopped'})
    case.assertIn(2, dashboard.counts)  # both visitors were counted
    case.assertEqual(len(session), 16)


@unittest.skipUnless(GO or GIVEN, NO_RELAY)
class PresentRelayEndToEndTests(RelayCase):
    def access(self) -> list[str]:
        return ['--public-links-open']

    def test_visitors_open_a_presentation_the_device_sends_through_the_relay(self):
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>'})
        created = links.create(state['id'])
        key = bundle.unb64(urlsplit(created['url']).fragment)
        self.addCleanup(presentations._presentations.clear)

        async def scenario():
            manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
            try:
                await announced(created['link'])
                await present_to_visitors(self, state['id'], created['link'], key, [self.port], self.host)
                # Revoked while presented: the device withdraws the link and
                # the relay tells the visitor the link ended.
                visitor = await Visitor.follow(self.port, self.host, created['link'], key)
                self.assertFalse(await visitor.state())
                await presentations.start(state['id'], created['link'])
                dashboard = Dashboard(state['id'], created['link'])
                self.assertTrue(await visitor.state())
                await asyncio.to_thread(links.revoke, state['id'], created['link'])
                self.assertEqual(await visitor.end(), 'link-ended')
                self.assertEqual(await dashboard.next('end'), {'type': 'end', 'reason': 'link-ended'})
            finally:
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)

        self.run_async(scenario())


if __name__ == '__main__':
    unittest.main()
