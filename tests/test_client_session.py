"""Whose call an MCP call is, and whether its client's hook tells the session
what waits or the reply does (ADR 0475)."""
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from emulation import slack
from imprint import client_session, config, notices, tasks, tasks_tool

SCRIPT = Path(__file__).resolve().parent.parent / 'imprint' / 'prompt_notices.sh'
ONE, TWO = 'aaaaaaaa-1111-4111-8111-111111111111', 'bbbbbbbb-2222-4222-8222-222222222222'
OPENCODE = client_session.OPENCODE_KEY


class Served(unittest.TestCase):
    """A server whose environment names no conversation."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.folder = self.data / 'prompt-notices'
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.object(client_session, 'client_key', return_value='4242'),
                        patch.object(client_session, 'TOGETHER_SECONDS', 0.0),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': '', 'CLAUDE_CODE_SESSION_ID': '',
                                                'IMPRINT_CLIENT_SESSION': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        client_session.forget()
        self.addCleanup(client_session.forget)
        self.task = tasks.create('Fix the total', project='shop', workspace='default')['id']
        client_session.announce()

    def call(self, client='cursor', meta=None, tool='tasks', during=None):
        """One call as the middleware answers it: what its reply carries."""
        from fastmcp.server.middleware import MiddlewareContext
        from fastmcp.tools import ToolResult
        from mcp.types import CallToolRequestParams, Implementation

        from imprint.server import _BoardNotice
        params = CallToolRequestParams.model_validate({'name': tool, '_meta': meta or {}})
        info = Implementation(name=client, version='1')
        context = MiddlewareContext(message=params, fastmcp_context=SimpleNamespace(
            request_context=SimpleNamespace(meta=params.meta),
            session=SimpleNamespace(client_params=SimpleNamespace(client_info=info))))

        async def answer(_):
            if during:
                during()
            return ToolResult(content='the answer')
        result = asyncio.run(_BoardNotice().on_call_tool(context, answer))
        return '\n'.join(block.text for block in result.content)

    def hooked(self, conversation, tool='tasks', at=None):
        """What the hook before a call leaves for the server."""
        path = self.folder / f'client-4242.{conversation}'
        path.write_text(tool, encoding='utf-8')
        if at is not None:
            os.utime(path, (at, at))
        return path

    def stamped(self, conversation):
        """What the hook after a call leaves, whatever the clock's grain."""
        self.stamps = getattr(self, 'stamps', 0) + 1
        (self.folder / f'{conversation}.hook').write_text(f'PostToolUse {self.stamps}', encoding='utf-8')

    def holding(self, conversation, title='Held'):
        """A Task ``conversation`` holds, so the person's comments are for it."""
        task = tasks.create(title, project='shop', workspace='default')['id']
        tasks.claim(task, actor=tasks.agent(f'conversation:{conversation}', client='cursor'), workspace='default')
        return task

    def waiting(self, conversation):
        path = self.folder / f'{conversation}.notice'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else ''


class WhoseCallTests(Served):
    def test_before_a_conversation_is_named_a_call_is_the_process_own(self):
        self.call()
        self.assertTrue(tasks_tool.session().startswith('process:'))

    def test_opencode_names_the_session_of_every_call(self):
        seen = []
        for name in ('ses_0one11111111', 'ses_0two22222222', 'ses_0one11111111'):
            self.call('opencode', {OPENCODE: name}, during=lambda: seen.append(tasks_tool.session()))
        self.assertEqual(seen, ['conversation:ses_0one11111111', 'conversation:ses_0two22222222',
                                'conversation:ses_0one11111111'])
        self.assertEqual(sorted(client_session.served()), ['ses_0one11111111', 'ses_0two22222222'])

    def test_an_opencode_subagent_acts_as_the_session_it_works_for(self):
        from imprint import agent_activity
        self.addCleanup(agent_activity.end_session)
        agent_activity.start_session(str(self.data), 'default')
        main, child = 'ses_0main1111111', 'ses_0child111111'
        self.call('opencode', {OPENCODE: main}, during=lambda: tasks.claim(
            self.task, actor=tasks_tool.actor('opencode', 'default'), workspace='default'))
        (self.folder / f'{child}.root').write_text(main, encoding='utf-8')  # left by the plugin
        self.call('opencode', {OPENCODE: child}, during=lambda: tasks.checkpoint(
            self.task, 'half of it', actor=tasks_tool.actor('opencode', 'default'), workspace='default'))
        self.assertEqual(tasks_tool.session(), f'conversation:{main}')
        self.assertEqual(client_session.served(), [main])
        self.assertEqual([row['board_session'] for row in agent_activity.connected_sessions()], [f'conversation:{main}'])

    def test_a_message_for_a_subagent_is_told_to_the_session_it_works_for(self):
        """Where the plugin could not say so before the subagent's first call."""
        from imprint import agent_activity, agent_messages
        self.addCleanup(agent_activity.end_session)
        agent_activity.start_session(str(self.data), 'default')
        main, child, other = 'ses_0main1111111', 'ses_0child111111', 'ses_0other111111'
        for name in (main, other, child):
            self.call('opencode', {OPENCODE: name})
        agent_messages.send(tasks_tool.session(), 'Use the blue label')
        self.assertNotIn('blue', self.call('opencode', {OPENCODE: other}))  # a conversation of its own
        (self.folder / f'{child}.root').write_text(main, encoding='utf-8')
        self.assertNotIn('blue', self.call('opencode', {OPENCODE: other}))
        self.assertIn('Use the blue label', self.call('opencode', {OPENCODE: main}))
        self.assertNotIn('blue', self.call('opencode', {OPENCODE: main}))
        self.assertEqual(sorted(client_session.served()), [main, other])

    def test_codex_keeps_the_first_session_id_and_others_meta_is_not_taken_for_one(self):
        self.call('cursor', {'sessionId': ONE})
        self.assertTrue(tasks_tool.session().startswith('process:'))
        self.call('codex-mcp-client', {'sessionId': ONE})
        self.call('codex-mcp-client', {'sessionId': TWO})  # a subagent's
        self.assertEqual(tasks_tool.session(), f'conversation:{ONE}')

    def test_an_id_no_file_name_can_hold_is_not_one(self):
        for value in ('../../etc/passwd', 'short', 'a' * 200, 7, None):
            with self.subTest(value=value):
                self.call('opencode', {OPENCODE: value})
                self.assertTrue(tasks_tool.session().startswith('process:'))

    def test_the_hook_before_the_call_names_it_and_its_file_is_read_once(self):
        path = self.hooked(ONE)
        self.call()
        self.assertEqual(tasks_tool.session(), f'conversation:{ONE}')
        self.assertFalse(path.exists())
        self.call()  # a call whose hook did not run is still that conversation's
        self.assertEqual(tasks_tool.session(), f'conversation:{ONE}')

    def test_two_conversations_of_one_client_process_are_told_apart(self):
        seen = []
        for name in (ONE, TWO, ONE):
            self.hooked(name)
            self.call(during=lambda: seen.append(tasks_tool.session()))
        self.assertEqual(seen, [f'conversation:{ONE}', f'conversation:{TWO}', f'conversation:{ONE}'])

    def test_the_tool_decides_between_two_waiting_calls(self):
        self.hooked(ONE, 'search')
        self.hooked(TWO, 'tasks')
        self.call(tool='search')
        self.assertEqual(tasks_tool.session(), f'conversation:{ONE}')
        self.call(tool='tasks')
        self.assertEqual(tasks_tool.session(), f'conversation:{TWO}')

    def test_a_call_that_was_never_made_does_not_claim_a_later_one(self):
        self.hooked(ONE, at=time.time() - 60)  # the person refused it
        self.hooked(TWO)
        self.call()
        self.assertEqual(tasks_tool.session(), f'conversation:{TWO}')

    def test_two_calls_of_one_tool_at_the_same_moment_belong_to_neither(self):
        now = time.time()
        self.hooked(ONE, at=now)
        self.hooked(TWO, at=now)
        self.call()
        self.assertTrue(tasks_tool.session().startswith('process:'))

    def test_the_environments_conversation_comes_before_any_other(self):
        with patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': ONE}):
            self.hooked(TWO)
            self.call('claude-code', {OPENCODE: TWO})
            self.assertEqual(tasks_tool.session(), f'conversation:{ONE}')
            self.assertEqual(client_session.served(), [ONE])

    def test_the_server_leaves_its_file_and_takes_everything_away_at_its_end(self):
        self.assertTrue((self.folder / 'client-4242').exists())
        self.hooked(ONE)
        self.hooked(TWO).rename(self.folder / f'client-42421.{TWO}')  # another client's
        client_session.withdraw()
        self.assertEqual([p.name for p in self.folder.iterdir()], [f'client-42421.{TWO}'])

    def test_a_server_that_ends_leaves_the_files_of_the_next_one(self):
        server = self.folder / 'client-4242'
        self.assertEqual(server.read_text(), str(os.getpid()))
        server.write_text('1', encoding='utf-8')  # the client started the next server
        told = self.hooked(ONE)
        client_session.announce()  # this one's renewals go on until it ends
        client_session.withdraw()
        self.assertEqual(server.read_text(), '1')
        self.assertTrue(told.exists())

    def test_a_new_server_does_not_read_what_an_earlier_one_was_told(self):
        client_session.forget()
        self.hooked(ONE)
        client_session.announce()
        self.call()
        self.assertTrue(tasks_tool.session().startswith('process:'))

    def test_every_session_served_has_its_claims_renewed(self):
        for name in ('ses_0one11111111', 'ses_0two22222222'):
            task = tasks.create(name, project='shop', workspace='default')['id']
            self.call('opencode', {OPENCODE: name}, during=lambda: tasks.claim(
                task, actor=tasks_tool.actor('opencode', 'default'), workspace='default'))
        self.assertEqual(tasks_tool.renew_now(), 2)

    def test_a_conversation_quiet_for_a_day_is_no_longer_served(self):
        self.call('opencode', {OPENCODE: 'ses_0one11111111'})
        client_session._served['ses_0one11111111'] -= client_session.KEEP_SECONDS + 1
        self.call('opencode', {OPENCODE: 'ses_0two22222222'})
        self.assertEqual(client_session.served(), ['ses_0two22222222'])

    def test_a_message_sent_before_the_conversation_was_known_reaches_it(self):
        from imprint import agent_activity, agent_messages
        self.addCleanup(agent_activity.end_session)
        agent_activity.start_session(str(self.data), 'default')
        self.call()
        agent_messages.send(tasks_tool.session(), 'Use the blue label')
        self.hooked(ONE)
        self.assertNotIn('Use the blue label', self.call())  # its hook says it
        self.assertIn('Use the blue label', self.waiting(ONE))


class WhoTellsTests(Served):
    """A reply carries what waits only when no hook will (criteria 2 and 3)."""

    def test_without_a_hook_the_next_reply_tells_it_once(self):
        task = self.holding('ses_0one11111111')
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        self.assertIn('Use the new rules', self.call('opencode', {OPENCODE: 'ses_0one11111111'}))
        self.assertEqual(self.call('opencode', {OPENCODE: 'ses_0one11111111'}), 'the answer')

    def test_with_a_hook_no_reply_tells_it_and_the_hook_has_it(self):
        task = self.holding(ONE)
        for n in range(3):
            self.hooked(ONE)
            tasks.comment(task, f'Rule {n}', actor=tasks.USER, workspace='default')
            self.assertEqual(self.call(), 'the answer')
            self.assertIn(f'Rule {n}', self.waiting(ONE))
            self.take(ONE)

    def take(self, conversation):
        """The hook after a call: it leaves its stamp and tells the notice."""
        self.stamped(conversation)
        (self.folder / f'{conversation}.notice-by').write_text('PostToolUse')
        (self.folder / f'{conversation}.notice').unlink()

    def test_cursors_notice_leaves_room_for_what_its_other_hooks_say(self):
        """Cursor drops what they all say together beyond 10,000 characters."""
        from imprint import agent_activity, agent_messages
        self.addCleanup(agent_activity.end_session)
        agent_activity.start_session(str(self.data), 'default')
        self.stamped(ONE)
        self.hooked(ONE)
        self.call()
        for word in ('first', 'second'):
            agent_messages.send(tasks_tool.session(), f'The {word} one. ' + 'x' * 3900)
        self.hooked(ONE)
        self.stamped(ONE)
        self.call()
        self.assertIn('The first one', self.waiting(ONE))
        self.assertLess(len(self.waiting(ONE)), 6001)
        self.assertEqual(notices.take(notices.files(f'conversation:{ONE}'), 'PostToolUse')[:5], 'From ')
        self.hooked(ONE)
        self.stamped(ONE)
        self.call()
        self.assertIn('The second one', self.waiting(ONE))
        self.assertNotIn('The first one', self.waiting(ONE))

    def test_a_hook_that_stops_running_leaves_the_telling_to_the_replies(self):
        task = self.holding(ONE)
        self.hooked(ONE)
        self.assertEqual(self.call(), 'the answer')
        self.stamped(ONE)
        self.assertEqual(self.call(), 'the answer')
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        self.assertIn('Use the new rules', self.call())  # no stamp since the call before
        self.assertEqual(self.call(), 'the answer')
        self.assertEqual(self.waiting(ONE), '')

    def test_a_hook_that_starts_running_takes_it_over(self):
        meta = {OPENCODE: 'ses_0one11111111'}
        task = self.holding('ses_0one11111111')
        self.call('opencode', meta)
        self.stamped('ses_0one11111111')
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        self.assertEqual(self.call('opencode', meta), 'the answer')
        self.assertIn('Use the new rules', self.waiting('ses_0one11111111'))

    def test_a_stamp_from_before_this_server_counts_only_when_recent(self):
        for age, told in ((30, False), (7200, True)):
            with self.subTest(age=age):
                client_session.forget()
                name = f'ses_0aged{age:08d}'
                self.stamped(name)
                at = client_session._STARTED - age
                os.utime(self.folder / f'{name}.hook', (at, at))
                task = self.holding(name, title=f'Aged {age}')
                tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
                self.assertEqual('Use the new rules' in self.call('opencode', {OPENCODE: name}), told)

    def test_calls_made_together_do_not_take_the_missing_stamp_for_a_missing_hook(self):
        task = self.holding(ONE)
        self.hooked(ONE)
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        inner = []
        self.assertEqual(self.call(during=lambda: inner.append(client_session.hears_by_hook())), 'the answer')
        self.assertEqual(inner, [True])
        client_session.ended()
        with patch.object(client_session, 'TOGETHER_SECONDS', 60):
            self.assertEqual(self.call(), 'the answer')

    def test_two_sessions_of_one_server_each_hear_only_their_own(self):
        first, second = self.holding(ONE, 'One'), self.holding(TWO, 'Two')
        for name in (ONE, TWO):
            self.hooked(name)
            self.call()
        tasks.comment(first, 'For the first', actor=tasks.USER, workspace='default')
        tasks.comment(second, 'For the second', actor=tasks.USER, workspace='default')
        tasks_tool._refresh_poked()
        self.assertIn('For the first', self.waiting(ONE))
        self.assertNotIn('For the second', self.waiting(ONE))
        self.assertIn('For the second', self.waiting(TWO))
        self.assertNotIn('For the first', self.waiting(TWO))


class ServerHookTests(Served):
    """Codex on Windows: the hook is a call of this server (ADR 0475)."""

    def hook(self, conversation=ONE, event='PostToolUse'):
        from imprint import server
        result = asyncio.run(server.mcp.call_tool('tasks', {'action': 'hook', 'event': event, 'session': conversation}))
        return json.loads(result.content[0].text)

    def codex(self):
        return self.call('codex-mcp-client', {'sessionId': ONE})

    def test_it_tells_what_waits_once_in_the_form_codex_takes(self):
        task = self.holding(ONE)
        self.codex()
        self.assertEqual(self.hook(), {})
        for event in ('PostToolUse', 'UserPromptSubmit'):
            tasks.comment(task, f'Heard by {event}', actor=tasks.USER, workspace='default')
            answer = self.hook(event=event)['hookSpecificOutput']
            self.assertEqual(answer['hookEventName'], event)
            self.assertIn(f'Heard by {event}', answer['additionalContext'])
            self.assertEqual(self.hook(event=event), {})
        self.assertEqual(self.codex(), 'the answer')

    def test_replies_then_leave_the_telling_to_it(self):
        task = self.holding(ONE)
        self.assertEqual(self.hook(event='UserPromptSubmit'), {})  # before the agent's first call
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        self.assertEqual(self.codex(), 'the answer')
        self.assertIn('Use the new rules', self.hook()['hookSpecificOutput']['additionalContext'])

    def test_it_is_no_call_of_the_agents(self):
        from imprint import server
        with patch.dict(server._session, {'notice': 'Which workspace?'}), \
                patch.object(tasks_tool, 'touch') as touched:
            self.assertEqual(self.hook(), {})
            self.assertEqual(server._session['notice'], 'Which workspace?')
        touched.assert_not_called()

    def test_it_opens_no_database_while_nothing_arrived(self):
        self.holding(ONE)
        self.codex()
        self.hook()
        with patch.object(tasks_tool, '_prepare') as looked:
            before = notices.stamp(ONE)
            self.assertEqual(self.hook(), {})
            self.assertNotEqual(notices.stamp(ONE), before)
        looked.assert_not_called()

    def test_two_calls_within_one_tick_of_the_clock_leave_different_stamps(self):
        with patch.object(notices.time, 'time_ns', return_value=1797454602920080000):
            texts = []
            for _ in range(2):
                notices.leave_stamp(ONE, 'PostToolUse')
                texts.append(notices.stamp(ONE)[1])
        self.assertEqual(len(set(texts)), 2)

    def test_what_names_no_conversation_or_event_gets_nothing(self):
        for conversation, event in (('../../etc', 'PostToolUse'), (None, 'PostToolUse'), (ONE, 'Stop'), (ONE, None)):
            with self.subTest(conversation=conversation, event=event):
                self.assertEqual(self.hook(conversation, event), {})
        self.assertEqual(list(self.folder.glob('*.hook')), [])


@unittest.skipIf(os.name == 'nt', 'Cursor and Grok run this script on Linux, in WSL and on macOS')
class ScriptTests(Served):
    """prompt_notices.sh with what each client gives it."""

    def payload(self, client, event, tool='tasks', server='imprint', conversation=ONE):
        if client == 'cursor':
            return {'conversation_id': conversation, 'generation_id': conversation, 'model': 'default',
                    'tool_use_id': 'call-1\nfc_0', 'mcp_server_name': server, 'tool_name': f'MCP:{tool}',
                    'tool_input': {'sessionId': TWO, 'transcript_path': self.transcript(TWO, 'no-agents-1')},
                    'session_id': conversation, 'hook_event_name': event, 'workspace_roots': ['/home/me/shop'],
                    'transcript_path': self.transcript(conversation)}
        if client == 'grok':
            return {'hookEventName': event, 'sessionId': conversation, 'cwd': '/home/me/shop',
                    'workspaceRoot': '/home/me/shop', 'transcriptPath': self.transcript(conversation), 'toolName': f'{server}__{tool}', 'toolUseId': 'call_0',
                    'toolInput': {'tool_input': {'conversation_id': TWO}}, 'session_id': conversation}
        return {'session_id': conversation, 'cwd': '/home/me/shop', 'hook_event_name': event,
                'tool_name': f'mcp__{server}__{tool}', 'tool_input': {'conversation_id': TWO, 'sessionId': TWO}}

    def transcript(self, conversation, main=None):
        """Where Cursor and Grok keep a conversation's transcript."""
        kept = '/home/me/.client/projects/home-me-shop/agent-transcripts'
        return f'{kept}/{main}/subagents/{conversation}.jsonl' if main else f'{kept}/{conversation}/{conversation}.jsonl'

    def subagents_hook(self, client, event, shell='bash', tool_input=None, **changed):
        """The hook of a call that ONE's subagent TWO makes."""
        payload = {**self.payload(client, event, conversation=TWO), **({'toolInput' if client == 'grok' else 'tool_input':
                   tool_input} if tool_input else {}), 'transcriptPath' if client == 'grok' else 'transcript_path':
                   self.transcript(TWO, ONE), **changed}
        with patch.object(self, 'payload', return_value=payload):
            return self.run_hook(client, event, shell)

    def run_hook(self, client, event, shell='bash', **payload):
        """The hook as ``client`` runs it, started by this process."""
        if not shutil.which(shell):
            self.skipTest(f'needs {shell}')
        command = f"IMPRINT_PROMPT_DATA='{self.data}' IMPRINT_NOTICE_EVENT={event} . '{SCRIPT}'"
        named = {'CURSOR_VERSION': '2026.12.15'} if client == 'cursor' else {}
        done = subprocess.run([shell, '-c', command], text=True, capture_output=True, timeout=slack(30),
                              env={**os.environ, **named}, input=json.dumps(self.payload(client, event, **payload), separators=(',', ':')))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return done.stdout

    def ready(self, conversation=ONE, text='Use the "new" rules'):
        notices.write(notices.files(f'conversation:{conversation}'), ['probe:1'], text)

    def test_each_client_gets_its_own_form_of_the_answer(self):
        for shell in ('sh', 'bash'):
            for client in ('claude', 'cursor', 'grok'):
                for event in ('PostToolUse',) if client == 'cursor' else ('PostToolUse', 'PostToolUseFailure'):
                    with self.subTest(shell=shell, client=client, event=event):
                        self.ready()
                        said = json.loads(self.run_hook(client, event, shell))
                        expected = {'additional_context': 'Use the "new" rules'} if client == 'cursor' else \
                            {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': 'Use the "new" rules'}}
                        self.assertEqual(said, expected)
                        self.assertEqual(self.run_hook(client, event, shell), '')

    def test_a_hook_takes_nothing_where_the_client_drops_what_it_prints(self):
        # Cursor reports a call it refused as a failed one and keeps no context for it.
        for client, event in (('cursor', 'UserPromptSubmit'), ('grok', 'UserPromptSubmit'), ('cursor', 'PostToolUseFailure')):
            with self.subTest(client=client, event=event):
                self.ready()
                self.assertEqual(self.run_hook(client, event), '')
                self.assertIn('new', self.waiting(ONE))
                self.assertIsNone(notices.stamp(ONE))

    def test_a_call_the_person_stopped_leaves_the_notice_for_later(self):
        for shell in ('sh', 'bash'):
            for client, field in (('claude', 'is_interrupt'), ('grok', 'isInterrupt')):
                with self.subTest(shell=shell, client=client):
                    self.ready()
                    stopped = {**self.payload(client, 'PostToolUseFailure'), 'error': 'x' * 5000, field: True}
                    with patch.object(self, 'payload', return_value=stopped):
                        self.assertEqual(self.run_hook(client, 'PostToolUseFailure', shell), '')
                    self.assertIn('new', self.waiting(ONE))
                    with patch.object(self, 'payload', return_value={**stopped, field: False}):
                        self.assertIn('new', self.run_hook(client, 'PostToolUseFailure', shell))

    def test_every_run_after_a_tool_leaves_a_new_stamp(self):
        stamps = []
        for client in ('claude', 'cursor', 'grok'):
            self.run_hook(client, 'PostToolUse')
            stamps.append(notices.stamp(ONE))
        self.assertEqual(len(set(stamps)), 3)
        self.assertNotIn(None, stamps)

    def test_before_a_call_it_tells_the_server_of_the_clients_process(self):
        for shell in ('sh', 'bash'):
            for client in ('cursor', 'grok'):
                with self.subTest(shell=shell, client=client):
                    server = self.folder / f'client-{os.getpid()}'
                    server.touch()
                    self.assertEqual(self.run_hook(client, 'PreToolUse', shell, tool='task_edit'), '')
                    told = self.folder / f'client-{os.getpid()}.{ONE}'
                    self.assertEqual(told.read_text(), 'task_edit')
                    told.unlink()

    def test_the_client_is_found_behind_another_process_and_a_distribution_goes_before_its_id(self):
        (self.folder / f'client-Lab-1.0-{os.getpid()}').touch()
        inner = f"sh '{SCRIPT}' '{self.data}' PreToolUse Lab-1.0; :"
        subprocess.run(['bash', '-c', f'sh -c "{inner}"; :'], check=True, timeout=slack(30),
                       input=json.dumps(self.payload('cursor', 'PreToolUse'), separators=(',', ':')), text=True)
        self.assertTrue((self.folder / f'client-Lab-1.0-{os.getpid()}.{ONE}').exists())

    def test_before_a_call_nothing_is_left_without_a_server_or_for_anothers_tool(self):
        self.run_hook('cursor', 'PreToolUse')  # only client-4242 waits here
        (self.folder / f'client-{os.getpid()}').touch()
        self.run_hook('cursor', 'PreToolUse', server='slack')
        self.run_hook('grok', 'PreToolUse', server='slack')
        self.run_hook('claude', 'PreToolUse')
        self.assertEqual({p.name for p in self.folder.iterdir()}, {'client-4242', f'client-{os.getpid()}'})

    def test_a_subagents_call_is_made_for_its_main_conversation(self):
        server = self.folder / f'client-{os.getpid()}'
        server.touch()
        for shell in ('sh', 'bash'):
            for client in ('cursor', 'grok'):
                for size in (10, 200_000):
                    with self.subTest(shell=shell, client=client, size=size):
                        arguments = {'text': 'x' * size, 'transcript_path': '/tmp/agent-transcripts/no/subagents/no.jsonl'}
                        self.ready()
                        self.subagents_hook(client, 'PreToolUse', shell, arguments)
                        self.assertEqual([p.name for p in self.folder.glob(f'{server.name}.*')], [f'{server.name}.{ONE}'])
                        before = notices.stamp(ONE)
                        self.assertEqual(self.subagents_hook(client, 'PostToolUse', shell, arguments), '')
                        self.assertNotEqual(notices.stamp(ONE), before)
                        self.assertIsNone(notices.stamp(TWO))
                        self.assertIn('new', self.run_hook(client, 'PostToolUse', shell))  # the main one's own call

    def test_the_first_call_of_a_cursor_subagent_names_nobody(self):
        """Its transcript is not there yet, so the last one named is taken for it."""
        told = self.folder / f'client-{os.getpid()}'
        told.touch()
        self.subagents_hook('cursor', 'PreToolUse', transcript_path=None)
        self.assertEqual(list(self.folder.glob(f'{told.name}.*')), [])
        self.stamped(TWO)  # one that has called before and still has none is no subagent
        self.subagents_hook('cursor', 'PreToolUse', transcript_path=None)
        self.assertTrue(told.with_name(f'{told.name}.{TWO}').exists())

    def test_a_call_and_the_hooks_around_it_agree_on_the_session(self):
        task = self.holding(ONE)
        tasks.comment(task, 'Use the new rules', actor=tasks.USER, workspace='default')
        client_session.withdraw()
        with patch.object(client_session, 'client_key', return_value=str(os.getpid())):
            client_session.announce()
            self.run_hook('cursor', 'PreToolUse')
            self.assertEqual(self.call(), 'the answer')
        said = json.loads(self.run_hook('cursor', 'PostToolUse'))['additional_context']
        self.assertIn('Use the new rules', said)
        self.assertEqual(tasks_tool.notices(client='cursor'), '')


class ClientKeyTests(unittest.TestCase):
    def test_a_client_in_wsl_is_named_by_its_distribution_and_process(self):
        for distribution, parent, key in (('Ubuntu-26.04', '812', 'Ubuntu-26.04-812'), ('Ubuntu', '', None),
                                          ('../x', '812', None), ('Ubuntu', '8;1', None)):
            with self.subTest(distribution=distribution, parent=parent), \
                    patch.dict(os.environ, {'IMPRINT_WSL_DISTRO': distribution, 'IMPRINT_CLIENT_PARENT': parent}):
                self.assertEqual(client_session.client_key(), key)

    def test_elsewhere_it_is_the_process_that_started_the_server(self):
        with patch.dict(os.environ, {'IMPRINT_WSL_DISTRO': '', 'IMPRINT_CLIENT_PARENT': ''}):
            self.assertEqual(client_session.client_key(), None if os.name == 'nt' else str(os.getppid()))


if __name__ == '__main__':
    unittest.main()
