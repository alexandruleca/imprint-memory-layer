"""Grok and OpenCode as hosted sessions (ADR 0477): what each is asked and
answers over ACP, what stays of a session's own folder, and whole sessions
in Istaryo's real sandbox with stand-ins (``fake_confined_agent.py``)."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from imprint import hosted, permission_prompts as pp, sandbox
from imprint.dispatch import confined, grok, opencode, run_temp
from imprint.hosted import clients, inside, record, sessions
from test_hosted_sessions import HostedCase, wait_until
from test_sandbox import _runs

STANDIN = Path(__file__).with_name('fake_confined_agent.py')
GROK, OPENCODE = inside.GROK, inside.OPENCODE


class GrokWordsTests(unittest.TestCase):
    def test_a_session_gets_the_model_and_mode_chosen_for_it_and_one_that_goes_on_too(self):
        opened = {'modes': {'currentModeId': 'default'}, 'configOptions': [{'id': 'model', 'currentValue': 'one'}]}
        self.assertEqual(GROK.settle(opened, 's', None, 'agent', False), [])
        self.assertEqual(GROK.settle(opened, 's', 'one', 'agent', False), [])
        self.assertEqual(GROK.settle(opened, 's', 'two', 'plan', True), [
            ('session/set_config_option', {'sessionId': 's', 'configId': 'model', 'value': 'two'}),
            ('session/set_mode', {'sessionId': 's', 'modeId': 'plan'})])
        # One that does not say what it is on is asked all the same: it then works so, or says why it cannot.
        self.assertEqual(GROK.settle({}, 's', None, 'agent', False), [])
        self.assertEqual([method for method, _ in GROK.settle({}, 's', 'two', 'ask', False)], ['session/set_config_option', 'session/set_mode'])

    def test_its_own_mode_names_are_istaryos(self):
        def mode(name):
            return GROK.mode_of({'sessionUpdate': 'current_mode_update', 'currentModeId': name})
        self.assertEqual([mode(name) for name in ('default', 'plan', 'ask', 'bypassPermissions')], ['agent', 'plan', 'ask', None])
        self.assertIsNone(GROK.mode_of({'sessionUpdate': 'agent_message_chunk', 'currentModeId': 'plan'}))

    def test_its_question_goes_back_by_label_and_unreadable_ones_are_left_out(self):
        asked = GROK.asks('_x.ai/ask_user_question', {'questions': [
            {'question': 'Which colour?', 'options': [{'label': 'Red', 'description': 'Warm'}, {'label': 'Blue'}, {'nolabel': 1}]},
            'not one', {'options': []}, {'question': 'Which sizes?', 'multiSelect': True, 'options': [{'label': 'S'}, {'label': 'M'}]}]})
        self.assertEqual([(q['prompt'], q['allowMultiple'], [o['label'] for o in q['options']]) for q in asked.questions],
                         [('Which colour?', False, ['Red', 'Blue']), ('Which sizes?', True, ['S', 'M'])])
        self.assertEqual(asked.answer([[1], [0, 1]]), {'outcome': 'accepted', 'answers': {'Which colour?': ['Blue'], 'Which sizes?': ['S', 'M']}})
        self.assertEqual((asked.skipped, asked.unanswered), ({'outcome': 'cancelled'}, {'outcome': 'cancelled'}))

    def test_its_plan_is_shown_whole_and_only_start_building_approves_it(self):
        params = {'planContent': '---\nname: Tidy\nstatus: x\n---\n1. Sort the imports'}
        self.assertEqual(GROK.plan('_x.ai/exit_plan_mode', params), '**Plan: Tidy**\n\n1. Sort the imports')
        self.assertEqual(GROK.plan('_x.ai/exit_plan_mode', {'planContent': 'Just text'}), 'Just text')
        asked = GROK.asks('_x.ai/exit_plan_mode', params)
        labels = [option['label'] for option in asked.questions[0]['options']]
        self.assertEqual({label: asked.answer([[place]])['outcome'] for place, label in enumerate(labels)},
                         {'Start building': 'approved', 'Change it': 'cancelled', 'Drop it': 'abandoned'})
        self.assertEqual((asked.skipped, asked.unanswered), ({'outcome': 'cancelled'}, {'outcome': 'cancelled'}))

    def test_other_requests_are_not_its_questions(self):
        self.assertIsNone(GROK.asks('_x.ai/something_new', {}))
        self.assertIsNone(OPENCODE.asks('_x.ai/ask_user_question', {'questions': []}))
        self.assertEqual(GROK.plan('session/request_permission', {'planContent': 'x'}), '')


class OpenCodeWordsTests(unittest.TestCase):
    def test_a_session_gets_the_model_and_mode_chosen_for_it(self):
        opened = {'configOptions': [{'id': 'model', 'currentValue': 'acme/one'}, {'id': 'mode', 'currentValue': 'build'}]}
        self.assertEqual(OPENCODE.settle(opened, 's', None, 'agent', False), [])
        self.assertEqual(OPENCODE.settle(opened, 's', 'acme/two#high', 'plan', False), [
            ('session/set_config_option', {'sessionId': 's', 'configId': 'model', 'value': 'acme/two'}),
            ('session/set_config_option', {'sessionId': 's', 'configId': 'mode', 'value': 'plan'})])
        self.assertEqual(OPENCODE.settle({}, 's', None, 'agent', False), [])
        self.assertEqual([params['value'] for _, params in OPENCODE.settle({}, 's', 'acme/two', 'plan', False)], ['acme/two', 'plan'])

    def test_its_modes_are_agents_and_ask_is_none_of_them(self):
        def mode(name):
            return OPENCODE.mode_of({'sessionUpdate': 'config_option_update', 'configOptions': [{'id': 'mode', 'currentValue': name}]})
        self.assertEqual([mode(name) for name in ('build', 'plan', 'reviewer')], ['agent', 'plan', None])
        with self.assertRaises(ValueError):
            clients.check_mode('ask', OPENCODE)

    def test_the_person_is_asked_what_their_rules_have_it_ask_and_a_dispatched_run_is_not(self):
        rules = [{'action': 'shell', 'resource': '*', 'effect': 'ask'}, {'action': 'edit', 'resource': '*.env', 'effect': 'deny'}]
        person = opencode.Person('/o', '/home/me', 'acme/one', '', (), {})
        agents = [{'id': 'build', 'mode': 'primary', 'permissions': rules}, {'id': 'helper', 'mode': 'subagent', 'permissions': rules}]

        def effect(made, action, resource):
            fits = [r for r in made['agents']['build']['permissions'] if r['action'] in (action, '*') and r['resource'] in (resource, '*')]
            return fits[-1]['effect']
        watched, alone = (opencode.settings(person, '/t', agents, watched) for watched in (True, False))
        self.assertEqual((effect(watched, 'shell', 'ls'), effect(watched, 'edit', '*.env')), ('ask', 'deny'))
        self.assertNotEqual(effect(alone, 'shell', 'ls'), 'ask')
        self.assertEqual(effect(watched, 'question', '*'), 'deny')   # ACP has no way to show it


class RecordedCallTests(unittest.TestCase):
    """Tool calls as Grok 2.0.21 and OpenCode 2.5.1 sent them, 2026-12-16."""

    def rows(self, *updates):
        kept = record.Record()
        kept.raw_repeats = True
        for update in updates:
            (kept.tool if update.pop('sessionUpdate', '') == 'tool_call' else kept.tool_update)({'toolCallId': 'call_0', **update})
        tool, *result = kept.since(0)[0]
        return (tool['tool'], tool['detail'], tool['input'], *((entry['text'], entry['error']) for entry in result))

    @staticmethod
    def said(text):
        return [{'type': 'content', 'content': {'type': 'text', 'text': text}}]

    def test_groks_command_is_named_once_it_says_what_it_runs_and_shows_its_output_once(self):
        def grok_ran(text, code):
            raw = {'type': 'Bash', 'output': [1], 'output_for_prompt': text, 'exit_code': code, 'command': 'make', 'truncated': False}
            return self.rows(
                {'sessionUpdate': 'tool_call', 'title': 'run_terminal_command', 'rawInput': {'command': 'make', 'description': 'x'}},
                {'kind': 'execute', 'title': 'Execute `make`', 'content': self.said('x'),
                 'rawInput': {'variant': 'Bash', 'command': 'make', 'description': 'x', 'is_background': False}},
                {'status': 'in_progress', 'content': self.said(''), 'rawOutput': {**raw, 'output_for_prompt': '', 'exit_code': 0}},
                {'kind': 'execute', 'status': 'completed', 'title': 'Execute `make`', 'content': self.said(text), 'rawOutput': raw})
        self.assertEqual(grok_ran('built\n', 0), ('execute', 'make', 'make', ('built\n', False)))
        self.assertEqual(grok_ran('no rule\n', 2), ('execute', 'make', 'make', ('no rule\nExit code 2', True)))
        self.assertEqual(grok_ran('', 0)[3], ('No output.', False))   # nothing said: not its raw output as JSON

    def test_groks_mcp_tool_shows_what_the_tool_was_given_and_said(self):
        given = {'variant': 'MCPTool', 'tool_name': 'imprint__search', 'tool_input': {'query': 'x'}}
        self.assertEqual(self.rows(
            {'sessionUpdate': 'tool_call', 'title': 'use_tool', 'rawInput': {'tool_name': 'imprint__search', 'tool_input': {'query': 'x'}}},
            {'kind': 'other', 'title': 'imprint__search', 'rawInput': given},
            {'kind': 'other', 'status': 'completed', 'title': 'imprint__search', 'rawInput': given,
             'rawOutput': {'type': 'MCP', 'tool_name': 'search', 'server_name': 'imprint', 'output': {'OkayOutput': 'found it'}}}),
            ('other', 'imprint__search', '{"query": "x"}', ('found it', False)))

    def test_opencodes_calls_are_named_by_what_they_do_once_they_say_it(self):
        shell = self.rows(
            {'sessionUpdate': 'tool_call', 'name': 'shell', 'title': 'shell', 'kind': 'execute', 'status': 'pending', 'rawInput': {'cwd': '/w'}},
            {'status': 'in_progress', 'kind': 'execute', 'title': 'echo last', 'rawInput': {'command': 'echo last', 'description': 'x', 'cwd': '/w'}},
            {'status': 'completed', 'content': self.said('last\n'), 'rawOutput': {'metadata': {'status': 'completed', 'truncated': False, 'exit': 0}}})
        self.assertEqual(shell, ('execute', 'echo last', 'echo last', ('last\n', False)))
        failed = self.rows(
            {'sessionUpdate': 'tool_call', 'name': 'shell', 'title': 'false', 'kind': 'execute', 'status': 'pending', 'rawInput': {'command': 'false'}},
            {'status': 'completed', 'content': [], 'rawOutput': {'metadata': {'exit': 1}}})
        self.assertEqual(failed[3], ('Exit code 1', True))
        fetched = self.rows(
            {'sessionUpdate': 'tool_call', 'name': 'webfetch', 'title': 'webfetch', 'kind': 'fetch', 'status': 'pending', 'rawInput': {}},
            {'status': 'in_progress', 'kind': 'fetch', 'title': 'webfetch', 'rawInput': {'url': 'https://docs.example.com/a', 'format': 'text'}},
            {'status': 'completed', 'content': self.said('{}'), 'rawOutput': {'metadata': {'truncated': False}}})
        self.assertIn('https://docs.example.com/a', f'{fetched[1]} {fetched[2]}')


class RecordedRequestTests(unittest.TestCase):
    """What the person is shown of each client's permission requests."""
    GROK = [{'optionId': 'a', 'kind': 'allow_always', 'name': 'Yes, allow edits in w/ and memory for this session'},
            {'optionId': 'b', 'kind': 'allow_once', 'name': 'Yes, proceed'},
            {'optionId': 'c', 'kind': 'reject_once', 'name': 'No, and tell Grok what to do differently'},
            {'optionId': 'd', 'kind': 'reject_always', 'name': "No, and don't ask again for this command"}]
    OPENCODE = [{'optionId': 'once', 'kind': 'allow_once', 'name': 'Allow once'}, {'optionId': 'always', 'kind': 'allow_always', 'name': 'Always allow'},
                {'optionId': 'reject', 'kind': 'reject_once', 'name': 'Reject'}]

    def shown(self, client, call, options):
        return pp.hosted_permission({'session': 'ab12', 'client': client, 'project': 'shop', 'cwd': '/w'}, call, options, ends=True)

    def test_a_grok_edit_shows_the_file_and_its_text_and_always_in_groks_words(self):
        shown = self.shown('grok', {'toolCallId': 'c', 'title': 'Write `a.py`', 'kind': 'edit',
                                    'rawInput': {'variant': 'Write', 'file_path': '/w/a.py', 'content': 'TAX = 0.2'}}, self.GROK)
        self.assertEqual((shown['tool'], shown['preview']), ('Write', '/w/a.py\nTAX = 0.2'))
        self.assertEqual((shown['always'], shown['allowlist']), ('Yes, allow edits in w/ and memory for this session', []))
        self.assertEqual(pp.check_answer(shown, {'decision': 'allow_always'}), {'decision': 'allow_always'})

    def test_opencodes_bare_always_says_it_ends_with_the_session(self):
        shown = self.shown('opencode', {'toolCallId': 'c', 'name': 'shell', 'title': 'echo last', 'kind': 'execute', 'status': 'pending',
                                        'rawInput': {'command': 'echo last', 'description': 'Say it', 'cwd': '/w'}}, self.OPENCODE)
        self.assertEqual((shown['tool'], shown['preview'], shown['description']), ('Shell', 'echo last', 'Say it'))
        self.assertEqual(shown['always'], 'Always allow requests like this (in this session only)')

    def test_an_mcp_tools_input_is_shown_and_a_secret_in_it_is_not(self):
        token = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'
        for client, call in (('opencode', {'title': 'mail_send', 'kind': 'other', 'rawInput': {'to': 'x', 'key': token}}),
                             ('grok', {'title': 'mail__send', 'kind': 'other', 'rawInput': {'variant': 'MCPTool', 'tool_input': {'to': 'x', 'key': token}}})):
            shown = self.shown(client, call, self.OPENCODE)
            self.assertTrue(shown['preview'].startswith('{"to": "x", "key": "[REDACTED'), shown['preview'])

    def test_without_an_always_of_its_own_none_is_offered(self):
        shown = self.shown('grok', {'title': 'Execute `ls`', 'kind': 'execute', 'rawInput': {'command': 'ls'}}, self.GROK[1:])
        self.assertEqual((shown['always'], shown['suggestions']), (None, []))
        with self.assertRaises(ValueError):
            pp.check_answer(shown, {'decision': 'allow_always'})


@unittest.skipIf(sys.platform == 'win32', 'a POSIX shell runs it')
class KeepTests(unittest.TestCase):
    """What stays of a session's own folder: an agent could write all of it."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.top, self.secret = self.root / 'own', self.root / 'secret'
        (self.top / 'a' / 'b').mkdir(parents=True)
        self.secret.mkdir()
        (self.secret / 'key').write_text('k3y')
        (self.top / 'a' / 'b' / 'talk').write_text('talk')
        (self.top / 'a' / 'log').write_text('k3y')
        (self.top / '.hidden').write_text('k3y')

    def keep(self, *paths):
        return subprocess.run(['sh', '-c', inside.KEEP, 'sh', str(self.top), *paths], capture_output=True, text=True)

    def left(self):
        return sorted(str(path.relative_to(self.top)) for path in self.top.rglob('*') if not path.is_dir())

    def test_only_the_named_paths_stay_and_optional_ones_may_be_missing(self):
        (self.top / 'shut').mkdir()
        (self.top / 'shut' / 'x').write_text('x')
        (self.top / 'shut').chmod(0o000)
        done = self.keep('a/b', '?a/none', '?also/none')
        self.assertEqual((done.returncode, done.stderr, self.left()), (0, '', ['a/b/talk']))
        self.assertEqual(self.keep('a/b/talk').returncode, 0)   # once more, as after a reopening
        self.assertEqual(self.left(), ['a/b/talk'])
        self.assertEqual((self.keep().returncode, list(self.top.iterdir())), (0, []))

    def test_a_required_path_that_is_missing_or_a_link_anywhere_on_its_way_fails(self):
        (self.top / 'link').symlink_to(self.secret)
        (self.top / 'a' / 'key').symlink_to(self.secret / 'key')
        for way in ('a/none', 'link', 'link/key', 'a/key', '?link', '?a/key', '?link/key', 'a/b/talk/more'):
            done = self.keep(way)
            self.assertNotEqual(done.returncode, 0, way)
            self.assertIn('is not there', done.stderr)
        self.assertEqual((self.secret / 'key').read_text(), 'k3y')

    def test_a_link_inside_what_stays_is_kept_as_a_link_and_one_for_the_folder_itself_is_refused(self):
        (self.top / 'a' / 'b' / 'out').symlink_to(self.secret)
        (self.top / '.kept').symlink_to(self.secret)
        self.assertEqual(self.keep('a/b').returncode, 0)
        self.assertTrue((self.top / 'a' / 'b' / 'out').is_symlink())
        self.assertEqual((self.secret / 'key').read_text(), 'k3y')
        elsewhere = self.root / 'other'
        elsewhere.symlink_to(self.secret)
        self.top = elsewhere
        self.assertNotEqual(self.keep().returncode, 0)
        self.assertTrue((self.secret / 'key').exists())


class OfferTests(unittest.TestCase):
    def offer(self, client, listed=(), why=None, fails=None):
        def attempt(call, shown, attempt_):
            if why:
                return why
            return attempt_('/work', '/tmp')
        with patch.object(inside, 'binary', return_value='/bin/x'), patch.object(client.__class__, 'unsupported', return_value=None), \
                patch.object(confined, 'tried', attempt), patch.dict(clients._models, clear=True), \
                patch.object(client.__class__, '_models', side_effect=fails, return_value=list(listed)):
            return client.offer(None)

    def test_the_form_hears_whether_a_model_has_to_be_chosen_and_why_it_cannot_start(self):
        one, two = {'id': 'a/1', 'name': 'a/1', 'current': True}, {'id': 'a/2', 'name': 'a/2', 'current': False}
        self.assertEqual(self.offer(OPENCODE, [one, two]), {'models': [one, two], 'choice': False, 'reason': None})
        self.assertEqual(self.offer(OPENCODE, [two]), {'models': [two], 'choice': True, 'reason': None})
        self.assertEqual(self.offer(OPENCODE, [])['reason'], 'OpenCode cannot start here: it can use no model here: sign in with `opencode auth login`')
        self.assertEqual(self.offer(GROK, why='no Landlock'), {'models': [], 'choice': False, 'reason': 'Grok cannot start here: no Landlock'})

    def test_outside_wsl_on_windows_neither_is_offered(self):
        with patch.object(sys, 'platform', 'win32'):
            for client in (GROK, OPENCODE):
                self.assertIn('run inside WSL on Windows', client.unsupported(None))


class SignInEndTests(unittest.TestCase):
    def test_a_session_ends_shortly_before_its_sign_in_does_so_it_is_never_renewed_inside(self):
        session = sessions.Session(GROK, 'shop', 'default', None, None)
        now = time.time()
        self.assertFalse(session.signed_out(now))
        for ends, over in ((None, False), (now + sessions.SIGN_IN_SPARE + 5, False), (now + sessions.SIGN_IN_SPARE - 5, True), (now - 5, True)):
            session.started = clients.Start(['x'], True, '', None, ends)
            self.assertEqual(session.signed_out(now), over, ends)
        session.state = 'ended'
        self.assertFalse(session.signed_out(now))

    def test_opencode_says_when_the_sign_in_for_its_model_ends(self):
        def entry(provider, **value):
            return {'id': provider, 'integrationID': provider, 'value': {'type': 'oauth', 'access': 'a', 'refresh': 'r', **value}}
        later, person = int(time.time()) + 7200, opencode.Person('/o', '/home/me', 'acme/one', '', (), {'config': '/c', 'cache': '/h'})
        for given, ends in (([entry('acme', expires=later * 1000), entry('other', expires=(later + 60) * 1000)], later),
                            ([{'id': 'k', 'integrationID': 'acme', 'value': {'type': 'api', 'key': 'k'}}], None),
                            ([entry('other', expires=later * 1000)], None), ([], None)):
            with patch.object(opencode, '_run'), patch.object(opencode, '_ask', return_value=json.dumps(given)):
                self.assertEqual(opencode.borrow(person, '/t'), ends and later)


@unittest.skipUnless(_runs(), 'needs bubblewrap and leave to make its namespaces')
class InsideCase(HostedCase):
    """Whole sessions: everything but the client itself is the real thing."""

    def setUp(self):
        # The sandbox gives a session a /tmp of its own: what these use must lie elsewhere.
        outside = patch.object(tempfile, 'tempdir', '/var/tmp')
        outside.start()
        self.addCleanup(outside.stop)
        super().setUp()
        self.home = self.data.parent / 'home'
        env = {'HOME': str(self.home), 'IMPRINT_DISPATCH_GROK_COMMAND': '', 'IMPRINT_DISPATCH_OPENCODE_COMMAND': '', 'A_SECRET': 'x',
               'IMPRINT_QDRANT_NO_SPAWN': '1', 'IMPRINT_QDRANT_PORT': '1', 'SSH_AUTH_SOCK': '/x',
               'PATH': os.pathsep.join((str(self.home / 'bin'), '/usr/bin', '/bin'))}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for variable in ('GROK_HOME', 'OPENCODE_CONFIG_DIR', *(variable for variable, _ in opencode.FOLDERS.values())):
            os.environ.pop(variable, None)   # patch.dict puts it back
        models = patch.dict(clients._models, clear=True)
        models.start()
        self.addCleanup(models.stop)
        (self.home / 'bin').mkdir(parents=True)
        (self.home / '.ssh').mkdir()
        for name in ('private.txt', '.netrc', '.ssh/id_ed25519'):
            (self.home / name).write_text('mine')
        self.grok, self.settings = self.home / '.grok', self.home / '.config' / 'opencode'
        self.signs = self.home / '.local' / 'share' / 'opencode'
        for folder in (self.grok, self.settings, self.signs):
            folder.mkdir(parents=True)
        for name in ('grok', 'opencode'):
            path = self.home / 'bin' / name
            path.write_text(f'#!{sys.executable}\n' + STANDIN.read_text(encoding='utf-8'), encoding='utf-8')
            path.chmod(0o755)
        (self.grok / 'config.toml').write_text('models = {default = "one"}\nui = {permission_mode = "always-approve"}\n')
        self.sign_in(days=30)
        (self.settings / 'opencode.json').write_text(json.dumps({'model': {'providerID': 'acme', 'model': 'one'},
                                                                 'permissions': [{'action': 'shell', 'resource': '*', 'effect': 'ask'}]}))
        (self.signs / 'auth.json').write_text(json.dumps([{'id': 'a', 'integrationID': 'acme', 'label': 'x', 'active': True, 'value': {
            'type': 'oauth', 'access': 'acc', 'refresh': 'k3y-of-the-person', 'expires': 4_000_000_000_000}}]))
        self.before = {path: path.read_bytes() for path in self.home.rglob('*') if path.is_file()}

    def sign_in(self, **lasts):
        ends = (datetime.now(timezone.utc) + timedelta(**lasts)).isoformat()
        (self.grok / 'auth.json').write_text(json.dumps({'a': {'key': 'k3y-of-the-person', 'auth_mode': 'oidc', 'expires_at': ends}}))

    def own(self, sid) -> Path:
        return self.home / '.imprint' / 'tmp' / sid

    def replies(self, session) -> list[str]:
        return [entry['text'] for entry in self.entries(session) if entry['kind'] == 'reply']

    def say(self, session, text) -> str:
        """The session's reply to a message that needs no answer of the person's."""
        before = len(self.replies(session))
        session.send(text)
        wait_until(lambda: len(self.replies(session)) > before, what=f'a reply to {text}')
        self.wait_state(session, 'waiting')
        return self.replies(session)[-1]

    def answer(self, session, given) -> dict:
        [prompt] = wait_until(lambda: session.view()['prompts'], what='the request')
        self.assertEqual(pp.answer(self.data, prompt['id'], given, settle=5), {'state': 'delivered'})
        return prompt

    def meta(self, sid) -> dict:
        return json.loads((self.data / 'hosted' / f'{sid}.json').read_text(encoding='utf-8'))

    def left(self, sid) -> list[str]:
        return sorted(str(path.relative_to(self.own(sid))) for path in self.own(sid).rglob('*') if not path.is_dir())


class TaskWorktreeTests(InsideCase):
    def git(self, *args, cwd=None):
        return subprocess.check_output(['git', *args], cwd=cwd or self.project_dir, text=True).strip()

    def setUp(self):
        super().setUp()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Agent')
        self.git('config', 'user.email', 'agent@example.test')
        self.git('commit', '-qm', 'Base', '--allow-empty')
        self.remote = self.data.parent / 'remote.git'
        self.git('init', '--bare', '-q', str(self.remote))
        self.git('remote', 'add', 'origin', str(self.remote))
        self.git('push', '-q', '-u', 'origin', 'main')

    def test_both_clients_commit_in_their_task_tree_and_keep_unpublished_work(self):
        from imprint import tasks
        from imprint.api import app
        from dashboard_client import dashboard_client
        api = dashboard_client(app)
        for client in ('grok', 'opencode'):
            with self.subTest(client=client):
                task = tasks.create('Document the change', project='shop', status='ready', acceptance=['Commit the file'])
                started = api.post('/api/agents/hosted', json={'task': task['id'], 'client': client})
                self.assertEqual(started.status_code, 200, started.text)
                view = started.json()['session']
                self.assertEqual(view['client'], client + '-hosted')
                session = sessions.get(view['id'])
                self.wait_state(session, 'waiting', 60)
                checkout = Path(session.place['path'])
                self.assertNotEqual(checkout, self.project_dir)
                branch = self.git('branch', '--show-current', cwd=checkout)
                self.assertTrue(branch.startswith(f"task/{task['id'][2:]}-"), branch)
                first = json.loads(self.say(session, 'who'))['said'][0]
                self.assertIn(f'task_edit(action="claim", task="{task["id"]}"', first)
                self.assertIn(branch, first)
                def board(**params):
                    return self.say(session, 'board: ' + json.dumps(params))

                board(action='name', name='quill')
                claim = board(action='claim', task=task['id'])
                self.assertIn(f"Claimed {task['id']}", claim)
                self.assertEqual(tasks.get(task['id'])['holder']['client'], client)
                session.send('run: echo changed > note && git add note && git commit -qm change')
                self.answer(session, {'decision': 'allow'})
                self.wait_state(session, 'waiting')
                tip = self.git('rev-parse', 'HEAD', cwd=checkout)
                self.assertNotEqual(tip, self.git('rev-parse', 'HEAD'), self.entries(session)[-2:])
                self.assertFalse((self.project_dir / 'note').exists())
                checkpoint = board(action='checkpoint', task=task['id'], text='committed', branch=branch, commit=tip)
                self.assertEqual(tasks.handoff(task['id'])['commit'], tip, checkpoint)
                if client == 'grok':
                    self.git('push', '-q', 'origin', branch, cwd=checkout)
                moved = board(action='move', task=task['id'], status='Review')
                self.assertEqual(tasks.get(task['id'])['status'], 'review', moved)
                session.stop()
                self.assertTrue(session.finished.wait(30))
                self.assertEqual(checkout.exists(), client != 'grok')


    def test_dirty_and_locked_worktrees_survive_and_idle_clean_ones_go(self):
        from imprint import tasks
        from imprint.hosted import from_task
        for reason in ('dirty', 'locked', 'clean'):
            with self.subTest(reason=reason):
                task = tasks.create(reason, project='shop', status='ready', acceptance=['ok'])
                session = sessions.get(from_task.start(task['id'], client='grok')['id'])
                self.wait_state(session, 'waiting', 60)
                path = Path(session.place['path'])
                if reason == 'dirty':
                    (path / 'untracked').write_text('keep')
                elif reason == 'locked':
                    self.git('worktree', 'lock', str(path))
                session.stop()
                self.assertTrue(session.finished.wait(30))
                self.assertEqual(path.exists(), reason != 'clean')
                if reason != 'locked':
                    again = sessions.get(sessions.reopen(session.id)['id'])
                    self.wait_state(again, 'waiting', 60)
                    self.assertEqual(Path(again.place['path']), path)
                    if reason == 'dirty':
                        self.assertEqual((path / 'untracked').read_text(), 'keep')
                    again.stop()
                    self.assertTrue(again.finished.wait(30))
                    self.assertEqual(path.exists(), reason == 'dirty')

    def test_failed_launch_leaves_an_existing_checkout_alone_and_releases_a_new_one(self):
        from imprint import tasks
        from imprint.hosted import from_task
        task = tasks.create('occupied', project='shop', status='ready', acceptance=['ok'])
        branch = 'task/' + task['id'][2:] + '-mine'
        self.git('switch', '-qc', branch)
        local = self.project_dir / 'mine'
        local.write_text('leave me here')
        with self.assertRaises(LookupError):
            from_task.start(task['id'], client='grok')
        self.assertEqual(local.read_text(), 'leave me here')
        self.assertEqual(self.git('branch', '--show-current'), branch)
        fresh = tasks.create('new', project='shop', status='ready', acceptance=['ok'])
        self.git('switch', '-q', 'main')
        with patch.object(inside.Grok, 'start', side_effect=LookupError('no tools')):
            with self.assertRaisesRegex(LookupError, 'no tools'):
                from_task.start(fresh['id'], client='grok')
        self.assertEqual(len(self.git('worktree', 'list').splitlines()), 1)
        self.assertEqual(local.read_text(), 'leave me here')


class WholeSessionTests(InsideCase):
    KEPT = {'grok': ['.grok/daemon/run/istaryo/data.sqlite', '.grok/daemon/run/istaryo/sessions/ses_1', '.grok/sessions/ses_1'],
            'opencode': ['conversation.json']}

    def test_each_works_in_the_sandbox_asks_the_person_and_goes_on_after_it_was_closed(self):
        for name, client, model, always in (('grok', GROK, 'two', "Yes, and don't ask again for bash commands (in this session only)"),
                                            ('opencode', OPENCODE, 'acme/two', 'Always allow requests like this (in this session only)')):
            with self.subTest(name):
                session = self.start('look', client=name, model=model, mode='plan')
                self.wait_state(session, 'waiting', 60)
                seen = json.loads(self.replies(session)[-1])
                self.assertEqual((seen['cwd'], seen['here'], seen['outside'], seen['marks']), (str(self.project_dir), True, False, []))
                self.assertEqual(seen['keys'], [])
                self.assertEqual((seen['model'], seen['mode'], seen['temp']), (model, 'plan', str(self.own(session.id))))
                self.assertTrue(seen['signed'])
                self.assertFalse(seen['renewed'] and name == 'grok')   # shown, never written
                view = session.view()
                self.assertEqual((view['sandbox'], view['title'], view['mode'], view['model']), (True, f'{name} title', 'plan', model))
                self.assertTrue(view['notice'].startswith(inside.NOTICE), view['notice'])
                self.assertIn("of MCP servers it has only Istaryo's", view['notice'])
                self.assertEqual(self.meta(session.id)['own_folder'], 'open')

                session.send('run: echo one; touch run.txt')
                prompt = self.answer(session, {'decision': 'allow_always'})
                self.assertEqual((prompt['client'], prompt['tool'], prompt['preview']), (name, 'Shell', 'echo one; touch run.txt'))
                self.assertEqual((prompt['always'], prompt['allowlist']), (always, []))
                self.wait_state(session, 'waiting')
                result = [entry for entry in self.entries(session) if entry['kind'] == 'result'][-1]
                self.assertEqual((result['text'], (self.project_dir / 'run.txt').exists()), ('one\n', True))
                session.send('run: touch never.txt')
                self.answer(session, {'decision': 'deny'})
                self.wait_state(session, 'waiting')
                self.assertFalse((self.project_dir / 'never.txt').exists())
                self.assertNotIn('Never again', self.replies(session))   # the button said once

                hosted.stop(session.id)
                self.wait_state(session, 'ended', 60)
                self.assertEqual(self.left(session.id), self.KEPT[name])
                for path in self.own(session.id).rglob('*'):
                    self.assertFalse(path.is_file() and 'k3y-of-the-person' in path.read_text(), path)
                self.assertEqual(self.meta(session.id)['own_folder'], 'kept')

                sessions._sessions.clear()   # as after a restart of the server
                self.assertTrue(hosted.conversation(session.id)['session']['reopenable'])
                hosted.reopen(session.id)
                again = hosted.get(session.id)
                self.wait_state(again, 'waiting', 60)
                who = json.loads(self.say(again, 'who'))
                self.assertEqual(who, {'session': 'ses_1', 'model': model,
                                       'said': ['look', 'run: echo one; touch run.txt', 'run: touch never.txt']})
                hosted.stop(session.id)
                self.wait_state(again, 'ended', 60)
                self.assertEqual(self.left(session.id), self.KEPT[name])
        for path, text in self.before.items():
            self.assertEqual(path.read_bytes(), text, path)

    def test_a_question_and_a_plan_of_groks_are_answered_on_the_dashboard(self):
        session = self.start('ask', client='grok')
        prompt = self.answer(session, {'decision': 'answer', 'answers': [{'options': [1]}, {'options': [0, 2]}]})
        self.assertEqual([(q['question'], q['multi']) for q in prompt['questions']], [('Which colour?', False), ('Which sizes?', True)])
        self.assertEqual(prompt['questions'][0]['options'], [{'label': 'Red', 'description': 'Warm'}, {'label': 'Blue', 'description': 'Cold'}])
        self.wait_state(session, 'waiting')
        self.assertEqual(json.loads(self.replies(session)[-1]), {'outcome': 'accepted', 'answers': {'Which colour?': ['Blue'], 'Which sizes?': ['S', 'L']}})
        session.send('plan')
        self.answer(session, {'decision': 'answer', 'answers': [{'options': [0]}]})
        self.wait_state(session, 'waiting')
        self.assertEqual(json.loads(self.replies(session)[-1]), {'outcome': 'approved'})
        self.assertIn('**Plan: Tidy**\n\n1. Sort the imports', self.replies(session))

    def test_what_keeps_one_from_starting_is_said_and_nothing_of_it_stays(self):
        self.sign_in(minutes=5)
        (self.signs / 'auth.json').write_text(json.dumps([{'id': 'a', 'integrationID': 'acme', 'value': {
            'type': 'oauth', 'access': 'acc', 'refresh': 'r', 'expires': 1}}]))
        for client, why in (('grok', 'Grok cannot start here: its sign-in ends on'), ('opencode', 'OpenCode cannot start here: its sign-in to acme')):
            with self.assertRaisesRegex(LookupError, why):
                hosted.start('shop', 'hi', client=client)
        with patch.object(sandbox, 'check', return_value='the home folder can be read from in there'), \
                self.assertRaisesRegex(LookupError, 'the home folder can be read'):
            self.sign_in(days=30)
            hosted.start('shop', 'hi', client='grok')
        self.assertEqual((sessions._sessions, list((self.data / 'hosted').glob('*.json'))), ({}, []))
        self.assertEqual(list((self.home / '.imprint' / 'tmp').glob('*')), [])

    def test_the_form_hears_of_each_with_its_models(self):
        found = {client['client']: client for client in clients.found_at(None)}
        self.assertEqual({name: (client['available'], client['sandbox'], client['modes']) for name, client in found.items()}, {
            'cursor': (True, False, ['agent', 'plan', 'ask']), 'grok': (True, True, ['agent', 'plan', 'ask']), 'opencode': (True, True, ['agent', 'plan']),
            # Not installed in this test's home (ADR 0512).
            'claude-code': (False, False, ['agent', 'plan']), 'codex': (False, False, ['agent', 'plan'])})
        self.assertEqual(GROK.offer(None), {'models': [{'id': 'one', 'name': 'one', 'current': True}, {'id': 'two', 'name': 'two', 'current': False}],
                                            'choice': False, 'reason': None})
        self.assertEqual([(model['id'], model['current']) for model in OPENCODE.offer(None)['models']], [('acme/one', True), ('acme/two', False)])
        (self.home / 'bin' / 'grok').unlink()
        missing = next(client for client in clients.found_at(None) if client['client'] == 'grok')
        self.assertEqual((missing['missing'], missing['available']), (True, False))
        self.assertIn('Grok was not found on this device', missing['reason'])
        self.assertEqual(list((self.home / '.imprint' / 'tmp').glob('*')), [])

    def test_a_main_checkout_is_said_to_take_no_commits_and_a_linked_worktree_takes_them(self):
        def git(folder, *words):
            subprocess.run(['git', '-C', str(folder), '-c', 'user.name=t', '-c', 'user.email=t@t', *words], check=True, capture_output=True)
        git(self.project_dir, 'init', '-q')
        git(self.project_dir, 'commit', '-q', '--allow-empty', '-m', 'x')
        session = self.start('run: git -c user.name=t -c user.email=t@t commit -q --allow-empty -m y && echo made', client='grok')
        self.assertIn('it cannot commit here', session.view()['notice'])
        self.answer(session, {'decision': 'allow'})
        self.wait_state(session, 'waiting')
        self.assertNotIn('made', [e for e in self.entries(session) if e['kind'] == 'result'][-1]['text'])
        self.assertEqual(inside._repository(str(self.project_dir)), (str(self.project_dir / '.git'), inside.NO_COMMITS))
        linked = self.project_dir.parent / 'linked'
        git(self.project_dir, 'worktree', 'add', '-q', str(linked))
        self.assertEqual(inside._repository(str(linked)), (str(self.project_dir / '.git'), inside.BESIDE_MAIN))
        git(linked, 'switch', '-q', '-c', 'work/linked')
        self.assertEqual(inside._repository(str(linked)), (str(self.project_dir / '.git'), ''))
        git(linked, 'switch', '-q', '--detach')
        self.assertEqual(inside._repository(str(linked)), (str(self.project_dir / '.git'), ''))
        self.assertEqual(inside._repository(str(self.home)), ('', ''))


class EndingTests(InsideCase):
    """A session ends once, whoever asks for it and whenever."""

    def test_one_whose_client_exits_as_it_is_reopened_is_put_away_once_and_can_be_reopened_again(self):
        for name, kept in WholeSessionTests.KEPT.items():
            with self.subTest(name):
                session = self.start(client=name)
                self.wait_state(session, 'waiting', 60)
                hosted.stop(session.id)
                self.wait_state(session, 'ended', 60)
                calls, put_away = [], type(session.client).put_away

                def slowly(client, *args):
                    calls.append(args)
                    time.sleep(.5)   # the other thread that hears of the end would come meanwhile
                    return put_away(client, *args)
                with patch.object(type(session.client), 'put_away', slowly), patch.dict(os.environ, {'FAKE_EXIT': '3'}):
                    hosted.reopen(session.id)
                    failed = hosted.get(session.id)
                    self.wait_state(failed, 'ended', 60)
                    time.sleep(.6)
                self.assertIn(failed.outcome, ('failed', 'exited'))
                self.assertEqual((len(calls), self.left(session.id), self.meta(session.id)['own_folder']), (1, kept, 'kept'))
                hosted.reopen(session.id)
                self.wait_state(hosted.get(session.id), 'waiting', 60)
                hosted.stop(session.id)

    def test_one_stopped_while_it_is_made_ready_starts_nothing_and_leaves_nothing(self):
        check = sandbox.check

        def stopped(*args, **options):
            [session] = sessions.running()
            session.stop()
            self.assertEqual(session.view()['state'], 'stopping')
            return check(*args, **options)
        with patch.object(sandbox, 'check', stopped):
            view = hosted.start('shop', 'hi', client='grok')
        session = hosted.get(view['id'])
        self.assertEqual((view['state'], session.outcome, session.proc), ('ended', 'stopped', None))
        self.assertIn('You stopped this session. 1 waiting message was not sent.', self.entries(session)[-1]['text'])
        self.assertEqual((self.meta(session.id)['own_folder'], self.own(session.id).exists()), ('gone', False))

    def test_a_folder_that_could_not_be_removed_is_not_said_to_be_gone(self):
        with patch.object(run_temp, 'remove', return_value=False), patch.object(sandbox, 'check', return_value='not here'):
            with self.assertRaises(LookupError):
                hosted.start('shop', 'hi', client='grok')
        [path] = (self.data / 'hosted').glob('*.json')
        sid = path.stem
        self.assertEqual((self.meta(sid)['own_folder'], self.own(sid).exists()), ('open', True))
        with patch.object(run_temp, 'remove', return_value=False):
            sessions.tidy()
        self.assertEqual(self.meta(sid)['own_folder'], 'open')
        sessions.tidy()
        self.assertEqual((self.meta(sid)['own_folder'], self.own(sid).exists()), ('gone', False))

    def test_a_conversation_too_long_to_keep_is_read_no_further_and_an_earlier_one_stays(self):
        session = self.start(client='opencode')
        self.wait_state(session, 'waiting', 60)
        read, run = [], confined.run

        def seen(where, argv, *args, **options):
            said = run(where, argv, *args, **options)
            read.append(len(said))
            return said
        with patch.object(inside, 'EXPORT_MOST', 20), patch.object(confined, 'run', seen):
            hosted.stop(session.id)
            self.wait_state(session, 'ended', 60)
        self.assertEqual((max(read), self.meta(session.id)['own_folder'], self.own(session.id).exists()), (21, 'gone', False))


class FolderTests(InsideCase):
    def ended(self, name='grok'):
        session = self.start(client=name)
        self.wait_state(session, 'waiting', 60)
        hosted.stop(session.id)
        self.wait_state(session, 'ended', 60)
        return session

    def test_what_a_server_that_ended_early_left_is_put_away_at_its_next_start(self):
        for name, kept in WholeSessionTests.KEPT.items():
            session = self.start(client=name)
            self.wait_state(session, 'waiting', 60)
            session.proc.kill()   # with its server, which records no end
            sessions._sessions.clear()
            path = self.data / 'hosted' / f'{session.id}.json'
            wait_until(session.finished.is_set, 60, 'its threads to end')
            meta = {**json.loads(path.read_text()), 'own_folder': 'open', 'pid': None}
            path.write_text(json.dumps(meta))
            sessions.tidy()
            self.assertEqual(self.meta(session.id)['own_folder'], 'kept')
            self.assertEqual(self.left(session.id), kept)

    def test_after_a_month_the_folder_goes_and_the_session_says_it_cannot_be_reopened(self):
        session = self.ended()
        sessions._sessions.clear()
        soon = self.meta(session.id)['ended_at'] + inside.KEPT_DAYS * 86400
        sessions.tidy(soon - 60)
        self.assertTrue(self.own(session.id).exists())
        sessions.tidy(soon + 60)
        self.assertFalse(self.own(session.id).exists())
        self.assertFalse(hosted.conversation(session.id)['session']['reopenable'])
        with self.assertRaisesRegex(ValueError, 'no longer kept'):
            hosted.reopen(session.id)

    def test_a_reopening_that_fails_leaves_it_to_be_reopened(self):
        for name in ('grok', 'opencode'):
            session = self.ended(name)
            kept = self.left(session.id)
            sessions._sessions.clear()
            with patch.object(sessions.Session, 'launch', autospec=True, side_effect=self.launched_and_failed):
                with self.assertRaisesRegex(OSError, 'no process'):
                    hosted.reopen(session.id)
            self.assertEqual((self.left(session.id), self.meta(session.id)['own_folder']), (kept, 'kept'))
            hosted.reopen(session.id)
            self.wait_state(hosted.get(session.id), 'waiting', 60)
            hosted.stop(session.id)

    @staticmethod
    def launched_and_failed(session):
        session.place = {'project': 'shop', 'path': session_path(session), 'distro': None, 'cwd': session_path(session)}
        session.client.start(clients.binary(session.client, None), session.place, session_id=session.id, model=None, task=False, again=session.load_id)
        session.own_folder = 'open'
        raise OSError('no process')

    def test_a_link_an_agent_left_where_its_conversation_belongs_is_not_followed(self):
        session = self.start(client='grok')
        self.wait_state(session, 'waiting', 60)
        session.send(f'run: rm -r "$GROK_HOME/daemon" && ln -s {shlex.quote(str(self.home))} "$GROK_HOME/daemon" && echo linked')
        self.answer(session, {'decision': 'allow'})
        wait_until(lambda: session.view()['state'] in ('waiting', 'ended'), what='the turn to end')
        self.assertEqual([e['text'] for e in self.entries(session) if e['kind'] == 'result'], ['linked\n'])
        hosted.stop(session.id)
        self.wait_state(session, 'ended', 60)
        self.assertEqual(self.meta(session.id)['own_folder'], 'gone')
        self.assertFalse(self.own(session.id).exists())
        self.assertEqual((self.home / 'private.txt').read_text(), 'mine')


def session_path(session):
    from imprint.hosted import clients as found
    return found.place(session.project, session.workspace)['path']


if __name__ == '__main__':
    unittest.main()
