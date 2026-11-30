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
        thread = threading.Thread(target=lambda: found.update(out=pp.wait(payload, self.data, **options)))
        thread.start()
        for _ in range(100):
            if self.records():
                break
            time.sleep(0.02)
        return thread, found

    def test_the_dashboards_answer_reaches_claude_code_and_the_files_go(self):
        payload = bash_payload(self.transcript)
        thread, found = self.wait_async(payload, poll=0.05)
        [record] = pp.pending(self.data)
        self.assertEqual(record['tool'], 'Bash')
        self.assertEqual(pp.answer(self.data, record['id'], {'decision': 'allow_always'}), {'state': 'delivered'})
        thread.join(5)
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
        thread.join(5)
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
        thread.join(5)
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
        thread.join(5)
        self.assertIsNone(found['out'])

    def test_a_subagents_call_is_found_in_its_own_transcript(self):
        sub = self.root / 'c0nv1' / 'subagents' / 'agent-1.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_text(line(tool_use('s1', 'Bash', {'command': 'npm test', 'description': 'Run the tests'})))
        thread, found = self.wait_async(bash_payload(self.transcript), poll=0.05)
        with open(sub, 'a') as handle:
            handle.write(line(tool_result('s1')))
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(found['out'])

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
        first.join(5)
        second.join(5)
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
        first.join(5)
        self.assertFalse(first.is_alive())
        self.assertIsNone(first_found['out'])
        second, second_found = self.wait_async(bash_payload(self.transcript), poll=0.05)  # then Claude Code asks again
        time.sleep(0.3)
        self.assertTrue(second.is_alive())
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c2')))
        second.join(5)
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
        thread.join(5)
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
        second.join(5)
        self.assertIsNotNone(second_found['out'])
        with open(self.transcript, 'a') as handle:  # the call the dashboard allowed ends
            handle.write(line(tool_result('c2')))
        time.sleep(0.4)
        self.assertTrue(first.is_alive())
        self.assertEqual([r['id'] for r in pp.pending(self.data)], [first_record['id']])
        with open(self.transcript, 'a') as handle:
            handle.write(line(tool_result('c1')))
        first.join(5)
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
        thread.join(5)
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
        thread.join(5)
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
        thread.join(5)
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
        from fastapi.testclient import TestClient
        from imprint.api import app
        client = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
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


if __name__ == '__main__':
    unittest.main()
