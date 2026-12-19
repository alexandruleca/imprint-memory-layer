"""Public links (ADR 0412): the link state Artifacts fold from synced events,
the rule that keeps a shared Version's files, and the person's API."""

from __future__ import annotations

import io
import json
import logging
import os
import threading
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from fastapi.testclient import TestClient

from imprint import artifacts, artifacts_tool, cli_artifacts, config_schema, sync_ws
from imprint.artifacts import bundle, links, store, sync as artifact_sync

from dashboard_client import dashboard_client
from test_artifacts import AGENT, ArtifactsTestCase

HOST = 'share.example'


def forget_relays():
    links._hosts.clear()
    links._failed.clear()
    links._verdicts.clear()


class LinksTestCase(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        forget_relays()
        self.addCleanup(forget_relays)
        self.state = self.make()

    def share(self, version=None, hours=24, **kw):
        return links.create(self.state['id'], version, hours, host=HOST, **kw)

    def events(self, workspace='default', kind=None):
        with store.reading(workspace) as conn:
            found = [store._event(row) for row in conn.execute('SELECT * FROM events ORDER BY hlc, id')]
        return [event for event in found if kind is None or event['kind'] == kind]

    def secrets(self, link):
        data = links.secrets_of('default', link)
        return data['key'], data['proof']

    def serve(self, body, name='127.0.0.1'):
        """A relay's /health answering ``body``, reached by ``name``."""
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                payload = json.dumps(body).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Health)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return sync_ws.Relay('ws', f'{name}:{server.server_address[1]}')


class LinkStateTests(LinksTestCase):
    def test_a_shared_version_is_listed_with_its_expiry_and_its_secrets_stay_in_the_event(self):
        created = self.share()
        key, proof = self.secrets(created['link'])
        self.assertEqual(created['url'], f'https://{created["link"]}.{HOST}/#{key}')
        self.assertEqual(created['link'], bundle.link_id(bundle.unb64(proof)))
        self.assertEqual((created['version'], created['number']), (self.state['latest'], 1))
        state = artifacts.get(self.state['id'])
        [link] = state['links']
        self.assertEqual({k: link[k] for k in ('link', 'version', 'host', 'ended', 'views')},
                         {'link': created['link'], 'version': self.state['latest'], 'host': HOST, 'ended': None,
                          'views': 0})
        self.assertAlmostEqual(link['expires_at'] - link['created_at'], 24 * 3600, delta=5)
        self.assertEqual(link['created_by']['kind'], 'user')
        # Neither secret is anywhere in what MCP tools, the CLI and GET routes read.
        for text in (json.dumps(state), json.dumps(artifacts.listing()),
                     artifacts_tool.read('get', artifact=self.state['id'], workspace='default'),
                     artifacts_tool.read('versions', artifact=self.state['id'], workspace='default')):
            self.assertNotIn(key, text)
            self.assertNotIn(proof, text)

    def test_only_the_person_shares_and_revokes(self):
        with self.assertRaises(PermissionError):
            self.share(actor=AGENT)
        created = self.share()
        with self.assertRaises(PermissionError):
            links.revoke(self.state['id'], created['link'], actor=AGENT)
        with self.assertRaises(PermissionError):
            links.addresses(self.state['id'], actor=AGENT)
        self.assertEqual(len(self.events(kind='shared')), 1)
        self.assertEqual(self.events(kind='unshared'), [])

    def test_a_link_lasts_24_hours_by_default_and_7_days_at_most(self):
        for hours in (0, -1, 168.01, 'a day', None, float('nan'), float('inf')):
            with self.subTest(hours=hours), self.assertRaises(ValueError):
                self.share(hours=hours)
        week = self.share(hours=168)
        self.assertEqual(links.DEFAULT_HOURS, 24)
        self.assertEqual(links.MAX_HOURS, 168)
        [link] = artifacts.get(self.state['id'])['links']
        self.assertAlmostEqual(link['expires_at'] - link['created_at'], 168 * 3600, delta=5)
        self.assertEqual(link['link'], week['link'])

    def test_a_version_is_shared_by_number_or_id_and_unknown_ones_are_refused(self):
        second = artifacts.publish(self.state['id'], base=self.state['latest'], files={'style.css': 'h2{}'},
                                   note='Smaller', actor=AGENT)
        self.assertEqual(self.share('v1')['version'], self.state['latest'])
        self.assertEqual(self.share()['version'], second['latest'])
        with self.assertRaises(LookupError):
            self.share('v9')
        with self.assertRaises(LookupError):
            links.create('A-zzzzz', None, host=HOST)

    def test_revoking_ends_a_link_once_and_names_who_ended_it(self):
        created = self.share()
        links.revoke(self.state['id'], created['link'])
        links.revoke(self.state['id'], created['link'])  # already ended: nothing more is recorded
        [unshared] = self.events(kind='unshared')
        self.assertEqual(unshared['data'], {'link': created['link'], 'reason': 'revoked'})
        [link] = artifacts.get(self.state['id'])['links']
        self.assertEqual((link['ended']['reason'], link['ended']['by']['kind']), ('revoked', 'user'))
        self.assertEqual(links.live(artifacts.get(self.state['id'])), [])
        with self.assertRaises(LookupError):
            links.revoke(self.state['id'], 'a' * 24)

    def test_expired_links_are_ended_by_imprint_and_live_ones_are_left(self):
        short = self.share(hours=1)
        long = self.share(hours=48)
        later = short['expires_at'] + 1
        self.assertEqual(links.end_expired('default', now=later), [(self.state['id'], short['link'])])
        self.assertEqual(links.end_expired('default', now=later), [])
        ended = {link['link']: link['ended'] for link in artifacts.get(self.state['id'])['links']}
        self.assertEqual((ended[short['link']]['reason'], ended[short['link']]['by']['kind']), ('expired', 'system'))
        self.assertIsNone(ended[long['link']])
        self.assertEqual([link['link'] for link in links.live(artifacts.get(self.state['id']), now=later)],
                         [long['link']])

    def test_views_are_each_devices_highest_count_summed(self):
        created = self.share()
        uid = self.events(kind='shared')[0]['artifact']
        from imprint.tasks.actors import SYSTEM, _actor
        with store.writing('default') as conn:
            for device, count in (('device-a', 3), ('device-b', 5), ('device-a', 4), ('device-a', 2)):
                store.append(conn, uid, 'share_views', {'link': created['link'], 'device': device, 'count': count},
                             _actor(SYSTEM))
            store.project(conn, uid)
        [link] = artifacts.get(self.state['id'])['links']
        self.assertEqual(link['views'], 9)

    def test_addresses_give_the_person_every_link_with_its_url(self):
        first = self.share()
        second = self.share(hours=2)
        links.revoke(self.state['id'], first['link'])
        shown = {link['link']: link for link in links.addresses(self.state['id'])}
        self.assertEqual(shown[first['link']]['url'], first['url'])
        self.assertEqual(shown[second['link']]['url'], second['url'])
        self.assertEqual(shown[first['link']]['ended']['reason'], 'revoked')
        self.assertEqual(links.address('share.localhost', 'a' * 24, 'k'), f'http://{"a" * 24}.share.localhost/#k')

    def test_mcp_tools_and_the_cli_say_a_version_is_shared_and_until_when(self):
        created = self.share()
        until = artifacts_tool._when(created['expires_at'])
        text = artifacts_tool.read('get', artifact=self.state['id'], workspace='default')
        self.assertIn(f'shared by a Public link until {until}', text)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli_artifacts.main(['show', self.state['id']]), 0)
        self.assertIn(f'shared until {until}', output.getvalue())
        key, proof = self.secrets(created['link'])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli_artifacts.main(['show', self.state['id'], '--json']), 0)
        self.assertNotIn(key, output.getvalue())
        self.assertNotIn(proof, output.getvalue())
        links.revoke(self.state['id'], created['link'])
        self.assertNotIn('shared by a Public link',
                         artifacts_tool.read('get', artifact=self.state['id'], workspace='default'))


class KeepRuleTests(LinksTestCase):
    def publish_past_the_kept(self, state):
        for number in range(state['number'] + 1, artifacts.KEEP_VERSIONS + 2):
            state = artifacts.publish(state['id'], base=state['latest'], files={'style.css': f'h{number}{{}}'},
                                      note=f'Heading {number}', actor=AGENT)
        return state

    def css_of(self, state, version):
        return next(f['sha256'] for f in artifacts.version_of(state, version)['files'] if f['path'] == 'style.css')

    def test_a_shared_version_keeps_its_files_until_its_link_ends(self):
        created = self.share('v1')
        state = self.publish_past_the_kept(self.state)
        first = artifacts.version_of(state, 'v1')
        self.assertFalse(first['pruned'])
        self.assertTrue(store.has_file('default', self.css_of(state, 'v1')))
        links.revoke(state['id'], created['link'])
        state = artifacts.get(state['id'])
        self.assertTrue(artifacts.version_of(state, 'v1')['pruned'])
        self.assertFalse(store.has_file('default', self.css_of(state, 'v1')))

    def test_an_expired_link_lets_its_version_be_pruned(self):
        created = self.share('v1', hours=1)
        state = self.publish_past_the_kept(self.state)
        self.assertFalse(artifacts.version_of(state, 'v1')['pruned'])
        links.end_expired('default', now=created['expires_at'] + 1)
        self.assertTrue(artifacts.version_of(artifacts.get(state['id']), 'v1')['pruned'])

    def test_a_pruned_version_cannot_be_shared(self):
        state = self.publish_past_the_kept(self.state)
        with self.assertRaisesRegex(ValueError, 'pruned'):
            links.create(state['id'], 'v1', host=HOST)


class SyncTests(LinksTestCase):
    def setUp(self):
        super().setUp()
        from imprint import config
        config.register_workspace('peer')

    def records(self, workspace='default'):
        return [dict(event, type='event') for event in self.events(workspace)]

    def test_links_reach_the_other_device_and_it_prunes_alike(self):
        created = self.share()
        from imprint.tasks.actors import SYSTEM, _actor
        uid = self.events(kind='shared')[0]['artifact']
        with store.writing('default') as conn:
            store.append(conn, uid, 'share_views', {'link': created['link'], 'device': 'device-a', 'count': 2},
                         _actor(SYSTEM))
            store.project(conn, uid)
        stats = artifact_sync.import_records(self.records(), 'peer')
        self.assertEqual(stats['skipped'], 0)
        here, there = artifacts.get(self.state['id']), artifacts.get(self.state['id'], 'peer')
        self.assertEqual(there['links'], here['links'])
        self.assertEqual(there['links'][0]['views'], 2)
        # The other device answers for it: it reads the same key and proof.
        self.assertEqual(links.secrets_of('peer', created['link'])['key'],
                         links.secrets_of('default', created['link'])['key'])
        links.revoke(self.state['id'], created['link'])
        artifact_sync.import_records(self.records(), 'peer')
        self.assertEqual(artifacts.get(self.state['id'], 'peer')['links'][0]['ended']['reason'], 'revoked')

    def test_malformed_and_unauthorised_link_events_are_refused(self):
        created = self.share()
        shared = next(r for r in self.records() if r['kind'] == 'shared')
        others = [r for r in self.records() if r['kind'] != 'shared']
        _, proof = bundle.new_secrets()
        data = shared['data']

        def variant(record=shared, **changes):
            given = changes.pop('data', {})
            return dict(record, id=os.urandom(16).hex(), **changes, data={**record['data'], **given})

        unshared = {**shared, 'kind': 'unshared', 'data': {'link': created['link'], 'reason': 'revoked'}}
        views = {**shared, 'kind': 'share_views', 'actor': 'system',
                 'data': {'link': created['link'], 'device': 'device-b', 'count': 1}}
        non_canonical = data['proof'][:-1] + ('B' if data['proof'][-1] == 'A' else 'A')
        broken = [
            variant(actor='agent'),                                       # an agent shared
            variant(actor='system'),                                      # Imprint never shares
            variant(data={'link': 'a' * 24}),                             # an id its proof does not give
            variant(data={'proof': bundle.b64(proof)}),                   # the same, from the other side
            variant(data={'proof': non_canonical}),                       # not one spelling of 32 bytes
            variant(data={'key': 'short'}),
            variant(data={'version': "v1'; *"}),
            variant(data={'host': 'Share.Example'}),
            variant(data={'host': 'share example'}),
            variant(data={'expires_at': shared['recorded_at'] + 7 * 86400 + 3600}),  # beyond 7 days
            variant(data={'expires_at': shared['recorded_at'] - 1}),     # already over
            variant(data={'expires_at': float('inf')}),
            variant(data={'expires_at': '2027-01-01'}),
            variant(data={'expires_at': 2 ** 1100}),                     # math.isfinite would raise
            variant(recorded_at=2 ** 1100),
            variant(data={'host': 'share.example.'}),
            variant(data={'host': 'share.example:65536'}),
            variant(unshared, actor='agent'),
            variant(unshared, data={'reason': 'bored'}),
            variant(unshared, data={'link': 'A' * 24}),
            variant(views, actor='user'),
            variant(views, data={'count': -1}),
            variant(views, data={'count': 1.5}),
            variant(views, data={'device': ''}),
        ]
        stats = artifact_sync.import_records(others + broken, 'peer')
        self.assertEqual(stats['skipped'], len(broken))
        self.assertEqual(artifacts.get(self.state['id'], 'peer')['links'], [])

    def test_a_link_through_a_relay_on_this_computer_and_its_expiry_reach_the_other_device(self):
        created = links.create(self.state['id'], None, 1, host='localhost:8443')
        self.assertTrue(created['url'].startswith(f'http://{created["link"]}.localhost:8443/#'))
        links.end_expired('default', now=created['expires_at'] + 1)
        stats = artifact_sync.import_records(self.records(), 'peer')
        self.assertEqual(stats['skipped'], 0)
        [link] = artifacts.get(self.state['id'], 'peer')['links']
        self.assertEqual((link['host'], link['ended']['reason'], link['ended']['by']['kind']),
                         ('localhost:8443', 'expired', 'system'))

    def test_a_shared_event_written_locally_by_anyone_but_the_person_lists_no_link(self):
        # A store holding such an event (an older release, a hand edit) still
        # folds it into nothing, so no device answers for it.
        from imprint.tasks.actors import _actor
        uid = self.events(kind='created')[0]['artifact']
        key, proof = bundle.new_secrets()
        with store.writing('default') as conn:
            store.append(conn, uid, 'shared', {'version': self.state['latest'], 'link': bundle.link_id(proof),
                                               'proof': bundle.b64(proof), 'key': bundle.b64(key), 'host': HOST,
                                               'expires_at': 4102444800.0}, _actor(AGENT))
            store.project(conn, uid)
        self.assertEqual(artifacts.get(self.state['id'])['links'], [])
        self.assertIsNone(links.secrets_of('default', bundle.link_id(proof)))


class EmbeddedLinksTestCase(LinksTestCase):
    def setUp(self):
        super().setUp()
        config_schema.set_value('share.viewer_mode', 'embedded')


class ShareHostTests(EmbeddedLinksTestCase):
    def test_no_paired_device_means_no_public_links(self):
        with patch('imprint.sync_pairs.pairs', return_value=[]):
            host, why = links.share_host('default')
            self.assertIsNone(host)
            self.assertIn('pair a device', why)
            with self.assertRaises(links.Unavailable):
                links.create(self.state['id'])

    def test_the_relays_of_this_workspaces_pairs_are_asked(self):
        pairs = [{'workspace': 'default', 'relay': 'relay.example'},
                 {'workspace': 'default', 'relay': 'ws://127.0.0.1:9000'},
                 {'workspace': 'default', 'relay': 'relay.example'},
                 {'workspace': 'work', 'relay': 'other.example'},
                 {'workspace': 'default', 'relay': 'off.example', 'enabled': False}]
        with patch('imprint.sync_pairs.pairs', return_value=pairs):
            self.assertEqual([links.health_url(relay) for relay in links._relays('default')],
                             ['https://relay.example/health', 'http://127.0.0.1:9000/health'])

    def test_a_relay_that_serves_links_gives_its_host_and_one_that_does_not_says_why(self):
        serving = self.serve({'ok': True, 'public_links': 'Share.Example'})
        plain = self.serve({'ok': True})
        with patch.object(links, '_relays', return_value=[plain]):
            host, why = links.share_host('default')
            self.assertIsNone(host)
            self.assertIn('--public-links', why)
            with self.assertRaises(links.Unavailable):
                links.create(self.state['id'])
        with patch.object(links, '_relays', return_value=[plain, serving]):
            self.assertEqual(links.share_host('default'), ('share.example', ''))
            self.assertEqual(links.share_relay('default'), (serving, 'share.example', ''))
            created = links.create(self.state['id'])
            self.assertTrue(created['url'].startswith(f'https://{created["link"]}.share.example/#'))

    def test_only_a_host_every_device_takes_is_used(self):
        for reported, expected in (('Share.Example', 'share.example'), ('localhost:8443', 'localhost:8443'),
                                   ('share.example.', None), ('share example', None), ('share.example:0', None),
                                   ('x', None), (['share.example'], None)):
            with self.subTest(reported=reported):
                forget_relays()
                with patch.object(links, '_relays', return_value=[self.serve({'public_links': reported})]):
                    host, why = links.share_host('default')
                self.assertEqual(host, expected)
                if expected is None and isinstance(reported, str):
                    self.assertIn('not a host name', why)

    def test_a_relay_that_answers_something_other_than_http_says_so(self):
        import socket
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        self.addCleanup(listener.close)

        def garbage():
            connection, _ = listener.accept()
            with connection:
                connection.recv(1024)
                connection.sendall(b'\x15\x03\x01\x00\x02\x02\x46')  # a TLS alert, not HTTP
        threading.Thread(target=garbage, daemon=True).start()
        host, why, answered, _, _ = links._asked(f'http://127.0.0.1:{listener.getsockname()[1]}/health')
        self.assertIsNone(host)
        self.assertFalse(answered)
        self.assertIn('did not answer', why)

    def test_an_answer_is_trusted_for_ten_minutes_unless_asked_afresh(self):
        relay = sync_ws.Relay('wss', 'relay.example')
        with patch.object(links, '_relays', return_value=[relay]), \
                patch.object(links, '_asked', return_value=('share.example', '', True, 'open', {})) as asked:
            links.share_host('default')
            links.share_host('default')
            self.assertEqual(asked.call_count, 1)
            links.share_host('default', fresh=True)
            self.assertEqual(asked.call_count, 2)
            with patch.object(links.time, 'monotonic', return_value=links.time.monotonic() + links.HOST_TTL + 1):
                links.share_host('default')
            self.assertEqual(asked.call_count, 3)

    def test_a_relay_that_stops_answering_keeps_what_it_said_and_one_never_heard_is_asked_again_soon(self):
        relay = sync_ws.Relay('wss', 'relay.example')
        clock = [1000.0]
        answers = [('share.example', '', True, 'open', {}), (None, 'Your relay did not answer (timed out)', False, 'open', {})]
        with patch.object(links, '_relays', return_value=[relay]), \
                patch.object(links.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(links, '_asked', side_effect=lambda url: answers[0]) as asked:
            self.assertEqual(links.share_host('default'), ('share.example', ''))
            answers.pop(0)
            clock[0] += links.HOST_TTL + 1
            self.assertEqual(links.share_host('default'), ('share.example', ''))  # what it said last
            self.assertEqual(asked.call_count, 2)
            clock[0] += 1
            links.share_host('default')
            self.assertEqual(asked.call_count, 2)  # not asked again at once ...
            clock[0] += links.HOST_RETRY
            links.share_host('default')
            self.assertEqual(asked.call_count, 3)  # ... but well before ten minutes
        forget_relays()
        with patch.object(links, '_relays', return_value=[relay]), \
                patch.object(links, '_asked', return_value=(None, 'Your relay did not answer (offline)', False, 'open', {})):
            self.assertEqual(links.share_host('default'), (None, 'Your relay did not answer (offline)'))

    def test_a_relay_that_does_not_answer_says_so(self):
        host, why, answered, _, _ = links._asked('http://127.0.0.1:9/health')
        self.assertFalse(answered)
        self.assertIsNone(host)
        self.assertIn('did not answer', why)

    def test_a_relay_behind_cloudflare_is_asked_as_imprint_not_as_pythons_default_client(self):
        # Cloudflare's Browser Integrity Check, on by default, answers 403
        # "error code: 1010" to Python-urllib's signature, before the relay.
        class Cloudflare(BaseHTTPRequestHandler):
            def do_GET(self):
                agent = self.headers.get('User-Agent', '')
                refused = not agent or agent.startswith('Python-urllib')
                payload = b'error code: 1010' if refused else json.dumps({'public_links': HOST}).encode()
                self.send_response(403 if refused else 200)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Cloudflare)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, why, answered, _, _ = links._asked(f'http://127.0.0.1:{server.server_address[1]}/health')
        self.assertEqual((host, why, answered), (HOST, '', True))


TOKEN = 'q5Yv3Jx2mWnR8sKdT0bLhPzA7uEgC1oFiN4yVwX6eQ9'
OTHER_TOKEN = 'Zk8_Ue2-Wq5Lr1Xc9Vb3Nm7Ah0Sd4Fg6Jh2Kl8Pt1Qy'


class ShareTokenTests(EmbeddedLinksTestCase):
    """ADR 0413: a relay that asks for its operator's share token serves
    this device only with one it takes, and Share says why not. The token
    goes to the relay that issued it alone, protected, and only when asked."""

    def setUp(self):
        super().setUp()
        self.tokened = self.serve({'ok': True, 'public_links': HOST, 'public_links_access': 'token'}, 'localhost')
        self.mine = f'{self.tokened.host}/{TOKEN}'

    def test_the_relay_reports_who_may_share(self):
        for body, access in (({'public_links': HOST, 'public_links_access': 'token'}, 'token'),
                             ({'public_links': HOST, 'public_links_access': 'open'}, 'open'),
                             ({'public_links': HOST}, 'open'),  # a relay built before ADR 0413
                             ({'public_links': HOST, 'public_links_access': ['token']}, 'open')):
            with self.subTest(body=body):
                self.assertEqual(links._asked(links.health_url(self.serve(body)))[3], access)

    def test_the_setting_is_a_relay_host_and_a_token(self):
        for given, kept in ((f'sync.Example.com/{TOKEN}', f'sync.example.com/{TOKEN}'),
                            (f'wss://sync.example.com:8443/{TOKEN}', f'sync.example.com:8443/{TOKEN}'),
                            (f'[::1]:8430/{TOKEN}', f'[::1]:8430/{TOKEN}'), ('', '')):
            with self.subTest(given=given):
                config_schema.set_value('share.token', given)
                self.assertEqual(config_schema.resolve('share.token')[0], kept)
        for bad in (TOKEN, f'/{TOKEN}', f'sync.example.com/{TOKEN[:31]}', f'sync.example.com/{TOKEN}\r\nX: 1',
                    f'sync example.com/{TOKEN}', f'sync.example.com/{TOKEN}=', f'user@sync.example.com/{TOKEN}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as refused:
                config_schema.set_value('share.token', bad)
            self.assertNotIn(TOKEN[:31], str(refused.exception))

    def test_without_a_token_for_the_relay_share_names_it(self):
        for setting in ('', f'other.example/{TOKEN}'):
            with self.subTest(setting=setting), patch.object(links, '_relays', return_value=[self.tokened]), \
                    patch.object(links, '_check_token') as check:
                forget_relays()
                config_schema.set_value('share.token', setting)
                host, why = links.share_host('default')
                self.assertIsNone(host)
                self.assertEqual(why, links.token_missing(self.tokened.host))
                self.assertIn(f'istaryo config set share.token {self.tokened.host}/<token>', why)
                with self.assertRaises(links.Unavailable):
                    links.create(self.state['id'])
                # The share provider does not connect either: the relay would refuse it.
                self.assertEqual(links.share_relay('default', answering=True),
                                 (None, None, links.token_missing(self.tokened.host)))
                self.assertEqual(links.token_for(self.tokened), '')
                check.assert_not_called()

    def test_a_token_is_checked_once_and_again_when_asked_afresh(self):
        config_schema.set_value('share.token', self.mine)
        with patch.object(links, '_relays', return_value=[self.tokened]), \
                patch.object(links, '_check_token', return_value=True) as check:
            self.assertEqual(links.share_host('default'), (HOST, ''))
            self.assertEqual(links.share_host('default'), (HOST, ''))
            check.assert_called_once_with(self.tokened, TOKEN)
            links.share_host('default', fresh=True)
            self.assertEqual(check.call_count, 2)
            created = links.create(self.state['id'])
            self.assertTrue(created['url'].startswith(f'https://{created["link"]}.{HOST}/#'))
        self.assertEqual(links.token_for(self.tokened), TOKEN)

    def test_a_refused_token_says_so_until_another_is_set_or_the_relay_takes_it(self):
        config_schema.set_value('share.token', self.mine)
        refused = links.token_refused(self.tokened.host)
        with patch.object(links, '_relays', return_value=[self.tokened]), \
                patch.object(links, '_check_token', return_value=False) as check:
            self.assertEqual(links.share_host('default'), (None, refused))
            self.assertIn(f'istaryo config set share.token {self.tokened.host}/<token>', refused)
            with self.assertRaises(links.Unavailable):
                links.create(self.state['id'])
            self.assertEqual(check.call_count, 1)
            # The provider keeps the relay, to notice when the operator lists the token again.
            self.assertEqual(links.share_relay('default', answering=True), (self.tokened, HOST, ''))
            self.assertEqual(check.call_count, 1)
            # A share connection the relay takes clears the refusal.
            links.token_verdict(self.tokened, TOKEN, True)
            self.assertEqual(links.share_host('default'), (HOST, ''))
            links.token_verdict(self.tokened, TOKEN, False)
            self.assertEqual(links.share_host('default'), (None, refused))
            # Another token is asked about afresh.
            config_schema.set_value('share.token', f'{self.tokened.host}/{OTHER_TOKEN}')
            check.return_value = True
            self.assertEqual(links.share_host('default'), (HOST, ''))
            check.assert_called_with(self.tokened, OTHER_TOKEN)
        self.assertNotIn(TOKEN.encode(), b''.join(digest for digest, _ in links._verdicts.values()))

    def test_only_the_relay_that_issued_the_token_is_asked_with_it(self):
        # Another relay the workspace syncs through, asking for a token too:
        # the same name on another port is another relay.
        other = self.serve({'ok': True, 'public_links': HOST, 'public_links_access': 'token'}, 'localhost')
        config_schema.set_value('share.token', self.mine)
        with patch.object(links, '_relays', return_value=[other, self.tokened]), \
                patch.object(links, '_check_token', return_value=True) as check:
            self.assertEqual(links.share_relay('default'), (self.tokened, HOST, ''))
            self.assertEqual(links.share_relay('default', answering=True), (self.tokened, HOST, ''))
            self.assertEqual(links.share_relay('default', fresh=True), (self.tokened, HOST, ''))
        self.assertEqual([call.args for call in check.call_args_list], [(self.tokened, TOKEN)] * 2)
        self.assertEqual(links.token_for(other), '')
        # Hosts compare without case, and only whole.
        for host, given in (('Sync.Example.com', TOKEN), ('sync.example.com:443', ''), ('example.com', ''),
                            ('evil-sync.example.com', ''), ('sync.example.com.evil', '')):
            with self.subTest(host=host):
                config_schema.set_value('share.token', f'sync.example.com/{TOKEN}')
                self.assertEqual(links.token_for(sync_ws.Relay('wss', host), 'token'), given)

    def test_a_token_set_for_a_host_the_default_relay_moved_from_goes_to_it_where_it_is_now(self):
        """The default relay moved to sync.quentistaryo.com: a token its
        operator gave for an earlier host is the default relay's, as pairings
        saved with that host are."""
        moved = sync_ws.parse_relay('wss://sync.alexandruleca.com')
        for old in ('sync.alexandruleca.com', 'imprint.alexandruleca.com', 'Sync.Alexandruleca.com'):
            with self.subTest(old=old):
                config_schema.set_value('share.token', f'{old}/{TOKEN}')
                self.assertEqual(links.token_for(moved, 'token'), TOKEN)
                self.assertEqual(links.token_for(sync_ws.Relay('wss', 'sync.quentistaryo.com'), 'token'), TOKEN)
                self.assertEqual(links.token_for(sync_ws.Relay('wss', 'sync.example.com'), 'token'), '')
        config_schema.set_value('share.token', f'sync.alexandruleca.com.evil/{TOKEN}')
        self.assertEqual(links.token_for(sync_ws.Relay('wss', 'sync.quentistaryo.com'), 'token'), '')

    def test_an_unprotected_relay_never_gets_the_token(self):
        plain = self.serve({'ok': True, 'public_links': HOST, 'public_links_access': 'token'})  # ws://127.0.0.1
        config_schema.set_value('share.token', f'{plain.host}/{TOKEN}')
        with patch.object(links, '_relays', return_value=[plain]), patch.object(links, '_check_token') as check:
            self.assertEqual(links.share_host('default'), (None, links.token_unprotected(plain.host)))
        check.assert_not_called()
        self.assertEqual(links.token_for(plain), '')
        self.assertEqual(links.token_for(sync_ws.Relay('wss', plain.host), 'token'), TOKEN)

    def test_a_relay_that_cannot_be_asked_about_the_token_is_not_called_refused(self):
        config_schema.set_value('share.token', self.mine)
        with patch.object(links, '_relays', return_value=[self.tokened]):
            self.assertIsNone(links._check_token(sync_ws.Relay('ws', 'localhost:9'), TOKEN))
            with patch.object(links, '_check_token', return_value=None):
                self.assertEqual(links.share_host('default'), (HOST, ''))

    def test_an_open_relay_needs_and_gets_no_token(self):
        open_relay = self.serve({'ok': True, 'public_links': HOST, 'public_links_access': 'open'}, 'localhost')
        config_schema.set_value('share.token', f'{open_relay.host}/{TOKEN}')
        with patch.object(links, '_relays', return_value=[open_relay]), \
                patch.object(links, '_check_token') as check:
            self.assertEqual(links.share_host('default'), (HOST, ''))
            self.assertEqual(links.share_host('default', fresh=True), (HOST, ''))
        check.assert_not_called()
        self.assertEqual(links.token_for(open_relay), '')
        self.assertEqual(links.share_headers(''), {})

    def test_the_token_never_leaves_this_device_but_in_its_header(self):
        refused = links.token_refused(self.tokened.host)
        output = io.StringIO()
        with redirect_stdout(output), self.assertLogs(level='DEBUG') as logs:
            logging.getLogger('imprint').debug('captured')
            config_schema.cli_set('share.token', self.mine)
            config_schema.cli_get('share.token')
            config_schema.cli_list()
            config_schema.cli_status_overrides()
            with patch.object(links, '_relays', return_value=[self.tokened]), \
                    patch.object(links, '_check_token', return_value=True):
                created = links.create(self.state['id'])
            with patch.dict(os.environ, {'IMPRINT_SHARE_TOKEN': self.mine[:30] + ' ' + self.mine[30:]}):
                config_schema.resolve('share.token')  # an invalid value warns, masked
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertIn('****' + TOKEN[-4:], output.getvalue())
        self.assertNotIn(TOKEN[:20], '\n'.join(logs.output))
        self.assertEqual(json.loads((self.data / 'config.json').read_text())['share']['token'], self.mine)
        with self.assertRaises(ValueError):
            config_schema.set_value('share.token', self.mine, until_tasks=['T-aaaaa'])
        # Nothing synced carries it.
        self.assertEqual(len(self.events(kind='shared')), 1)
        self.assertNotIn(TOKEN, json.dumps(self.events(), default=str))
        self.assertNotIn(TOKEN, json.dumps(artifacts.get(self.state['id']), default=str))
        self.assertNotIn(TOKEN, created['url'])
        # Nor any route the dashboard reads.
        from imprint.api import app
        client = dashboard_client(app)
        with patch.object(links, '_relays', return_value=[self.tokened]), \
                patch.object(links, '_check_token', return_value=False):
            for path in ('/api/config', '/api/config/share.token', '/api/artifacts/links/share-host?fresh=true',
                         f'/api/artifacts/{self.state["id"]}'):
                answer = client.get(path)
                self.assertEqual(answer.status_code, 200, (path, answer.text))
                self.assertNotIn(TOKEN, answer.text)
            self.assertEqual(client.get('/api/artifacts/links/share-host').json()['reason'], refused)
        self.assertEqual(client.get('/api/config/share.token').json()['value'], '****' + TOKEN[-4:])


class ApiTests(EmbeddedLinksTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        patcher = patch.object(links, 'share_host', return_value=(HOST, ''))
        self.share_host = patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_person_shares_lists_and_revokes_with_the_dashboard_secret(self):
        artifact, v1 = self.state['id'], self.state['latest']
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        for path in (f'/api/artifacts/{artifact}/versions/{v1}/share', f'/api/artifacts/{artifact}/links',
                     f'/api/artifacts/{artifact}/links/{"a" * 24}/revoke'):
            with self.subTest(path=path):
                self.assertEqual(anyone.post(path, json={}).status_code, 403)
        self.assertEqual(self.events(kind='shared'), [])

        made = self.client.post(f'/api/artifacts/{artifact}/versions/{v1}/share', json={'hours': 2})
        self.assertEqual(made.status_code, 200, made.text)
        created = made.json()['created']
        key, proof = self.secrets(created['link'])
        self.assertEqual(created['url'], f'https://{created["link"]}.{HOST}/#{key}')
        [link] = made.json()['links']
        self.assertEqual((link['url'], link['number'], link['live'], link['views']), (created['url'], 1, True, 0))
        self.assertEqual(made.json()['versions'][-1]['shared'], 1)

        detail = self.client.get(f'/api/artifacts/{artifact}')
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('url', detail.json()['links'][0])
        for response in (detail, self.client.get('/api/artifacts')):
            self.assertNotIn(key, response.text)
            self.assertNotIn(proof, response.text)
        self.assertNotIn(proof, made.text)

        listed = self.client.post(f'/api/artifacts/{artifact}/links', json={})
        self.assertEqual(listed.json()['links'][0]['url'], created['url'])

        ended = self.client.post(f'/api/artifacts/{artifact}/links/{created["link"]}/revoke', json={})
        self.assertEqual(ended.status_code, 200, ended.text)
        [link] = ended.json()['links']
        self.assertFalse(link['live'])
        self.assertEqual(link['ended']['reason'], 'revoked')
        self.assertEqual(ended.json()['versions'][-1]['shared'], 0)

    def test_refusals_carry_their_reason(self):
        artifact, v1 = self.state['id'], self.state['latest']
        too_long = self.client.post(f'/api/artifacts/{artifact}/versions/{v1}/share', json={'hours': 169})
        self.assertEqual(too_long.status_code, 400)
        self.assertIn('168', too_long.json()['error'])
        self.assertEqual(self.client.post(f'/api/artifacts/{artifact}/links/{"a" * 24}/revoke', json={}).status_code,
                         404)
        self.assertEqual(self.client.post('/api/artifacts/A-zzzzz/links', json={}).status_code, 404)
        with patch.object(links, 'share_host', return_value=(None, 'Your relay does not serve Public links')):
            refused = self.client.post(f'/api/artifacts/{artifact}/versions/{v1}/share', json={})
            self.assertEqual(refused.status_code, 503)
            self.assertIn('does not serve', refused.json()['error'])
            asked = self.client.get('/api/artifacts/links/share-host')
            self.assertEqual(asked.json()['host'], None)
        self.assertEqual(self.client.get('/api/artifacts/links/share-host').json(),
                         {'host': HOST, 'reason': '', 'default_hours': 24, 'max_hours': 168,
                          'viewer_mode': 'embedded', 'viewer_host': HOST})
        links.share_host.side_effect = ValueError('Unknown workspace: gone')
        self.assertEqual(self.client.get('/api/artifacts/links/share-host?workspace=gone').status_code, 400)
        self.assertEqual(self.events(kind='shared'), [])

