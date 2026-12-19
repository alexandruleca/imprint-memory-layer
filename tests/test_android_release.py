"""The Android app's release version, the checks on its signed APK, and how
build-release.yml and android-apk.yml wire them (ADRs 0514, 0515)."""
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

from test_ci_concurrency import _triggers, _workflow, evaluate, resolve

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('android_release', ROOT / 'scripts' / 'android_release.py')
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

EXPECTED = 'ac7ee730f2ec5bebe7181d6095efcde40850a125e91bd713d601aa87059d1dd1'
OTHER = '19f4be235745b41c761f20c59e8f2018453d1afebd90a982830f573c974445f9'


def verify_output(*digests: str, v2: bool = True, v3: bool = True) -> str:
    """What `apksigner verify --verbose --print-certs` prints for a verified APK."""
    lines = ['Verifies',
             'Verified using v1 scheme (JAR signing): false',
             f'Verified using v2 scheme (APK Signature Scheme v2): {str(v2).lower()}',
             f'Verified using v3 scheme (APK Signature Scheme v3): {str(v3).lower()}',
             'Verified using v3.1 scheme (APK Signature Scheme v3.1): false',
             'Verified using v4 scheme (APK Signature Scheme v4): false',
             'Verified for SourceStamp: false',
             f'Number of signers: {len(digests)}']
    for number, digest in enumerate(digests, 1):
        lines += [f'Signer #{number} certificate DN: CN=Istaryo',
                  f'Signer #{number} certificate SHA-256 digest: {digest}',
                  f'Signer #{number} certificate SHA-1 digest: {digest[:40]}',
                  f'Signer #{number} key algorithm: RSA']
    return '\n'.join(lines) + '\n'


def badging_output(name: str = '0.81.0-dev.3', code: int = 8100003, package: str = 'com.istaryo.satellite',
                   min_sdk: int = 30) -> str:
    return (f"package: name='{package}' versionCode='{code}' versionName='{name}' "
            "platformBuildVersionName='16' platformBuildVersionCode='36' compileSdkVersion='36'\n"
            f"minSdkVersion:'{min_sdk}'\ntargetSdkVersion:'36'\n")


class VersionCodeTests(unittest.TestCase):
    def test_a_dev_build_sorts_below_the_stable_release_of_its_version(self):
        self.assertEqual(release.version_code('v0.81.0-dev.3'), ('0.81.0-dev.3', 8_100_003))
        self.assertEqual(release.version_code('v0.81.0'), ('0.81.0', 8_100_099))
        order = ['v0.80.9', 'v0.81.0-dev.1', 'v0.81.0-dev.2', 'v0.81.0-dev.98', 'v0.81.0',
                 'v0.81.1-dev.1', 'v0.81.1', 'v0.82.0-dev.1', 'v1.0.0-dev.1', 'v1.0.0']
        codes = [release.version_code(version)[1] for version in order]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(len(set(codes)), len(codes))

    def test_the_largest_version_fits_google_plays_limit(self):
        self.assertEqual(release.version_code('v20.999.999')[1], 2_099_999_999)
        with self.assertRaisesRegex(ValueError, 'Google Play'):
            release.version_code('v21.0.0-dev.1')

    def test_a_version_it_cannot_encode_fails(self):
        for version in ('v0.0.0-test', '0.81.0', 'v0.81', 'v0.81.0-dev', 'v0.81.0-dev.0', 'v0.81.0-rc.1',
                        'v0.81.0-dev.03', 'v01.2.3', ' v0.81.0', ''):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'not a release version'):
                release.version_code(version)
        with self.assertRaisesRegex(ValueError, 'dev builds 1 to 98'):
            release.version_code('v0.81.0-dev.99')
        for version in ('v0.1000.0', 'v0.1.1000'):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'up to 999'):
                release.version_code(version)

    def test_the_command_prints_lines_for_github_output(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(release.main(['version', 'v0.81.0-dev.3']), 0)
        self.assertEqual(out.getvalue(), 'name=0.81.0-dev.3\ncode=8100003\n')
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(release.main(['version', 'v0.0.0-test']), 1)
        self.assertEqual(out.getvalue(), '', 'an error must not reach $GITHUB_OUTPUT')
        self.assertTrue(err.getvalue().startswith('::error::'))


class CheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.apk = Path(folder.name) / 'istaryo-android-arm64.apk'
        self.apk.write_bytes(b'\0' * 1024)

    def problems(self, verify=None, badging=None, version='v0.81.0-dev.3', max_bytes=release.MAX_BYTES):
        return release.check(self.apk, version, verify or verify_output(EXPECTED), badging or badging_output(),
                             EXPECTED, max_bytes=max_bytes)

    def test_the_expected_signer_version_and_size_pass(self):
        self.assertEqual(self.problems(), [])

    def test_another_certificate_fails(self):
        problems = self.problems(verify=verify_output(OTHER))
        self.assertEqual(len(problems), 1)
        self.assertIn(OTHER, problems[0])

    def test_two_signers_fail_even_when_one_is_expected(self):
        self.assertTrue(self.problems(verify=verify_output(EXPECTED, OTHER)))

    def test_scheme_v3_must_be_there(self):
        self.assertIn('the APK is not signed with scheme v3', self.problems(verify=verify_output(EXPECTED, v3=False)))

    def test_v2_is_required_only_below_android_9(self):
        # apksigner reports v2 only for an APK that installs below API 28, where v3 is not read.
        self.assertEqual(self.problems(verify=verify_output(EXPECTED, v2=False)), [])
        self.assertIn('the APK is not signed with scheme v2',
                      self.problems(verify=verify_output(EXPECTED, v2=False), badging=badging_output(min_sdk=27)))
        self.assertEqual(self.problems(badging=badging_output(min_sdk=27)), [])

    def test_badging_without_a_minimum_fails(self):
        with self.assertRaises(ValueError):
            self.problems(badging=badging_output().replace("minSdkVersion:'30'\n", ''))

    def test_an_apk_that_did_not_verify_fails(self):
        self.assertEqual(self.problems(verify='DOES NOT VERIFY\nERROR: missing signature\n'),
                         ['apksigner did not verify the APK'])

    def test_the_version_must_be_the_releases(self):
        self.assertTrue(self.problems(version='v0.81.0'))
        self.assertTrue(self.problems(badging=badging_output(name='0.0.0-local', code=1)))
        self.assertTrue(self.problems(badging=badging_output(package='com.example')))

    def test_an_apk_over_the_budget_fails(self):
        self.assertEqual(release.MAX_BYTES, 40 * 1024 * 1024)
        self.assertEqual(self.problems(max_bytes=1024), [])
        self.assertIn('over the 1,023 byte budget', self.problems(max_bytes=1023)[0])

    def test_fingerprints_are_read_with_or_without_colons_and_comments(self):
        colons = ':'.join(EXPECTED[i:i + 2] for i in range(0, 64, 2)).upper()
        self.assertEqual(release.fingerprint(f'# the release key\n{colons}\n'), EXPECTED)
        self.assertEqual(release.fingerprint(EXPECTED + '\n'), EXPECTED)
        for text in ('', EXPECTED[:-2], f'{EXPECTED}\n{OTHER}\n', 'SHA256: ' + colons):
            with self.subTest(text=text), self.assertRaises(ValueError):
                release.fingerprint(text)

    def test_the_committed_release_certificate_is_one_fingerprint(self):
        text = (ROOT / 'android' / 'release-signing-cert.sha256').read_text(encoding='utf-8')
        self.assertRegex(release.fingerprint(text), r'^[0-9a-f]{64}$')


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.build = _workflow('build-release.yml')['jobs']
        self.android = _workflow('android-apk.yml')

    def test_build_release_signs_with_the_release_key_only_when_publishing(self):
        job = self.build['android']
        self.assertEqual(job['uses'], './.github/workflows/android-apk.yml')
        self.assertEqual(job['needs'], 'branch-policy')
        for inputs, publishing in (({'version': 'v1.2.3', 'prerelease': False, 'publish': True}, True),
                                   ({'version': 'v1.2.3-dev.1', 'prerelease': True, 'publish': True}, True),
                                   ({'version': 'v1.2.3', 'publish': False}, False),
                                   ({'version': 'v0.0.0-dev.1'}, False)):  # a manual build-only run
            context = {'inputs': inputs, 'secrets': {name: 'secret' for name in job['secrets']}}
            with self.subTest(inputs=inputs):
                self.assertIs(resolve(job['with']['release-signing'], context), publishing)
                for value in job['secrets'].values():
                    self.assertEqual(resolve(value, context), 'secret' if publishing else '')
        self.assertEqual(set(job['secrets']), {'ANDROID_KEYSTORE_B64', 'ANDROID_KEYSTORE_PASSWORD',
                                               'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD'})

    def test_a_manual_build_only_run_has_a_version_the_apk_can_take(self):
        default = _triggers(_workflow('build-release.yml'))['workflow_dispatch']['inputs']['version']['default']
        release.version_code(default)
        default = _triggers(self.android)['workflow_dispatch']['inputs']['version']['default']
        release.version_code(default)

    def test_publish_requires_the_release_apk_and_checksums_it(self):
        publish = self.build['publish']
        self.assertIn('android', publish['needs'])
        downloads = [step['with'].get('name') for step in publish['steps']
                     if step.get('uses', '').startswith('actions/download-artifact@')]
        self.assertIn('android-apk', downloads)
        self.assertNotIn('android-apk-test', downloads)
        check = next(step['run'] for step in publish['steps']
                     if step.get('name') == 'Check complete asset set and checksum every deliverable')
        assets = check.split('for asset in', 1)[1].split('; do', 1)[0].replace('\\', ' ').split()
        self.assertIn('istaryo-android-arm64.apk', assets)
        checksummed = re.search(r'^\s*sha256sum (.*) > SHA256SUMS$', check, re.M)[1].split()
        self.assertIn('*.apk', checksummed)

    def test_a_manual_test_build_runs_no_step_that_reads_a_signing_secret(self):
        triggers = _triggers(self.android)
        self.assertNotIn('release-signing', triggers['workflow_dispatch']['inputs'])
        steps = self.android['jobs']['apk']['steps']
        readers = [step for step in steps if 'secrets.' in str(step)]
        self.assertEqual([step.get('name') for step in readers], ['Release key'])
        manual = {'inputs': {'version': 'v0.0.0-dev.1'}, 'steps': {}}
        called = {'inputs': {'version': 'v0.0.0-dev.1', 'release-signing': False}, 'steps': {}}
        for context in (manual, called):
            for step in readers:
                self.assertFalse(evaluate(step['if'], context))

    def test_only_a_release_signed_apk_is_uploaded_under_the_release_name(self):
        steps = self.android['jobs']['apk']['steps']
        uploads = {step['with']['name']: step for step in steps if step.get('uses', '').startswith('actions/upload-artifact@')}
        self.assertEqual(set(uploads), {'android-apk', 'android-apk-test'})
        self.assertEqual(uploads['android-apk']['with']['path'], 'build/android/istaryo-android-arm64.apk')
        self.assertEqual(uploads['android-apk-test']['with']['path'], 'build/android/istaryo-android-arm64-test.apk')

        def uploaded(inputs, ready):
            context = {'inputs': inputs, 'steps': {'release-key': {'outputs': {'ready': ready}}}}
            return {name for name, step in uploads.items() if evaluate(resolve_if(step['if']), context)}

        self.assertEqual(uploaded({'release-signing': True}, 'true'), {'android-apk'})
        self.assertEqual(uploaded({'release-signing': True}, 'false'), set(), 'no secrets: publish must find nothing')
        self.assertEqual(uploaded({'release-signing': False}, ''), {'android-apk-test'})
        self.assertEqual(uploaded({}, ''), {'android-apk-test'})

    def test_the_key_is_removed_whatever_happens(self):
        steps = self.android['jobs']['apk']['steps']
        cleanup = next(step for step in steps if step.get('name') == 'Remove the decoded release key')
        self.assertEqual(cleanup['if'], 'always()')
        self.assertIs(steps[-1], cleanup)

    def test_the_image_is_pinned_by_digest(self):
        self.assertRegex(self.android['env']['ANDROID_IMAGE'], r'^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$')

    def test_the_build_container_gets_a_checkout_without_a_token(self):
        checkout = self.android['jobs']['apk']['steps'][0]
        self.assertTrue(checkout['uses'].startswith('actions/checkout@'))
        self.assertIs(checkout['with']['persist-credentials'], False)

    def test_the_signing_container_has_no_network(self):
        steps = self.android['jobs']['apk']['steps']
        sign = next(step for step in steps if step.get('name') == 'Sign and verify the APK without network')
        self.assertIn('docker create --network none', sign['run'])


def resolve_if(condition: str) -> str:
    """A step's `if`, without the `${{ }}` GitHub lets it leave out."""
    match = re.fullmatch(r'\$\{\{(.*)\}\}', condition.strip())
    return match[1] if match else condition


if __name__ == '__main__':
    unittest.main()
