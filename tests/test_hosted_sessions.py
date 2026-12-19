"""Hosted agent sessions over ACP (ADR 0278): the person starts one from the
dashboard, talks to it, answers its permission requests and stops it, with
its whole process group. Driven against a fake ACP agent shaped like
``cursor-agent acp`` (``fake_acp_agent.py``)."""
import contextlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from emulation import slack
from imprint import agent_activity, hosted, permission_prompts as pp, processes, workspace_policy
from imprint.hosted import acp, clients, confine, record, sessions

FAKE = Path(__file__).with_name('fake_acp_agent.py')
GITHUB_TOKEN = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'


def wait_until(check, timeout=10.0, what='the condition'):
    deadline = time.monotonic() + slack(timeout)
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f'Timed out waiting for {what}')


@unittest.skipUnless(sys.platform.startswith('linux'), 'process groups and markers are checked through /proc')
class HostedCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.data, self.project_dir = root / 'data', root / 'shop'
        self.data.mkdir()
        self.project_dir.mkdir()
        self.log, self.pids = root / 'acp.log', root / 'pids.json'
        launcher = root / 'cursor-agent'
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding='utf-8')
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
        env = {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': '', 'IMPRINT_DISPATCH_CURSOR_COMMAND': str(launcher),
               'FAKE_ACP_LOG': str(self.log), 'FAKE_ACP_PIDS': str(self.pids), 'IMPRINT_DISPATCH_RUN': 'outer-run'}
        for patcher in (patch.dict(os.environ, env), patch.dict(sessions._sessions, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_AGENTS_HOSTED_MAX', None)
        agent_activity.close()   # this test's data dir, not a prior one's cached connection
        self.addCleanup(agent_activity.close)
        # Learning needs a vector store; these tests cover it separately with mocks.
        learn_patch = patch.object(sessions.Session, '_learn')
        learn_patch.start()
        self.addCleanup(learn_patch.stop)
        workspace_policy.map_project('shop', str(self.project_dir), 'default')
        self.addCleanup(self._stop_everything)

    def _stop_everything(self):
        sessions.stop_all('the test ended')
        # Sessions a test took out of the registry are not stopped there: wait for
        # every session's threads, or one still writing History when agent_activity
        # closes its shared connection crashes the interpreter.
        for thread in threading.enumerate():
            if thread.name.startswith(('hosted-', 'acp-reader')) and thread.name != 'hosted-idle':
                thread.join(10)
        for pid in self.helper_pids():
            try:
                os.kill(pid, 9)
            except OSError:
                pass

    def helper_pids(self) -> list[int]:
        try:
            return json.loads(self.pids.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []

    def received(self) -> list[dict]:
        try:
            return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]
        except OSError:
            return []

    def prompts_sent(self) -> list[str]:
        return [''.join(b['text'] for b in m['params']['prompt']) for m in self.received() if m.get('method') == 'session/prompt']

    def start(self, text='Say hello', **options) -> sessions.Session:
        view = hosted.start('shop', text, **options)
        return hosted.get(view['id'])

    def entries(self, session) -> list[dict]:
        return session.record.since(0)[0]

    @contextlib.contextmanager
    def agent_ends_the_call_inside_respond(self, session):
        """The agent may end a call as soon as it hears the answer to its
        request, before respond returns: the tool row must still say why."""
        calls = {prompt['request']: prompt['call'] for prompt in session.prompts.values()}
        respond = session.conn.respond

        def respond_and_end_the_call(request_id, *args, **kwargs):
            respond(request_id, *args, **kwargs)
            if request_id in calls:
                session.record.tool_update({'toolCallId': calls[request_id], 'status': 'failed'})

        with patch.object(session.conn, 'respond', respond_and_end_the_call):
            yield

    def wait_state(self, session, state, timeout=15.0):
        if state == 'ended':  # the state says ended before its end is recorded
            return wait_until(session.finished.is_set, timeout, 'its end to be recorded')
        return wait_until(lambda: session.view()['state'] == state, timeout, f'state {state}')


class StartTests(HostedCase):
    def test_a_session_starts_in_its_project_streams_its_reply_and_records_it_redacted(self):
        session = self.start(f'Say hello; the key is {GITHUB_TOKEN}', model='fake-model[effort=high]', mode='plan')
        self.wait_state(session, 'waiting')
        kinds = [(e['kind'], e.get('text') or e.get('status')) for e in self.entries(session)]
        self.assertEqual([k for k, _ in kinds], ['prompt', 'reply', 'turn'])
        self.assertNotIn(GITHUB_TOKEN, kinds[0][1])
        self.assertEqual(kinds[1][1], 'Hello there')   # streamed in two pieces, thinking left out
        self.assertEqual(kinds[2][1], 'end_turn')
        started = next(m for m in self.received() if 'argv' in m)
        # --model before acp, never --force; in the project's folder, with the workspace and no Dispatched mark.
        self.assertEqual(started['argv'], ['--model', 'fake-model[effort=high]', 'acp'])
        self.assertEqual((started['cwd'], started['pwd']), (str(self.project_dir), str(self.project_dir)))
        self.assertEqual((started['env_workspace'], started['dispatch_run']), ('default', None))
        self.assertTrue(any(m.get('method') == 'session/set_mode' and m['params']['modeId'] == 'plan' for m in self.received()))
        view = session.view()
        self.assertEqual((view['mode'], view['title'], view['sandbox']), ('plan', 'Fake title', False))
        # The test's binary has no sandbox helper beside it: unconfined, and the notice says why (ADR 0322).
        self.assertEqual(view['notice'], "No sandbox (Cursor's sandbox helper, cursorsandbox, is not beside its "
                                         "binary): commands outside your allowlist ask you")
        kept = record.load(self.data / 'hosted' / f'{session.id}.jsonl')
        self.assertEqual([e['kind'] for e in kept], ['prompt', 'reply', 'turn'])
        self.assertNotIn(GITHUB_TOKEN, json.dumps(kept))

    def test_a_start_that_fails_ends_the_session_and_says_why(self):
        with patch.dict(os.environ, {'FAKE_ACP_EXIT': '3'}):
            session = self.start()
        self.wait_state(session, 'ended')
        self.assertIn(session.outcome, ('failed', 'exited'))
        notice = self.entries(session)[-1]
        self.assertEqual((notice['kind'], notice['error']), ('notice', True))
        self.assertIn('not signed in', notice['text'])
        self.assertIn('1 waiting message was not sent', notice['text'])

    def test_a_client_that_ends_before_its_start_returns_still_counts_the_first_message(self):
        # The watch thread ends a client that exits at once, maybe before start() goes on
        # (ubuntu CI, 2026-12-03): the first message waits by then, so the end counts it.
        launch = sessions.Session.launch

        def launch_and_end(session):
            launch(session)
            session.finished.wait(15)

        with patch.dict(os.environ, {'FAKE_ACP_EXIT': '3'}), patch.object(sessions.Session, 'launch', launch_and_end):
            session = self.start()
        self.wait_state(session, 'ended')
        self.assertIn('1 waiting message was not sent', self.entries(session)[-1]['text'])
        self.assertEqual(self.prompts_sent(), [])

    def test_a_stop_that_comes_while_it_starts_ends_what_was_started(self):
        started = processes.started

        def stopped(pid):   # its process is there, and nothing but the start knows of it yet
            [session] = sessions.running()
            session.stop()
            return started(pid)
        with patch.object(sessions.processes, 'started', stopped):
            view = hosted.start('shop', 'Say hello')
        session = hosted.get(view['id'])
        self.assertEqual((view['state'], session.outcome, session.finished.is_set()), ('ended', 'stopped', True))
        self.assertIsNotNone(session.proc.poll())
        self.assertEqual(self.prompts_sent(), [])
        self.assertIn('1 waiting message was not sent', self.entries(session)[-1]['text'])

    def test_a_flag_that_switches_approvals_off_never_reaches_the_command_line(self):
        for model in ('--force', '-f', '--yolo', 'a b', 'x;rm'):
            with self.assertRaises(ValueError):
                clients.check_model(model)
        with self.assertRaises(ValueError):
            clients.CURSOR.argv('/bin/cursor-agent', '--yolo')
        self.assertEqual(clients.CURSOR.argv('/bin/cursor-agent', None), ['/bin/cursor-agent', 'acp'])
        with self.assertRaises(ValueError):
            hosted.start('shop', 'hi', mode='yolo')
        with self.assertRaises(LookupError):
            hosted.start('nowhere', 'hi')

    def test_the_models_are_read_from_its_own_list(self):
        listed = clients.parse_models('Available models\n\nauto - Auto (current, default)\ngpt-5.2 - GPT-5.2\n'
                                      'bad line\n--force - Nope\n')
        self.assertEqual(listed, [{'id': 'auto', 'name': 'Auto', 'current': True},
                                  {'id': 'gpt-5.2', 'name': 'GPT-5.2', 'current': False}])


class SharedConnectionTests(HostedCase):
    ROUNDS = 12

    def test_closing_agent_activity_as_its_reader_thread_ends_a_session_neither_crashes_nor_loses_its_end(self):
        # A start that fails is ended by the session's own thread, which writes
        # History's rows through agent_activity's shared connection after the
        # state reads ended. Closing the connection then once crashed the
        # interpreter (T-shabc): close() now waits for the call under way, and
        # the next write opens the connection again.
        ended = []
        with patch.dict(os.environ, {'FAKE_ACP_EXIT': '3'}):
            for _ in range(self.ROUNDS):
                session = self.start()
                wait_until(lambda: session.view()['state'] == 'ended', 15, 'the failed start to end')
                agent_activity.close()   # at once, while its thread may still be writing History
                ended.append(session.id)
        for thread in threading.enumerate():
            if thread.name.startswith(('hosted-', 'acp-reader')) and thread.name != 'hosted-idle':
                thread.join(slack(10))
        with agent_activity.connection() as conn:
            rows = dict(conn.execute(f"SELECT id, ended_at FROM agent_sessions WHERE id IN ({','.join('?' * len(ended))})",
                                     ended).fetchall())
        self.assertEqual(set(rows), set(ended), 'a session has no History row')
        self.assertEqual([sid for sid in ended if rows[sid] is None], [], 'a session was not marked ended in History')


class TurnTests(HostedCase):
    def test_a_message_sent_during_a_turn_waits_and_stop_and_send_now_cancels_the_turn(self):
        session = self.start('wait')
        wait_until(lambda: session.view()['state'] == 'working' and self.entries(session)[-1]['kind'] == 'reply',
                   what='the first turn to run')
        waiting = session.send('second')
        self.assertEqual(waiting['state'], 'waiting')
        self.assertEqual([m['text'] for m in session.view()['queue']], ['second'])
        self.assertEqual(self.prompts_sent(), ['wait'])
        session.send('third', now=True)
        wait_until(lambda: self.prompts_sent() == ['wait', 'third', 'second'], what='both messages to go, the urgent one first')
        self.assertTrue(any(m.get('method') == 'session/cancel' for m in self.received()))
        self.wait_state(session, 'waiting')
        turns = [e['status'] for e in self.entries(session) if e['kind'] == 'turn']
        self.assertEqual(turns, ['cancelled', 'end_turn', 'end_turn'])
        self.assertEqual([e['text'] for e in self.entries(session) if e['kind'] == 'prompt'], ['wait', 'third', 'second'])

    def test_a_plan_shows_as_a_reply_and_requests_imprint_does_not_implement_are_refused(self):
        session = self.start('plan')
        self.wait_state(session, 'waiting')
        replies = [e['text'] for e in self.entries(session) if e['kind'] == 'reply']
        self.assertIn('**Plan: Tidy**\n\nTidy the code\n\n1. Sort imports', replies)
        answers = {key: value for m in self.received() for key, value in m.items() if key.endswith('_answer')}
        self.assertEqual(answers['plan_answer']['error']['code'], acp.METHOD_NOT_FOUND)
        # A question with nothing to ask is skipped rather than shown empty (ADR 0281).
        self.assertEqual(answers['question_answer']['result']['outcome']['outcome'], 'skipped')
        self.assertEqual(answers['todos_answer']['result'], {})
        self.assertEqual(pp.pending(self.data), [])


class PromptCase(HostedCase):
    """A hosted session's requests in ADR 0249's prompt store (ADR 0281)."""

    def waiting(self, session) -> dict:
        [prompt] = wait_until(lambda: session.view()['prompts'], what='the request')
        return prompt

    def answers_sent(self) -> list[dict]:
        """Imprint's answers to the agent's requests, in order."""
        return [m['result']['outcome'] for m in self.received()
                if isinstance(m.get('result'), dict) and isinstance(m['result'].get('outcome'), dict)]

    def left(self) -> list[str]:
        """What stays in the store beside the word a dashboard answer leaves."""
        return sorted(p.name for p in pp.folder(self.data).glob('*') if not p.name.endswith('.answered.json'))


class PermissionTests(PromptCase):
    def test_a_permission_request_is_a_prompt_record_every_place_shows(self):
        session = self.start('run: echo hi')
        prompt = self.waiting(session)
        self.assertEqual(session.view()['state'], 'working')
        [record] = pp.pending(self.data, alive=processes.is_alive)
        self.assertEqual(record['id'], prompt['id'])
        self.assertEqual((record['hosted'], record['session'], record['client'], record['project'], record['cwd']),
                         (session.id, session.id, 'cursor', 'shop', str(self.project_dir)))
        self.assertEqual((record['kind'], record['tool'], record['preview'], record['description']),
                         ('permission', 'Shell', 'echo hi', 'Not in allowlist: echo'))
        # Cursor's own three choices, Allow always labelled with what it does to every session.
        self.assertEqual([(o['name'], o['kind']) for o in record['options']],
                         [('Allow once', 'allow_once'), ('Allow always', 'allow_always'), ('Reject', 'reject_once')])
        self.assertEqual(record['allowlist'], ['Shell(echo)'])
        self.assertEqual(record['suggestions'], ["Always allow `Shell(echo)` (adds it to Cursor's allowlist for every session)"])
        # It waits as long as its turn, held by this server; the agent's tool call id never leaves the session.
        self.assertEqual((record['expires_at'], record['pid']), (None, os.getpid()))
        self.assertNotIn('call-1', json.dumps(record))
        self.assertEqual(prompt, {key: record.get(key) for key in sessions.SHOWN})
        # Live shows it on no terminal session's card; Needs you lists it, named by the project.
        from imprint import agents_live, needs_you
        shown = {**agents_live._prompt_view(record), 'session': record['session'], 'cwd': record['cwd']}
        with patch('imprint.agents_live.answer_report', return_value={'agents': [], 'prompts': [shown]}):
            [row] = needs_you._answers('default')
        self.assertEqual((row['id'], row['title'], row['project']), (f"prompt:{record['id']}", 'Cursor (hosted) in shop', 'shop'))
        self.assertIn('Cursor asks: Shell: Not in allowlist: echo', row['reason'])
        self.assertEqual((row['prompt']['hosted'], row['prompt']['allowlist']), (session.id, ['Shell(echo)']))

    def test_allow_once_allow_always_and_reject_answer_with_cursors_own_choice(self):
        session = self.start('run: echo one')
        cases = (('', {'decision': 'allow'}, 'allow-once', 'one', 'You chose Allow once', 'allowed'),
                 ('run: echo two', {'decision': 'allow_always'}, 'allow-always', 'two',
                  "You chose Always allow Shell(echo), added to Cursor's allowlist", 'allowed'),
                 ('run: echo three', {'decision': 'deny', 'message': 'not now'}, 'reject-once', 'Not run: you rejected it.',
                  'You chose Reject', 'rejected'))
        for number, (text, given, option, output, said, decision) in enumerate(cases, 1):
            if text:
                session.send(text)
            prompt = self.waiting(session)
            for refused in ({'decision': 'terminal'}, {'decision': 'skip'}, {'decision': 'answer', 'answers': []}):
                with self.assertRaises(ValueError):
                    pp.answer(self.data, prompt['id'], refused)
            self.assertEqual(pp.answer(self.data, prompt['id'], given, settle=5), {'state': 'delivered'})
            self.wait_state(session, 'waiting')
            self.assertEqual(self.answers_sent()[-1], {'outcome': 'selected', 'optionId': option})
            self.assertEqual(len(self.answers_sent()), number)
            entries = self.entries(session)
            tool = [e for e in entries if e['kind'] == 'tool'][-1]
            result = next(e for e in entries if e['kind'] == 'result' and e['call'] == tool['id'])
            self.assertEqual(result['text'], output)
            answer = [e for e in entries if e['kind'] == 'permission'][-1]
            self.assertEqual((answer['text'], answer['decision'], answer['call'], answer['detail']),
                             (said, decision, tool['id'], tool['detail']))
            self.assertEqual((session.view()['prompts'], pp.pending(self.data), self.left()), ([], [], []))

    def test_a_rejected_call_the_agent_ends_inside_the_answer_still_says_it_was_rejected(self):
        session = self.start('run: echo refused')
        prompt = self.waiting(session)
        with self.agent_ends_the_call_inside_respond(session):
            self.assertEqual(pp.answer(self.data, prompt['id'], {'decision': 'deny'}, settle=5), {'state': 'delivered'})
            self.wait_state(session, 'waiting')
        entries = self.entries(session)
        tool = [e for e in entries if e['kind'] == 'tool'][-1]
        result = next(e for e in entries if e['kind'] == 'result' and e['call'] == tool['id'])
        self.assertEqual(result['text'], 'Not run: you rejected it.')

    def test_empty_shell_allowlist_rejects_persistent_answer_and_delivers_allow_once(self):
        session = self.start('run: git status --short')
        prompt = self.waiting(session)
        self.assertEqual(prompt['allowlist'], [])
        self.assertEqual(prompt['suggestions'], [pp.ALWAYS_UNAVAILABLE])
        with self.assertRaisesRegex(ValueError, 'exact Cursor allowlist entries'):
            pp.answer(self.data, prompt['id'], {'decision': 'allow_always'})
        self.assertEqual(self.answers_sent(), [])
        self.assertEqual(pp.answer(self.data, prompt['id'], {'decision': 'allow'}, settle=5), {'state': 'delivered'})
        self.wait_state(session, 'waiting')
        self.assertEqual(self.answers_sent(), [{'outcome': 'selected', 'optionId': 'allow-once'}])

    def test_the_first_answer_counts_and_a_second_is_told_so(self):
        session = self.start('run: echo race')
        prompt = self.waiting(session)
        results = []

        def answer(given):
            try:
                results.append(pp.answer(self.data, prompt['id'], given, settle=5)['state'])
            except LookupError as error:
                results.append(str(error))

        # Two tabs at once: one answer reaches Cursor, the other is told it came second.
        tabs = [threading.Thread(target=answer, args=(given,)) for given in ({'decision': 'deny'}, {'decision': 'allow'})]
        for tab in tabs:
            tab.start()
        for tab in tabs:
            tab.join(10)
        self.assertEqual(sorted(results), sorted(['delivered', pp.ALREADY]))
        self.wait_state(session, 'waiting')
        self.assertEqual(len(self.answers_sent()), 1)
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, prompt['id'], {'decision': 'allow'})
        self.assertEqual(str(raised.exception), pp.ALREADY)
        self.assertEqual(len([e for e in self.entries(session) if e['kind'] == 'permission']), 1)

    def test_a_stopped_turn_answers_its_request_cancelled_and_takes_it_off_the_dashboard(self):
        session = self.start('run: echo again')
        prompt = self.waiting(session)
        session.cancel()
        self.wait_state(session, 'waiting')
        self.assertEqual((session.view()['prompts'], pp.pending(self.data), self.left()), ([], [], []))
        self.assertEqual(self.answers_sent()[-1], {'outcome': 'cancelled'})
        self.assertEqual([e['status'] for e in self.entries(session) if e['kind'] == 'turn'], ['cancelled'])
        with self.assertRaises(LookupError) as raised:
            pp.answer(self.data, prompt['id'], {'decision': 'allow'})
        self.assertEqual(str(raised.exception), pp.CLOSED)


class QuestionTests(PromptCase):
    def test_a_single_and_a_multiple_choice_question_show_whole_and_the_chosen_ids_go_back(self):
        session = self.start('ask')
        prompt = self.waiting(session)
        self.assertEqual((prompt['kind'], prompt['tool'], prompt['description'], prompt['hosted']),
                         ('question', 'Question', 'Setup', session.id))
        self.assertEqual(prompt['questions'], [
            {'question': 'Which database?', 'header': '', 'multi': False,
             'options': [{'label': 'Postgres', 'description': ''}, {'label': 'SQLite', 'description': ''}]},
            {'question': 'Which extras?', 'header': '', 'multi': True,
             'options': [{'label': 'Redis', 'description': ''}, {'label': 'Search', 'description': ''},
                         {'label': 'Queue', 'description': ''}]}])
        for refused in ({'decision': 'answer', 'answers': [{'options': [0, 1]}, {'options': [0]}]},   # one answer only
                        {'decision': 'answer', 'answers': [{'options': [0], 'text': 'MySQL'}, {'options': [0]}]},  # no typed text
                        {'decision': 'answer', 'answers': [{'options': [0]}, {'options': []}]},
                        {'decision': 'answer', 'answers': [{'options': [0]}]},
                        {'decision': 'allow'}, {'decision': 'deny'}):
            with self.assertRaises(ValueError):
                pp.answer(self.data, prompt['id'], refused)
        given = {'decision': 'answer', 'answers': [{'options': [0]}, {'options': [2, 0]}]}
        self.assertEqual(pp.answer(self.data, prompt['id'], given, settle=5), {'state': 'delivered'})
        self.wait_state(session, 'waiting')
        self.assertEqual(self.answers_sent(), [{'outcome': 'answered', 'answers': [
            {'questionId': 'db', 'selectedOptionIds': ['pg']}, {'questionId': 'extras', 'selectedOptionIds': ['redis', 'queue']}]}])
        entries = self.entries(session)
        self.assertIn('Chose pg, redis, queue.', [e['text'] for e in entries if e['kind'] == 'reply'])
        tool = next(e for e in entries if e['kind'] == 'tool')
        answer = next(e for e in entries if e['kind'] == 'permission')
        self.assertEqual((answer['text'], answer['decision'], answer['call']),
                         ('You answered: Postgres; Redis, Queue', 'answered', tool['id']))
        self.assertEqual((pp.pending(self.data), self.left()), ([], []))

    def test_skip_answers_skipped(self):
        session = self.start('ask')
        prompt = self.waiting(session)
        self.assertEqual(pp.answer(self.data, prompt['id'], {'decision': 'skip'}, settle=5), {'state': 'delivered'})
        self.wait_state(session, 'waiting')
        self.assertEqual(self.answers_sent(), [{'outcome': 'skipped'}])
        self.assertIn('Outcome: skipped.', [e['text'] for e in self.entries(session) if e['kind'] == 'reply'])
        answer = next(e for e in self.entries(session) if e['kind'] == 'permission')
        self.assertEqual((answer['text'], answer['decision']), ('You skipped its questions', 'skipped'))
        result = next(e for e in self.entries(session) if e['kind'] == 'result')
        self.assertFalse(result['error'])


class StopTests(HostedCase):
    def test_stop_ends_its_whole_process_group_and_what_left_it(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        pids = wait_until(self.helper_pids, what='the agent\'s helpers')
        self.assertEqual(len(pids), 3)
        self.assertTrue(all(processes.is_alive(pid) for pid in pids))
        self.assertEqual(sessions.stop(session.id)['state'], 'ended')
        wait_until(lambda: not any(processes.is_alive(pid) for pid in pids), 5, 'every process of the session to end')
        self.assertEqual(session.outcome, 'stopped')
        self.assertEqual(self.entries(session)[-1]['kind'], 'notice')
        with self.assertRaises(LookupError):
            session.send('anyone there?')
        meta = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['outcome'], 'stopped')
        self.assertIsNotNone(meta['ended_at'])

    def test_stopping_while_a_request_waits_answers_it_and_closes_the_tool_row(self):
        session = self.start('run: echo late')
        wait_until(lambda: session.view()['prompts'], what='the permission request')
        with self.agent_ends_the_call_inside_respond(session):
            hosted.stop(session.id)
        entries = self.entries(session)
        decision = next(e for e in entries if e['kind'] == 'permission')
        self.assertEqual((decision['decision'], decision['text']), ('unanswered', 'Not answered: the session was stopped'))
        tool = next(e for e in entries if e['kind'] == 'tool')
        result = next(e for e in entries if e['kind'] == 'result' and e['call'] == tool['id'])
        self.assertEqual(result['text'], 'Not run: its request was not answered.')
        self.assertEqual(session.view()['prompts'], [])

    def test_a_server_that_ended_without_stopping_its_sessions_has_them_ended_at_its_next_start(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        pids = wait_until(self.helper_pids, what='the agent\'s helpers')
        sessions._sessions.clear()   # this server is gone; its session still runs
        session.state = 'ended'      # and nothing of it watches the session any more
        # A request it held waits for no one: off the dashboard at the next start (ADR 0281).
        pp.hold(self.data, pp.hosted_permission({'session': session.id, 'client': 'cursor'}, {'title': '`ls`', 'kind': 'execute'},
                                                [{'optionId': 'allow-once', 'name': 'Allow once', 'kind': 'allow_once'}]))
        self.assertEqual(len(pp.pending(self.data)), 1)
        self.assertEqual(hosted.sweep(), [session.id])
        self.assertEqual(pp.pending(self.data), [])
        wait_until(lambda: not any(processes.is_alive(pid) for pid in pids), 5, 'every process of the session to end')
        meta = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['outcome'], 'ended')
        shown = hosted.conversation(session.id)
        self.assertEqual(shown['session']['state'], 'ended')
        self.assertEqual([e['kind'] for e in shown['entries']], ['prompt', 'reply', 'turn', 'notice'])
        self.assertEqual(hosted.sweep(), [])
        session._kill()  # closes its pipes: the process is gone

    def test_the_models_route_never_asks_the_client_again_on_request(self):
        # A GET acts on nothing (ADR 0367): asking the client again can start
        # a stopped WSL distribution, so the route answers from the hourly list.
        from imprint.api import app
        from dashboard_client import dashboard_client
        api = dashboard_client(app)
        with patch.object(clients, 'models', return_value=[{'id': 'auto', 'name': 'Auto', 'current': True}]) as asked:
            response = api.get('/api/agents/hosted/models', params={'project': 'shop', 'refresh': 'true'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['models'][0]['id'], 'auto')
        self.assertFalse(asked.call_args.kwargs.get('refresh', False))

    def test_a_session_shown_waiting_has_the_end_of_its_turn_among_its_entries(self):
        kinds, state = ['prompt', 'reply'], ['working']

        def since(_version):
            read = [{'kind': kind} for kind in kinds]
            kinds.append('turn')  # the turn ends right after the entries were read
            state[0] = 'waiting'
            return read, len(read)

        session = SimpleNamespace(record=SimpleNamespace(since=since), view=lambda: {'state': state[0]})
        with patch.dict(sessions._sessions, {'racing': session}):
            shown = hosted.conversation('racing')
            self.assertEqual((shown['session']['state'], len(shown['entries'])), ('working', 2))
            shown = hosted.conversation('racing')
        self.assertEqual((shown['session']['state'], shown['entries'][-1]['kind']), ('waiting', 'turn'))

    def test_the_cap_limits_running_sessions_and_the_api_says_so(self):
        from imprint.api import app
        from dashboard_client import dashboard_client
        api = dashboard_client(app)
        os.environ['IMPRINT_AGENTS_HOSTED_MAX'] = '1'
        started = api.post('/api/agents/hosted', json={'project': 'shop', 'text': 'Say hello'})
        self.assertEqual(started.status_code, 200, started.text)
        sid = started.json()['session']['id']
        refused = api.post('/api/agents/hosted', json={'project': 'shop', 'text': 'Another'})
        self.assertEqual(refused.status_code, 409)
        self.assertIn('agents.hosted_max', refused.json()['error'])
        options = api.get('/api/agents/hosted/options').json()
        self.assertEqual((options['max'], options['running']), (1, 1))
        self.assertEqual([p['project'] for p in options['projects']], ['shop'])
        first = wait_until(lambda: (got := api.get(f'/api/agents/hosted/{sid}/conversation').json())['session']['state']
                           == 'waiting' and got, what='the reply')
        self.assertEqual([e['kind'] for e in first['entries']], ['prompt', 'reply', 'turn'])
        self.assertEqual(api.get(f'/api/agents/hosted/{sid}/conversation', params={'after': first['version']}).json()['entries'], [])
        sent = api.post(f'/api/agents/hosted/{sid}/messages', json={'text': 'run: echo api'})
        self.assertEqual(sent.status_code, 200)
        prompt = wait_until(lambda: api.get(f'/api/agents/hosted/{sid}/conversation').json()['session']['prompts'],
                            what='the request')[0]
        # Where every prompt is listed, counted for the orb and the tray, and answered (ADR 0281).
        listed = api.get('/api/agents/prompts').json()['prompts']
        self.assertEqual([(p['id'], p['hosted'], p['project']) for p in listed], [(prompt['id'], sid, 'shop')])
        live = api.get('/api/agents/live').json()
        card = next(a for a in live['agents'] if a['id'] == sid)
        self.assertEqual(card['state'], 'needs_answer')
        self.assertEqual(card['activity']['prompt']['id'], prompt['id'])
        self.assertNotIn(prompt['id'], [p['id'] for p in live['prompts']])
        waiting = api.get('/api/agents/waiting').json()
        self.assertEqual(waiting['count'] + waiting['needs_you'], 1)
        self.assertEqual(waiting['needs_you_listed'], 1)
        self.assertEqual(api.post(f"/api/agents/prompts/{prompt['id']}/answer", json={'decision': 'terminal'}).status_code, 400)
        self.assertEqual(api.post(f"/api/agents/prompts/{prompt['id']}/answer", json={'decision': 'allow'}).json()['state'],
                         'delivered')
        refused = api.post(f"/api/agents/prompts/{prompt['id']}/answer", json={'decision': 'allow'})
        self.assertEqual((refused.status_code, refused.json()['error']), (409, pp.ALREADY))
        self.assertEqual(api.get('/api/agents/waiting').json()['needs_you_listed'], 0)
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/messages', json={'text': ''}).status_code, 400)
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/stop').json()['session']['state'], 'ended')
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/messages', json={'text': 'hi'}).status_code, 409)
        listing = api.get('/api/agents/hosted').json()
        self.assertEqual((listing['running'], listing['sessions'][0]['outcome']), (0, 'stopped'))
        again = api.post('/api/agents/hosted', json={'project': 'shop', 'text': 'Say hello'})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(api.get('/api/agents/hosted/nonexistent/conversation').status_code, 404)


class LiveHistoryIdleTests(HostedCase):
    """Live card, History, learning, idle close and reopen (ADR 0283)."""

    def test_a_hosted_session_has_a_live_card_and_is_not_matched_as_a_terminal_session(self):
        from imprint import agents_live
        session = self.start()
        self.wait_state(session, 'waiting')
        # Its MCP bridge would look like a Cursor session; mark one and show Live still uses the hosted card.
        agent_activity._write(
            'INSERT INTO agent_sessions (id, pid, client, directory, workspace, started_at, last_seen, hosted_run) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            ('bridge1', os.getpid(), 'cursor-vscode', str(self.project_dir), 'default', time.time(), time.time(),
             session.run_id))
        report = agents_live.live()
        hosted_cards = [a for a in report['agents'] if a.get('hosted') or a['client'] == 'cursor-hosted']
        self.assertEqual(len(hosted_cards), 1)
        card = hosted_cards[0]
        self.assertEqual(card['id'], session.id)
        self.assertEqual(card['client'], 'cursor-hosted')
        self.assertEqual(card['project'], 'shop')
        self.assertIn(card['state'], ('waiting', 'idle', 'working'))
        self.assertFalse(any(a['id'] == 'bridge1' for a in report['agents']))

    def test_when_it_ends_history_lists_it_and_its_record_is_learned(self):
        from imprint import agents_live
        from imprint.hosted import learn
        session = self.start(f'Say hello; the key is {GITHUB_TOKEN}')
        self.wait_state(session, 'waiting')
        sid = session.id
        hosted.stop(sid)
        self.wait_state(session, 'ended')
        row = agent_activity.get_session(sid)
        self.assertIsNotNone(row)
        self.assertEqual(row['client'], 'cursor-hosted')
        self.assertIsNotNone(row['ended_at'])
        agents_live.history([row])
        self.assertTrue(row.get('hosted'))
        self.assertEqual(learn.source_key(sid), f'conversation/{sid[:8]}')
        doc = learn.document(self.data / 'hosted' / f'{sid}.jsonl', project='shop', session_id=sid)
        self.assertEqual(doc['source'], learn.source_key(sid))
        self.assertNotIn(GITHUB_TOKEN, doc['text'])
        self.assertGreater(doc['event_count'], 0)
        with patch('imprint.vectorstore.replace_source', return_value=(2, 0)) as replace, \
                patch('imprint.vectorstore.complete_conversation'), \
                patch('imprint.source_memory.records', return_value=[{
                    'content': 'hello', 'source_start': 0, 'source_end': 5, 'chunk_index': 0,
                    'project': 'shop', 'source': learn.source_key(sid)}]), \
                patch('imprint.long_events.chunk_spans', return_value=[]), \
                patch('imprint.source_state.fingerprint', return_value={
                    'source_hash': 'ab', 'source_size': 1, 'source_mtime': 1.0,
                    'source_path': str(self.data / 'hosted' / f'{sid}.jsonl'),
                    'source_device': {'id': 't'}, 'source_path_local': True}):
            stored = learn.index(sid, 'shop', self.data / 'hosted' / f'{sid}.jsonl', workspace='default')
        self.assertEqual(stored, 2)
        self.assertEqual(replace.call_args.args[1], learn.source_key(sid))

    def test_idle_close_ends_the_process_group_and_reopen_loads_the_session(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        sid, acp_id = session.id, session.acp_session
        first_prompt = next(e for e in self.entries(session) if e.get('kind') == 'prompt')
        pids = wait_until(self.helper_pids, what="the agent's helpers")
        # The idle watcher closes a quiet session; patch the intervals small, start a
        # fresh watcher (the first may still be mid-sleep at the old interval), and wait.
        with patch.object(sessions, 'IDLE_SECONDS', 0.05), patch.object(sessions, 'IDLE_CHECK', 0.05):
            with sessions._lock:
                sessions._idle_started = False
            sessions._ensure_idle_watcher()
            session.active_at = time.time() - 1
            wait_until(lambda: session.outcome == 'idle' and session.finished.is_set(), 5,
                       'the idle watcher to close the session')
        wait_until(lambda: not any(processes.is_alive(pid) for pid in pids), 5, 'every process of the session to end')
        self.assertEqual(session.view()['state'], 'ended')
        # Reopen: a new process, session/load with Cursor's ACP id; prior entries stay in the panel;
        # Cursor's load replay is not recorded again.
        sessions._sessions.pop(sid, None)
        before_load = len(self.received())
        reopened = hosted.reopen(sid)
        self.assertEqual(reopened['id'], sid)
        self.assertNotEqual(reopened['state'], 'ended')
        again = hosted.get(sid)
        self.wait_state(again, 'waiting')
        self.assertTrue(any(m.get('method') == 'session/load' and m['params'].get('sessionId') == acp_id
                            for m in self.received()[before_load:]))
        kinds = [e.get('kind') for e in self.entries(again)]
        self.assertIn('prompt', kinds)
        self.assertEqual(next(e for e in self.entries(again) if e.get('kind') == 'prompt')['text'], first_prompt['text'])
        self.assertTrue(any(e.get('kind') == 'notice' and 'Reopened' in (e.get('text') or '')
                            for e in self.entries(again)))
        self.assertFalse(any(e.get('kind') == 'reply' and 'Loaded prior' in (e.get('text') or '')
                             for e in self.entries(again)))
        # The conversation continues: a new prompt uses the loaded session id and gets a reply.
        again.send('Continue please')
        self.wait_state(again, 'waiting')
        self.assertTrue(any(m.get('method') == 'session/prompt' and m['params'].get('sessionId') == acp_id
                            and any(b.get('text') == 'Continue please' for b in m['params'].get('prompt') or [])
                            for m in self.received()))
        self.assertTrue(any(e.get('kind') == 'reply' and e.get('text') == 'Hello there'
                            for e in self.entries(again)))
        hosted.stop(sid)

    def test_a_failed_reopen_keeps_the_session_reopenable(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        sid, acp_id = session.id, session.acp_session
        hosted.stop(sid)
        self.wait_state(session, 'ended')
        sessions._sessions.pop(sid, None)
        with patch.dict(os.environ, {'FAKE_ACP_EXIT': '3'}):
            hosted.reopen(sid)
            failed = hosted.get(sid)
            wait_until(failed.finished.is_set, 5, 'the failed reopen to end')
        meta = json.loads((self.data / 'hosted' / f'{sid}.json').read_text(encoding='utf-8'))
        self.assertEqual(meta.get('acp_session'), acp_id)
        sessions._sessions.pop(sid, None)
        again = hosted.reopen(sid)
        self.assertEqual(again['id'], sid)
        self.wait_state(hosted.get(sid), 'waiting')
        hosted.stop(sid)

    def test_concurrent_reopen_starts_only_one_process(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        sid = session.id
        hosted.stop(sid)
        self.wait_state(session, 'ended')
        sessions._sessions.pop(sid, None)
        results, errors = [], []

        def try_reopen():
            try:
                results.append(('ok', hosted.reopen(sid)['id']))
            except Exception as error:  # noqa: BLE001
                errors.append(str(error))

        first = threading.Thread(target=try_reopen)
        second = threading.Thread(target=try_reopen)
        first.start()
        second.start()
        first.join()
        second.join()
        self.assertEqual(len(results), 1, f'results={results!r} errors={errors!r}')
        self.assertEqual(results[0], ('ok', sid))
        self.assertTrue(any('still running' in e for e in errors) or len(errors) == 1)
        self.wait_state(hosted.get(sid), 'waiting')
        hosted.stop(sid)



class TaskStartTests(HostedCase):
    """Work on this in Cursor (ADR 0297): a session started from a Task."""

    def task(self, title='Fix the tax rounding', **fields):
        from imprint import tasks
        fields.setdefault('acceptance', ['Totals round half up', 'The tests pass'])
        fields.setdefault('status', 'ready')
        return tasks.create(title, project='shop', **fields)

    def test_the_task_is_the_first_message_and_tells_the_session_to_claim_it(self):
        from imprint.hosted import from_task
        task = self.task()
        view = from_task.start(task['id'], text='Mind the old invoices', mode='plan')
        session = hosted.get(view['id'])
        self.assertEqual(view['task'], {'id': task['id'], 'title': 'Fix the tax rounding'})
        self.assertEqual((view['project'], view['mode']), ('shop', 'plan'))
        self.wait_state(session, 'waiting')
        [first] = self.prompts_sent()
        self.assertTrue(first.startswith(f"Work on {task['id']} from Istaryo's Board: Fix the tax rounding\n"))
        self.assertIn('Acceptance criteria:\n- Totals round half up\n- The tests pass', first)
        self.assertIn(f'task_edit(action="claim", task="{task["id"]}", workspace="default")', first)
        self.assertIn('imprint-tasks skill', first)
        self.assertTrue(first.endswith('\n\nMind the old invoices'))
        started = next(m for m in self.received() if 'argv' in m)
        self.assertEqual(started['cwd'], str(self.project_dir))
        kept = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual(kept['task'], view['task'])
        # It needs Imprint's tools to claim the Task, which do not run in Cursor's sandbox (ADR 0322).
        self.assertEqual((kept['sandbox'], kept['sandbox_reason']), (False, confine.TASK_REASON))
        self.assertTrue(session.view()['notice'].startswith(f'No sandbox ({confine.TASK_REASON})'))
        # Imprint holds no claim for it: the session's own takes it.
        from imprint import tasks
        self.assertIsNone(tasks.get(task['id'])['holder'])

    def test_long_criteria_are_cut_to_fit_one_message(self):
        from imprint.hosted import from_task
        state = {'id': 'T-abcde', 'title': 'Big', 'acceptance': [f'{n:02d} ' + 'x' * 497 for n in range(50)]}
        text = from_task.message(state, 'default', 'n' * from_task.NOTE_CHARS)
        self.assertLess(len(text), sessions.MESSAGE_CHARS)
        self.assertIn('more: read them on the Task', text)
        self.assertIn('task="T-abcde"', text)
        bare = from_task.message({'id': 'T-abcde', 'title': 'Big', 'acceptance': []}, 'work')
        self.assertIn('no acceptance criteria yet', bare)
        self.assertIn('workspace="work"', bare)

    def test_tasks_that_cannot_be_worked_on_are_refused_and_nothing_starts(self):
        from imprint import tasks
        from imprint.hosted import from_task
        done = self.task('Done one')
        tasks.move(done['id'], 'done')
        cancelled = self.task('Cancelled one')
        tasks.move(cancelled['id'], 'cancelled')
        feature = tasks.create('A Feature', project='shop', kind='feature')
        held = self.task('Held one')
        tasks.claim(held['id'], actor=tasks.agent('other-session', name='busy-bee', client='codex'), pid=os.getpid())
        for state, says in ((done, 'Done'), (cancelled, 'Cancelled'), (feature, 'a Feature'), (held, 'held by')):
            with self.assertRaises(from_task.Unavailable) as refused:
                from_task.start(state['id'])
            self.assertIn(says, str(refused.exception))
        with self.assertRaises(LookupError):
            from_task.start('T-zzzzz')
        with self.assertRaises(ValueError):
            from_task.start(self.task('Fine')['id'], text='n' * (from_task.NOTE_CHARS + 1))
        self.assertEqual(sessions.running(), [])
        self.assertEqual(self.received(), [])

    def test_a_stale_claim_is_taken_over(self):
        import subprocess
        from imprint import tasks
        from imprint.hosted import from_task
        task = self.task()
        gone = subprocess.Popen(['true'])
        gone.wait()
        # Its holder's process ended on this device: the claim is Stale at once (ADR 0210).
        tasks.claim(task['id'], actor=tasks.agent('gone-session', client='codex'), pid=gone.pid)
        self.assertTrue(tasks.get(task['id'])['stale'])
        view = from_task.start(task['id'])
        self.assertEqual(view['task']['id'], task['id'])

    def held_boot(self):
        """Hold each session's boot until the returned event is set: the
        Board can change, or the session stop, while Cursor starts."""
        gate, boot = threading.Event(), sessions.Session.boot

        def held(session):
            gate.wait(slack(10))
            boot(session)
        self.addCleanup(gate.set)
        return gate, patch.object(sessions.Session, 'boot', held)

    def test_the_persons_task_is_handed_over_only_once_cursor_gets_it(self):
        from imprint import tasks
        from imprint.hosted import from_task
        mine = self.task('Mine', assignees=['user', 'codex'])
        with patch.object(sessions.Session, 'launch', side_effect=OSError('no such program')):
            with self.assertRaises(OSError):
                from_task.start(mine['id'])
        self.assertEqual(sorted(tasks.get(mine['id'])['assignees']), ['codex', 'user'])
        # Cursor ends by itself before its session opens: the person stays on it, and it got nothing.
        with patch.dict(os.environ, {'FAKE_ACP_EXIT': '3'}):
            failed = hosted.get(from_task.start(mine['id'])['id'])
        self.wait_state(failed, 'ended')
        self.assertIn(failed.outcome, ('failed', 'exited'))
        self.assertEqual(sorted(tasks.get(mine['id'])['assignees']), ['codex', 'user'])
        self.assertEqual(self.prompts_sent(), [])
        # While Cursor starts the person is still on it; taken off as the Task is sent.
        gate, held = self.held_boot()
        with held:
            view = from_task.start(mine['id'])
        self.assertEqual(sorted(tasks.get(mine['id'])['assignees']), ['codex', 'user'])
        gate.set()
        self.wait_state(hosted.get(view['id']), 'waiting')
        self.assertEqual(tasks.get(mine['id'])['assignees'], ['codex'])
        [first] = self.prompts_sent()
        self.assertTrue(first.startswith(f"Work on {mine['id']} "))
        # A full device refuses before anything changes.
        os.environ['IMPRINT_AGENTS_HOSTED_MAX'] = '1'
        other = self.task('Also mine', assignees=['user'])
        with self.assertRaises(hosted.Full):
            from_task.start(other['id'])
        self.assertEqual(tasks.get(other['id'])['assignees'], ['user'])

    def test_a_board_change_or_a_stop_while_cursor_starts_keeps_the_person_on_the_task(self):
        from imprint import tasks
        from imprint.hosted import from_task
        moved = self.task('Moved meanwhile', assignees=['user'])
        stopped = self.task('Stopped meanwhile', assignees=['user'])
        gate, held = self.held_boot()
        with held:
            first = hosted.get(from_task.start(moved['id'])['id'])
            second = hosted.get(from_task.start(stopped['id'])['id'])
        # The person's own changes while Cursor starts win over the hand-over.
        tasks.move(moved['id'], 'done')
        second.stop()
        gate.set()
        self.wait_state(first, 'waiting')
        self.assertEqual(tasks.get(moved['id'])['assignees'], ['user'])
        self.wait_state(second, 'ended')
        self.assertEqual(second.outcome, 'stopped')
        self.assertEqual(tasks.get(stopped['id'])['assignees'], ['user'])
        self.assertEqual(len(self.prompts_sent()), 1)

    def test_the_api_starts_a_session_on_a_task_and_says_why_it_will_not(self):
        from imprint import tasks
        from imprint.api import app
        from dashboard_client import dashboard_client
        api = dashboard_client(app)
        task = self.task()
        started = api.post('/api/agents/hosted', json={'task': task['id'], 'text': '', 'model': None, 'mode': 'ask'})
        self.assertEqual(started.status_code, 200, started.text)
        session = started.json()['session']
        self.assertEqual((session['task']['id'], session['project'], session['mode']), (task['id'], 'shop', 'ask'))
        listed = api.get('/api/agents/hosted').json()['sessions']
        self.assertEqual(listed[0]['task'], {'id': task['id'], 'title': 'Fix the tax rounding'})
        tasks.move(task['id'], 'done')
        refused = api.post('/api/agents/hosted', json={'task': task['id']})
        self.assertEqual(refused.status_code, 409)
        self.assertIn('Done', refused.json()['error'])
        self.assertEqual(api.post('/api/agents/hosted', json={'task': 'T-zzzzz'}).status_code, 409)
        self.assertEqual(api.post('/api/agents/hosted', json={'task': 7}).status_code, 400)
        # The start form asks about the Task's project, listed or not.
        options = api.get('/api/agents/hosted/options', params={'project': 'elsewhere'}).json()
        entry = options['projects'][0]
        self.assertEqual((entry['project'], entry['available']), ('elsewhere', False))
        self.assertIn('istaryo workspace map elsewhere', entry['reason'])
        shop = api.get('/api/agents/hosted/options', params={'project': 'shop'}).json()['projects']
        self.assertEqual([p['project'] for p in shop], ['shop'])

class RecordTests(unittest.TestCase):
    def test_a_reply_is_redacted_whenever_it_is_read_and_tool_results_show_their_output(self):
        kept = record.Record()
        kept.reply('The key is ' + GITHUB_TOKEN[:10])
        kept.reply(GITHUB_TOKEN[10:])
        [reply], version = kept.since(0)
        self.assertNotIn(GITHUB_TOKEN, reply['text'])
        self.assertTrue(reply['open'])
        kept.tool({'toolCallId': 'a\nb', 'title': '`pytest -q`', 'kind': 'execute', 'rawInput': {'command': 'pytest -q'}})
        kept.tool_update({'toolCallId': 'a\nb', 'status': 'completed',
                          'rawOutput': {'exitCode': 1, 'stdout': '1 failed\n', 'stderr': 'boom'}})
        changed, _ = kept.since(version)
        self.assertEqual([e['kind'] for e in changed], ['reply', 'tool', 'result'])
        self.assertNotIn('open', changed[0])
        self.assertEqual((changed[2]['text'], changed[2]['error']), ('1 failed\nboom\nExit code 1', True))


if __name__ == '__main__':
    unittest.main()
