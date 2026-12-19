"""The live link between paired devices (ADR 0251, T-byg45).

Two links in one process over a local relay, the pairs that decide which
links exist, and two device processes, each with its own data directory
and pair, over one relay this test runs."""
import asyncio
import contextlib
import importlib
import json
import os
import socket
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
from imprint.live_link import Link, LinkError, Plan, Scope, plans, room_for, shared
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


def scope(*pairs):
    """Pairs that go both ways, each (id, workspace here, workspace there)."""
    return Scope(tuple((id_, here) for id_, here, _ in pairs), tuple((id_, there) for id_, _, there in pairs))


ONE = scope(('p1', 'default', 'default'))
BOTH = scope(('p1', 'default', 'default'), ('p2', 'private', 'private'))


def _soon(ready, seconds=20) -> bool:
    end = time.monotonic() + slack(seconds)
    while not ready():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def ids(report):
    return None if report is None else [x['id'] for x in report['agents']]


class SendingTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_queued_push_or_live_answer_uses_the_scope_when_it_is_sent(self):
        from imprint.sync_crypto import Cipher

        for kind in ('push', 'answer'):
            for changed_by in ('local', 'peer'):
                with self.subTest(kind=kind, changed_by=changed_by):
                    frames, queued = [], asyncio.Event()
                    receiver = Cipher(b'b' * 32, b'a' * 32)

                    class Wire:
                        async def send(self, frame):
                            frames.append(json.loads(receiver.open(frame)))

                    class SendLock(asyncio.Lock):
                        async def acquire(self):
                            if self.locked():
                                queued.set()
                            return await super().acquire()

                    plan = Plan(A, 'live_test', SECRET, 'ws://127.0.0.1', False, 'device-a')
                    link = Link(plan, BOTH, identity(B), report=lambda: REPORT_B)
                    link.online = True
                    link.theirs = live_link._their_pairs(BOTH.told())
                    link._told = BOTH.told()
                    link._channel = live_link.sync_ws._Channel(Wire(), Cipher(b'a' * 32, b'b' * 32))
                    link._send_lock = SendLock()
                    try:
                        async with link._send_lock:
                            if kind == 'push':
                                link.watched_on(True)
                            else:
                                await link._dispatch({'id': 'queued', 'op': 'live', 'body': {}})
                            # The report has been read and is waiting behind another frame.
                            await asyncio.wait_for(queued.wait(), slack(10))
                            self.assertEqual(frames, [])
                            if changed_by == 'local':
                                link.set_scope(ONE)
                            else:
                                await link._dispatch({'pairs': ONE.told()})
                            self.assertEqual(link.workspaces, {'default'})
                        self.assertTrue(await until(lambda: frames))
                        sent = next(frame for frame in frames if 'body' in frame)
                        self.assertEqual(ids(sent['body']), ['b1'], sent)
                        self.assertEqual(sent['body']['counts'],
                                         {'needs_answer': 0, 'waiting': 0, 'working': 1, 'idle': 0})
                        self.assertNotIn('others', sent['body'])
                        self.assertNotIn('today', sent['body'])
                        self.assertNotIn('prompts', sent['body'])
                    finally:
                        tasks = list(link._tasks)
                        link._down()
                        await asyncio.gather(*tasks, return_exceptions=True)

    async def test_a_queued_trail_answer_refuses_when_the_scope_is_revoked(self):
        """A trail reply waiting on the send lock must not send transcript data
        after the agent's workspace leaves the pair (T-z5222)."""
        from imprint.sync_crypto import Cipher

        part = {'client': 'claude', 'entries': [{'kind': 'prompt', 'id': '0:p', 'at': 1.0, 'text': 'secret'}],
                'start': 0, 'next': 10, 'size': 10, 'more_before': False, 'messages': [], 'transcript': True}
        for changed_by in ('local', 'peer'):
            with self.subTest(changed_by=changed_by):
                frames, queued = [], asyncio.Event()
                receiver = Cipher(b'b' * 32, b'a' * 32)

                class Wire:
                    async def send(self, frame):
                        frames.append(json.loads(receiver.open(frame)))

                class SendLock(asyncio.Lock):
                    async def acquire(self):
                        if self.locked():
                            queued.set()
                        return await super().acquire()

                # Agent b2 is in private; BOTH shares it until the pause drops private.
                plan = Plan(A, 'live_test', SECRET, 'ws://127.0.0.1', False, 'device-a')
                link = Link(plan, BOTH, identity(B), report=lambda: REPORT_B)
                link.online = True
                link.theirs = live_link._their_pairs(BOTH.told())
                link._told = BOTH.told()
                link._channel = live_link.sync_ws._Channel(Wire(), Cipher(b'a' * 32, b'b' * 32))
                link._send_lock = SendLock()
                try:
                    with patch('imprint.agents_live.conversation', return_value=part):
                        async with link._send_lock:
                            await link._dispatch({'id': 'trail-q', 'op': 'trail', 'body': {'agent': 'b2'}})
                            await asyncio.wait_for(queued.wait(), slack(10))
                            self.assertEqual(frames, [])
                            if changed_by == 'local':
                                link.set_scope(ONE)
                            else:
                                await link._dispatch({'pairs': ONE.told()})
                            self.assertEqual(link.workspaces, {'default'})
                        self.assertTrue(await until(lambda: frames))
                    sent = next(frame for frame in frames if frame.get('id') == 'trail-q')
                    self.assertEqual(sent, {'id': 'trail-q', 'ok': False,
                                            'error': 'That agent is not shared with this device'})
                    self.assertFalse(any('secret' in json.dumps(frame) for frame in frames))
                finally:
                    tasks = list(link._tasks)
                    link._down()
                    await asyncio.gather(*tasks, return_exceptions=True)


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

    async def drop(self, code=1000):
        # Every close frame goes out before a room's handler closes the other side.
        await asyncio.gather(*(ws.close(code) for ws in list(self.sockets)))

    def cut(self):
        """Drops every connection without a close frame, as a relay that
        crashed or lost its network: the devices see 1006."""
        for ws in list(self.sockets):
            ws.transport.abort()


class LinkHarness(unittest.IsolatedAsyncioTestCase):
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

    def link(self, me, peer, shown=REPORT_A, pairs=ONE, secret=SECRET):
        plan = Plan(peer, room_for({'room': 'paired_r', 'secret': secret}), secret, self.endpoint, me < peer,
                    'device-' + peer[0])
        link = Link(plan, pairs, identity(me), report=lambda: shown)
        self.tasks.append(asyncio.create_task(link.run()))
        return link

    async def linked(self, shown_a=REPORT_A, pairs=ONE):
        a, b = self.link(A, B, shown_a, pairs), self.link(B, A, REPORT_B, pairs)
        self.assertTrue(await until(lambda: a.online and b.online), (a.error, b.error))
        return a, b

    @staticmethod
    def spy(link):
        """The frames ``link`` gets, before it keeps what it takes of them."""
        frames, dispatch = [], link._dispatch

        async def record(message):
            frames.append((time.time(), message))
            await dispatch(message)
        link._dispatch = record
        return frames


class LinkTests(LinkHarness):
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
        # b stops on the request; a forgets the report once b's answer arrives.
        self.assertTrue(await until(lambda: not b.watched and a.watching is False))
        self.assertIsNone(a.report)
        self.assertIsNone(b.report)

    async def test_trail_returns_a_shared_agents_conversation_and_refuses_the_rest(self):
        """Link op ``trail`` (T-z5222): the agent's own device answers as its panel
        would, only for agents the pair shares; unknown and unshared are refused."""
        a, b = await self.linked()
        part = {'client': 'claude', 'entries': [{'kind': 'prompt', 'id': '0:p', 'at': 1.0, 'text': 'hi'}],
                'start': 0, 'next': 10, 'size': 10, 'more_before': False, 'messages': [], 'transcript': True}
        with patch('imprint.agents_live.conversation', return_value=part) as read:
            self.assertEqual(await a.request('trail', {'agent': 'b1'}), part)
            read.assert_called_with('b1', after=None, before=None)
            self.assertEqual(await a.request('trail', {'agent': 'b1', 'after': 10, 'before': None}), part)
            read.assert_called_with('b1', after=10, before=None)
        with self.assertRaisesRegex(LinkError, 'not shared'):
            await a.request('trail', {'agent': 'b2'})  # private workspace, not in this pair
        with self.assertRaisesRegex(LinkError, 'not shared'):
            await a.request('trail', {'agent': 'nobody'})
        with self.assertRaisesRegex(LinkError, 'malformed trail request'):
            await a.request('trail', {'agent': 3})
        with self.assertRaisesRegex(LinkError, 'malformed trail request'):
            await a.request('trail', {'agent': 'b1', 'after': -1})
        # A refusal is the other device's answer, never taken for a link that is down.
        with self.assertRaises(live_link.Refused):
            await a.request('trail', {'agent': 'nobody'})
        self.assertTrue(a.online and b.online)

    async def test_trail_reads_a_hosted_agents_record(self):
        """A shared hosted Cursor card's trail uses the hosted reader, not a
        terminal transcript (T-z5222)."""
        hosted = {**agent('h1', 'default'), 'hosted': True, 'client': 'cursor-hosted', 'name': 'forge'}
        a, b = self.link(A, B, REPORT_A, ONE), self.link(B, A, report(B, [hosted]), ONE)
        self.assertTrue(await until(lambda: a.online and b.online), (a.error, b.error))
        hosted_part = {'session': {'id': 'h1', 'state': 'working'}, 'entries': [
            {'kind': 'prompt', 'id': 'p1', 'n': 1, 'v': 1, 'at': 1.0, 'text': 'Ship it'},
            {'kind': 'reply', 'id': 'r2', 'n': 2, 'v': 2, 'at': 2.0, 'text': 'On it.'},
        ], 'version': 2}
        with patch('imprint.hosted.conversation', return_value=hosted_part) as read, \
                patch('imprint.agents_live.conversation') as terminal:
            page = await a.request('trail', {'agent': 'h1'})
            read.assert_called_with('h1', after=0)
            terminal.assert_not_called()
        self.assertEqual(page['client'], 'cursor')
        self.assertEqual([e['id'] for e in page['entries']], ['p1', 'r2'])
        self.assertEqual((page['start'], page['next'], page['size'], page['more_before']),
                         (0, 2, 2, False))
        self.assertEqual(page['messages'], [])
        self.assertTrue(page['transcript'])
        with patch('imprint.hosted.conversation', return_value={**hosted_part, 'entries': [], 'version': 4}) as read:
            polled = await a.request('trail', {'agent': 'h1', 'after': 2})
            read.assert_called_with('h1', after=2)
        self.assertEqual((polled['entries'], polled['next']), ([], 4))

    async def test_a_trail_page_larger_than_a_frame_is_split_by_lines(self):
        """A page of long non-ASCII prose outgrows a frame once escaped: it
        comes in parts that keep a line's entries together, and paging
        reaches the rest (T-z5222)."""
        a, _ = await self.linked()
        lines = [0, 5000, 9000, 14000]
        entries = [{'kind': 'reply', 'id': f'{line}:{n}', 'at': 1.0, 'text': 'ă' * 20_000}
                   for line in lines for n in range(2)]  # each ~120 KB once escaped
        page = {'client': 'claude', 'entries': entries, 'start': 0, 'next': 20000, 'size': 20000,
                'more_before': False, 'messages': [], 'transcript': True}
        room = 3 * 2 * 120_100 + 1024  # three lines' entries and the rest of the page
        with patch.object(live_link, 'TRAIL_ROOM', room), patch('imprint.agents_live.conversation', return_value=page):
            polled = await a.request('trail', {'agent': 'b1', 'after': 0})
            tail = await a.request('trail', {'agent': 'b1'})
        ids = lambda part: [e['id'] for e in part['entries']]  # noqa: E731
        # A poll keeps its first lines, and the next poll starts at the first one left out.
        self.assertEqual(ids(polled), ids(page)[:6])
        self.assertEqual(polled['next'], 14000)
        # The tail keeps its last lines, and loading earlier ends where they begin.
        self.assertEqual(ids(tail), ids(page)[2:])
        self.assertEqual((tail['start'], tail['more_before']), (5000, True))
        for part in (polled, tail):
            self.assertLessEqual(len(live_link._compact(part)), room)
        # A line whose entries alone outgrow the room comes shortened, and the next poll reads after it.
        alone = live_link._fitted({**page, 'entries': entries[:2]}, polling=True, room=2000)
        self.assertEqual((ids(alone), alone['next']), (['0:0', '0:1'], 20000))
        self.assertTrue(all(e['text'].endswith(live_link.CUT_NOTE) for e in alone['entries']))
        self.assertLessEqual(len(live_link._compact(alone)), 2000)
        # A page that fits goes as it is.
        small = {**page, 'entries': entries[:1]}
        self.assertEqual(live_link._fitted(small, polling=True, room=room), small)

    async def test_a_hosted_page_larger_than_a_frame_is_split_by_versions(self):
        """A hosted record's versions do not follow its order: an entry
        rewritten in place keeps its place and takes a new version. A page
        split for a frame keeps its lowest versions, and polling from its
        ``next`` reaches every entry as last written (T-z5222)."""
        from imprint.hosted.record import Record
        hosted = {**agent('h1', 'default'), 'hosted': True, 'client': 'cursor-hosted', 'name': 'forge'}
        a, b = self.link(A, B, REPORT_A, ONE), self.link(B, A, report(B, [hosted]), ONE)
        self.assertTrue(await until(lambda: a.online and b.online), (a.error, b.error))
        record, big = Record(), 'ă' * 20_000  # each big entry ~120 KB once escaped
        record.prompt(big)                                                         # p1 v1
        record.tool({'toolCallId': 'c1', 'kind': 'read', 'title': 'Read a.py'})    # t2 v2
        record.reply('Reading ')                                                   # r3 v3, v4
        record.reply(big)                                                          # r3 v5
        record.prompt(big)                                                         # r3 closed v6, p4 v7
        record.tool_update({'toolCallId': 'c1', 'status': 'completed'})            # t2 v8, x5 v9
        self.assertEqual([(e['id'], e['v']) for e in record.since(0)[0]],
                         [('p1', 1), ('t2', 8), ('r3', 6), ('p4', 7), ('x5', 9)])

        def read(agent_id, after=0):
            entries, version = record.since(after)
            return {'session': {'id': agent_id, 'state': 'working'}, 'entries': entries, 'version': version}

        room = 2 * 120_100 + 4096  # two big entries and the rest of the page
        pages, seen = [], {}
        with patch.object(live_link, 'TRAIL_ROOM', room), patch('imprint.hosted.conversation', side_effect=read):
            page = await a.request('trail', {'agent': 'h1'})
            for _ in range(5):
                pages.append(page)
                seen.update({entry['id']: entry for entry in page['entries']})
                if page['next'] >= record.version:
                    break
                page = await a.request('trail', {'agent': 'h1', 'after': page['next']})
        ids = lambda part: [e['id'] for e in part['entries']]  # noqa: E731
        # The first page keeps the lowest versions, in the conversation's order;
        # p4 (v7) is the lowest left out, so the next poll asks after v6.
        self.assertEqual([ids(part) for part in pages], [['p1', 'r3'], ['t2', 'p4', 'x5']])
        self.assertEqual([part['next'] for part in pages], [6, 9])
        self.assertEqual(seen, {entry['id']: entry for entry in record.since(0)[0]})
        for part in pages:
            self.assertLessEqual(len(live_link._compact(part)), room)
        # Four prompts and a room for two: the third is the next poll's first.
        record = Record()
        for _ in range(4):
            record.prompt(big)
        with patch.object(live_link, 'TRAIL_ROOM', room), patch('imprint.hosted.conversation', side_effect=read):
            first = live_link._hosted_trail('h1', None, None)
            rest = live_link._hosted_trail('h1', first['next'], None)
        self.assertEqual((ids(first), first['next'], ids(rest), rest['next']), (['p1', 'p2'], 2, ['p3', 'p4'], 4))
        # One entry alone too large for the room comes shortened, and the next poll goes on after it.
        record = Record()
        record.prompt(big)
        record.prompt('small')
        with patch.object(live_link, 'TRAIL_ROOM', 60_000), patch('imprint.hosted.conversation', side_effect=read):
            first = live_link._hosted_trail('h1', None, None)
            rest = live_link._hosted_trail('h1', first['next'], None)
        self.assertEqual((ids(first), first['next'], ids(rest)), (['p1'], 1, ['p2']))
        self.assertTrue(first['entries'][0]['text'].endswith(live_link.CUT_NOTE))
        self.assertLessEqual(len(live_link._compact(first)), 60_000)

    async def test_a_transcript_line_too_large_for_a_frame_comes_shortened_and_paging_moves_on(self):
        """One Claude line of 18 blocks of 20,000 characters outside the BMP is
        1.4 MB on disk but 4.3 MB once JSON escapes it: more than a frame holds.
        Over the relay, the first open and every poll get it shortened, marked
        where cut, and go on after it, never the same too-large page again
        (T-z5222)."""
        from imprint import agent_conversation, agent_messages, agents_live
        from test_agents_live import claude, prompt
        # cmd/relay.go takes messages up to 80 MiB; websockets' own default stops at 1 MiB.
        server = await serve(DroppingRelay().handler, '127.0.0.1', 0, max_size=None)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        self.endpoint = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
        a, _ = await self.linked()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'c.jsonl'
        blocks = [{'type': 'text', 'text': chr(0x1F600 + n) * 20_000} for n in range(18)]
        first, huge = prompt('Write it all out', 1_800_000_000.0), claude(
            'assistant', 1_800_000_010.0, id='m1', model='claude-opus-5-5', stop_reason='end_turn',
            usage={'input_tokens': 1, 'output_tokens': 1}, content=blocks)
        path.write_text(json.dumps(first) + '\n' + json.dumps(huge, ensure_ascii=False) + '\n', encoding='utf-8',
                        newline='\n')  # LF on Windows too: the expected ids are byte offsets
        line_at, end = len(json.dumps(first)) + 1, path.stat().st_size
        self.assertLess(end, 1_500_000)  # as Claude Code writes it, in UTF-8
        whole = agent_conversation.read(str(path), 'claude')
        whole.pop('raw')
        self.assertGreater(len(live_link._compact(whole)), live_link.FRAME_LIMIT)  # the reader's page would not fit

        def fits(part):
            self.assertLessEqual(len(live_link._compact(part)), live_link.TRAIL_ROOM)

        ids = lambda part: [e['id'] for e in part['entries']]  # noqa: E731
        huge_ids = [f'{line_at}:{n}' for n in range(18)]
        with patch.object(agents_live, 'transcript_for', return_value=(str(path), 'claude')), \
                patch.object(agent_messages, 'board_session_of', return_value=None):
            tail = await a.request('trail', {'agent': 'b1'})  # the first open
            polled = await a.request('trail', {'agent': 'b1', 'after': tail['next']})
            again = await a.request('trail', {'agent': 'b1', 'after': line_at})  # a poll from the line itself
            from_start = await a.request('trail', {'agent': 'b1', 'after': 0})
            earlier = await a.request('trail', {'agent': 'b1', 'before': tail['start']})
            with path.open('a', encoding='utf-8', newline='\n') as handle:
                handle.write(json.dumps(prompt('And then?', 1_800_000_020.0)) + '\n')
            later = await a.request('trail', {'agent': 'b1', 'after': again['next']})
        # The first open: the newest line shortened, its blocks marked where cut, and earlier ones to load.
        self.assertEqual(ids(tail), huge_ids)
        self.assertEqual((tail['start'], tail['next'], tail['more_before']), (line_at, end, True))
        self.assertTrue(any(e['text'].endswith(live_link.CUT_NOTE) for e in tail['entries']))
        self.assertTrue(all(e['text'].startswith(chr(0x1F600 + n)) for n, e in enumerate(tail['entries'])))
        # Polls from its end, or from the line itself, move on instead of failing at the same cursor.
        self.assertEqual((ids(polled), polled['next']), ([], end))
        self.assertEqual((ids(again), again['next']), (huge_ids, end))
        # A poll from the start keeps the prompt and leaves the line to the next poll.
        self.assertEqual((ids(from_start), from_start['next']), (['0:p'], line_at))
        self.assertEqual(ids(earlier), ['0:p'])
        self.assertEqual(ids(later), [f'{end}:p'])
        for part in (tail, polled, again, from_start, earlier, later):
            fits(part)

    async def test_a_message_backlog_too_large_for_a_frame_keeps_the_newest_and_paging_moves_on(self):
        """A device keeps up to 200 of the person's messages to an agent, each
        up to 4,000 characters: 88 of them outside the BMP are more than a frame
        holds once escaped, with no transcript entries at all. Over the relay
        the first open and every poll keep the newest messages, say how many
        older ones were left out, and give the transcript's entries the rest,
        paging on through them (T-z5222)."""
        from imprint import agent_activity, agent_messages, agents_live, config, tasks
        from test_agents_live import claude, prompt
        server = await serve(DroppingRelay().handler, '127.0.0.1', 0, max_size=None)  # as cmd/relay.go
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        self.endpoint = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
        a, _ = await self.linked()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data = Path(folder.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=data),
                        patch.object(tasks.actors, '_device', return_value='device-b'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': '', 'CLAUDE_CODE_SESSION_ID': '',
                                                'IMPRINT_CLIENT_SESSION': ''}),
                        patch.object(agent_activity, '_session_id', None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        board = 'conversation:7a1b2c3d-aaaa-bbbb-cccc-444455556666'
        agent_activity.start_session(str(data), 'default')
        agent_activity.name_client('claude-code', '1.0')
        agent_activity.set_board(board)
        for n in range(88):  # as the dashboard's message box sends them, each at the longest allowed
            agent_messages.send(board, chr(0x1F600 + n % 64) * agent_messages.TEXT_CHARS)
        sent = agent_messages.messages(board)
        self.assertEqual(len(sent), 88)
        self.assertGreater(len(live_link._compact(sent)), live_link.FRAME_LIMIT)  # alone more than a frame

        def fits(part):
            self.assertLessEqual(len(live_link._compact(part)), live_link.TRAIL_ROOM)

        def newest(part):
            """The page's messages are the newest ones, and it counts the rest."""
            kept = part['messages']
            self.assertGreater(len(kept), 10)
            self.assertEqual([m['id'] for m in kept], [m['id'] for m in sent[-len(kept):]])
            self.assertEqual(part['messages_left_out'], 88 - len(kept))
            return len(kept)

        ids = lambda part: [e['id'] for e in part['entries']]  # noqa: E731
        blocks = lambda *ns: [f'{offsets[n]}:{b}' for n in ns for b in range(5)]  # noqa: E731
        with patch.object(agent_messages, 'board_session_of', return_value=board):
            # Without a transcript, and so without entries: the first open and a poll.
            with patch.object(agents_live, 'transcript_for', return_value=None):
                bare = [await a.request('trail', {'agent': 'b1'}),
                        await a.request('trail', {'agent': 'b1', 'after': 0})]
            # With entries: three lines of five 20,000-character blocks, 1.2 MB each once escaped,
            # which with the messages outgrow a frame.
            path = data / 'c.jsonl'
            lines = [prompt('Write it all out', 1_800_000_000.0)] + [claude(
                'assistant', 1_800_000_010.0 + n, id=f'm{n}', model='claude-opus-5-5', stop_reason='end_turn',
                usage={'input_tokens': 1, 'output_tokens': 1},
                content=[{'type': 'text', 'text': chr(0x1F680 + n) * 20_000}] * 5) for n in range(3)]
            path.write_text(''.join(json.dumps(line, ensure_ascii=False) + '\n' for line in lines), encoding='utf-8',
                            newline='\n')  # LF on Windows too: the offsets below count one byte per line end
            offsets, at = [], 0
            for line in lines:
                offsets.append(at)
                at += len((json.dumps(line, ensure_ascii=False) + '\n').encode())
            end = path.stat().st_size
            with patch.object(agents_live, 'transcript_for', return_value=(str(path), 'claude')):
                tail = await a.request('trail', {'agent': 'b1'})
                polls = [await a.request('trail', {'agent': 'b1', 'after': 0})]
                while polls[-1]['next'] < end and len(polls) < 5:
                    polls.append(await a.request('trail', {'agent': 'b1', 'after': polls[-1]['next']}))
                polls.append(await a.request('trail', {'agent': 'b1', 'after': end}))
        for part in bare:
            self.assertEqual((part['entries'], part['transcript']), ([], False))
        kept = {newest(part) for part in bare + [tail] + polls}
        self.assertEqual(len(kept), 1)  # the same messages on every page: the panel's list stays steady
        # The first open keeps its newest lines and offers the rest through Load earlier.
        self.assertEqual(ids(tail), blocks(2, 3))
        self.assertEqual((tail['start'], tail['next'], tail['more_before']), (offsets[2], end, True))
        # Polls from the start reach every line whole, in order, and the cursor reaches the end.
        self.assertEqual([e['id'] for part in polls for e in part['entries']],
                         ['0:p'] + blocks(1, 2, 3))
        self.assertEqual(len(polls), 3)
        self.assertEqual((polls[-2]['next'], polls[-1]['next'], polls[-1]['entries']), (end, end, []))
        self.assertFalse(any(e['text'].endswith(live_link.CUT_NOTE) for part in polls for e in part['entries']))
        for part in bare + [tail] + polls:
            fits(part)
        # A page that fits whole goes as it is, with no count.
        small = {**{key: value for key, value in polls[1].items() if key != 'messages_left_out'}, 'messages': sent[-3:]}
        self.assertEqual(live_link._fitted(small, polling=True), small)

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
        self.assertIn('device-b runs an older Istaryo', a.error)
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

    async def test_a_request_held_up_in_sending_still_waits_only_its_timeout(self):
        a, b = await self.linked()
        loop = asyncio.get_running_loop()
        ws, drain = a._channel.ws, a._channel.ws.drain

        async def full():
            await asyncio.sleep(slack(1))
            await drain()

        async def times_out(case):
            began = loop.time()
            with self.assertRaisesRegex(LinkError, 'did not answer in time'):  # bounded: a wrong wait fails, not hangs
                await asyncio.wait_for(a.request('live', timeout=0.1), slack(5))
            self.assertLess(loop.time() - began, 0.1 + slack(0.4), case)
            self.assertEqual(a._pending, {})
        async with a._send_lock:  # behind another frame that waits for room in the socket
            await times_out('behind another frame')
        with patch.object(ws, 'drain', full):  # its own frame, written, waits for room in the socket
            await times_out('waiting for room')
        # The frames kept their order: the link still reads both ways.
        self.assertTrue(a.online and b.online)
        self.assertEqual(ids(await a.request('live')), ['b1'])
        self.assertEqual(ids(await b.request('live')), ['a1'])

    async def test_a_late_watch_answer_is_reconciled_with_the_current_wish(self):
        a, b = await self.linked()
        applied, release = asyncio.Event(), asyncio.Event()
        asked = []
        watch, request = live_link.HANDLERS['watch'], a.request

        async def late(link, body):
            asked.append(body['on'])
            answer = await watch(link, body)
            if len(asked) == 1:
                applied.set()
                await release.wait()  # the remote side applied on, but its answer arrives too late
            return answer

        async def short(op, body=None, timeout=None):
            return await request(op, body, timeout=slack(0.1))

        with patch.dict(live_link.HANDLERS, {'watch': late}), patch.object(a, 'request', short), \
                patch.object(live_link, 'TICK', slack(0.05)):
            a.want_watch(True)
            await asyncio.wait_for(applied.wait(), slack(10))
            a.want_watch(False)  # the page closes while its watch-on request is still pending
            self.assertTrue(await until(lambda: 'did not answer' in a.error))
            release.set()
            self.assertTrue(await until(lambda: not b.watched and a.watching is False), asked)
            self.assertEqual(asked, [True, False])
            self.assertIsNone(a.report)
            # No more reconciliation once off is acknowledged, even after the late on answer.
            await asyncio.sleep(slack(0.2))
            self.assertEqual(asked, [True, False])
            a.want_watch(True)
            self.assertTrue(await until(lambda: b.watched and a.report is not None))
            self.assertEqual(asked, [True, False, True])

    async def test_a_pause_of_one_pair_on_either_device_hides_its_workspace_on_both(self):
        shown_a = report(A, [agent('a1', 'default'), agent('a2', 'private')])
        a, b = await self.linked(shown_a, BOTH)
        to_a, to_b = self.spy(a), self.spy(b)
        a.want_watch(True)
        b.want_watch(True)
        self.assertTrue(await until(lambda: ids(a.report) == ['b1', 'b2'] and ids(b.report) == ['a1', 'a2']))
        for pauses, other, frames in ((a, b, to_a), (b, a, to_b)):
            pauses.set_scope(ONE)  # p2 paused on one device only; p1 keeps the link
            self.assertEqual(pauses.workspaces, {'default'})
            self.assertEqual(len(ids(pauses.report)), 1)  # at once, whatever the other device sends meanwhile
            # The other device hears of it: it drops what it kept and sends that workspace no more.
            self.assertTrue(await until(lambda: other.workspaces == other.received == {'default'}), other.theirs)
            heard = time.time()
            self.assertEqual(len(ids(other.report)), 1)
            self.assertFalse(other.shares(agent('x', 'private')))
            self.assertTrue(other.shares(agent('x', 'default')))
            self.assertTrue(await until(lambda: any(m.get('push') == 'live' and m['at'] > heard for _, m in frames)))
            pushed = next(m for _, m in frames if m.get('push') == 'live' and m['at'] > heard)
            self.assertEqual(len(ids(pushed['body'])), 1, pushed)
            self.assertEqual(pushed['body']['counts']['waiting'], 0)
            frames.clear()
            self.assertEqual(len(ids(await pauses.request('live'))), 1)
            answer = next(m for _, m in frames if 'ok' in m)
            self.assertEqual(len(ids(answer['body'])), 1, answer)  # what it sent, not only what was kept
            self.assertEqual(len(ids(await other.request('live'))), 1)
            # Resumed, both show it again.
            pauses.set_scope(BOTH)
            self.assertTrue(await until(lambda: ids(a.report) == ['b1', 'b2'] and ids(b.report) == ['a1', 'a2']))
        self.assertTrue(a.online and b.online)
        self.assertEqual(self.relay.connections, 2)  # the link stayed throughout

    async def test_malformed_pairs_are_refused_and_the_link_stays(self):
        a, b = await self.linked()
        await a._send({'pairs': {'sends': 'p1'}})
        self.assertTrue(await until(lambda: a.refusals == 1))
        self.assertEqual(b.theirs, {'sends': {'p1'}, 'receives': {'p1'}, 'answers': set()})
        self.assertTrue(a.online and b.online)

    async def test_frames_it_cannot_read_are_refused_and_the_link_stays(self):
        a, b = await self.linked()
        since = (a.since, b.since)
        b.want_watch(True)
        self.assertTrue(await until(lambda: b.report is not None))
        odd = [agent('x', ['default']), agent('y', {'default': 1}), agent('a9', 'default')]
        unreadable = [
            {'id': ['x'], 'ok': True},            # an answer whose id is no dict key
            {'id': {'k': 1}, 'ok': False, 'error': 'no'},
            {'id': 'x' * 65, 'ok': True},
            {'id': 7, 'ok': True},
            {'id': 'abc', 'ok': 'yes'},           # ok that is not a boolean
            {'id': ['x'], 'op': 'live'},          # a request whose id is no dict key
            {'what': 1},                          # an unknown kind
        ]
        for count, frame in enumerate(unreadable, 1):
            await a._send(frame)
            self.assertTrue(await until(lambda: a.refusals == count), frame)
        await a._send_bytes(b'[' * 100_000)       # JSON nested past what Python reads
        self.assertTrue(await until(lambda: a.refusals == len(unreadable) + 1))
        # An answer nobody waits for (its request timed out) is dropped quietly.
        await a._send({'id': 'abc', 'ok': True, 'body': {}})
        # Agents whose workspace is no string are left out of a push and an answer.
        await a._send({'push': 'live', 'body': report(A, odd), 'at': time.time()})
        self.assertEqual(ids(b._taken(report(A, odd))), ['a9'])

        async def odd_live(link, body):
            return report(B, odd)
        with patch.dict(live_link.HANDLERS, {'live': odd_live}):
            self.assertEqual(ids(await a.request('live')), ['a9'])
        # The same connection still answers both ways, and keeps the watch.
        self.assertEqual(ids(await a.request('live')), ['b1'])
        self.assertEqual(ids(await b.request('live')), ['a1'])
        self.assertTrue(await until(lambda: ids(b.report) == ['a1']))
        self.assertEqual(a.refusals, len(unreadable) + 1)
        self.assertEqual(b.refusals, 0)
        self.assertTrue(a.online and b.online)
        self.assertEqual((a.since, b.since), since)
        self.assertEqual(self.relay.connections, 2)

    async def test_a_relay_restart_brings_the_link_back_at_once_and_other_closes_keep_the_backoff(self):
        """ADR 0416: after 1012 both devices come back within seconds,
        whatever their backoff; a link that drops (1006) backs off as before."""
        a, b = await self.linked()
        with patch.object(live_link, 'BACKOFF', (30,)), \
                patch.object(live_link.sync_ws, 'restart_delay', return_value=0.05) as delay:
            since = a.since
            await self.relay.drop(1012)
            self.assertTrue(await until(lambda: a.online and b.online and a.since != since, seconds=5), (a.error, b.error))
            self.assertGreaterEqual(delay.call_count, 2)
            calls, connections = delay.call_count, self.relay.connections
            self.relay.cut()
            await asyncio.sleep(1.5)
            self.assertFalse(a.online or b.online)
            self.assertEqual((delay.call_count, self.relay.connections), (calls, connections))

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


class CallTests(unittest.TestCase):
    def test_a_caller_that_is_called_off_stops_waiting_for_the_answer(self):
        """The dashboard server stops within seconds although a linked device is silent."""
        class CalledOff(Exception):
            pass
        loop, cancelled = asyncio.new_event_loop(), threading.Event()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()

        async def silent(*_):
            try:
                await asyncio.sleep(60)
            finally:
                cancelled.set()

        def called_off():
            raise CalledOff
        try:
            began = time.monotonic()
            with patch.object(live_link, '_loop', loop), patch.object(live_link, 'request', silent), \
                    self.assertRaises(CalledOff):
                live_link.call('device-b', 'claim', timeout=60, on_wait=called_off)
            self.assertLess(time.monotonic() - began, slack(10))
            self.assertTrue(cancelled.wait(slack(10)))  # nothing goes on waiting behind it
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(slack(10))
            loop.close()


class PlanTests(unittest.TestCase):
    def test_a_pair_both_ways_gets_a_link_in_a_room_of_its_own(self):
        found = plans([pair('p1', B)], A)
        plan, pairs = found[B]
        self.assertEqual((plan.provider, plan.secret, plan.relay, plan.hostname), (True, 'p1' * 4, 'wss://relay.example', 'host-b'))
        self.assertEqual(pairs, ONE)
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
        self.assertEqual(found[B][1], Scope((('p1', 'mine'),), (('p2', 'default'),), receive_only=(('p2', 'theirs'),)))
        self.assertEqual(found[B][1].told(), {'sends': ['p1'], 'receives': ['p2'], 'answers': []})
        # A paused pair keeps the room (the other device may not know of the pause) but shares nothing.
        found = plans([pair('p1', B, enabled=False, workspace='one'), pair('p2', B, workspace='two'),
                       pair('p0', B, state='forget_pending')], A)
        self.assertEqual(found[B][0].room, room_for(pair('p1', B)))
        self.assertEqual(found[B][1], Scope((('p2', 'two'),), (('p2', 'default'),)))

    def test_a_link_shows_and_takes_only_pairs_both_devices_have_on_in_their_direction(self):
        plan = plans([pair('p1', B)], A)[B][0]
        link = Link(plan, scope(('p1', 'default', 'theirs1'), ('p2', 'private', 'theirs2')), identity(A))
        self.assertEqual((link.workspaces, link.received), (set(), set()))  # down: nothing either way
        # The other device paused p2 for sending and p1 for receiving, or is paired so.
        link.theirs = {'sends': frozenset({'p2'}), 'receives': frozenset({'p1'})}
        self.assertEqual((link.workspaces, link.received), ({'default'}, {'theirs2'}))
        link.report = report(B, [agent('b1', 'theirs1'), agent('b2', 'theirs2', 'waiting')])
        link.set_scope(scope(('p1', 'default', 'theirs1')))  # this device paused p2
        self.assertEqual((link.workspaces, link.received), ({'default'}, set()))
        self.assertEqual(link.report['agents'], [])
        self.assertEqual(link.report['counts']['waiting'], 0)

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
        self.assertEqual((link.plan.room, link.scope), (room_for(pair('p1', B)), ONE))
        records[0] = None  # a busy database keeps the links as they are
        live_link.recheck()
        await asyncio.sleep(0.1)
        self.assertIs(live_link._links.get(B), link)
        # Pausing one of two pairs keeps the link and narrows what it carries.
        records[0] = [pair('p1', B), pair('p2', B, workspace='private')]
        live_link.recheck()
        self.assertTrue(await until(lambda: len(link.scope.sends) == 2))
        records[0] = [pair('p1', B), pair('p2', B, workspace='private', enabled=False)]
        live_link.recheck()
        self.assertTrue(await until(lambda: link.scope == ONE))
        self.assertIs(live_link._links.get(B), link)
        for changed in ({'enabled': False}, {'state': 'forget_pending'}, {'direction': 'receive'}, None):
            records[0] = [pair('p1', B)]
            live_link.recheck()
            self.assertTrue(await until(lambda: bool(live_link.peers())))
            records[0] = [] if changed is None else [{**records[0][0], **changed}]  # None: removed
            live_link.recheck()  # what sync_pairs.cancel_peer does after a pause, forget or remove
            self.assertTrue(await until(lambda: not live_link.peers(), 2), changed)

    async def test_live_shows_a_linked_devices_agents_and_has_it_push_only_while_polled(self):
        """/api/agents/live (T-gcx0k): each request asks the linked devices to
        push for WATCH_LEASE seconds; their agents show under ``devices``, and
        the pushes stop once the requests do."""
        from imprint import agents_live
        # Slow imports, off the loop the links run on.
        api_module, client_module = await asyncio.to_thread(
            lambda: tuple(map(importlib.import_module, ('imprint.api', 'fastapi.testclient'))))
        app, TestClient = api_module.app, client_module.TestClient
        relay = DroppingRelay()
        server = await serve(relay.handler, '127.0.0.1', 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        endpoint = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        here = {'now': time.time(), 'device': A, 'agents': [], 'prompts': [], 'today': [],
                'others': [{'name': 'agent-b1', 'client': 'claude-code', 'device': B, 'task': 'T-b1', 'title': 'Shown'},
                           {'name': 'quill', 'client': 'codex', 'device': B, 'task': 'T-quill', 'title': 'Not shared'}],
                'counts': {'needs_answer': 0, 'waiting': 0, 'working': 0, 'idle': 0, 'others': 2}}
        task = {'id': 'T-b1', 'title': 'Shown', 'status': 'in_progress', 'role': 'working', 'stalling': False, 'next': None,
                'checkpoint_at': None}
        theirs = report(B, [{**agent('b1', 'default'), 'task': task, 'started_at': 1.0}, agent('b2', 'private', 'waiting')])
        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': temp.name}),
                     patch.object(sync_pairs, 'pairs', return_value=[{**pair('p1', B), 'relay': endpoint}]),
                     patch.object(live_link.sync_ws, 'get_device_identity', return_value=identity(A)),
                     patch.object(live_link, 'PUSH_EVERY', 0.2), patch.object(live_link, 'BACKOFF', (0.1,)),
                     patch.object(live_link, 'WATCH_LEASE', 1.0), patch.object(live_link, '_wanted_until', 0.0),
                     patch.object(agents_live, 'live', return_value=here)):
            item.start()
            self.addCleanup(item.stop)
        worker = asyncio.create_task(live_link.manage(tick=0.05))
        self.addAsyncCleanup(self._stop, worker)
        other = Link(plans([{**pair('p1', A), 'relay': endpoint}], B)[A][0], ONE, identity(B), report=lambda: theirs)
        running = asyncio.create_task(other.run())
        self.addAsyncCleanup(self._end, running)
        self.assertTrue(await until(lambda: other.online and live_link.peers() and live_link.peers()[0]['online']),
                        live_link.peers())
        await asyncio.sleep(0.3)
        self.assertFalse(other.watched)  # no page polls: nothing is pushed
        api = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))

        async def poll():
            answer = await asyncio.to_thread(api.get, '/api/agents/live')
            self.assertEqual(answer.status_code, 200, answer.text)
            return answer.json()

        first = await poll()
        # Named as the other device names itself in its live hello.
        self.assertEqual([(d['fingerprint'], d['name'], d['online']) for d in first['devices']],
                         [(B, socket.gethostname(), True)])
        seen = first
        deadline = time.monotonic() + slack(10)
        while not seen['devices'][0]['agents'] and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            seen = await poll()
        self.assertTrue(other.watched)
        [device] = seen['devices']
        self.assertEqual([a['id'] for a in device['agents']], ['b1'])  # only what the pair shares
        self.assertEqual(device['agents'][0]['task']['id'], 'T-b1')
        self.assertEqual([o['task'] for o in seen['others']], ['T-quill'])  # shown as an agent, not as a holder
        self.assertEqual(seen['counts']['others'], 2)
        # The page closes: within the lease the other device stops pushing, and its agents leave.
        self.assertTrue(await until(lambda: not other.watched, 5))
        self.assertTrue(await until(lambda: live_link.peers()[0]['report'] is None))  # once the stop is answered
        self.assertTrue(live_link.peers()[0]['online'])  # the link itself stays

    async def test_remote_conversation_forwards_trail_and_says_when_offline(self):
        """/api/agents/remote/.../conversation (T-z5222): forwards ``trail`` through
        the link, refuses an agent the peer does not share, and 503 when offline."""
        from imprint import agents_live
        api_module, client_module = await asyncio.to_thread(
            lambda: tuple(map(importlib.import_module, ('imprint.api', 'fastapi.testclient'))))
        app, TestClient = api_module.app, client_module.TestClient
        relay = DroppingRelay()
        server = await serve(relay.handler, '127.0.0.1', 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        endpoint = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        part = {'client': 'claude', 'entries': [{'kind': 'prompt', 'id': '0:p', 'at': 1.0, 'text': 'hi'}],
                'start': 0, 'next': 10, 'size': 10, 'more_before': False, 'messages': [], 'transcript': True}
        theirs = report(B, [agent('b1', 'default'), agent('b2', 'private'), agent('b3', 'default')])

        def conversation(agent_id, **_):
            if agent_id == 'b3':
                raise OSError('I/O operation on closed file')
            return part

        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': temp.name}),
                     patch.object(sync_pairs, 'pairs', return_value=[{**pair('p1', B), 'relay': endpoint}]),
                     patch.object(live_link.sync_ws, 'get_device_identity', return_value=identity(A)),
                     patch.object(live_link, 'PUSH_EVERY', 0.2), patch.object(live_link, 'BACKOFF', (0.1,)),
                     patch.object(live_link, '_wanted_until', 0.0),
                     patch.object(agents_live, 'conversation', side_effect=conversation)):
            item.start()
            self.addCleanup(item.stop)
        worker = asyncio.create_task(live_link.manage(tick=0.05))
        self.addAsyncCleanup(self._stop, worker)
        other = Link(plans([{**pair('p1', A), 'relay': endpoint}], B)[A][0], ONE, identity(B), report=lambda: theirs)
        running = asyncio.create_task(other.run())
        self.addAsyncCleanup(self._end, running)
        self.assertTrue(await until(lambda: other.online and live_link.peers() and live_link.peers()[0]['online']),
                        live_link.peers())
        api = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))

        def get(path):
            return api.get(path)

        ok = await asyncio.to_thread(get, f'/api/agents/remote/{B}/b1/conversation')
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()['entries'][0]['text'], 'hi')
        refused = await asyncio.to_thread(get, f'/api/agents/remote/{B}/b2/conversation')
        self.assertEqual(refused.status_code, 404, refused.text)
        self.assertIn('not shared', refused.json()['error'])
        unknown = await asyncio.to_thread(get, f'/api/agents/remote/{B}/nobody/conversation')
        self.assertEqual(unknown.status_code, 404, unknown.text)
        # That device's own failure is its answer, not an offline device, whatever its words.
        failed = await asyncio.to_thread(get, f'/api/agents/remote/{B}/b3/conversation')
        self.assertEqual(failed.status_code, 502, failed.text)
        self.assertIn('closed file', failed.json()['error'])
        self.assertNotIn('offline', failed.json())
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        self.assertTrue(await until(lambda: live_link.peers() and not live_link.peers()[0]['online']))
        offline = await asyncio.to_thread(get, f'/api/agents/remote/{B}/b1/conversation')
        self.assertEqual(offline.status_code, 503, offline.text)
        self.assertTrue(offline.json().get('offline'))
        self.assertIn('offline', offline.json()['error'].lower())

    @staticmethod
    async def _end(task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _stop(self, worker):
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.assertEqual(live_link.peers(), [])


DEVICE = '''
import asyncio, contextlib, json, subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from imprint import live_link
mode, peer, shown = sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
got = {}  # the last report and answer as the other device sent them, before this one keeps its part
dispatch = live_link.Link._dispatch


async def record(link, message):
    if message.get('push') == 'live':
        got['push'] = message['body']
    elif message.get('ok') is True and isinstance(message.get('body'), dict) and 'agents' in message['body']:
        got['answer'] = message['body']
    await dispatch(link, message)
live_link.Link._dispatch = record


def say(**event):
    print(json.dumps(event), flush=True)


def ids(report):
    return [x['id'] for x in report['agents']]


async def main():
    if mode == 'serve_hosted':
        from imprint.hosted import clients, sessions

        class ACP:
            def respond(self, request, result):
                say(event='acp', request=request, result=result)

        session = sessions.Session(clients.CURSOR, 'fixture', 'default', None, None)
        session.conn = ACP()
        sessions._sessions[session.id] = session
        session.record.prompt('Open the hosted record')
        session._permission('permission', {
            'toolCall': {'title': 'Read fixture', 'kind': 'read'},
            'options': [{'optionId': 'read-once', 'name': 'Allow once', 'kind': 'allow_once'}],
        })
        session._asked('question', 'cursor/ask_question', {'questions': [
            {'id': 'colour', 'prompt': 'Which colour?', 'options': [
                {'id': 'blue', 'label': 'Blue'}, {'id': 'green', 'label': 'Green'},
            ]},
        ]})
        say(event='fixture', agent=session.id)
        await live_link.run()  # the dashboard server's real Live report
        return
    if mode == 'serve_control':
        from imprint import agent_activity, config, permission_prompts, processes, tasks
        from imprint.dispatch import store
        board = 'conversation:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        sid = agent_activity.start_session(None, 'default')
        agent_activity.name_client('claude-code', '2.1')
        agent_activity.set_board(board)
        task = tasks.create('Fixture task', project='fixture', acceptance=['x'], status='ready', workspace='default')
        tasks.claim(task['id'], actor=tasks.agent(board, client='claude-code'), workspace='default')
        payload = {'session_id': board.split(':')[1], 'tool_name': 'Bash', 'tool_input': {'command': 'printf hello'}}
        data = config.get_data_dir()
        waiter = asyncio.create_task(asyncio.to_thread(permission_prompts.wait, payload, data, 40))
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(50)'], start_new_session=True)
        try:
            store.add({'id': 'fixture-run', 'workspace': 'default', 'task': task['id'], 'project': 'fixture',
                       'title': 'Fixture task', 'role': 'work', 'client': 'claude-code',
                       'session': board,
                       'pid': child.pid, 'pid_started': processes.started(child.pid)})
            while not (prompts := permission_prompts.pending(data)):
                await asyncio.sleep(.02)
            shown['agents'][0].update(id=sid, prompts=prompts, dispatched={'run': 'fixture-run'})
            say(event='fixture', agent=sid, prompt=prompts[0]['id'], task=task['id'], board=board)
            async def observe():
                say(event='hook_output', body=await waiter)
                say(event='child_exit', code=await asyncio.to_thread(child.wait))
            await asyncio.gather(live_link.run(report=lambda: shown), observe())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        return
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
    if mode == 'dashboard':
        from fastapi.testclient import TestClient
        from imprint import dashboard_auth
        from imprint.api import app

        # manage() is already running on this device; leave app lifespan off.
        with contextlib.closing(TestClient(app, base_url='http://127.0.0.1:8420',
                                           client=('127.0.0.1', 1234))) as api:
            api.headers[dashboard_auth.HEADER] = app.state.dashboard_secret
            while line := await asyncio.to_thread(sys.stdin.readline):
                op, body = json.loads(line)
                base = f"/api/agents/remote/{peer}/{body.pop('agent')}"
                if op == 'answer':
                    response = await asyncio.to_thread(api.post, f'{base}/actions/answer', json=body)
                else:
                    path = '/api/agents/live' if op == 'live' else f'{base}/conversation'
                    response = await asyncio.to_thread(api.get, path, params=body)
                say(event='reply', status=response.status_code, body=response.json())
        return
    if mode == 'control':
        while True:
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                return
            op, body = json.loads(line)
            try:
                answer = state().get('answer_workspaces') if op == 'scope' else await live_link.request(peer, op, body)
                say(event='reply', body=answer)
            except live_link.LinkError as error:
                say(event='reply', error=str(error))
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
    # trail (T-z5222): a shared agent's conversation page, and a refuse for an unknown one.
    say(event='trail', body=await live_link.request(peer, 'trail', {'agent': 'b1'}))
    try:
        await live_link.request(peer, 'trail', {'agent': 'nobody'})
    except live_link.LinkError as error:
        say(event='trail_refused', error=str(error))
    say(event='ready')
    await asyncio.to_thread(sys.stdin.readline)  # the test paused one pair on this device
    link = live_link._links[peer]
    await until(lambda: len(link.scope.sends) == 1)
    await until(lambda: 'push' in got and ids(got['push']) == ['b1'])  # the other device heard
    kept, answer = state()['report'], await live_link.request(peer, 'live')
    say(event='narrowed', pushed=got['push'], kept=kept, answer=answer, sent=got['answer'])
    await until(lambda: not state().get('online'))  # the test pauses the other device's pairs
    say(event='offline', error=state().get('error'))

asyncio.run(main())
'''


P1, P2 = '1f' * 16, '3a' * 16


class TwoDeviceTests(unittest.TestCase):
    def setUp(self):
        from imprint import agent_activity
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # agent_activity keeps one process-wide connection, opened on the first device's
        # data folder this test touches: close it before the folder goes (Windows cannot
        # delete an open database), and drop any earlier test's.
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        root = Path(temp.name)
        self.relay = self._relay()
        self.env = {}
        for me, peer in ((A, B), (B, A)):
            data = root / me
            data.mkdir()
            (data / 'device_id.txt').write_text(me + '\n')
            self.env[me] = {**os.environ, 'IMPRINT_DATA_DIR': str(data), 'IMPRINT_WORKSPACE': 'default'}
            with self._as(me):
                for id_, workspace in ((P1, 'default'), (P2, 'private')):
                    sync_pairs.save({'id': id_, 'room': 'paired_' + id_[::-1], 'secret': SECRET, 'workspace': workspace,
                                     'remote_workspace': workspace, 'relay': self.relay, 'direction': 'both',
                                     'peer': {**identity(peer)}, 'enabled': True, 'state': 'active',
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
                                 str(slack(60))], env=self.env[me], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is not None or (proc.kill(), proc.communicate()))
        return proc

    def _events(self, proc, until):
        events = []
        while not events or events[-1]['event'] not in (until, 'timeout'):
            line = proc.stdout.readline()
            self.assertTrue(line, proc.stderr.read() if proc.poll() is not None else 'no output')
            events.append(json.loads(line))
        return events

    def test_remote_live_and_answers_for_a_hosted_cursor_session(self):
        from imprint import config, permission_prompts

        server = self._start(A, 'serve_hosted', B, {})
        sid = self._events(server, 'fixture')[-1]['agent']
        viewer = self._start(B, 'dashboard', A, {})
        self._events(viewer, 'online')

        def request(op, body=None, *, status=200):
            viewer.stdin.write(json.dumps([op, {'agent': sid, **(body or {})}]) + '\n')
            viewer.stdin.flush()
            reply = self._events(viewer, 'reply')[-1]
            self.assertEqual(reply['status'], status, reply['body'])
            return reply['body']

        deadline = time.monotonic() + slack(15)
        while True:
            [device] = request('live')['devices']
            if device['agents']:
                break
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        self.assertEqual(device['fingerprint'], A)
        self.assertEqual(device['answer_workspaces'], [])
        [card] = device['agents']
        self.assertEqual((card['id'], card['client'], card['state']), (sid, 'cursor-hosted', 'needs_answer'))
        self.assertTrue(card['hosted'])
        prompts = {p['kind']: p for p in card['prompts']}
        permission, question = prompts['permission']['id'], prompts['question']['id']
        self.assertEqual(prompts['permission']['options'][0]['name'], 'Allow once')
        self.assertEqual(prompts['question']['questions'][0]['question'], 'Which colour?')
        trail = request('trail')
        self.assertEqual(trail['entries'][0]['text'], 'Open the hosted record')

        allow = {'prompt': permission, 'answer': {'decision': 'allow'}}
        choose = {'prompt': question, 'answer': {'decision': 'answer', 'answers': [{'options': [1]}]}}
        for action in (allow, choose):
            self.assertIn("doesn't let device-b answer", request('answer', action, status=409)['error'])
        with self._as(A):
            self.assertEqual({p['id'] for p in permission_prompts.pending(config.get_data_dir()) if not p.get('answered')},
                             {permission, question})
            sync_pairs.set_lets_peer_answer(P1, True)

        self.assertEqual(request('answer', allow)['state'], 'delivered')
        approval = self._events(server, 'acp')[-1]
        self.assertEqual(approval['result'], {'outcome': {'outcome': 'selected', 'optionId': 'read-once'}})
        self.assertEqual(request('answer', choose)['state'], 'delivered')
        choice = self._events(server, 'acp')[-1]
        self.assertEqual(choice['result'], {'outcome': {'outcome': 'answered', 'answers': [
            {'questionId': 'colour', 'selectedOptionIds': ['green']},
        ]}})
        self.assertIn('no longer pending', request('answer', choose, status=409)['error'])
        with self._as(A), self.assertRaisesRegex(LookupError, 'answered already'):
            permission_prompts.answer(config.get_data_dir(), permission, {'decision': 'deny'})
        changed = request('trail', {'after': trail['next']})['entries']
        self.assertEqual([entry['text'] for entry in changed if entry['kind'] == 'permission'],
                         ['You chose Allow once from device-b', 'You answered: Green from device-b'])

    def test_remote_actions_require_the_matching_local_pair_grant_and_record_the_asking_device(self):
        from imprint import agent_messages, config, permission_prompts, tasks
        from imprint.dispatch import store

        server = self._start(A, 'serve_control', B, REPORT_B)
        fixture = self._events(server, 'fixture')[-1]
        viewer = self._start(B, 'control', A, REPORT_A)
        self._events(viewer, 'online')
        sid, prompt = fixture['agent'], fixture['prompt']
        actions = [
            ('answer', {'prompt': prompt, 'answer': {'decision': 'allow'}, 'remote_device': 'forged'}),
            ('message', {'text': 'Check the fixture', 'remote_device': 'forged'}),
            ('stop', {'run': 'fixture-run', 'remote_device': 'forged'}),
        ]

        def request(op, body=None, *, target=sid):
            viewer.stdin.write(json.dumps([op, {**(body or {}), 'agent': target}]) + '\n')
            viewer.stdin.flush()
            return self._events(viewer, 'reply')[-1]

        self.assertEqual(request('scope')['body'], [])
        for op, body in actions:
            self.assertIn("doesn't let device-b answer", request(op, body)['error'])
        with self._as(A):
            self.assertFalse(permission_prompts.pending(config.get_data_dir())[0].get('answered'))
            self.assertEqual(agent_messages.messages(fixture['board']), [])
            self.assertIsNone(store.get('fixture-run')['stop_reason'])
            self.assertEqual(tasks.get(fixture['task'], workspace='default')['comments'], [])
            sync_pairs.set_lets_peer_answer(P2, True)
        self.assertIn("doesn't let", request(*actions[0])['error'])
        with self._as(A):
            sync_pairs.set_lets_peer_answer(P1, True)
        deadline = time.monotonic() + slack(8)
        while request('scope')['body'] != ['default', 'private']:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        self.assertIn('not shared', request('message', {'text': 'hello'}, target='nobody')['error'])
        self.assertIn('no longer pending', request('answer', {'prompt': 'some-other-prompt', 'answer': {}})['error'])
        self.assertIn('does not belong', request('stop', {'run': 'some-other-run'})['error'])
        with self._as(A):
            sync_pairs.set_lets_peer_answer(P2, False)
        self.assertIn("doesn't let", request('message', {'text': 'hello'}, target='b2')['error'])
        self.assertEqual(request(*actions[0])['body']['state'], 'delivered')
        self.assertEqual(self._events(server, 'hook_output')[-1]['body']['hookSpecificOutput']['decision']['behavior'], 'allow')
        self.assertEqual(request(*actions[1])['body']['message']['text'], 'From device-b: Check the fixture')
        trail = request('trail')['body']
        self.assertEqual(trail['remote_actions'][0]['text'], 'Answered from device-b')
        self.assertEqual(trail['messages'][0]['text'], 'From device-b: Check the fixture')
        self.assertEqual(request(*actions[2])['body'], {'stopped': True})
        self.assertNotEqual(self._events(server, 'child_exit')[-1]['code'], 0)
        self.assertIn('Stop requested from device-b', [a['text'] for a in request('trail')['body']['remote_actions']])
        with self._as(A):
            comments = tasks.get(fixture['task'], workspace='default')['comments']
            self.assertEqual([comment['text'] for comment in comments], ['From device-b: Check the fixture'])
            self.assertEqual(store.get('fixture-run')['stop_reason'], 'was stopped by the person from device-b')
            sync_pairs.set_lets_peer_answer(P1, False)
        self.assertIn("doesn't let", request(*actions[1])['error'])
        with self._as(B):
            self.assertFalse(sync_pairs.get(P1).get('lets_peer_answer', False))

    @contextlib.contextmanager
    def _linked_here(self, me):
        """This process as device ``me``, its live links running as the dashboard server runs them."""
        async def links(loops, ready):
            loops.append((asyncio.get_running_loop(), asyncio.current_task()))
            ready.set()
            with contextlib.suppress(asyncio.CancelledError):
                await live_link.run(report=lambda: REPORT_B)

        with self._as(me):
            loops, ready = [], threading.Event()
            thread = threading.Thread(target=lambda: asyncio.run(links(loops, ready)), daemon=True)
            thread.start()
            self.assertTrue(ready.wait(10))
            try:
                yield
            finally:
                loop, task = loops[0]
                loop.call_soon_threadsafe(task.cancel)
                thread.join(slack(10))

    def _one_task_on_both(self) -> str:
        from imprint import tasks
        with self._as(A):
            task = tasks.create('Ship it', project='shop', status='ready', acceptance=['ok'])['id']
            shared = tasks.sync_export(list(tasks.sync_manifest()))
        with self._as(B):
            tasks.sync_import(shared)
        return task

    def _claim(self, me, task, name):
        from imprint import tasks
        with self._as(me):
            tasks.claim(task, actor=tasks.agent(f'dispatch:{name}', client='codex'))

    def test_a_claim_reaches_a_linked_device_at_once_although_sync_never_ends(self):
        from imprint import tasks
        from imprint.dispatch import claimcheck
        task = self._one_task_on_both()
        with self._as(B):
            sync_pairs.update(P1, last_seen=time.time() - 30, last_error='The sync made no progress for 10 minutes')
            self.assertIn('made no progress', claimcheck.hold_reason('default'))  # no link yet
        self._start(A, 'serve', B, REPORT_B)
        with self._linked_here(B):
            self.assertTrue(_soon(lambda: live_link.takes_claims(A, P1)))
            self.assertIsNone(claimcheck.hold_reason('default'))  # the link carries it whatever sync does
            self._claim(B, task, 'ours')
            began = time.monotonic()
            self.assertEqual(claimcheck.confirm(task, 'default', 'dispatch:ours', time.time()), (claimcheck.HELD, None))
            self.assertLess(time.monotonic() - began, slack(5))
            self.assertIsNone(sync_pairs.get(P1).get('exchange_requested'))  # no sync was asked for
        with self._as(A):  # the other device holds it now, live, and refuses its own session
            self.assertEqual(tasks.get(task)['holder']['session'], 'dispatch:ours')
            with self.assertRaises(PermissionError):
                tasks.claim(task, actor=tasks.agent('dispatch:theirs', client='codex'))

    def test_an_earlier_claim_on_a_linked_device_wins_before_anything_starts(self):
        from imprint.dispatch import claimcheck
        task = self._one_task_on_both()
        self._claim(A, task, 'theirs')
        time.sleep(0.02)  # the Board's clock orders by the millisecond
        self._claim(B, task, 'ours')
        self._start(A, 'serve', B, REPORT_B)
        with self._linked_here(B):
            self.assertTrue(_soon(lambda: live_link.takes_claims(A, P1)))
            self.assertEqual(claimcheck.confirm(task, 'default', 'dispatch:ours', time.time())[0], claimcheck.LOST)

    def test_a_session_at_work_there_is_not_taken_over_although_no_sync_brought_its_renewals(self):
        from imprint import config, tasks
        from imprint.dispatch import dispatched
        task = self._one_task_on_both()
        self._claim(A, task, 'theirs')
        with self._as(A):
            shared = tasks.sync_export(list(tasks.sync_manifest()))
        with self._as(B):
            tasks.sync_import(shared)
            conn = sqlite3.connect(config.tasks_db_path('default'))
            conn.execute('UPDATE leases SET received_at = received_at - 960')
            conn.commit()
            conn.close()
            state = tasks.get(task)
            self.assertTrue(state['stale'])
        with self._as(A):
            tasks.renew('dispatch:theirs')  # at work, as its server says every minute
        self._start(A, 'serve', B, REPORT_B)
        with self._linked_here(B):
            sync_pairs.update(P1, last_seen=time.time() - 30, last_error='The sync made no progress for 10 minutes')
            self.assertTrue(_soon(lambda: live_link.takes_claims(A, P1)))
            with self.assertRaisesRegex(PermissionError, 'still at work'):
                dispatched.still_stale(state, 'default')
            self.assertFalse(tasks.get(task)['stale'])

    def test_a_claims_answer_brings_the_blockers_made_there(self):
        from imprint import tasks
        from imprint.dispatch import claimcheck
        task = self._one_task_on_both()
        with self._as(A):
            first = tasks.create('Do this first', project='shop', status='ready', acceptance=['ok'])['id']
            tasks.link(task, add_blockers=[first])
        self._start(A, 'serve', B, REPORT_B)
        with self._linked_here(B):
            self.assertTrue(_soon(lambda: live_link.takes_claims(A, P1)))
            self._claim(B, task, 'ours')
            self.assertEqual(claimcheck.confirm(task, 'default', 'dispatch:ours', time.time()), (claimcheck.HELD, None))
            self.assertEqual(tasks.get(task)['open_blockers'], [first])

    def test_a_claim_is_not_answered_once_the_pair_was_paused_meanwhile(self):
        from types import SimpleNamespace
        from imprint.tasks import travel
        task = self._one_task_on_both()
        link = SimpleNamespace(theirs={'sends': frozenset({P1}), 'receives': frozenset({P1})},
                               plan=SimpleNamespace(fingerprint=B))
        real = travel.store

        def paused(*args, **kwargs):
            real(*args, **kwargs)
            sync_pairs.set_enabled(P1, False)
        with self._as(A), patch.object(travel, 'store', paused):
            uid = travel.uid(task)
            with self.assertRaisesRegex(LinkError, 'no longer active'):
                live_link._take_claim(link, {'pair': P1, 'task': uid, 'records': travel.records(uid)})

    def test_a_claim_is_taken_only_for_its_own_task_and_through_a_pair_both_devices_have_on(self):
        from imprint import tasks
        from imprint.tasks import travel
        task = self._one_task_on_both()
        with self._as(B):
            uid, other = travel.uid(task), tasks.create('Another', project='shop')['id']
            mine, strange = travel.records(uid), travel.records(travel.uid(other))
        self._start(A, 'serve', B, REPORT_B)
        with self._linked_here(B):
            self.assertTrue(_soon(lambda: live_link.takes_claims(A, P1)))
            for body in ({'pair': P1, 'task': uid, 'records': strange}, {'pair': P1, 'task': uid, 'records': 'x'},
                         {'pair': P1, 'task': None, 'records': mine}, {'pair': 'nope', 'task': uid, 'records': mine},
                         {'pair': P1, 'task': uid, 'records': [{'type': 'setting', 'key': 'autonomy', 'value': 'off',
                                                                'updated_at': time.time()}]}):
                with self.subTest(body=str(body)[:60]), self.assertRaises(live_link.Refused):
                    live_link.call(A, 'claim', body)
            with self._as(A):  # paused there: refused although this device has not heard of it yet
                sync_pairs.set_enabled(P1, False)
            with self.assertRaises(live_link.LinkError):
                live_link.call(A, 'claim', {'pair': P1, 'task': uid, 'records': mine})
        with self._as(A):
            self.assertNotIn(other, [t['id'] for t in tasks.listing()])

    def test_the_watching_device_gets_a_report_every_3_seconds_and_answers_until_the_pairs_are_paused(self):
        self._start(A, 'serve', B, REPORT_B)
        watcher = self._start(B, 'watch', A, REPORT_A)
        events = self._events(watcher, 'ready')
        self.assertEqual([e['event'] for e in events],
                         ['online', 'report', 'report', 'report', 'answer', 'refused',
                          'trail', 'trail_refused', 'ready'], events)
        reports = [e for e in events if e['event'] == 'report']
        for earlier, later in zip(reports, reports[1:]):
            self.assertGreater(later['at'] - earlier['at'], live_link.PUSH_EVERY - 0.5)
            self.assertLess(later['at'] - earlier['at'], live_link.PUSH_EVERY + slack(1.5))
        for shown in [e['report'] for e in reports] + [events[4]['body']]:
            self.assertEqual([x['id'] for x in shown['agents']], ['b1', 'b2'])  # its no-workspace agent stays
            self.assertNotIn('others', shown)
        self.assertIn("unknown op 'nope'", events[5]['error'])
        trail = events[6]['body']
        self.assertEqual(trail['client'], None)  # no real transcript in this process
        self.assertEqual(trail['entries'], [])
        self.assertFalse(trail['transcript'])
        self.assertIn('not shared', events[7]['error'])
        # Pausing one pair on the watching device only: the other device, told over the link, sends
        # neither reports nor answers with that pair's workspace, and the link stays.
        with self._as(B):
            sync_pairs.set_enabled(P2, False)
        watcher.stdin.write('paused\n')
        watcher.stdin.flush()
        narrowed = self._events(watcher, 'narrowed')
        self.assertEqual([e['event'] for e in narrowed], ['narrowed'], narrowed)
        for key in ('pushed', 'kept', 'answer', 'sent'):
            self.assertEqual([x['id'] for x in narrowed[0][key]['agents']], ['b1'], key)
        with self._as(A):  # pausing the other device's pairs closes the link
            for id_ in (P2, P1):
                sync_pairs.set_enabled(id_, False)
        out, err = watcher.communicate(timeout=slack(30))
        self.assertEqual(watcher.returncode, 0, err)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])['event'], 'offline')


if __name__ == '__main__':
    unittest.main()
