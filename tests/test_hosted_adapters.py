"""Claude Code and Codex as hosted sessions through their ACP adapters (ADR
0512): how each starts, the modes it is set to and those it is never run in,
the questions it asks as ACP elicitation forms, and a terminal Claude Code
conversation continued as a hosted one. Sessions are driven
against the fake ACP agent of ``test_hosted_sessions``."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, hook_entry, hosted, permission_prompts as pp
from imprint.hosted import adapters, clients, sessions
from test_hosted_sessions import FAKE, PromptCase, wait_until

CLAUDE_FORM = {'mode': 'form', 'sessionId': 's', 'toolCallId': 't', 'message': 'Which greeting?', 'requestedSchema': {
    'type': 'object', 'properties': {
        'question_0': {'type': 'string', 'oneOf': [{'const': 'hi', 'title': 'hi'}, {'const': 'hello', 'title': 'hello'}]},
        'question_0_custom': {'type': 'string', 'title': 'Other'}}}}


class StartTests(unittest.TestCase):
    def setUp(self):
        found = patch.object(adapters, 'node', return_value=('/home/a/.local/bin/node', '/home/a/.local/bin/npx'))
        found.start()
        self.addCleanup(found.stop)

    def test_claude_code_runs_the_pinned_adapter_on_the_persons_own_claude(self):
        argv = adapters.CLAUDE.argv('/home/a/.local/bin/claude', 'Ubuntu')
        self.assertEqual(argv, ['sh', '-c', adapters.START, 'sh', '/home/a/.local/bin',
                                'CLAUDE_CODE_EXECUTABLE=/home/a/.local/bin/claude', '/home/a/.local/bin/npx', '--yes',
                                '@agentclientprotocol/claude-agent-acp@0.118.1'])

    def test_codex_runs_the_pinned_adapter_on_the_persons_own_codex_without_a_browser(self):
        argv = adapters.CODEX.argv('/usr/bin/codex', None)
        self.assertEqual(argv[5:], ['CODEX_PATH=/usr/bin/codex', 'NO_BROWSER=1', '/home/a/.local/bin/npx', '--yes',
                                    '@agentclientprotocol/codex-acp@2.16.1'])

    def test_a_binary_path_with_a_bypass_flag_is_refused(self):
        with self.assertRaises(LookupError) as raised:
            adapters.CLAUDE.start('--dangerously-skip-permissions', {'distro': None}, session_id='s', model=None, task=False,
                                  again=None)
        self.assertIn('never runs with', str(raised.exception))

    def test_codex_reports_its_own_sandbox_and_claude_code_none(self):
        codex = adapters.CODEX.start('/usr/bin/codex', {'distro': None}, session_id='s', model=None, task=False, again=None)
        claude = adapters.CLAUDE.start('/usr/bin/claude', {'distro': None}, session_id='s', model=None, task=False, again=None)
        self.assertEqual((codex.sandbox, codex.reason), (True, None))
        self.assertFalse(claude.sandbox)
        self.assertIn('asks you before each edit or command', claude.notice)

    def test_both_are_hosted_clients_named_as_the_board_names_them(self):
        known = clients.every()
        self.assertIs(known['claude-code'], adapters.CLAUDE)
        self.assertIs(known['codex'], adapters.CODEX)
        self.assertEqual((adapters.CLAUDE.hosted, adapters.CODEX.hosted), ('claude-code-hosted', 'codex-hosted'))
        self.assertEqual(clients.check_mode('plan', adapters.CLAUDE), 'plan')
        with self.assertRaises(ValueError):
            clients.check_mode('ask', adapters.CODEX)


class NodeTests(unittest.TestCase):
    def test_node_older_than_22_is_refused_with_its_version(self):
        with patch('imprint.dispatch.wsl.find', return_value='/usr/bin/node'), \
                patch('imprint.dispatch.clients._call', return_value=(0, 'v20.11.0\n')):
            with self.assertRaises(LookupError) as raised:
                adapters.node('Ubuntu')
        self.assertIn('Node.js 22 or later is needed in Ubuntu', str(raised.exception))
        self.assertIn('v20.11.0', str(raised.exception))

    def test_node_22_gives_the_npx_beside_it(self):
        with patch('imprint.dispatch.wsl.find', return_value='/home/a/.local/bin/node'), \
                patch('imprint.dispatch.clients._call', return_value=(0, 'v22.23.5\n')):
            self.assertEqual(adapters.node('Ubuntu'), ('/home/a/.local/bin/node', '/home/a/.local/bin/npx'))

    def test_no_node_is_a_reason_on_the_start_form(self):
        with patch('imprint.dispatch.wsl.find', return_value=None):
            offer = adapters.CLAUDE.offer('Ubuntu')
        self.assertIn('Node.js 22 or later was not found in Ubuntu', offer['reason'])


class ModeTests(unittest.TestCase):
    def test_claude_code_is_always_set_to_a_mode_that_asks(self):
        self.assertEqual(adapters.CLAUDE.settle({'modes': {'currentModeId': 'auto'}}, 's', None, 'agent', False),
                         [('session/set_mode', {'sessionId': 's', 'modeId': 'default'})])
        self.assertEqual(adapters.CLAUDE.settle({}, 's', 'opus', 'plan', True),
                         [('session/set_config_option', {'sessionId': 's', 'configId': 'model', 'value': 'opus'}),
                          ('session/set_mode', {'sessionId': 's', 'modeId': 'plan'})])
        self.assertEqual(adapters.CLAUDE.new_session(),
                         {'_meta': {'claudeCode': {'options': {'allowDangerouslySkipPermissions': False}}}})

    def test_codex_runs_in_workspace_write_never_its_auto_review(self):
        self.assertEqual(adapters.CODEX.settle({}, 's', None, 'plan', False), [
            ('session/set_mode', {'sessionId': 's', 'modeId': 'workspace-write'}),
            ('session/set_config_option', {'sessionId': 's', 'configId': 'collaboration_mode', 'value': 'plan'})])

    def test_modes_that_act_without_asking_are_refused_and_others_are_not(self):
        for mode in ('bypassPermissions', 'auto', 'acceptEdits', 'agent-full-access', 'agent'):
            self.assertEqual(adapters.CLAUDE.refused({'sessionUpdate': 'current_mode_update', 'currentModeId': mode}), mode)
        self.assertEqual(adapters.CODEX.refused({'sessionUpdate': 'config_option_update',
                                                 'configOptions': [{'id': 'mode', 'currentValue': 'agent-full-access'}]}),
                         'agent-full-access')
        for mode in ('default', 'plan', 'workspace-write', 'read-only'):
            self.assertIsNone(adapters.CLAUDE.refused({'sessionUpdate': 'current_mode_update', 'currentModeId': mode}))
        # Cursor's own Agent mode is no refusal.
        self.assertIsNone(clients.CURSOR.refused({'sessionUpdate': 'current_mode_update', 'currentModeId': 'agent'}))

    def test_choices_that_leave_plan_mode_for_one_that_does_not_ask_are_not_offered(self):
        offered = [{'optionId': i, 'kind': 'allow_always'} for i in ('exit-plan-auto', 'exit-plan-bypass', 'exit-plan-accept-edits')]
        kept = [{'optionId': 'exit-plan-default', 'kind': 'allow_once'}, {'optionId': 'reject', 'kind': 'reject_once'}]
        self.assertEqual(adapters.CLAUDE.options(offered + kept), kept)


class FormTests(unittest.TestCase):
    def test_claude_codes_question_is_one_choice_without_its_other_box(self):
        [question] = adapters.form_questions(CLAUDE_FORM)
        self.assertEqual((question['prompt'], question['allowMultiple'], question['field']), ('Which greeting?', False, 'question_0'))
        self.assertEqual([o['label'] for o in question['options']], ['hi', 'hello'])
        self.assertEqual(adapters.form_answer([question], [[1]]), {'action': 'accept', 'content': {'question_0': 'hello'}})

    def test_several_questions_carry_their_own_text_and_a_multiple_choice_answers_a_list(self):
        form = {'message': 'Please answer the following questions.', 'requestedSchema': {'type': 'object', 'properties': {
            'question_0': {'type': 'string', 'title': 'DB', 'description': 'Which database?',
                           'oneOf': [{'const': 'pg', 'title': 'Postgres', 'description': 'The usual'}]},
            'question_1': {'type': 'array', 'title': 'Extras', 'items': {'anyOf': [{'const': 'r', 'title': 'Redis'},
                                                                                   {'const': 'q', 'title': 'Queue'}]}}}}}
        asked = adapters.form(form)
        self.assertEqual(asked.title, 'Please answer the following questions.')
        self.assertEqual([(q['prompt'], q['allowMultiple']) for q in asked.questions], [('Which database?', False), ('Extras', True)])
        self.assertEqual(asked.questions[0]['options'][0], {'label': 'Postgres', 'value': 'pg', 'description': 'The usual'})
        self.assertEqual(asked.answer([[0], [1, 0]]), {'action': 'accept', 'content': {'question_0': 'pg', 'question_1': ['q', 'r']}})
        self.assertEqual((asked.skipped, asked.unanswered), ({'action': 'decline'}, {'action': 'cancel'}))

    def test_codexs_required_question_with_an_optional_note_and_an_enum_with_names(self):
        form = {'message': 'Codex asks', 'requestedSchema': {'type': 'object', 'required': ['q1'], 'properties': {
            'q1': {'type': 'string', 'title': 'Which greeting?',
                   'oneOf': [{'const': 'hi', 'title': 'hi'}, {'const': 'None of the above', 'title': 'None of the above'}]},
            'q1_note': {'type': 'string', 'title': 'Additional answer or note'},
            'q2': {'type': 'string', 'title': 'Size', 'enum': ['s', 'l'], 'enumNames': ['Small', 'Large']}}}}
        questions = adapters.form_questions(form)
        self.assertEqual([q['field'] for q in questions], ['q1', 'q2'])
        self.assertEqual([o['label'] for o in questions[1]['options']], ['Small', 'Large'])
        self.assertEqual(adapters.form_answer(questions, [[0], [1]])['content'], {'q1': 'hi', 'q2': 'l'})

    def test_a_form_istaryo_cannot_show_is_none(self):
        text_required = {'requestedSchema': {'type': 'object', 'required': ['key'], 'properties': {'key': {'type': 'string'}}}}
        only_text = {'requestedSchema': {'type': 'object', 'properties': {'note': {'type': 'string'}}}}
        url = {'mode': 'url', 'url': 'https://example.com', 'message': 'Sign in'}
        for form in (text_required, only_text, url, {}):
            self.assertIsNone(adapters.form(form), form)


class HookTests(unittest.TestCase):
    def test_a_hosted_sessions_stop_hook_neither_records_nor_learns_its_transcript(self):
        payload = {'session_id': 'abc', 'transcript_path': '/home/a/.claude/projects/x/abc.jsonl', 'cwd': '/tmp'}
        with patch.dict(os.environ, {hook_entry.HOSTED: 'hosted-123'}), \
                patch.object(sys, 'argv', ['hook_entry', 'stop', '/tmp/data']), \
                patch.object(hook_entry, 'read_payload', return_value=payload), \
                patch.object(hook_entry, 'first_hook', return_value=True), \
                patch.object(hook_entry, 'remember_transcript') as remembered, \
                patch.object(hook_entry, 'learn_later') as learned, \
                patch('builtins.print') as printed:
            self.assertEqual(hook_entry.main(), 0)
        remembered.assert_not_called()
        learned.assert_not_called()
        printed.assert_called_once_with('{}')

    def test_a_hosted_sessions_start_hook_still_gives_context_but_records_no_transcript(self):
        with patch.dict(os.environ, {hook_entry.HOSTED: 'hosted-123'}), \
                patch.object(sys, 'argv', ['hook_entry', 'session-start', '/tmp/data']), \
                patch.object(hook_entry, 'read_payload', return_value={'session_id': 'abc', 'cwd': '/tmp'}), \
                patch.object(hook_entry, 'first_hook', return_value=True), \
                patch.object(hook_entry, 'remember_transcript') as remembered, \
                patch.object(hook_entry, 'session_context', return_value='context'), \
                patch('builtins.print') as printed:
            self.assertEqual(hook_entry.main(), 0)
        remembered.assert_not_called()
        self.assertIn('context', printed.call_args[0][0])

    def test_permission_hooks_already_step_aside_in_an_adapter_session(self):
        payload = {'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash', 'session_id': 'abc'}
        self.assertFalse(pp.applies(payload, {'CLAUDE_CODE_ENTRYPOINT': 'sdk-ts'}))


class AdapterSessionCase(PromptCase):
    """A hosted session of an adapter client, its ACP server the fake agent."""
    client = adapters.CLAUDE

    def setUp(self):
        super().setUp()
        argv = patch.object(type(self.client), 'argv', lambda client, found, distro: [sys.executable, str(FAKE)])
        argv.start()
        self.addCleanup(argv.stop)
        env = patch.dict(os.environ, {'IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND': sys.executable,
                                      'IMPRINT_DISPATCH_CODEX_COMMAND': sys.executable})
        env.start()
        self.addCleanup(env.stop)

    def start(self, text='Say hello', **options):
        return super().start(text, client=self.client.client, **options)

    def sent(self, key: str) -> dict:
        return wait_until(lambda: next((m[key] for m in self.received() if key in m), None), what=key)


class ClaudeSessionTests(AdapterSessionCase):
    def test_initialize_offers_forms_and_session_new_leaves_bypass_out(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        initialize = next(m for m in self.received() if m.get('method') == 'initialize')
        self.assertEqual(initialize['params']['clientCapabilities']['elicitation'], {'form': {}})
        new = next(m for m in self.received() if m.get('method') == 'session/new')
        self.assertIs(new['params']['_meta']['claudeCode']['options']['allowDangerouslySkipPermissions'], False)
        modes = [m['params']['modeId'] for m in self.received() if m.get('method') == 'session/set_mode']
        self.assertEqual((modes, session.view()['mode']), (['default'], 'agent'))
        self.assertEqual(self.prompts_sent(), ['Say hello'])

    def test_its_questions_wait_in_the_prompt_store_and_the_chosen_values_go_back(self):
        session = self.start('elicit')
        prompt = self.waiting(session)
        self.assertEqual((prompt['kind'], prompt['description']), ('question', 'Please answer the following questions.'))
        self.assertEqual([(q['question'], q['multi']) for q in prompt['questions']],
                         [('Which database?', False), ('Which extras?', True)])
        self.assertEqual(prompt['questions'][0]['options'][0], {'label': 'Postgres', 'description': 'The usual'})
        given = {'decision': 'answer', 'answers': [{'options': [1]}, {'options': [1, 0]}]}
        self.assertEqual(pp.answer(self.data, prompt['id'], given, settle=5), {'state': 'delivered'})
        self.assertEqual(self.sent('elicit_answer')['result'],
                         {'action': 'accept', 'content': {'question_0': 'SQLite', 'question_1': ['Redis', 'Queue']}})
        self.wait_state(session, 'waiting')
        answer = next(e for e in self.entries(session) if e['kind'] == 'permission')
        self.assertEqual(answer['text'], 'You answered: SQLite; Redis, Queue')

    def test_skip_declines_its_form_and_a_stopped_turn_cancels_it(self):
        session = self.start('elicit')
        prompt = self.waiting(session)
        pp.answer(self.data, prompt['id'], {'decision': 'skip'}, settle=5)
        self.assertEqual(self.sent('elicit_answer')['result'], {'action': 'decline'})
        self.wait_state(session, 'waiting')
        session.send('elicit')
        self.waiting(session)
        session.cancel()
        wait_until(lambda: len([m for m in self.received() if 'elicit_answer' in m]) == 2, what='the second answer')
        self.assertEqual([m['elicit_answer']['result'] for m in self.received() if 'elicit_answer' in m][1], {'action': 'cancel'})

    def test_a_form_istaryo_cannot_show_is_answered_with_an_error_at_once(self):
        session = self.start('elicit-text')
        answer = self.sent('elicit_answer')
        self.assertEqual(answer['error']['code'], -32602)
        self.wait_state(session, 'waiting')
        self.assertEqual(pp.pending(self.data), [])

    def test_leaving_plan_mode_offers_only_the_choices_that_keep_asking(self):
        session = self.start('exit-plan', mode='plan')
        prompt = self.waiting(session)
        self.assertEqual([o['name'] for o in prompt['options']], ['Yes, manually approve edits', 'No, keep planning'])
        pp.answer(self.data, prompt['id'], {'decision': 'allow'}, settle=5)
        self.assertEqual(self.sent('exit_plan_answer')['result'], {'outcome': {'outcome': 'selected', 'optionId': 'exit-plan-default'}})

    def test_a_switch_to_bypass_after_it_started_ends_the_session(self):
        session = self.start('switch: bypassPermissions')
        self.wait_state(session, 'ended')
        self.assertEqual(session.outcome, 'failed')
        self.assertIn('bypassPermissions mode, which acts without asking you', session.detail)


class CodexSessionTests(AdapterSessionCase):
    client = adapters.CODEX

    def test_it_is_set_to_workspace_write_and_its_collaboration_mode(self):
        session = self.start(mode='plan')
        self.wait_state(session, 'waiting')
        sent = [(m['method'], m['params'].get('modeId') or m['params'].get('value')) for m in self.received()
                if m.get('method') in ('session/set_mode', 'session/set_config_option')]
        self.assertEqual(sent, [('session/set_mode', 'workspace-write'), ('session/set_config_option', 'plan')])
        self.assertEqual(session.view()['mode'], 'plan')
        self.assertTrue(session.view()['sandbox'])

    def test_a_switch_to_full_access_ends_the_session(self):
        session = self.start('switch: agent-full-access')
        self.wait_state(session, 'ended')
        self.assertIn('agent-full-access mode', session.detail)


if __name__ == '__main__':
    unittest.main()


CONVERSATION = '0b6f2c1e-9d4a-4e51-8f3b-2a7c6d5e4f10'


class CarryOnTests(AdapterSessionCase):
    """An ended terminal Claude Code conversation goes on as a hosted session
    in the folder it ran in, which Claude Code finds it by."""

    def setUp(self):
        super().setUp()
        root = self.project_dir.parent
        self.folder = root / 'shop-feature'   # not the project's mapped folder: the session runs where it ran
        self.folder.mkdir()
        self.transcript = root / 'claude-projects' / f'{CONVERSATION}.jsonl'
        self.transcript.parent.mkdir()
        self.transcript.write_text('{}\n', encoding='utf-8')

    def terminal(self, sid='term-1', *, client='claude-code', directory=None, transcript=None, ended=True, pid=None, hosted_id=None):
        now = time.time()
        agent_activity._write(
            'INSERT INTO agent_sessions (id, pid, client, directory, workspace, started_at, last_seen, ended_at, transcript,'
            ' hosted_id, totals_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',   # its transcript found and saved, as History does
            (sid, pid or 999_999_999, client, str(directory or self.folder), 'default', now - 600, now - 60,
             now - 60 if ended else None, str(transcript or self.transcript), hosted_id, now - 30))
        return sid

    def test_it_loads_the_conversation_where_it_ran_and_sends_the_next_message(self):
        view = hosted.carry_on(self.terminal(), 'What was left to do?')
        session = hosted.get(view['id'])
        self.wait_state(session, 'waiting')
        load = next(m for m in self.received() if m.get('method') == 'session/load')
        self.assertEqual((load['params']['sessionId'], load['params']['cwd']), (CONVERSATION, str(self.folder)))
        self.assertIs(load['params']['_meta']['claudeCode']['options']['allowDangerouslySkipPermissions'], False)
        self.assertEqual(self.prompts_sent(), ['What was left to do?'])
        self.assertEqual([m['params']['modeId'] for m in self.received() if m.get('method') == 'session/set_mode'], ['default'])
        # Its record begins with what it continues; the replayed terminal turns stay out of it.
        kinds = [(e['kind'], e.get('text')) for e in self.entries(session)]
        self.assertEqual(kinds[0], ('notice', sessions.CARRIED))
        self.assertNotIn('Loaded prior conversation.', str(kinds))
        meta = sessions._read(sessions.folder() / f'{session.id}.json')
        self.assertEqual((meta['directory'], meta['carried_from'], meta['acp_session'], meta['project']),
                         (str(self.folder), 'term-1', CONVERSATION, 'shop-feature'))

    def test_reopening_it_later_loads_it_in_that_folder_again(self):
        view = hosted.carry_on(self.terminal(), 'Hello again')
        session = hosted.get(view['id'])
        self.wait_state(session, 'waiting')
        hosted.stop(session.id)
        session.finished.wait(10)
        again = hosted.get(hosted.reopen(session.id)['id'])
        self.wait_state(again, 'waiting')
        loads = [m['params']['cwd'] for m in self.received() if m.get('method') == 'session/load']
        self.assertEqual(loads, [str(self.folder), str(self.folder)])

    def test_one_conversation_runs_in_one_hosted_session_at_a_time(self):
        sid = self.terminal()
        first = hosted.get(hosted.carry_on(sid, 'One')['id'])
        with self.assertRaisesRegex(ValueError, 'already runs as a hosted session'):
            hosted.carry_on(sid, 'Two')
        self.wait_state(first, 'waiting')

    def test_what_cannot_continue_is_refused_with_why(self):
        cases = [
            (self.terminal('open', ended=False, pid=os.getpid()), ValueError, 'still open in its terminal'),
            (self.terminal('codex', client='codex'), ValueError, 'Only a Claude Code conversation'),
            (self.terminal('hosted', client='claude-code-hosted', hosted_id='abc'), ValueError, 'reopen it instead'),
            (self.terminal('worktree', directory='/home/a/.imprint/worktrees/shop/T-abcde'), ValueError, 'worktree Istaryo keeps'),
            (self.terminal('gone', transcript=self.transcript.parent / f'{CONVERSATION[:-1]}9.jsonl'), LookupError, 'no longer on this device'),
            (self.terminal('odd', transcript=self.transcript.parent / 'notes.txt'), ValueError, 'transcript Istaryo found'),
            ('nobody', LookupError, 'No such agent session'),
        ]
        for sid, kind, why in cases:
            with self.subTest(sid), self.assertRaisesRegex(kind, why):
                hosted.carry_on(sid, 'Go on')
        self.assertEqual(sessions.running(), [])
        self.assertEqual([sid for sid, *_ in cases if sid != 'nobody' and sessions.continuable(agent_activity.get_session(sid))],
                         ['gone'])   # History offers it from the record; the file is checked when asked

    def test_the_api_continues_it_and_history_offers_it(self):
        from dashboard_client import dashboard_client
        from imprint.api import app
        api = dashboard_client(app)
        sid = self.terminal()
        started = api.post('/api/agents/hosted', json={'continue': sid, 'text': 'Carry on', 'remote_control': False})
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()['session']['client'], 'claude-code-hosted')
        both = api.post('/api/agents/hosted', json={'continue': sid, 'task': 'T-abcde', 'text': 'x'})
        self.assertEqual((both.status_code, both.json()['error']), (400, 'Continue a conversation or work on a Task, not both'))
        self.assertEqual(api.post('/api/agents/hosted', json={'continue': 'nobody', 'text': 'x'}).status_code, 409)
        from imprint import agents_live
        rows = agents_live.history([agent_activity.get_session(sid), agent_activity.get_session(self.terminal('codex', client='codex'))])
        self.assertEqual([(r['id'], r['continuable']) for r in rows], [(sid, True), ('codex', False)])
