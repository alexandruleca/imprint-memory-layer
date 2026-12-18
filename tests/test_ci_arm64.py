"""Exercise the nightly's Python step against a small release checkout."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_ci_concurrency import ROOT, _workflow, evaluate, resolve


class Arm64NightlyTests(unittest.TestCase):
    def setUp(self):
        self.jobs = _workflow('arm64-release.yml')['jobs']
        self.test_job = self.jobs['test']

    def test_both_runners_and_the_archive_smoke_gate_attachment(self):
        job = self.test_job
        runners = {entry['arch']: resolve(job['runs-on'], {'matrix': entry})
                   for entry in job['strategy']['matrix']['include']}
        self.assertEqual(runners, {'arm64': ['imprint-arm64'], 'x64': ['self-hosted', 'linux', 'x64']})
        checkout = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@'))
        self.assertEqual(resolve(checkout['with']['ref'], {'inputs': {'tag': 'v1.2.3'}}), 'v1.2.3')
        arm_steps = [step.get('run', '') for step in job['steps']
                     if 'run' in step and evaluate(step.get('if', 'true'), {'matrix': {'arch': 'arm64'}})]
        for command in ('go vet ./...', 'go test ./...'):
            self.assertTrue(any(command in script for script in arm_steps), command)
        self.assertEqual(self.jobs['smoke']['runs-on'], ['imprint-arm64'])
        self.assertEqual(self.jobs['smoke']['needs'], 'build')
        self.assertCountEqual(self.jobs['attach']['needs'], ['test', 'smoke'])
        self.assertNotIn('if', self.jobs['attach'])
        self.assertNotIn('continue-on-error', job)

    @unittest.skipUnless(sys.platform == 'linux', 'the nightly runs bash on Linux')
    def test_only_native_runs_wall_clock_tests_and_either_suite_can_fail(self):
        step = next(s for s in self.test_job['steps'] if s.get('name') == 'Python tests')
        self.assertNotIn('continue-on-error', step)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'python').symlink_to(sys.executable)
            (root / 'tests').mkdir()
            (root / 'scripts').mkdir()
            runner = root / 'scripts' / 'run-tests.py'
            shutil.copyfile(ROOT / 'scripts' / runner.name, runner)
            for name in ('audio_ingestion', 'downloads', 'llama_runtime', 'ocr_runtime', 'onnx_runtime',
                         'release_validation', 'live_link'):
                (root / 'tests' / f'test_{name}.py').write_text(
                    'import os, unittest\n'
                    'class Checks(unittest.TestCase):\n'
                    '    def test_check(self):\n'
                    '        self.assertNotEqual(__name__, os.environ["FAIL_MODULE"])\n', encoding='utf-8')

            def check(arch, fail, *, passes=False):
                env = {k: resolve(v, {'matrix': {'arch': arch}}) for k, v in step.get('env', {}).items()}
                env.update(PATH=f'{root}{os.pathsep}{os.environ["PATH"]}', FAIL_MODULE=fail)
                result = subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']], cwd=root,
                                        env={**os.environ, **env}, text=True, capture_output=True)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0 if passes else 1, output)
                if not passes:
                    self.assertIn(f'FAIL: test_check ({fail}.Checks.test_check)', output)

            check('arm64', 'test_live_link', passes=True)
            check('arm64', 'test_llama_runtime')
            check('x64', 'test_live_link')
            shutil.copyfile(root / 'tests/test_live_link.py', root / 'tests/test_install_commands.py')
            check('arm64', 'test_install_commands')
            runner.unlink()  # A release before the parallel test runner.
            check('arm64', 'test_release_validation')
            check('x64', 'test_live_link')
