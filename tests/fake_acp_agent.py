"""A fake ACP agent for the hosted-session tests (ADR 0278): newline-delimited
JSON-RPC on standard input and output, shaped like ``cursor-agent acp``.

What a prompt does depends on its text:

- ``run: <command>`` asks permission for a shell call (its id holds a
  newline, as Cursor's do), then runs it or not by the answer;
- ``ask`` asks ``cursor/ask_question`` with a single- and a multiple-choice
  question, shaped as Cursor 2026.11.22's ``ask-question-handler.ts`` sends
  it (no session id), and says what came back;
- ``wait`` streams a little and waits for ``session/cancel``;
- ``plan`` sends ``cursor/create_plan``, which Imprint does not implement, a
  ``cursor/ask_question`` with no question, and a fire-and-forget
  ``cursor/update_todos``;
- anything else is answered "Hello there".

Like Cursor it starts helpers of its own (a child in its process group and a
grandchild in a session of its own, as Cursor's worker-server and language
server), whose pids it writes to ``FAKE_ACP_PIDS``, and it does not exit when
its input closes. Every message it reads is appended to ``FAKE_ACP_LOG``.
``FAKE_ACP_EXIT`` makes it exit at once with that code.
"""

import json
import os
import subprocess
import sys
import threading
import time

LOG = os.environ.get('FAKE_ACP_LOG')
out_lock = threading.Lock()
answers: dict[int, dict] = {}
answered = threading.Condition()
cancelled = threading.Event()
next_id = [100]
calls = [0]


def log(entry):
    if LOG:
        with open(LOG, 'a', encoding='utf-8') as written:
            written.write(json.dumps(entry) + '\n')


def send(message):
    with out_lock:
        sys.stdout.write(json.dumps(message) + '\n')
        sys.stdout.flush()


def update(session, body):
    send({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': session, 'update': body}})


def ask(method, params, timeout=60.0):
    """A request to the client, and its answer (result or error)."""
    with answered:
        number = next_id[0]
        next_id[0] += 1
    send({'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params})
    with answered:
        answered.wait_for(lambda: number in answers, timeout)
        return answers.pop(number, {'error': {'message': 'no answer'}})


def prompt(request_id, params):
    session = params.get('sessionId')
    text = ''.join(b.get('text', '') for b in params.get('prompt') or [] if isinstance(b, dict))
    cancelled.clear()
    update(session, {'sessionUpdate': 'agent_thought_chunk', 'content': {'type': 'text', 'text': 'Thinking hard'}})
    if text.startswith('run: '):
        command = text[5:]
        reason = 'Shell allowlist is empty' if command == 'git status --short' else 'Not in allowlist: echo'
        calls[0] += 1
        call = f'call-{calls[0]}\nfc_1'   # one per call, as Cursor's
        update(session, {'sessionUpdate': 'tool_call', 'toolCallId': call, 'title': f'`{command}`', 'kind': 'execute',
                         'status': 'pending', 'rawInput': {'command': command}})
        update(session, {'sessionUpdate': 'tool_call_update', 'toolCallId': call, 'status': 'in_progress'})
        answer = ask('session/request_permission', {
            'sessionId': session,
            'toolCall': {'toolCallId': call, 'title': f'`{command}`', 'kind': 'execute', 'status': 'pending',
                         'content': [{'type': 'content', 'content': {'type': 'text', 'text': reason}}]},
            'options': [{'optionId': 'allow-once', 'name': 'Allow once', 'kind': 'allow_once'},
                        {'optionId': 'allow-always', 'name': 'Allow always', 'kind': 'allow_always'},
                        {'optionId': 'reject-once', 'name': 'Reject', 'kind': 'reject_once'}]})
        outcome = (answer.get('result') or {}).get('outcome') or {}
        if outcome.get('outcome') == 'cancelled':
            update(session, {'sessionUpdate': 'tool_call_update', 'toolCallId': call, 'status': 'completed'})
            send({'jsonrpc': '2.0', 'id': request_id, 'result': {'stopReason': 'cancelled'}})
            return
        if outcome.get('optionId') in ('allow-once', 'allow-always'):
            update(session, {'sessionUpdate': 'tool_call_update', 'toolCallId': call, 'status': 'completed',
                             'rawOutput': {'exitCode': 0, 'stdout': command.removeprefix('echo ') + '\n', 'stderr': ''}})
            said = 'Ran it.' if outcome['optionId'] == 'allow-once' else 'Ran it, and Shell(echo) is allowed from now on.'
        else:
            update(session, {'sessionUpdate': 'tool_call_update', 'toolCallId': call, 'status': 'completed'})
            said = 'It was rejected.'
        update(session, {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': said}})
    elif text == 'ask':
        call = 'call-ask\nfc_2'
        questions = [
            {'id': 'db', 'prompt': 'Which database?', 'allowMultiple': False,
             'options': [{'id': 'pg', 'label': 'Postgres'}, {'id': 'lite', 'label': 'SQLite'}]},
            {'id': 'extras', 'prompt': 'Which extras?', 'allowMultiple': True,
             'options': [{'id': 'redis', 'label': 'Redis'}, {'id': 'search', 'label': 'Search'}, {'id': 'queue', 'label': 'Queue'}]}]
        update(session, {'sessionUpdate': 'tool_call', 'toolCallId': call, 'title': 'Setup', 'kind': 'think',
                         'status': 'pending', 'rawInput': {'_toolName': 'askQuestion', 'title': 'Setup', 'questions': questions}})
        answer = ask('cursor/ask_question', {'toolCallId': call, 'title': 'Setup', 'questions': questions})
        log({'ask_answer': answer})
        update(session, {'sessionUpdate': 'tool_call_update', 'toolCallId': call, 'status': 'completed',
                         'rawOutput': (answer.get('result') or {}).get('outcome') or {}})
        outcome = (answer.get('result') or {}).get('outcome') or {}
        chosen = [o for a in outcome.get('answers') or [] for o in a.get('selectedOptionIds') or []]
        said = f"Chose {', '.join(chosen)}." if outcome.get('outcome') == 'answered' else f"Outcome: {outcome.get('outcome')}."
        update(session, {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': said}})
    elif text == 'elicit':
        # Claude Code's AskUserQuestion as claude-agent-acp sends it: a titled oneOf, an array of anyOf, and the
        # optional free-text "Other" companions.
        schema = {'type': 'object', 'properties': {
            'question_0': {'type': 'string', 'title': 'DB', 'description': 'Which database?',
                           'oneOf': [{'const': 'Postgres', 'title': 'Postgres', 'description': 'The usual'},
                                     {'const': 'SQLite', 'title': 'SQLite'}]},
            'question_0_custom': {'type': 'string', 'title': 'Other'},
            'question_1': {'type': 'array', 'title': 'Extras', 'description': 'Which extras?',
                           'items': {'anyOf': [{'const': 'Redis', 'title': 'Redis'}, {'const': 'Queue', 'title': 'Queue'}]}},
            'question_1_custom': {'type': 'string', 'title': 'Other'}}}
        answer = ask('elicitation/create', {'mode': 'form', 'sessionId': session, 'toolCallId': 'ask-1',
                                            'message': 'Please answer the following questions.', 'requestedSchema': schema})
        log({'elicit_answer': answer})
        result = answer.get('result') or {}
        update(session, {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': f"Action: {result.get('action')}."}})
    elif text == 'elicit-text':
        answer = ask('elicitation/create', {'mode': 'form', 'sessionId': session, 'message': 'Your API key?', 'requestedSchema': {
            'type': 'object', 'properties': {'key': {'type': 'string', 'title': 'Key'}}, 'required': ['key']}})
        log({'elicit_answer': answer})
    elif text == 'exit-plan':
        answer = ask('session/request_permission', {
            'sessionId': session,
            'toolCall': {'toolCallId': 'plan-1', 'title': 'Approve Plan', 'kind': 'switch_mode', 'status': 'pending',
                         'rawInput': {'plan': '1. Sort imports'}},
            'options': [{'optionId': 'exit-plan-auto', 'name': 'Yes, and use auto mode', 'kind': 'allow_always'},
                        {'optionId': 'exit-plan-bypass', 'name': 'Yes, and bypass permissions', 'kind': 'allow_always'},
                        {'optionId': 'exit-plan-default', 'name': 'Yes, manually approve edits', 'kind': 'allow_once'},
                        {'optionId': 'reject', 'name': 'No, keep planning', 'kind': 'reject_once'}]})
        log({'exit_plan_answer': answer})
    elif text.startswith('switch: '):
        update(session, {'sessionUpdate': 'current_mode_update', 'currentModeId': text[8:]})
        cancelled.wait(60)
    elif text == 'wait':
        update(session, {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': 'Working on it'}})
        cancelled.wait(60)
        send({'jsonrpc': '2.0', 'id': request_id, 'result': {'stopReason': 'cancelled' if cancelled.is_set() else 'end_turn'}})
        return
    elif text == 'plan':
        log({'plan_answer': ask('cursor/create_plan', {'toolCallId': 'p1', 'name': 'Tidy', 'overview': 'Tidy the code',
                                                       'plan': '1. Sort imports'})})
        log({'question_answer': ask('cursor/ask_question', {'toolCallId': 'q1', 'title': 'Which?', 'questions': []})})
        log({'todos_answer': ask('cursor/update_todos', {'toolCallId': 't1', 'todos': [], 'merge': False})})
    else:
        for piece in ('Hello', ' there'):
            update(session, {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': piece}})
    update(session, {'sessionUpdate': 'session_info_update', 'title': 'Fake title'})
    send({'jsonrpc': '2.0', 'id': request_id, 'result': {'stopReason': 'end_turn'}})


def handle(message):
    log(message)
    method, number = message.get('method'), message.get('id')
    params = message.get('params') or {}
    if method is None:  # an answer to one of our requests
        with answered:
            answers[number] = message
            answered.notify_all()
        return
    if method == 'initialize':
        send({'jsonrpc': '2.0', 'id': number, 'result': {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True},
                                                         'authMethods': []}})
    elif method == 'session/new':
        log({'cwd': params.get('cwd'), 'env_workspace': os.environ.get('IMPRINT_WORKSPACE'),
             'dispatch_run': os.environ.get('IMPRINT_DISPATCH_RUN'), 'argv': sys.argv[1:], 'pwd': os.getcwd()})
        send({'jsonrpc': '2.0', 'id': number, 'result': {
            'sessionId': 'fake-session', 'modes': {'currentModeId': 'agent', 'availableModes': []}}})
    elif method == 'session/load':
        # Replays the stored ACP session; Imprint keeps its own record, so we only reopen the id.
        log({'loaded': params.get('sessionId'), 'cwd': params.get('cwd'), 'pwd': os.getcwd()})
        sid = params.get('sessionId') or 'fake-session'
        update(sid, {'sessionUpdate': 'agent_message_chunk',
                     'content': {'type': 'text', 'text': 'Loaded prior conversation.'}})
        send({'jsonrpc': '2.0', 'id': number, 'result': {
            'sessionId': sid, 'modes': {'currentModeId': 'agent', 'availableModes': []}}})
    elif method == 'session/set_config_option':
        update(params.get('sessionId'), {'sessionUpdate': 'config_option_update', 'configOptions': [
            {'id': params.get('configId'), 'currentValue': params.get('value')}]})
        send({'jsonrpc': '2.0', 'id': number, 'result': {}})
    elif method == 'session/set_mode':
        update(params.get('sessionId'), {'sessionUpdate': 'current_mode_update', 'currentModeId': params.get('modeId')})
        send({'jsonrpc': '2.0', 'id': number, 'result': {}})
    elif method == 'session/prompt':
        threading.Thread(target=prompt, args=(number, params), daemon=True).start()
    elif method == 'session/cancel':
        cancelled.set()
    elif number is not None:
        send({'jsonrpc': '2.0', 'id': number, 'error': {'code': -32601, 'message': f'Method not found: {method}'}})


def main():
    if os.environ.get('FAKE_ACP_EXIT'):
        sys.stderr.write('fake agent: not signed in\n')
        sys.exit(int(os.environ['FAKE_ACP_EXIT']))
    helpers = [subprocess.Popen(['sleep', '300']),                            # in its group, as Cursor's worker-server
               subprocess.Popen(['sleep', '301'], start_new_session=True)]    # outside it, found by its marker
    if os.environ.get('FAKE_ACP_PIDS'):
        with open(os.environ['FAKE_ACP_PIDS'], 'w', encoding='utf-8') as pids:
            json.dump([os.getpid(), *(h.pid for h in helpers)], pids)
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        handle(message)
    while True:  # like Cursor, it outlives its input
        time.sleep(60)


if __name__ == '__main__':
    main()
