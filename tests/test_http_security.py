import http.client
import http.server
import threading
import unittest
from unittest.mock import patch

import httpx

from imprint.http_security import local_origin, local_host, loopback_address, own_origin
from emulation import slack


class OriginTests(unittest.TestCase):
    def test_peer_requires_a_literal_loopback_ip(self):
        for address in ('127.0.0.1', '127.0.0.2', '::1', '::ffff:127.0.0.1'):
            self.assertTrue(loopback_address(address), address)
        for address in ('0.0.0.0', '::', '192.168.1.2', '203.0.113.1',
                        '::ffff:192.168.1.2', 'localhost', 'attacker.example', ''):
            self.assertFalse(loopback_address(address), address)

    def test_host_rejects_rebinding_and_malformed_addresses(self):
        for host in ('127.0.0.1:8420', 'localhost:3100', '[::1]:8420'):
            self.assertTrue(local_host(host))
        for host in ('attacker.example', '127.0.0.1.evil.test', 'localhost/path',
                     'localhost?host=foo', 'user@localhost', '', 'localhost:bad'):
            self.assertFalse(local_host(host), host)

    def test_own_origin_is_the_host_the_request_was_sent_to(self):
        for host in ('127.0.0.1:8420', 'localhost:8420', '[::1]:8420', 'localhost'):
            self.assertTrue(own_origin('http://' + host, host), host)
        for origin, host in (('http://localhost:3000', 'localhost:8420'),
                             ('http://127.0.0.1:8421', '127.0.0.1:8420'),
                             ('http://localhost:8420', '127.0.0.1:8420'),
                             ('https://localhost:8420', 'localhost:8420'),
                             ('http://localhost:8420/', 'localhost:8420'),
                             ('http://evil.example:8420', 'evil.example:8420'),
                             ('null', 'localhost:8420'), ('', '')):
            self.assertFalse(own_origin(origin, host), (origin, host))

    def test_loopback_dashboard_and_dev_server(self):
        for origin in ('http://127.0.0.1:8420', 'http://localhost:3000', 'http://[::1]:8420'):
            self.assertTrue(local_origin(origin), origin)

    def test_remote_and_lookalike_origins(self):
        for origin in ('null', 'http://localhost.evil.test', 'http://127.0.0.10',
                       'https://example.com', 'file:///tmp/app', 'http://user@localhost',
                       'http://localhost:bad', 'http://localhost:3000/path'):
            self.assertFalse(local_origin(origin), origin)


class APIBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, peer, path='/api/ping', headers=None, method='GET',
                      base_url='http://127.0.0.1:8420', **kwargs):
        from imprint.api import app
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=peer),
            base_url=base_url,
        ) as client:
            return await client.request(method, path, headers=headers, **kwargs)

    async def create_workspace(self, headers, base_url='http://127.0.0.1:8420'):
        return await self.request(('127.0.0.1', 1234), '/api/workspace/create', headers, 'POST',
                                  base_url, json={'name': 'scratch'})

    async def test_only_the_dashboards_own_origin_may_call_it(self):
        # ADR 0355: a page on another port of this machine is another origin.
        preflight = {'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type'}
        with patch('imprint.api.config.register_workspace', return_value=True) as create, \
                patch('imprint.api.config.get_active_workspace', return_value='default'), \
                patch('imprint.api.config.get_known_workspaces', return_value=['default', 'scratch']):
            for origin in ('http://localhost:3000', 'http://127.0.0.1:3000', 'http://127.0.0.1:8421',
                           'http://[::1]:5173', 'http://localhost:8420', 'http://[::1]:8420'):
                for method in ('GET', 'OPTIONS'):
                    response = await self.request(('127.0.0.1', 1234), headers={'Origin': origin, **preflight},
                                                  method=method)
                    self.assertEqual(response.status_code, 403, (origin, method))
                    self.assertNotIn('access-control-allow-origin', response.headers, (origin, method))
                response = await self.create_workspace({'Origin': origin})
                self.assertEqual(response.status_code, 403, origin)
                self.assertNotIn('access-control-allow-origin', response.headers, origin)
            create.assert_not_called()

            # The dashboard itself, at each loopback name, and clients that send no Origin.
            for base_url in ('http://127.0.0.1:8420', 'http://localhost:8420', 'http://[::1]:8420'):
                response = await self.create_workspace({'Origin': base_url}, base_url)
                self.assertEqual(response.status_code, 200, base_url)
            self.assertEqual((await self.create_workspace({})).status_code, 200)
            self.assertEqual(create.call_count, 4)

    async def test_a_development_origin_is_allowed_only_when_named(self):
        from imprint.api import app
        dev = 'http://localhost:3000'
        preflight = {'Origin': dev, 'Access-Control-Request-Method': 'POST',
                     'Access-Control-Request-Headers': 'content-type, x-imprint-dashboard'}
        with patch.object(app.state, 'dev_origins', frozenset({dev})):
            response = await self.request(('127.0.0.1', 1234), method='OPTIONS', headers=preflight)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['access-control-allow-origin'], dev)
            response = await self.request(('127.0.0.1', 1234), headers={'Origin': dev})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['access-control-allow-origin'], dev)
            for origin in ('http://localhost:3001', 'http://127.0.0.1:3000'):
                response = await self.request(('127.0.0.1', 1234), headers={'Origin': origin})
                self.assertEqual(response.status_code, 403, origin)
            # The dashboard's own pages are same-origin and get no CORS grant.
            response = await self.request(('127.0.0.1', 1234), headers={'Origin': 'http://127.0.0.1:8420'})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('access-control-allow-origin', response.headers)

    async def test_no_page_of_another_origin_may_frame_the_dashboard(self):
        # ADR 0359: every response says so, the person's pages, the API and refusals alike.
        for peer, path, headers in ((('127.0.0.1', 1234), '/api/ping', {}),
                                    (('127.0.0.1', 1234), '/', {}),
                                    (('127.0.0.1', 1234), '/api/ping', {'Origin': 'http://localhost:3000'}),
                                    (('203.0.113.1', 1234), '/', {}),
                                    (('127.0.0.1', 1234), '/api/ping', {'Host': 'evil.example'})):
            response = await self.request(peer, path=path, headers=headers)
            self.assertEqual(response.headers.get_list('content-security-policy'), ["frame-ancestors 'self'"],
                             (peer, path, headers))
            self.assertEqual(response.headers.get_list('x-frame-options'), ['SAMEORIGIN'], (peer, path, headers))

    async def test_framing_is_refused_outside_every_other_middleware_and_error(self):
        from imprint.api import DashboardServer, app
        from imprint.http_security import NoFraming
        # Outermost of the app's own middleware, so every refusal carries the headers ...
        self.assertIs(app.user_middleware[0].cls, NoFraming)
        response = await self.request(('127.0.0.1', 1234), path='/api/tasks/dispatch/on', method='POST')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers['x-frame-options'], 'SAMEORIGIN')
        # ... and around the app as served, for the error page of an unhandled exception.
        server = DashboardServer('127.0.0.1', 8420)
        self.assertIsInstance(server.config.app, NoFraming)
        self.assertIs(server.config.app.app, app)

    async def test_the_dashboards_pages_are_never_framed_by_another_origin(self):
        import tempfile
        from pathlib import Path
        from starlette.applications import Starlette
        from starlette.staticfiles import StaticFiles
        from imprint.http_security import NoFraming
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'index.html').write_text('<html>dashboard</html>')
            pages = Starlette()
            pages.mount('/', StaticFiles(directory=folder, html=True))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=NoFraming(pages)),
                                         base_url='http://127.0.0.1:8420') as client:
                response = await client.get('/')
        self.assertIn('dashboard', response.text)
        self.assertEqual(response.headers['content-security-policy'], "frame-ancestors 'self'")
        self.assertEqual(response.headers['x-frame-options'], 'SAMEORIGIN')

    def test_a_policy_of_its_own_keeps_its_rules_and_gains_the_framing_rule(self):
        from imprint.http_security import framing_headers
        self.assertEqual(framing_headers([(b'Content-Security-Policy', b"default-src 'self';")]),
                         [(b'Content-Security-Policy', b"default-src 'self'; frame-ancestors 'self'"),
                          (b'x-frame-options', b'SAMEORIGIN')])
        own = [(b'content-security-policy', b"frame-ancestors 'none'"), (b'x-frame-options', b'DENY')]
        self.assertEqual(framing_headers(own), own)

    async def test_requests_a_browser_marks_as_from_another_site_are_refused(self):
        # ADR 0360: Sec-Fetch-Site refuses them on every route, with or without an Origin.
        peer = ('127.0.0.1', 1234)
        refused = "Requests from other sites are not allowed"
        with patch('imprint.api.config.register_workspace', return_value=True) as create, \
                patch('imprint.api.config.get_active_workspace', return_value='default'), \
                patch('imprint.api.config.get_known_workspaces', return_value=['default', 'scratch']):
            for site in ('cross-site', 'same-site', 'Cross-Site', 'unexpected'):
                for method, path in (('GET', '/api/ping'), ('GET', '/api/sync/peers'), ('GET', '/docs'),
                                     ('HEAD', '/api/ping'), ('OPTIONS', '/api/ping')):
                    response = await self.request(peer, path, {'Sec-Fetch-Site': site}, method)
                    self.assertEqual(response.status_code, 403, (site, method, path))
                    if method != 'HEAD':
                        self.assertEqual(response.json()['detail'], refused, (site, method, path))
                for headers in ({'Sec-Fetch-Site': site}, {'Sec-Fetch-Site': site, 'Origin': 'http://127.0.0.1:8420'}):
                    response = await self.create_workspace(headers)
                    self.assertEqual(response.status_code, 403, headers)
            create.assert_not_called()

            # The dashboard's own pages, what the person opens, and clients that send no such header.
            for headers in ({'Sec-Fetch-Site': 'same-origin', 'Origin': 'http://127.0.0.1:8420'},
                            {'Sec-Fetch-Site': 'same-origin'}, {'Sec-Fetch-Site': 'none'}, {}):
                self.assertEqual((await self.request(peer, headers=headers)).status_code, 200, headers)
                self.assertEqual((await self.create_workspace(headers)).status_code, 200, headers)
            self.assertEqual(create.call_count, 4)

    async def test_a_link_from_another_site_opens_a_page_but_no_api_route(self):
        navigation = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
        response = await self.request(('127.0.0.1', 1234), '/docs', navigation)
        self.assertEqual(response.status_code, 200)
        for method, path, change in (('GET', '/api/ping', {}), ('GET', '/api', {}), ('POST', '/docs', {}),
                                     ('GET', '/docs', {'Sec-Fetch-Site': 'same-site', 'Sec-Fetch-Dest': 'iframe'}),
                                     ('GET', '/docs', {'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Dest': 'image'})):
            response = await self.request(('127.0.0.1', 1234), path, {**navigation, **change}, method)
            self.assertEqual(response.status_code, 403, (method, path, change))

    async def test_the_named_development_origin_is_not_refused_as_another_site(self):
        from imprint.api import app
        dev = 'http://localhost:3000'
        with patch.object(app.state, 'dev_origins', frozenset({dev})):
            for site in ('cross-site', 'same-site'):
                response = await self.request(('127.0.0.1', 1234), headers={'Origin': dev, 'Sec-Fetch-Site': site})
                self.assertEqual(response.status_code, 200, site)
                self.assertEqual(response.headers['access-control-allow-origin'], dev)
                # What it loads without an Origin is another site's request like any other.
                response = await self.request(('127.0.0.1', 1234), headers={'Sec-Fetch-Site': site})
                self.assertEqual(response.status_code, 403, site)
                response = await self.request(('127.0.0.1', 1234),
                                              headers={'Origin': 'http://localhost:3001', 'Sec-Fetch-Site': site})
                self.assertEqual(response.status_code, 403, site)

    async def test_local_connections_and_browser_boundaries(self):
        for address in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
            self.assertEqual((await self.request((address, 1234))).status_code, 200)
        for headers in ({'Host': 'evil.example'}, {'Origin': 'https://evil.example'},
                        {'Origin': 'null'}, {'Origin': ''}):
            self.assertEqual((await self.request(('127.0.0.1', 1234), headers=headers)).status_code, 403)

    async def test_remote_peers_cannot_spoof_local_headers_on_any_route(self):
        headers = {'Host': 'localhost:8420', 'Origin': 'http://localhost:8420',
                   'X-Forwarded-For': '127.0.0.1', 'Forwarded': 'for=127.0.0.1'}
        for peer in (('192.168.1.2', 1234), ('203.0.113.1', 1234), None):
            for method, path in (('GET', '/'), ('GET', '/docs'), ('GET', '/api/ping'),
                                 ('POST', '/api/commands/ingest'), ('OPTIONS', '/api/ping')):
                response = await self.request(peer, path=path, headers=headers, method=method)
                self.assertEqual(response.status_code, 403, (peer, method, path))

    async def test_container_exception_is_explicit_and_preserves_browser_checks(self):
        from imprint.api import app
        with patch.object(app.state, 'container_bind', True):
            peer = ('172.18.0.1', 1234)
            self.assertEqual((await self.request(peer)).status_code, 200)
            self.assertEqual((await self.request(peer, headers={'Host': 'evil.example'})).status_code, 403)
            self.assertEqual((await self.request(peer, headers={'Origin': 'https://evil.example'})).status_code, 403)

    async def test_supported_launcher_ignores_proxy_header_configuration(self):
        from imprint.api import DashboardServer, app, main
        with patch('sys.argv', ['imprint.api', '--dev', '--no-browser']), \
                patch.dict('os.environ', {'FORWARDED_ALLOW_IPS': '*'}), \
                patch.object(app.state, 'server', None), \
                patch.object(DashboardServer, 'run', autospec=True) as run:
            main()
        config = run.call_args.args[0].config
        self.assertFalse(config.proxy_headers)
        self.assertEqual(config.host, '127.0.0.1')
        self.assertFalse(app.state.container_bind)

    async def test_launcher_names_development_origins_only_with_dev(self):
        from imprint.api import DashboardServer, app, main

        def launch(*args):
            with patch('sys.argv', ['imprint.api', '--no-browser', *args]), \
                    patch('imprint.api.mount_static'), \
                    patch.object(DashboardServer, 'run') as run:
                main()
            run.assert_called_once()
            return app.state.dev_origins

        with patch.object(app.state, 'dev_origins', frozenset()), \
                patch.object(app.state, 'server', None):
            self.assertEqual(launch(), frozenset())
            self.assertEqual(launch('--dev'), frozenset())
            self.assertEqual(launch('--dev', '--dev-origin', 'http://localhost:3000/',
                                    '--dev-origin', 'http://127.0.0.1:3000'),
                             frozenset({'http://localhost:3000', 'http://127.0.0.1:3000'}))
            for args in (('--dev-origin', 'http://localhost:3000'),
                         ('--dev', '--dev-origin', 'https://example.com'),
                         ('--dev', '--dev-origin', 'http://evil.example:3000'),
                         ('--dev', '--dev-origin', 'http://localhost:3000/app')):
                with patch('sys.argv', ['imprint.api', '--no-browser', *args]), \
                        patch.object(DashboardServer, 'run') as run:
                    with self.assertRaises(SystemExit) as error:
                        main()
                    self.assertEqual(error.exception.code, 2, args)
                    run.assert_not_called()

    async def test_public_launcher_binds_are_rejected(self):
        from imprint.api import DashboardServer, main
        for host in ('0.0.0.0', '::', '192.168.1.2'):
            with patch('sys.argv', ['imprint.api', '--host', host, '--dev', '--no-browser']), \
                    patch.object(DashboardServer, 'run') as run:
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()


class LegacyGraphBoundaryTests(unittest.TestCase):
    def test_rebinding_and_cross_site_requests_are_rejected_before_handlers(self):
        from imprint.cli_viz import VizHandler
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), VizHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch('imprint.cli_viz.chat_store.create_session') as create:
                for method in ('GET', 'POST', 'DELETE', 'OPTIONS'):
                    for headers in ({'Host': 'evil.example'}, {'Origin': 'https://evil.example'},
                                    {'Origin': 'null'}, {'Origin': ''},
                                    {'Origin': 'http://localhost:3000'},
                                    {'Origin': f'http://127.0.0.1:{server.server_address[1] + 1}'},
                                    {'Sec-Fetch-Site': 'cross-site'}, {'Sec-Fetch-Site': 'same-site'}):
                        connection = http.client.HTTPConnection(*server.server_address, timeout=slack(10))
                        try:
                            connection.request(method, '/api/chat/sessions', headers=headers)
                            self.assertEqual(connection.getresponse().status, 403, (method, headers))
                        finally:
                            connection.close()
                create.assert_not_called()
            own = 'http://127.0.0.1:%d' % server.server_address[1]
            link = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
            for headers, status in (({'Origin': own}, 200), ({'Sec-Fetch-Site': 'same-origin'}, 200), (link, 200),
                                    ({**link, 'Sec-Fetch-Dest': 'iframe'}, 403),
                                    ({'Origin': 'http://localhost:3000'}, 403)):
                connection = http.client.HTTPConnection(*server.server_address, timeout=slack(10))
                try:
                    connection.request('GET', '/', headers=headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, status, headers)
                    # No page of another origin may frame it (ADR 0359), and refusals say so too.
                    self.assertEqual(response.getheader('X-Frame-Options'), 'SAMEORIGIN')
                    if status == 200:
                        self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
                        self.assertIn(b'<html', response.read())
                        self.assertEqual(response.getheader('Content-Security-Policy'), "frame-ancestors 'self'")
                finally:
                    connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=slack(10))
