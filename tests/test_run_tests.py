"""scripts/run-tests.py: the suite in parallel workers (ADR 0333)."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts' / 'run-tests.py'
spec = importlib.util.spec_from_file_location('run_tests', SCRIPT)
run_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_tests)


class PackTests(unittest.TestCase):
    def test_every_module_goes_to_one_worker_and_the_loads_even_out(self):
        durations = {'test_a': 60, 'test_b': 50, 'test_c': 40, 'test_d': 30, 'test_e': 20, 'test_f': 10}
        groups = run_tests.pack(sorted(durations), durations, 3)
        self.assertEqual(sorted(m for group in groups for m in group), sorted(durations))
        self.assertEqual(sorted(sum(durations[m] for m in group) for group in groups), [70, 70, 70])
        self.assertTrue(all(group == sorted(group) for group in groups))

    def test_a_module_without_a_recorded_duration_counts_as_the_median_one(self):
        groups = run_tests.pack(['test_new', 'test_slow', 'test_mid', 'test_fast'],
                                {'test_slow': 90, 'test_mid': 10, 'test_fast': 2}, 2)
        self.assertIn(['test_slow'], groups)
        self.assertIn(['test_fast', 'test_mid', 'test_new'], groups)

    def test_never_more_workers_than_modules(self):
        self.assertEqual(run_tests.pack(['test_only'], {}, 8), [['test_only']])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.start = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def module(self, name: str, body: str) -> None:
        (self.start / f'{name}.py').write_text('import unittest\n\n\nclass Case(unittest.TestCase):\n'
                                               + textwrap.indent(textwrap.dedent(body), '    '), encoding='utf-8')

    def run_suite(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), '--start-dir', str(self.start), *args],
                              capture_output=True, encoding='utf-8', errors='replace', timeout=120,
                              env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})

    def test_a_failing_module_fails_the_run_and_its_worker_shows_why(self):
        self.module('test_good', 'def test_fine(self):\n    pass\n')
        self.module('test_bad', "def test_broken(self):\n    self.assertEqual(1, 2, 'the broken one')\n")
        done = self.run_suite('-j', '2')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('the broken one', done.stdout)
        self.assertIn('Ran 2 tests in 2 workers', done.stdout)
        self.assertIn('failures=1', done.stdout)

    def test_passing_modules_pass_the_run(self):
        # A worker imports the repository's packages, as `python -m unittest` run from it does.
        self.module('test_one', 'def test_fine(self):\n    import imprint\n')
        self.module('test_two', "@unittest.skip('later')\ndef test_skipped(self):\n    pass\n")
        done = self.run_suite('-j', '2', '-v')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('test_fine', done.stdout)
        self.assertIn('skipped=1', done.stdout)

    def test_output_the_console_cannot_show_is_escaped_not_fatal(self):
        # On Windows the console was cp1252 and a worker's output crashed the runner (2026-12-02).
        self.module('test_arrows', "def test_prints(self):\n    print('learn: reading \u2192 1/1 \u00b7 done')\n")
        done = subprocess.run([sys.executable, str(SCRIPT), '--start-dir', str(self.start), '-v'], capture_output=True,
                              timeout=120, env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(b'learn: reading \\u2192 1/1 \\xb7 done', done.stdout)

    def test_a_hung_worker_prints_its_stacks_and_fails(self):
        self.module('test_hangs', 'def test_waits(self):\n    import time\n    time.sleep(60)\n')
        done = self.run_suite('--timeout', '2')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('Timeout', done.stdout)
        self.assertIn('test_waits', done.stdout)
        self.assertIn('ended before its report', done.stdout)


if __name__ == '__main__':
    unittest.main()
