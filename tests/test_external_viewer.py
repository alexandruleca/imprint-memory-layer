"""The external viewer boundary, including the historic client's event gate."""
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from imprint import artifacts, config, config_schema, sync_ws
from imprint.artifacts import links, share_provider, store, sync
from test_artifacts_links import LinksTestCase


class ExternalViewerTests(LinksTestCase):
    def setUp(self):
        super().setUp()
        config.register_workspace('peer')
        self.pair = sync_ws.Relay('wss', 'relay.example.com:8443')
        self.relays = self.enterContext(patch.object(links, '_relays', return_value=[self.pair]))
        self.health = {'public_links': 'malicious.example.com', 'public_links_api_version': 2,
                       'viewer_host': 'malicious.example.com', 'relay_origin': 'https://other.example.com'}
        self.reply = self.enterContext(patch('urllib.request.urlopen'))
        self.reply.return_value.__enter__.return_value.read.side_effect = lambda _: json.dumps(self.health).encode()

    def test_address_vector(self):
        vector = json.loads((Path(__file__).parents[1] / 'cmd/share/testdata/viewer-vector.json').read_bytes())
        address = links.address('ignored.example', vector['id'], vector['key'], link_format=2,
                                viewer_host='quentistaryo.com', relay_origin='HTTPS://Sync.Quentistaryo.com:443/')
        self.assertEqual(address, f'https://v-{vector["id"]}-{vector["tag"]}.quentistaryo.com/'
                                  f'?r=https%3A%2F%2Fsync.quentistaryo.com#v=2&key={vector["key"]}')

    def test_relay_cannot_choose_viewer_and_paired_reader_cannot_downgrade(self):
        preview = {'title': 'Poftă & <salut>', 'description': 'Descriere scurtă'}
        made = links.create(self.state['id'], preview=preview)
        url = urlsplit(made['url'])
        self.assertTrue(url.hostname.endswith('.quentistaryo.com'))
        self.assertEqual(parse_qs(url.query), {'r':['https://relay.example.com:8443'], **{k:[v] for k,v in preview.items()}})
        self.assertTrue(url.fragment.startswith('v=2&key='))
        records = [dict(e, type='event') for e in self.events()]
        self.assertNotIn('shared', [r['kind'] for r in records])
        self.assertEqual(sync.import_records(records,'peer')['skipped'],0)
        self.assertEqual(links.addresses(self.state['id'],workspace='peer')[0]['url'],made['url'])
        state = artifacts.get(self.state['id'],'peer')
        self.assertEqual(state['links'][0]['link_format'],2)
        for field in ('key','proof'):
            self.assertNotIn(links.secrets_of('peer',made['link'])[field],json.dumps(state))
        event = next(e for e in records if e['kind']=='shared_external')
        for change in [{'relay_origin':'https://127.0.0.1'}, {'link_format':1}, {'viewer_host':'x@evil.com'},
                       {'preview':{'title':'\n','description':'hello'}}, {'relay_origin':'https://a.com/'},
                       {'key':'a'*43}]:
            bad = dict(event, data={**event['data'],**change})
            self.assertEqual(sync.import_records([bad],'peer')['skipped'],1)
        self.assertEqual(sync.import_records([dict(event,kind='shared')],'peer')['skipped'],1)
        self.relays.return_value = [sync_ws.Relay('wss','other.example.com'), self.pair]
        self.assertIn(made['link'],share_provider.wanted()[self.pair,'malicious.example.com'])
        self.relays.return_value = self.relays.return_value[:1]
        self.assertFalse(any(made['link'] in group for group in share_provider.wanted().values()))

    def test_upgrade_projects_viewer_links_a_legacy_reader_kept_unread(self):
        made = links.create(self.state['id'])
        records = [dict(e, type='event') for e in self.events()]
        sync.import_records(records, 'peer')
        with store.writing('peer') as conn:
            uid = store.uid_of(conn, self.state['id'])
            previous = store.state_of(conn, uid)
            previous['links'] = []
            conn.execute('UPDATE artifacts SET state = ? WHERE uid = ?', (json.dumps(previous), uid))
            conn.execute('PRAGMA user_version = 3')
        self.assertEqual(links.addresses(self.state['id'], workspace='peer')[0]['url'], made['url'])

    def test_legacy_relay_requires_explicit_choice(self):
        del self.health['public_links_api_version']
        with self.assertRaisesRegex(links.Unavailable,'upgrade'):
            links.create(self.state['id'])
        config_schema.set_value('share.viewer_mode','embedded')
        self.assertIn('.malicious.example.com/#',links.create(self.state['id'])['url'])

    def test_generic_link_has_no_preview_or_credential_in_query(self):
        made = links.create(self.state['id'])
        self.assertEqual(list(parse_qs(urlsplit(made['url']).query)),['r'])
        for host in ['x.local', 'localhost','127.0.0.1','a.com?','foo.com:65536','a.com/','a.b:01','a.home.arpa']:
            with self.assertRaises(ValueError):
                config_schema.set_value('share.viewer_host',host)
