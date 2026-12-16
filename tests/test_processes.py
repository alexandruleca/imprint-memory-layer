import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from imprint import processes
from imprint.processes import is_alive
from emulation import slack


class ProcessTests(unittest.TestCase):
    def test_probe_never_terminates_live_process(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        try:
            for _ in range(3):
                self.assertTrue(is_alive(child.pid))
                self.assertIsNone(child.poll())
        finally:
            child.terminate()
            child.wait(timeout=slack(10))
        self.assertFalse(is_alive(child.pid))

    def test_current_and_invalid_pid(self):
        self.assertTrue(is_alive(os.getpid()))
        for pid in (None, 0, -1):
            self.assertFalse(is_alive(pid))

    def test_ancestors_are_the_processes_above_the_nearest_first(self):
        """Grok's lease names the worker above Istaryo's server (ADR 0467)."""
        ask = 'import json, sys; sys.path.insert(0, sys.argv[1]); from imprint.processes import ancestors; print(json.dumps(ancestors()))'
        relay = 'import subprocess, sys; print(subprocess.run([sys.executable, *sys.argv[1:]], capture_output=True, text=True, check=True).stdout)'
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        child = subprocess.Popen([sys.executable, '-c', relay, '-c', ask, root], stdout=subprocess.PIPE, text=True,
                                 env={k: v for k, v in os.environ.items() if not k.startswith('IMPRINT_CLIENT_')})
        found = json.loads(child.communicate(timeout=slack(60))[0])
        # A virtual environment's python on Windows starts the real one, so there may be a process between.
        self.assertIn(child.pid, found)
        self.assertIn(os.getpid(), found)
        self.assertLess(found.index(child.pid), found.index(os.getpid()))
        self.assertLessEqual(len(found), 6)

    def test_ancestors_of_a_wsl_session_are_read_in_its_distribution(self):
        with tempfile.TemporaryDirectory() as proc:
            for pid, parent in ((900, 800), (800, 70), (70, 1)):
                os.mkdir(os.path.join(proc, str(pid)))
                with open(os.path.join(proc, str(pid), 'stat'), 'w', encoding='utf-8') as file:
                    file.write(f'{pid} (a (b) c) S {parent} 1 1 0')
            with patch.dict(os.environ, {'IMPRINT_CLIENT_PROC': proc, 'IMPRINT_CLIENT_PID': '900'}):
                self.assertEqual(processes.ancestors(), [900, 800, 70])
            with patch.dict(os.environ, {'IMPRINT_CLIENT_PROC': proc, 'IMPRINT_CLIENT_PID': '901'}):
                self.assertEqual(processes.ancestors(), [901])


def fake_ps(calls):
    """A BSD ps whose lstart follows the caller's locale and time zone."""
    def run(argv, env=None, **options):
        calls.append(env)
        env = env if env is not None else os.environ
        if env.get('LC_ALL') == 'C' and env.get('TZ') == 'UTC0':
            text = 'Thu Dec  5 09:00:00 2026'
        elif env.get('TZ') == 'America/New_York':
            text = 'Thu Dec  5 04:00:00 2026'  # en_US in New York
        else:
            text = 'Do  5 Dez 10:00:00 2026'  # de_DE in Europe/Berlin
        return subprocess.CompletedProcess(argv, 0, stdout=text + '\n', stderr='')
    return run


@patch.object(processes.sys, 'platform', 'darwin')
@patch.object(processes, 'is_alive', return_value=True)
class PsIdentityTests(unittest.TestCase):
    def test_ps_reads_the_start_in_one_locale_and_time_zone(self, _alive):
        calls = []
        with patch('subprocess.run', side_effect=fake_ps(calls)), \
                patch.dict(os.environ, {'LANG': 'de_DE.UTF-8', 'TZ': 'Europe/Berlin'}):
            identity = processes.started(4242)
        self.assertEqual(identity, 'darwin:Thu Dec  5 09:00:00 2026')
        self.assertEqual((calls[0]['LC_ALL'], calls[0]['TZ']), ('C', 'UTC0'))
        self.assertEqual(calls[0]['LANG'], 'de_DE.UTF-8')  # The rest of the environment is kept.

    def test_a_process_with_another_locale_finds_the_same_process(self, _alive):
        with patch('subprocess.run', side_effect=fake_ps([])):
            with patch.dict(os.environ, {'LANG': 'de_DE.UTF-8', 'TZ': 'Europe/Berlin'}):
                identity = processes.started(4242)
            with patch.dict(os.environ, {'LANG': 'en_US.UTF-8', 'TZ': 'America/New_York'}):
                self.assertTrue(processes.same(4242, identity))

    def test_an_identity_an_earlier_release_recorded_still_matches(self, _alive):
        with patch('subprocess.run', side_effect=fake_ps([])):
            self.assertTrue(processes.same(4242, 'darwin:Do  5 Dez 10:00:00 2026'))
            self.assertFalse(processes.same(4242, 'darwin:Fri Dec  6 09:00:00 2026'))
            self.assertFalse(processes.same(4242, None))


@patch.object(processes.sys, 'platform', 'linux')
class ProcIdentityTests(unittest.TestCase):
    def test_linux_never_asks_ps(self):
        with patch.object(processes, '_ps_start') as ps:
            self.assertFalse(processes.same(os.getpid(), 'linux:0'))
        ps.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', "Windows' console interrupt")
    def test_another_platform_s_name_never_sends_windows_a_console_interrupt(self):
        with patch.object(processes.os, 'kill') as kill:
            self.assertTrue(processes.is_alive(os.getpid()))
        kill.assert_not_called()


@unittest.skipIf(sys.platform == 'win32', 'job-control stops are POSIX')
class StoppedTests(unittest.TestCase):
    """processes.stopped: a process suspended by Ctrl-Z (SIGSTOP), which
    holds its locks and does nothing until it is resumed."""

    def wait_for(self, pid, state):
        deadline = time.monotonic() + slack(5)
        while processes.stopped(pid) != state and time.monotonic() < deadline:
            time.sleep(.02)
        return processes.stopped(pid)

    def test_a_stopped_process_is_stopped_until_it_is_resumed(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; print("up", flush=True); time.sleep(60)'],
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        # Stopped once it runs Python, past any launcher that starts it.
        self.assertEqual(child.stdout.readline().strip(), 'up')
        self.assertFalse(processes.stopped(child.pid))
        os.kill(child.pid, signal.SIGSTOP)
        self.assertTrue(self.wait_for(child.pid, True), f'child exit status {child.poll()}')
        os.kill(child.pid, signal.SIGCONT)
        self.assertFalse(self.wait_for(child.pid, False))

    def test_no_process_is_not_stopped(self):
        child = subprocess.Popen([sys.executable, '-c', 'pass'])
        child.wait()
        for pid in (None, 0, -1, child.pid):
            self.assertFalse(processes.stopped(pid))

    def test_without_proc_ps_gives_the_state(self):
        for stat, expected in (('T+\n', True), ('T\n', True), ('S+\n', False), ('t\n', False), ('', False)):
            reply = subprocess.CompletedProcess(['ps'], 0 if stat else 1, stdout=stat, stderr='')
            with patch.object(processes.sys, 'platform', 'darwin'), \
                    patch('subprocess.run', return_value=reply) as run:
                self.assertIs(processes.stopped(4242), expected, stat)
            self.assertEqual(run.call_args.args[0], ['ps', '-o', 'stat=', '-p', '4242'])
