"""Claude Code's permission prompts and questions, answered from the
dashboard (ADR 0249): what the hook records, how it waits beside the
terminal's dialog, how it notices the terminal answered first, and what it
gives Claude Code."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agents_live, permission_prompts as pp

from emulation import slack
from test_agents_live import LiveCase

ROOT = Path(__file__).resolve().parent.parent
GITHUB_TOKEN = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'
SUGGESTION = {'type': 'addRules', 'rules': [{'toolName': 'Bash', 'ruleContent': 'npm test:*'}], 'behavior': 'allow',
              'destination': 'localSettings'}
QUESTIONS = {'questions': [
    {'question': 'Which colour?', 'header': 'Colour', 'multiSelect': False,
     'options': [{'label': 'Blue', 'description': 'Calm'}, {'label': 'Red', 'description': 'Loud'}]},
    {'question': 'Which extras?', 'header': 'Extras', 'multiSelect': True,
     'options': [{'label': 'Tests'}, {'label': 'Docs'}, {'label': 'Types'}]}]}
ATTENDED = {'CLAUDE_CODE_ENTRYPOINT': 'cli'}


def bash_payload(transcript=None, command='npm test', **extra):
    return {'session_id': 'c0nv1', 'transcript_path': str(transcript) if transcript else None, 'cwd': '/home/alex/shop',
            'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash',
            'tool_input': {'command': command, 'description': 'Run the tests'},
            'permission_suggestions': [SUGGESTION], **extra}


def question_payload(transcript=None):
    return {**bash_payload(transcript), 'tool_name': 'AskUserQuestion', 'tool_input': QUESTIONS, 'permission_suggestions': []}


def line(record):
    return json.dumps(record) + '\n'


def tool_use(call, name, input_):
    return {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': call, 'name': name,
                                                                              'input': input_}]}}


def tool_result(call):
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': call,
                                                                     'content': 'ok'}]}}


class DataCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.transcript = self.root / 'c0nv1.jsonl'
        self.transcript.write_text(line({'type': 'user', 'message': {'role': 'user', 'content': 'Run the tests'}}))

    def records(self):
        return list(pp.folder(self.data).glob('*.json'))


class WhoTakesPartTests(unittest.TestCase):
    def test_an_attended_claude_code_prompt_takes_part(self):
        self.assertTrue(pp.applies(bash_payload(), ATTENDED))
        self.assertTrue(pp.applies(bash_payload(), {}))  # a WSL session without its entry point

    def test_dispatched_print_mode_unattended_and_cursor_keep_their_behaviour(self):
        self.assertFalse(pp.applies(bash_payload(), {**ATTENDED, 'IMPRINT_DISPATCH_RUN': '01611fb6a25c'}))
        self.assertFalse(pp.applies(bash_payload(), {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'}))
        self.assertFalse(pp.applies(bash_payload(), {'CLAUDE_CODE_ENTRYPOINT': 'sdk-py'}))
        self.assertFalse(pp.applies(bash_payload(), {**ATTENDED, 'CLAUDE_CODE_SESSION_ATTENDED': '0'}))
        self.assertFalse(pp.applies({**bash_payload(), 'cursor_version': '2.1'}, ATTENDED))
        self.assertFalse(pp.applies({**bash_payload(), 'hook_event_name': 'PreToolUse'}, ATTENDED))
        self.assertFalse(pp.applies({**bash_payload(), 'tool_name': ''}, ATTENDED))
        self.assertFalse(pp.applies(None, ATTENDED))


class RecordTests(unittest.TestCase):
    def test_a_permission_prompt_shows_its_tool_redacted_input_and_suggestion(self):
        record = pp.describe(bash_payload(command=f'curl -H "Authorization: token {GITHUB_TOKEN}" api'), now=100.0, pid=42)
        self.assertEqual((record['tool'], record['kind'], record['session'], record['pid']), ('Bash', 'permission', 'c0nv1', 42))
        self.assertNotIn(GITHUB_TOKEN, json.dumps(record))
        self.assertIn('[REDACTED:', record['preview'])
        self.assertEqual(record['description'], 'Run the tests')
        self.assertEqual(record['suggestions'], ["Allow Bash(npm test:*) in this project's local settings"])
        self.assertEqual(record['expires_at'], 100.0 + pp.WAIT_SECONDS)
        self.assertRegex(record['id'], r'^[a-f0-9]{16}$')

    def test_a_question_shows_its_questions_and_options(self):
        record = pp.describe(question_payload())
        self.assertEqual(record['kind'], 'question')
        self.assertEqual(record['preview'], '')
        self.assertEqual([q['question'] for q in record['questions']], ['Which colour?', 'Which extras?'])
        self.assertEqual([o['label'] for o in record['questions'][1]['options']], ['Tests', 'Docs', 'Types'])
        self.assertEqual([q['multi'] for q in record['questions']], [False, True])

    def test_suggestions_read_as_what_they_do(self):
        self.assertEqual(pp.suggestion_label({'type': 'addDirectories', 'directories': ['/tmp/x'], 'destination': 'session'}),
                         'Allow working in /tmp/x for this session')
        self.assertEqual(pp.suggestion_label({'type': 'setMode', 'mode': 'acceptEdits', 'destination': 'session'}),
                         'Accept edits without asking for this session')


class AnswerTests(unittest.TestCase):
    def test_allow_allow_always_and_deny_give_claude_code_its_own_input_and_suggestions(self):
        payload = bash_payload()
        record = pp.describe(payload)
        allow = pp.output(payload, pp.check_answer(record, {'decision': 'allow'}))
        self.assertEqual(allow, {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': {'behavior': 'allow'}}})
        always = pp.output(payload, pp.check_answer(record, {'decision': 'allow_always'}))
        self.assertEqual(always['hookSpecificOutput']['decision'], {'behavior': 'allow', 'updatedPermissions': [SUGGESTION]})
        deny = pp.output(payload, pp.check_answer(record, {'decision': 'deny', 'message': '  use make test  '}))
        self.assertEqual(deny['hookSpecificOutput']['decision']['behavior'], 'deny')
        self.assertTrue(deny['hookSpecificOutput']['decision']['message'].endswith('They said: use make test'))

    def test_a_question_is_answered_with_options_several_and_typed_answers(self):
        payload = question_payload()
        record = pp.describe(payload)
        kept = pp.check_answer(record, {'decision': 'answer', 'answers': [{'options': [0]}, {'options': [2, 0], 'text': 'Lint'}]})
        decision = pp.output(payload, kept)['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'allow')
        self.assertEqual(decision['updatedInput']['answers'], {'Which colour?': 'Blue', 'Which extras?': 'Tests, Types, Lint'})
        self.assertEqual(decision['updatedInput']['questions'], QUESTIONS['questions'])
        typed = pp.check_answer(record, {'decision': 'answer', 'answers': [{'text': 'Green'}, {'options': [1]}]})
        self.assertEqual(pp.output(payload, typed)['hookSpecificOutput']['decision']['updatedInput']['answers'],
                         {'Which colour?': 'Green', 'Which extras?': 'Docs'})

    def test_answers_that_do_not_fit_the_prompt_are_refused(self):
        question = pp.describe(question_payload())
        permission = pp.describe({**bash_payload(), 'permission_suggestions': []})
        for record, given in [
            (question, {'decision': 'allow'}),
            (question, {'decision': 'answer', 'answers': [{'options': [0]}]}),
            (question, {'decision': 'answer', 'answers': [{'options': [0, 1]}, {'options': [0]}]}),
            (question, {'decision': 'answer', 'answers': [{'options': [0], 'text': 'Green'}, {'options': [0]}]}),
            (question, {'decision': 'answer', 'answers': [{'options': [5]}, {'options': [0]}]}),
            (question, {'decision': 'answer', 'answers': [{}, {'options': [0]}]}),
            (question, {'decision': 'answer', 'answers': [{'options': [True]}, {'options': [0]}]}),
            (permission, {'decision': 'allow_always'}),
            (permission, {'decision': 'answer', 'answers': []}),
            (permission, {'decision': 'maybe'}),
            (permission, {'decision': 'deny', 'message': 7}),
            (permission, 'allow'),
        ]:
            with self.subTest(given=given), self.assertRaises(ValueError):
                pp.check_answer(record, given)


class WaitTests(DataCase):
    def wait_async(self, payload, **options):
        found = {}
        # A test that fails leaves a waiter that ends by itself and never keeps the worker running.
        options.setdefault('wait_seconds', slack(30))
        thread = threading.Thread(target=lambda: found.update(out=pp.wait(payload, self.data, **options)), daemon=True)
        thread.start()
        self.addCleanup(thread.join, options['wait_seconds'] + 5)
        deadline = time.monotonic() + slack(2)
        while not self.records() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.records(), 'the waiter never recorded its prompt')
        return thread, found

    def test_the_dashboards_answer_reaches_claude_code_and_the_files_go(self):
        payload = bash_payload(self.transcript)
        thread, found = self.wait_async(payload, poll=0.05)
        [record] = pp.pending(self.data)
        self.assertEqual(record['tool'], 'Bash')
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow_always'}), {'state': 'delivered'})
        thread.join(slack(5))
        self.assertEqual(found['out']['hookSpecificOutput']['decision']['updatedPermissions'], [SUGGESTION])
        # Only a marker that it was answered stays a minute, for prompts of identical calls; no input in it.
        [marker] = pp.folder(self.data).iterdir()
        self.assertEqual(marker.name, f"{record['id']}.answered.json")
        self.assertEqual(sorted(json.loads(marker.read_text())), ['answered_at', 'created_at', 'digest', 'session', 'tool'])
        pp.pending(self.data, now=time.time() + pp.ORPHAN_SECONDS + 5)
        self.assertEqual(list(pp.folder(self.data).iterdir()), [])
        with self.assertRaises(LookupError):
            pp.answer(self.data, record['id'], {'decision': 'allow'})

    def test_a_second_answer_is_refused_and_a_bad_one_is_not_written(self):
        payload = bash_payload(self.transcript)
        record = pp.describe(payload)
        pp._write(pp.folder(self.data) / f"{record['id']}.json", record)
        with self.assertRaises(ValueError):
            pp.answer(self.data, record['id'], {'decision': 'answer', 'answers': []}, settle=0)
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'deny'}, settle=0), {'state': 'sent'})
        with self.assertRaises(LookupError):
            pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=0)
        with self.assertRaises(LookupError):
            pp.answer(self.data, '../../etc', {'decision': 'allow'}, settle=0)
        self.assertTrue(pp.pending(self.data)[0]['answered'])

    def test_the_terminal_answering_first_ends_the_wait(self):
        with open(self.transcript, 'a') as handle:  # an earlier call of the same command, already done
            handle.write(line(tool_use('old', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
            handle.write(line(tool_result('old')))
            handle.write(line(tool_use('c1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        time.sleep(0.2)
        self.assertTrue(thread.is_alive())
        started = time.monotonic()
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        thread.join(slack(5))
        self.assertLess(time.monotonic() - started, 2)
        self.assertIsNone(found['out'])
        self.assertEqual(self.records(), [])

    def test_a_result_for_another_call_does_not_end_it_but_an_interrupt_does(self):
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
            handle.write(line(tool_use('r1', 'Read', {'file_path': '/x'})))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('r1')))
            handle.write(line({'type': 'user', 'isMeta': True, 'message': {'role': 'user', 'content': 'hook context'}}))
        time.sleep(0.3)
        self.assertTrue(thread.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'text', 'text': '[Request interrupted by user for tool use]'}]}}))
        thread.join(slack(5))
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

    def test_a_call_written_after_the_hook_started_and_its_result_end_it(self):
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c9', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        time.sleep(0.2)
        self.assertTrue(thread.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c9')))
        thread.join(slack(5))
        self.assertIsNone(found['out'])

    def test_a_subagents_call_is_found_in_its_own_transcript(self):
        sub = self.root / 'c0nv1' / 'subagents' / 'agent-1.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_text(line(tool_use('s1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(sub, 'a') as handle:
            handle.write(line(tool_result('s1')))
        thread.join(slack(5))
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

    def test_a_subagents_result_written_before_the_first_look_ends_it(self):
        sub = self.root / 'c0nv1' / 'subagents' / 'agent-1.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_text(line(tool_use('s1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        settlement = pp.Settlement(str(self.transcript), 'Bash', {'command': 'npm test', 'description': 'Run the tests'})
        with open(sub, 'a') as handle:  # before the hook first looks, as on a loaded machine
            handle.write(line(tool_result('s1')))
        self.assertTrue(settlement.settled())

    def test_a_subagent_begun_after_the_hook_started_is_read_from_its_start(self):
        settlement = pp.Settlement(str(self.transcript), 'Bash', {'command': 'npm test', 'description': 'Run the tests'})
        sub = self.root / 'c0nv1' / 'subagents' / 'agent-2.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_text(line(tool_use('s2', 'Bash', {'command': 'npm test', 'description': 'Run the tests'}))
                       + line(tool_result('s2')))
        self.assertTrue(settlement.settled())

    def subagent(self, name, *records):
        sub = self.root / 'c0nv1' / 'subagents' / f'{name}.jsonl'
        sub.parent.mkdir(parents=True, exist_ok=True)
        with open(sub, 'a') as handle:
            handle.writelines(line(record) for record in records)

    def test_a_subagents_opening_task_is_not_the_persons_prompt(self):
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        settlement = pp.Settlement(str(self.transcript), 'Bash', {'command': 'npm test', 'description': 'Run the tests'})
        # Claude Code starts a subagent before the hook first looks: its transcript opens with its task.
        self.subagent('agent-3', {'type': 'user', 'message': {'role': 'user', 'content': 'Review the change'}},
                      {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'Look at a.py'}]}})
        self.assertFalse(settlement.settled())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        self.assertTrue(settlement.settled())

    def test_a_recent_subagents_task_does_not_hide_the_main_agents_call(self):
        self.subagent('agent-5', {'type': 'user', 'message': {'role': 'user', 'content': 'Review the change'}})
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        settlement = pp.Settlement(str(self.transcript), 'Bash', {'command': 'npm test', 'description': 'Run the tests'})
        self.assertFalse(settlement.settled())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        self.assertTrue(settlement.settled())

    def test_an_old_interrupt_in_a_subagent_clears_only_that_subagents_calls(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        # The person stopped a subagent's call just before the main agent asked for the same.
        self.subagent('agent-6', {'type': 'user', 'message': {'role': 'user', 'content': 'Run the suite'}},
                      tool_use('s6', 'Bash', same),
                      {'type': 'user', 'message': {'role': 'user', 'content': [
                          {'type': 'text', 'text': '[Request interrupted by user for tool use]'}]}})
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c1', 'Bash', same)))
        settlement = pp.Settlement(str(self.transcript), 'Bash', same)
        self.assertFalse(settlement.settled())
        self.subagent('agent-6', tool_result('s6'))  # the stopped call is not the one asking
        self.assertFalse(settlement.settled())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        self.assertTrue(settlement.settled())

    def test_an_interrupt_in_a_subagent_begun_after_the_hook_started_ends_it(self):
        settlement = pp.Settlement(str(self.transcript), 'Bash', {'command': 'npm test', 'description': 'Run the tests'})
        self.subagent('agent-4', {'type': 'user', 'message': {'role': 'user', 'content': 'Run the suite'}},
                      tool_use('s4', 'Bash', {'command': 'npm test', 'description': 'Run the tests'}))
        self.assertFalse(settlement.settled())
        self.subagent('agent-4', {'type': 'user', 'message': {'role': 'user', 'content': [
            {'type': 'text', 'text': '[Request interrupted by user for tool use]'}]}})
        self.assertTrue(settlement.settled())

    def test_identical_calls_in_parallel_keep_their_prompts_until_each_has_its_result(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': same},
                {'type': 'tool_use', 'id': 'c2', 'name': 'Bash', 'input': same}]}}))
        first, first_found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        second, second_found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        for _ in range(100):
            if len(pp.pending(self.data)) == 2:
                break
            time.sleep(0.02)
        with open(self.transcript, 'a') as handle:  # the terminal answers the first call only
            handle.write(line(tool_result('c1')))
        time.sleep(0.4)
        # Both were waiting: nothing tells which prompt that result settled, so both stay answerable.
        self.assertTrue(first.is_alive() and second.is_alive())
        self.assertEqual(len(pp.pending(self.data)), 2)
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c2')))
        first.join(slack(5))
        second.join(slack(5))
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertIsNone(first_found['out'])
        self.assertIsNone(second_found['out'])
        self.assertEqual(self.records(), [])

    def test_identical_calls_asked_one_after_the_other_end_on_their_own_results(self):
        # Claude Code 2.1.332 asks for a message's identical calls one at a time.
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': same},
                {'type': 'tool_use', 'id': 'c2', 'name': 'Bash', 'input': same}]}}))
        first, first_found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:  # the terminal answers the first
            handle.write(line(tool_result('c1')))
        first.join(slack(5))
        self.assertFalse(first.is_alive())
        self.assertIsNone(first_found['out'])
        second, second_found = self.wait_async(bash_payload(self.transcript), poll=0.05)  # then Claude Code asks again
        time.sleep(0.3)
        self.assertTrue(second.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c2')))
        second.join(slack(5))
        self.assertFalse(second.is_alive())
        self.assertEqual(self.records(), [])

    def test_a_result_stamped_before_the_hook_started_is_not_its_own(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': same},
                {'type': 'tool_use', 'id': 'c2', 'name': 'Bash', 'input': same}]}}))
        stamped = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(time.time() - 1)) + '.000Z'
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:  # the first call's result, flushed only now
            handle.write(line({**tool_result('c1'), 'timestamp': stamped}))
        time.sleep(0.4)
        self.assertTrue(thread.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c2')))
        thread.join(slack(5))
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

    def test_a_result_after_a_twin_was_answered_from_the_dashboard_may_be_the_twins(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': same},
                {'type': 'tool_use', 'id': 'c2', 'name': 'Bash', 'input': same}]}}))
        first, first_found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        [first_record] = pp.pending(self.data)
        second, second_found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        for _ in range(100):
            if len(pp.pending(self.data)) == 2:
                break
            time.sleep(0.02)
        [second_record] = [r for r in pp.pending(self.data) if r['id'] != first_record['id']]
        self.assertEqual(pp.answer(self.data, second_record['id'], {'decision': 'allow'}), {'state': 'delivered'})
        second.join(slack(5))
        self.assertIsNotNone(second_found['out'])
        with open(self.transcript, 'a') as handle:  # the call the dashboard allowed ends
            handle.write(line(tool_result('c2')))
        time.sleep(0.4)
        self.assertTrue(first.is_alive())
        self.assertEqual([r['id'] for r in pp.pending(self.data)], [first_record['id']])
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        first.join(slack(5))
        self.assertFalse(first.is_alive())
        self.assertIsNone(first_found['out'])

    def test_a_payloads_tool_use_id_is_the_call_that_asks(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 'c1', 'name': 'Bash', 'input': same},
                {'type': 'tool_use', 'id': 'c2', 'name': 'Bash', 'input': same}]}}))
        thread, found = self.wait_async(bash_payload(self.transcript, tool_use_id='c2'), poll=0.05)
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        time.sleep(0.3)
        self.assertTrue(thread.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c2')))
        thread.join(slack(5))
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

    def test_a_call_an_earlier_interrupt_ended_does_not_hold_the_prompt(self):
        same = {'command': 'npm test', 'description': 'Run the tests'}
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('old', 'Bash', same)))  # interrupted, never given a result
            handle.write(line({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'text', 'text': '[Request interrupted by user]'}]}}))
            handle.write(line({'type': 'user', 'message': {'role': 'user', 'content': 'Run them again'}}))
            handle.write(line(tool_use('c1', 'Bash', same)))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        thread.join(slack(5))
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

    def test_a_background_tasks_notice_does_not_end_it(self):
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_use('c1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(self.transcript, 'a') as handle:
            handle.write(line({'type': 'user', 'message': {'role': 'user', 'content':
                                '<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>'}}))
        time.sleep(0.3)
        self.assertTrue(thread.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        thread.join(slack(5))
        self.assertIsNone(found['out'])

    def test_an_answer_the_terminal_beat_is_reported_closed_and_left_nowhere(self):
        record = pp.describe(bash_payload(self.transcript))
        path = pp.folder(self.data) / f"{record['id']}.json"
        pp._write(path, record)
        checked = pp.check_answer

        def hook_ends_meanwhile(*args):  # the hook removes its record between the API's read and its write
            path.unlink()
            return checked(*args)

        with patch.object(pp, 'check_answer', hook_ends_meanwhile), self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=1)
        self.assertEqual(str(raised.exception), pp.CLOSED)
        self.assertEqual(list(pp.folder(self.data).iterdir()), [])

    def refuse(self, name, times, seconds):
        """Windows refuses a file for some milliseconds after it was renamed
        into place; it is tried again for ``seconds``."""
        real, left = Path.read_text, [times]

        def read_text(path, *args, **options):
            if path.name.endswith(name) and left[0]:
                left[0] -= 1
                raise PermissionError(13, 'Permission denied', str(path))
            return real(path, *args, **options)
        for patcher in (patch.object(Path, 'read_text', read_text), patch.object(pp, 'READ_SECONDS', seconds)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_prompt_file_windows_refuses_for_a_moment_is_listed(self):
        record = pp.describe(bash_payload())
        record['expires_at'] = time.time() + 60
        pp._write(pp.folder(self.data) / f"{record['id']}.json", record)
        self.refuse(f"{record['id']}.json", 3, slack(3))
        self.assertEqual([r['id'] for r in pp.pending(self.data)], [record['id']])

    def test_a_prompt_file_that_stays_refused_counts_as_missing(self):
        record = pp.describe(bash_payload())
        record['expires_at'] = time.time() + 60
        path = pp.folder(self.data) / f"{record['id']}.json"
        pp._write(path, record)
        self.refuse(path.name, 1000, pp.READ_SECONDS)
        self.assertEqual(pp.pending(self.data), [])
        self.assertTrue(path.exists())

    def test_the_dashboards_own_answer_is_delivered_when_windows_refuses_the_taken_file_for_a_moment(self):
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        [record] = pp.pending(self.data)
        self.refuse('.taken.json', 3, slack(3))
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=slack(3)), {'state': 'delivered'})
        thread.join(slack(5))
        self.assertIsNotNone(found['out'])

    def test_delivered_means_the_hook_took_the_answer(self):
        record = pp.describe(bash_payload(self.transcript))
        path = pp.folder(self.data) / f"{record['id']}.json"
        pp._write(path, record)
        answer_path, taken = pp._answer_paths(path)
        # A record whose hook does not look: the answer waits, nothing claims delivery.
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=0.3), {'state': 'sent'})
        self.assertTrue(answer_path.exists())
        token = json.loads(answer_path.read_text())['token']
        os.rename(answer_path, taken)  # what the hook does as it takes it
        path.unlink()
        self.assertEqual(pp._delivery(path, token=token), 'delivered')
        self.assertFalse(taken.exists())
        # The hook ended without it: its answer is gone and the API reports the prompt closed.
        pp._write(path, record)
        pp._write(answer_path, {'decision': 'allow', 'token': 'deadbeefdeadbeef'})
        path.unlink()
        self.assertEqual(pp._delivery(path, token='deadbeefdeadbeef'), 'closed')
        self.assertEqual(list(pp.folder(self.data).iterdir()), [])

    def test_a_second_answer_after_the_hook_took_the_first_is_refused(self):
        # Two tabs: the hook takes Deny, then Allow must not steal Deny's acknowledgement.
        record = pp.describe(bash_payload(self.transcript))
        path = pp.folder(self.data) / f"{record['id']}.json"
        pp._write(path, record)
        answer_path, taken = pp._answer_paths(path)
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'deny'}, settle=0), {'state': 'sent'})
        os.rename(answer_path, taken)
        # Before the answered marker: the submission path is free, but the taken file is not.
        # (Before the fix, Allow was written and reported delivered by consuming Deny's taken file.)
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=1)
        self.assertEqual(str(raised.exception), pp.ALREADY)
        self.assertFalse(answer_path.exists())
        self.assertTrue(taken.exists())
        deny = json.loads(taken.read_text())
        self.assertEqual(deny['decision'], 'deny')
        self.assertEqual(pp._delivery(path, token=deny['token']), 'delivered')
        self.assertFalse(taken.exists())

    def test_answers_left_without_their_prompt_are_removed_once_old(self):
        folder = pp.folder(self.data)
        folder.mkdir(parents=True, exist_ok=True)
        kept = pp.describe(bash_payload())
        pp._write(folder / f"{kept['id']}.json", kept)
        pp._write(folder / f"{kept['id']}.answer.json", {'decision': 'allow'})
        for name in ('0123456789abcdef.answer.json', 'fedcba9876543210.taken.json'):
            pp._write(folder / name, {'decision': 'allow'})
        self.assertEqual(len(pp.pending(self.data)), 1)
        self.assertEqual(len(list(folder.iterdir())), 4)  # young: the API may still be looking
        found = pp.pending(self.data, now=time.time() + pp.ORPHAN_SECONDS + 5, alive=lambda pid: True)
        self.assertEqual([r['id'] for r in found], [kept['id']])
        self.assertTrue(found[0]['answered'])  # an answer beside its prompt stays for the hook
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted([f"{kept['id']}.json", f"{kept['id']}.answer.json"]))

    def test_the_wait_is_bounded_and_cleans_up(self):
        started = time.monotonic()
        self.assertIsNone(pp.wait(bash_payload(self.transcript), self.data, wait_seconds=0.3, poll=0.05))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(self.records(), [])

    def test_prompts_whose_hook_is_gone_or_past_their_time_are_dropped(self):
        alive = pp.describe(bash_payload(), pid=1)
        dead = pp.describe(bash_payload(), pid=2)
        old = {**pp.describe(bash_payload(), pid=1), 'expires_at': 1.0}
        for record in (alive, dead, old):
            pp._write(pp.folder(self.data) / f"{record['id']}.json", record)
        found = pp.pending(self.data, alive=lambda pid: pid == 1)
        self.assertEqual([r['id'] for r in found], [alive['id']])
        self.assertEqual(len(self.records()), 1)


class HookProcessTests(DataCase):
    def run_hook(self, payload, env, answer_with=None):
        environment = {**{k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE_CODE_', 'IMPRINT_'))}, **env}
        process = subprocess.Popen([sys.executable, str(ROOT / 'imprint' / 'hook_entry.py'), 'permission-request', str(self.data)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   env=environment)
        process.stdin.write(json.dumps(payload))
        process.stdin.close()
        if answer_with is not None:
            for _ in range(200):
                found = pp.pending(self.data)
                if found:
                    self.state = pp.answer(self.data, found[0]['id'], answer_with, settle=10)
                    break
                time.sleep(0.05)
        out = process.stdout.read()
        process.wait(20)
        process.stdout.close()
        process.stderr.close()
        return out

    def test_a_dispatched_run_gets_no_decision_at_once(self):
        started = time.monotonic()
        out = self.run_hook(bash_payload(self.transcript), {'IMPRINT_DISPATCH_RUN': 'r1', 'CLAUDE_CODE_ENTRYPOINT': 'cli'})
        self.assertEqual(out, '')
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.records(), [])

    def test_the_hook_prints_the_dashboards_answer_to_a_question(self):
        out = self.run_hook(question_payload(self.transcript), {'CLAUDE_CODE_ENTRYPOINT': 'cli'},
                            answer_with={'decision': 'answer', 'answers': [{'options': [1]}, {'options': [1]}]})
        decision = json.loads(out)['hookSpecificOutput']['decision']
        self.assertEqual(decision['updatedInput']['answers'], {'Which colour?': 'Red', 'Which extras?': 'Docs'})
        self.assertEqual(self.state, {'state': 'delivered'})  # the hook took it, and said so by taking it
        self.assertEqual([p.suffixes for p in pp.folder(self.data).iterdir()], [['.answered', '.json']])


class LiveTests(unittest.TestCase):
    """Live and Needs you show a prompt on its session's card, or alone."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)

    def test_a_session_with_a_prompt_needs_the_persons_answer_exactly(self):
        prompt = pp.describe(bash_payload())
        state, doing = agents_live._prompted({'kind': 'testing', 'label': 'Testing', 'detail': 'npm test'}, prompt)
        self.assertEqual(state, 'needs_answer')
        self.assertEqual((doing['rule'], doing['label'], doing['hint']),
                         ('permission', 'Asks your permission', 'Answer it here or in its terminal'))
        self.assertEqual(doing['prompt']['id'], prompt['id'])
        self.assertNotIn('pid', doing['prompt'])
        question = pp.describe(question_payload())
        state, doing = agents_live._prompted({'kind': 'asking', 'label': 'Asking', 'detail': ''}, question)
        self.assertEqual((doing['rule'], doing['question'], doing['options']), ('choice', 'Which colour?', ['Blue', 'Red']))

    def test_needs_you_answers_a_prompt_whose_session_live_does_not_show(self):
        from imprint import needs_you
        prompt = pp.describe(bash_payload())
        with patch.object(agents_live, 'prompts', return_value=[prompt]), \
                patch.object(agents_live.agent_activity, 'connected_sessions', return_value=[]):
            [row] = needs_you._answers('default')
        self.assertEqual((row['kind'], row['id'], row['prompt']['id']), ('answer', f"prompt:{prompt['id']}", prompt['id']))
        self.assertIn('Claude Code asks: Bash: Run the tests', row['reason'])
        self.assertEqual(needs_you.beyond([row], ['sess-1']), [row])



class LiveReportTests(LiveCase):
    def test_live_puts_a_prompt_on_its_sessions_card_and_the_api_answers_it(self):
        now = time.time()
        self.session('claude-code', '/home/alex/code/shop', board='conversation:c0nv1', name='grimforge')
        self.transcript(self.home / '.claude' / 'projects' / '-home-alex-code-shop' / 'c0nv1.jsonl',
                        [{'type': 'user', 'timestamp': '2026-11-29T08:00:00.000Z', 'message': {'role': 'user', 'content': 'Go'}}])
        mine = {**pp.describe(bash_payload(), now=now), 'pid': os.getpid()}
        other = {**pp.describe({**bash_payload(), 'session_id': 'elsewhere'}, now=now), 'pid': os.getpid()}
        for record in (mine, other):
            pp._write(pp.folder(self.data) / f"{record['id']}.json", record)
        with patch.object(agents_live, '_runs', return_value=[]):
            report = agents_live.live(now)
        [agent] = report['agents']
        self.assertEqual((agent['state'], agent['activity']['rule']), ('needs_answer', 'permission'))
        self.assertEqual([p['id'] for p in agent['prompts']], [mine['id']])
        self.assertEqual([p['id'] for p in report['prompts']], [other['id']])
        self.assertEqual(report['counts']['needs_answer'], 1)
        from imprint import needs_you
        with patch.object(agents_live.live_transcripts, 'read', side_effect=AssertionError('prompt is authoritative')):
            self.assertEqual(needs_you._answers('default'), needs_you._answers('default', report))
        from imprint.api import app
        from dashboard_client import dashboard_client
        client = dashboard_client(app)
        listed = client.get('/api/agents/prompts').json()['prompts']
        self.assertEqual({p['id'] for p in listed}, {mine['id'], other['id']})
        refused = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'answer', 'answers': []})
        self.assertEqual(refused.status_code, 400)
        sent = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'deny', 'message': 'not now'})
        self.assertEqual(sent.status_code, 200)
        self.assertIn(sent.json()['state'], ('sent', 'delivered'))
        again = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'allow'})
        self.assertEqual(again.status_code, 409)
        # The hook takes Deny; until its prompt is removed, another tab's Allow is refused and Deny stays delivered.
        answer_path, taken = pp._answer_paths(pp.folder(self.data) / f"{mine['id']}.json")
        os.rename(answer_path, taken)
        late = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'allow'})
        self.assertEqual(late.status_code, 409, late.json())
        self.assertEqual(late.json()['error'], pp.ALREADY)
        self.assertFalse(answer_path.exists())
        self.assertEqual(json.loads(taken.read_text())['decision'], 'deny')



# ── Cursor CLI's shell and MCP calls (ADR 0277) ───────────────────────

INTERACTIVE = ['--trust']   # Cursor's own command line in a terminal session


def cursor_shell(command='touch notes.txt', **extra):
    """A beforeShellExecution payload as Cursor CLI 2026.11.22 sends it (checked in WSL, 2026-11-30)."""
    return {'conversation_id': 'f2dc5f87', 'session_id': 'f2dc5f87', 'generation_id': 'g1', 'model': 'default',
            'command': command, 'cwd': '', 'sandbox': False, 'tool_use_id': '6a237225',
            'hook_event_name': 'beforeShellExecution', 'cursor_version': '2026.11.22-e9042b2',
            'workspace_roots': ['/home/alex/shop'], 'user_email': None, 'transcript_path': None, **extra}


def cursor_mcp(**extra):
    return {**cursor_shell(), 'hook_event_name': 'beforeMCPExecution', 'tool_name': 'echo', 'tool_input': '{"text":"hello"}',
            'mcp_server_name': 'echoer', 'command': 'python3 echo.py', **extra}


class CursorTakesPartTests(unittest.TestCase):
    """The hook waits only for a call Cursor will ask about, in a session a person attends."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name)
        self.env = {'CURSOR_CONFIG_DIR': str(self.config)}

    def settings(self, **config):
        (self.config / 'cli-config.json').write_text(json.dumps({'version': 1, **config}))

    def test_a_shell_or_mcp_call_cursor_will_ask_about_takes_part(self):
        self.settings(permissions={'allow': ['Shell(ls)'], 'deny': []}, approvalMode='allowlist')
        self.assertTrue(pp.cursor_applies(cursor_shell(), self.env, INTERACTIVE))
        self.assertTrue(pp.cursor_applies(cursor_mcp(), self.env, INTERACTIVE))
        self.assertTrue(pp.cursor_applies(cursor_shell(), self.env, None))  # Cursor's command line unknown: offered
        self.assertTrue(pp.cursor_applies(cursor_shell('ls && touch x'), self.env, INTERACTIVE))  # touch still asks

    def test_dispatched_print_mode_run_everything_and_auto_review_are_left_alone(self):
        self.settings(permissions={'allow': [], 'deny': []})
        self.assertFalse(pp.cursor_applies(cursor_shell(), {**self.env, 'IMPRINT_DISPATCH_RUN': 'r1'}, INTERACTIVE))
        for flag in ('-p', '--print', '-f', '--force', '--yolo', '--auto-review'):
            self.assertFalse(pp.cursor_applies(cursor_shell(), self.env, ['--trust', flag]), flag)
        self.settings(approvalMode='unrestricted')
        self.assertFalse(pp.cursor_applies(cursor_shell(), self.env, INTERACTIVE))

    def test_calls_cursor_settles_by_itself_are_left_alone(self):
        self.settings(permissions={'allow': ['Shell(ls)', 'Shell(git status)', 'Mcp(echoer:*)'], 'deny': ['Shell(rm)']})
        self.assertFalse(pp.cursor_applies(cursor_shell(sandbox=True), self.env, INTERACTIVE))  # runs in the sandbox
        self.assertFalse(pp.cursor_applies(cursor_shell('ls -la'), self.env, INTERACTIVE))
        self.assertFalse(pp.cursor_applies(cursor_shell('FOO=1 git status | ls'), self.env, INTERACTIVE))
        self.assertFalse(pp.cursor_applies(cursor_shell('rm -rf build'), self.env, INTERACTIVE))  # Cursor refuses it
        self.assertFalse(pp.cursor_applies(cursor_mcp(), self.env, INTERACTIVE))
        self.assertTrue(pp.cursor_applies(cursor_shell('git push'), self.env, INTERACTIVE))

    def test_a_projects_own_lists_count_too(self):
        self.settings(permissions={'allow': [], 'deny': []})
        project = self.config / 'shop'
        (project / '.cursor').mkdir(parents=True)
        (project / '.cursor' / 'cli.json').write_text(json.dumps({'permissions': {'allow': ['Shell(touch)']}}))
        self.assertFalse(pp.cursor_applies(cursor_shell(workspace_roots=[str(project)]), self.env, INTERACTIVE))

    def test_other_payloads_never_take_part(self):
        self.assertFalse(pp.cursor_applies(bash_payload(), self.env, INTERACTIVE))  # Claude Code's
        self.assertFalse(pp.cursor_applies({**cursor_shell(), 'hook_event_name': 'preToolUse'}, self.env, INTERACTIVE))
        self.assertFalse(pp.cursor_applies(cursor_shell(command=' '), self.env, INTERACTIVE))
        self.assertFalse(pp.cursor_applies({**cursor_shell(), 'conversation_id': None, 'session_id': None}, self.env, INTERACTIVE))
        self.assertFalse(pp.cursor_applies(None, self.env, INTERACTIVE))

    def test_cursors_command_line_is_read_from_the_hooks_ancestors(self):
        proc = self.config / 'proc'
        for pid, parent, argv in ((40, 30, ['python3', 'hook_entry.py']), (30, 20, ['/bin/bash', '-c', 'hook']),
                                  (20, 1, ['cursor-agent', '--use-system-ca', '/v/cursor-agent/versions/1/index.js', '-p', 'go'])):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / 'cmdline').write_bytes('\0'.join(argv).encode() + b'\0')
            (proc / str(pid) / 'stat').write_text(f'{pid} (some (name)) S {parent} 1 1 0')
        environ = {'IMPRINT_CLIENT_PROC': str(proc), 'IMPRINT_CLIENT_PID': '40'}
        self.assertEqual(pp._cursor_args(environ), ['-p', 'go'])
        self.assertIsNone(pp._cursor_args({'IMPRINT_CLIENT_PROC': str(proc), 'IMPRINT_CLIENT_PID': '99'}))


class CursorRecordTests(DataCase):
    def test_the_record_shows_the_call_redacted_and_says_allow_is_in_the_terminal(self):
        record = pp.cursor_describe(cursor_shell(f'curl -H "Authorization: token {GITHUB_TOKEN}" api'), now=100.0, pid=7)
        self.assertEqual((record['client'], record['tool'], record['kind'], record['session'], record['cwd']),
                         ('cursor', 'Shell', 'permission', 'f2dc5f87', '/home/alex/shop'))
        self.assertTrue(record['terminal_allow'])
        self.assertNotIn(GITHUB_TOKEN, json.dumps(record))
        self.assertEqual(record['expires_at'], 100.0 + pp.CURSOR_WAIT_SECONDS)
        mcp = pp.cursor_describe(cursor_mcp())
        self.assertEqual((mcp['tool'], mcp['preview']), ('MCP echoer: echo', '{\n "text": "hello"\n}'))

    def test_a_cursor_call_takes_deny_or_the_terminal_and_nothing_else(self):
        record = pp.cursor_describe(cursor_shell())
        self.assertEqual(pp.check_answer(record, {'decision': 'deny', 'message': ' not now '}), {'decision': 'deny', 'message': 'not now'})
        self.assertEqual(pp.check_answer(record, {'decision': 'terminal'}), {'decision': 'terminal'})
        for wrong in ({'decision': 'allow'}, {'decision': 'allow_always'}, {'decision': 'answer', 'answers': []}):
            with self.assertRaisesRegex(ValueError, 'only in its terminal'):
                pp.check_answer(record, wrong)

    def test_deny_gives_cursor_the_persons_reason_for_the_terminal_and_the_agent(self):
        out = pp.cursor_output({'decision': 'deny', 'message': 'Use the staging bucket'})
        self.assertEqual(out['permission'], 'deny')
        self.assertEqual(out['user_message'], out['agent_message'])
        self.assertIn('Use the staging bucket', out['user_message'])
        self.assertIsNone(pp.cursor_output({'decision': 'terminal'}))

    def test_the_dashboards_deny_reaches_cursor_and_the_files_go(self):
        result = {}
        waiter = threading.Thread(target=lambda: result.update(out=pp.cursor_wait(cursor_shell(), self.data, wait_seconds=10, poll=0.05)), daemon=True)
        waiter.start()
        for _ in range(100):
            if pp.pending(self.data):
                break
            time.sleep(0.05)
        [record] = pp.pending(self.data)
        self.assertEqual(record['client'], 'cursor')
        with self.assertRaisesRegex(ValueError, 'only in its terminal'):
            pp.answer(self.data, record['id'], {'decision': 'allow'})
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'deny', 'message': 'No'}, settle=5), {'state': 'delivered'})
        waiter.join(10)
        self.assertEqual(result['out']['permission'], 'deny')
        self.assertIn('They said: No', result['out']['user_message'])
        self.assertEqual(self.records(), [])

    def test_ask_in_the_terminal_now_ends_the_wait_at_once(self):
        result = {}
        started = time.monotonic()
        waiter = threading.Thread(target=lambda: result.update(out=pp.cursor_wait(cursor_shell(), self.data, wait_seconds=30, poll=0.05)), daemon=True)
        waiter.start()
        for _ in range(100):
            if pp.pending(self.data):
                break
            time.sleep(0.05)
        [record] = pp.pending(self.data)
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'terminal'}, settle=5), {'state': 'delivered'})
        waiter.join(10)
        self.assertIsNone(result['out'])
        self.assertLess(time.monotonic() - started, 10)

    def test_without_an_answer_cursors_prompt_waits_no_longer_than_the_wait(self):
        started = time.monotonic()
        self.assertIsNone(pp.cursor_wait(cursor_shell(), self.data, wait_seconds=0.3, poll=0.05))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(self.records(), [])
        self.assertLessEqual(pp.CURSOR_WAIT_SECONDS + 5, 15)  # setup's Cursor timeout (CursorApprovalTimeout) covers it


class CursorHookProcessTests(DataCase):
    def run_hook(self, payload, env):
        environment = {**{k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE_CODE_', 'IMPRINT_', 'CURSOR_'))},
                       'CURSOR_CONFIG_DIR': str(self.root), **env}
        return subprocess.run([sys.executable, str(ROOT / 'imprint' / 'hook_entry.py'), 'cursor-approval', str(self.data)],
                              input=json.dumps(payload), capture_output=True, text=True, env=environment, timeout=30)

    def test_a_dispatched_run_and_a_sandboxed_command_go_on_at_once(self):
        started = time.monotonic()
        self.assertEqual(self.run_hook(cursor_shell(), {'IMPRINT_DISPATCH_RUN': 'r1'}).stdout, '')
        self.assertEqual(self.run_hook(cursor_shell(sandbox=True), {}).stdout, '')
        self.assertLess(time.monotonic() - started, pp.CURSOR_WAIT_SECONDS)
        self.assertEqual(self.records(), [])

    def test_the_hook_prints_the_dashboards_deny(self):
        process = subprocess.Popen([sys.executable, str(ROOT / 'imprint' / 'hook_entry.py'), 'cursor-approval', str(self.data)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   env={**{k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE_CODE_', 'IMPRINT_', 'CURSOR_'))},
                                        'CURSOR_CONFIG_DIR': str(self.root)})
        process.stdin.write(json.dumps(cursor_shell()))
        process.stdin.close()
        for _ in range(200):
            found = pp.pending(self.data)
            if found:
                pp.answer(self.data, found[0]['id'], {'decision': 'deny'}, settle=10)
                break
            time.sleep(0.05)
        out = process.stdout.read()
        process.wait(20)
        process.stdout.close()
        process.stderr.close()
        self.assertEqual(json.loads(out)['permission'], 'deny')


class CursorLiveTests(unittest.TestCase):
    def test_a_cursor_call_on_its_card_says_allow_is_in_the_terminal(self):
        prompt = pp.cursor_describe(cursor_shell())
        state, doing = agents_live._prompted({'kind': 'running', 'label': 'Running', 'detail': ''}, prompt)
        self.assertEqual(state, 'needs_answer')
        self.assertEqual(doing['hint'], 'Deny it here, or allow it in its terminal')
        self.assertEqual((doing['prompt']['client'], doing['prompt']['terminal_allow']), ('cursor', True))

    def test_needs_you_names_cursor_for_a_call_whose_session_live_does_not_show(self):
        from imprint import needs_you
        prompt = {**agents_live._prompt_view(pp.cursor_describe(cursor_shell())), 'session': 'f2dc5f87', 'cwd': '/home/alex/shop'}
        with patch('imprint.agents_live.answer_report', return_value={'agents': [], 'prompts': [prompt]}):
            [row] = needs_you._answers('default')
        self.assertIn('Cursor asks: Shell: touch notes.txt', row['reason'])
        self.assertEqual(row['title'], 'Cursor in /home/alex/shop')


class CursorLiveReportTests(LiveCase):
    def test_a_cursor_call_lands_on_its_sessions_card_and_the_api_takes_only_deny_or_the_terminal(self):
        now = float(int(time.time()))
        folder = '/home/alex/code/shop'
        self.session('Cursor', folder, started=now - 300)
        self.cursor_start('f2dc5f87', folder, now - 295)
        self.cursor_transcript('home-alex-code-shop', 'f2dc5f87', [cursor_prompt_line('Make notes', now - 290)])
        # Cursor's payload names no transcript on its first turn: its conversation finds the card.
        mine = {**pp.cursor_describe(cursor_shell(workspace_roots=[folder]), now=now), 'pid': os.getpid()}
        pp._write(pp.folder(self.data) / f"{mine['id']}.json", mine)
        with patch.object(agents_live, '_runs', return_value=[]):
            report = agents_live.live(now)
        [agent] = report['agents']
        self.assertEqual([p['id'] for p in agent['prompts']], [mine['id']])
        self.assertEqual(agent['activity']['hint'], 'Deny it here, or allow it in its terminal')
        self.assertEqual(report['prompts'], [])
        from imprint.api import app
        from dashboard_client import dashboard_client
        client = dashboard_client(app)
        [listed] = client.get('/api/agents/prompts').json()['prompts']
        self.assertEqual((listed['client'], listed['terminal_allow']), ('cursor', True))
        refused = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'allow'})
        self.assertEqual(refused.status_code, 400)
        self.assertIn('only in its terminal', refused.json()['error'])
        sent = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'deny', 'message': 'not here'})
        self.assertEqual(sent.status_code, 200)


def cursor_prompt_line(text, at):
    from test_agents_live import cursor_prompt
    return cursor_prompt(text, at)


# ── Sessions Imprint hosts over ACP (ADR 0281) ────────────────────────

WHERE = {'session': 'a1b2c3d4e5f6', 'client': 'cursor', 'project': 'shop', 'cwd': '/home/alex/shop'}
CURSOR_OPTIONS = [{'optionId': 'allow-once', 'name': 'Allow once', 'kind': 'allow_once'},
                  {'optionId': 'allow-always', 'name': 'Allow always', 'kind': 'allow_always'},
                  {'optionId': 'reject-once', 'name': 'Reject', 'kind': 'reject_once'}]


def acp_call(title, kind, *texts, diff=None):
    """A ``session/request_permission`` tool call as Cursor CLI 2026.11.22 formats it (``formatOperation``)."""
    content = [{'type': 'content', 'content': {'type': 'text', 'text': text}} for text in texts]
    if diff:
        content.append({'type': 'diff', 'path': diff[0], 'oldText': None, 'newText': diff[1]})
    return {'toolCallId': 'call-9f8a\nfc_b9c1', 'title': title, 'kind': kind, 'status': 'pending', 'content': content}


class HostedRecordTests(DataCase):
    def test_allow_always_names_the_entries_cursor_writes_to_its_allowlist(self):
        cases = [
            (acp_call('`echo hi`', 'execute', 'Not in allowlist: echo'), ['Shell(echo)']),
            (acp_call('`git status && npm test`', 'execute', 'Not in allowlist: git status, npm test • In team blocklist: x'),
             ['Shell(git status)', 'Shell(npm test)']),
            (acp_call('`make`', 'execute', 'Shell allowlist is empty'), []),          # Cursor does not say which: none named
            (acp_call('Edit `src/cart.py`', 'edit', diff=('src/cart.py', 'TAX = 0.2')), ['Write(src/cart.py)']),
            (acp_call('Write notes/new.md', 'edit'), ['Write(notes/new.md)']),
            (acp_call('Delete `old.txt`', 'edit'), ['Write(old.txt)']),
            (acp_call('Read `/etc/hosts`', 'read'), ['Read(/etc/hosts)']),
            (acp_call(r'Read `/tmp/a\b`c`', 'read'), [r'Read(/tmp/a\b`c)']),
            (acp_call('Fetch https://Docs.Example.com/a?b=1', 'fetch'), ['WebFetch(docs.example.com)']),
            (acp_call('Web search: acp spec', 'search'), ['WebSearch(acp spec)']),
        ]
        for call, entries in cases:
            with self.subTest(call['title']):
                self.assertEqual(pp.allowlist_entries(call, CURSOR_OPTIONS), entries)
        # A subagent's web request names its own entry in the option.
        named = [CURSOR_OPTIONS[0], {'optionId': 'allow-always', 'name': 'Always allow docs.rs', 'kind': 'allow_always'}]
        self.assertEqual(pp.allowlist_entries(acp_call('Allow web fetch?', 'other', 'https://docs.rs/x'), named), ['WebFetch(docs.rs)'])
        self.assertEqual(pp.always_label(['Shell(git)', 'Shell(npm)']),
                         "Always allow `Shell(git)`, `Shell(npm)` (adds them to Cursor's allowlist for every session)")

    def test_persistent_approval_requires_an_exact_displayable_entry(self):
        cases = [
            acp_call('`git status --short`', 'execute', 'Shell allowlist is empty'),
            # Cursor can persist a provider identifier different from this display name.
            acp_call('Project tools: search', 'other', '```json\n{"query": "tax"}\n```'),
            acp_call(f'Read `/tmp/{GITHUB_TOKEN}`', 'read'),
            acp_call(f'Write /tmp/{"x" * 300}', 'edit'),
        ]
        for call in cases:
            with self.subTest(kind=call['kind']):
                record = pp.hosted_permission(WHERE, call, CURSOR_OPTIONS)
                self.assertEqual(record['allowlist'], [])
                self.assertEqual(record['suggestions'], [pp.ALWAYS_UNAVAILABLE])
                with self.assertRaisesRegex(ValueError, 'exact Cursor allowlist entries'):
                    pp.check_answer(record, {'decision': 'allow_always'})
                for decision in ('allow', 'deny'):
                    self.assertEqual(pp.check_answer(record, {'decision': decision}), {'decision': decision})

    def test_the_record_shows_the_call_redacted_with_cursors_choices_and_waits_without_expiry(self):
        record = pp.hosted_permission(WHERE, acp_call(f'`curl -H "Authorization: token {GITHUB_TOKEN}" x`', 'execute',
                                                      'Not in allowlist: curl'), CURSOR_OPTIONS, now=100.0, pid=os.getpid())
        self.assertNotIn(GITHUB_TOKEN, json.dumps(record))
        self.assertEqual((record['tool'], record['kind'], record['description'], record['hosted'], record['client']),
                         ('Shell', 'permission', 'Not in allowlist: curl', WHERE['session'], 'cursor'))
        self.assertTrue(record['preview'].startswith('curl -H'))
        self.assertEqual(record['suggestions'], ["Always allow `Shell(curl)` (adds it to Cursor's allowlist for every session)"])
        self.assertEqual([o['kind'] for o in record['options']], ['allow_once', 'allow_always', 'reject_once'])
        edit = pp.hosted_permission(WHERE, acp_call('Edit `src/cart.py`', 'edit', diff=('src/cart.py', 'TAX = 0.2')), CURSOR_OPTIONS)
        self.assertEqual((edit['tool'], edit['preview']), ('Edit', 'src/cart.py\nTAX = 0.2'))
        mcp = pp.hosted_permission(WHERE, acp_call('imprint: search', 'other', '```json\n{"query": "tax"}\n```'), CURSOR_OPTIONS)
        self.assertEqual((mcp['tool'], mcp['description']), ('MCP imprint: search', None))
        self.assertIn('"query": "tax"', mcp['preview'])
        # Without Allow always among Cursor's options, nothing is offered for it.
        once = pp.hosted_permission(WHERE, acp_call('`ls`', 'execute', 'Not in allowlist: ls'), [CURSOR_OPTIONS[0], CURSOR_OPTIONS[2]])
        self.assertEqual((once['suggestions'], once['allowlist']), ([], []))
        with self.assertRaises(ValueError):
            pp.check_answer(once, {'decision': 'allow_always'})
        # Held as long as its turn: no expiry, only its server's end removes it from the list.
        pp.hold(self.data, record)
        self.assertEqual([p['id'] for p in pp.pending(self.data, now=10 ** 10, alive=lambda pid: True)], [record['id']])
        self.assertEqual(pp.pending(self.data, alive=lambda pid: False), [])
        self.assertEqual(self.records(), [])

    def test_each_answer_kind_is_kept_and_anything_else_refused(self):
        record = pp.hosted_permission(WHERE, acp_call('`ls`', 'execute', 'Not in allowlist: ls'), CURSOR_OPTIONS)
        for given, kept in (({'decision': 'allow'}, {'decision': 'allow'}),
                            ({'decision': 'allow_always'}, {'decision': 'allow_always'}),
                            ({'decision': 'deny', 'message': 'not now'}, {'decision': 'deny'})):
            self.assertEqual(pp.check_answer(record, given), kept)
        for given in ({'decision': 'terminal'}, {'decision': 'skip'}, {'decision': 'answer', 'answers': []}, {}):
            with self.assertRaises(ValueError):
                pp.check_answer(record, given)
        question = pp.hosted_question(WHERE, {'toolCallId': 'q', 'title': 'Setup', 'questions': [
            {'id': 'db', 'prompt': 'Which database?', 'allowMultiple': False, 'options': [{'id': 'pg', 'label': 'Postgres'}]},
            {'id': 'x', 'prompt': 'Which extras?', 'allowMultiple': True,
             'options': [{'id': 'r', 'label': 'Redis'}, {'id': 'q', 'label': 'Queue'}]}]})
        self.assertEqual([q['multi'] for q in question['questions']], [False, True])
        self.assertEqual(pp.check_answer(question, {'decision': 'skip'}), {'decision': 'skip'})
        self.assertEqual(pp.check_answer(question, {'decision': 'answer', 'answers': [{'options': [0]}, {'options': [1, 0]}]}),
                         {'decision': 'answer', 'answers': [{'options': [0], 'text': ''}, {'options': [0, 1], 'text': ''}]})
        with self.assertRaisesRegex(ValueError, 'not a typed answer'):
            pp.check_answer(question, {'decision': 'answer', 'answers': [{'options': [], 'text': 'MySQL'}, {'options': [0]}]})

    def test_once_its_waiter_took_an_answer_a_later_one_is_told_it_came_second(self):
        record = pp.hosted_permission(WHERE, acp_call('`ls`', 'execute', 'Not in allowlist: ls'), CURSOR_OPTIONS)
        path = pp.hold(self.data, record)
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=0), {'state': 'sent'})
        self.assertEqual(pp.take(path, record), {'decision': 'allow'})
        pp.release(self.data, record, answered=True)
        self.assertEqual(pp._delivery(path, token=json.loads(pp._answer_paths(path)[1].read_text())['token']), 'delivered')
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'deny'})
        self.assertEqual(str(raised.exception), pp.ALREADY)
        # A request that ended unanswered is closed, not answered.
        other = pp.hosted_permission(WHERE, acp_call('`ls`', 'execute', 'Not in allowlist: ls'), CURSOR_OPTIONS)
        pp.hold(self.data, other)
        pp.release(self.data, other)
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, other['id'], {'decision': 'deny'})
        self.assertEqual(str(raised.exception), pp.CLOSED)

    def test_requests_of_sessions_no_longer_running_are_dropped(self):
        mine = pp.hosted_permission(WHERE, acp_call('`ls`', 'execute'), CURSOR_OPTIONS)
        gone = pp.hosted_permission({**WHERE, 'session': 'ffffffffffff'}, acp_call('`ls`', 'execute'), CURSOR_OPTIONS)
        claude = pp.describe(bash_payload())
        for record in (mine, gone, claude):
            pp.hold(self.data, record)
        self.assertEqual(pp.drop_hosted(self.data, [WHERE['session']]), [gone['id']])
        self.assertEqual(sorted(p.stem for p in self.records()), sorted([mine['id'], claude['id']]))


# ── Codex's approval requests in its terminal (ADR 0515) ──────────────

CODEX_ORIGINATORS = {'cli': 'codex-tui', 'exec': 'codex_exec', 'vscode': 'codex_vscode'}


def codex_rollout(path, source='cli', reviewer='user', policy='on-request', turn=True):
    """A Codex rollout's first lines as Codex 0.179.0-alpha.5.1 writes them:
    its terminal UI says ``source: "cli"``, ``codex exec`` ``"exec"``, a
    subagent an object; ``--approve-for-me`` makes the reviewer
    ``auto_review`` (checked in a pty, 2026-12-19)."""
    meta = {'id': '01a28d25-2c8e', 'originator': CODEX_ORIGINATORS.get(source, 'codex_exec') if isinstance(source, str) else 'codex_exec',
            'source': source, 'cli_version': '0.179.0-alpha.5.1', 'cwd': '/home/alex/shop'}
    context = {'turn_id': '01a28d25-36c2', 'approval_policy': policy, 'cwd': '/home/alex/shop'}
    if reviewer is not None:
        context['approvals_reviewer'] = reviewer
    records = [{'timestamp': '2026-12-19T07:12:33.000Z', 'type': 'session_meta', 'payload': meta},
               {'timestamp': '2026-12-19T07:12:36.042Z', 'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': '01a28d25-36c2'}}]
    if turn:
        records.append({'timestamp': '2026-12-19T07:12:36.148Z', 'type': 'turn_context', 'payload': context})
    records.append({'timestamp': '2026-12-19T07:12:39.242Z', 'type': 'response_item',
                    'payload': {'type': 'custom_tool_call', 'call_id': 'call_7c6d', 'name': 'exec', 'input': 'touch notes.txt'}})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(line(r) for r in records), encoding='utf-8')
    return path


def codex_payload(transcript, command='touch notes.txt', **extra):
    """A PermissionRequest payload as Codex 0.179.0-alpha.5.1 sends it for an
    escalated shell command (checked in a pty, 2026-12-19)."""
    return {'session_id': '01a28d25-2c8e', 'turn_id': '01a28d25-36c2', 'transcript_path': str(transcript) if transcript else None,
            'cwd': '/home/alex/shop', 'hook_event_name': 'PermissionRequest', 'model': 'gpt-6.3-astra', 'permission_mode': 'default',
            'tool_name': 'Bash', 'tool_input': {'command': command, 'description': f'Allow `{command}` outside the read-only sandbox?',
                                                'sandbox_permissions': 'require_escalated'}, **extra}


class CodexCase(DataCase):
    def setUp(self):
        super().setUp()
        self.rollout = codex_rollout(self.root / 'sessions' / 'rollout-2026-12-19T09-12-33-01a28d25-2c8e.jsonl')

    def wait_in_thread(self, payload, wait_seconds=10):
        result = {}
        waiter = threading.Thread(target=lambda: result.update(out=pp.codex_wait(payload, self.data, wait_seconds=wait_seconds, poll=0.05)),
                                  daemon=True)
        waiter.start()
        for _ in range(100):
            if pp.pending(self.data):
                break
            time.sleep(0.05)
        [record] = pp.pending(self.data)
        return waiter, result, record


class CodexTakesPartTests(CodexCase):
    """The hook holds only a request Codex asks the person about in its own terminal."""

    def test_a_request_in_codexs_terminal_takes_part(self):
        self.assertTrue(pp.codex_applies(codex_payload(self.rollout), {}))
        # A Codex that names no reviewer has none but the person.
        self.assertTrue(pp.codex_applies(codex_payload(codex_rollout(self.root / 'old.jsonl', reviewer=None)), {}))
        self.assertTrue(pp.codex_applies(codex_payload(codex_rollout(self.root / 'later.jsonl', turn=False)), {}))

    def test_dispatched_runs_exec_mode_editors_subagents_and_automatic_review_are_left_alone(self):
        self.assertFalse(pp.codex_applies(codex_payload(self.rollout), {'IMPRINT_DISPATCH_RUN': 'r1'}))
        for name, rollout in (('exec', codex_rollout(self.root / 'exec.jsonl', source='exec', reviewer='auto_review')),
                              ('exec asking the person', codex_rollout(self.root / 'exec-user.jsonl', source='exec')),
                              ('editor', codex_rollout(self.root / 'vscode.jsonl', source='vscode')),
                              ('subagent', codex_rollout(self.root / 'sub.jsonl', source={'subagent': {'other': 'guardian'}})),
                              ('automatic review', codex_rollout(self.root / 'auto.jsonl', reviewer='auto_review'))):
            self.assertFalse(pp.codex_applies(codex_payload(rollout), {}), name)

    def test_requests_without_their_rollout_and_other_clients_payloads_never_take_part(self):
        self.assertFalse(pp.codex_applies(codex_payload(None), {}))
        self.assertFalse(pp.codex_applies(codex_payload(self.root / 'missing.jsonl'), {}))
        self.assertFalse(pp.codex_applies(codex_payload(self.transcript), {}))  # a Claude Code transcript opens otherwise
        self.assertFalse(pp.codex_applies(bash_payload(self.rollout), {}))  # Claude Code's names no turn
        self.assertFalse(pp.codex_applies(cursor_shell(transcript_path=str(self.rollout)), {}))
        self.assertFalse(pp.codex_applies({**codex_payload(self.rollout), 'hook_event_name': 'PreToolUse'}, {}))
        self.assertFalse(pp.codex_applies({**codex_payload(self.rollout), 'tool_name': ''}, {}))
        self.assertFalse(pp.codex_applies(None, {}))


class CodexRecordTests(CodexCase):
    def test_the_record_shows_the_request_redacted_with_codexs_reason(self):
        command = f'curl -H "Authorization: token {GITHUB_TOKEN}" api'
        record = pp.codex_describe(codex_payload(self.rollout, command), now=100.0, pid=7)
        self.assertEqual((record['client'], record['tool'], record['kind'], record['session'], record['cwd'], record['transcript']),
                         ('codex', 'Bash', 'permission', '01a28d25-2c8e', '/home/alex/shop', str(self.rollout)))
        self.assertNotIn(GITHUB_TOKEN, json.dumps(record))
        self.assertIn('outside the read-only sandbox', record['description'])
        self.assertTrue(record['preview'].startswith('curl -H'))
        self.assertEqual((record['suggestions'], record['questions'], record.get('terminal_allow')), ([], [], None))
        self.assertEqual(record['expires_at'], 100.0 + pp.CODEX_WAIT_SECONDS)
        patch_record = pp.codex_describe({**codex_payload(self.rollout), 'tool_name': 'apply_patch',
                                          'tool_input': {'command': '*** Begin Patch\n*** Add File: a.txt\n+hi\n*** End Patch'}})
        self.assertEqual((patch_record['tool'], patch_record['description']), ('apply_patch', None))
        self.assertIn('*** Add File: a.txt', patch_record['preview'])
        mcp = pp.codex_describe({**codex_payload(self.rollout), 'tool_name': 'mcp__fs__read', 'tool_input': {'path': 'notes.md'}})
        self.assertEqual(mcp['preview'], '{\n "path": "notes.md"\n}')

    def test_a_codex_request_takes_allow_or_deny_and_nothing_else(self):
        record = pp.codex_describe(codex_payload(self.rollout))
        self.assertEqual(pp.check_answer(record, {'decision': 'allow'}), {'decision': 'allow'})
        self.assertEqual(pp.check_answer(record, {'decision': 'deny', 'message': ' not today '}), {'decision': 'deny', 'message': 'not today'})
        for wrong in ({'decision': 'allow_always'}, {'decision': 'terminal'}, {'decision': 'answer', 'answers': []}, {'decision': 'skip'}):
            with self.assertRaises(ValueError) as raised:
                pp.check_answer(record, wrong)
            self.assertEqual(str(raised.exception), pp.CODEX_ONLY)

    def test_codex_gets_allow_or_deny_with_the_reason_and_nothing_it_fails_closed_on(self):
        allow = pp.codex_output({'decision': 'allow'})
        self.assertEqual(allow, {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': {'behavior': 'allow'}}})
        deny = pp.codex_output({'decision': 'deny', 'message': 'not today'})['hookSpecificOutput']['decision']
        self.assertEqual(deny, {'behavior': 'deny', 'message': pp.DENIED + ' They said: not today'})
        self.assertEqual(pp.codex_output({'decision': 'deny', 'message': ''})['hookSpecificOutput']['decision']['message'], pp.DENIED)

    def test_the_dashboards_allow_reaches_codex_first_and_a_second_answer_is_refused(self):
        waiter, result, record = self.wait_in_thread(codex_payload(self.rollout))
        self.assertEqual(record['client'], 'codex')
        with self.assertRaises(ValueError):
            pp.answer(self.data, record['id'], {'decision': 'allow_always'})
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow'}, settle=5), {'state': 'delivered'})
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'deny'})
        self.assertEqual(str(raised.exception), pp.ALREADY)
        waiter.join(10)
        self.assertEqual(result['out']['hookSpecificOutput']['decision'], {'behavior': 'allow'})
        self.assertEqual([p.suffixes for p in pp.folder(self.data).iterdir()], [['.answered', '.json']])

    def test_the_dashboards_deny_reaches_codex_with_the_persons_reason(self):
        waiter, result, record = self.wait_in_thread(codex_payload(self.rollout))
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'deny', 'message': 'not today'}, settle=5), {'state': 'delivered'})
        waiter.join(10)
        self.assertEqual(result['out']['hookSpecificOutput']['decision']['message'], pp.DENIED + ' They said: not today')

    def test_without_an_answer_the_terminal_asks_and_a_later_answer_is_refused(self):
        started = time.monotonic()
        waiter, result, record = self.wait_in_thread(codex_payload(self.rollout), wait_seconds=0.5)
        waiter.join(10)
        self.assertIsNone(result['out'])
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.records(), [])
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'allow'})
        self.assertEqual(str(raised.exception), pp.CLOSED)
        self.assertLessEqual(pp.CODEX_WAIT_SECONDS + 5, 20)  # setup's Codex timeout (CodexPermissionRequestTimeout) covers it

    def test_a_request_whose_hook_codex_stopped_leaves_the_dashboard_and_a_later_answer_is_refused(self):
        # An interrupt in the terminal ends the turn and kills the hook's process group, record left behind.
        from imprint import processes
        ended = subprocess.Popen([sys.executable, '-c', 'pass'])
        ended.wait(10)
        record = {**pp.codex_describe(codex_payload(self.rollout)), 'pid': ended.pid}
        pp._write(pp.folder(self.data) / f"{record['id']}.json", record)
        self.assertEqual(pp.pending(self.data, alive=processes.is_alive), [])
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, record['id'], {'decision': 'allow'})
        self.assertEqual(str(raised.exception), pp.CLOSED)


class CodexHookProcessTests(CodexCase):
    def hook(self, env):
        environment = {**{k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE_CODE_', 'IMPRINT_', 'CODEX_'))}, **env}
        return subprocess.Popen([sys.executable, str(ROOT / 'imprint' / 'hook_entry.py'), 'codex-permission-request', str(self.data)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)

    def run_hook(self, payload, env):
        process = self.hook(env)
        out, _ = process.communicate(json.dumps(payload), timeout=30)
        return out

    def test_dispatched_runs_and_exec_mode_decide_as_before_at_once(self):
        exec_mode = codex_rollout(self.root / 'exec.jsonl', source='exec', reviewer='auto_review')
        started = time.monotonic()
        self.assertEqual(self.run_hook(codex_payload(self.rollout), {'IMPRINT_DISPATCH_RUN': 'r1'}), '')
        self.assertEqual(self.run_hook(codex_payload(exec_mode), {}), '')
        self.assertLess(time.monotonic() - started, pp.CODEX_WAIT_SECONDS)
        self.assertEqual(self.records(), [])

    def test_the_hook_prints_the_dashboards_allow(self):
        process = self.hook({})
        process.stdin.write(json.dumps(codex_payload(self.rollout)))
        process.stdin.close()
        for _ in range(200):
            found = pp.pending(self.data)
            if found:
                state = pp.answer(self.data, found[0]['id'], {'decision': 'allow'}, settle=10)
                break
            time.sleep(0.05)
        out = process.stdout.read()
        process.wait(20)
        process.stdout.close()
        process.stderr.close()
        self.assertEqual(json.loads(out), {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': {'behavior': 'allow'}}})
        self.assertEqual(state, {'state': 'delivered'})


class CodexLiveTests(CodexCase):
    def test_a_codex_request_on_its_card_says_the_terminal_asks_once_it_closes(self):
        prompt = pp.codex_describe(codex_payload(self.rollout))
        state, doing = agents_live._prompted({'kind': 'running', 'label': 'Running', 'detail': ''}, prompt)
        self.assertEqual((state, doing['label']), ('needs_answer', 'Asks your permission'))
        self.assertEqual(doing['hint'], 'Allow or deny it here; its terminal asks once this closes')
        self.assertEqual((doing['prompt']['client'], doing['prompt']['suggestions']), ('codex', []))

    def test_needs_you_names_codex_for_a_request_whose_session_live_does_not_show(self):
        from imprint import needs_you
        prompt = {**agents_live._prompt_view(pp.codex_describe(codex_payload(self.rollout))), 'session': '01a28d25-2c8e',
                  'cwd': '/home/alex/shop'}
        with patch('imprint.agents_live.answer_report', return_value={'agents': [], 'prompts': [prompt]}):
            [row] = needs_you._answers('default')
        self.assertIn('Codex asks: Bash: Allow `touch notes.txt` outside the read-only sandbox?', row['reason'])
        self.assertEqual((row['title'], row['prompt']['client']), ('Codex in /home/alex/shop', 'codex'))


class CodexLiveReportTests(LiveCase):
    def test_a_codex_request_lands_on_its_sessions_card_and_the_api_takes_only_allow_or_deny(self):
        from test_agents_live import codex, iso
        now = float(int(time.time()))
        folder = '/home/alex/code/shop'
        self.session('codex-mcp-client', folder, started=now - 100)
        rollout = self.transcript(self.home / '.codex' / 'sessions' / 'rollout.jsonl', [
            codex('session_meta', now - 95, {'cwd': folder, 'timestamp': iso(now - 95), 'source': 'cli'}),
            codex('event_msg', now - 90, sub='task_started')])
        agents_live.agent_activity.record_transcript('01a28d25-2c8e', 'codex', folder, str(rollout))
        agents_live.agent_activity._write('UPDATE agent_transcripts SET recorded_at = ?', (now - 98,))
        mine = {**pp.codex_describe(codex_payload(rollout), now=now), 'pid': os.getpid()}
        pp._write(pp.folder(self.data) / f"{mine['id']}.json", mine)
        with patch.object(agents_live, '_runs', return_value=[]):
            report = agents_live.live(now)
        [agent] = report['agents']
        self.assertEqual((agent['client'], agent['state']), ('codex', 'needs_answer'))
        self.assertEqual([p['id'] for p in agent['prompts']], [mine['id']])
        self.assertEqual(agent['activity']['hint'], 'Allow or deny it here; its terminal asks once this closes')
        self.assertEqual(report['prompts'], [])
        from imprint.api import app
        from dashboard_client import dashboard_client
        client = dashboard_client(app)
        [listed] = client.get('/api/agents/prompts').json()['prompts']
        self.assertEqual((listed['client'], listed['suggestions']), ('codex', []))
        refused = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'allow_always'})
        self.assertEqual((refused.status_code, refused.json()['error']), (400, pp.CODEX_ONLY))
        sent = client.post(f"/api/agents/prompts/{mine['id']}/answer", json={'decision': 'allow'})
        self.assertEqual(sent.status_code, 200)
        self.assertIn(sent.json()['state'], ('sent', 'delivered'))


if __name__ == '__main__':
    unittest.main()
