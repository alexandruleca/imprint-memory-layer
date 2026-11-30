"""The live link between paired devices (ADR 0251, T-byg45).

Two links in one process over a local relay, the pairs that decide which
links exist, and two device processes, each with its own data directory
and pair, over one relay this test runs."""
import asyncio
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.server import serve

from imprint import live_link, sync_pairs
from imprint.live_link import Link, LinkError, Plan, plans, room_for, shared
from test_sync_live import Relay
from emulation import slack, until

REPO = Path(__file__).resolve().parents[1]
A, B = 'aaaaaaaa', 'bbbbbbbb'
SECRET = '5e' * 32


def identity(fingerprint):
    return {'fingerprint': fingerprint, 'hostname': 'device-' + fingerprint[0], 'user': 'u', 'os': 'linux'}


def agent(id_, workspace, state='working'):
    return {'id': id_, 'name': 'agent-' + id_, 'client': 'claude-code', 'workspace': workspace, 'state': state,
            'activity': {'kind': 'tool', 'since': 1.0}, 'task': None, 'messages': [], 'prompts': [], 'actions': []}


def report(device, agents):
    """A Live report as agents_live.live() makes one, with what is never shared."""
    return {'now': time.time(), 'device': device, 'agents': agents,
            'others': [{'name': 'holder', 'device': 'cccccccc', 'task': 'T-other', 'title': 'Elsewhere'}],
            'prompts': [{'id': 'unmatched', 'session': 'x', 'cwd': '/private'}],
            'counts': {'working': len(agents)}, 'today': [{'client': 'claude-code', 'output': 99}]}


REPORT_B = report(B, [agent('b1', 'default'), agent('b2', 'private', 'waiting'), agent('b3', None, 'idle')])
REPORT_A = report(A, [agent('a1', 'default')])


class DroppingRelay(Relay):
    """Frees a room once its peers left, as cmd/relay.go does, and can drop
    every connection at once."""

    def __init__(self):
        super().__init__()
        self.sockets = set()
        self.connections = 0

    async def handler(self, ws):
        room = ws.request.path.lstrip('/').partition('?')[0]
        self.sockets.add(ws)
        self.connections += 1
        try:
            await super().handler(ws)
        finally:
            self.sockets.discard(ws)
            if ws in self.rooms.get(room, {}).values():
                self.rooms.pop(room, None)

    async def drop(self):
        for ws in list(self.sockets):
            await ws.close()


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.relay = DroppingRelay()
        self.server = await serve(self.relay.handler, '127.0.0.1', 0)
        self.endpoint = f'ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}'
        self.tasks = []
        for item in (patch.object(live_link, 'PUSH_EVERY', 0.2), patch.object(live_link, 'BACKOFF', (0.1,))):
            item.start()
            self.addCleanup(item.stop)

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.server.close()
        await self.server.wait_closed()

    def link(self, me, peer, shown=REPORT_A, workspaces=('default',), secret=SECRET):
        plan = Plan(peer, room_for({'room': 'paired_r', 'secret': secret}), secret, self.endpoint, me < peer,
                    'device-' + peer[0])
        link = Link(plan, frozenset(workspaces), identity(me), report=lambda: shown)
        self.tasks.append(asyncio.create_task(link.run()))
        return link

    async def linked(self):
        a, b = self.link(A, B, REPORT_A), self.link(B, A, REPORT_B)
        self.assertTrue(await until(lambda: a.online and b.online), (a.error, b.error))
        return a, b

    async def test_a_watching_device_gets_reports_and_a_request_gets_an_answer(self):
        a, b = await self.linked()
        self.assertEqual((a.version, b.version), (1, 1))
        a.want_watch(True)
        self.assertTrue(await until(lambda: a.report is not None))
        self.assertTrue(b.watched)
        first = a.report_at
        self.assertTrue(await until(lambda: a.report_at != first))  # it keeps coming
        pushed = a.report
        # Only the agents in a workspace the pair covers; never another device's Board holders.
        self.assertEqual([x['id'] for x in pushed['agents']], ['b1'])
        self.assertNotIn('others', pushed)
        self.assertNotIn('prompts', pushed)
        self.assertNotIn('today', pushed)
        self.assertEqual(pushed['counts'], {'needs_answer': 0, 'waiting': 0, 'working': 1, 'idle': 0})
        answer = await a.request('live')
        self.assertEqual([x['id'] for x in answer['agents']], ['b1'])
        self.assertEqual(a.state()['report'], a.report)
        self.assertTrue(b.shares({'workspace': 'default'}))
        self.assertFalse(b.shares({'workspace': 'private'}))
        # Stopping the watch stops the pushes, and an unwatched device pushes nothing.
        a.want_watch(False)
        self.assertTrue(await until(lambda: not b.watched))
        self.assertIsNone(a.report)
        self.assertIsNone(b.report)

    async def test_a_hello_from_another_device_closes_the_link_on_either_side(self):
        # The joining side answers as another device than its pair names.
        a, impostor = self.link(A, B), self.link('bbbbbbbc', A)
        self.assertTrue(await until(lambda: 'Another device' in a.error))
        self.assertFalse(a.online or impostor.online)
        await self._stop()
        # The opening side does.
        impostor, b = self.link('aaaaaaab', B), self.link(B, A)
        self.assertTrue(await until(lambda: 'Another device' in b.error))
        self.assertFalse(b.online or impostor.online)

    async def _stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    async def test_an_older_peer_is_refused_and_a_newer_one_speaks_the_older_version(self):
        a, b = self.link(A, B), self.link(B, A)
        b.speaks = (0, 0)
        self.assertTrue(await until(lambda: a.error and b.error), (a.error, b.error))
        self.assertIn('device-b runs an older Imprint', a.error)
        self.assertIn('update this device', b.error)
        self.assertFalse(a.online or b.online)
        connections = self.relay.connections
        await asyncio.sleep(0.5)
        self.assertEqual(self.relay.connections, connections)  # not asked again soon: it waits OUTDATED_WAIT
        await self._stop()
        a, b = self.link(A, B), self.link(B, A)
        b.speaks = (2, 1)  # a later release that still speaks version 1
        self.assertTrue(await until(lambda: a.online and b.online), (a.error, b.error))
        self.assertEqual((a.version, b.version), (1, 1))

    async def test_an_unknown_op_and_an_oversized_frame_are_refused_and_the_link_stays(self):
        a, b = await self.linked()
        with self.assertRaisesRegex(LinkError, "unknown op 'nope'"):
            await a.request('nope')
        with patch.object(live_link, 'FRAME_LIMIT', 4096):
            await a._send_bytes(json.dumps({'id': 'x', 'op': 'live', 'body': {'pad': 'x' * 5000}}).encode(),
                                checked=False)
            self.assertTrue(await until(lambda: a.refusals == 1))
            await a._send_bytes(b'not json')
            self.assertTrue(await until(lambda: a.refusals == 2))
            with self.assertRaises(live_link.FrameTooLarge):  # this side does not send one either
                await a.request('live', {'pad': 'x' * 5000})
            live_link.HANDLERS['big'] = lambda link, body: asyncio.sleep(0, 'x' * 5000)
            self.addCleanup(live_link.HANDLERS.pop, 'big', None)
            with self.assertRaisesRegex(LinkError, 'too large'):
                await a.request('big')
        self.assertTrue(a.online and b.online)
        self.assertEqual((await a.request('live'))['agents'][0]['id'], 'b1')

    async def test_a_request_waits_only_its_timeout(self):
        a, b = await self.linked()
        live_link.HANDLERS['slow'] = lambda link, body: asyncio.sleep(5)
        self.addCleanup(live_link.HANDLERS.pop, 'slow', None)
        with self.assertRaisesRegex(LinkError, 'did not answer in time'):
            await a.request('slow', timeout=0.2)
        self.assertEqual((await b.request('live'))['agents'][0]['id'], 'a1')

    async def test_a_dropped_link_reconnects_and_the_watch_resumes(self):
        a, b = await self.linked()
        a.want_watch(True)
        self.assertTrue(await until(lambda: a.report is not None))
        since = a.since
        await self.relay.drop()
        self.assertTrue(await until(lambda: a.online and b.online and a.since != since), (a.error, b.error))
        self.assertTrue(await until(lambda: a.report is not None and b.watched))
        self.assertEqual((await a.request('live'))['agents'][0]['id'], 'b1')


def pair(id_, peer, direction='both', enabled=True, state='active', workspace='default'):
    return {'id': id_, 'room': 'paired_' + id_, 'secret': id_ * 4, 'workspace': workspace,
            'remote_workspace': 'default', 'relay': 'wss://relay.example', 'direction': direction,
            'peer': {'fingerprint': peer, 'hostname': 'host-' + peer[0]}, 'enabled': enabled, 'state': state}


class PlanTests(unittest.TestCase):
    def test_a_pair_both_ways_gets_a_link_in_a_room_of_its_own(self):
        found = plans([pair('p1', B)], A)
        plan, workspaces = found[B]
        self.assertEqual((plan.provider, plan.secret, plan.relay, plan.hostname), (True, 'p1' * 4, 'wss://relay.example', 'host-b'))
        self.assertEqual(workspaces, {'default'})
        self.assertRegex(plan.room, r'^live_[0-9a-f]{32}$')
        self.assertEqual(plan.room, room_for(pair('p1', B)))
        self.assertNotEqual(plan.room, room_for({**pair('p1', B), 'secret': 'other'}))
        self.assertFalse(plans([pair('p1', A)], B)[A][0].provider)  # the lower fingerprint provides

    def test_receive_only_send_only_paused_forgotten_and_itself_get_none(self):
        for record in (pair('p1', B, 'receive'), pair('p1', B, 'send'), pair('p1', B, enabled=False),
                       pair('p1', B, state='forget_pending'), pair('p1', A)):
            self.assertEqual(plans([record], A), {}, record)
        self.assertEqual(plans([], A), {})

    def test_several_pairs_meet_in_the_lowest_active_room_and_share_what_they_send(self):
        # Sending one workspace and receiving another is a link both ways.
        found = plans([pair('p2', B, 'receive', workspace='theirs'), pair('p1', B, 'send', workspace='mine')], A)
        self.assertEqual(found[B][0].room, room_for(pair('p1', B)))
        self.assertEqual(found[B][1], {'mine'})
        # A paused pair keeps the room (the other device may not know of the pause) but shares nothing.
        found = plans([pair('p1', B, enabled=False, workspace='one'), pair('p2', B, workspace='two'),
                       pair('p0', B, state='forget_pending')], A)
        self.assertEqual(found[B][0].room, room_for(pair('p1', B)))
        self.assertEqual(found[B][1], {'two'})

    def test_a_report_too_large_for_a_frame_shows_its_first_agents(self):
        many = report(B, [agent(f'a{i}', 'default') for i in range(200)])
        with patch.object(live_link, 'FRAME_LIMIT', 20_000):
            out = shared(many, frozenset({'default'}))
        self.assertGreater(out['truncated'], 0)
        self.assertEqual(len(out['agents']) + out['truncated'], 200)
        self.assertLess(len(json.dumps({'push': 'live', 'body': out, 'at': time.time()}, separators=(',', ':'))), 20_000)



class ManagerTests(unittest.IsolatedAsyncioTestCase):
    """manage() keeps the links the pairs ask for, whatever process changed them."""

    async def test_links_follow_the_pairs_at_once_on_recheck_and_survive_a_busy_database(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        records = [[pair('p1', B)]]

        def pairs():
            if records[0] is None:
                raise sqlite3.OperationalError('database is locked')
            return records[0]

        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': temp.name}),
                     patch.object(sync_pairs, 'pairs', side_effect=pairs),
                     patch.object(live_link.sync_ws, 'get_device_identity', return_value=identity(A)),
                     patch.object(Link, 'run', lambda link: asyncio.Event().wait())):  # the links themselves: LinkTests
            item.start()
            self.addCleanup(item.stop)
        worker = asyncio.create_task(live_link.manage(tick=60))
        self.addAsyncCleanup(self._stop, worker)
        self.assertTrue(await until(lambda: [p['fingerprint'] for p in live_link.peers()] == [B]))
        link = live_link._links[B]
        self.assertEqual((link.plan.room, link.workspaces), (room_for(pair('p1', B)), {'default'}))
        records[0] = None  # a busy database keeps the links as they are
        live_link.recheck()
        await asyncio.sleep(0.1)
        self.assertIs(live_link._links.get(B), link)
        for changed in ({'enabled': False}, {'state': 'forget_pending'}, {'direction': 'receive'}, None):
            records[0] = [pair('p1', B)]
            live_link.recheck()
            self.assertTrue(await until(lambda: bool(live_link.peers())))
            records[0] = [] if changed is None else [{**records[0][0], **changed}]  # None: removed
            live_link.recheck()  # what sync_pairs.cancel_peer does after a pause, forget or remove
            self.assertTrue(await until(lambda: not live_link.peers(), 2), changed)

    async def _stop(self, worker):
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.assertEqual(live_link.peers(), [])


DEVICE = '''
import asyncio, json, sys, time
sys.path.insert(0, sys.argv[1])
from imprint import live_link
mode, peer, shown = sys.argv[2], sys.argv[3], json.loads(sys.argv[4])


def say(**event):
    print(json.dumps(event), flush=True)


async def main():
    worker = asyncio.create_task(live_link.run(report=lambda: dict(shown, now=time.time())))
    if mode == 'serve':
        await worker
    deadline = time.monotonic() + float(sys.argv[5])

    async def until(check):
        while not check():
            if time.monotonic() > deadline:
                say(event='timeout', peers=live_link.peers())
                sys.exit(1)
            await asyncio.sleep(0.02)

    def state():
        return next((p for p in live_link.peers() if p['fingerprint'] == peer), {})

    await until(lambda: state().get('online'))
    say(event='online', name=state()['name'])
    live_link.want(120)
    last = 0
    for _ in range(3):
        await until(lambda: (state().get('report_at') or 0) > last)
        last = state()['report_at']
        say(event='report', at=last, report=state()['report'])
    say(event='answer', body=await live_link.request(peer, 'live'))
    try:
        await live_link.request(peer, 'nope')
    except live_link.LinkError as error:
        say(event='refused', error=str(error))
    await until(lambda: not state().get('online'))  # the test pauses the other device's pair
    say(event='offline', error=state().get('error'))

asyncio.run(main())
'''


class TwoDeviceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.relay = self._relay()
        self.env = {}
        for me, peer in ((A, B), (B, A)):
            data = root / me
            data.mkdir()
            (data / 'device_id.txt').write_text(me + '\n')
            self.env[me] = {**os.environ, 'IMPRINT_DATA_DIR': str(data), 'IMPRINT_WORKSPACE': 'default'}
            with self._as(me):
                sync_pairs.save({'id': '1f' * 16, 'room': 'paired_' + '2e' * 16, 'secret': SECRET,
                                 'workspace': 'default', 'remote_workspace': 'default', 'relay': self.relay,
                                 'direction': 'both', 'peer': {**identity(peer)}, 'enabled': True, 'state': 'active',
                                 'created_at': time.time(), 'last_seen': None, 'last_sync': None, 'last_error': ''})

    @contextlib.contextmanager
    def _as(self, me):
        with patch.dict(os.environ, {'IMPRINT_DATA_DIR': self.env[me]['IMPRINT_DATA_DIR']}):
            yield

    def _relay(self) -> str:
        loop = asyncio.new_event_loop()
        ready, stop = threading.Event(), asyncio.Event()
        port = []

        async def main():
            async with serve(DroppingRelay().handler, '127.0.0.1', 0) as server:
                port.append(server.sockets[0].getsockname()[1])
                ready.set()
                await stop.wait()

        thread = threading.Thread(target=loop.run_until_complete, args=(main(),), daemon=True)
        thread.start()
        self.assertTrue(ready.wait(10))

        def close():
            loop.call_soon_threadsafe(stop.set)
            thread.join(10)
            loop.close()
        self.addCleanup(close)
        return f'ws://127.0.0.1:{port[0]}'

    def _start(self, me, mode, peer, shown):
        proc = subprocess.Popen([sys.executable, '-c', DEVICE, str(REPO), mode, peer, json.dumps(shown),
                                 str(slack(60))], env=self.env[me], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        self.addCleanup(lambda: proc.poll() is not None or (proc.kill(), proc.communicate()))
        return proc

    def test_the_watching_device_gets_a_report_every_3_seconds_and_answers_until_the_pair_is_paused(self):
        self._start(A, 'serve', B, REPORT_B)
        watcher = self._start(B, 'watch', A, REPORT_A)
        events = []
        while not events or events[-1]['event'] not in ('refused', 'timeout'):
            line = watcher.stdout.readline()
            self.assertTrue(line, watcher.stderr.read() if watcher.poll() is not None else 'no output')
            events.append(json.loads(line))
        self.assertEqual([e['event'] for e in events], ['online', 'report', 'report', 'report', 'answer', 'refused'],
                         events)
        reports = [e for e in events if e['event'] == 'report']
        for earlier, later in zip(reports, reports[1:]):
            self.assertGreater(later['at'] - earlier['at'], live_link.PUSH_EVERY - 0.5)
            self.assertLess(later['at'] - earlier['at'], live_link.PUSH_EVERY + slack(1.5))
        for shown in [e['report'] for e in reports] + [events[4]['body']]:
            self.assertEqual([x['id'] for x in shown['agents']], ['b1'])  # its 'private' and no-workspace agents stay
            self.assertNotIn('others', shown)
        self.assertIn("unknown op 'nope'", events[5]['error'])
        with self._as(A):  # pausing on the other device closes the link
            sync_pairs.set_enabled('1f' * 16, False)
        out, err = watcher.communicate(timeout=slack(30))
        self.assertEqual(watcher.returncode, 0, err)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])['event'], 'offline')


if __name__ == '__main__':
    unittest.main()
