"""Hosted agent sessions over ACP (ADR 0278): the person starts one from the
dashboard, talks to it, answers its permission requests and stops it, with
its whole process group. Driven against a fake ACP agent shaped like
``cursor-agent acp`` (``fake_acp_agent.py``)."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from emulation import slack
from imprint import hosted, processes, workspace_policy
from imprint.hosted import acp, clients, record, sessions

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
        workspace_policy.map_project('shop', str(self.project_dir), 'default')
        self.addCleanup(self._stop_everything)

    def _stop_everything(self):
        sessions.stop_all('the test ended')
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

    def wait_state(self, session, state, timeout=15.0):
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
        self.assertEqual(view['notice'], 'No sandbox: commands outside your allowlist ask you')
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
        self.assertEqual(answers['question_answer']['error']['code'], acp.METHOD_NOT_FOUND)  # Cursor falls back to permissions
        self.assertEqual(answers['todos_answer']['result'], {})


class PermissionTests(HostedCase):
    def test_a_permission_request_waits_for_the_person_and_the_first_answer_goes_back(self):
        session = self.start('run: echo hi')
        [prompt] = wait_until(lambda: session.view()['prompts'], what='the permission request')
        self.assertEqual(session.view()['state'], 'working')
        self.assertEqual((prompt['title'], prompt['description']), ('`echo hi`', 'Not in allowlist: echo'))
        # Allow always would change Cursor's allowlist for every session: not offered in this release.
        self.assertEqual([o['name'] for o in prompt['options']], ['Allow once', 'Reject'])
        always = next(o for o in session.prompts[prompt['id']]['options'] if o['kind'] == 'allow_always')
        with self.assertRaises(ValueError):
            session.answer(prompt['id'], always['id'])
        allow = next(o for o in prompt['options'] if o['name'] == 'Allow once')
        self.assertEqual(session.answer(prompt['id'], allow['id'])['state'], 'delivered')
        with self.assertRaises(LookupError):
            session.answer(prompt['id'], allow['id'])
        self.wait_state(session, 'waiting')
        answer = next(m for m in self.received() if m.get('id') == 100 and 'result' in m)
        self.assertEqual(answer['result'], {'outcome': {'outcome': 'selected', 'optionId': 'allow-once'}})
        entries = self.entries(session)
        tool = next(e for e in entries if e['kind'] == 'tool')
        result = next(e for e in entries if e['kind'] == 'result' and e['call'] == tool['id'])
        self.assertEqual((tool['label'], tool['detail'], tool['input']), ('Running', 'echo hi', 'echo hi'))
        self.assertEqual((result['text'], result['error']), ('hi', False))
        decision = next(e for e in entries if e['kind'] == 'permission')
        self.assertEqual((decision['decision'], decision['text']), ('allowed', 'You chose Allow once'))

    def test_a_rejected_call_says_so_and_a_stopped_turn_answers_its_request_cancelled(self):
        session = self.start('run: echo no')
        [prompt] = wait_until(lambda: session.view()['prompts'], what='the permission request')
        session.answer(prompt['id'], next(o['id'] for o in prompt['options'] if o['name'] == 'Reject'))
        self.wait_state(session, 'waiting')
        result = next(e for e in self.entries(session) if e['kind'] == 'result')
        self.assertEqual((result['text'], result['error']), ('Not run: you rejected it.', True))
        session.send('run: echo again')
        wait_until(lambda: session.view()['prompts'], what='the second request')
        session.cancel()
        self.wait_state(session, 'waiting')
        self.assertEqual(session.view()['prompts'], [])
        answers = [m['result']['outcome'] for m in self.received() if 'result' in m and isinstance(m['result'], dict)
                   and 'outcome' in m['result']]
        self.assertEqual(answers[-1], {'outcome': 'cancelled'})
        self.assertEqual([e['status'] for e in self.entries(session) if e['kind'] == 'turn'], ['end_turn', 'cancelled'])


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
        hosted.stop(session.id)
        entries = self.entries(session)
        decision = next(e for e in entries if e['kind'] == 'permission')
        self.assertEqual((decision['decision'], decision['text']), ('unanswered', 'Not answered: the session was stopped'))
        tool = next(e for e in entries if e['kind'] == 'tool')
        result = next(e for e in entries if e['kind'] == 'result' and e['call'] == tool['id'])
        # Cursor ends a call whose request went unanswered, or the session ends first.
        self.assertIn(result['text'], ('Not run: its request was not answered.', 'No result: the session ended first.'))
        self.assertEqual(session.view()['prompts'], [])

    def test_a_server_that_ended_without_stopping_its_sessions_has_them_ended_at_its_next_start(self):
        session = self.start()
        self.wait_state(session, 'waiting')
        pids = wait_until(self.helper_pids, what='the agent\'s helpers')
        sessions._sessions.clear()   # this server is gone; its session still runs
        session.state = 'ended'      # and nothing of it watches the session any more
        self.assertEqual(hosted.sweep(), [session.id])
        wait_until(lambda: not any(processes.is_alive(pid) for pid in pids), 5, 'every process of the session to end')
        meta = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['outcome'], 'ended')
        shown = hosted.conversation(session.id)
        self.assertEqual(shown['session']['state'], 'ended')
        self.assertEqual([e['kind'] for e in shown['entries']], ['prompt', 'reply', 'turn', 'notice'])
        self.assertEqual(hosted.sweep(), [])
        session._kill()  # closes its pipes: the process is gone

    def test_the_cap_limits_running_sessions_and_the_api_says_so(self):
        from fastapi.testclient import TestClient
        from imprint.api import app
        api = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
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
        allow = next(o['id'] for o in prompt['options'] if o['name'] == 'Allow once')
        self.assertEqual(api.post(f"/api/agents/hosted/{sid}/prompts/{prompt['id']}/answer", json={'option': allow}).json()['state'],
                         'delivered')
        self.assertEqual(api.post(f"/api/agents/hosted/{sid}/prompts/{prompt['id']}/answer", json={'option': allow}).status_code, 409)
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/messages', json={'text': ''}).status_code, 400)
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/stop').json()['session']['state'], 'ended')
        self.assertEqual(api.post(f'/api/agents/hosted/{sid}/messages', json={'text': 'hi'}).status_code, 409)
        listing = api.get('/api/agents/hosted').json()
        self.assertEqual((listing['running'], listing['sessions'][0]['outcome']), (0, 'stopped'))
        again = api.post('/api/agents/hosted', json={'project': 'shop', 'text': 'Say hello'})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(api.get('/api/agents/hosted/nonexistent/conversation').status_code, 404)



class TaskStartTests(HostedCase):
    """Work on this in Cursor (ADR 0279): a session started from a Task."""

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
        self.assertTrue(first.startswith(f"Work on {task['id']} from Imprint's Board: Fix the tax rounding\n"))
        self.assertIn('Acceptance criteria:\n- Totals round half up\n- The tests pass', first)
        self.assertIn(f'task_edit(action="claim", task="{task["id"]}", workspace="default")', first)
        self.assertIn('imprint-tasks skill', first)
        self.assertTrue(first.endswith('\n\nMind the old invoices'))
        started = next(m for m in self.received() if 'argv' in m)
        self.assertEqual(started['cwd'], str(self.project_dir))
        kept = json.loads((self.data / 'hosted' / f'{session.id}.json').read_text(encoding='utf-8'))
        self.assertEqual(kept['task'], view['task'])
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

    def test_the_persons_task_is_handed_over_and_given_back_when_the_session_does_not_start(self):
        from imprint import tasks
        from imprint.hosted import from_task
        mine = self.task('Mine', assignees=['user', 'codex'])
        with patch.object(sessions.Session, 'launch', side_effect=OSError('no such program')):
            with self.assertRaises(OSError):
                from_task.start(mine['id'])
        self.assertEqual(sorted(tasks.get(mine['id'])['assignees']), ['codex', 'user'])
        view = from_task.start(mine['id'])
        self.assertEqual(tasks.get(mine['id'])['assignees'], ['codex'])
        self.wait_state(hosted.get(view['id']), 'waiting')
        # A full device refuses before the person is taken off it.
        os.environ['IMPRINT_AGENTS_HOSTED_MAX'] = '1'
        other = self.task('Also mine', assignees=['user'])
        with self.assertRaises(hosted.Full):
            from_task.start(other['id'])
        self.assertEqual(tasks.get(other['id'])['assignees'], ['user'])

    def test_the_api_starts_a_session_on_a_task_and_says_why_it_will_not(self):
        from fastapi.testclient import TestClient
        from imprint import tasks
        from imprint.api import app
        api = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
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
        self.assertIn('imprint workspace map elsewhere', entry['reason'])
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
