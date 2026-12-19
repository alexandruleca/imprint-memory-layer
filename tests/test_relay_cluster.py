"""Several relay instances act as one (ADRs 0415 and 0416), end to end.

Three relay processes built from this checkout run on loopback. They find
each other through IMPRINT_RELAY_TEST_PEERS, the test-only stand-in for the
DNS name --peers resolves, and use distinct certificates for mutual TLS. A pair
whose two devices reach different instances syncs; a Public link whose
device is on one instance is served to visitors on the others, and its
Presentation reaches them through the link's home; killing an
instance mid-exchange leaves the others serving; and an instance told to
stop drains: its clients get 1012 and come back, through a proxy that
balances connections as Traefik does, within seconds. Needs Go to build the
relay, as CI has; skipped without it unless IMPRINT_TEST_RELAY names a
built `imprint` binary."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.client
import json
import os
import secrets
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import websockets
from websockets.asyncio.client import connect as ws_connect

import test_sync_pairs
from emulation import slack, until
from imprint import artifacts, live_link, sync_pairs, sync_ws
from imprint.artifacts import bundle, links, presentations, share_provider
from test_artifacts import AGENT, DESCRIPTION
from test_artifacts_present_relay import announced, present_to_visitors
from test_artifacts_share_provider import ProviderTestCase
from test_artifacts_share_relay import GIVEN, GO, NO_RELAY, free_port, relay_binary
from test_live_link import A, B, ONE, REPORT_A, REPORT_B, SECRET, identity


def health(port: int) -> tuple[int | None, dict]:
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        connection.request('GET', '/health')
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b'{}')
    except (OSError, ValueError):
        return None, {}
    finally:
        connection.close()


def home(key: str, members: list[str]) -> str:
    """The relay's rendezvous hashing (cmd/relay_cluster.go relayHome)."""
    def score(member):
        return int.from_bytes(hashlib.sha256(f'{member}\x00{key}'.encode()).digest()[:8], 'big')
    return max(sorted(members), key=score)  # the first of equal scores: the smallest address


class Cluster:
    """Relay processes on loopback acting as one."""

    def __init__(self, case: unittest.TestCase, count: int = 3):
        self.case = case
        self.binary = relay_binary()
        self.folder = Path(case.enterContext(tempfile.TemporaryDirectory()))
        self.ca = self.folder / 'ca'
        self.pki('init', self.ca)
        self.identities = [self.folder / f'relay{i}' for i in range(count)]
        for identity in self.identities:
            self.pki('issue', self.ca, 'relay.test', '127.0.0.1', identity)
        for _ in range(3):
            # A port free when picked may be taken before a relay binds it:
            # then every instance starts again on other ports.
            ports = set()
            while len(ports) < 2 * count:
                ports.add(free_port())
            ports = list(ports)
            self.ports, self.peer_ports = ports[:count], ports[count:]
            self.members = sorted(f'127.0.0.1:{port}' for port in self.peer_ports)
            self.share_host = f'share.localhost:{self.ports[0]}'
            self.processes: list[subprocess.Popen] = [self.start(i) for i in range(count)]
            if self.started():
                break
            for process in self.processes:
                self.stop(process)
        else:
            self.case.fail('the relays did not start: ' + '\n'.join(self.log(i) for i in range(count)))
        self.wait_members(count - 1)

    def pki(self, *args):
        subprocess.run([self.binary, 'relay', 'pki', *args], check=True, timeout=30)

    def started(self) -> bool:
        """Whether every instance answers /health; False once one exited."""
        deadline = time.monotonic() + slack(20)
        while time.monotonic() < deadline:
            if any(process.poll() is not None for process in self.processes):
                return False
            if all(health(port)[0] == 200 for port in self.ports):
                return True
            time.sleep(0.05)
        return False

    def start(self, i: int) -> subprocess.Popen:
        with (self.folder / f'relay{i}.log').open('wb') as log:
            process = subprocess.Popen(
                [self.binary, 'relay', '--port', str(self.ports[i]), '--peers', 'relay.test',
                 '--peer-port', str(self.peer_ports[i]), '--peer-tls-ca', str(self.ca / 'ca.crt'),
                 '--peer-tls-cert', str(self.identities[i] / 'peer.crt'),
                 '--peer-tls-key', str(self.identities[i] / 'peer.key'),
                 '--public-links', self.share_host, '--public-links-open',
                 '--public-links-api-origin', 'https://sync.example.com', '--public-links-embedded-viewer'],
                stdout=log, stderr=subprocess.STDOUT,
                env={**os.environ, 'IMPRINT_RELAY_TEST_PEERS': ','.join(self.members)})
        self.case.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.wait(10)

    def log(self, i: int) -> str:
        return (self.folder / f'relay{i}.log').read_text(errors='replace')

    def wait_members(self, peers: int, among=None) -> None:
        among = range(len(self.ports)) if among is None else among
        deadline = time.monotonic() + slack(30)
        while time.monotonic() < deadline:
            seen = [health(self.ports[i])[1].get('peers') for i in among]
            if all(n == peers for n in seen):
                return
            time.sleep(0.1)
        self.case.fail(f'the instances see {seen} peers, want {peers}: ' +
                       '\n'.join(self.log(i) for i in among))

    def run(self, scenario) -> None:
        """asyncio.run(scenario); a failure carries what each instance logged."""
        try:
            asyncio.run(scenario)
        except Exception as error:
            logs = '\n'.join(f'--- instance {i} ---\n{self.log(i)}' for i in range(len(self.ports)))
            raise AssertionError(f'{error!r}\n{logs}') from error

    def relay(self, i: int) -> sync_ws.Relay:
        return sync_ws.Relay('ws', f'127.0.0.1:{self.ports[i]}')

    def instance_of_peer_port(self, member: str) -> int:
        return self.peer_ports.index(int(member.rsplit(':', 1)[1]))

    def room_homed_at(self, i: int, prefix: str = 'room') -> str:
        for n in range(10000):
            room = f'{prefix}{n}'
            if self.instance_of_peer_port(home('room:' + room, self.members)) == i:
                return room
        raise AssertionError(f'no room homed at instance {i}')


class Balancer:
    """A proxy in front of the instances, as Traefik is: each new connection
    goes to the next instance whose /health answers 200, byte for byte."""

    def __init__(self, ports: list[int]):
        self.ports, self.healthy, self.turn = ports, list(ports), 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, '127.0.0.1', 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.checker = asyncio.create_task(self.check())
        return self

    async def __aexit__(self, *exc):
        self.checker.cancel()
        self.server.close()
        await asyncio.gather(self.checker, return_exceptions=True)

    async def check(self):
        while True:
            statuses = await asyncio.gather(*(asyncio.to_thread(health, port) for port in self.ports))
            self.healthy = [port for port, (status, _) in zip(self.ports, statuses) if status == 200]
            await asyncio.sleep(0.1)

    async def handle(self, reader, writer):
        for _ in range(len(self.ports)):
            if not self.healthy:
                break
            port = self.healthy[self.turn % len(self.healthy)]
            self.turn += 1
            try:
                up_reader, up_writer = await asyncio.open_connection('127.0.0.1', port)
            except OSError:
                continue
            await asyncio.gather(self.pipe(reader, up_writer), self.pipe(up_reader, writer))
            return
        writer.close()

    @staticmethod
    async def pipe(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()


@unittest.skipUnless(GO or GIVEN, NO_RELAY)
class ClusterCertificateTests(unittest.TestCase):
    def test_roll_new_keys_one_relay_at_a_time_and_reconnect(self):
        cluster = Cluster(self)
        for i, current in enumerate(cluster.identities):
            new = cluster.folder / f'rotated{i}'
            cluster.pki('rotate', cluster.ca, current, new)
            for name in ('peer.key', 'peer.crt'):
                self.assertNotEqual((current / name).read_bytes(), (new / name).read_bytes())
            previous = health(cluster.ports[i])[1]['instance']
            cluster.stop(cluster.processes[i])
            cluster.identities[i] = new
            cluster.processes[i] = cluster.start(i)
            self.assertTrue(cluster.started(), cluster.log(i))
            cluster.wait_members(2)
            self.assertNotEqual(health(cluster.ports[i])[1]['instance'], previous)

            # Exercise a fresh encrypted forward to the replacement, even
            # when the other two processes still have their original keys.
            async def through_replacement():
                room = cluster.room_homed_at(i)
                async with ws_connect(cluster.relay((i + 1) % 3).url(room, 'provider')) as provider, \
                        ws_connect(cluster.relay(i).url(room, 'consumer')) as consumer:
                    payload = secrets.token_bytes(128)
                    await provider.send(payload)
                    self.assertEqual(await asyncio.wait_for(consumer.recv(), slack(10)), payload)

            cluster.run(through_replacement())

    def test_hmac_alone_cannot_start_a_cluster(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = Path(folder) / 'peer-secret'
            secret.write_text(secrets.token_hex(32))
            result = subprocess.run([relay_binary(), 'relay', '--peers=relay.test', '--peer-secret', str(secret)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        for flag in (b'--peer-tls-cert', b'--peer-tls-key', b'--peer-tls-ca'):
            self.assertIn(flag, result.stdout)


@unittest.skipUnless(GO or GIVEN, NO_RELAY)
class ClusterSyncTests(unittest.TestCase):
    """Paired devices, as tests/test_sync_pairs.py runs them, over instances."""

    setUp_devices = test_sync_pairs.PairedSyncTests.setUp
    chunks = test_sync_pairs.PairedSyncTests.chunks
    at = test_sync_pairs.PairedSyncTests.at
    initial = test_sync_pairs.PairedSyncTests.initial
    repeat = test_sync_pairs.PairedSyncTests.repeat

    def setUp(self):
        self.setUp_devices()
        self.cluster = Cluster(self)

    def use_relay(self, side: str, relay: sync_ws.Relay) -> None:
        token = self.side.set(side)
        try:
            sync_pairs.update(sync_pairs.pairs()[0]['id'], relay=str(relay))
        finally:
            self.side.reset(token)

    def test_a_pair_whose_devices_reach_different_instances_syncs(self):
        async def scenario():
            await self.initial(self.cluster.relay(0))
            # Each device now reaches its own instance; the room's home may be either, or the third.
            for i, side in enumerate('ab'):
                self.use_relay(side, self.cluster.relay(i))
            self.imports.clear()
            began = time.time()
            await self.repeat(timeout=30)
            self.assertEqual(sorted(side for side, _, _ in self.imports), ['a', 'b'])
            async def record():
                return sync_pairs.pairs()[0]
            for side in 'ab':
                pair = await self.at(side, record)
                self.assertGreaterEqual(pair['last_sync'] or 0, began, (side, pair['last_error']))
        self.cluster.run(scenario())

    def test_an_instance_killed_mid_exchange_leaves_the_others_serving(self):
        cluster = self.cluster

        async def exchange(room: str, messages: int, during=None):
            """A provider on instance 0 and a consumer on instance 1 that
            echoes; ``during`` runs once half the messages went back and forth."""
            async with ws_connect(cluster.relay(0).url(room, 'provider'), close_timeout=2) as provider, \
                    ws_connect(cluster.relay(1).url(room, 'consumer'), close_timeout=2) as consumer:
                async def echo():
                    async for message in consumer:
                        await consumer.send(message)
                echoing = asyncio.create_task(echo())
                try:
                    for n in range(messages):
                        payload = secrets.token_bytes(4096) + n.to_bytes(4, 'big')
                        await provider.send(payload)
                        self.assertEqual(await asyncio.wait_for(provider.recv(), slack(10)), payload)
                        if n == messages // 2 and during is not None:
                            await during()
                        await asyncio.sleep(0.01)
                finally:
                    echoing.cancel()
                    await asyncio.gather(echoing, return_exceptions=True)

        async def kill_the_third():
            cluster.processes[2].kill()
            cluster.processes[2].wait(10)

        async def step(name: str, awaitable) -> None:
            try:
                await asyncio.wait_for(awaitable, slack(30))
            except TimeoutError:
                raise AssertionError(f'the {name} exchange did not end within {slack(30):.0f} s') from None

        async def scenario():
            # A room homed at instance 0 runs while instance 2, which holds
            # nothing of it, is killed.
            await step('busy', exchange(cluster.room_homed_at(0, 'busy'), 200, during=kill_the_third))
            self.assertIsNotNone(cluster.processes[2].poll())
            # A room whose home was the killed instance opens at the next in its rank.
            await step('orphan', exchange(cluster.room_homed_at(2, 'orphan'), 20))
            await step('other', exchange(cluster.room_homed_at(1, 'other'), 20))
        cluster.run(scenario())

    @unittest.skipIf(os.name == 'nt', 'Windows has no SIGTERM to send: send_signal ends the relay at once, so it '
                                      'never drains')
    def test_a_drained_instance_sends_its_clients_on_within_seconds(self):
        cluster = self.cluster

        async def scenario():
            async with Balancer(cluster.ports) as balancer:
                endpoint = f'ws://127.0.0.1:{balancer.port}'
                links_ = []
                with patch.object(live_link, 'BACKOFF', (30,)), \
                        patch.object(live_link.sync_ws, 'restart_delay', wraps=sync_ws.restart_delay) as delay:
                    for me, peer, shown in ((A, B, REPORT_A), (B, A, REPORT_B)):
                        plan = live_link.Plan(peer, live_link.room_for({'room': 'paired_c', 'secret': SECRET}), SECRET,
                                              endpoint, me < peer, 'device-' + peer[0])
                        links_.append(live_link.Link(plan, ONE, identity(me), report=lambda shown=shown: shown))
                    tasks = [asyncio.create_task(link.run()) for link in links_]
                    try:
                        a, b = links_
                        self.assertTrue(await until(lambda: a.online and b.online, seconds=20), (a.error, b.error))
                        since = a.since
                        holder = next(i for i, port in enumerate(cluster.ports)
                                      if health(port)[1].get('rooms', 0) > 0)
                        cluster.processes[holder].send_signal(signal.SIGTERM)
                        # The relay takes the signal a moment later: until then it still answers ok.
                        answers = []

                        def answered_otherwise() -> bool:
                            answers.append(health(cluster.ports[holder]))
                            return (answers[-1][0], answers[-1][1].get('status')) != (200, 'ok')
                        await until(answered_otherwise, seconds=5, every=.05)
                        status, body = answers[-1]
                        self.assertIn((status, body.get('status')), ((503, 'draining'), (None, None)))
                        # Back within the 0-5 s a 1012 allows, though their backoff is 30 s.
                        self.assertTrue(await until(lambda: a.online and b.online and a.since != since, seconds=12),
                                        (a.error, b.error))
                        self.assertGreaterEqual(delay.call_count, 2)
                        self.assertEqual(await asyncio.to_thread(cluster.processes[holder].wait, slack(15)), 0)
                        self.assertIn('Draining', cluster.log(holder))
                        # The link holds on the instances left.
                        self.assertEqual((await a.request('live'))['agents'][0]['id'], 'b1')
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
        cluster.run(scenario())


@unittest.skipUnless(GO or GIVEN, NO_RELAY)
class ClusterLinkTests(ProviderTestCase):
    """A Public link whose device is on one instance, opened on the others."""

    def setUp(self):
        super().setUp()
        self.cluster = Cluster(self)
        # The device syncs, and so shares, through instance 0.
        self.relay_host = f'localhost:{self.cluster.ports[0]}'
        pairs = patch('imprint.sync_pairs.pairs', return_value=[{'workspace': 'default', 'relay': f'ws://{self.relay_host}'}])
        pairs.start()
        self.addCleanup(pairs.stop)

    def request(self, port: int, host: str, path: str) -> tuple[int | None, bytes]:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            headers = {'Host': host}
            if path.startswith('/api/public-links/v2/'):
                link = path.split('/')[4]
                headers['Origin'] = f'https://v-{link}-{"b" * 26}.quentistaryo.com'
            connection.request('GET', path, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        except OSError:
            return None, b''
        finally:
            connection.close()

    async def visit(self, port: int, link: str, want: int) -> bytes:
        for _ in range(400):
            status, body = await asyncio.to_thread(self.request, port, f'{link}.{self.cluster.share_host}', '/bundle')
            if status == want:
                return body
            await asyncio.sleep(0.05)
        self.fail(f'{link} on instance port {port} never answered {want} (last {status})')

    def test_a_link_shared_through_one_instance_opens_on_every_other(self):
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'})
        created = links.create(state['id'])
        address = urlsplit(created['url'])
        key = bundle.unb64(address.fragment)

        async def scenario():
            manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
            try:
                for port in self.cluster.ports:
                    sealed = await self.visit(port, created['link'], 200)
                    status, payload = await asyncio.to_thread(self.request, port, 'sync.example.com',
                                                              f'/api/public-links/v2/{created["link"]}/bundle')
                    self.assertEqual(status, 200)
                    self.assertEqual(bundle.open_sealed(payload, key), bundle.open_sealed(sealed, key))
                    _, contents = bundle.unpack(bundle.open_sealed(sealed, key))
                    self.assertEqual(contents['index.html'], b'<!DOCTYPE html><h1>Plans</h1>')
                    status, page = await asyncio.to_thread(self.request, port, f'{created["link"]}.{self.cluster.share_host}', '/')
                    self.assertEqual(status, 200)
                    self.assertNotIn(address.fragment.encode(), page)
                # Revoked: every instance says so, as the device answers.
                await asyncio.to_thread(links.revoke, state['id'], created['link'])
                await self.visit(self.cluster.ports[2], created['link'], 410)
            finally:
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)
            # The device left: no instance has anyone to ask.
            await self.visit(self.cluster.ports[1], created['link'], 503)

        self.run_async(scenario())

    def test_a_presentation_meets_its_visitors_at_the_links_home(self):
        state = artifacts.create(title='Pricing page', description=DESCRIPTION, actor=AGENT,
                                 files={'index.html': '<!DOCTYPE html><h1>Plans</h1>'})
        # A link homed away from instance 0, which the device shares
        # through: its frames, and visitors on every other instance, are
        # forwarded to the home.
        for _ in range(64):
            created = links.create(state['id'])
            at = self.cluster.instance_of_peer_port(home('link:' + created['link'], self.cluster.members))
            if at != 0:
                break
        else:
            self.fail('every link was homed at instance 0')
        elsewhere = 3 - at  # neither the device's instance nor the home
        key = bundle.unb64(urlsplit(created['url']).fragment)
        self.addCleanup(presentations._presentations.clear)

        async def scenario():
            manager = asyncio.create_task(share_provider.manage(tick=0.1, views_every=0))
            try:
                await announced(created['link'])
                ports = [self.cluster.ports[elsewhere], self.cluster.ports[0]]
                await present_to_visitors(self, state['id'], created['link'], key, ports, self.cluster.share_host)
            finally:
                manager.cancel()
                await asyncio.gather(manager, return_exceptions=True)

        self.cluster.run(asyncio.wait_for(scenario(), 60))


if __name__ == '__main__':
    unittest.main()
