"""Which clients the Dispatcher can start, and Codex as one (ADR 0222, Dispatcher 5)."""

import json
import os
import stat
import subprocess
import sys
import textwrap
import threading
import time
import tomllib
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from emulation import slack
from imprint import sandbox, tasks
from imprint.dispatch import clients, dispatched, landing_session, loop, runners, status, store, wsl

from test_dispatch_run import DispatchCase, REPO, executable

FAKE_CODEX = textwrap.dedent('''\
    #!{python}
    import json, os, re, sys, uuid
    sys.path.insert(0, {repo!r})
    args = sys.argv[1:]
    if '--version' in args:
        print('codex-cli {version}'); sys.exit(0)
    if '--help' in args:
        print({help!r}); sys.exit(0)
    if args[:2] == ['login', 'status']:
        signed_in = not os.environ.get('FAKE_SIGNED_OUT')
        print('Logged in using ChatGPT' if signed_in else 'Not logged in'); sys.exit(0 if signed_in else 1)
    if args[:2] == ['features', 'list']:
        if os.environ.get('FAKE_FEATURES_CWD'):
            open(os.environ['FAKE_FEATURES_CWD'], 'w').write(os.getcwd())
        print(os.environ.get('FAKE_FEATURES', {features!r})); sys.exit(0)
    prompt = sys.stdin.read()
    open(os.environ['FAKE_RECORD'], 'w').write(json.dumps({{'argv': args, 'prompt': prompt, 'cwd': os.getcwd()}}))
    from imprint import tasks
    task = re.search(r'- Task: (T-[0-9a-z]+)', prompt).group(1)
    token = re.search(r'- Your claim token: (\\S+)', prompt).group(1)
    me = tasks.agent('process:' + uuid.uuid4().hex, client='codex')
    tasks.claim(task, actor=me, token=token)
    last = args[args.index('--output-last-message') + 1]
    if '- Your role: review' in prompt:
        verdict = os.environ.get('FAKE_REVIEW', 'pass')
        if verdict == 'pass':
            tasks.comment(task, 'Codex checked it: fine', actor=me)
            tasks.move(task, 'done', actor=me)
        else:
            tasks.comment(task, 'Codex found a problem', to=['holder'], actor=me)
            tasks.move(task, 'ready', actor=me)
        open(last, 'w').write('Reviewed: ' + verdict)
        sys.exit(0)
    print(json.dumps({{'type': 'item.completed', 'item': {{'type': 'agent_message', 'text': 'working'}}}}))
    if os.environ.get('FAKE_MODE', 'review') == 'review':
        tasks.checkpoint(task, 'Done and verified', actor=me)
        tasks.move(task, 'review', actor=me)
        open(last, 'w').write('Moved it to Review')
        sys.exit(0)
    open(last, 'w').write('The sandbox refused git commit')
    sys.exit(1)
''')
CODEX_HELP = '--sandbox <SANDBOX_MODE> [possible values: read-only, workspace-write] --approve-for-me --json --output-last-message'
# As Codex 0.171 lists them: name, stage, enabled.
CODEX_FEATURES = ('memories                                 experimental       false\n'
                  'network_proxy                            experimental       false\n'
                  'use_linux_sandbox_bwrap                  removed            false')


class ClientsCase(DispatchCase):
    def setUp(self):
        super().setUp()
        self.codex = self.root / 'bin' / 'codex'
        self.write_codex(CODEX_HELP)
        (self.home / '.codex').mkdir()
        (self.home / '.codex' / 'config.toml').write_text('[mcp_servers.imprint]\ncommand = "imprint"\n')
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_CODEX_COMMAND': str(self.codex_command)})
        env.start()
        self.addCleanup(env.stop)

    def write_codex(self, help_text, version='0.171.0'):
        self.codex_command = executable(self.codex, FAKE_CODEX.format(python=sys.executable, repo=str(REPO),
                                                                      help=help_text, version=version,
                                                                      features=CODEX_FEATURES))
        clients._cache.clear()


class DetectionTests(ClientsCase):
    def test_both_clients_are_found_with_their_versions(self):
        found = {c['client']: c for c in clients.detected()}
        self.assertTrue(found['claude-code']['available'], found['claude-code'])
        self.assertTrue(found['codex']['available'], found['codex'])
        self.assertEqual(found['codex']['version'], 'codex-cli 0.171.0')
        self.assertEqual(clients.allowed(), ['claude-code', 'codex'])
        self.assertEqual(clients.default(), 'claude-code')

    def test_a_version_without_the_safety_flags_is_refused_and_says_so(self):
        self.write_codex('--sandbox <SANDBOX_MODE> --json')
        codex = next(c for c in clients.detected() if c['client'] == 'codex')
        self.assertFalse(codex['available'])
        self.assertIn('--approve-for-me', codex['reason'])
        self.assertNotIn('codex', clients.allowed())

    def test_a_client_imprint_is_not_connected_to_is_unavailable(self):
        (self.home / '.codex' / 'config.toml').write_text('[mcp_servers.other]\ncommand = "x"\n')
        codex = next(c for c in clients.detected(refresh=True) if c['client'] == 'codex')
        self.assertFalse(codex['available'])
        self.assertIn('istaryo connect codex', codex['reason'])

    def test_a_missing_client_says_it_is_not_installed(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CODEX_COMMAND': ''}), \
             patch.object(runners.shutil, 'which', return_value=None), \
             patch.object(runners.Runner, 'bundled', return_value=[]):
            codex = next(c for c in clients.detected(refresh=True) if c['client'] == 'codex')
        self.assertIn('not installed', codex['reason'])

    def test_a_bundled_vscode_binary_is_found_when_none_is_on_path(self):
        bundle = self.home / '.vscode-server' / 'extensions' / f'openai.chatgpt-26.1-{runners._vscode_suffix()}' / 'bin'
        target = bundle / runners.CODEX.bundles[0][1].split('/', 1)[1]
        target.parent.mkdir(parents=True)
        target.write_text('#!/bin/sh\n')
        target.chmod(0o755)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CODEX_COMMAND': ''}), \
             patch.object(runners.shutil, 'which', return_value=None):
            self.assertEqual(runners.find(runners.CODEX), str(target))

    def test_clients_without_a_safe_unattended_mode_show_but_never_start(self):
        real_which = clients.shutil.which
        with patch.object(clients.shutil, 'which', side_effect=lambda n: '/usr/bin/cline' if n == 'cline' else real_which(n)):
            found = {c['client']: c for c in clients.detected(refresh=True)}
        self.assertFalse(found['cline']['available'])
        self.assertIn('no safe unattended mode', found['cline']['reason'])
        self.assertNotIn('openclaw', found)  # not installed: not listed
        self.assertNotIn('cline', clients.allowed())

    def test_a_client_is_found_in_its_installers_folder_off_path(self):
        """OpenCode's installer adds ~/.opencode/bin to PATH in shell startup files only."""
        end = '.exe' if sys.platform == 'win32' else ''
        targets = [self.home / '.opencode' / 'bin' / f'opencode{end}', self.home / '.bun' / 'bin' / f'cline{end}']
        for target in targets:
            target.parent.mkdir(parents=True)
            target.write_text('#!/bin/sh\n')
            target.chmod(0o755)
        real_which = clients.shutil.which
        with patch.object(clients.shutil, 'which', side_effect=lambda n, path=None: real_which(n, path=path)
                          if path else None), \
             patch.object(clients.Path, 'home', return_value=self.home), \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_OPENCODE_COMMAND': ''}):
            found = {c['client']: c for c in clients.detected(refresh=True)}
            self.assertEqual(Path(runners.find(runners.OPENCODE)).resolve(), targets[0].resolve())
        self.assertEqual(Path(found['cline']['binary']).resolve(), targets[1].resolve())
        self.assertIsNone(found['cline']['where'])
        self.assertFalse(found['cline']['available'])

    def test_opencode_is_connected_through_either_layout_of_its_settings(self):
        path = self.home / 'oc' / 'opencode.json'
        path.parent.mkdir()
        with patch.dict(os.environ, {'OPENCODE_CONFIG_DIR': str(path.parent)}):
            self.assertFalse(clients.connected(runners.OPENCODE))
            for text, has in (('{"mcp": {"imprint": {}}}', True), ('{"mcp": {"servers": {"imprint": {}}}}', True),
                              ('{"mcp": {"servers": {"mail": {}}}}', False), ('{}', False), ('[]', False), ('{"mcp": ', False)):
                path.write_text(text)
                self.assertEqual(clients.connected(runners.OPENCODE), has, text)
                with patch.object(wsl, 'home', return_value='/home/me'), patch.object(wsl, 'read', return_value=text) as read:
                    self.assertEqual(clients.connected(runners.OPENCODE, 'Ubuntu'), has, text)
                    read.assert_called_once_with('Ubuntu', '/home/me/.config/opencode/opencode.json')

    @patch('imprint.sandbox_macos.unsupported', return_value='Seatbelt launcher unavailable')
    def test_unsupported_sandboxes_are_unavailable_before_client_lookup(self, unsupported):
        for platform, said in (('win32', 'inside WSL'), ('darwin', 'Seatbelt')):
            for runner in (runners.OPENCODE, runners.GROK):
                with self.subTest(platform=platform, client=runner.client), \
                        patch.object(sandbox.sys, 'platform', platform), patch.object(clients, 'lookup') as lookup:
                    found = clients.detect(runner)
                    self.assertFalse(found['available'])
                    self.assertIn(said, found['reason'])
                    lookup.assert_not_called()

    def test_unticked_clients_are_not_allowed_and_the_default_follows(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_EXCLUDED_CLIENTS': 'claude-code'}):
            self.assertEqual(clients.allowed(), ['codex'])
            self.assertEqual(clients.default(), 'codex')
            listed = {c['client']: c for c in clients.listing()}
            self.assertFalse(listed['claude-code']['allowed'])
            self.assertTrue(listed['codex']['default'])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            self.assertEqual(clients.default(), 'codex')


class RoutingTests(ClientsCase):
    def test_a_task_goes_to_the_client_it_is_assigned_to_else_the_default(self):
        both = ['claude-code', 'codex']
        self.assertEqual(clients.for_task({'assignees': []}, both, 'here'), 'claude-code')
        self.assertEqual(clients.for_task({'assignees': ['codex']}, both, 'here'), 'codex')
        self.assertEqual(clients.for_task({'assignees': ['codex@here']}, both, 'here'), 'codex')
        self.assertEqual(clients.for_task({'assignees': ['@here']}, both, 'here'), 'claude-code')
        self.assertIsNone(clients.for_task({'assignees': ['codex']}, ['claude-code'], 'here'))
        self.assertIsNone(clients.for_task({'assignees': ['cursor']}, both, 'here'))

    def test_the_loop_picks_each_tasks_client(self):
        codex_task = tasks.create('For Codex', project='shop', status='ready', acceptance=['ok'], priority='P1',
                                  assignees=['codex'])['id']
        status.switch('default', True)
        picked = loop.candidates('default')
        self.assertEqual([(s['id'], s['client']) for s in picked], [(codex_task, 'codex'), (self.task, 'claude-code')])

    def test_a_task_for_a_client_not_allowed_here_waits(self):
        tasks.assign(self.task, add=['codex'])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_EXCLUDED_CLIENTS': 'codex'}):
            self.assertEqual(loop.candidates('default'), [])


class CodexRunTests(ClientsCase):
    def test_codex_takes_the_claim_over_and_reaches_review(self):
        run = dispatched.run(self.task, client='codex')

        self.assertEqual(run['outcome'], 'review', run)
        seen = json.loads(self.record.read_text())
        self.assertEqual(seen['argv'][:3], ['exec', '--approve-for-me', '-C'])
        # The fake records os.getcwd(), which resolves symlinks (macOS's /var is /private/var): the same folder.
        self.assertEqual(os.path.realpath(seen['argv'][3]), os.path.realpath(seen['cwd']))
        self.assertNotIn('--sandbox', seen['argv'])  # Codex refuses it beside --approve-for-me
        self.assertIn('escalated permissions', seen['prompt'])  # how to commit from its sandbox
        key, roots = seen['argv'][seen['argv'].index('-c') + 1].split('=', 1)
        self.assertEqual(key, 'sandbox_workspace_write.writable_roots')
        # Its run's own temp folder (ADR 0324), never the repository's git folder (ADR 0347).
        self.assertEqual(tomllib.loads(f'roots = {roots}')['roots'], [str(self.home / '.imprint' / 'tmp' / run['id'])])
        claims = [e for e in tasks.history(self.task) if e['kind'] == 'claimed']
        self.assertTrue(claims[-1]['session'].startswith('process:'))
        self.assertIn(claims[-1]['session'], tasks.dispatched_sessions())

    def test_a_failed_codex_session_comments_its_last_message(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            run = dispatched.run(self.task, client='codex')
        self.assertEqual(run['outcome'], 'failed')
        comment = [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]
        self.assertIn('The sandbox refused git commit', comment['data']['text'])

    def test_dispatching_without_a_client_uses_the_tasks_assignment(self):
        tasks.assign(self.task, add=['codex'])
        run = dispatched.run(self.task)
        self.assertEqual(run['client'], 'codex')

    def _run_argv(self, *, linux, features=None, task=None, program=True):
        # The fake Codex, a Python script, stands in for a Linux build unless
        # ``program`` is None: then the probe of the file that starts decides.
        clients._cache.clear()
        linux_program = (patch.object(runners, 'linux_program', return_value=program) if program is not None
                         else nullcontext())
        with patch.object(runners, '_linux', return_value=linux), linux_program, \
             patch.dict(os.environ, {'FAKE_FEATURES': features} if features is not None else {}):
            run = dispatched.run(task or self.task, client='codex')
        self.assertEqual(run['outcome'], 'review', run)
        return json.loads(self.record.read_text())['argv']

    def test_on_linux_codex_may_use_loopback_behind_its_proxy(self):
        argv = self._run_argv(linux=True)
        at = argv.index('--enable')
        self.assertEqual(argv[at:at + len(runners.CODEX_LOOPBACK)], list(runners.CODEX_LOOPBACK))
        self.assertEqual(argv[-3:], ['--json', '--output-last-message', argv[-1]])
        runners.check(['codex', *argv])  # the command line the run used passes the check

    def test_codex_keeps_loopback_shut_off_linux_or_once_its_proxy_feature_is_gone(self):
        for linux, features, program in ((False, None, True), (True, 'network_proxy   removed   false', True),
                                         (True, 'memories  stable  true', True), (True, None, False)):
            with self.subTest(linux=linux, features=features, program=program):
                task = tasks.create(f'Add a done file ({linux}, {features}, {program})', project='shop',
                                    status='ready', acceptance=['done.txt exists'])['id']
                argv = self._run_argv(linux=linux, features=features, task=task, program=program)
                self.assertNotIn('--enable', argv)
                self.assertFalse([arg for arg in argv if 'network' in arg or 'permissions' in arg], argv)

    @unittest.skipIf(sys.platform == 'win32', 'the probe is a POSIX shell script, run where Codex runs')
    def test_a_codex_that_is_not_a_linux_program_gets_no_network_profile(self):
        """A Codex whose proxy is live, started through a file that is no
        Linux program, here a script that could start a Windows Codex through
        WSL's interop, is asked by the real probe and gets no profile, which
        on Windows opens all network (a Codex review's finding, ADR 0260)."""
        self.assertTrue(runners.live_feature(CODEX_FEATURES, runners.CODEX_PROXY))
        argv = self._run_argv(linux=True, program=None)
        self.assertNotIn('--enable', argv)
        self.assertFalse([arg for arg in argv if 'network' in arg or 'permissions' in arg], argv)

    def test_codex_is_asked_in_the_worktree_it_starts_in(self):
        """The probe and ``codex features list`` run in the folder the client
        starts in, not the Dispatcher's own: a launcher that finds its node
        from its folder, or Codex settings a folder holds, answer for the run
        that starts there (a Codex review's finding, ADR 0260)."""
        probed = []

        def probe(binary, call):  # the probe's own call, made where it would run
            probed.append(call([sys.executable, '-c', 'import os; print(os.getcwd())'])[1].strip())
            return True
        asked = self.root / 'features-cwd'
        with patch.object(runners, 'linux_program', side_effect=probe), \
             patch.dict(os.environ, {'FAKE_FEATURES_CWD': str(asked)}):
            argv = self._run_argv(linux=True, program=None)
        self.assertIn('--enable', argv)
        started = os.path.realpath(json.loads(self.record.read_text())['cwd'])
        self.assertEqual([os.path.realpath(path) for path in (*probed, asked.read_text())], [started, started])
        self.assertNotEqual(started, os.path.realpath(os.getcwd()))  # not the Dispatcher's folder

    def test_a_codex_replaced_since_its_hourly_check_is_asked_again_as_it_starts(self):
        """The hourly check saw a Codex whose proxy is live; by the run, the
        binary at that path, or the one its setting now names, has the proxy
        removed. The run asks the binary it starts and gets no network
        profile, which without the proxy would open all network (ADR 0260)."""
        removed = 'network_proxy                            removed            false'
        other = self.root / 'other-bin' / 'codex'
        other.parent.mkdir()
        for how, path in (('updated in place', self.codex), ('another path set', other)):
            with self.subTest(how=how):
                self.write_codex(CODEX_HELP)  # a fresh check, of a Codex whose proxy is live
                task = tasks.create(f'Add a done file ({how})', project='shop', status='ready',
                                    acceptance=['done.txt exists'])['id']
                with patch.object(runners, '_linux', return_value=True), \
                     patch.object(runners, 'linux_program', return_value=True):  # it stands in for a Linux build
                    codex = next(c for c in clients.detected() if c['client'] == 'codex')
                    self.assertTrue(codex['available'], codex)
                    command = executable(path, FAKE_CODEX.format(python=sys.executable, repo=str(REPO),
                                                                 help=CODEX_HELP, version='0.172.0', features=removed))
                    with patch.dict(os.environ, {'IMPRINT_DISPATCH_CODEX_COMMAND': str(command)}):
                        warm = next(c for c in clients.detected() if c['client'] == 'codex')
                        self.assertEqual(warm['version'], 'codex-cli 0.171.0')  # not checked again for an hour
                        run = dispatched.run(task, client='codex')
                self.assertEqual(run['outcome'], 'review', run)
                argv = json.loads(self.record.read_text())['argv']
                self.assertNotIn('--enable', argv)
                self.assertFalse([arg for arg in argv if 'network' in arg or 'permissions' in arg], argv)



class RotationTests(ClientsCase):
    """Unassigned work and reviews go to the allowed clients in turn (ADR 0261)."""
    THREE = ['claude-code', 'codex', 'cursor']

    def test_unassigned_tasks_go_to_the_clients_in_turn_per_workspace_and_place(self):
        both = ['claude-code', 'codex']
        self.assertEqual(clients.default(both, workspace='default'), 'claude-code')  # none started yet: the first
        store.rotated('default', '', 'claude-code')
        self.assertEqual(clients.default(both, workspace='default'), 'codex')
        store.rotated('default', '', 'codex')
        self.assertEqual(clients.default(both, workspace='default'), 'claude-code')
        # Each place and workspace has its own Rotation.
        self.assertEqual(clients.default(both, workspace='default', place='Ubuntu-26.04'), 'claude-code')
        self.assertEqual(clients.default(both, workspace='other'), 'claude-code')
        # A client that left the choices is passed over; the order is the runners'.
        store.rotated('default', '', 'cursor')
        self.assertEqual(clients.default(self.THREE[::-1], workspace='default'), 'claude-code')

    def test_a_client_running_a_session_here_is_skipped_while_another_is_free(self):
        both = ['claude-code', 'codex']
        with patch.object(clients, 'busy', return_value={'claude-code'}):
            self.assertEqual(clients.default(both, workspace='default'), 'codex')
        with patch.object(clients, 'busy', return_value={'claude-code', 'codex'}):
            self.assertEqual(clients.default(both, workspace='default'), 'claude-code')  # all busy: still in turn

    def test_a_task_assigned_to_a_client_keeps_it(self):
        store.rotated('default', '', 'claude-code')
        both = ['claude-code', 'codex']
        self.assertEqual(clients.for_task({'assignees': ['claude-code']}, both, 'here', workspace='default'),
                         'claude-code')
        self.assertEqual(clients.for_task({'assignees': []}, both, 'here', workspace='default'), 'codex')

    def test_a_default_client_sends_every_unassigned_task_to_it(self):
        store.rotated('default', '', 'codex')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            self.assertEqual(clients.default(['claude-code', 'codex'], workspace='default'), 'codex')
            listed = {c['client']: c for c in clients.listing(workspace='default')}
            self.assertTrue(listed['codex']['next'])

    def test_a_review_takes_the_next_client_that_did_not_do_the_work(self):
        from imprint.dispatch import guards
        store.rotated('default', '', 'claude-code')
        with patch.object(guards, 'worker_client', return_value='codex'):
            # After Claude Code comes Codex, which did the work: Cursor CLI reviews.
            self.assertEqual(guards.reviewer({}, self.THREE, 'default'), 'cursor')
            # A Default client that did the work is not its own reviewer either.
            with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
                self.assertEqual(guards.reviewer({}, self.THREE, 'default'), 'cursor')
            self.assertEqual(guards.reviewer({}, ['codex'], 'default'), 'codex')  # the only one: a fresh session

    def test_starting_a_run_moves_the_rotation_on(self):
        status.switch('default', True)
        self.assertEqual([s['client'] for s in loop.candidates('default')], ['claude-code'])
        run = dispatched.run(self.task)
        self.assertEqual((run['client'], run['outcome']), ('claude-code', 'review'), run)
        self.assertEqual(store.rotation_last('default', ''), 'claude-code')
        later = tasks.create('Next one', project='shop', status='ready', acceptance=['ok'], priority='P1')['id']
        self.assertEqual([(s['id'], s['client']) for s in loop.candidates('default')], [(later, 'codex')])
        shown = status.status('default', projects=False)
        self.assertEqual(shown['default_client'], '')
        self.assertTrue({c['client']: c for c in shown['clients'] if not c['where']}['codex']['next'])


class RoleClientCase(unittest.TestCase):
    """Selection and storage without a project git repo (amends ADR 0261)."""

    def setUp(self):
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(temp.name) / 'data'),
                                      'IMPRINT_WORKSPACE': 'default'})
        env.start()
        self.addCleanup(env.stop)
        # These tests are not a Dispatched session: the CLI would refuse them (ADR 0229).
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        clients._cache.clear()
        self.addCleanup(clients._cache.clear)


class RoleClientTests(RoleClientCase):
    """Each session-starting role may pin a client (amends ADR 0261)."""
    THREE = ['claude-code', 'codex', 'cursor']

    def test_precedence_is_assignee_then_role_then_default_then_rotation(self):
        store.rotated('default', '', 'claude-code')
        store.set_role_client('default', 'work', 'cursor')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            # Task assignee wins over the role pin.
            self.assertEqual(clients.for_task({'assignees': ['claude-code']}, self.THREE, 'here',
                                              workspace='default', role='work'), 'claude-code')
            # Role pin wins over default_client.
            self.assertEqual(clients.for_task({'assignees': []}, self.THREE, 'here',
                                              workspace='default', role='work'), 'cursor')
            store.set_role_client('default', 'work', 'any')
            # With Any, default_client wins over Rotation.
            self.assertEqual(clients.for_task({'assignees': []}, self.THREE, 'here',
                                              workspace='default', role='work'), 'codex')
        store.set_role_client('default', 'work', '')
        # With neither pin nor default_client: Rotation after the last start.
        self.assertEqual(clients.for_task({'assignees': []}, self.THREE, 'here',
                                          workspace='default', role='work'), 'codex')

    def test_an_unavailable_role_pin_falls_back_to_rotation(self):
        store.rotated('default', '', 'claude-code')
        store.set_role_client('default', 'work', 'cursor')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'claude-code'}):
            # cursor is not in the choices: Rotation, not default_client.
            self.assertEqual(clients.for_task({'assignees': []}, ['claude-code', 'codex'], 'here',
                                              workspace='default', role='work'), 'codex')
        notes = clients.role_notes('default', {None: ['claude-code', 'codex']})
        self.assertEqual([n['kind'] for n in notes], ['unavailable'])
        self.assertIn('Work is pinned to Cursor', notes[0]['text'])

    def test_review_pin_yields_when_it_did_the_work(self):
        from imprint.dispatch import guards
        store.set_role_client('default', 'review', 'codex')
        with patch.object(guards, 'worker_client', return_value='codex'):
            # Pinned to the worker: the next other client reviews.
            self.assertEqual(guards.reviewer({}, self.THREE, 'default'), 'claude-code')
            # Only that client: a fresh session of the same one.
            self.assertEqual(guards.reviewer({}, ['codex'], 'default'), 'codex')
        with patch.object(guards, 'worker_client', return_value='claude-code'):
            self.assertEqual(guards.reviewer({}, self.THREE, 'default'), 'codex')  # pin used
        with patch.object(guards, 'worker_client', return_value='codex'):
            notes = clients.role_notes('default', {None: self.THREE},
                                       next_reviews=[{'id': 'T-rev01', 'role': 'review', 'client': 'claude-code'}])
        self.assertEqual([n['kind'] for n in notes], ['independence'])
        self.assertIn('T-rev01', notes[0]['text'])

    def test_land_and_mend_accept_pins(self):
        store.set_role_client('default', 'land', 'cursor')
        store.set_role_client('default', 'mend', 'codex')
        pins = store.role_clients('default')
        self.assertEqual(pins['land'], 'cursor')
        self.assertEqual(pins['mend'], 'codex')
        self.assertEqual(clients.for_task({'assignees': []}, self.THREE, 'here',
                                          workspace='default', role='land'), 'cursor')

    def test_review_handback_uses_the_review_pin(self):
        state = tasks.create('Ready for a hand-back judgment', project='example', status='ready',
                             acceptance=['ok'], assignees=['user'], workspace='default')
        store.set_role_client('default', 'review', 'cursor')
        with patch.object(loop.guards, 'awaits_shepherd', return_value=True), \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            [picked] = loop.handbacks('default', choices=self.THREE)
        self.assertEqual((picked['id'], picked['role'], picked['handback'], picked['client']),
                         (state['id'], 'review', True, 'cursor'))

    def test_landing_start_uses_the_land_pin(self):
        state = {'id': 'T-land1', 'status': 'done', 'project': 'example', 'assignees': []}
        store.set_role_client('default', 'land', 'cursor')
        with patch.object(tasks, 'get', return_value=state), \
             patch.object(dispatched.folders, 'resolve', return_value={'ok': True}), \
             patch.object(clients, 'allowed', return_value=self.THREE), \
             patch.object(clients, 'detected', return_value=[]), \
             patch.object(runners, 'get', wraps=runners.get) as runner, \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            # Stop at the availability check, before claiming or launching a client.
            with self.assertRaisesRegex(LookupError, 'is not available'):
                dispatched.start(state['id'], workspace='default', role=landing_session.ROLE,
                                 landing={'mode': 'merge'})
        runner.assert_called_once_with('cursor')

    def test_review_handback_start_uses_the_review_pin(self):
        state = {'id': 'T-back1', 'status': 'ready', 'project': 'example', 'assignees': ['user']}
        store.set_role_client('default', 'review', 'cursor')
        with patch.object(tasks, 'get', return_value=state), \
             patch.object(dispatched.guards, 'awaits_shepherd', return_value=True), \
             patch.object(dispatched.folders, 'resolve', return_value={'ok': True}), \
             patch.object(clients, 'allowed', return_value=self.THREE), \
             patch.object(clients, 'detected', return_value=[]), \
             patch.object(runners, 'get', wraps=runners.get) as runner, \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_DEFAULT_CLIENT': 'codex'}):
            with self.assertRaisesRegex(LookupError, 'is not available'):
                dispatched.start(state['id'], workspace='default', role='review', handback=True)
        runner.assert_called_once_with('cursor')

    def test_status_reports_pins(self):
        store.set_role_client('default', 'review', 'cursor')
        with patch.object(clients, 'listing', return_value=[]), \
             patch.object(loop, 'reviews', return_value=[]), \
             patch.object(loop, 'candidates', return_value=[]), \
             patch.object(loop, 'refinements', return_value=[]), \
             patch('imprint.dispatch.folders.distributions', return_value=()), \
             patch('imprint.dispatch.setup.status', return_value=[]):
            shown = status.status('default', projects=False)
        self.assertEqual(shown['role_clients']['review'], 'cursor')
        self.assertEqual(shown['client_roles'], list(store.CLIENT_ROLES))


class RoleClientCliTests(RoleClientCase):
    """CLI and Board API for role pins without a project folder."""

    def test_client_command_pins_and_clears(self):
        import io
        from contextlib import redirect_stdout
        from imprint import cli_tasks
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli_tasks.main(['dispatch', 'client', 'review', 'cursor'])
        self.assertEqual(code, 0)
        self.assertEqual(store.role_client('default', 'review'), 'cursor')
        self.assertIn('review for default on this device: cursor.', out.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli_tasks.main(['dispatch', 'client', 'review', 'any']), 0)
        self.assertEqual(store.role_client('default', 'review'), '')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), patch('sys.stderr', err):
                self.assertEqual(cli_tasks.main(['dispatch', 'client', 'work', 'codex']), 1)
            self.assertIn('refused inside a Dispatched session', err.getvalue())

    def test_the_board_sets_role_clients(self):
        from imprint.api import app
        from dashboard_client import dashboard_client
        api = dashboard_client(app)
        with patch.object(loop, 'poke'), \
             patch.object(clients, 'listing', return_value=[]), \
             patch.object(loop, 'reviews', return_value=[]), \
             patch.object(loop, 'candidates', return_value=[]), \
             patch.object(loop, 'refinements', return_value=[]), \
             patch('imprint.dispatch.folders.distributions', return_value=()), \
             patch('imprint.dispatch.setup.status', return_value=[]):
            shown = api.put('/api/tasks/dispatch', json={'role_clients': {'review': 'cursor'}}).json()
            self.assertEqual(shown['role_clients']['review'], 'cursor')
            cleared = api.put('/api/tasks/dispatch', json={'role_clients': {'review': ''}}).json()
        self.assertEqual(cleared['role_clients']['review'], '')
        self.assertEqual(store.role_client('default', 'review'), '')
        self.assertEqual(api.put('/api/tasks/dispatch', json={'role_clients': 'cursor'}).status_code, 400)


FAKE_CURSOR = textwrap.dedent('''\
    #!{python}
    import json, os, re, sys, uuid
    sys.path.insert(0, {repo!r})
    args = sys.argv[1:]
    if '--version' in args:
        print('2026.11.22-e9042b2'); sys.exit(0)
    if '--help' in args:
        print({help!r}); sys.exit(0)
    if args[:1] == ['status']:
        signed_in = not os.environ.get('FAKE_SIGNED_OUT')
        print('Logged in as me@example.com' if signed_in else 'Not logged in'); sys.exit(0 if signed_in else 1)
    prompt = sys.stdin.read()
    if os.environ.get('FAKE_MODE') == 'signed-out':
        print('Error: Authentication required. Please run agent login first.', file=sys.stderr); sys.exit(1)
    folder = os.environ.get('CURSOR_CONFIG_DIR', '')
    config = json.load(open(os.path.join(folder, 'cli-config.json'))) if folder else None
    open(os.environ['FAKE_RECORD'], 'w').write(json.dumps({{'argv': args, 'prompt': prompt, 'cwd': os.getcwd(),
        'config_dir': folder, 'config': config, 'run': os.environ.get('IMPRINT_DISPATCH_RUN')}}))
    from imprint import tasks
    task = re.search(r'- Task: (T-[0-9a-z]+)', prompt).group(1)
    token = re.search(r'- Your claim token: (\\S+)', prompt).group(1)
    # Cursor CLI's stream-json, as a real run printed it (thinking deltas left out).
    print(json.dumps({{'type': 'system', 'subtype': 'init', 'session_id': 'c-1', 'permissionMode': 'default'}}))
    me = tasks.agent('process:' + uuid.uuid4().hex, client='cursor')
    tasks.claim(task, actor=me, token=token)
    print(json.dumps({{'type': 'assistant', 'message': {{'role': 'assistant',
                       'content': [{{'type': 'text', 'text': 'Working on it'}}]}}, 'session_id': 'c-1'}}))
    if os.environ.get('FAKE_MODE', 'review') == 'review':
        tasks.checkpoint(task, 'Done and verified', actor=me)
        tasks.move(task, 'review', actor=me)
        print(json.dumps({{'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'Moved it to Review'}}))
        sys.exit(0)
    print(json.dumps({{'type': 'assistant', 'message': {{'role': 'assistant',
                       'content': [{{'type': 'text', 'text': 'The sandbox refused the test run'}}]}}}}))
    print(json.dumps({{'type': 'result', 'subtype': 'success', 'is_error': False,
                       'result': 'Working on itThe sandbox refused the test run'}}))
    sys.exit(1)
''')
CURSOR_HELP = ('-p, --print  Print responses to console --output-format <format> text | json | stream-json '
               '--sandbox <mode> (choices: "enabled", "disabled") --approve-mcps --trust -f, --force --yolo '
               '--add-dir <path>')
# The person's own Cursor settings, which a run copies and never writes.
PERSON_CURSOR = {'version': 1, 'approvalMode': 'unrestricted', 'model': {'modelId': 'gpt-5'},
                 'permissions': {'allow': ['Shell(ls)'], 'deny': ['Shell(rm)']},
                 'sandbox': {'mode': 'disabled', 'networkAccess': 'user_config_only'},
                 'attribution': {'attributeCommitsToAgent': True, 'attributePRsToAgent': True}}


class CursorCase(ClientsCase):
    """Cursor CLI, faked: its binary, Imprint in its user mcp.json, and its sandbox's check."""

    def setUp(self):
        super().setUp()
        self.cursor = self.root / 'bin' / 'cursor-agent'
        self.write_cursor(CURSOR_HELP)
        (self.home / '.cursor').mkdir()
        self.mcp = self.home / '.cursor' / 'mcp.json'
        self.mcp.write_text(json.dumps({'mcpServers': {'imprint': {'command': 'imprint-wsl', 'args': ['mcp']}}}))
        self.person = self.home / '.cursor' / 'cli-config.json'
        self.person.write_text(json.dumps(PERSON_CURSOR, indent=2))
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(self.cursor_command)})
        env.start()
        self.addCleanup(env.stop)
        for name in ('CURSOR_CONFIG_DIR', 'XDG_CONFIG_HOME'):  # Cursor's own folder is the home's (patch.dict restores them)
            os.environ.pop(name, None)
        self.sandbox, self.sandbox_output, self.probes = 0, '', []
        real_call = clients._call

        def fake_call(argv, where=None):
            if argv[:3] == ['sh', '-c', runners.CURSOR_PROBE]:
                self.probes.append((argv, where))
                return self.sandbox, self.sandbox_output
            return real_call(argv, where)
        call = patch.object(clients, '_call', side_effect=fake_call)
        call.start()
        self.addCleanup(call.stop)
        linux = patch.object(runners, '_linux', return_value=True)
        linux.start()
        self.addCleanup(linux.stop)

    def write_cursor(self, help_text):
        self.cursor_command = executable(self.cursor, FAKE_CURSOR.format(python=sys.executable, repo=str(REPO),
                                                                         help=help_text))
        clients._cache.clear()

    def cursor_found(self, where=None):
        return next(c for c in clients.detected(refresh=True, where=where) if c['client'] == 'cursor')


class CursorDetectionTests(CursorCase):
    def test_the_clients_come_in_the_order_they_were_added(self):
        self.assertEqual(list(runners.RUNNERS), ['claude-code', 'codex', 'cursor', 'opencode', 'grok'])
        found = self.cursor_found()
        self.assertTrue(found['available'], found)
        self.assertEqual(found['label'], 'Cursor CLI')
        self.assertEqual(found['version'], '2026.11.22-e9042b2')
        self.assertEqual(clients.allowed(), ['claude-code', 'codex', 'cursor'])
        self.assertEqual(clients.default(), 'claude-code')
        self.assertEqual(len(self.probes), 1)

    def test_a_warm_cursor_check_does_not_authorize_a_replaced_binary(self):
        self.assertTrue(self.cursor_found()['available'])
        self.sandbox = 3  # The executable's new target has no sandbox helper beside it.
        self.assertIn('cursor', clients.allowed())
        with self.assertRaisesRegex(LookupError, 'sandbox helper'):
            dispatched.start(self.task, client='cursor')
        self.assertNotIn('cursor', clients.allowed())
        self.assertIsNone(tasks.get(self.task).get('holder'))

    def test_cursor_cli_is_found_on_path_by_either_name_else_at_its_setting(self):
        bin_dir = self.root / 'path'
        bin_dir.mkdir()
        cursor = f"#!{sys.executable}\nprint('2026.11.22-e9042b2')\n"
        agent = executable(bin_dir / 'agent', cursor)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '', 'PATH': str(bin_dir)}):
            self.assertEqual(os.path.normcase(runners.find(runners.CURSOR)), os.path.normcase(str(agent)))
            cursor_agent = executable(bin_dir / 'cursor-agent', cursor)
            # cursor-agent first: another tool may be called agent.
            self.assertEqual(os.path.normcase(runners.find(runners.CURSOR)), os.path.normcase(str(cursor_agent)))
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '', 'PATH': str(self.root / 'empty')}):
            self.assertIsNone(runners.find(runners.CURSOR))
            missing = self.cursor_found()
        self.assertIn('no cursor-agent or agent on PATH, and dispatch.cursor.command is not set', missing['reason'])
        self.assertNotIn('VS Code', missing['reason'])
        self.assertEqual(runners.find(runners.CURSOR), str(self.cursor_command))  # the setting

    def test_cursor_cli_in_wsl_is_found_on_the_login_shells_path_or_at_a_linux_path_setting(self):
        from imprint.dispatch import wsl
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': ''}), \
             patch.object(wsl, 'run', return_value='a greeting\n@own /home/me/.local/bin/agent\n') as asked:
            self.assertEqual(clients.binary(runners.CURSOR, 'Ubuntu-26.04'), '/home/me/.local/bin/agent')
        asked.assert_called_once_with('Ubuntu-26.04', ['sh', '-lc', runners.lookup_script(runners.CURSOR)])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '/opt/cursor/cursor-agent'}), \
             patch.object(wsl, 'is_program', return_value=True):
            self.assertEqual(clients.binary(runners.CURSOR, 'Ubuntu-26.04'), '/opt/cursor/cursor-agent')

    def test_a_setting_that_names_no_program_is_named_in_the_reason(self):
        from imprint.dispatch import wsl
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(self.root / 'gone')}):
            missing = self.cursor_found()
        self.assertIn(f'dispatch.cursor.command names {self.root / "gone"}, which is not a program on this system',
                      missing['reason'])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '/home/me/.local/bin/agent'}), \
             patch.object(wsl, 'is_program', return_value=False):
            missing = self.cursor_found('Ubuntu-26.04')
        self.assertIn('dispatch.cursor.command names /home/me/.local/bin/agent, which is not a program in Ubuntu-26.04',
                      missing['reason'])
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': 'C:\\cursor\\agent.exe'}), \
             patch.object(wsl, 'lookup', return_value=runners.Found(None)), patch.object(wsl, 'bundled', return_value=[]):
            missing = self.cursor_found('Ubuntu-26.04')
        self.assertIn('no cursor-agent or agent on PATH, and dispatch.cursor.command', missing['reason'])
        self.assertIn('is no Linux path', missing['reason'])

    def test_imprint_is_connected_to_cursor_cli_by_its_user_mcp_json_here_and_in_wsl(self):
        from imprint.dispatch import wsl
        self.assertTrue(clients.connected(runners.CURSOR))
        self.mcp.write_text(json.dumps({'mcpServers': {'other': {'command': 'x'}}}))
        self.assertFalse(clients.connected(runners.CURSOR))
        self.mcp.write_text('not json')
        self.assertFalse(clients.connected(runners.CURSOR))
        read = {'/home/me/.cursor/mcp.json': '{"mcpServers": {"imprint": {"command": "/home/me/.cursor/imprint-wsl"}}}'}
        with patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(wsl, 'read', side_effect=lambda distro, path: read.get(path)):
            self.assertTrue(clients.connected(runners.CURSOR, 'Ubuntu-26.04'))
            read.clear()
            self.assertFalse(clients.connected(runners.CURSOR, 'Ubuntu-26.04'))

    def test_cursor_cli_imprint_is_not_connected_to_says_to_connect_it(self):
        self.mcp.unlink()
        found = self.cursor_found()
        self.assertFalse(found['available'])
        self.assertIn('Istaryo is not connected to Cursor CLI: run `istaryo connect cursor`', found['reason'])
        self.assertNotIn('cursor', clients.allowed())

    def test_in_a_distribution_it_says_to_enroll_the_distribution(self):
        from imprint.dispatch import wsl
        with patch.object(wsl, 'lookup', return_value=runners.Found('/home/me/.local/bin/agent')), \
             patch.object(wsl, 'run', side_effect=lambda d, argv, timeout=30: '2026.11.22' if argv[-1] == '--version'
                          else CURSOR_HELP), \
             patch.object(wsl, 'home', return_value='/home/me'), patch.object(wsl, 'read', return_value=None), \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': ''}):
            found = self.cursor_found('Ubuntu-26.04')
        self.assertFalse(found['available'])
        self.assertIn('Istaryo is not connected to Cursor CLI in Ubuntu-26.04: run '
                      '`istaryo wsl setup --distribution Ubuntu-26.04 --target cursor`', found['reason'])

    def test_an_older_cursor_cli_without_the_flags_it_needs_is_refused(self):
        self.write_cursor('-p, --print --output-format <format> stream-json --sandbox <mode>')
        found = self.cursor_found()
        self.assertFalse(found['available'])
        self.assertIn('lacks --trust', found['reason'])
        self.assertEqual(self.probes, [])  # refused before its sandbox is checked

    def test_cursor_cli_without_its_sandbox_shows_why_and_is_never_started(self):
        self.sandbox, self.sandbox_output = 2, 'Landlock V3 filesystem restrictions not supported'
        found = self.cursor_found()
        self.assertFalse(found['available'])
        self.assertIn('its sandbox cannot run here (on Linux it needs Landlock in the kernel)', found['reason'])
        self.assertIn('Landlock V3', found['reason'])
        self.assertNotIn('cursor', clients.allowed())
        listed = {c['client']: c for c in status.status('default', projects=False, refresh=True)['clients']}
        self.assertIn('Landlock', listed['cursor']['reason'])
        self.assertFalse(listed['cursor']['allowed'])
        with self.assertRaises(LookupError) as refused:
            dispatched.start(self.task, client='cursor')
        self.assertIn('Cursor CLI is not available', str(refused.exception))
        self.assertIsNone(tasks.get(self.task)['holder'])  # nothing was claimed
        self.assertFalse(self.record.exists())  # nothing ran

        self.sandbox, self.sandbox_output = 3, ''
        self.assertIn('cursorsandbox, is not beside', self.cursor_found()['reason'])
        self.sandbox, self.sandbox_output = 1, 'Error: Failed to parse policy file'
        self.assertIn('its sandbox check failed (exit 1): Error: Failed to parse policy file',
                      self.cursor_found()['reason'])

    def test_cursor_cli_is_never_started_on_native_windows(self):
        probed = []
        with patch.object(runners, '_linux', return_value=False), patch.object(runners.sys, 'platform', 'win32'):
            reason = runners.CURSOR.problem('agent.exe', lambda argv: probed.append(argv) or (0, ''), None)
        self.assertIn('does not run on native Windows', reason)
        self.assertEqual(probed, [])  # nothing is tried there

    def test_on_native_windows_cursor_cli_says_its_sandbox_does_not_run_there_installed_or_not(self):
        # Only Cursor's own check: other clients' lookups would ask Windows' APIs.
        with patch.object(runners, '_linux', return_value=False), patch.object(runners.sys, 'platform', 'win32'):
            installed = clients.detect(runners.CURSOR)
            with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '', 'PATH': str(self.root / 'empty')}):
                missing = clients.detect(runners.CURSOR)
        for found in (installed, missing):
            self.assertFalse(found['available'])
            self.assertIn('its sandbox does not run on native Windows', found['reason'])
        self.assertEqual(self.probes, [])  # nothing is tried there

    def test_on_windows_a_linux_path_setting_names_the_binary_in_wsl_not_here(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '/home/me/.local/bin/agent'}):
            with patch.object(runners.sys, 'platform', 'win32'):
                self.assertEqual(runners.configured(runners.CURSOR), '')
                self.assertEqual(runners.configured(runners.CURSOR, 'Ubuntu-26.04'), '/home/me/.local/bin/agent')
            with patch.object(runners.sys, 'platform', 'linux'):
                self.assertEqual(runners.configured(runners.CURSOR), '/home/me/.local/bin/agent')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': 'cursor-agent'}):
            self.assertEqual(runners.configured(runners.CURSOR, 'Ubuntu-26.04'), '')  # in WSL only a Linux path

    def test_a_set_path_that_is_not_a_program_here_is_named(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(self.root / 'gone' / 'agent'),
                                     'PATH': str(self.root / 'empty')}):
            found = self.cursor_found()
        self.assertEqual(found['reason'], f"dispatch.cursor.command names {self.root / 'gone' / 'agent'}, "
                                          'which is not a program on this system')

    def test_on_macos_cursor_cli_runs_where_its_sandbox_does(self):
        """Seatbelt, which Cursor's sandbox uses there and refuses to start without (ADR 0269)."""
        with patch.object(runners, '_linux', return_value=False), patch.object(runners.sys, 'platform', 'darwin'):
            self.assertTrue(self.cursor_found()['available'])  # its helper's preflight passed
            self.sandbox = 4  # no helper beside it, and Seatbelt is there
            self.assertTrue(self.cursor_found()['available'])
            self.sandbox, self.sandbox_output = 2, 'sandbox_apply: Operation not permitted'
            found = self.cursor_found()
            self.assertFalse(found['available'])
            self.assertIn('macOS refused its Seatbelt profile): sandbox_apply', found['reason'])
            self.sandbox, self.sandbox_output = 3, ''
            self.assertIn('and macOS has no sandbox-exec', self.cursor_found()['reason'])
        self.assertEqual(len(self.probes), 4)
        self.sandbox = 4
        self.assertIn('check failed (exit 4)', self.cursor_found()['reason'])  # exit 4 means nothing on Linux

    def test_the_probe_runs_in_the_distribution_for_a_wsl_project(self):
        from imprint.dispatch import wsl
        with patch.object(wsl, 'lookup', return_value=runners.Found('/home/me/.local/bin/agent')), \
             patch.object(wsl, 'run', side_effect=lambda d, argv, timeout=30: '2026.11.22' if argv[-1] == '--version'
                          else CURSOR_HELP), \
             patch.object(wsl, 'home', return_value='/home/me'), patch.object(wsl, 'is_program', return_value=False), \
             patch.object(wsl, 'read', return_value='{"mcpServers": {"imprint": {}}}'), \
             patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': ''}):
            found = self.cursor_found('Ubuntu-26.04')
        self.assertTrue(found['available'], found)
        [(argv, where)] = self.probes
        self.assertEqual(where, 'Ubuntu-26.04')
        self.assertEqual(argv[3:], ['/home/me/.local/bin/agent', runners.CURSOR_POLICY, 'linux'])


@unittest.skipIf(sys.platform == 'win32', 'the probe is a POSIX shell script')
class CursorProbeTests(ClientsCase):
    """The probe itself, against a fake cursorsandbox beside the real binary the PATH entry links to."""

    def probe(self, helper_exit):
        versions = self.root / 'versions' / '2026.11.22'
        versions.mkdir(parents=True, exist_ok=True)
        real = executable(versions / 'cursor-agent', '#!/bin/sh\n')
        helper = versions / 'cursorsandbox'
        if helper_exit is None:
            helper.unlink(missing_ok=True)
        else:
            # Exits as told once it was asked to preflight a policy read from stdin.
            executable(helper, '#!/bin/sh\n[ "$3" = --preflight-only ] && grep -q workspace_readwrite || exit 9\n'
                               f'echo "helper says {helper_exit}" >&2\nexit {helper_exit}\n')
        link = self.root / 'bin' / 'agent'
        link.unlink(missing_ok=True)
        link.symlink_to(real)
        return runners.CURSOR.problem(str(link), lambda argv: clients._call(argv), None)

    def test_the_probe_reads_cursors_own_preflight(self):
        with patch.object(runners, '_linux', return_value=True):
            self.assertIsNone(self.probe(0))
            self.assertIn('needs Landlock in the kernel): helper says 2', self.probe(2))
            self.assertIn('cursorsandbox, is not beside', self.probe(None))
            self.assertIn('(exit 9)', self.probe(9))


# What Cursor CLI's switch to the Grok CLI left on the owner's device: Grok's agent-host linked as both of its names (T-d4bx4).
GROK_VERSION = 'grok 2.0.15 (f5c6f2a85b5a, public 1.0.106) [unified]'
STUB = textwrap.dedent('''\
    #!{python}
    import os, sys
    if os.environ.get('FAKE_ASKED'):
        with open(os.environ['FAKE_ASKED'], 'a') as log:
            log.write({who!r} + ' ' + ' '.join(sys.argv[1:]) + '\\n')
    print({help!r} if '--help' in sys.argv else {says!r})
''')


@unittest.skipIf(sys.platform == 'win32', "Cursor CLI never runs on native Windows, and its installer's links are POSIX ones")
class CursorIdentityTests(CursorCase):
    """Another program holding cursor-agent or agent on PATH, as Cursor CLI's switch to the Grok CLI leaves them."""

    def setUp(self):
        super().setUp()
        self.asked = self.root / 'asked.log'
        self.grok = self.stub(self.root / 'grok' / 'bin' / 'agent-host', 'grok', GROK_VERSION, 'Usage: grok [OPTIONS]')
        self.path = self.root / 'path'
        self.path.mkdir()
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': '', 'PATH': str(self.path),
                                      'FAKE_ASKED': str(self.asked)})
        env.start()
        self.addCleanup(env.stop)

    def stub(self, path, who, says, help_text=CURSOR_HELP):
        """A program that logs each question as ``who`` and answers ``says`` to anything but --help."""
        path.parent.mkdir(parents=True, exist_ok=True)
        return executable(path, STUB.format(python=sys.executable, who=who, says=says, help=help_text))

    def install(self, version, home=None):
        """Cursor CLI as its installer keeps it: a folder per version under ~/.local/share/cursor-agent/versions."""
        return self.stub((home or self.home) / '.local/share/cursor-agent/versions' / version / 'cursor-agent', version, version)

    def link(self, name, target, folder=None):
        link = (folder or self.path) / name
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        return link

    def questions(self):
        return self.asked.read_text().splitlines() if self.asked.exists() else []

    def test_another_program_with_its_names_is_passed_over_for_the_newest_cursor_installed(self):
        from imprint.hosted import clients as hosted
        self.link('cursor-agent', self.grok)
        self.link('agent', self.grok)
        oldest = self.install('2026.12.02-5c6ebdc')
        self.install('2026.12.10-bbb5732')
        newest = self.install('2026.12.14-b001b4d')
        later = time.time() + 3600
        os.utime(oldest.parent, (later, later))  # newest by its name, not by when its folder last changed
        self.assertEqual(runners.find(runners.CURSOR), str(newest))
        self.assertEqual(self.questions(), ['grok --version'])  # one program under two names, asked once
        found = self.cursor_found()
        self.assertTrue(found['available'], found)
        self.assertEqual((found['binary'], found['version']), (str(newest), '2026.12.14-b001b4d'))
        self.assertEqual(hosted.binary(hosted.CURSOR, None), str(newest))  # a hosted session starts the same one

    def test_without_cursor_the_reason_names_the_program_that_holds_its_name(self):
        from imprint.hosted import clients as hosted
        self.link('cursor-agent', self.grok)
        self.link('agent', self.grok)
        reason = (f'cursor-agent on PATH is {GROK_VERSION}, not Cursor CLI: '
                  'install Cursor CLI or set dispatch.cursor.command')
        self.assertIsNone(runners.find(runners.CURSOR))
        found = self.cursor_found()
        self.assertFalse(found['available'])
        self.assertEqual(found['reason'], reason)
        with self.assertRaises(LookupError) as missing:
            hosted.binary(hosted.CURSOR, None)
        self.assertIn(reason, str(missing.exception))
        # A program that says nothing is named by its file, whichever name it holds.
        (self.path / 'cursor-agent').unlink()
        silent = executable(self.root / 'grok' / 'silent', '#!/bin/sh\nexit 1\n')
        self.link('agent', silent)
        self.assertEqual(self.cursor_found()['reason'], f'agent on PATH is {os.path.realpath(silent)}, not Cursor CLI: '
                                                        'install Cursor CLI or set dispatch.cursor.command')

    def test_signing_in_names_cursors_own_binary_while_another_program_holds_its_name(self):
        self.link('cursor-agent', self.grok)
        newest = self.install('2026.12.14-b001b4d')
        self.stub(newest, 'cursor', 'Not logged in')
        # Once Cursor CLI has switched its names, its own binary hands a terminal to Grok, as this one does.
        stub = newest.read_text()
        newest.write_text(stub.replace('import os, sys\n', (
            'import os, sys\n'
            "if 'login' in sys.argv and 'CURSOR_AGENT_GROK_HANDOFF' not in os.environ:\n"
            f'    os.execv({str(self.grok)!r}, [{str(self.grok)!r}, *sys.argv[1:]])\n'), 1))
        reason = self.cursor_found()['reason']
        self.assertTrue(reason.startswith('Cursor CLI is not signed in here: run `'), reason)
        self.asked.unlink()
        subprocess.run(['/bin/sh', '-c', reason.split('`')[1]], check=True, capture_output=True, timeout=30)
        self.assertEqual(self.questions(), ['cursor login'])  # `cursor-agent login` would start the other program

    def test_the_sign_in_command_is_one_a_shell_reads_as_it_is_meant(self):
        kept = '/home/a user/.local/share/cursor-agent/versions/2026.12.14-b001b4d/cursor-agent'
        self.assertEqual(runners.CURSOR.login_with(kept), f"CURSOR_AGENT_GROK_HANDOFF=1 '{kept}' login")
        # A link to Cursor CLI on PATH hands a terminal over too.
        self.assertEqual(runners.CURSOR.login_with('/home/me/bin/cursor-agent'),
                         'CURSOR_AGENT_GROK_HANDOFF=1 /home/me/bin/cursor-agent login')
        self.assertEqual(runners.CURSOR.login_with(None), 'cursor-agent login')
        self.assertEqual(runners.CODEX.login_with('/opt/codex'), 'codex login')

    def test_cursor_on_path_is_used_as_it_is_found_there(self):
        self.link('cursor-agent', self.grok)
        linked = self.install('2026.12.10-bbb5732')
        self.install('2026.12.14-b001b4d')
        agent = self.link('agent', linked)
        self.assertEqual(runners.find(runners.CURSOR), str(agent))  # the link on PATH, not the newest install
        self.assertEqual(self.questions(), ['grok --version'])  # Cursor is told by its folder, without asking it
        self.asked.unlink()
        # Installed outside its installer's folder, it is told by what its --version prints.
        elsewhere = self.stub(self.root / 'opt' / 'cursor' / 'cursor-agent', 'opt', '2026.12.14-b001b4d')
        cursor_agent = self.link('cursor-agent', elsewhere)
        self.assertEqual(runners.find(runners.CURSOR), str(cursor_agent))
        self.assertEqual(self.questions(), ['opt --version'])

    def test_a_set_command_is_used_without_looking_further(self):
        self.link('cursor-agent', self.grok)
        self.install('2026.12.14-b001b4d')
        chosen = self.stub(self.root / 'opt' / 'cursor', 'opt', '2026.11.22-e9042b2')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(chosen)}):
            self.assertEqual(runners.find(runners.CURSOR), str(chosen))
            self.assertEqual(self.questions(), [])
            self.assertTrue(self.cursor_found()['available'])
        # One that names another program is still the person's choice, and the reason says what it is.
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CURSOR_COMMAND': str(self.grok)}):
            found = self.cursor_found()
        self.assertEqual((found['binary'], found['available']), (str(self.grok), False))
        self.assertEqual(found['reason'], f'dispatch.cursor.command names {self.grok}, which is {GROK_VERSION}, not '
                                          "Cursor CLI: set it to Cursor CLI's binary, or clear it")

    @unittest.skipUnless(sys.platform.startswith('linux'), "runs the lookup in a Linux shell, as the distribution does")
    def test_in_a_distribution_its_login_shell_finds_cursor_past_another_program(self):
        from imprint.dispatch import wsl
        home = self.root / 'wsl-home'
        bin_dir = home / '.local' / 'bin'
        bin_dir.mkdir(parents=True)
        (home / '.profile').write_text('echo a greeting\nPATH="$HOME/.local/bin:$PATH"\n')
        shells = []

        def run(distro, argv, timeout=30):
            shells.append(argv[:2])
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                  env={'HOME': str(home), 'PATH': '/usr/bin:/bin'})
            if done.returncode:
                raise RuntimeError(done.stderr)
            return done.stdout
        self.link('cursor-agent', self.grok, bin_dir)
        self.link('agent', self.grok, bin_dir)
        with patch.object(wsl, 'run', side_effect=run), patch.object(wsl, 'home', return_value=str(home)):
            found = clients.detect(runners.CURSOR, 'Ubuntu-26.04')
            self.assertEqual(found['reason'], f'cursor-agent on PATH is {GROK_VERSION}, not Cursor CLI: '
                                              'install Cursor CLI or set dispatch.cursor.command')
            self.assertEqual(set(map(tuple, shells)), {('sh', '-lc')})
            linked = self.install('2026.12.10-bbb5732', home)
            newest = self.install('2026.12.14-b001b4d', home)
            later = time.time() + 3600
            os.utime(linked.parent, (later, later))
            self.assertEqual(clients.binary(runners.CURSOR, 'Ubuntu-26.04'), str(newest))
            agent = self.link('agent', linked, bin_dir)
            self.assertEqual(clients.binary(runners.CURSOR, 'Ubuntu-26.04'), str(agent))


class CursorLookupScriptTests(unittest.TestCase):
    def test_the_wsl_profile_probe_carries_the_same_lookup(self):
        go = (REPO / 'cmd' / 'wsl.go').read_text(encoding='utf-8')
        start = go.index('const cursorLookup = `') + len('const cursorLookup = `')
        self.assertEqual(go[start:go.index('`', start)], runners.lookup_script(runners.CURSOR))


class CursorConfigTests(unittest.TestCase):
    def test_a_run_keeps_the_persons_settings_but_never_their_safety_choices(self):
        config = runners.cursor_config(PERSON_CURSOR)
        self.assertEqual(config['approvalMode'], 'allowlist')  # never "unrestricted" (Run Everything)
        self.assertEqual(config['sandbox'], {'mode': 'enabled', 'networkAccess': 'user_config_only'})
        self.assertEqual(config['attribution'], {'attributeCommitsToAgent': False, 'attributePRsToAgent': False})
        self.assertEqual(config['permissions'], {'allow': ['Shell(ls)', 'Mcp(imprint:*)'], 'deny': ['Shell(rm)']})
        self.assertEqual(config['model'], {'modelId': 'gpt-5'})
        self.assertEqual(PERSON_CURSOR['approvalMode'], 'unrestricted')  # the person's own settings are untouched
        self.assertEqual(runners.cursor_config(config)['permissions']['allow'], ['Shell(ls)', 'Mcp(imprint:*)'])

    def test_a_run_without_the_persons_settings_gets_the_safe_ones(self):
        for person in (None, {}, {'permissions': 'bad', 'sandbox': 'bad'}):
            with self.subTest(person=person):
                config = runners.cursor_config(person)
                self.assertEqual(config['version'], 1)
                self.assertEqual(config['approvalMode'], 'allowlist')
                self.assertEqual(config['sandbox'], {'mode': 'enabled'})
                self.assertEqual(config['permissions'], {'allow': ['Mcp(imprint:*)'], 'deny': []})
                self.assertFalse(config['attribution']['attributeCommitsToAgent'])


class CursorRoutingTests(CursorCase):
    def test_a_task_assigned_to_cursor_goes_to_cursor_cli(self):
        three = ['claude-code', 'codex', 'cursor']
        self.assertEqual(clients.for_task({'assignees': ['cursor']}, three, 'here'), 'cursor')
        self.assertEqual(clients.for_task({'assignees': ['cursor@here']}, three, 'here'), 'cursor')
        self.assertIsNone(clients.for_task({'assignees': ['cursor']}, ['claude-code'], 'here'))  # waits
        tasks.assign(self.task, add=['cursor'])
        status.switch('default', True)
        self.assertEqual([(s['id'], s['client']) for s in loop.candidates('default')], [(self.task, 'cursor')])


class CursorRunTests(CursorCase):
    def test_cursor_cli_takes_the_claim_over_with_its_own_settings_and_reaches_review(self):
        before = self.person.read_bytes()
        tasks.assign(self.task, add=['cursor'])
        run = dispatched.run(self.task)

        self.assertEqual(run['client'], 'cursor')
        self.assertEqual(run['outcome'], 'review', run)
        seen = json.loads(self.record.read_text())
        self.assertEqual(seen['argv'], ['-p', '--output-format', 'stream-json', '--sandbox', 'enabled', '--trust',
                                        '--add-dir', str(self.home / '.imprint' / 'tmp' / run['id'])])
        self.assertIn('- Your claim token: ', seen['prompt'])  # on stdin
        self.assertIn("Cursor's sandbox", seen['prompt'])
        self.assertIn('no Co-authored-by trailer', seen['prompt'])
        self.assertEqual(seen['run'], run['id'])
        # Its own settings, beside the run's log, gone once it ended; the person's never written.
        self.assertEqual(Path(seen['config_dir']), dispatched.client_dir_path(run['id']))
        self.assertEqual(seen['config'], runners.cursor_config(PERSON_CURSOR))
        self.assertFalse(dispatched.client_dir_path(run['id']).exists())
        self.assertEqual(self.person.read_bytes(), before)
        claims = [e for e in tasks.history(self.task) if e['kind'] == 'claimed']
        self.assertIn(claims[-1]['session'], tasks.dispatched_sessions())

    def test_a_failed_cursor_session_comments_its_last_message(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            started, process = dispatched.start(self.task, client='cursor')
            self.sandbox = 3  # Starting the run left the old detection cached.
            run = dispatched.watch(started, process)
        self.assertEqual(run['outcome'], 'failed')
        self.assertNotIn('cursor', clients.allowed())
        comment = [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]
        self.assertIn('The Dispatched session (Cursor CLI) ended (exit code 1)', comment['data']['text'])
        self.assertEqual(comment['data']['text'].split('The end of its log:\n\n', 1)[1],
                         'The sandbox refused the test run')
        self.assertFalse(dispatched.client_dir_path(run['id']).exists())

    def test_a_signed_out_cursor_sessions_note_gives_the_sign_in_command_of_the_binary_in_use(self):
        kept = '/home/me/.local/share/cursor-agent/versions/2026.12.14-b001b4d/cursor-agent'
        with patch.dict(os.environ, {'FAKE_MODE': 'signed-out'}):
            started, process = dispatched.start(self.task, client='cursor')
            with patch.object(clients, 'lookup', return_value=runners.Found(kept)):
                run = dispatched.watch(started, process)
        self.assertEqual(run['outcome'], 'failed')
        comment = [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]
        self.assertIn('does not count toward handing the Task to you', comment['data']['text'])
        self.assertIn(f'The Dispatcher starts it again once `CURSOR_AGENT_GROK_HANDOFF=1 {kept} login` has signed it in.',
                      comment['data']['text'])

    def test_cursor_log_tail_falls_back_when_the_final_event_has_no_text(self):
        path = store.log_path('cursor-test')
        path.parent.mkdir(parents=True, exist_ok=True)
        events = [
            {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Earlier message'}]}},
            {'type': 'assistant', 'message': {'content': [{'type': 'tool_use'}]}},
            {'type': 'result', 'result': 'Fallback result'},
        ]
        path.write_text('\n'.join(json.dumps(event) for event in events), encoding='utf-8')
        self.assertEqual(dispatched.log_tail(path, client='cursor'), 'Fallback result')

        events[1]['message']['content'].append({'type': 'text', 'text': 'Final message'})
        path.write_text('\n'.join(json.dumps(event) for event in events), encoding='utf-8')
        path.with_suffix('.last').write_text('Sidecar message', encoding='utf-8')
        self.assertEqual(dispatched.log_tail(path, client='cursor'), 'Sidecar message')


class StripClientsTests(ClientsCase):
    def test_status_returns_while_a_wsl_client_probe_is_still_running(self):
        from imprint.cli_tasks import _dispatch_status_text

        release = threading.Event()
        finished = threading.Event()
        detect = clients.detect

        def detect_client(runner, where):
            if where == 'Ubuntu':
                try:
                    self.assertTrue(release.wait(slack(10)))
                finally:
                    finished.set()
                return {'available': False}
            return detect(runner, where)

        with patch.object(status.folders, 'distributions', return_value=['Ubuntu']), \
             patch.object(clients, 'detect', side_effect=detect_client), \
             patch.object(clients, 'installed', return_value=None):
            try:
                shown = status.status('default', projects=False, refresh=True, client_check_seconds=slack(2))
                self.assertFalse(finished.is_set())
                self.assertEqual(shown['client_checks_pending'], ['Ubuntu'])
                self.assertIn('Client checks incomplete: Ubuntu', _dispatch_status_text(shown))
                self.assertIn('codex', {c['client'] for c in shown['clients']})
                self.assertEqual(shown['next'][0]['client'], 'claude-code')
            finally:
                release.set()
                # Wait for the probe group before restoring its mocks and environment.
                with clients._lock:
                    pass

    def test_the_status_lists_the_clients_with_their_state(self):
        shown = status.status('default', projects=False, refresh=True)
        listed = {c['client']: c for c in shown['clients']}
        self.assertTrue(listed['claude-code']['default'])
        self.assertTrue(listed['codex']['allowed'])
        self.assertEqual(shown['next'][0]['client'], 'claude-code')


if __name__ == '__main__':
    import unittest
    unittest.main()
