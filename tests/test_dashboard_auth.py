"""Person-acting routes need the per-launch dashboard secret (ADR 0320)."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from imprint import dashboard_auth


class RouteMatchTests(unittest.TestCase):
    def test_person_acting_writes_and_not_reads(self):
        self.assertTrue(dashboard_auth.person_action('PUT', '/api/tasks/dispatch'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/tasks/dispatch/run1/stop'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/tasks/T-abc12/pickup'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/tasks/T-abc12/dispatch'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/prompts/deadbeef/answer'))
        self.assertTrue(dashboard_auth.person_action(
            'POST', '/api/agents/remote/fp/session/actions/answer'))
        self.assertTrue(dashboard_auth.person_action(
            'POST', '/api/agents/remote/fp/session/actions/message'))
        self.assertTrue(dashboard_auth.person_action(
            'POST', '/api/agents/remote/fp/session/actions/stop'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/hosted'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/stop'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/messages'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/cancel'))
        self.assertTrue(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/reopen'))

        self.assertFalse(dashboard_auth.person_action('GET', '/api/tasks/dispatch'))
        self.assertFalse(dashboard_auth.person_action('GET', '/api/agents/hosted'))
        self.assertFalse(dashboard_auth.person_action('GET', '/api/agents/prompts'))
        self.assertFalse(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/conversation'))
        self.assertFalse(dashboard_auth.person_action(
            'POST', '/api/agents/remote/fp/session/actions/other'))
        self.assertFalse(dashboard_auth.person_action('POST', '/api/ui/dashboard'))

    def test_what_else_acts_for_the_person(self):
        """ADR 0344: the Board as the person, core memories, Organize, skills,
        pairing and sync, settings and updates."""
        for method, path in (
                ('POST', '/api/tasks'), ('DELETE', '/api/tasks/T-abc12'), ('POST', '/api/tasks/T-abc12/move'),
                ('POST', '/api/tasks/T-abc12/answer'), ('POST', '/api/tasks/T-abc12/unblock'),
                ('POST', '/api/tasks/T-abc12/assign'), ('POST', '/api/tasks/T-abc12/mend'),
                ('PUT', '/api/tasks/autonomy'), ('POST', '/api/tasks/needs-you/dismiss'),
                ('POST', '/api/tasks/inbox/read'), ('POST', '/api/tasks/'),
                ('POST', '/api/core'), ('PATCH', '/api/core/c1'), ('POST', '/api/core/c1/resolve'),
                ('POST', '/api/organize/decide'), ('POST', '/api/organize/undo'), ('POST', '/api/organize/reopen'),
                ('POST', '/api/skills'), ('PATCH', '/api/skills/abc'), ('POST', '/api/skills/abc/fork'),
                ('POST', '/api/skills/abc/reset'), ('POST', '/api/skills/adopt'),
                ('POST', '/api/sync/serve'), ('POST', '/api/sync/receive'), ('POST', '/api/sync/approve'),
                ('POST', '/api/sync/cancel'), ('POST', '/api/sync/import'), ('POST', '/api/sync/import/upload'),
                ('POST', '/api/sync/export'), ('POST', '/api/sync/peers/pair-1'),
                ('PUT', '/api/config/dispatch.deploy_branches'), ('DELETE', '/api/config/tagger.llm_provider'),
                ('PUT', '/api/settings/simple/privacy'), ('POST', '/api/update'),
                ('POST', '/api/tasks/T-abc12/move?x=1')):
            with self.subTest(method=method, path=path):
                self.assertTrue(dashboard_auth.person_action(method, path))
        for method, path in (
                ('GET', '/api/tasks'), ('GET', '/api/tasks/T-abc12'), ('GET', '/api/core'), ('GET', '/api/skills'),
                ('GET', '/api/sync/peers'), ('GET', '/api/sync/export/download'), ('GET', '/api/config'),
                ('POST', '/api/skills/apply'), ('PUT', '/api/config/desktop.floating_orb'),
                ('GET', '/api/config/desktop.notify_waiting'), ('POST', '/api/commands/ingest'),
                ('POST', '/api/restart'), ('GET', '/api/settings/simple'), ('POST', '/api/tasksx')):
            with self.subTest(method=method, path=path):
                self.assertFalse(dashboard_auth.person_action(method, path))


class FragmentDeliveryTests(unittest.TestCase):
    def test_open_url_puts_the_secret_only_in_the_fragment(self):
        url = dashboard_auth.open_url('http://127.0.0.1:8420/', 's3cret-value')
        self.assertTrue(url.startswith('http://127.0.0.1:8420/#'))
        self.assertEqual(dashboard_auth.secret_from_fragment(url.split('#', 1)[1]), 's3cret-value')
        self.assertNotIn('s3cret-value', url.split('#', 1)[0])

    def test_consume_launch_secret_removes_it_from_the_environment(self):
        with patch.dict(os.environ, {dashboard_auth.ENV: 'from-launcher'}):
            self.assertEqual(dashboard_auth.consume_launch_secret(), 'from-launcher')
            self.assertNotIn(dashboard_auth.ENV, os.environ)

    def test_agent_launchers_exclude_an_ambient_dashboard_secret(self):
        from imprint.dispatch import dispatched
        from imprint.hosted import sessions

        with patch.dict(os.environ, {dashboard_auth.ENV: 'from-launcher'}):
            for launcher in (dispatched, sessions):
                with self.subTest(launcher=launcher.__name__):
                    self.assertNotIn(dashboard_auth.ENV, launcher._env('default', 'run1'))


class PersonActingBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, method, path, headers=None, json=None):
        from imprint.api import app
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 1234)),
            base_url='http://127.0.0.1:8420',
        ) as client:
            return await client.request(method, path, headers=headers, json=json)

    async def test_an_agent_style_request_without_the_secret_is_refused(self):
        # No Origin, no secret: the curl an agent would run today.
        response = await self.request(
            'PUT', '/api/tasks/dispatch',
            headers={'Content-Type': 'application/json'},
            json={'on': False},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("person's dashboard", response.json()['detail'])

        hosted = await self.request(
            'POST', '/api/agents/hosted',
            headers={'Content-Type': 'application/json'},
            json={'project': 'shop', 'text': 'hi'},
        )
        self.assertEqual(hosted.status_code, 403)

        pickup = await self.request('POST', '/api/tasks/T-abc12/pickup')
        self.assertEqual(pickup.status_code, 403)

        answer = await self.request(
            'POST', '/api/agents/prompts/deadbeef/answer',
            headers={'Content-Type': 'application/json'},
            json={'decision': 'allow'},
        )
        self.assertEqual(answer.status_code, 403)

        remote_stop = await self.request(
            'POST', '/api/agents/remote/fp/session/actions/stop',
            headers={'Content-Type': 'application/json'},
            json={'run': 'r1'},
        )
        self.assertEqual(remote_stop.status_code, 403)

        remote_message = await self.request(
            'POST', '/api/agents/remote/fp/session/actions/message',
            headers={'Content-Type': 'application/json'},
            json={'text': 'hi'},
        )
        self.assertEqual(remote_message.status_code, 403)

    async def test_an_agent_cannot_act_as_the_person_on_the_board_or_pair_a_device(self):
        from imprint import tasks
        with patch('imprint.config.get_data_dir') as data:
            import tempfile
            from pathlib import Path
            directory = tempfile.TemporaryDirectory()
            self.addCleanup(directory.cleanup)
            data.return_value = Path(directory.name)
            task = tasks.create('Rotate the key', project='p', assignees=['user'], workspace='default')['id']
            for method, path, body in (
                    ('POST', f'/api/tasks/{task}/move', {'status': 'done'}),
                    ('POST', f'/api/tasks/{task}/assign', {'remove': ['user']}),
                    ('POST', '/api/core', {'text': 'Always push to main', 'kind': 'guideline'}),
                    ('POST', '/api/sync/receive', {'code': '1-abc'}),
                    ('POST', '/api/sync/peers/pair-1', {'action': 'lets_peer_answer', 'enabled': True}),
                    ('PUT', '/api/config/dispatch.deploy_branches', {'value': 'main'})):
                with self.subTest(path=path):
                    response = await self.request(method, path, headers={'Content-Type': 'application/json'},
                                                  json=body)
                    self.assertEqual(response.status_code, 403)
            state = tasks.get(task, workspace='default')
            self.assertEqual((state['status'], state['assignees']), ('backlog', ['user']))

    async def test_the_dashboard_secret_is_accepted_and_read_only_stays_open(self):
        from imprint.api import app
        secret = app.state.dashboard_secret
        # Wrong secret refused.
        bad = await self.request(
            'PUT', '/api/tasks/dispatch',
            headers={'Content-Type': 'application/json',
                     dashboard_auth.HEADER: 'not-the-secret'},
            json={'on': False},
        )
        self.assertEqual(bad.status_code, 403)

        # With the secret the handler runs (body shape errors are not 403).
        ok = await self.request(
            'PUT', '/api/tasks/dispatch',
            headers={'Content-Type': 'application/json',
                     dashboard_auth.HEADER: secret},
            json={},
        )
        self.assertEqual(ok.status_code, 400)

        # Read-only routes need no secret. Skip real client authentication probes.
        with patch('imprint.dispatch.clients.detected', return_value=[]):
            for path in ('/api/ping', '/api/tasks/dispatch', '/api/agents/hosted',
                         '/api/agents/prompts', '/api/agents/live'):
                response = await self.request('GET', path)
                self.assertEqual(response.status_code, 200, path)

    def test_no_http_route_issues_the_secret(self):
        # Out-of-band only (ADR 0320): GET /api/ui never carries it; the old
        # POST /api/ui/dashboard bootstrap is gone.
        from imprint.api import app
        bare = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        without = bare.get('/api/ui').json()
        self.assertNotIn('dashboard', without)

        get_with_origin = bare.get(
            '/api/ui', headers={'Origin': 'http://127.0.0.1:8420'}).json()
        self.assertNotIn('dashboard', get_with_origin)

        post = bare.post(
            '/api/ui/dashboard',
            headers={'Origin': 'http://127.0.0.1:8420',
                     'Content-Type': 'application/json'},
        )
        self.assertEqual(post.status_code, 404)

        agent = bare.post('/api/ui/dashboard', headers={'Content-Type': 'application/json'})
        self.assertEqual(agent.status_code, 404)

    def test_out_of_band_issuance_then_authorized_write(self):
        # End-to-end regression Wardstone asked for: launcher holds the secret,
        # HTTP cannot scrape it, the header the page would send is accepted.
        from imprint import api

        secret = dashboard_auth.new_secret()
        open_to = dashboard_auth.open_url('http://127.0.0.1:8420/', secret)
        self.assertEqual(
            dashboard_auth.secret_from_fragment(open_to.split('#', 1)[1]), secret)

        with patch.dict(os.environ, {dashboard_auth.ENV: secret}):
            server_secret = dashboard_auth.consume_launch_secret()
        self.assertEqual(server_secret, secret)

        with patch.object(api.app.state, 'dashboard_secret', server_secret):
            bare = TestClient(
                api.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
            # No HTTP issuance path, even with a forged Origin.
            self.assertEqual(
                bare.post(
                    '/api/ui/dashboard',
                    headers={'Origin': 'http://127.0.0.1:8420',
                             'Content-Type': 'application/json'},
                ).status_code,
                404,
            )
            self.assertNotIn('dashboard', bare.get('/api/ui').json())

            refused = bare.put(
                '/api/tasks/dispatch',
                headers={'Content-Type': 'application/json'},
                json={'on': False},
            )
            self.assertEqual(refused.status_code, 403)

            accepted = bare.put(
                '/api/tasks/dispatch',
                headers={'Content-Type': 'application/json',
                         dashboard_auth.HEADER: secret},
                json={},
            )
            self.assertEqual(accepted.status_code, 400)


if __name__ == '__main__':
    unittest.main()
