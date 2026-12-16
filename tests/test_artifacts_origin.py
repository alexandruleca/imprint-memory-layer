"""The Artifact origin and the library's API (ADR 0407): Artifacts' files are
served on a second loopback port under a policy that confines each page to
its own Version and a sandbox, the dashboard API answers nothing an
Artifact page asks, and only the person changes Artifacts there."""

import io
import json
import os
import socket
import urllib.error
import urllib.request
import zipfile
import threading
from unittest.mock import DEFAULT, patch

from fastapi.testclient import TestClient

from imprint import artifacts
from imprint.artifacts import anchors, origin, render

from dashboard_client import dashboard_client
from test_artifacts import AGENT, DESCRIPTION, PNG, ArtifactsTestCase

HOST = '127.0.0.1:8421'


def get(path, *, host=HOST, peer='127.0.0.1', method='GET', query=''):
    status, body, headers = origin.respond(method, path, query, host, peer)
    return status, body, dict(headers)


class OriginTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        self.state = self.make(files={'index.html': '<!DOCTYPE html><h1>Plans</h1><script>fetch("data.json")</script>',
                                      'data.json': '{"plans": 3}'})
        self.version = self.state['latest']
        self.path = f'/{origin.TOKEN}/default/{self.state["id"]}/{self.version}/'

    def test_a_page_is_served_confined_to_its_own_version(self):
        with patch.dict(origin._state, ancestors=('http://127.0.0.1:8420', 'http://localhost:8420')):
            status, body, headers = get(self.path + 'index.html')
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>Plans</h1>', body)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        policy = dict(part.split(' ', 1) for part in headers['Content-Security-Policy'].split('; '))
        own = f'http://{HOST}{self.path}'
        self.assertEqual(policy['default-src'], "'none'")
        self.assertEqual(policy['connect-src'], own)  # fetch reaches only this Version's files
        for directive in ('script-src', 'style-src', 'img-src', 'font-src'):
            self.assertTrue(policy[directive].startswith(own), directive)
            for cdn in artifacts.CDNS:
                self.assertIn(cdn, policy[directive], directive)
        self.assertEqual(policy['form-action'], "'none'")
        self.assertEqual(policy['base-uri'], "'none'")
        self.assertEqual(policy['frame-ancestors'], 'http://127.0.0.1:8420 http://localhost:8420')
        self.assertEqual(policy['sandbox'], 'allow-scripts allow-popups allow-popups-to-escape-sandbox')
        self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')  # the token never reaches a CDN
        self.assertEqual(headers['Access-Control-Allow-Origin'], '*')  # the opaque page reads its own files
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertNotIn('Set-Cookie', headers)
        status, body, _ = get(self.path + 'data.json')
        self.assertEqual((status, json.loads(body)), (200, {'plans': 3}))

    def test_only_loopback_peers_hosts_and_reads_get_files(self):
        for change, expected in ((dict(peer='192.168.1.9'), 403), (dict(peer=None), 403),
                                 (dict(host='evil.example:8421'), 403), (dict(method='POST'), 405)):
            with self.subTest(change=change):
                self.assertEqual(get(self.path + 'index.html', **change)[0], expected)

    def test_in_the_container_image_docker_s_peers_are_served_and_hosts_still_checked(self):
        with patch.dict(origin._state, container=True):
            self.assertEqual(get(self.path + 'index.html', peer='172.17.0.1')[0], 200)
            self.assertEqual(get(self.path + 'index.html', peer='172.17.0.1', host='evil.example:8421')[0], 403)
        self.assertEqual(get(self.path + 'index.html', peer='172.17.0.1')[0], 403)

    def test_addresses_need_the_token_a_version_id_and_a_plain_path(self):
        bad = {'no token': f'/wrong/default/{self.state["id"]}/{self.version}/index.html',
               'a number': f'/{origin.TOKEN}/default/{self.state["id"]}/v1/index.html',
               'latest': f'/{origin.TOKEN}/default/{self.state["id"]}/latest/index.html',
               'climbing out': self.path + '../../x/index.html',
               'a missing file': self.path + 'nope.html',
               'another workspace': f'/{origin.TOKEN}/work/{self.state["id"]}/{self.version}/index.html',
               'a bad workspace': f'/{origin.TOKEN}/..%2f/{self.state["id"]}/{self.version}/index.html'}
        for reason, path in bad.items():
            with self.subTest(reason=reason):
                self.assertEqual(get(path)[0], 404)

    def test_a_pruned_version_is_gone(self):
        with patch('imprint.artifacts.state.KEEP_VERSIONS', 1):
            artifacts.publish(self.state['id'], base=self.version, files={'data.json': '{}'}, note='Two', actor=AGENT)
            self.assertEqual(get(self.path + 'index.html')[0], 410)

    def test_documents_diagrams_code_and_images_show_through_viewer_pages(self):
        cases = {'notes.md': ('# Notes\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>', '<table>'),
                 'flow.mmd': ('graph TD; a-->b', 'class="mermaid"'),
                 'main.py': ('def plans():\n    return 3\n', 'class="hl"'),
                 'logo.svg': ('<svg xmlns="http://www.w3.org/2000/svg"/>', '<img src="logo.svg"'),
                 'shot.png': (PNG, '<img src="shot.png"')}
        kinds = set()
        for name, (text, shown) in cases.items():
            with self.subTest(name=name):
                if isinstance(text, bytes):
                    folder = self.data / 'upload'
                    folder.mkdir(exist_ok=True)
                    (folder / name).write_bytes(text)
                    state = self.make(files=None, paths={name: str(folder / name)}, roots=[os.path.realpath(folder)])
                else:
                    state = self.make(files={name: text})
                kinds.add(state['versions'][-1]['kind'])
                path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{name}'
                status, body, headers = get(path, query='view')
                self.assertEqual((status, headers['Content-Type']), (200, 'text/html; charset=utf-8'))
                self.assertIn(shown.encode(), body)
                self.assertNotIn(b'<script>alert', body)  # raw HTML in Markdown is text
                policy = dict(part.split(' ', 1) for part in headers['Content-Security-Policy'].split('; '))
                # Sandboxed to an opaque origin: only a Demo's player keeps the origin's own (ADR 0419).
                self.assertEqual(policy['sandbox'], origin.SANDBOX)
                self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])
                expected = text if isinstance(text, bytes) else text.encode()
                self.assertEqual(get(path)[1], expected)  # without ?view, the file itself
        self.assertEqual(kinds, {'document', 'diagram', 'code', 'svg', 'image'})
        self.assertIn(render.MERMAID_INTEGRITY, render.diagram('graph TD; a-->b', 'Flow'))
        self.assertIn(f'mermaid@{render.MERMAID_VERSION}/', render.MERMAID_URL)

    def test_the_origin_serves_on_its_port_and_a_taken_port_is_reported(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            free = probe.getsockname()[1]
        with patch.object(origin, 'port', return_value=free):
            served = origin.start(8420)
            self.addCleanup(origin.stop)
            self.assertIsNone(served['error'])
            url = origin.version_url('default', self.state['id'], self.version, 'data.json')
            with urllib.request.urlopen(url, timeout=10) as response:
                self.assertEqual(json.loads(response.read()), {'plans': 3})
                self.assertIn("connect-src http://127.0.0.1:", response.headers['Content-Security-Policy'])
            origin.stop()
        with socket.socket() as holder:
            holder.bind(('127.0.0.1', 0))
            holder.listen(1)
            taken = holder.getsockname()[1]
            with patch.object(origin, 'port', return_value=taken):
                refused = origin.start(8420)
            self.assertIn(f'Port {taken} is in use', refused['error'])
            self.assertIn('artifacts.port', refused['error'])
            self.assertIsNone(origin.base_url())
        origin.stop()  # also ends the retries

    def free_port(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            return probe.getsockname()[1]

    def test_a_restart_right_after_serving_binds_the_same_port(self):
        # The connections the last start closed wait on the port a minute
        # (TIME-WAIT); a restart in that minute still serves.
        free = self.free_port()
        self.addCleanup(origin.stop)
        with patch.object(origin, 'port', return_value=free):
            for attempt in range(2):
                served = origin.start(8420)
                self.assertIsNone(served['error'], attempt)
                url = origin.version_url('default', self.state['id'], self.version, 'data.json')
                with urllib.request.urlopen(url, timeout=10) as response:
                    self.assertEqual(response.status, 200)
                origin.stop()

    def test_a_port_in_use_is_tried_again_until_it_is_free(self):
        holder = socket.socket()
        holder.bind(('127.0.0.1', 0))
        holder.listen(1)
        taken = holder.getsockname()[1]
        self.addCleanup(origin.stop)
        with patch.object(origin, 'port', return_value=taken), patch.object(origin, 'RETRY_EVERY', 0.05):
            self.assertIn('in use', origin.start(8420)['error'])
            self.assertIsNone(origin.base_url())
            self.assertIn('in use', origin.start(8420)['error'])  # a second start waits with the first
            holder.close()
            for _ in range(200):
                if origin.base_url() is not None:
                    break
                threading.Event().wait(0.05)
            self.assertIsNotNone(origin.base_url())
            self.assertIsNone(origin.status()['error'])
            url = origin.version_url('default', self.state['id'], self.version, 'data.json')
            with urllib.request.urlopen(url, timeout=10) as response:
                self.assertEqual(json.loads(response.read()), {'plans': 3})

    def test_stopping_ends_the_retries(self):
        with socket.socket() as holder:
            holder.bind(('127.0.0.1', 0))
            holder.listen(1)
            taken = holder.getsockname()[1]
            with patch.object(origin, 'port', return_value=taken), patch.object(origin, 'RETRY_EVERY', 0.05):
                origin.start(8420)
                origin.stop()
        threading.Event().wait(0.3)  # the port is free now, but nothing tries it
        self.assertIsNone(origin.base_url())

    def test_a_file_still_on_its_way_from_a_paired_device_says_so(self):
        from imprint.artifacts import store
        item = next(f for f in artifacts.version_of(self.state, None)['files'] if f['path'] == 'data.json')
        store.file_path('default', item['sha256']).unlink()
        status, body, headers = get(self.path + 'data.json')
        self.assertEqual(status, 503)
        self.assertIn(b'on its way', body)
        self.assertIn('sandbox', headers['Content-Security-Policy'])

    def test_only_ids_in_the_forms_this_device_draws_reach_the_policy(self):
        injected = "v1 'unsafe-inline' *; connect-src *; sandbox allow-scripts allow-same-origin; x"
        for artifact, version in ((self.state['id'], injected), (self.state['id'] + ' *', self.version),
                                  (self.state['id'], self.version.upper())):
            with self.subTest(artifact=artifact, version=version):
                status, _, headers = get(f'/{origin.TOKEN}/default/{artifact}/{version}/index.html')
                self.assertEqual(status, 404)
                self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])


class ApiTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        self.state = self.make(files={'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'},
                               project_name='demo', tags=['design'])
        self.second = artifacts.publish(self.state['id'], base=self.state['latest'], files={'style.css': 'h2{}'},
                                        note='Smaller heading', actor=AGENT)
        # Memory search is tested in test_artifacts_search; here it cannot run,
        # as before the embedding model is on a device, unless a test says so.
        self.search = patch.multiple('imprint.artifacts_api.search', rank=DEFAULT, index_later=DEFAULT, purge=DEFAULT)
        self.searched = self.search.start()
        self.addCleanup(self.search.stop)
        self.searched['rank'].side_effect = RuntimeError('the embedding model is not on this device')

    def test_the_library_lists_filters_and_offers_every_value(self):
        library = self.client.get('/api/artifacts').json()
        [card] = library['artifacts']
        self.assertEqual((card['id'], card['title'], card['kind'], card['project'], card['number']),
                         (self.state['id'], 'Pricing page', 'page', 'demo', 2))
        self.assertEqual(card['by']['name'], 'artificer')
        self.assertEqual(library['options']['agents'], ['artificer'])
        self.assertEqual(library['options']['clients'], ['claude-code'])
        for query in ('project=other', 'kind=document', 'tag=nope', 'agent=runesmith', 'client=codex', 'q=nothing'):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f'/api/artifacts?{query}').json()['artifacts'], [])
        self.assertEqual(len(self.client.get('/api/artifacts?q=pricing&project=demo').json()['artifacts']), 1)

    def test_the_search_box_ranks_by_memory_search_and_keeps_the_filters(self):
        notes = self.make(title='Launch notes', description='What we ship on Monday.', project_name='demo',
                          files={'notes.md': '# Launch'})
        elsewhere = self.make(title='Pricing ideas', project_name='other', files={'ideas.md': '# Ideas'})
        # Search ranks the notes first and finds the page by its text; the
        # title "Pricing" alone finds the ideas, whose Project is filtered out.
        self.searched['rank'].side_effect = None
        self.searched['rank'].return_value = [(notes['id'], .8), (elsewhere['id'], .7), (self.state['id'], .5)]
        library = self.client.get('/api/artifacts?q=pricing&project=demo').json()
        self.assertEqual(([c['id'] for c in library['artifacts']], library['search']),
                         ([notes['id'], self.state['id']], 'ranked'))
        self.searched['rank'].assert_called_with('pricing', 'default', limit=200)
        self.searched['rank'].return_value = [(notes['id'], .8)]
        found = self.client.get('/api/artifacts?q=pricing').json()['artifacts']
        # The words' finds follow, newest first.
        self.assertEqual([c['id'] for c in found], [notes['id'], elsewhere['id'], self.state['id']])
        # Without search the words still find what they name, filters kept.
        self.searched['rank'].side_effect = RuntimeError('Qdrant is not running')
        library = self.client.get('/api/artifacts?q=pricing&project=demo').json()
        self.assertEqual(([c['id'] for c in library['artifacts']], library['search']), ([self.state['id']], 'text'))
        self.assertEqual(self.client.get('/api/artifacts').json()['search'], '')

    def test_memory_search_follows_the_persons_changes(self):
        artifact, v1 = self.state['id'], self.state['latest']
        for path, body in ((f'/api/artifacts/{artifact}/rename', {'title': 'Plans page'}),
                           (f'/api/artifacts/{artifact}/describe', {'description': 'The three plans, priced for the launch.'}),
                           (f'/api/artifacts/{artifact}/move', {'project': 'site'}),
                           (f'/api/artifacts/{artifact}/versions/{v1}/restore', {})):
            with self.subTest(path=path):
                self.searched['index_later'].reset_mock()
                self.assertEqual(self.client.post(path, json=body).status_code, 200)
                self.searched['index_later'].assert_called_once_with('default', artifact)
        purged = threading.Event()
        self.searched['purge'].side_effect = lambda ws, a: purged.set()
        self.assertEqual(self.client.post(f'/api/artifacts/{artifact}/delete', json={}).json(), {'deleted': artifact})
        self.assertTrue(purged.wait(5))
        self.searched['purge'].assert_called_once_with('default', artifact)

    def test_an_artifact_lists_its_versions_newest_first_with_their_history(self):
        detail = self.client.get(f'/api/artifacts/{self.state["id"]}').json()
        self.assertEqual([v['number'] for v in detail['versions']], [2, 1])
        newest = detail['versions'][0]
        self.assertEqual((newest['note'], newest['by']['client'], newest['concurrent']), ('Smaller heading', 'claude-code', False))
        self.assertIn(f'&v={newest["id"]}', newest['link'])
        self.assertEqual(self.client.get('/api/artifacts/A-zzzzz').status_code, 404)

    def test_files_come_as_text_or_downloads_never_as_pages(self):
        v1 = self.state['latest']
        response = self.client.get(f'/api/artifacts/{self.state["id"]}/versions/{v1}/files/index.html')
        self.assertEqual(response.headers['content-type'], 'text/plain; charset=utf-8')
        self.assertEqual(response.text, '<!DOCTYPE html><h1>Plans</h1>')
        self.assertIn('sandbox', response.headers['content-security-policy'])
        zipped = self.client.get(f'/api/artifacts/{self.state["id"]}/versions/{v1}/download')
        self.assertIn(f'{self.state["id"]}-v1.zip', zipped.headers['content-disposition'])
        self.assertEqual(sorted(zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()), ['index.html', 'style.css'])
        image = artifacts.create(title='Home shot', description=DESCRIPTION, files={'index.html': '<p></p>'},
                                 actor=AGENT)
        artifacts.set_thumbnail(image['id'], image['latest'], PNG, actor=AGENT)
        thumb = self.client.get(f'/api/artifacts/{image["id"]}/versions/{image["latest"]}/thumbnail')
        self.assertEqual((thumb.status_code, thumb.headers['content-type'], thumb.content), (200, 'image/png', PNG))
        svg = artifacts.create(title='Logo', description=DESCRIPTION, files={'logo.svg': '<svg xmlns="x"><g/></svg>'},
                               actor=AGENT)
        drawn = self.client.get(f'/api/artifacts/{svg["id"]}/versions/{svg["latest"]}/files/logo.svg')
        self.assertEqual((drawn.headers['content-type'], drawn.text), ('text/plain; charset=utf-8', '<svg xmlns="x"><g/></svg>'))
        picture = artifacts.create(title='Shot', description=DESCRIPTION, files={'shot.png': PNG}, actor=AGENT)
        saved = self.client.get(f'/api/artifacts/{picture["id"]}/versions/{picture["latest"]}/files/shot.png')
        self.assertIn('attachment', saved.headers['content-disposition'])

    def test_an_artifact_whose_first_version_has_not_arrived_waits_out_of_the_library(self):
        from imprint.artifacts import store
        from imprint.artifacts.sync import SYSTEM, _actor
        uid = '0' * 32
        with store.writing('default') as conn:
            store.append(conn, uid, 'created', {'id': 'A-wwwww', 'title': 'On its way', 'description': DESCRIPTION,
                                                'project': None, 'tags': []}, _actor(SYSTEM))
            store.project(conn, uid)
        listed = self.client.get('/api/artifacts')
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn('A-wwwww', [card['id'] for card in listed.json()['artifacts']])
        waiting = self.client.get('/api/artifacts/A-wwwww')
        self.assertEqual(waiting.status_code, 404)
        self.assertIn('no Version on this device yet', waiting.json()['error'])

    def test_the_persons_actions_need_the_dashboard_secret(self):
        from imprint import dashboard_auth
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        artifact, v1 = self.state['id'], self.state['latest']
        actions = [(f'/api/artifacts/{artifact}/rename', {'title': 'Plans page'}),
                   (f'/api/artifacts/{artifact}/tag', {'tags': ['pricing']}),
                   (f'/api/artifacts/{artifact}/pin', {'pinned': True}),
                   (f'/api/artifacts/{artifact}/move', {'project': 'site'}),
                   (f'/api/artifacts/{artifact}/versions/{v1}/keep', {'kept': True}),
                   (f'/api/artifacts/{artifact}/versions/{v1}/restore', {}),
                   (f'/api/artifacts/{artifact}/delete', {})]
        for path, body in actions:
            with self.subTest(path=path):
                self.assertTrue(dashboard_auth.person_action('POST', path))
                self.assertEqual(anyone.post(path, json=body).status_code, 403)
        detail = None
        for path, body in actions[:-1]:
            detail = self.client.post(path, json=body)
            self.assertEqual(detail.status_code, 200, detail.text)
        state = artifacts.get(artifact)
        self.assertEqual((state['title'], state['tags'], state['pinned'], state['project'], state['number']),
                         ('Plans page', ['pricing'], True, 'site', 3))
        self.assertTrue(artifacts.version_of(state, v1)['kept'])
        self.assertEqual(state['versions'][-1]['by']['kind'], 'user')
        self.assertEqual(self.client.post(actions[-1][0], json={}).json(), {'deleted': artifact})
        self.assertEqual(artifacts.listing(), [])

    def test_an_artifact_page_reads_and_changes_nothing_through_the_dashboard(self):
        # What a browser sends for a request an Artifact page makes: its origin
        # is opaque (null) and its site another one, or, opened on its own
        # origin without the sandbox, the Artifact origin itself.
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        secret = dashboard_client(self.app).headers
        page_headers = [{'Origin': 'null', 'Sec-Fetch-Site': 'cross-site'},
                        {'Origin': 'null'},
                        {'Origin': 'http://127.0.0.1:8421', 'Sec-Fetch-Site': 'same-site'},
                        {'Sec-Fetch-Site': 'same-site', 'Sec-Fetch-Mode': 'cors'},
                        {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors'}]
        for headers in page_headers:
            for method, path in (('GET', '/api/artifacts'), ('GET', f'/api/artifacts/{self.state["id"]}'),
                                 ('GET', '/api/tasks/board'), ('GET', '/api/artifacts/origin'),
                                 ('POST', f'/api/artifacts/{self.state["id"]}/delete')):
                with self.subTest(headers=headers, path=path):
                    # Even a page that somehow held the secret is refused.
                    response = anyone.request(method, path, headers={**headers, **dict(secret)})
                    self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(len(artifacts.listing()), 1)


PIN_PAGE = ('<!DOCTYPE html><html><head><title>Plans</title></head><body><main><h1>Plans</h1></main></body></html>')
PIN_NOTES = '# Launch notes\n\nWe ship on **Monday**.\n'


class PinToolTests(ArtifactsTestCase):
    """The Artifact origin adds the pin tool to an entry page only when the
    dashboard asks (ADRs 0407, 0417)."""

    def get(self, state, name, query=''):
        path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{name}'
        return origin.respond('GET', path, query, '127.0.0.1:8421', '127.0.0.1')

    def test_the_pin_tool_is_added_only_on_request_and_the_policy_stays(self):
        page = self.make(files={'index.html': PIN_PAGE, 'other.html': '<p>x</p>', 'app.js': 'var a;'})
        plain = self.get(page, 'index.html')
        pinned = self.get(page, 'index.html', 'pin')
        self.assertEqual(plain[1], PIN_PAGE.encode())
        self.assertEqual(dict(plain[2])['Content-Security-Policy'], dict(pinned[2])['Content-Security-Policy'])
        script = origin.pin_script()
        tool = b'<script data-kind="page">' + script + b'</script>'
        self.assertEqual(pinned[1], PIN_PAGE.encode().replace(b'</body>', tool + b'</body>'))
        # Only the entry page, and never another file of the Version.
        self.assertEqual(self.get(page, 'other.html', 'pin')[1], b'<p>x</p>')
        self.assertEqual(self.get(page, 'app.js', 'pin')[1], b'var a;')
        # A page without a body gets it at its end; the script is ASCII and closes no tag early.
        bare = self.make(files={'index.html': '<h1>Hi</h1>'})
        self.assertTrue(self.get(bare, 'index.html', 'pin')[1].endswith(tool))
        self.assertTrue(script.isascii())
        self.assertNotIn(b'</script', script.lower())
        self.assertNotIn(b'<!--', script)

    def test_every_kinds_viewer_page_gets_it_with_its_kind(self):
        for name, data, kind in (('notes.md', PIN_NOTES, 'document'), ('flow.mmd', 'graph TD; a-->b', 'diagram'),
                                 ('main.py', 'print(1)\n', 'code'), ('logo.svg', '<svg xmlns="x"/>', 'svg'),
                                 ('shot.png', None, 'image')):
            with self.subTest(kind=kind):
                state = self.picture() if data is None else self.make(files={name: data})
                status, body, _ = self.get(state, name, 'view&pin')
                self.assertEqual(status, 200)
                self.assertIn(f'<script data-kind="{kind}">'.encode(), body)
                self.assertNotIn(b'data-kind', self.get(state, name, 'view')[1])

    def picture(self):
        import tempfile
        from pathlib import Path
        folder = tempfile.mkdtemp()
        (Path(folder) / 'shot.png').write_bytes(PNG)
        return self.make(files=None, paths={'shot.png': str(Path(folder) / 'shot.png')}, roots=[os.path.realpath(folder)])

    def test_the_pin_script_reads_whitespace_and_context_as_the_server_does(self):
        # The browser runs pin.js in the dashboard's Playwright suite (artifact-comments.spec.ts).
        script = origin.pin_script().decode()
        escapes = r'\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
        self.assertIn(f'var SPACE = /[{escapes}]/;', script)
        for code in (0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x20, 0xa0, 0x1680, *range(0x2000, 0x200b), 0x2028, 0x2029,
                     0x202f, 0x205f, 0x3000, 0xfeff):
            self.assertEqual(anchors.collapse(f'a{chr(code)}{chr(code)}b'), 'a b', hex(code))
        for code in (0x1c, 0x85, 0x200b):  # Python's \s would take these; the script does not
            self.assertEqual(anchors.collapse(f'a{chr(code)}b'), f'a{chr(code)}b', hex(code))
        self.assertIn(f'var CONTEXT = {anchors.CONTEXT};', script)
        self.assertIn(f'var QUOTE_CHARS = {anchors.QUOTE_CHARS};', script)


def _function(script: str, name: str) -> str:
    """One top-level function of a tool's source, from its line to its closing brace."""
    import re
    found = re.search(rf'^  function {name}\(.*?^  }}$', script, re.S | re.M)
    if not found:
        raise AssertionError(f'{name} is not in the script')
    return found.group(0)


class PresentToolTests(ArtifactsTestCase):
    """While the person presents a Version (ADR 0418), the dashboard's frame
    opens it under a presented folder of its own: there the Artifact origin
    adds the pin tool, rrweb's pinned recorder and the Presentation bridge to
    every page, and nowhere else."""

    KEY = 'k7Qx2-Lm9_Pz4Rt8Vw3NbA'

    def get(self, state, name, query='', folder=''):
        path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{folder + "/" if folder else ""}{name}'
        return origin.respond('GET', path, query, '127.0.0.1:8421', '127.0.0.1')

    def presented(self, state, name, query=''):
        return self.get(state, name, query, folder=f'.present-{self.KEY}')

    def tools(self, kind='page'):
        return (b'<script data-kind="' + kind.encode() + b'">' + origin.pin_script() + b'</script>'
                + b'<script data-imprint-present>' + origin.present_script() + b'</script>')

    def test_every_page_under_the_presented_folder_gets_the_tools_and_the_policy_stays(self):
        page = self.make(files={'index.html': PIN_PAGE, 'docs/about.html': '<body><h1>About</h1></body>', 'app.js': 'var a;'})
        plain = self.get(page, 'index.html')
        presented = self.presented(page, 'index.html')
        self.assertEqual(plain[1], PIN_PAGE.encode())
        self.assertEqual(presented[0], 200)
        self.assertEqual(dict(plain[2])['Content-Security-Policy'], dict(presented[2])['Content-Security-Policy'])
        # The pin tool first, then the recorder and the bridge, with or without ?pin.
        self.assertEqual(presented[1], PIN_PAGE.encode().replace(b'</body>', self.tools() + b'</body>'))
        self.assertEqual(self.presented(page, 'index.html', 'pin')[1], presented[1])
        # Another page of the Version, which the person reaches by a relative link, gets them too.
        about = self.presented(page, 'docs/about.html')
        self.assertEqual(about[1], b'<body><h1>About</h1>' + self.tools() + b'</body>')
        self.assertEqual(dict(about[2])['Content-Security-Policy'], dict(plain[2])['Content-Security-Policy'])
        # Every other file is served there as at its own path, unchanged.
        self.assertEqual(self.presented(page, 'app.js')[1:], self.get(page, 'app.js')[1:])
        bare = self.make(files={'index.html': '<h1>Hi</h1>'})
        self.assertTrue(self.presented(bare, 'index.html')[1].endswith(self.tools()))

    def test_nothing_is_added_outside_the_presented_folder(self):
        page = self.make(files={'index.html': PIN_PAGE, 'docs/about.html': '<body><h1>About</h1></body>'})
        # Not for a query, and not to another page, even with ?pin.
        for name, query in (('index.html', ''), ('index.html', 'present'), ('index.html', 'pin&present'),
                            ('docs/about.html', ''), ('docs/about.html', 'present'), ('docs/about.html', 'pin')):
            with self.subTest(name=name, query=query):
                status, body, _ = self.get(page, name, query)
                self.assertEqual(status, 200)
                self.assertNotIn(b'data-imprint-present', body)
                self.assertNotIn(b'rrwebRecord', body)
        self.assertNotIn(b'data-kind', self.get(page, 'docs/about.html', 'pin')[1])
        # A folder that is not a presented one is no folder of the Version.
        for folder in ('.present', '.present-short', f'.present-{self.KEY}!', 'present-' + self.KEY):
            with self.subTest(folder=folder):
                self.assertEqual(self.get(page, 'about.html', folder=folder)[0], 404)
        self.assertEqual(self.presented(page, 'missing.html')[0], 404)
        self.assertEqual(self.presented(page, '../index.html')[0], 404)

    def test_only_a_navigation_gets_the_tools(self):
        # A page the frame opens, or a frame inside it, says so (Sec-Fetch-Dest); HTML the page fetches as data does
        # not, and gets the file as it is. A client that sends no Sec-Fetch-Dest is taken as navigating.
        page = self.make(files={'index.html': PIN_PAGE, 'slide.html': '<body><p>Slide</p></body>'})
        for dest in ('document', 'iframe', 'frame', None):
            with self.subTest(dest=dest):
                body = self.presented_as(page, 'slide.html', dest)[1]
                self.assertIn(b'<script data-imprint-present>', body)
                self.assertIn(b'<script data-kind="page">', body)
        for dest in ('empty', 'script', 'style', 'image', 'object', 'embed', 'worker'):
            with self.subTest(dest=dest):
                self.assertEqual(self.presented_as(page, 'slide.html', dest)[1], b'<body><p>Slide</p></body>')
                self.assertEqual(self.presented_as(page, 'index.html', dest, 'pin')[1], PIN_PAGE.encode())
        # The pin tool on ?pin follows the same rule.
        path = f'/{origin.TOKEN}/default/{page["id"]}/{page["latest"]}/index.html'
        self.assertEqual(origin.respond('GET', path, 'pin', '127.0.0.1:8421', '127.0.0.1', 'empty')[1], PIN_PAGE.encode())
        self.assertIn(b'data-kind="page"', origin.respond('GET', path, 'pin', '127.0.0.1:8421', '127.0.0.1', 'iframe')[1])

    def presented_as(self, state, name, dest, query=''):
        path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/.present-{self.KEY}/{name}'
        return origin.respond('GET', path, query, '127.0.0.1:8421', '127.0.0.1', dest)

    def test_the_tools_stand_down_in_a_frame_inside_the_version(self):
        # A Version's page may frame another of its pages, which is served with the tools as any frame is: there
        # they run nothing, since their parent is the Version's page and not the dashboard.
        for script in ((origin.Path(origin.__file__).with_name('present.js')).read_text(), origin.pin_script().decode()):
            self.assertIn('window.parent === window || window.parent !== window.top) return;', script)

    def test_every_kinds_viewer_page_gets_it_with_its_kind(self):
        for name, data, kind in (('notes.md', PIN_NOTES, 'document'), ('flow.mmd', 'graph TD; a-->b', 'diagram'),
                                 ('main.py', 'print(1)\n', 'code')):
            with self.subTest(name=name):
                state = self.make(files={name: data})
                status, body, _ = self.presented(state, name, 'view&pin')
                self.assertEqual(status, 200)
                self.assertIn(f'<script data-kind="{kind}">'.encode(), body)
                self.assertIn(b'<script data-imprint-present>', body)
                self.assertNotIn(b'data-imprint-present', self.get(state, name, 'view&pin')[1])
                # The file itself, without ?view, is no page: served as it is.
                self.assertEqual(self.presented(state, name)[1], data.encode())

    def test_the_recorder_is_the_pinned_rrweb_release_shipped_with_imprint(self):
        import hashlib
        recorder = origin.RRWEB_RECORDER.read_bytes()
        self.assertEqual(origin.RRWEB_VERSION, '2.4.0')
        self.assertEqual(hashlib.sha256(recorder).hexdigest(), origin.RRWEB_SHA256)
        self.assertTrue(recorder.startswith(b'(function (g, f) {'))
        self.assertIn(b'g["rrwebRecord"] = f();', recorder)
        script = origin.present_script()
        # The recorder runs unchanged, with the page's module loaders out of its sight.
        self.assertTrue(script.startswith(b'(function(){var vendor={};(function(define,module,exports){\n' + recorder
                                          + b'\n}).call(vendor);\n'))
        self.assertTrue(script.endswith(origin.Path(origin.__file__).with_name('present.js').read_bytes() + b'\n})();'))
        # Nothing reaches another server: no CDN, no address at all in what Imprint adds.
        self.assertNotIn(b'http://', script.replace(b'http://www.w3.org/2000/svg', b''))
        self.assertNotIn(b'https://', script)
        # Inline in any page: ASCII, and nothing that ends the script element or the HTML parser's script state early.
        self.assertTrue(script.isascii())
        self.assertNotIn(b'</script', script.lower())
        self.assertNotIn(b'<!--', script)
        # A tampered copy is refused rather than served.
        with patch.dict(origin._pin, present=None), patch.object(origin, 'RRWEB_SHA256', '0' * 64):
            with self.assertRaises(RuntimeError):
                origin.present_script()

    def test_the_bridge_masks_passwords_samples_canvases_and_blocks_imprints_own_layers(self):
        # The browser runs it in the dashboard's Playwright suite (artifact-present.spec.ts).
        script = (origin.Path(origin.__file__).with_name('present.js')).read_text()
        self.assertIn("maskInputOptions: { password: true }", script)
        self.assertIn("recordCanvas: true", script)
        self.assertIn("sampling: { canvas: 2 }", script)
        self.assertIn("var BLOCKED = '[data-imprint-pins], [data-imprint-present]';", script)
        self.assertIn("blockSelector: BLOCKED", script)
        self.assertIn("host.setAttribute('data-imprint-pins', '');", origin.pin_script().decode())
        self.assertIn("host.setAttribute('data-imprint-present', '');", script)

    def test_the_bridge_finds_spots_as_the_pin_tool_does(self):
        pin = origin.pin_script().decode().replace('\r\n', '\n')  # as read_text reads a Windows checkout's
        script = (origin.Path(origin.__file__).with_name('present.js')).read_text()
        for name in ('readText', 'commonEnd', 'commonStart', 'findPassage', 'rangeOf', 'elementAt', 'picture', 'validPin'):
            with self.subTest(name=name):
                self.assertEqual(_function(script, name), _function(pin, name))
        for constant in ('QUOTE_CHARS', 'MAX_STEPS', 'STEP', 'SPACE', 'UNREAD'):
            with self.subTest(constant=constant):
                line = next(line for line in pin.splitlines() if line.strip().startswith(f'var {constant} ='))
                self.assertTrue(line in script.splitlines(), f'present.js should have {line.strip()}')
