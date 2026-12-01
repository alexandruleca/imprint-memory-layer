"""Person-acting routes need the per-launch dashboard secret (ADR 0305)."""
from __future__ import annotations

import unittest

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
        self.assertFalse(dashboard_auth.person_action('POST', '/api/tasks/T-abc12/move'))
        self.assertFalse(dashboard_auth.person_action('POST', '/api/agents/hosted/sid/conversation'))
        self.assertFalse(dashboard_auth.person_action(
            'POST', '/api/agents/remote/fp/session/actions/other'))
        self.assertFalse(dashboard_auth.person_action('PUT', '/api/tasks/autonomy'))
        self.assertFalse(dashboard_auth.person_action('POST', '/api/ui/dashboard'))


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

        # Read-only routes need no secret.
        for path in ('/api/ping', '/api/tasks/dispatch', '/api/agents/hosted',
                     '/api/agents/prompts', '/api/agents/live'):
            response = await self.request('GET', path)
            self.assertNotEqual(response.status_code, 403, path)

    def test_secret_delivery_matches_what_a_browser_sends(self):
        # Same-origin GET/HEAD omit Origin; the real UI must not rely on GET.
        from imprint.api import app
        bare = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        without = bare.get('/api/ui').json()
        self.assertNotIn('dashboard', without)

        # Browser-shaped: same-origin GET never carries Origin.
        get_no_origin = bare.get('/api/ui').json()
        self.assertNotIn('dashboard', get_no_origin)

        # Even a forged Origin on GET must not deliver (POST is the only path).
        get_with_origin = bare.get(
            '/api/ui', headers={'Origin': 'http://127.0.0.1:8420'}).json()
        self.assertNotIn('dashboard', get_with_origin)

        # Browser-shaped POST carries Origin; that is how the UI loads the secret.
        post = bare.post(
            '/api/ui/dashboard',
            headers={'Origin': 'http://127.0.0.1:8420',
                     'Content-Type': 'application/json'},
        )
        self.assertEqual(post.status_code, 200)
        self.assertEqual(post.json()['dashboard'], app.state.dashboard_secret)

        # Agent-style POST with no Origin gets nothing.
        agent = bare.post('/api/ui/dashboard', headers={'Content-Type': 'application/json'})
        self.assertEqual(agent.status_code, 403)

        foreign = bare.post(
            '/api/ui/dashboard',
            headers={'Origin': 'https://evil.example',
                     'Content-Type': 'application/json'},
        )
        self.assertEqual(foreign.status_code, 403)


if __name__ == '__main__':
    unittest.main()
