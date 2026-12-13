"""Visitors' presence during a Presentation, the person's device's side
(ADR 0425): the seal against the shared vectors, what the device opens and
drops, the roster with its limits on an injected clock, the device's own
sealed batches and the dashboard's events against a fake relay, the
follow request, and that a Demo never holds any of it."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from imprint import artifacts
from imprint.artifacts import bundle, demos, present_seal as P, presence as S, presentations, visitor_comments
from imprint.tasks.actors import USER

from dashboard_client import dashboard_client
from test_artifacts import ArtifactsTestCase
from test_artifacts_presentations import PresentationTestCase
from test_artifacts_share_provider import FakeRelay

VECTORS = json.loads((Path(__file__).resolve().parents[1] / 'cmd' / 'share' / 'testdata'
                      / 'channel-seal-vectors.json').read_text('utf-8'))
LINK_KEY = bundle.unb64(VECTORS['link_key'])
LINK_ID = VECTORS['link_id']
VECTOR = VECTORS['presence']
KEY = S.key_of(LINK_KEY)
ELEMENT = {'type': 'element', 'path': 'main:nth-of-type(1) > h2:nth-of-type(1)', 'x': 0.25, 'y': 0.5}
AT = {'page': 'index.html', 'spot': ELEMENT, 'view': {'x': 412.5, 'y': 236}}
ELSEWHERE = {'page': 'docs/about.html', 'spot': {'type': 'point', 'x': 0.4, 'y': 0.75}}


def hello(name='', following=True, hidden=False, touch=False):
    return {'k': 'hello', 'name': name, 'following': following, 'hidden': hidden, 'touch': touch}


def pointer(at):
    return {'k': 'pointer', 'at': at}


def ping(at=ELSEWHERE):
    return {'k': 'ping', 'at': at}


def where(page='docs/about.html', heading='Pricing'):
    return {'k': 'where', 'page': page, 'heading': heading}


def sealed_raw(plain: bytes, key: bytes = KEY, link: str = LINK_ID) -> str:
    """Bytes sealed under a presence key as a viewer seals JSON."""
    nonce = bytes(12)
    return bundle.b64(nonce + AESGCM(key).encrypt(nonce, plain, link.encode()))


def timeless(events):
    """Events without the ``t`` of the device's presence and pointers,
    which say when they were sent."""
    return [{key: value for key, value in event.items() if key != 't'}
            if event.get('k') in ('presence', 'pointers') else event for event in events]


# ── The seal ──

class SealTests(unittest.TestCase):
    def test_every_message_vector_opens_to_its_plain(self):
        self.assertEqual(VECTOR['info'], S.INFO.decode())
        self.assertEqual(bundle.b64(KEY), VECTOR['key'])
        self.assertEqual(KEY, P.channel_key(LINK_KEY, b'imprint-presence-v1'))
        kinds = set()
        for message in VECTOR['messages']:
            with self.subTest(message['plain']):
                self.assertEqual(S.open_message(KEY, LINK_ID, message['sealed']), message['plain'])
                # Sealed as a viewer seals it, with the vector's nonce, byte for byte.
                nonce = bundle.unb64(message['sealed'])[:12]
                self.assertEqual(S.seal(message['plain'], LINK_KEY, LINK_ID, nonce=nonce), message['sealed'])
                kinds.add(message['plain']['k'])
        self.assertEqual(kinds, set(S.KINDS))

    def test_what_does_not_open_is_dropped(self):
        sealed = VECTOR['messages'][0]['sealed']
        raw = bundle.unb64(sealed)
        flipped = bytearray(raw)
        flipped[20] ^= 1
        comment_key = visitor_comments.key_of(LINK_KEY)
        for name, data, key, link in (
                ('another link', sealed, KEY, 'b' * 24),
                ('another link key', sealed, S.key_of(bytes(range(1, 33))), LINK_ID),
                ('the Comment key', sealed, comment_key, LINK_ID),
                ('the Presentation key', sealed, P.present_key(LINK_KEY), LINK_ID),
                ('one bit flipped', bundle.b64(bytes(flipped)), KEY, LINK_ID),
                ('cut short', bundle.b64(raw[:-1]), KEY, LINK_ID),
                ('only a nonce and a tag', bundle.b64(raw[:28]), KEY, LINK_ID),
                ('padded', sealed + '=', KEY, LINK_ID),
                ('standard base64', VECTOR['messages'][1]['sealed'].replace('-', '+').replace('_', '/'), KEY,
                 LINK_ID),
                ('not text', raw, KEY, LINK_ID),
                ('nothing', None, KEY, LINK_ID),
                ('longer than the relay passes', 'A' * (S.SEALED_TEXT + 1), KEY, LINK_ID)):
            with self.subTest(name):
                self.assertIsNone(S.open_message(key, link, data))
        # A visitor Comment never opens as presence.
        comment = VECTORS['comment']['sealed']
        self.assertIsNone(S.open_message(KEY, LINK_ID, comment))

    def test_a_message_longer_than_the_relay_passes_is_dropped_unopened(self):
        def sealed(size):
            return S.seal(hello('x' * size), LINK_KEY, LINK_ID, nonce=bytes(12))
        size = next(size for size in range(600, 800) if len(sealed(size)) == S.SEALED_TEXT)
        self.assertEqual(S.open_message(KEY, LINK_ID, sealed(size))['name'], 'x' * size)
        self.assertIsNone(S.open_message(KEY, LINK_ID, sealed(size + 1)))

    def test_malformed_and_unknown_messages_are_dropped(self):
        for name, plain in (
                ('not JSON', b'{"k": "hello"'),
                ('not UTF-8', b'\xff{}'),
                ('a JSON list', b'[1, 2]'),
                ('no k', json.dumps({'name': 'Eek'}).encode()),
                ('an unknown k', json.dumps({'k': 'click', 'at': AT}).encode()),
                ('a Comment', json.dumps(VECTORS['comment']['plain']).encode()),
                ('a hello without touch', json.dumps({'k': 'hello', 'name': 'Eek', 'following': True,
                                                      'hidden': False}).encode()),
                ('a hello with a numeric name', json.dumps({**hello(), 'name': 5}).encode()),
                ('a hello with "yes"', json.dumps({**hello(), 'following': 'yes'}).encode()),
                ('a hello with a 1 for true', json.dumps({**hello(), 'hidden': 1}).encode()),
                ('a lone surrogate in a name', b'{"k":"hello","name":"\\ud800","following":true,"hidden":false,'
                                               b'"touch":false}'),
                ('a pointer without at', json.dumps({'k': 'pointer'}).encode()),
                ('a pointer at a passage', json.dumps(pointer({'page': 'index.html', 'spot': {
                    'type': 'passage', 'quote': 'Plans', 'prefix': '', 'suffix': ''}})).encode()),
                ('a spot with more fields', json.dumps(pointer({**AT, 'spot': {**ELEMENT, 'text': 'x'}})).encode()),
                ('a spot outside its box', json.dumps(pointer({**AT, 'spot': {**ELEMENT, 'x': 1.5}})).encode()),
                ('an element path that is not one', json.dumps(pointer({**AT, 'spot': {
                    **ELEMENT, 'path': 'h1:has(script)'}})).encode()),
                ('no page', json.dumps(pointer({'spot': ELEMENT})).encode()),
                ('a page past 512 characters', json.dumps(pointer({**AT, 'page': 'a' * 513})).encode()),
                ('a view past 100000', json.dumps(pointer({**AT, 'view': {'x': 100001, 'y': 1}})).encode()),
                ('a view below 0', json.dumps(pointer({**AT, 'view': {'x': 1, 'y': -1}})).encode()),
                ('a view of NaN', b'{"k":"pointer","at":{"page":"index.html","spot":{"type":"point","x":0.5,'
                                  b'"y":0.5},"view":{"x":NaN,"y":1}}}'),
                ('a view of true', json.dumps(pointer({**AT, 'view': {'x': True, 'y': 1}})).encode()),
                # Too big for a float: math.isfinite would raise, not answer.
                ('a view of a 309-digit integer', json.dumps(pointer({**AT, 'view': {'x': 10 ** 308 * 9,
                                                                                      'y': 1}})).encode()),
                ('a view of a huge negative integer', json.dumps(pointer({**AT, 'view': {'x': 1,
                                                                                          'y': -10 ** 400}})).encode()),
                ('a spot at a 400-digit integer', json.dumps(ping({'page': 'index.html', 'spot': {
                    'type': 'point', 'x': 10 ** 400, 'y': 0.5}})).encode()),
                ('a view without y', json.dumps(pointer({**AT, 'view': {'x': 1}})).encode()),
                ('a ping at nothing', json.dumps({'k': 'ping', 'at': None}).encode()),
                ('a where past 200 characters of heading', json.dumps(where(heading='h' * 201)).encode()),
                ('a where past 512 characters of page', json.dumps(where(page='p' * 513)).encode()),
                ('a where without its heading', json.dumps({'k': 'where', 'page': 'index.html'}).encode())):
            with self.subTest(name):
                self.assertIsNone(S.open_message(KEY, LINK_ID, sealed_raw(plain)))

    def test_messages_are_rebuilt_field_by_field(self):
        # A newer viewer's fields are left out, not refused, and nothing of
        # them reaches anyone.
        opened = S.open_message(KEY, LINK_ID, sealed_raw(json.dumps(
            {**hello('Eek'), 'id': 1, 'colour': 'red'}).encode()))
        self.assertEqual(opened, hello('Eek'))
        opened = S.open_message(KEY, LINK_ID, sealed_raw(json.dumps(
            pointer({**AT, 'extra': 1, 'view': {'x': 0, 'y': 100000, 'z': 3}})).encode()))
        self.assertEqual(opened, pointer({**AT, 'view': {'x': 0, 'y': 100000}}))
        self.assertEqual(S.open_message(KEY, LINK_ID, sealed_raw(json.dumps(where(heading='')).encode())),
                         where(heading=''))

    def test_the_frame_vector_seals_to_exactly_its_pieces(self):
        frame = VECTOR['frame']
        session, deflated = bundle.unb64(frame['session']), bundle.unb64(frame['deflated'])
        key = P.present_key(LINK_KEY)
        self.assertEqual(P.deflate(frame['batch']), deflated)
        self.assertEqual(P.seal_pieces(key, LINK_ID, session, frame['first_counter'], deflated, frame['piece']),
                         frame['pieces'])
        self.assertEqual(P.open_batch(key, LINK_ID, frame['pieces']), (session, frame['first_counter'], frame['batch']))
        sealer = P.Sealer(LINK_KEY, LINK_ID, session, piece=frame['piece'])
        self.assertEqual(sealer.seal(frame['batch']), frame['pieces'])
        self.assertFalse(frame['key'])


# ── The roster ──

class RosterTests(unittest.TestCase):
    def test_the_vectors_messages_make_the_frame_vectors_events(self):
        # The person's name is Alex: a visitor named alike is told apart.
        roster = S.Roster('ALEX')
        messages = [S.open_message(KEY, LINK_ID, message['sealed']) for message in VECTOR['messages']]
        first, second, third = 1804289383, 846930886, 1681692777
        self.assertTrue(roster.take(first, messages[0], 0.0, 1))  # hello, Eek
        self.assertTrue(roster.take(second, hello('Alex', following=False), 0.0, 1))
        self.assertTrue(roster.take(third, hello('', following=True, hidden=True), 0.0, 1))
        self.assertTrue(roster.take(first, messages[1], 0.01, 1))  # its pointer
        self.assertTrue(roster.take(second, pointer(ELSEWHERE), 0.01, 1))
        self.assertTrue(roster.take(second, messages[4], 0.02, 1))  # its pointer left
        self.assertTrue(roster.take(second, messages[2], 0.03, 1765600002200))  # a ping
        self.assertTrue(roster.take(second, messages[3], 0.04, 1))  # where, for the dashboard alone
        self.assertTrue(roster.follow(0.05, 1765600002300))
        shared, shown = roster.flush(1765600002000)
        self.assertEqual(timeless(shared), timeless(VECTOR['frame']['batch']['events']))
        self.assertEqual(shared[0]['t'], 1765600002000)
        self.assertEqual(shown, [
            {'type': 'presence', 'visitors': [
                {'id': first, 'name': 'Eek', 'following': True, 'hidden': False, 'touch': False, 'where': None},
                {'id': second, 'name': 'Alex (visitor)', 'following': False, 'hidden': False, 'touch': False,
                 'where': {'page': 'docs/about.html', 'heading': 'Pricing'}},
                {'id': third, 'name': 'Visitor 3', 'following': True, 'hidden': True, 'touch': False,
                 'where': None}]},
            {'type': 'pointers', 'p': [{'id': first, 'at': messages[1]['at']}, {'id': second, 'at': None}]},
            {'type': 'ping', 'id': second, 'at': messages[2]['at']}])
        # Nothing changed since.
        self.assertFalse(roster.pending())
        self.assertEqual(roster.flush(1), ([], []))

    def test_a_visitor_joins_with_their_first_hello_and_nothing_before_counts(self):
        roster = S.Roster()
        for message in (pointer(AT), ping(), where()):
            self.assertFalse(roster.take(5, message, 0.0, 1))
        self.assertEqual((roster.visitors, roster.pending(), roster.ever), ({}, False, False))
        self.assertEqual(roster.dashboard_now(), [])
        self.assertTrue(roster.take(5, hello('Eek'), 0.0, 1))
        self.assertEqual(list(roster.visitors), [5])
        self.assertTrue(roster.take(5, pointer(AT), 0.1, 1))
        self.assertEqual(roster.key_events(9), [
            {'k': 'presence', 'visitors': [{'id': 5, 'name': 'Eek', 'following': True, 'hidden': False}], 't': 9},
            {'k': 'pointers', 'p': [{'id': 5, 'at': AT}], 't': 9}])
        self.assertEqual(roster.dashboard_now(), [
            {'type': 'presence', 'visitors': [{'id': 5, 'name': 'Eek', 'following': True, 'hidden': False,
                                               'touch': False, 'where': None}]},
            {'type': 'pointers', 'p': [{'id': 5, 'at': AT}]}])

    def test_names_are_cleaned_numbered_and_told_apart_from_the_persons(self):
        roster = S.Roster('  Dana ')
        named = {1: '  Eek\u202e  the\x00 great\n', 2: '', 3: 'x' * 59 + ' tail', 4: '   ', 5: 'dANA', 6: 'D\u200bana',
                 7: 'Dana\u200e', 11: 'Dana\ufe0f', 12: 'Da\u034fna', 13: 'Dana\u3164', 14: '\u3164\u200b\ufe0f'}
        for sender, name in named.items():
            roster.take(sender, hello(name), 0.0, 1)
        self.assertEqual({sender: roster.label(visitor) for sender, visitor in roster.visitors.items()}, {
            1: 'Eek the great', 2: 'Visitor 2', 3: 'x' * 59, 4: 'Visitor 4', 5: 'dANA (visitor)',
            6: 'D\u200bana (visitor)', 7: 'Dana (visitor)',
            # Other code points that draw nothing or blank keep no name apart
            # either, and a name of nothing but them is no name.
            11: 'Dana\ufe0f (visitor)', 12: 'Da\u034fna (visitor)', 13: 'Dana\u3164 (visitor)', 14: 'Visitor 11'})
        # A number is never given again: not to a newcomer after one left,
        # while the one who went quiet keeps theirs when they speak again.
        roster.gone(2)
        roster.take(8, hello(), 0.0, 1)
        self.assertEqual(roster.label(roster.visitors[8]), 'Visitor 12')
        roster.expire(S.SILENCE)
        self.assertEqual(roster.visitors, {})
        roster.take(4, hello(), S.SILENCE + 1, 1)
        roster.take(2, hello(), S.SILENCE + 1, 1)  # a number the relay said is gone starts afresh
        self.assertEqual([roster.label(v) for v in roster.visitors.values()], ['Visitor 4', 'Visitor 13'])
        # The person's name as their next key batch gives it.
        roster.flush(1)
        roster.take(10, hello('Eek'), S.SILENCE + 1, 1)
        roster.flush(1)
        roster.set_person('eek')
        self.assertTrue(roster.pending())
        self.assertEqual(roster.flush(1)[0][0]['visitors'][-1]['name'], 'Eek (visitor)')

    def test_a_visitor_leaves_on_gone_and_after_30_seconds_of_silence(self):
        roster = S.Roster()
        roster.take(1, hello('Eek'), 0.0, 1)
        roster.take(2, hello('Dana'), 0.0, 1)
        roster.take(2, pointer(AT), 0.0, 1)
        roster.flush(1)
        roster.gone(2)
        roster.gone(77)  # one the device does not know
        self.assertEqual(list(roster.visitors), [1])
        shared, _ = roster.flush(1)
        self.assertEqual(timeless(shared), [
            {'k': 'presence', 'visitors': [{'id': 1, 'name': 'Eek', 'following': True, 'hidden': False}]},
            {'k': 'pointers', 'p': [{'id': 2, 'at': None}]}])
        self.assertEqual(roster.next_silence(), S.SILENCE)
        roster.take(1, ping(), 10.0, 1)  # any kept message counts
        self.assertEqual(roster.next_silence(), 10.0 + S.SILENCE)
        roster.expire(10.0 + S.SILENCE - 0.01)
        self.assertEqual(list(roster.visitors), [1])
        roster.expire(10.0 + S.SILENCE)
        self.assertEqual((roster.visitors, roster.next_silence()), ({}, None))
        self.assertEqual(roster.flush(1)[0][0]['visitors'], [])
        # Silence is counted from kept messages: dropped ones do not keep a visitor.
        roster.take(3, hello(), 100.0, 1)
        roster.take(3, ping(), 100.0, 1)
        self.assertFalse(roster.take(3, ping(), 101.0, 1))
        roster.expire(100.0 + S.SILENCE)
        self.assertEqual(roster.visitors, {})

    def test_the_roster_holds_at_most_the_links_visitor_cap(self):
        roster = S.Roster()
        for sender in range(1, S.VISITORS + 2):
            roster.take(sender, hello(), 0.0, 1)
        self.assertEqual(len(roster.visitors), S.VISITORS)
        self.assertNotIn(S.VISITORS + 1, roster.visitors)
        self.assertFalse(roster.take(S.VISITORS + 1, pointer(None), 0.0, 1))
        # A relay that takes more says so by its count.
        roster.relay_count = S.VISITORS + 10
        for sender in range(S.VISITORS + 1, S.VISITORS + 20):
            roster.take(sender, hello(), 0.0, 1)
        self.assertEqual(len(roster.visitors), S.VISITORS + 10)
        roster.relay_count = 10 ** 6
        self.assertEqual(roster.cap, S.VISITORS_ALL)
        # A refused hello took no number.
        roster.gone(1)
        roster.take(10 ** 6, hello(), 0.0, 1)
        self.assertEqual(roster.label(roster.visitors[10 ** 6]), f'Visitor {S.VISITORS + 11}')

    def limited(self, kind, message, most, window):
        """A roster whose one visitor sent ``most`` + 3 messages of a kind at
        once, one more just within the window and one at its end: the first
        ``most`` and the last are kept."""
        roster = S.Roster()
        roster.take(1, hello(following=False), 0.0, 1)  # one who does not follow says where
        kept = [roster.take(1, message(n), n * 0.001, 1) for n in range(most + 3)]
        self.assertEqual(kept, [True] * most + [False] * 3, kind)
        self.assertFalse(roster.take(1, message(99), window - 0.001, 1))
        self.assertTrue(roster.take(1, message(100), window, 1))
        return roster

    def test_each_kind_is_kept_within_its_limit_per_visitor(self):
        self.assertEqual(S.LIMITS, {'hello': (2, 1.0), 'pointer': (10, 1.0), 'ping': (1, 2.0), 'where': (1, 0.3)})
        roster = self.limited('pointer', lambda n: pointer({**AT, 'view': {'x': n, 'y': 0}}), 10, 1.0)
        self.assertEqual(roster.visitors[1].at['view']['x'], 100)
        roster = S.Roster()
        roster.take(1, hello(), 0.0, 1)
        for n in range(15):
            roster.take(1, pointer({**AT, 'view': {'x': n, 'y': 0}}), 10.0 + n * 0.01, 1)
        self.assertEqual(roster.visitors[1].at['view']['x'], 9)  # the 10th, the last kept
        self.limited('ping', lambda n: ping(), 1, 2.0)
        roster = self.limited('where', lambda n: where(heading=f'H{n}'), 1, 0.3)
        self.assertEqual(roster.visitors[1].where['heading'], 'H100')
        roster = S.Roster()
        roster.take(1, hello(), 0.0, 1)  # the joining hello counts too
        self.assertTrue(roster.take(1, hello('A'), 0.5, 1))
        self.assertFalse(roster.take(1, hello('B'), 0.9, 1))
        self.assertEqual(roster.label(roster.visitors[1]), 'A')
        self.assertTrue(roster.take(1, hello('C'), 1.0, 1))
        # Limits are per visitor and per kind.
        roster.take(2, hello(following=False), 0.0, 1)
        self.assertTrue(roster.take(1, ping(), 5.0, 1))
        self.assertTrue(roster.take(2, ping(), 5.0, 1))
        self.assertTrue(roster.take(2, where(), 5.0, 1))
        self.assertTrue(roster.take(1, pointer(AT), 5.0, 1))
        self.assertEqual(len(roster.flush(1)[0]), 4)  # presence, pointers and two pings

    def test_a_pointer_never_comes_from_a_hidden_or_touch_visitor(self):
        roster = S.Roster()
        roster.take(1, hello('Eek'), 0.0, 1)
        roster.take(1, pointer(AT), 0.0, 1)
        roster.flush(1)
        roster.take(1, hello('Eek', hidden=True), 0.5, 1)
        shared, shown = roster.flush(1)
        self.assertEqual(timeless(shared)[1], {'k': 'pointers', 'p': [{'id': 1, 'at': None}]})
        self.assertFalse(roster.take(1, pointer(AT), 1.0, 1))
        self.assertTrue(roster.take(1, pointer(None), 1.0, 1))
        self.assertEqual(roster.flush(1), ([], []))  # a pointer already hidden changes nothing
        self.assertTrue(roster.take(1, ping(), 1.0, 1))  # pings still come
        roster.take(2, hello('Dana', touch=True), 2.0, 1)
        self.assertFalse(roster.take(2, pointer(AT), 2.0, 1))
        self.assertTrue(roster.take(2, ping(), 2.0, 1))
        self.assertEqual(roster.key_events(1)[1]['p'], [])

    def test_touch_and_where_go_to_the_dashboard_alone(self):
        roster = S.Roster()
        roster.take(1, hello('Eek', following=False), 0.0, 1)
        roster.flush(1)
        roster.take(1, where(), 0.0, 1)
        shared, shown = roster.flush(1)
        self.assertEqual(shared, [])
        self.assertEqual(shown[0]['visitors'][0]['where'], {'page': 'docs/about.html', 'heading': 'Pricing'})
        roster.take(1, hello('Eek', following=False, touch=True), 1.0, 1)
        shared, shown = roster.flush(1)
        self.assertEqual((shared, shown[0]['visitors'][0]['touch']), ([], True))
        # Following again, they are where the person is.
        roster.take(1, hello('Eek', following=True, touch=True), 2.0, 1)
        shared, shown = roster.flush(1)
        self.assertEqual(shared[0]['visitors'][0]['following'], True)
        self.assertIsNone(shown[0]['visitors'][0]['where'])
        self.assertFalse(roster.take(1, where(heading='Elsewhere'), 2.5, 1))  # they follow: dropped
        self.assertFalse(roster.pending())
        self.assertIsNone(roster.dashboard_now()[0]['visitors'][0]['where'])
        roster.take(1, hello('Eek', following=False, touch=True), 3.0, 1)
        self.assertIsNone(roster.flush(1)[1][0]['visitors'][0]['where'])  # until they say where
        # A heading is shown as one line without control characters.
        roster.take(1, where(heading='  Plans\u202e and\nprices '), 4.0, 1)
        self.assertEqual(roster.flush(1)[1][0]['visitors'][0]['where']['heading'], 'Plans and prices')
        # It is cut at the contract's 200 characters, not a name's 60.
        long = 'Choosing a plan that fits a team of fifty people across three offices and two time zones ' * 2
        roster.take(1, where(heading=long[:200]), 5.0, 1)
        self.assertEqual(roster.flush(1)[1][0]['visitors'][0]['where']['heading'], long[:200].rstrip())

    def test_the_person_asks_to_follow_at_most_every_5_seconds(self):
        roster = S.Roster()
        self.assertTrue(roster.follow(10.0, 111))
        self.assertFalse(roster.follow(14.99, 222))
        self.assertEqual(roster.flush(1), ([{'k': 'follow', 't': 111}], []))
        self.assertTrue(roster.follow(15.0, 333))
        self.assertEqual(roster.flush(1)[0], [{'k': 'follow', 't': 333}])


# ── The device ──

class Seen:
    """What a reader of presence events knows so far."""

    def __init__(self):
        self.visitors = None
        self.pointers = {}
        self.ats = []
        self.pings = []
        self.follows = []
        self.batches = 0

    def apply(self, events):
        self.batches += 1
        for event in events:
            kind = event.get('k') or event.get('type')
            if kind == 'presence':
                self.visitors = event['visitors']
            elif kind == 'pointers':
                for item in event['p']:
                    self.ats.append(item['at'])
                    if item['at'] is None:
                        self.pointers.pop(item['id'], None)
                    else:
                        self.pointers[item['id']] = item['at']
            elif kind == 'ping':
                self.pings.append((event['id'], event['at']))
            elif kind == 'follow':
                self.follows.append(event['t'])

    def names(self):
        return [(v['id'], v['name']) for v in self.visitors or []]


class DeviceTests(PresentationTestCase):
    def setUp(self):
        super().setUp()
        self.present_setup()
        self.link_key = bundle.unb64(self.secrets['key'])

    async def say(self, relay, sender, message, *, link=None, key=None):
        data = S.seal(message, key or self.link_key, self.link)
        await relay.ws.send(json.dumps({'type': 'presence', 'link': link or self.link, 'from': sender, 'data': data}))

    async def batch(self, relay):
        """The next batch the relay gets, opened: whether it is key, its events."""
        frames = await self.pieces(relay)
        _, _, batch = P.open_batch(self.key, self.link, [frame['data'] for frame in frames])
        return frames[0]['key'], batch['events']

    async def posted_batch(self, relay, posted):
        """The batch sealed from what the dashboard posted, past the
        device's own presence batches, which may come between."""
        while True:
            key, events = await self.batch(relay)
            if events[:len(posted)] == posted:
                return key, events
            self.assertIn(events[0]['k'], ('presence', 'pointers', 'ping', 'follow'))

    async def visitors_see(self, relay, seen, check):
        """Read the device's presence batches until ``check`` holds."""
        while not check():
            key, events = await self.batch(relay)
            self.assertFalse(key)
            seen.apply(events)

    async def dashboard_sees(self, queue, seen, check):
        while not check():
            seen.apply([await asyncio.wait_for(queue.get(), 10)])

    def test_visitors_presence_reaches_the_dashboard_and_every_visitor(self):
        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()  # present
                presentation, queue = presentations.listen(self.state['id'], self.link)
                early = {**AT, 'page': 'early.html'}
                await self.say(relay, 7, pointer(early))  # before their hello: dropped
                await self.say(relay, 7, hello('Eek'))
                await self.say(relay, 9, hello('', following=False, touch=True))
                await self.say(relay, 9, where())
                await self.say(relay, 7, pointer(AT))
                await self.say(relay, 9, ping())
                shared, shown = Seen(), Seen()
                await self.visitors_see(relay, shared, lambda: shared.pings)
                self.assertEqual(shared.names(), [(7, 'Eek'), (9, 'Visitor 2')])
                self.assertEqual(shared.visitors[1], {'id': 9, 'name': 'Visitor 2', 'following': False,
                                                      'hidden': False})
                self.assertEqual((shared.pointers, shared.pings), ({7: AT}, [(9, ELSEWHERE)]))
                await self.dashboard_sees(queue, shown, lambda: shown.pings)
                self.assertEqual(shown.visitors[1], {'id': 9, 'name': 'Visitor 2', 'following': False,
                                                     'hidden': False, 'touch': True,
                                                     'where': {'page': 'docs/about.html', 'heading': 'Pricing'}})
                self.assertEqual((shown.pointers, shown.pings), ({7: AT}, [(9, ELSEWHERE)]))
                self.assertNotIn(early, shared.ats + shown.ats)

                # Every key batch the dashboard posts carries them after its
                # events; what it posted stays as it was, for its Demo.
                posted = [{'k': 'meta', 'name': 'Alex', 'version': self.created['version'],
                           'base': 'https://version.imprint.invalid/'},
                          {'k': 'rr', 'e': {'type': 4, 'data': {}, 'timestamp': 1}}]
                kept = copy.deepcopy(posted)
                await presentations.post(self.state['id'], self.link, True, posted)
                key, events = await self.posted_batch(relay, kept)
                self.assertEqual(posted, kept)
                self.assertTrue(key)
                self.assertEqual(timeless(events), posted + [
                    {'k': 'presence', 'visitors': shared.visitors}, {'k': 'pointers', 'p': [{'id': 7, 'at': AT}]}])
                # Other batches go as posted.
                chapter = [{'k': 'chapter', 'title': 'Plans', 't': 5}]
                await presentations.post(self.state['id'], self.link, False, chapter)
                self.assertEqual(await self.posted_batch(relay, chapter), (False, chapter))

                # Wrong senders, links and seals change nothing.
                for sender in (0, -1, 2 ** 31, '11', True, 1.5, None):
                    await relay.ws.send(json.dumps({'type': 'presence', 'link': self.link, 'from': sender,
                                                    'data': S.seal(hello('Mallory'), self.link_key, self.link)}))
                await self.say(relay, 11, hello('Mallory'), link='b' * 24)
                await self.say(relay, 11, hello('Mallory'), key=bytes(32))
                await relay.ws.send(json.dumps({'type': 'presence', 'link': self.link, 'from': 11,
                                                'data': S.seal(hello('Mallory'), self.link_key, 'b' * 24)}))
                await relay.ws.send(json.dumps({'type': 'gone', 'link': self.link, 'from': '7'}))
                # A visitor named by the relay, whatever their message says.
                await self.say(relay, 9, {**hello('Dana', following=False, touch=True), 'id': 7})
                await self.visitors_see(relay, shared, lambda: (9, 'Dana') in shared.names())
                self.assertEqual(shared.names(), [(7, 'Eek'), (9, 'Dana')])

                # One who leaves, leaves.
                await relay.ws.send(json.dumps({'type': 'gone', 'link': self.link, 'from': 7}))
                await self.visitors_see(relay, shared, lambda: shared.names() == [(9, 'Dana')])
                self.assertEqual(shared.pointers, {})
                await self.dashboard_sees(queue, shown,
                                          lambda: [v['id'] for v in shown.visitors] == [9] and not shown.pointers)

                # The person asks everyone to follow, not twice within 5 seconds.
                presentations.follow(self.state['id'], self.link)
                with self.assertRaises(presentations.TooSoon):
                    presentations.follow(self.state['id'], self.link)
                await self.visitors_see(relay, shared, lambda: shared.follows)
                self.assertEqual(len(shared.follows), 1)
                self.assertLessEqual(abs(shared.follows[0] - time.time() * 1000), 10_000)
                # A dashboard stream opened now starts from the roster.
                _, later = presentations.listen(self.state['id'], self.link)
                self.assertEqual(later.get_nowait(), {'type': 'presence', 'visitors': [
                    {'id': 9, 'name': 'Dana', 'following': False, 'hidden': False, 'touch': True,
                     'where': {'page': 'docs/about.html', 'heading': 'Pricing'}}]})
                self.assertTrue(later.empty())

                presentations.stop(self.state['id'], self.link)
                with self.assertRaises(presentations.Refused):
                    presentations.follow(self.state['id'], self.link)
                await self.stop_provider(task)

        self.run_async(scenario())

    def test_presence_batches_go_out_at_most_every_flush(self):
        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                presentation, queue = presentations.listen(self.state['id'], self.link)
                flushes = []
                flush = presentation.roster.flush

                def timed(t):
                    flushes.append(time.monotonic())
                    return flush(t)
                presentation.roster.flush = timed
                senders = (101, 102, 103)
                for sender in senders:
                    await self.say(relay, sender, hello())
                started = time.monotonic()
                for n in range(18):  # each visitor within 10 a second, 28 messages a second in all
                    await self.say(relay, senders[n % 3], pointer({**AT, 'view': {'x': n, 'y': 0}}))
                    await asyncio.sleep(0.035)
                await self.say(relay, 101, ping())
                shared, shown = Seen(), Seen()
                await self.visitors_see(relay, shared, lambda: shared.pings)
                elapsed = time.monotonic() - started
                self.assertEqual(shared.pointers, {101: {**AT, 'view': {'x': 15, 'y': 0}},
                                                   102: {**AT, 'view': {'x': 16, 'y': 0}},
                                                   103: {**AT, 'view': {'x': 17, 'y': 0}}})
                await self.dashboard_sees(queue, shown, lambda: shown.pings)
                self.assertEqual(shown.pointers, shared.pointers)
                gaps = [later - earlier for earlier, later in zip(flushes, flushes[1:])]
                self.assertTrue(all(gap >= S.FLUSH * 0.95 for gap in gaps), gaps)
                self.assertLessEqual(shared.batches, len(flushes))
                self.assertLessEqual(len(flushes), elapsed / S.FLUSH + 3)
                self.assertGreater(len(flushes), 2)  # several moves, coalesced
                await self.stop_provider(task)

        with patch.object(S, 'FLUSH', 0.25):
            self.run_async(scenario())

    def test_a_silent_visitor_leaves_and_a_new_presentation_starts_with_nobody(self):
        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                presentation, queue = presentations.listen(self.state['id'], self.link)
                await self.say(relay, 5, hello('Quiet'))
                await self.say(relay, 6, hello('Chatty'))
                shown = Seen()
                await self.dashboard_sees(queue, shown, lambda: len(shown.visitors or []) == 2)
                for _ in range(4):  # one says something, the other nothing, for longer than SILENCE
                    await asyncio.sleep(0.2)
                    await self.say(relay, 6, pointer(None))
                await self.dashboard_sees(queue, shown, lambda: shown.names() == [(6, 'Chatty')])
                self.assertEqual(list(presentation.roster.visitors), [6])

                # The Presentation's end lets everyone go: a new one starts with nobody.
                await presentations.start(self.state['id'], self.link)
                while (await relay.frame())['type'] != 'present':
                    pass  # the old Presentation's presence batches came first
                _, fresh = presentations.listen(self.state['id'], self.link)
                self.assertTrue(fresh.empty())
                await presentations.post(self.state['id'], self.link, True, [{'k': 'meta'}])
                key, events = await self.batch(relay)
                self.assertTrue(key)
                self.assertEqual(timeless(events), [{'k': 'meta'}, {'k': 'presence', 'visitors': []},
                                                    {'k': 'pointers', 'p': []}])
                self.assertTrue(presentation.ended)
                await self.stop_provider(task)

        with patch.object(S, 'SILENCE', 0.5):
            self.run_async(scenario())

    def test_the_persons_name_comes_from_the_setting_then_from_meta(self):
        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                await self.say(relay, 3, hello('dana'))
                shared = Seen()
                await self.visitors_see(relay, shared, lambda: shared.visitors)
                self.assertEqual(shared.names(), [(3, 'dana (visitor)')])
                await presentations.post(self.state['id'], self.link, True, [{'k': 'meta', 'name': 'Alex'}])
                key, events = await self.batch(relay)
                self.assertEqual(events[-2]['visitors'][0]['name'], 'dana')
                await self.say(relay, 4, hello('ALEX'))
                await self.visitors_see(relay, shared, lambda: len(shared.names()) == 2)
                self.assertEqual(shared.names(), [(3, 'dana'), (4, 'ALEX (visitor)')])
                await self.stop_provider(task)

        with patch.dict(os.environ, {'IMPRINT_SHARE_PRESENTER_NAME': 'Dana'}):
            self.run_async(scenario())

    def test_a_demo_saved_from_the_presentation_holds_no_presence(self):
        # A Demo keeps the batches the dashboard posted (ADR 0419); the device
        # adds presence only to what it seals.
        version = self.created['version']
        snapshot = {'k': 'rr', 'e': {'type': 2, 'timestamp': 1_765_000_000_017, 'data': {
            'node': {'type': 0, 'id': 1, 'childNodes': []}, 'initialOffset': {'left': 0, 'top': 0}}}}
        posted = [
            {'key': True, 'events': [{'k': 'meta', 'name': 'Alex', 'version': version,
                                      'base': demos.STAND_IN, 'page': 'index.html'},
                                     {'k': 'rr', 'e': {'type': 4, 'timestamp': 1_765_000_000_000,
                                                       'data': {'href': demos.STAND_IN, 'width': 800,
                                                                'height': 600}}}, snapshot]},
            {'key': False, 'events': [{'k': 'chapter', 'title': 'Plans', 't': 1_765_000_000_100}]}]
        sealed = []

        async def scenario():
            async with FakeRelay() as relay:
                _, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()
                await self.say(relay, 3, hello('Eek'))
                await self.say(relay, 3, pointer(AT))
                await self.say(relay, 3, ping())
                shared = Seen()
                await self.visitors_see(relay, shared, lambda: shared.pings)
                for batch in posted:
                    await presentations.post(self.state['id'], self.link, batch['key'], batch['events'])
                    sealed.append(await self.posted_batch(relay, batch['events']))
                await self.stop_provider(task)

        as_posted = copy.deepcopy(posted)
        self.run_async(scenario())
        self.assertEqual(posted, as_posted)
        self.assertIn('presence', [event['k'] for event in sealed[0][1]])
        presence_kinds = {'presence', 'pointers', 'ping', 'follow'}
        saved = demos.save(self.state['id'], posted, link=self.link, actor=USER)
        events = list(demos.read_events('default', artifacts.version_of(saved['state'], None)))
        self.assertEqual([event['k'] for event in events], ['meta', 'rr', 'rr', 'chapter'])
        # Even the batches as sealed, with the device's additions, would not
        # bring presence into a Demo: it keeps only the kinds it knows.
        self.assertFalse(presence_kinds & set(demos.EVENT_KINDS))
        again = demos.save(self.state['id'], [{'key': key, 'events': events} for key, events in sealed]
                           + [{'key': False, 'events': [{'k': 'follow', 't': 1},
                                                        {'k': 'ping', 'id': 3, 'at': AT, 't': 1}]}],
                           link=self.link, actor=USER)
        events = list(demos.read_events('default', artifacts.version_of(again['state'], None)))
        self.assertFalse(presence_kinds & {event['k'] for event in events})
        self.assertEqual(again['dropped'], 4)


# ── The dashboard's local API ──

    def test_a_visitors_message_never_ends_the_devices_relay_connection(self):
        async def scenario():
            async with FakeRelay() as relay:
                provider, task = await self.connect(relay)
                await presentations.start(self.state['id'], self.link)
                await relay.frame()  # present
                await self.say(relay, 7, hello('Eek'))
                # A coordinate too big for a float, which math.isfinite raises on.
                await self.say(relay, 7, pointer({**AT, 'view': {'x': 10 ** 400, 'y': 1}}))
                await self.say(relay, 7, ping({'page': 'index.html', 'spot': {'type': 'point', 'x': 10 ** 400,
                                                                              'y': 0.5}}))
                # And a defect past the checks: the message is dropped, not the connection.
                heard = presentations.Presentation.heard

                def flawed(presentation, sender, data):
                    if sender == 9:
                        raise RuntimeError('a defect')
                    heard(presentation, sender, data)

                with patch.object(presentations.Presentation, 'heard', flawed):
                    await self.say(relay, 9, hello('Bee'))
                    await self.say(relay, 7, ping())
                    seen = Seen()
                    await self.visitors_see(relay, seen, lambda: seen.pings)
                self.assertEqual((seen.names(), seen.pings), ([(7, 'Eek')], [(7, ELSEWHERE)]))
                self.assertEqual(relay.connections, 1)
                self.assertIs(provider._ws, presentations._presentations[self.link].socket)
                await self.stop_provider(task)

        self.run_async(scenario())


class SealerTests(unittest.TestCase):
    def test_seals_running_at_once_never_share_a_counter(self):
        # A seal a cancelled caller left running in its thread must not take
        # the counter the next one takes.
        import threading
        sealer = P.Sealer(LINK_KEY, LINK_ID, session=bytes(8), piece=96)
        real = P.seal_pieces
        started = threading.Barrier(2, timeout=5)

        def slow(key, link, session, counter, deflated, piece):
            try:
                started.wait()
            except threading.BrokenBarrierError:
                pass  # the other seal waits for this one's lock: it has its own counter
            return real(key, link, session, counter, deflated, piece)

        results = []
        with patch.object(P, 'seal_pieces', side_effect=slow):
            threads = [threading.Thread(target=lambda n=n: results.append(
                sealer.seal_deflated(P.deflate({'events': [{'k': 'end', 'n': n}]})))) for n in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        counters = [P.open_piece(sealer.key, LINK_ID, piece)[1] for pieces in results for piece in pieces]
        self.assertEqual(sorted(counters), list(range(len(counters))))
        self.assertEqual(sealer.counter, len(counters))


class HugeNumberTests(unittest.TestCase):
    def test_a_number_too_big_for_a_float_is_refused_not_raised_on(self):
        from imprint.artifacts import anchors
        self.assertFalse(anchors.valid({'type': 'point', 'x': 10 ** 400, 'y': 0.5}))
        self.assertFalse(anchors.valid({'type': 'point', 'x': 0.5, 'y': -10 ** 400}))
        self.assertTrue(anchors.valid({'type': 'point', 'x': 1, 'y': 0}))
        self.assertFalse(demos._number(10 ** 400))
        self.assertFalse(demos._number(2 ** 53))
        self.assertTrue(demos._number(1_765_000_000_000))
        self.assertFalse(demos._number(float('nan')))


class FollowApiTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.client = dashboard_client(app)
        self.anyone = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.path = f'/api/artifacts/A-abcde/links/{"a" * 24}/present/follow'

    def test_follow_is_the_persons(self):
        from imprint import dashboard_auth
        self.assertTrue(dashboard_auth.person_action('POST', self.path))
        with patch.object(presentations, 'follow') as follow:
            self.assertEqual(self.anyone.post(self.path).status_code, 403)
            self.assertEqual(self.anyone.post(self.path, headers={dashboard_auth.HEADER: 'not it'}).status_code, 403)
            follow.assert_not_called()

    def test_follow_answers_as_the_contract_says(self):
        with patch.object(presentations, 'follow') as follow:
            self.assertEqual(self.client.post(self.path).status_code, 204)
            follow.assert_called_once_with('A-abcde', 'a' * 24)
        with patch.object(presentations, 'follow', side_effect=presentations.TooSoon('wait')):
            answer = self.client.post(self.path)
            self.assertEqual((answer.status_code, answer.json()), (429, {'error': 'wait'}))
        with patch.object(presentations, 'follow', side_effect=presentations.Refused('not presented')):
            self.assertEqual(self.client.post(self.path).status_code, 409)
        # Nothing is presented here at all.
        self.assertEqual(self.client.post(self.path).status_code, 409)

    def test_the_events_stream_carries_presence(self):
        queue = asyncio.Queue()
        events = [{'type': 'presence', 'visitors': [{'id': 3, 'name': 'Eek', 'following': True, 'hidden': False,
                                                     'touch': False, 'where': None}]},
                  {'type': 'pointers', 'p': [{'id': 3, 'at': AT}]}, {'type': 'ping', 'id': 3, 'at': ELSEWHERE}]
        for event in [*events, None]:
            queue.put_nowait(event)
        with patch.object(presentations, 'listen', return_value=('presentation', queue)), \
                patch.object(presentations, 'unlisten'):
            with self.client.stream('GET', f'/api/artifacts/A-abcde/links/{"a" * 24}/present/events') as response:
                text = ''.join(response.iter_text())
        self.assertEqual([json.loads(line[6:]) for line in text.splitlines() if line.startswith('data: ')], events)


if __name__ == '__main__':
    unittest.main()
