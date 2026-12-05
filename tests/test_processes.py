import os
import subprocess
import sys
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
