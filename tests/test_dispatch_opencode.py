"""OpenCode for Dispatched sessions: what a run takes from the person's, its command line, and whole runs
through Istaryo's sandbox and real server with a stand-in for OpenCode (ADR 0455)."""

import fnmatch
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from imprint import sandbox, tasks
from imprint.dispatch import clients, dispatched, opencode, runners, store
from test_dispatch_run import DispatchCase, _git, executable
from test_sandbox import _runs

BINARY = '/home/me/.opencode/bin/opencode'
ME = opencode.Person(BINARY, '/home/me', 'acme/one', server="exec '/home/me/.config/opencode/imprint-wsl' mcp",
                     folders={'config': '/home/me/.config/opencode', 'data': '/home/me/.local/share/opencode',
                              'state': '/home/me/.local/state/opencode', 'cache': '/home/me/.cache/opencode'})
CONTEXT = {'opencode': ME, 'session_id': '0f0e-12', 'cwd': '/home/me/w', 'tmp_dir': '/home/me/t'}


def rule(action, resource, effect):
    return {'action': action, 'resource': resource, 'effect': effect}


def documents(*infos):
    return json.dumps([{'type': 'directory', 'path': '/x'}, *({'type': 'document', 'path': '/x', 'info': info} for info in infos)])


def inside(argv):
    """The variables and the words of the command that runs inside the sandbox."""
    given = sandbox.inner(argv)[1:]
    at = given.index('sh')
    assert given[at:at + 5] == ['sh', '-c', opencode.START, 'sh', f'{argv[5]}/.opencode/settings.json']
    return dict(word.split('=', 1) for word in given[:at]), given[at + 5:]


def decided(rules, action, resource):
    """What OpenCode does: the last rule that matches counts."""
    return next(r['effect'] for r in reversed(rules) if fnmatch.fnmatchcase(action, r['action']) and fnmatch.fnmatchcase(resource, r['resource']))


# What OpenCode 2.5.1 starts every agent with.
DEFAULTS = [rule('*', '*', 'allow'), rule('read', '*.env', 'ask'), rule('read', '*.env.*', 'ask'), rule('read', '*.env.example', 'allow')]


class ReadingTests(unittest.TestCase):
    def read(self, said, where=None):
        with patch.object(opencode, '_run', return_value=said) as ran, patch.object(opencode, '_home', return_value='/home/me'), \
                patch.dict(os.environ, {'OPENCODE_CONFIG_DIR': '', 'XDG_DATA_HOME': '/data'}):
            return opencode.read(BINARY, where), ran

    def test_the_later_document_wins(self):
        person, ran = self.read(documents(
            {'model': {'providerID': 'acme', 'model': 'old'}, 'mcp': {'servers': {'imprint': {'command': ['/bin/imprint-wsl', 'mcp']}, 'mail': {'type': 'remote'}}}},
            {'model': {'providerID': 'acme', 'model': 'org/one', 'variant': 'high'}},
            {}), where='Ubuntu')

        self.assertEqual((person.model, person.provider), ('acme/org/one#high', 'acme'))
        self.assertEqual((person.server, person.others), ("exec /bin/imprint-wsl mcp", ('mail',)))
        self.assertEqual(person.folders['data'], '/home/me/.local/share/opencode')  # this system's variables are not the distribution's
        # A project's .opencode folder holds plugins, which run in whatever reads it.
        self.assertEqual(ran.call_args.args[1][:3], ['sh', '-c', 'cd / && exec "$@"'])
        self.assertEqual(ran.call_args.args[1][-1], '--standalone')

    def test_here_it_joins_this_runtimes_own_server_and_finds_moved_folders(self):
        person, _ = self.read(documents({'mcp': {'servers': {'imprint': {'command': ['/elsewhere/istaryo', 'mcp']}}}}))
        self.assertTrue(person.server.endswith('-P -m imprint'))
        self.assertEqual(person.folders['data'].replace('\\', '/'), '/data/opencode')

    def test_a_distribution_without_istaryo_has_no_server(self):
        self.assertEqual(self.read(documents({}), where='Ubuntu')[0].server, '')

    def test_settings_in_another_form_are_not_guessed_at(self):
        for said in ('', 'model: x', '{"model": "x"}', '[{"type": "document"}]', '[1]'):
            with self.assertRaisesRegex(opencode.Unready, 'prints them in another form'):
                self.read(said)


class SettingsTests(unittest.TestCase):
    def rules(self, *rules, agent='build'):
        """An agent's rules in a run, after OpenCode's defaults and ``rules`` of the person's and the project's."""
        given = [*DEFAULTS, *opencode.settings(ME, '/t')['permissions'], *rules]
        made = opencode.settings(ME, '/t', [{'id': agent, 'mode': 'primary' if agent == 'build' else 'subagent', 'permissions': given}])
        return [*given, *made['agents'][agent]['permissions']]

    def test_a_question_about_everything_the_sandbox_holds_is_answered(self):
        for asked in (rule('edit', '*', 'ask'), rule('*', '*', 'ask'), rule('edit', '**', 'ask')):
            self.assertEqual(decided(self.rules(asked), 'edit', 'a.py'), 'allow', asked)
        self.assertEqual(decided(self.rules(rule('mail_send', '*', 'ask')), 'mail_send', 'x'), 'ask')

    def test_what_is_singled_out_stays_a_question_or_refused_wherever_it_is_said(self):
        singled = [rule('shell', 'git push *', 'ask'), rule('shell', 'rm *', 'deny'), rule('webfetch', '*', 'deny'), rule('*', '*.pem', 'deny')]
        for rules in ([*singled, rule('shell', '*', 'ask'), rule('read', '*', 'ask')], [rule('shell', '*', 'ask'), *singled], [*singled, rule('*', '*', 'ask')],
                      [rule('*', '*', 'ask'), *singled, rule('shell', '*', 'ask'), rule('*', '*', 'ask')]):
            with self.subTest(rules=rules):
                made = self.rules(*rules)
                self.assertEqual([decided(made, *of) for of in (('shell', 'ls'), ('shell', 'git push origin'), ('shell', 'rm x'), ('webfetch', 'x'), ('read', 'a.pem'))],
                                 ['allow', 'ask', 'deny', 'deny', 'deny'])

    def test_a_question_before_reading_an_env_file_stays_one(self):
        for asked in ([], [rule('read', '*', 'ask')], [rule('*', '*', 'ask')], [rule('read', '*', 'ask'), rule('*', '*', 'ask'), rule('read', '*', 'ask')]):
            made = self.rules(*asked)
            self.assertEqual([decided(made, 'read', name) for name in ('/w/.env', '/w/.env.local', '/w/.env.example', '/w/a.py')],
                             ['ask', 'ask', 'allow', 'allow'], asked)

    def test_a_folder_outside_that_is_refused_stays_refused(self):
        self.assertEqual(decided(self.rules(rule('external_directory', '*', 'deny')), 'external_directory', '/etc/*'), 'deny')
        self.assertEqual(decided(self.rules(rule('external_directory', '*', 'ask')), 'external_directory', '/etc/*'), 'allow')

    def test_nothing_that_publishes_costs_money_or_waits_for_a_person_is_left_on_for_any_agent(self):
        """The names are those of OpenCode's tools (core/src/tool/plugin), not of the settings for them."""
        for agent in ('build', 'explore'):
            made = self.rules(rule('*', '*', 'ask'), rule('question', '*', 'allow'), rule('artifact_publish', '*', 'allow'), agent=agent)
            for tool in ('question', 'request_secret', 'artifact_publish', 'generate_image', 'generate_video'):
                self.assertEqual(decided(made, tool, 'x'), 'deny', tool)
        made = opencode.settings(ME, '/t')
        self.assertEqual((made['share'], made['automations'], made['plugins']), ('disabled', False, ['-imprint']))

    def test_asking_again_and_again_does_not_make_the_rules_grow(self):
        many = [rule('shell', f'command-{i} *', 'ask') for i in range(50)]
        self.assertLess(len(self.rules(*many, *([rule('shell', '*', 'ask'), rule('*', '*', 'ask')] * 20))), 400)

    def test_agents_a_session_never_works_as_are_left_alone(self):
        agents = [{'id': name, 'mode': mode, 'permissions': DEFAULTS} for name, mode in
                  (('build', 'primary'), ('plan', 'primary'), ('title', 'primary'), ('mine', 'all'), ('explore', 'subagent'))]
        self.assertEqual(set(opencode.settings(ME, '/t', agents)['agents']), {'build', 'mine', 'explore'})

    def test_the_run_has_istaryos_tools_and_no_other_server_of_the_persons(self):
        servers = opencode.settings(replace(ME, others=('mail', 'docs')), '/t')['mcp']['servers']
        self.assertEqual(servers['imprint']['command'], ['sh', '/t/.tools/connect'])
        self.assertEqual({name for name, entry in servers.items() if entry.get('disabled')}, {'mail', 'docs'})


class CommandLineTests(unittest.TestCase):
    def argv(self, **changes):
        return runners.OPENCODE.argv(BINARY, {**CONTEXT, 'opencode': replace(ME, **changes)})

    def test_it_runs_in_the_sandbox_on_its_own_server_and_folders(self):
        argv = runners.check(self.argv(), runner=runners.OPENCODE)
        variables, words = inside(argv)

        self.assertTrue(sandbox.confined(argv))
        self.assertEqual(words, [BINARY, 'run', '--format', 'json', '--agent', 'build', '--session', 'ses_0f0e12', '--title',
                                 'Dispatched session 0f0e-12', '--model', 'acme/one', '--standalone'])
        self.assertEqual(argv[4:6], ['/home/me/w', '/home/me/t'])
        self.assertEqual(argv[9].split('\n'), [f'/home/me/t/.opencode/{kind}/opencode\t{ME.folders[kind]}' for kind in ME.folders])
        self.assertEqual(argv[10], f'IMPRINT_CLIENT_SESSION=0f0e-12 {ME.server}')
        self.assertEqual(variables['OPENCODE_DB'], 'opencode.db')
        if sys.platform == 'darwin':
            for kind, (name, _) in opencode.FOLDERS.items():
                self.assertEqual(variables[name], f'/home/me/t/.opencode/{kind}')
        self.assertNotIn('OPENCODE_CONFIG_CONTENT', variables)

    def test_a_free_model_is_used_only_when_the_person_chose_one(self):
        self.assertIn('OPENCODE_DISABLE_FREE_MODELS', inside(self.argv())[0])
        self.assertNotIn('OPENCODE_DISABLE_FREE_MODELS', inside(self.argv(model='opencode/free-one'))[0])

    def test_a_command_line_without_the_sandbox_or_its_own_server_is_refused(self):
        good = self.argv()
        at = len(good) - len(sandbox.inner(good))
        bad = {"without Istaryo's sandbox": [sandbox.inner(good), [BINARY, 'run', '--standalone'], ['sh', '-c', 'exec "$@"', *good[3:]]],
               'without a server of its own': [good[:-1], [*good, '--server', 'http://127.0.0.1:4096'], [*good, '--server=http://127.0.0.1:4096'],
                                               [*good[:at - 1], '--standalone', *good[at:-1]]],
               'never runs with --auto': [[*good, '--auto']]}
        for said, lines in bad.items():
            for argv in lines:
                with self.assertRaisesRegex(ValueError, said):
                    runners.check(argv, runner=runners.OPENCODE)

    def test_the_first_check_of_a_start_needs_nothing_of_the_persons(self):
        early = {key: value for key, value in CONTEXT.items() if key != 'opencode'}
        runners.check(runners.OPENCODE.argv(BINARY, early), runner=runners.OPENCODE)

    def test_it_fits_a_windows_command_line(self):
        self.assertLess(len(subprocess.list2cmdline(self.argv(others=tuple(f'server-{i}' for i in range(100))))), 20_000)


class SignInTests(unittest.TestCase):
    NOW = 1_000_000.0

    def entry(self, provider, **value):
        return {'id': provider, 'integrationID': provider, 'label': 'x', 'active': True, 'value': value}

    def test_what_renews_a_sign_in_stays_with_the_person(self):
        key = self.entry('acme', type='key', key='k')
        lasting = self.entry('plan', type='oauth', access='a', refresh='r', expires=0)
        lent, over = opencode.lend([key, lasting, self.entry('pro', type='oauth', access='a', refresh='r', expires=(self.NOW + 3600) * 1000),
                                    self.entry('old', type='oauth', access='a', refresh='r', expires=(self.NOW + 60) * 1000)], self.NOW)

        self.assertEqual(lent[:2], [key, lasting])
        self.assertEqual(lent[2]['value'], {'type': 'oauth', 'access': 'a', 'refresh': '', 'expires': 0})
        self.assertEqual((len(lent), over), (3, ['old']))

    def lay_out(self, *entries, agents='[{"id": "build", "mode": "primary", "permissions": []}]'):
        sent = []

        def run(where, argv, given=''):
            sent.append((argv, given))
            return json.dumps(entries) if 'export' in argv else agents if 'agents' in argv else ''
        with patch.object(opencode, '_run', side_effect=run):
            opencode.lay_out(ME, '/w', '/t')
        return sent

    def test_a_sign_in_that_is_over_stops_only_a_run_that_needs_it(self):
        over = {'type': 'oauth', 'access': 'a', 'refresh': 'r', 'expires': 1}
        with self.assertRaisesRegex(opencode.Unready, 'sign-in to acme has to be renewed'):
            self.lay_out(self.entry('acme', **over))
        self.assertFalse([argv for argv, _ in self.lay_out(self.entry('other', **over)) if 'import' in argv])

    def test_a_sign_in_goes_in_on_standard_input_and_into_the_runs_own_folders(self):
        argv, given = next(call for call in self.lay_out(self.entry('acme', type='key', key='k3y')) if 'import' in call[0])
        self.assertIn('k3y', given)
        self.assertNotIn('k3y', ' '.join(argv))
        self.assertIn('XDG_DATA_HOME=/t/.opencode/data', argv)
        self.assertLess(argv.index('XDG_DATA_HOME=/t/.opencode/data'), argv.index(BINARY))

    def test_rules_are_read_in_the_worktree_inside_the_sandbox_before_the_runs_settings_are_written(self):
        calls = self.lay_out()
        at = next(i for i, (argv, _) in enumerate(calls) if 'agents' in argv)
        self.assertTrue(sandbox.confined(calls[at][0]))
        self.assertEqual((calls[at][0][4], calls[at][0][10]), ('/w', ''))  # where the project's settings are, without Istaryo's server
        wrote = [(i, json.loads(given)) for i, (argv, given) in enumerate(calls) if opencode.STORE in argv]
        self.assertEqual([(i < at, list(made['agents'])) for i, made in wrote], [(True, []), (False, ['build'])])

    def test_rules_that_cannot_be_read_or_used_start_nothing(self):
        for agents, said in (('agents: none', 'prints them in another form'), ('[{"id": "build"}]', 'prints them in another form'),
                             ('[{"id": "plan", "mode": "primary", "permissions": []}]', 'is switched off in its settings'),
                             (json.dumps([{'id': 'build', 'mode': 'primary', 'permissions': [rule('shell', 'x' * 130_000, 'ask')]}]), 'are too many')):
            with self.assertRaisesRegex(opencode.Unready, said):
                self.lay_out(agents=agents)


@unittest.skipUnless(sys.platform.startswith('linux') or sys.platform == 'darwin', 'needs POSIX process groups')
class LimitTests(unittest.TestCase):
    def test_a_command_that_takes_too_long_ends_with_all_it_started(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(opencode.Unready, '^it did not answer within 1 seconds$'):
                opencode._run(None, ['sh', '-c', 'sleep 300 & echo $! >"$1/pid"; wait', 'sh', temp], limit=1)
            pid = int((Path(temp) / 'pid').read_text())
            end = time.monotonic() + 5
            while time.monotonic() < end:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return
                time.sleep(0.05)
            self.fail('the timed-out command left its child running')

    def test_native_client_checks_can_work_without_gnu_timeout(self):
        with patch.dict(os.environ, {'PATH': ''}), patch.object(sys, 'platform', 'darwin'):
            self.assertEqual(opencode._run(None, ['/bin/sh', '-c', 'read -r line; echo "$line"'], 'hi\n'), 'hi\n')
            with self.assertRaisesRegex(opencode.Unready, 'did not answer within 1 seconds'):
                opencode._run(None, ['/bin/sh', '-c', '/bin/sleep 300 & wait'], limit=1)


class LogTests(unittest.TestCase):
    def said(self, *events):
        return opencode.last_words([event if isinstance(event, str) else json.dumps(event) for event in events])

    def test_the_last_text_or_error_is_how_it_ended(self):
        step = {'type': 'tool_use', 'part': {'tool': 'shell', 'state': {'input': {'command': 'npm\n test'}, 'output': 'x'}}}
        text = {'type': 'text', 'part': {'type': 'text', 'text': ' Done. \n'}}
        self.assertEqual(self.said(text, step, {'type': 'step_finish', 'part': {'type': 'step-finish'}}), 'Done.')
        self.assertEqual(self.said(text, {'type': 'error', 'error': {'type': 'provider.quota', 'message': 'No credit left'}}), 'No credit left')
        self.assertEqual(self.said(text, {'type': 'error', 'error': {'type': 'provider.auth', 'message': 'Wrong key'}}),
                         'The provider of its model refused the sign-in: Wrong key')

    def test_a_session_that_said_nothing_names_its_last_step_and_no_raw_log(self):
        claim = {'type': 'tool_use', 'part': {'tool': 'imprint_task_edit', 'state': {'input': {'action': 'claim', 'token': 'S3CR3T'}}}}
        self.assertEqual(self.said(claim, 'Terminated', '[1]'), 'Its last step: imprint_task_edit claim')
        self.assertEqual(self.said('bwrap: something'), '')
        self.assertEqual(self.said({'type': 'istaryo_session'}, "istaryo-sandbox: Istaryo's tools did not start: x"), "Istaryo's tools did not start: x")


@unittest.skipIf(sys.platform == 'win32', 'the copy is made by a POSIX shell')
class CopyTests(unittest.TestCase):
    def test_settings_are_copied_through_links_without_the_services_password(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'dotfiles').mkdir()
            (root / 'dotfiles' / 'opencode.json').write_text('{}')
            theirs = root / 'config'
            theirs.mkdir()
            (theirs / 'opencode.json').symlink_to('../dotfiles/opencode.json')
            (theirs / 'service.json').write_text('{"password": "p"}')
            (theirs / 'service.json.tmp').write_text('{"password": "p"}')
            (theirs / 'service-3f2a1b.json').write_text('{"password": "p"}')
            (theirs / 'gone.md').symlink_to('nowhere')
            (root / 'cache' / 'bin').mkdir(parents=True)
            (root / 'cache' / 'bin' / 'rg').write_text('x')
            (root / 'cache' / 'models.json').write_text('x')

            for settings in (theirs, root / 'none'):  # a person who has no settings yet has none to copy
                subprocess.run(['sh', '-c', opencode.COPY, 'sh', str(root / 'own'), str(settings), str(root / 'cache')], check=True)

            made = sorted(str(path.relative_to(root / 'own')) for path in (root / 'own').rglob('*') if path.is_file())
            self.assertEqual(made, ['cache/opencode/bin/rg', 'config/opencode/opencode.json'])
            self.assertFalse((root / 'own' / 'config' / 'opencode' / 'opencode.json').is_symlink())
            self.assertEqual((root / 'own' / 'config').stat().st_mode & 0o077, 0)


FAKE = textwrap.dedent('''\
    #!{python}
    import asyncio, json, os, re, subprocess, sys, time
    args, home = sys.argv[1:], os.path.expanduser('~')
    place = lambda variable, usual: os.path.join(os.environ.get(variable) or os.path.join(home, usual), 'opencode')
    settings, data = place('XDG_CONFIG_HOME', '.config'), place('XDG_DATA_HOME', '.local/share')
    if args == ['--version']: print('opencode v2.5.1'); sys.exit()
    if args == ['run', '--help']: print('--standalone --format --session --agent --model --title --auto'); sys.exit()
    if args[-1] != '--standalone': sys.exit('it would hand this to the service')
    mine = json.load(open(os.path.join(settings, 'opencode.json')))
    if args[:2] == ['debug', 'config']:
        print(json.dumps([dict(type='document', path='x', info=mine)])); sys.exit()
    if args[:2] == ['auth', 'export']: print(open(os.path.join(data, 'auth.json')).read()); sys.exit()
    if args[:2] == ['auth', 'import']:
        open(os.path.join(data, 'auth.json'), 'w').write(sys.stdin.read()); sys.exit()
    signed_in = os.path.exists(os.path.join(data, 'auth.json'))
    given = json.loads(os.environ['OPENCODE_CONFIG_CONTENT'])
    if args[:2] == ['debug', 'agents']:
        project = json.load(open('opencode.json')) if os.path.exists('opencode.json') else dict()
        print(json.dumps([dict(id='build', mode='primary', permissions=mine.get('permissions', []) + project.get('permissions', []) + given['permissions'])])); sys.exit()
    if args[0] == 'models': print('acme/one' if signed_in else 'opencode/free'); sys.exit()
    say = lambda kind, **event: print(json.dumps(dict(type=kind, **event)), flush=True)
    prompt = sys.stdin.read()
    task, token = (re.search(p, prompt).group(1) for p in (r'- Task: (T-[0-9a-z]+)', r'- Your claim token: (\\S+)'))
    def tried(path, flags):
        try: os.close(os.open(path, flags)); return True
        except OSError: return False
    seen = dict(auth=json.load(open(os.path.join(data, 'auth.json'))), argv=args, home=tried(os.path.join(home, 'x'), os.O_WRONLY | os.O_CREAT),
                rules=given['agents']['build']['permissions'], settings=sorted(os.listdir(settings)), temp=os.environ['TMPDIR'], cwd=os.getcwd(), note='$TMPDIR' in prompt)
    json.dump(seen, open('seen.json', 'w'))
    open(os.path.join(data, 'opencode.db'), 'w').write('x')
    async def work():
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        entry = given['mcp']['servers']['imprint']['command']
        async with stdio_client(StdioServerParameters(command=entry[0], args=entry[1:])) as pipes, ClientSession(*pipes) as server:
            await server.initialize()
            async def edit(**words):
                answer = await server.call_tool('task_edit', dict(task=task, **words))
                say('tool_use', part=dict(tool='imprint_task_edit', state=dict(status='error' if answer.is_error else 'completed', input=words)))
            await edit(action='claim', token=token)
            if mine.get('hang'): time.sleep(600)
            subprocess.run('git add seen.json && git commit -qm "feat: add seen.json"', shell=True, check=True)
            await edit(action='checkpoint', text='seen.json is committed', next_step='review')
            await edit(action='move', status='Review')
    asyncio.run(work())
    say('text', part=dict(type='text', text='All done.'))
''')


@unittest.skipUnless(_runs(), 'needs bubblewrap and leave to make its namespaces')
class RunTests(DispatchCase):
    """Whole runs: everything but OpenCode itself is the real thing."""

    def setUp(self):
        # The sandbox gives the session a /tmp of its own: what the runs use must lie elsewhere.
        outside = patch.object(tempfile, 'tempdir', '/var/tmp')
        outside.start()
        self.addCleanup(outside.stop)
        super().setUp()
        binary = self.home / '.opencode' / 'bin' / 'opencode'
        self.settings, self.data = self.home / '.config' / 'opencode', self.home / '.local' / 'share' / 'opencode'
        for folder in (binary.parent, self.settings, self.data):
            folder.mkdir(parents=True)
        executable(binary, FAKE.format(python=sys.executable))
        # What the repository's other tests may leave in the environment, and an OpenCode installed on this computer.
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_OPENCODE_COMMAND': '', 'IMPRINT_QDRANT_NO_SPAWN': '1', 'IMPRINT_QDRANT_PORT': '1',
                                      'PATH': os.pathsep.join((str(binary.parent), os.environ['PATH']))})
        env.start()
        self.addCleanup(env.stop)
        for variable in ('OPENCODE_CONFIG_DIR', *(variable for variable, _ in opencode.FOLDERS.values())):
            os.environ.pop(variable, None)  # patch.dict puts it back
        self.write({})
        (self.settings / 'service.json').write_text('{"password": "p"}')
        self.auth = json.dumps([{'id': 'a', 'integrationID': 'acme', 'label': 'x', 'active': True, 'value': {
            'type': 'oauth', 'access': 'acc', 'refresh': 'ref', 'expires': 4_000_000_000_000}}])
        (self.data / 'auth.json').write_text(self.auth)

    def write(self, more):
        (self.settings / 'opencode.json').write_text(json.dumps({
            'model': {'providerID': 'acme', 'model': 'one'}, 'mcp': {'servers': {'imprint': {'command': ['/bin/istaryo', 'mcp']}}}, **more}))
        clients._cache.clear()

    def detected(self):
        return next(c for c in clients.detected(refresh=True) if c['client'] == 'opencode')

    def last_comment(self):
        return [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]['data']['text']

    def test_a_ready_task_reaches_review_from_inside_the_sandbox(self):
        (self.repo / 'opencode.json').write_text(json.dumps({'permissions': [rule('edit', '*', 'ask')]}))
        _git(self.repo, 'add', '.')
        _git(self.repo, 'commit', '-qm', 'ask before any edit')
        self.assertTrue(self.detected()['available'], self.detected()['reason'])
        before = {path: path.read_bytes() for path in self.home.rglob('*') if path.is_file() and '.imprint' not in path.parts}

        run = dispatched.run(self.task, client='opencode')

        log = Path(store.log_path(run['id'])).read_text()
        self.assertEqual((run['outcome'], tasks.get(self.task)['status']), ('review', 'review'), log)
        seen = json.loads((Path(run['worktree']) / 'seen.json').read_text())
        self.assertFalse(seen['home'])
        self.assertTrue(seen['note'])
        self.assertEqual(seen['auth'][0]['value'], {'type': 'oauth', 'access': 'acc', 'refresh': '', 'expires': 0})
        self.assertEqual(seen['settings'], ['opencode.json'])
        self.assertEqual(decided(seen['rules'], 'edit', 'a.py'), 'allow')  # the project's question, which nobody could answer
        self.assertEqual(Path(seen['cwd']).resolve(), Path(run['worktree']).resolve())
        self.assertFalse(Path(seen['temp']).exists())  # the copies go with the run
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse((self.data / 'opencode.db').exists())  # the run's own went with it
        claims = [e['session'] for e in tasks.history(self.task) if e['kind'] == 'claimed']
        self.assertEqual(claims[-1], f"conversation:{run['conversation']}")
        self.assertEqual(json.loads(log.splitlines()[0])['model'], 'acme/one')
        self.assertEqual(dispatched.log_tail(store.log_path(run['id']), client='opencode'), 'All done.')

    def claimed(self, run):
        """Once the session has taken the claim over and waits."""
        end = time.monotonic() + 60
        while 'tool_use' not in Path(store.log_path(run['id'])).read_text() and time.monotonic() < end:
            time.sleep(0.1)

    def test_its_time_limit_and_a_stop_end_everything_and_the_board_says_so(self):
        self.write({'hang': True})

        def stop(run):
            self.claimed(run)
            dispatched.request_stop(run['id'])
        for said, words in (('limit and was stopped', {'minutes': 0.001, 'on_start': self.claimed}),
                            ('was stopped by the person', {'on_start': stop})):
            run = dispatched.run(self.task, client='opencode', **words)

            self.assertEqual(tasks.get(self.task)['status'], 'ready', run)
            self.assertIn(said, self.last_comment())
            self.assertIn('Its last step: imprint_task_edit claim', self.last_comment())
            self.assertEqual(dispatched.marked(run['id']), [])

    def test_what_keeps_it_from_working_is_said_before_a_task_is_taken(self):
        (self.data / 'auth.json').write_text('"signed in"')
        self.assertIn('its sign-in could not be read', self.detected()['reason'])
        (self.data / 'auth.json').write_text('[]')
        self.assertIn('sign in to acme', self.detected()['reason'])
        (self.data / 'auth.json').write_text(self.auth.replace('4000000000000', '1'))
        self.assertIn('sign-in to acme has to be renewed', self.detected()['reason'])
        (self.data / 'auth.json').write_text(self.auth)
        self.write({'model': None})
        self.assertIn('no model is set', self.detected()['reason'])
        self.write({'mcp': {}})
        self.assertIn('istaryo connect opencode', self.detected()['reason'])
        self.assertEqual(list((self.home / '.imprint' / 'tmp').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
