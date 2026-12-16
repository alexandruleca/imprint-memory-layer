"""Exercise CI's installer gate without contacting GitHub or starting an installer."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_ci_concurrency import _workflow, evaluate, pull_request, push, dispatch


class InstallerJobsTests(unittest.TestCase):
    def setUp(self):
        self.jobs = _workflow('ci.yml')['jobs']
        self.paths = next(s for s in self.jobs['workflows']['steps'] if s.get('id') == 'paths')

    def test_only_a_push_with_an_installer_change_uses_native_runners(self):
        for os_name, runner in [('windows', 'imprint-windows'), ('macos', 'imprint-apple-silicon')]:
            job = self.jobs['installer-' + os_name]
            self.assertIn(runner, job['runs-on'])
            self.assertEqual(job['needs'], 'workflows')
            for event in [push('dev'), push('main'), pull_request('feature'), dispatch('dev')]:
                trusted = event['github']['event_name'] == 'push'
                self.assertEqual(evaluate(self.paths['if'], event), trusted)
                for changed in ['true', 'false', '']:
                    context = dict(event, needs={'workflows': {'outputs': {'installers': changed}}})
                    self.assertEqual(evaluate(job['if'], context), trusted and changed == 'true')

    @unittest.skipUnless(sys.platform == 'linux', 'the change check runs in bash on Linux')
    def test_filter_compares_the_entire_push_and_not_just_the_last_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')

            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, env=env).decode().strip()

            def commit(path):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('change', encoding='utf-8')
                git('add', path)
                git('-c', 'user.name=CI', '-c', 'user.email=ci@example.org', 'commit', '-qm', path)
                return git('rev-parse', 'HEAD')

            def check(before, expected):
                output = root / 'output'
                output.write_bytes(b'')
                subprocess.run(['bash', '-ec', self.paths['run']], cwd=root, check=True,
                               env=dict(env, BEFORE=before, GITHUB_OUTPUT=str(output)), capture_output=True)
                self.assertEqual(output.read_text(encoding='utf-8').strip(), 'installers=' + expected)

            git('init', '-q')
            git('remote', 'add', 'origin', str(root))
            before = commit('README.md')
            installer = commit('installers/windows/imprint.iss')
            unrelated = commit('docs/installers.md')
            check(before, 'true')
            check(installer, 'false')
            commit('.github/workflows/build-release.yml')
            check(unrelated, 'true')
            check('0' * 40, 'true')
