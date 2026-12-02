"""A hosted session runs inside Cursor's own sandbox helper (ADR 0321): the
policy it gets, the command line that starts it, the check at each start,
and a session started under a stand-in helper beside the binary."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import hosted
from imprint.dispatch import runners
from imprint.hosted import clients, confine

from test_hosted_sessions import HostedCase

# Stands in for cursorsandbox: logs the policy it got, deletes the file as the
# real one does, then runs the command. In denial mode it directs only the
# sandboxed canary write to a directory, where opening it for writing fails.
FAKE_HELPER = """#!/bin/sh
log="$(dirname "$0")/helper.log"
[ "$1" = --policy ] || exit 64
cat "$2" >> "$log"; echo >> "$log"; rm -f "$2"; shift 2
if [ "$1" = --preflight-only ]; then [ -n "$FAKE_PREFLIGHT_FAILS" ] && { echo "Landlock is not supported" >&2; exit 2; }; exit 0; fi
[ "$1" = -- ] && shift
if [ -n "$FAKE_DENY_CANARY" ] && [ "$1" = /bin/sh ] && [ "$2" = -c ]; then
    set -- "$1" "$2" "$3" "$4" "$5" "$(dirname "$0")"
fi
exec "$@"
"""


class PolicyTests(unittest.TestCase):
    def test_the_policy_writes_in_the_project_tmp_and_cursors_folders_with_its_steering_files_read_only(self):
        policy = json.loads(confine.policy('/home/p/shop', '/home/p', '/home/p/.config/cursor'))
        self.assertEqual(policy, {'sandbox': {
            'type': 'workspace_readwrite', 'cwd': '/home/p/shop', 'networkAccess': True,
            'additionalReadwritePaths': ['/home/p/.cursor', '/home/p/.config/cursor'],
            'additionalReadonlyPaths': {'/home/p/.cursor': ['mcp.json', 'hooks.json', 'rules', 'skills', 'agents',
                                                           'commands', 'imprint-wsl']}}})

    def test_the_sign_in_folder_follows_xdg_config_home_natively_only(self):
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': '/home/p/conf'}):
            self.assertEqual(confine._sign_in('/home/p', None), '/home/p/conf/cursor')
            self.assertEqual(confine._sign_in('/home/p', 'Ubuntu'), '/home/p/.config/cursor')
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': ''}):
            self.assertEqual(confine._sign_in('/home/p', None), '/home/p/.config/cursor')


class CommandLineTests(unittest.TestCase):
    def test_a_confined_session_runs_its_checked_command_under_the_helper_beside_its_binary(self):
        argv = clients.CURSOR.argv('/opt/cursor/cursor-agent', 'gpt-5')
        confined = confine.Confinement(True, None, '{"sandbox":{}}')
        self.assertEqual(confined.wrap(argv), ['sh', '-c', confine.LAUNCH, '/opt/cursor/cursor-agent', '{"sandbox":{}}',
                                               '/opt/cursor/cursor-agent', '--model', 'gpt-5', 'acp'])
        self.assertIn('/cursorsandbox"', confine.LAUNCH)
        self.assertIn('exec "$helper" --policy "$p" -- "$@"', confine.LAUNCH)
        self.assertEqual(confine.unconfined('why').wrap(argv), argv)

    def test_a_flag_that_switches_approvals_off_is_refused_before_any_wrapping(self):
        with self.assertRaises(ValueError):
            runners.check(['/opt/cursor/cursor-agent', '--force', 'acp'])

    def test_the_notice_says_whether_it_is_confined_and_why_not(self):
        self.assertEqual(confine.Confinement(True, None, '{}').notice(), confine.CONFINED_NOTICE)
        self.assertEqual(confine.unconfined('no Landlock').notice(),
                         'No sandbox (no Landlock): commands outside your allowlist ask you')


class CheckTests(unittest.TestCase):
    def check(self, code, output=''):
        calls = []

        def call(argv, where=None):
            calls.append((argv, where))
            return code, output

        with patch.object(confine, '_home', return_value='/home/p'):
            found = confine.check('/opt/cursor/cursor-agent', '/home/p/shop', 'Ubuntu', call=call)
        return found, calls

    def test_it_is_checked_where_the_session_runs_with_its_own_policy_and_a_canary_in_the_home_folder(self):
        found, [(argv, where)] = self.check(0)
        self.assertEqual(where, 'Ubuntu')
        self.assertEqual(argv[:4], ['sh', '-c', confine.CHECK, '/opt/cursor/cursor-agent'])
        self.assertEqual(json.loads(argv[4])['sandbox']['cwd'], '/home/p/shop')
        self.assertTrue(argv[5].startswith('/home/p/.imprint-hosted-canary-'))
        self.assertEqual((found.confined, found.reason, found.policy), (True, None, argv[4]))

    def test_each_failure_runs_unconfined_with_its_reason(self):
        for code, output, reason in (
                (2, 'Landlock is not supported', "Cursor's sandbox cannot run here (on Linux it needs Landlock; on "
                                                 "macOS, Seatbelt): Landlock is not supported"),
                (3, '', "Cursor's sandbox helper, cursorsandbox, is not beside its binary"),
                (5, 'noise', "Cursor's sandbox let a test write outside the project through"),
                (6, 'Failed to mount', "Cursor's sandbox did not run its test command: Failed to mount"),
                (9, 'odd', "Cursor's sandbox check failed (exit 9): odd")):
            with self.subTest(code=code):
                found, _ = self.check(code, output)
                self.assertEqual((found.confined, found.reason, found.policy), (False, reason, None))

    def test_a_check_that_cannot_run_is_not_confined(self):
        def call(argv, where=None):
            raise RuntimeError('wsl.exe timed out')

        with patch.object(confine, '_home', return_value='/home/p'):
            found = confine.check('/opt/cursor/cursor-agent', '/home/p/shop', None, call=call)
        self.assertEqual(found.reason, "Cursor's sandbox could not be checked: wsl.exe timed out")


@unittest.skipUnless(sys.platform.startswith('linux') and os.geteuid() != 0,
                     'the shell scripts run here; the canary needs a folder its user cannot write')
class ShellTests(unittest.TestCase):
    """The check and launch scripts, run by sh against a stand-in helper."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.binary = self.root / 'cursor-agent'
        self.binary.write_text('#!/bin/sh\necho "agent $*"\n', encoding='utf-8')
        self.binary.chmod(0o755)
        self.home = self.root / 'home'
        self.home.mkdir()

    def helper(self):
        helper = self.root / 'cursorsandbox'
        helper.write_text(FAKE_HELPER, encoding='utf-8')
        helper.chmod(0o755)

    def check(self, *, writable_home=True):
        from imprint.dispatch import clients as dispatch_clients
        self.home.chmod(0o755 if writable_home else 0o555)
        self.addCleanup(self.home.chmod, 0o755)
        with patch.object(confine, '_home', return_value=str(self.home)):
            return confine.check(str(self.binary), str(self.root), None, call=dispatch_clients._call)

    def test_confined_only_when_the_preflight_passes_and_the_canary_is_refused(self):
        self.helper()
        with patch.dict(os.environ, {'FAKE_DENY_CANARY': '1'}):
            found = self.check()
        self.assertTrue(found.confined, found.reason)
        logged = [json.loads(line) for line in (self.root / 'helper.log').read_text().splitlines() if line]
        self.assertEqual(len(logged), 2)   # the preflight, then the canary command
        self.assertTrue(all(p == json.loads(found.policy) for p in logged))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_a_canary_that_was_written_is_removed_and_the_session_is_not_confined(self):
        self.helper()
        found = self.check()
        self.assertEqual(found.reason, "Cursor's sandbox let a test write outside the project through")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_an_unwritable_canary_without_confinement_cannot_verify_the_sandbox(self):
        self.helper()
        found = self.check(writable_home=False)
        self.assertFalse(found.confined)
        self.assertEqual(found.reason, "the sandbox test path could not be created and removed before confinement")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_no_helper_and_a_failed_preflight_are_told_apart(self):
        self.assertEqual(self.check().reason, "Cursor's sandbox helper, cursorsandbox, is not beside its binary")
        self.helper()
        with patch.dict(os.environ, {'FAKE_PREFLIGHT_FAILS': '1'}):
            self.assertIn('Landlock is not supported', self.check().reason)

    def test_the_launch_runs_the_command_under_the_helper_with_a_policy_file_it_removes(self):
        import subprocess
        self.helper()
        argv = confine.Confinement(True, None, '{"sandbox":{"cwd":"/x"}}').wrap([str(self.binary), 'acp'])
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual((done.returncode, done.stdout), (0, 'agent acp\n'))
        self.assertEqual((self.root / 'helper.log').read_text(), '{"sandbox":{"cwd":"/x"}}\n')


class ConfinedSessionTests(HostedCase):
    """A hosted session started under the stand-in helper beside its binary."""

    def setUp(self):
        super().setUp()
        root = self.project_dir.parent
        helper = root / 'cursorsandbox'
        helper.write_text(FAKE_HELPER, encoding='utf-8')
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        self.helper_log = root / 'helper.log'
        home = root / 'home'
        home.mkdir()
        for patcher in (patch.object(confine, '_home', return_value=str(home)),
                        patch.dict(os.environ, {'FAKE_DENY_CANARY': '1'})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_an_ordinary_session_starts_confined_and_says_so(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        view = session.view()
        self.assertEqual((view['sandbox'], view['sandbox_reason'], view['notice']), (True, None, confine.CONFINED_NOTICE))
        started = next(m for m in self.received() if 'argv' in m)
        self.assertEqual(started['argv'], ['acp'])
        self.assertEqual(started['cwd'], str(self.project_dir))
        policies = [json.loads(line) for line in self.helper_log.read_text().splitlines() if line]
        self.assertEqual(len(policies), 3)   # preflight, canary, then the session itself
        self.assertEqual(policies[-1]['sandbox']['cwd'], str(self.project_dir))
        kept = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual((kept['sandbox'], kept['notice']), (True, confine.CONFINED_NOTICE))
        sessions_listing = hosted.listing()
        self.assertEqual(sessions_listing['notice'], confine.FORM_NOTICE)
        hosted.stop(session.id)
        self.wait_state(session, 'ended')
        shown = hosted.conversation(session.id)['session']
        self.assertEqual((shown['sandbox'], shown['notice']), (True, confine.CONFINED_NOTICE))


if __name__ == '__main__':
    unittest.main()
