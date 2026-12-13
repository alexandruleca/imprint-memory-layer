"""Visitor Comments through a Public link, the device's side (ADR 0417): the
seal both the viewer and the device follow, checked against the shared test
vector; what the device takes and refuses; and the share connection's
comment and commented frames, here with a fake relay."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import artifacts
from imprint.artifacts import bundle, comments, links, share_provider, store, visitor_comments as V
from imprint.tasks.actors import SYSTEM

from test_artifacts import AGENT, DESCRIPTION
from test_artifacts_share_provider import HOST, FakeRelay, ProviderTestCase

VECTORS = json.loads((Path(__file__).resolve().parents[1] / 'cmd' / 'share' / 'testdata'
                      / 'channel-seal-vectors.json').read_text('utf-8'))
LINK_KEY = bundle.unb64(VECTORS['link_key'])
LINK_ID = VECTORS['link_id']
VECTOR = VECTORS['comment']
SPOT = {'type': 'element', 'path': 'h1:nth-of-type(1)', 'x': .5, 'y': .5}


class SealTests(unittest.TestCase):
    def test_the_vector_opens_and_seals_byte_for_byte(self):
        self.assertEqual(VECTOR['info'], V.INFO.decode())
        self.assertEqual(V.key_of(LINK_KEY), bundle.unb64(VECTOR['key']))
        self.assertEqual(V.open_sealed(VECTOR['sealed'], LINK_KEY, LINK_ID), VECTOR['plain'])
        nonce = bundle.unb64(VECTOR['sealed'])[:12]
        self.assertEqual(V.seal(VECTOR['plain'], LINK_KEY, LINK_ID, nonce=nonce), VECTOR['sealed'])

    def test_each_comment_takes_a_fresh_nonce(self):
        first, second = (V.seal(VECTOR['plain'], LINK_KEY, LINK_ID) for _ in range(2))
        self.assertNotEqual(bundle.unb64(first)[:12], bundle.unb64(second)[:12])
        self.assertEqual(V.open_sealed(second, LINK_KEY, LINK_ID), VECTOR['plain'])

    def test_what_does_not_open_is_refused(self):
        sealed = bundle.unb64(VECTOR['sealed'])
        flipped = bytearray(sealed)
        flipped[20] ^= 1
        other_key = bytes(range(1, 33))
        for name, data, key, link in (
                ('another link', VECTOR['sealed'], LINK_KEY, 'b' * 24),
                ('another key', VECTOR['sealed'], other_key, LINK_ID),
                ('one bit flipped', bundle.b64(bytes(flipped)), LINK_KEY, LINK_ID),
                ('cut short', bundle.b64(sealed[:-1]), LINK_KEY, LINK_ID),
                ('only a nonce and a tag', bundle.b64(sealed[:28]), LINK_KEY, LINK_ID),
                ('padded', VECTOR['sealed'] + '=', LINK_KEY, LINK_ID),
                ('standard base64', VECTOR['sealed'].replace('-', '+').replace('_', '/'), LINK_KEY, LINK_ID),
                ('not text', sealed, LINK_KEY, LINK_ID),
                ('longer than the relay passes', 'A' * (V.SEALED_TEXT + 1), LINK_KEY, LINK_ID),
                ('a JSON list', V.seal([1, 2], LINK_KEY, LINK_ID), LINK_KEY, LINK_ID)):
            with self.subTest(name), self.assertRaises(V.Refused):
                V.open_sealed(data, key, link)
        nonce = b'\x00' * 12
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        not_json = bundle.b64(nonce + AESGCM(V.key_of(LINK_KEY)).encrypt(nonce, b'\xff{', LINK_ID.encode()))
        with self.assertRaisesRegex(V.Refused, 'not in a form'):
            V.open_sealed(not_json, LINK_KEY, LINK_ID)

    def test_a_sealed_comment_longer_than_the_relay_passes_is_refused_unopened(self):
        def sealed(size):
            plain = {'text': 'x' * size, 'name': 'Eek', 'visitor': 'eek-visitor-01', 'version': 'v0000000000',
                     'pin': None}
            return V.seal(plain, LINK_KEY, LINK_ID, nonce=bytes(12))
        size = next(size for size in range(12000, 12400) if len(sealed(size)) == V.SEALED_TEXT)
        self.assertEqual(V.open_sealed(sealed(size), LINK_KEY, LINK_ID)['text'], 'x' * size)
        # One that would open, one byte of JSON longer.
        with self.assertRaisesRegex(V.Refused, '^This Comment is too long to send.$'):
            V.open_sealed(sealed(size + 1), LINK_KEY, LINK_ID)


class ReceiveTests(unittest.IsolatedAsyncioTestCase):
    """``receive`` answers on the connection a Comment came on, and on no
    later one: the relay numbers requests per connection."""

    async def test_an_answer_goes_only_to_the_connection_its_comment_came_on(self):
        sent = []

        class Provider:
            links = {LINK_ID: {}}
            _ws = object()

            async def _send(self, message):
                sent.append((self._ws, message))

        async def settle():
            await asyncio.gather(*list(V._running))

        provider = Provider()
        frame = {'type': 'comment', 'req': 3, 'link': LINK_ID, 'data': VECTOR['sealed']}
        started, release = threading.Event(), threading.Event()

        def answer(item, link, data):
            started.set()
            release.wait(10)
            return 'accepted', ''

        with patch.object(V, 'answer', answer):
            V.receive(provider, frame)
            self.assertTrue(await asyncio.to_thread(started.wait, 10))
            provider._ws = object()  # that connection ended and another began while the Comment was taken
            release.set()
            await settle()
            self.assertEqual(sent, [])
            provider._ws = None  # and with none at all
            V.receive(provider, {**frame, 'req': 4})
            await settle()
            self.assertEqual(sent, [])
            provider._ws = current = object()
            V.receive(provider, {**frame, 'req': 5})
            await settle()
        self.assertEqual(sent, [(current, {'type': 'commented', 'req': 5, 'status': 'accepted'})])


class TakeTests(ProviderTestCase):
    def setUp(self):
        super().setUp()
        self.state, self.created = self.make_shared()
        self.item = self.items()[self.created['link']]
        self.key = bundle.unb64(self.item['key'])
        self.stored = []
        V.on_stored(self.heard)
        self.addCleanup(V.forget_listener, self.heard)

    def heard(self, link, comment):
        self.stored.append((link, comment))

    def plain(self, **changes):
        found = {'text': 'The heading is too small.', 'name': 'Eek', 'visitor': 'eek-visitor-01',
                 'version': self.created['version'], 'pin': SPOT}
        found.update(changes)
        return {key: value for key, value in found.items() if value is not ...}

    def take(self, **changes):
        return V.take(self.item, self.created['link'], V.seal(self.plain(**changes), self.key, self.created['link']))

    def test_a_comment_is_stored_as_the_visitors_through_the_link(self):
        made = self.take(text='  Too small\r\nfor me ‮ ', name='  Eek\n the Reviewer ')
        self.assertEqual((made['text'], made['pin'], made['version'], made['state']),
                         ('Too small\nfor me', SPOT, self.created['version'], 'open'))
        self.assertEqual(made['author'], {'kind': 'visitor', 'name': 'Eek the Reviewer', 'link': self.created['link'],
                                          'visitor': 'eek-visitor-01'})
        self.assertEqual(made['by']['kind'], 'system')
        self.assertEqual([c['id'] for c in artifacts.get(self.state['id'])['comments']], [made['id']])
        self.assertEqual(self.stored, [(self.created['link'], made['id'])])
        # On the whole Artifact, without a spot.
        self.assertIsNone(self.take(pin=None)['pin'])
        # Redacted like every write.
        secret = self.take(text='My token is ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8')
        self.assertNotIn('A1b2C3d4', secret['text'])
        self.assertIn('[REDACTED:', secret['text'])

    def test_what_the_device_refuses_and_says_why(self):
        for changes, why in (
                ({'text': 'x' * 2001}, 'at most 2000 characters'),
                ({'text': ' \n '}, 'needs text'),
                ({'text': 42}, 'plain text'),
                ({'text': ...}, 'plain text'),
                ({'name': ' '}, 'gives a name'),
                ({'name': ...}, 'gives a name'),
                ({'visitor': 'short'}, 'visitor id'),
                ({'visitor': 'has spaces in it'}, 'visitor id'),
                ({'visitor': ...}, 'visitor id'),
                ({'version': 'v0000000000'}, 'does not show this Version'),
                ({'version': ...}, 'does not show this Version'),
                ({'version': ''}, 'does not show this Version'),
                ({'pin': {'type': 'point', 'x': .5, 'y': .5}}, 'point pin is on a picture'),
                ({'pin': {'type': 'element', 'path': 'h1', 'x': .5, 'y': .5}}, 'not a spot'),
                ({'pin': 'h1'}, 'spot is not one'),
                ({'html': '<b>hi</b>'}, 'not in a form')):
            with self.subTest(changes=changes), self.assertRaisesRegex(V.Refused, why):
                self.take(**changes)
        self.assertEqual(artifacts.get(self.state['id'])['comments'], [])
        self.assertEqual(self.stored, [])
        with self.assertRaisesRegex(V.Refused, 'no longer shares'):
            V.take(None, self.created['link'], V.seal(self.plain(), self.key, self.created['link']))
        # Sealed under another link's key.
        with self.assertRaisesRegex(V.Refused, 'does not open'):
            V.take(self.item, self.created['link'], V.seal(self.plain(), LINK_KEY, self.created['link']))

    def test_fifty_comments_a_visitor_and_none_once_the_link_ends(self):
        for number in range(comments.VISITOR_COMMENTS):
            self.take(text=f'Note {number}')
        with self.assertRaisesRegex(V.Refused, 'at most 50'):
            self.take(text='One more')
        self.take(text='Another visitor', visitor='someone-else-01')
        links.revoke(self.state['id'], self.created['link'])
        with self.assertRaisesRegex(V.Refused, 'has ended'):
            self.take(text='Too late', visitor='a-late-visitor')
        self.assertEqual(len(self.stored), comments.VISITOR_COMMENTS + 1)

    def flood(self, link: str, count: int) -> None:
        """``count`` visitors' Comments through ``link``, each under its own
        visitor id, written as one batch: storing each through ``take`` folds
        the whole Artifact again each time and would slow the suite."""
        who = comments._actor(SYSTEM)
        with store.writing(self.item['workspace']) as conn:
            uid = store.uid_of(conn, store.artifact_ref(self.state['id']))
            for number in range(count):
                store.append(conn, uid, 'commented', {
                    'comment': comments._draw_id(conn), 'version': self.created['version'], 'text': f'Spam {number}',
                    'author': {'kind': 'visitor', 'name': 'Bot', 'link': link, 'visitor': f'bot-visitor-{number:04d}'},
                    'pin': None}, who)
            store.project(conn, uid)

    def test_a_link_takes_at_most_a_thousand_visitor_comments_whatever_their_ids(self):
        # A script that draws a new visitor id for each Comment passes the 50
        # of one id; the link's own total stops it.
        self.assertEqual(comments.VISITOR_LINK_COMMENTS, 1000)
        self.flood(self.created['link'], comments.VISITOR_LINK_COMMENTS - 1)
        last = self.take(text='The thousandth', visitor='visitor-01000')
        for visitor in ('visitor-01001', 'eek-visitor-01'):
            with self.subTest(visitor=visitor), self.assertRaisesRegex(V.Refused, '^This link takes no more Comments$'):
                self.take(text='One more', visitor=visitor)
        self.assertEqual(V.answer(self.item, self.created['link'],
                                  V.seal(self.plain(visitor='visitor-01002'), self.key, self.created['link'])),
                         ('refused', 'This link takes no more Comments'))
        # Another link to the same Version takes its own.
        other = links.create(self.state['id'], None, 24, host=HOST)
        item = self.items()[other['link']]
        made = V.take(item, other['link'], V.seal(self.plain(version=other['version'], visitor='visitor-01003'),
                                                   bundle.unb64(item['key']), other['link']))
        self.assertEqual(made['author']['link'], other['link'])
        # A Comment the person resolved still counts; one they deleted does not.
        comments.resolve(self.state['id'], last['id'])
        with self.assertRaisesRegex(V.Refused, 'no more Comments'):
            self.take(text='Still full', visitor='visitor-01004')
        comments.delete(self.state['id'], last['id'])
        self.take(text='In its place', visitor='visitor-01005')
        with self.assertRaisesRegex(V.Refused, 'no more Comments'):
            self.take(text='Full again', visitor='visitor-01006')
        visitors = [c for c in artifacts.get(self.state['id'])['comments'] if c['author']['link'] == self.created['link']]
        self.assertEqual(len(visitors), comments.VISITOR_LINK_COMMENTS)

    def test_answer_says_accepted_or_refused_in_a_sentence_for_the_visitor(self):
        sealed = V.seal(self.plain(), self.key, self.created['link'])
        self.assertEqual(V.answer(self.item, self.created['link'], sealed), ('accepted', ''))
        status, reason = V.answer(self.item, self.created['link'],
                                  V.seal(self.plain(text='x' * 2001), self.key, self.created['link']))
        self.assertEqual(status, 'refused')
        self.assertIn('at most 2000 characters', reason)
        self.assertLessEqual(len(reason.encode()), 500)
        with patch.object(comments, 'add', side_effect=sqlite3.OperationalError('database is locked')), \
                self.assertLogs('imprint.artifacts.visitor_comments', 'WARNING'):
            self.assertEqual(V.answer(self.item, self.created['link'], sealed), ('refused', V.UNKEPT))
        with patch.object(comments, 'add', side_effect=TypeError('defect')), \
                self.assertLogs('imprint.artifacts.visitor_comments', 'ERROR'):
            self.assertEqual(V.answer(self.item, self.created['link'], sealed), ('refused', V.UNKEPT))
        self.assertEqual(V._reason('word ' * 200)[-1], '…')
        self.assertLessEqual(len(V._reason('word ' * 200)), V.REASON_CHARS)

    def test_a_listeners_defect_does_not_refuse_a_kept_comment(self):
        def broken(link, comment):
            raise RuntimeError('defect')
        V.on_stored(broken)
        self.addCleanup(V.forget_listener, broken)
        with self.assertLogs('imprint.artifacts.visitor_comments', 'ERROR'):
            made = self.take()
        self.assertEqual(self.stored, [(self.created['link'], made['id'])])
        V.forget_listener(broken)
        V.on_stored(self.heard)  # registered once
        self.take(text='Again')
        self.assertEqual(len(self.stored), 2)

    def test_a_picture_takes_a_point_and_a_document_a_passage(self):
        image = artifacts.create(title='Logo', description=DESCRIPTION, actor=AGENT,
                                 files={'logo.svg': '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'})
        notes = artifacts.create(title='Notes', description=DESCRIPTION, actor=AGENT,
                                 files={'notes.md': '# Notes\n\nWe ship on **Monday** after the review.\n'})
        for state, pin, kept in (
                (image, {'type': 'point', 'x': .25, 'y': .75}, {'type': 'point', 'x': .25, 'y': .75}),
                (notes, {'type': 'passage', 'quote': 'Monday', 'prefix': 'We ship on ', 'suffix': ' after'},
                 'Monday')):
            created = links.create(state['id'], None, 24, host=HOST)
            item = self.items()[created['link']]
            made = V.take(item, created['link'], V.seal(self.plain(version=created['version'], pin=pin),
                                                        bundle.unb64(item['key']), created['link']))
            if isinstance(kept, dict):
                self.assertEqual(made['pin'], kept)
            else:
                self.assertEqual(made['pin']['quote'], kept)


class ProviderCommentTests(ProviderTestCase):
    def test_the_provider_answers_a_relays_comment_on_the_same_connection(self):
        state, created = self.make_shared()
        item = self.items()[created['link']]
        key = bundle.unb64(item['key'])

        def sealed(**changes):
            plain = {'text': 'Nice', 'name': 'Eek', 'visitor': 'eek-visitor-01', 'version': created['version'],
                     'pin': None, **changes}
            return V.seal(plain, key, created['link'])

        async def scenario():
            async with FakeRelay() as relay:
                provider = share_provider.Provider(relay.relay, HOST, {})
                await provider.set_links(self.items())
                task = asyncio.create_task(provider.run())
                try:
                    await asyncio.wait_for(relay.connected.wait(), 10)
                    await relay.frame()  # announce
                    sends = [(7, created['link'], sealed()),
                             (8, created['link'], sealed(version='v0000000000')),
                             (9, 'a' * 24, sealed()),
                             (10, created['link'], 'not sealed')]
                    for req, link, data in sends:
                        await relay.ws.send(json.dumps({'type': 'comment', 'req': req, 'link': link, 'data': data}))
                    answers = {}
                    for _ in sends:
                        frame = await relay.frame()
                        answers[frame.pop('req')] = frame
                    self.assertEqual(answers[7], {'type': 'commented', 'status': 'accepted'})
                    self.assertEqual(answers[8], {'type': 'commented', 'status': 'refused',
                                                  'reason': 'That Public link does not show this Version.'})
                    self.assertEqual(answers[9], {'type': 'commented', 'status': 'refused',
                                                  'reason': 'This device no longer shares that link.'})
                    self.assertEqual(answers[10], {'type': 'commented', 'status': 'refused',
                                                   'reason': 'This is not a sealed Comment.'})
                    # A frame without its request number is not answered; a get still is.
                    await relay.ws.send(json.dumps({'type': 'comment', 'link': created['link'], 'data': sealed()}))
                    head, _, _ = await relay.fetch(created['link'])
                    self.assertEqual(head['status'], 200)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        self.run_async(scenario())
        [made] = artifacts.get(state['id'])['comments']
        self.assertEqual((made['text'], made['author']['name'], made['pin']), ('Nice', 'Eek', None))


if __name__ == '__main__':
    unittest.main()
