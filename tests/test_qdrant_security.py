import contextlib
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from unittest.mock import patch

from imprint import qdrant_runner as runner


@contextlib.contextmanager
def spawning():
    """``runner._spawn`` starting no process: Popen is replaced, so its
    pid names no daemon whose start ``processes.started`` could record, and
    outside Linux and Windows reading one runs ``ps`` through that Popen.
    DaemonLifecycleTests records a real daemon's start."""
    with patch.object(runner.subprocess, 'Popen') as spawn, \
            patch.object(runner.processes, 'started', return_value=None):
        spawn.return_value.pid = 1234
        yield spawn


class QdrantBoundaryTests(unittest.TestCase):
    def test_nonlocal_managed_hosts_fail_before_probe_download_or_spawn(self):
        for host in ('0.0.0.0', '::', '192.168.1.2', 'example.com', 'localhost.evil.test'):
            with self.subTest(host=host), patch.object(runner, 'QDRANT_HOST', host), \
                    patch.object(runner, 'DISABLE_SPAWN', False), \
                    patch.object(runner, 'is_running', return_value=True) as probe, \
                    patch.object(runner, '_find_or_download_binary') as download, \
                    patch.object(runner.subprocess, 'Popen') as spawn:
                with self.assertRaisesRegex(ValueError, 'loopback'):
                    runner.ensure_running()
                with self.assertRaisesRegex(ValueError, 'loopback'):
                    runner._spawn(Path('qdrant'))
                probe.assert_not_called()
                download.assert_not_called()
                spawn.assert_not_called()

    def test_external_connections_require_explicit_byo_mode(self):
        with patch.object(runner, 'QDRANT_HOST', '192.168.1.2'), \
                patch.object(runner, 'DISABLE_SPAWN', True), \
                patch.object(runner, 'is_running', return_value=True):
            self.assertEqual(runner.ensure_running(), ('192.168.1.2', runner.QDRANT_PORT))

    def test_managed_daemon_overrides_unsafe_inherited_settings(self):
        for host, bind in (('127.0.0.1', '127.0.0.1'), ('localhost', '127.0.0.1'), ('::1', '::1')):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as directory, \
                    patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory,
                                           'QDRANT__SERVICE__HOST': '0.0.0.0',
                                           'QDRANT__CLUSTER__ENABLED': 'true',
                                           'QDRANT__SERVICE__ENABLE_CORS': 'true',
                                           'IMPRINT_DISPATCH_RUN': 'run1'}), \
                    patch.object(runner, 'QDRANT_HOST', host), spawning() as spawn:
                runner._spawn(Path('qdrant'))
                options = spawn.call_args.kwargs
                try:
                    env = options['env']
                    self.assertEqual(env['QDRANT__SERVICE__HOST'], bind)
                    self.assertEqual(env['QDRANT__CLUSTER__ENABLED'], 'false')
                    self.assertEqual(env['QDRANT__SERVICE__ENABLE_CORS'], 'false')
                    self.assertEqual(env['QDRANT__SERVICE__HTTP_PORT'], str(runner.QDRANT_PORT))
                    self.assertEqual(env['QDRANT__SERVICE__GRPC_PORT'], str(runner.QDRANT_GRPC_PORT))
                    # Every HTTP request at info filled a log with 1.26 GB in three days (ADR 0204).
                    self.assertEqual(env['QDRANT__LOG_LEVEL'], 'info,actix_web=warn')
                    # A Dispatched run's stop ends what carries its marker: never the shared daemon (ADR 0247).
                    self.assertNotIn('IMPRINT_DISPATCH_RUN', env)
                    self.assertEqual(env['IMPRINT_OUTLIVES_SESSION'], '1')  # the keeper leaves it (ADR 0501)
                finally:
                    options['stdout'].close()

    def test_ipv6_health_probe_uses_bracketed_address(self):
        with patch.object(runner, 'QDRANT_HOST', '::1'), \
                patch.object(runner.urllib.request, 'urlopen') as open_url:
            open_url.return_value.__enter__.return_value.status = 200
            self.assertTrue(runner.is_running())
            open_url.assert_called_once_with(f'http://[::1]:{runner.QDRANT_PORT}/readyz', timeout=1.0)


class QdrantKeyTests(unittest.TestCase):
    """The managed daemon requires a key every Imprint client sends (ADR 0345)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name}),
                     patch.object(runner, 'DISABLE_SPAWN', False), patch.object(runner, 'QDRANT_HOST', '127.0.0.1')):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop(runner.KEY_ENV, None)

    def spawned_env(self, inherited=None):
        with patch.dict(os.environ, inherited or {}), spawning() as spawn:
            runner._spawn(Path('qdrant'))
        options = spawn.call_args.kwargs
        options['stdout'].close()
        return options['env']

    def test_the_daemon_requires_a_key_made_once_and_kept_private(self):
        env = self.spawned_env({'QDRANT__SERVICE__API_KEY': 'inherited',
                                'QDRANT__SERVICE__READ_ONLY_API_KEY': 'reader'})
        key_file = self.data / 'qdrant.key'
        key = key_file.read_text().strip()
        self.assertGreaterEqual(len(key), 40)
        self.assertEqual(env['QDRANT__SERVICE__API_KEY'], key)
        self.assertNotIn('QDRANT__SERVICE__READ_ONLY_API_KEY', env)
        if os.name == 'posix':
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(runner.api_key(), key)
        self.assertEqual(runner.headers(), {'api-key': key})
        self.assertEqual(self.spawned_env()['QDRANT__SERVICE__API_KEY'], key)

    def test_processes_starting_together_share_one_key(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as workers:
            keys = set(workers.map(lambda _: runner.api_key(), range(16)))
        self.assertEqual(len(keys), 1)
        self.assertEqual(keys, {(self.data / 'qdrant.key').read_text().strip()})

    def test_a_key_being_replaced_is_read_once_windows_lets_go_of_it(self):
        key_file = self.data / 'qdrant.key'
        key_file.write_text('settled\n')
        real = Path.read_text
        refusals = []

        def read_text(path, *args, **kwargs):
            if path == key_file and len(refusals) < 3:
                refusals.append(path)
                raise PermissionError(13, 'Permission denied', str(path))
            return real(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read_text), patch.object(runner.time, 'sleep'):
            if os.name == 'nt':
                self.assertEqual(runner.api_key(), 'settled')
                self.assertEqual(len(refusals), 3)
            else:
                # Elsewhere a refusal is the file's permissions, not a replace.
                with self.assertRaises(PermissionError):
                    runner.api_key()
                self.assertEqual(len(refusals), 1)

    def test_the_variable_overrides_the_file(self):
        (self.data / 'qdrant.key').write_text('from-file\n')
        with patch.dict(os.environ, {runner.KEY_ENV: ' shared '}):
            self.assertEqual(runner.api_key(), 'shared')
        self.assertEqual(runner.api_key(), 'from-file')

    def test_an_external_server_gets_a_key_only_when_given_one(self):
        with patch.object(runner, 'DISABLE_SPAWN', True):
            self.assertIsNone(runner.api_key())
            self.assertEqual(runner.headers(), {})
            self.assertFalse((self.data / 'qdrant.key').exists())
            (self.data / 'qdrant.key').write_text('external\n')
            self.assertEqual(runner.api_key(), 'external')

    def answers(self, *codes):
        """urlopen answering /collections with each code in turn."""
        replies = list(codes)
        seen = []

        def urlopen(request, timeout):
            seen.append(dict(request.header_items()))
            code = replies.pop(0)
            if code is None:
                raise runner.urllib.error.URLError('refused')
            if code >= 400:
                raise runner.urllib.error.HTTPError(request.full_url, code, 'no', {}, None)
            response = unittest.mock.MagicMock()
            response.__enter__.return_value.status = code
            return response
        return patch.object(runner.urllib.request, 'urlopen', side_effect=urlopen), seen

    def test_access_tells_a_keyed_daemon_from_an_open_one_and_a_refusal(self):
        key = runner.api_key()
        for codes, expected in (((200,), 'open'), ((401, 200), 'key'), ((401, 401), 'refused'),
                                ((None,), 'unknown'), ((401, 500), 'unknown')):
            opened, seen = self.answers(*codes)
            with self.subTest(codes=codes), opened:
                self.assertEqual(runner.access(), expected)
                self.assertNotIn('Api-key', seen[0])
                if len(seen) > 1:
                    self.assertEqual(seen[1]['Api-key'], key)

    def test_clients_send_the_key_over_plain_http_without_a_warning(self):
        import warnings
        import qdrant_client
        with patch.object(runner, 'ensure_running', return_value=('127.0.0.1', 6333)), \
                patch.object(runner, 'access', return_value='key'), \
                patch.object(qdrant_client, 'QdrantClient') as made, warnings.catch_warnings():
            warnings.simplefilter('error')
            runner.client(timeout=10)
        options = made.call_args.kwargs
        self.assertEqual(options['api_key'], runner.api_key())
        self.assertIs(options['https'], False)
        self.assertIs(options['prefer_grpc'], False)
        with patch.object(runner, 'ensure_running', return_value=('127.0.0.1', 6333)), \
                patch.object(runner, 'access', return_value='key'), warnings.catch_warnings():
            warnings.simplefilter('error')
            runner.client(timeout=10).close()

    def test_a_refused_key_says_how_to_restart_the_daemon(self):
        with patch.object(runner, 'ensure_running', return_value=('127.0.0.1', 6333)), \
                patch.object(runner, 'access', return_value='refused'), \
                patch.object(runner, '_recorded_pid', return_value=os.getpid()), \
                patch.object(runner, '_is_ours', return_value=True):
            with self.assertRaisesRegex(RuntimeError, 'istaryo server stop'):
                runner.client()

    def test_a_refusal_by_another_installation_s_server_says_so(self):
        # Another data folder's daemon on the port: stopping "the server" here
        # would not reach it, so the way out is that one or another port.
        with patch.object(runner, 'ensure_running', return_value=('127.0.0.1', 6333)), \
                patch.object(runner, 'access', return_value='refused'):
            with self.assertRaises(RuntimeError) as raised:
                runner.client()
        self.assertIn('not the server this data folder', str(raised.exception))
        self.assertIn('qdrant.port', str(raised.exception))
        self.assertNotIn('istaryo server stop', str(raised.exception))


@unittest.skipIf(os.name == 'nt', 'POSIX processes and signals')
class DaemonLifecycleTests(unittest.TestCase):
    """stop() signals only the daemon this data folder started, and a start
    that dies reports why at once."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name}),
                     patch.object(runner, 'DISABLE_SPAWN', False), patch.object(runner, 'QDRANT_HOST', '127.0.0.1')):
            item.start()
            self.addCleanup(item.stop)

    def child(self, *command):
        process = subprocess.Popen(list(command) or [sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def script(self, name, body):
        path = self.data / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)
        return path

    def test_a_pid_given_to_another_process_since_is_never_signalled(self):
        other = self.child()
        (self.data / 'qdrant.pid').write_text(str(other.pid))
        (self.data / 'qdrant.started').write_text('linux:0')  # the daemon that had it
        self.assertFalse(runner.stop())
        time.sleep(.2)
        self.assertIsNone(other.poll())
        self.assertFalse((self.data / 'qdrant.pid').exists())
        self.assertFalse((self.data / 'qdrant.started').exists())

    def test_a_pid_file_from_an_earlier_release_is_signalled_only_for_a_qdrant_program(self):
        other = self.child()
        (self.data / 'qdrant.pid').write_text(str(other.pid))  # no start recorded
        self.assertFalse(runner.stop())
        time.sleep(.2)
        self.assertIsNone(other.poll())
        with patch.object(runner, '_program_name', return_value='qdrant'):
            self.assertTrue(runner._is_ours(other.pid))
        with patch.object(runner, '_program_name', return_value='qdrant.exe'):
            self.assertTrue(runner._is_ours(other.pid))
        with patch.object(runner, '_program_name', return_value=None):
            self.assertFalse(runner._is_ours(other.pid))

    def test_stop_ends_the_daemon_this_folder_started(self):
        daemon = runner._spawn(self.script('qdrant', 'exec sleep 60'))
        self.addCleanup(lambda: daemon.poll() is None and daemon.kill())
        reaper = threading.Thread(target=daemon.wait)
        reaper.start()
        self.assertTrue((self.data / 'qdrant.started').read_text().strip())
        self.assertTrue(runner.stop())
        reaper.join(5)
        self.assertEqual(daemon.poll(), -signal.SIGTERM)
        self.assertFalse((self.data / 'qdrant.pid').exists())

    def test_a_daemon_that_exits_while_starting_is_reported_at_once_with_its_log(self):
        failing = self.script('qdrant', 'echo "Address already in use (os error 98)" >&2; exit 1')
        started = time.monotonic()
        with patch.object(runner, 'is_running', return_value=False), \
                patch.object(runner, '_find_or_download_binary', return_value=failing), \
                patch.object(runner, '_READY_TIMEOUT_S', 30):
            with self.assertRaises(RuntimeError) as raised:
                runner._ensure_running_locked()
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn('exited with code 1', str(raised.exception))
        self.assertIn('Address already in use', str(raised.exception))

    def test_the_binary_download_has_a_deadline_for_the_whole_file(self):
        target = io.BytesIO()
        with self.assertRaisesRegex(TimeoutError, 'Downloading Qdrant took longer'):
            runner._copy_before(io.BytesIO(b'x' * 200_000), target, time.monotonic() - 1)
        target = io.BytesIO()
        runner._copy_before(io.BytesIO(b'x' * 200_000), target, time.monotonic() + 60)
        self.assertEqual(len(target.getvalue()), 200_000)


class RestartingClientTests(unittest.TestCase):
    """A process's client starts a stopped daemon again (audit A7)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        environment = patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name})
        environment.start()
        self.addCleanup(environment.stop)

    def refused(self):
        import httpx
        from qdrant_client.http.exceptions import ResponseHandlingException
        return ResponseHandlingException(httpx.ConnectError('Connection refused'))

    def test_a_refused_call_starts_the_daemon_and_is_made_once_more(self):
        inner = unittest.mock.Mock()
        inner.search.side_effect = [self.refused(), ['hit']]
        with patch.object(runner, 'ensure_running') as start:
            self.assertEqual(runner.Restarting(inner).search('memories', limit=3), ['hit'])
        start.assert_called_once_with()
        self.assertEqual(inner.search.call_count, 2)
        inner.search.assert_called_with('memories', limit=3)

    def test_a_daemon_stopped_on_purpose_stays_down_until_a_command_starts_it(self):
        # imprint wipe removes the storage between its stop and its restart:
        # a dashboard's or MCP server's client must not start it meanwhile.
        with patch.object(runner, '_recorded_pid', return_value=None):
            runner.stop()
        self.assertTrue((self.data / 'qdrant.stopped').exists())
        inner = unittest.mock.Mock()
        inner.get_collections.side_effect = [self.refused(), 'listed']
        with patch.object(runner, 'ensure_running') as start, patch.object(runner, 'is_running', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'stopped on purpose'):
                runner.Restarting(inner).get_collections()
        start.assert_not_called()
        # The next start, by any command, clears it.
        with patch.object(runner, 'DISABLE_SPAWN', False), patch.object(runner, 'QDRANT_HOST', '127.0.0.1'), \
                spawning():
            runner._spawn(Path('qdrant'))
        self.assertFalse((self.data / 'qdrant.stopped').exists())
        with patch.object(runner, 'ensure_running') as start:
            self.assertEqual(runner.Restarting(inner).get_collections(), 'listed')

    def dropped(self):
        import httpx
        from qdrant_client.http.exceptions import ResponseHandlingException
        return ResponseHandlingException(httpx.ReadError('[Errno 104] Connection reset by peer'))

    def test_a_connection_the_dead_daemon_dropped_starts_it_and_is_made_once_more(self):
        # The first call after the daemon died went out on a kept-alive
        # connection: it is reset rather than refused (docs/evaluation/reliability.md).
        inner = unittest.mock.Mock()
        inner.search.side_effect = [self.dropped(), ['hit']]
        with patch.object(runner, 'ensure_running') as start, patch.object(runner, 'is_running', return_value=False):
            self.assertEqual(runner.Restarting(inner).search('memories', limit=3), ['hit'])
        start.assert_called_once_with()
        self.assertEqual(inner.search.call_count, 2)

    def test_a_connection_a_running_daemon_dropped_is_not_retried(self):
        inner = unittest.mock.Mock()
        inner.upsert.side_effect = self.dropped()
        with patch.object(runner, 'ensure_running') as start, patch.object(runner, 'is_running', return_value=True):
            with self.assertRaisesRegex(Exception, 'reset by peer'):
                runner.Restarting(inner).upsert('memories', points=[])
        start.assert_not_called()
        self.assertEqual(inner.upsert.call_count, 1)

    def test_a_full_disk_is_named_with_its_free_space_and_not_retried(self):
        from qdrant_client.http.exceptions import UnexpectedResponse
        inner = unittest.mock.Mock()
        inner.upsert.side_effect = UnexpectedResponse(
            500, 'Internal Server Error',
            b'{"status":{"error":"Service internal error: No space left on device: '
            b'WAL buffer size exceeds available disk space"}}', {})
        with patch.object(runner, 'ensure_running') as start:
            with self.assertRaises(runner.DiskFullError) as raised:
                runner.Restarting(inner).upsert('memories', points=[])
        start.assert_not_called()
        self.assertEqual(inner.upsert.call_count, 1)
        message = str(raised.exception)
        self.assertIn(str(self.data), message)
        self.assertRegex(message, r'\d+(\.\d+)? [KMG]iB free')
        self.assertIn('No space left on device', str(raised.exception.__cause__))

    def test_other_failures_are_not_retried(self):
        from qdrant_client.http.exceptions import UnexpectedResponse
        for error in (UnexpectedResponse(401, 'Unauthorized', b'', {}), ValueError('bad filter')):
            inner = unittest.mock.Mock()
            inner.search.side_effect = error
            with self.subTest(error=type(error).__name__), patch.object(runner, 'ensure_running') as start:
                with self.assertRaises(type(error)):
                    runner.Restarting(inner).search('memories')
                start.assert_not_called()
                self.assertEqual(inner.search.call_count, 1)

    def test_a_daemon_that_stays_down_reports_why(self):
        inner = unittest.mock.Mock()
        inner.search.side_effect = self.refused()
        with patch.object(runner, 'ensure_running', side_effect=RuntimeError('Qdrant failed to become ready')):
            with self.assertRaisesRegex(RuntimeError, 'failed to become ready'):
                runner.Restarting(inner).search('memories')

    def test_plain_attributes_pass_through(self):
        inner = unittest.mock.Mock(spec=['init_options', 'close'])
        inner.init_options = {'host': '127.0.0.1'}
        self.assertEqual(runner.Restarting(inner).init_options, {'host': '127.0.0.1'})


class NeighborErrorTests(unittest.TestCase):
    def test_a_failing_store_is_reported_rather_than_no_neighbors(self):
        from imprint import cli_viz
        client = unittest.mock.Mock()
        client.retrieve.side_effect = RuntimeError('Qdrant is unreachable')
        with patch.object(cli_viz.vs, '_ensure_collection', return_value=(client, 'memories')), \
                patch.object(cli_viz.vs, 'resolve_point_id', return_value='00000000-0000-0000-0000-000000000001'):
            with self.assertRaisesRegex(RuntimeError, 'unreachable'):
                cli_viz.get_neighbors('abc123')

    def test_get_memory_and_list_sources_report_a_failing_store(self):
        from imprint import cli_viz, vectorstore
        client = unittest.mock.Mock()
        client.retrieve.side_effect = RuntimeError('Qdrant is unreachable')
        client.facet.side_effect = RuntimeError('Qdrant is unreachable')
        with patch.object(vectorstore, '_ensure_collection', return_value=(client, 'memories')):
            with self.assertRaisesRegex(RuntimeError, 'unreachable'):
                cli_viz.get_memory('0123456789abcdef')
            with self.assertRaisesRegex(RuntimeError, 'unreachable'):
                vectorstore.list_sources()
            self.assertEqual(cli_viz.get_memory('not an id!'), {'error': 'not found'})
            client.retrieve.side_effect = None
            client.retrieve.return_value = []
            self.assertEqual(cli_viz.get_memory('0123456789abcdef'), {'error': 'not found'})


class QdrantLogTests(unittest.TestCase):
    """qdrant.log stays bounded (ADR 0204)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name})
        env.start()
        self.addCleanup(env.stop)
        self.log = Path(directory.name) / 'qdrant.log'

    def fill(self, lines):
        self.log.write_bytes(b''.join(b'line %08d of the old log\n' % i for i in range(lines)))

    def test_a_log_past_the_limit_keeps_its_last_lines_and_starts_again(self):
        with patch.object(runner, 'LOG_LIMIT', 4096), patch.object(runner, 'LOG_KEEP', 1000):
            self.fill(1000)
            self.assertTrue(runner._trim_log(running=False))
            kept = self.log.with_name('qdrant.log.1').read_bytes()
            self.assertLessEqual(len(kept), 1000)
            self.assertTrue(kept.startswith(b'line '), kept[:40])
            self.assertTrue(kept.endswith(b'line 00000999 of the old log\n'))
            self.assertEqual(self.log.stat().st_size, 0)
            self.fill(10)
            self.assertFalse(runner._trim_log(running=False))  # under the limit
            self.assertEqual(self.log.stat().st_size, 10 * 29)

    def test_a_running_daemon_appending_continues_at_the_new_end(self):
        with patch.object(runner, 'LOG_LIMIT', 4096), patch.object(runner, 'LOG_KEEP', 1000), \
                patch.object(runner.sys, 'platform', 'linux'):
            self.fill(1000)
            with open(self.log, 'ab', buffering=0) as daemon:
                if os.name == 'nt':
                    self.skipTest('Windows keeps a handle position of its own')
                self.assertTrue(runner._trim_log(running=True))
                daemon.write(b'after the trim\n')
            self.assertEqual(self.log.read_bytes(), b'after the trim\n')

    def test_on_windows_a_running_daemon_s_log_waits_for_the_next_start(self):
        with patch.object(runner, 'LOG_LIMIT', 4096), patch.object(runner.sys, 'platform', 'win32'):
            self.fill(1000)
            self.assertFalse(runner._trim_log(running=True))
            self.assertEqual(self.log.stat().st_size, 29000)
            self.assertTrue(runner._trim_log(running=False))

    def test_starting_trims_and_connecting_trims_a_managed_daemon_s_log(self):
        with patch.object(runner, '_trim_log') as trim, patch.object(runner, 'QDRANT_HOST', '127.0.0.1'), \
                patch.object(runner, 'is_running', return_value=True):
            with patch.object(runner, 'DISABLE_SPAWN', False):
                runner.ensure_running()
            trim.assert_called_once_with(running=True)
            with patch.object(runner, 'DISABLE_SPAWN', True):
                runner.ensure_running()  # someone else's server: its log is theirs
            trim.assert_called_once()
            with spawning() as spawn:
                runner._spawn(Path('qdrant'))
                spawn.call_args.kwargs['stdout'].close()
            trim.assert_called_with(running=False)


class LockHolderTests(unittest.TestCase):
    """A process waiting for one of Qdrant's locks (start, key, collections)
    names a holder that is stopped instead of waiting out the timeout behind
    it; it waits for one that is working (docs/evaluation/reliability.md)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        environment = patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name})
        environment.start()
        self.addCleanup(environment.stop)

    def holder(self, then):
        """A process that takes the start lock, says so, then runs ``then``."""
        code = ('import os, signal, sys, time\n'
                'from imprint import qdrant_runner\n'
                'with qdrant_runner._exclusive("qdrant-start.lock", "start Qdrant"):\n'
                '    print("holding", flush=True)\n'
                f'    {then}\n')
        root = str(Path(runner.__file__).parents[1])
        process = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True,
                                   env={**os.environ, 'PYTHONPATH': root})
        self.addCleanup(lambda: process.stdout.close())
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.assertEqual(process.stdout.readline().strip(), 'holding')
        return process

    @unittest.skipIf(sys.platform == 'win32', 'job-control stops are POSIX')
    def test_a_waiter_names_a_stopped_holder_at_once(self):
        stopped = self.holder('os.kill(os.getpid(), signal.SIGSTOP); time.sleep(60)')
        started = time.monotonic()
        with self.assertRaises(runner.LockHolderStopped) as raised:
            with runner._exclusive('qdrant-start.lock', 'start Qdrant', timeout=60):
                self.fail('the stopped holder still holds the lock')
        self.assertLess(time.monotonic() - started, 10)
        message = str(raised.exception)
        self.assertIn(f'Istaryo process {stopped.pid} holds the lock to start Qdrant but is stopped', message)
        self.assertIn(f'kill -CONT {stopped.pid}', message)
        self.assertIsInstance(raised.exception, TimeoutError)

    def test_a_waiter_waits_for_a_holder_that_is_working(self):
        self.holder('time.sleep(2.5)')
        started = time.monotonic()
        with runner._exclusive('qdrant-start.lock', 'start Qdrant', timeout=30):
            self.assertGreater(time.monotonic() - started, 1.5, 'taken while its holder still held it')
            self.assertIn(f'"pid": {os.getpid()}', (self.data / 'qdrant-start.lock').read_text())
        self.assertEqual((self.data / 'qdrant-start.lock').read_text(), '', 'a released lock names no holder')

    def test_a_thread_of_the_holding_process_is_never_taken_for_a_stopped_holder(self):
        with patch.object(runner.processes, 'stopped', return_value=True) as stopped:
            with runner._exclusive('qdrant-start.lock', 'start Qdrant'):
                with self.assertRaises(TimeoutError) as raised:
                    with runner._exclusive('qdrant-start.lock', 'start Qdrant', timeout=2.5):
                        pass
        self.assertNotIsInstance(raised.exception, runner.LockHolderStopped)
        stopped.assert_not_called()
