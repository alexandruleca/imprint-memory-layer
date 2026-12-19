"""Person-acting routes need the per-launch dashboard secret (ADR 0320)."""
from __future__ import annotations

import os
import tempfile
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
                ('POST', '/api/sync/export'), ('POST', '/api/sync/export/download'),
                ('POST', '/api/sync/peers/pair-1'),
                ('PUT', '/api/config/dispatch.deploy_branches'), ('DELETE', '/api/config/tagger.llm_provider'),
                ('PUT', '/api/settings/simple/privacy'), ('POST', '/api/update'),
                ('POST', '/api/tasks/T-abc12/move?x=1'), ('POST', '/api/agents/conv-1/messages'),
                # ADR 0386: the person's answer to an agent's request to approve a project folder.
                ('POST', '/api/workspace/requests/0123abcd/approve'),
                ('POST', '/api/workspace/requests/0123abcd/decline'), ('POST', '/api/workspace/roots'),
                ('GET', '/api/remote/controllers'), ('GET', '/api/remote/pairings/p-abc234')):
            with self.subTest(method=method, path=path):
                self.assertTrue(dashboard_auth.person_action(method, path))
        for method, path in (
                ('GET', '/api/tasks'), ('GET', '/api/tasks/T-abc12'), ('GET', '/api/core'), ('GET', '/api/skills'),
                ('GET', '/api/sync/peers'), ('GET', '/api/sync/export/download'), ('GET', '/api/config'),
                ('POST', '/api/skills/apply'), ('PUT', '/api/config/desktop.floating_orb'),
                ('GET', '/api/config/desktop.notify_waiting'), ('POST', '/api/commands/ingest'),
                ('POST', '/api/restart'), ('GET', '/api/settings/simple'), ('POST', '/api/tasksx'),
                ('GET', '/api/agents/conv-1/messages'), ('GET', '/api/workspace/roots')):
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

    def test_consume_launch_secret_reads_and_deletes_a_one_shot_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = dashboard_auth.write_secret_file(directory, 'from-file')
            with patch.dict(os.environ, {dashboard_auth.FILE_ENV: str(path)}):
                self.assertEqual(dashboard_auth.consume_launch_secret(), 'from-file')
                self.assertNotIn(dashboard_auth.FILE_ENV, os.environ)
            self.assertFalse(path.exists())

    def test_a_one_shot_file_beats_a_legacy_environment_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            path = dashboard_auth.write_secret_file(directory, 'from-file')
            with patch.dict(os.environ, {dashboard_auth.FILE_ENV: str(path),
                                         dashboard_auth.ENV: 'from-env'}):
                self.assertEqual(dashboard_auth.consume_launch_secret(), 'from-file')
                self.assertNotIn(dashboard_auth.ENV, os.environ)

    def test_agent_launchers_exclude_an_ambient_dashboard_secret(self):
        from imprint.dispatch import dispatched
        from imprint.hosted import sessions

        with patch.dict(os.environ, {dashboard_auth.ENV: 'from-launcher',
                                     dashboard_auth.FILE_ENV: '/tmp/secret'}):
            for launcher in (dispatched, sessions):
                with self.subTest(launcher=launcher.__name__):
                    env = launcher._env('default', 'run1')
                    self.assertNotIn(dashboard_auth.ENV, env)
                    self.assertNotIn(dashboard_auth.FILE_ENV, env)

    @unittest.skipUnless(os.name == 'posix' and os.path.exists('/proc/self/environ'),
                         'Linux /proc process metadata')
    def test_one_shot_file_keeps_the_secret_out_of_proc_environ_and_cmdline(self):
        """After consume, the secret is absent from this process's /proc environ
        and cmdline (ADR 0377 / T-qr0ww). The child reads only a path; the value
        never appears in argv or ENV (the old residual)."""
        import subprocess
        import sys
        import textwrap

        secret = 'qr0ww-proc-secret-value'
        # Script source must not contain the secret: it would appear in cmdline.
        script = textwrap.dedent('''
            import os, sys
            from pathlib import Path
            from imprint import dashboard_auth
            path = Path(sys.argv[1])
            expected = path.read_text(encoding="utf-8").strip()
            os.environ[dashboard_auth.FILE_ENV] = str(path)
            os.environ.pop(dashboard_auth.ENV, None)
            got = dashboard_auth.consume_launch_secret()
            assert got == expected, got
            environ = Path("/proc/self/environ").read_bytes()
            cmdline = Path("/proc/self/cmdline").read_bytes()
            assert expected.encode() not in environ, "secret still in /proc environ"
            assert expected.encode() not in cmdline, "secret still in /proc cmdline"
            print("ok")
        ''')
        with tempfile.TemporaryDirectory() as directory:
            secret_path = os.path.join(directory, 'dashboard-secret.test')
            Path = __import__('pathlib').Path
            Path(secret_path).write_text(secret, encoding='utf-8')
            root = os.path.dirname(os.path.dirname(__file__))
            result = subprocess.run(
                [sys.executable, '-c', script, secret_path],
                cwd=root, capture_output=True, text=True,
                env={**os.environ, 'PYTHONPATH': root},
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn('ok', result.stdout)


class ContainerAddressTests(unittest.TestCase):
    def run_main(self, *argv):
        import contextlib
        import io
        from imprint import api
        out = io.StringIO()
        with patch('sys.argv', ['imprint.api', *argv]), patch.object(api, 'DashboardServer'), \
                patch.object(api, 'mount_static'), contextlib.redirect_stdout(out):
            try:
                api.main()
            finally:
                api.app.state.container_bind = False
        return out.getvalue()

    def test_a_container_prints_the_address_that_carries_the_secret(self):
        # No launcher hands the browser the secret in a container (ADR 0344).
        from imprint.api import app
        printed = self.run_main('--container-bind', '--host', '0.0.0.0', '--port', '8420', '--no-browser')
        self.assertIn(f'http://localhost:8420/#dashboard={app.state.dashboard_secret}', printed)
        self.assertNotIn(app.state.dashboard_secret, self.run_main('--no-browser'))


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

    async def test_an_agent_cannot_approve_its_own_workspace_request(self):
        # ADR 0386: only the person's dashboard approves a folder an agent asked for.
        import tempfile
        from pathlib import Path
        from imprint import workspace_policy as policy
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as code, \
                patch.dict(os.environ, {'IMPRINT_DATA_DIR': data}):
            repo = Path(code).resolve() / 'app'
            (repo / '.git').mkdir(parents=True)
            (repo / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
            request = policy.request_workspace('default', repo)['request']
            for decision in ('approve', 'decline'):
                with self.subTest(decision=decision):
                    response = await self.request('POST', f'/api/workspace/requests/{request}/{decision}',
                                                  headers={'Content-Type': 'application/json'}, json={})
                    self.assertEqual(response.status_code, 403)
            # Nor approve the folder as a root directly, with or without sharing confirmed.
            for body in ({'workspace': 'default', 'path': str(repo)},
                         {'workspace': 'default', 'path': str(repo), 'allow_overlap': True},
                         {'workspace': 'default', 'path': str(repo), 'action': 'remove'}):
                with self.subTest(body=body):
                    response = await self.request('POST', '/api/workspace/roots',
                                                  headers={'Content-Type': 'application/json'}, json=body)
                    self.assertEqual(response.status_code, 403)
            self.assertEqual(policy.roots('default'), [])
            self.assertEqual([r['id'] for r in policy.use_requests()], [request])
            self.assertFalse((repo / '.imprint').exists())
            # The agent's next ask still only waits for the person.
            self.assertTrue(policy.request_workspace('default', repo)['pending'])
            # The person's dashboard approves a root as before.
            from imprint import api
            approved = await self.request('POST', '/api/workspace/roots',
                                          headers={dashboard_auth.HEADER: api.app.state.dashboard_secret},
                                          json={'workspace': 'default', 'path': str(repo)})
            self.assertEqual(approved.status_code, 200, approved.text)
            self.assertEqual(policy.roots('default'), [str(repo)])

    async def test_the_export_runs_only_as_a_post_that_carries_the_dashboard_secret(self):
        # ADR 0367: the whole workspace leaves in the answer, so no GET makes it.
        import tempfile
        from imprint import api
        secret = api.app.state.dashboard_secret
        handle, bundle = tempfile.mkstemp(suffix='.zip')
        with os.fdopen(handle, 'wb') as out:
            out.write(b'PK fixture bundle')
        self.addCleanup(lambda: os.path.exists(bundle) and os.unlink(bundle))
        path = '/api/sync/export/download'
        with patch.object(api, '_zipped_export', return_value=(bundle, 'imprint-default.zip')) as export:
            for headers in ({}, {'Sec-Fetch-Site': 'same-origin'}, {dashboard_auth.HEADER: secret}):
                response = await self.request('GET', path, headers=headers)
                self.assertIn(response.status_code, (404, 405), headers)
            for headers in ({}, {dashboard_auth.HEADER: 'not-the-secret'}):
                response = await self.request('POST', path, headers=headers)
                self.assertEqual(response.status_code, 403, headers)
            export.assert_not_called()
            response = await self.request('POST', path, headers={dashboard_auth.HEADER: secret})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, b'PK fixture bundle')
        self.assertEqual(response.headers['content-disposition'], 'attachment; filename="imprint-default.zip"')
        export.assert_called_once()
        self.assertFalse(os.path.exists(bundle))  # streamed, then removed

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

    async def test_queued_commands_that_act_for_the_person_need_the_secret(self):
        from imprint.api import app
        secret = app.state.dashboard_secret
        queued = {'job_id': 'j1', 'merged': False}
        with patch('imprint.queue.submit', return_value=queued) as submit, \
                patch('imprint.queue.list_queue', return_value={'active': None, 'queued': []}):
            for command, body in (
                    ('config', {'args': ['set', 'dispatch.deploy_branches', 'main']}),
                    ('config', {'action': 'reset', 'key': 'redact.privacy_filter'}),
                    ('sync', {'args': ['forget', 'pair-1']}),
                    ('sync', {'args': ['import', '/tmp/bundle.zip']}),
                    ('sync', {}),
                    ('wipe', {'force': True, 'all': True}),
                    ('workspace', {'action': 'delete', 'name': 'work'}),
                    ('migrate', {'from': 'a', 'to': 'b'}),
                    ('wsl', {'action': 'remove', 'distribution': 'Ubuntu'}),
                    ('disconnect', {'target': 'claude-code'})):
                with self.subTest(command=command, body=body):
                    refused = await self.request('POST', f'/api/commands/{command}', json=body)
                    self.assertEqual(refused.status_code, 403)
            submit.assert_not_called()
            # Reading settings, writing an export and the CLI's own queued jobs stay open.
            for command, body in (('config', {}), ('config', {'args': ['get', 'model.name']}),
                                  ('config', {'args': ['list']}),
                                  ('sync', {'action': 'export'}), ('ingest', {'args': ['/repo', '--force']}),
                                  ('retag', {'args': ['--pending']})):
                with self.subTest(command=command, body=body):
                    self.assertEqual((await self.request('POST', f'/api/commands/{command}', json=body)).status_code, 200)
            self.assertEqual(submit.call_count, 6)
            allowed = await self.request('POST', '/api/commands/config', json={'args': ['set', 'ui.mode', 'simple']},
                                         headers={dashboard_auth.HEADER: secret})
            self.assertEqual(allowed.status_code, 200)

    async def test_a_past_job_that_acted_for_the_person_is_queued_again_only_with_the_secret(self):
        from imprint.api import app
        secret = app.state.dashboard_secret
        jobs = {
            'wipe-1': {'id': 'wipe-1', 'command': 'wipe', 'status': 'done',
                       'body': {'force': True, 'all': True, '_workspace': 'default'}},
            'learn-1': {'id': 'learn-1', 'command': 'learn', 'status': 'done', 'body': {'args': []}},
        }
        queued = {'job_id': 'j2', 'merged': False, 'retry_of': 'x'}
        with patch('imprint.queue.get_job', side_effect=jobs.get), \
                patch('imprint.queue.resubmit', return_value=queued) as resubmit, \
                patch('imprint.queue.list_queue', return_value={'active': None, 'queued': []}):
            refused = await self.request('POST', '/api/jobs/wipe-1/retry')
            self.assertEqual(refused.status_code, 403)
            resubmit.assert_not_called()
            self.assertEqual((await self.request('POST', '/api/jobs/learn-1/retry')).status_code, 200)
            allowed = await self.request('POST', '/api/jobs/wipe-1/retry', headers={dashboard_auth.HEADER: secret})
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual([call.args[0] for call in resubmit.call_args_list], ['learn-1', 'wipe-1'])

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
