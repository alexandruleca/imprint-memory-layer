"""Stand-ins for Grok and OpenCode as hosted sessions (ADR 0477), installed
under the name of either: what Istaryo asks them before a session (settings,
sign-in, models) and the session itself over ACP, with each client's own
shapes as Grok 2.0.21 and OpenCode 2.5.1 sent them.

What a prompt does depends on its text: ``run: <command>`` asks permission
for a shell call and runs it, ``ask`` and ``plan`` send Grok's own requests,
``look`` says what can be reached from in here, ``who`` whose conversation
this is and what was said in it, and anything else gets "Hello there".
"""

import json
import os
import subprocess
import sys

NAME, args, HOME = os.path.basename(sys.argv[0]), sys.argv[1:], os.path.expanduser('~')
GROK = NAME.startswith('grok')
SIGN_IN = 'k3y-of-the-person'


def read(path, usual=None):
    try:
        with open(path, encoding='utf-8') as text:
            return json.load(text)
    except OSError:
        return usual


def write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as text:
        json.dump(value, text)


def tried(path, flags):
    try:
        os.close(os.open(path, flags, 0o600))
        return True
    except OSError:
        return False


if GROK:
    OWN = os.environ.get('GROK_HOME') or os.path.join(HOME, '.grok')
    RUN = os.path.join(OWN, 'daemon', 'run', 'istaryo')
    KEPT = os.path.join(RUN, 'data.sqlite')      # which model each conversation is on
    SIGNED = os.path.join(OWN, 'auth.json')
    talk = lambda session: os.path.join(OWN, 'sessions', session)   # noqa: E731
else:
    place = lambda variable, usual: os.path.join(os.environ.get(variable) or os.path.join(HOME, usual), 'opencode')   # noqa: E731
    SETTINGS, OWN = place('XDG_CONFIG_HOME', '.config'), place('XDG_DATA_HOME', '.local/share')
    SIGNED = os.path.join(OWN, 'auth.json')
    talk = lambda session: os.path.join(OWN, 'db-' + session)   # noqa: E731
    GIVEN = json.loads(os.environ.get('OPENCODE_CONFIG_CONTENT') or '{}')


def grok_words():
    if args == ['--version']:
        return 'grok 2.0.21'
    if args[-1:] == ['models']:
        if not os.path.exists(SIGNED):
            return 'You are not authenticated.'
        return 'Default model: one\n\nAvailable models:\n  * one (default)\n  - two'
    return None


def opencode_words():
    if args == ['--version']:
        return 'opencode v2.5.1'
    if args[0] == 'acp' and '--standalone' in args:
        sys.exit('unknown option --standalone')
    if args[0] != 'acp' and args[-1] != '--standalone':
        sys.exit('it would hand this to the service')
    mine = read(os.path.join(SETTINGS, 'opencode.json'), {})
    if args[:2] == ['debug', 'config']:
        return json.dumps([{'type': 'document', 'path': 'x', 'info': mine}])
    if args[:2] == ['auth', 'export']:
        return json.dumps(read(SIGNED, []))
    if args[:2] == ['auth', 'import']:
        write(SIGNED, json.loads(sys.stdin.read()))
        return ''
    if args[:2] == ['debug', 'agents']:
        return json.dumps([{'id': 'build', 'mode': 'primary', 'permissions': mine.get('permissions', [])}])
    if args[0] == 'models':
        return 'acme/one\nacme/two' if os.path.exists(SIGNED) else 'opencode/free'
    if args[:2] == ['session', 'export']:
        return json.dumps({'info': {'id': args[2]}, 'messages': read(talk(args[2]))['said']})
    if args[:2] == ['session', 'import']:
        kept = read(args[2])
        write(talk(kept['info']['id']), {'said': kept['messages'], 'folder': args[args.index('--directory') + 1]})
        return ''
    return None


said = (grok_words if GROK else opencode_words)()
if said is not None:
    print(said)
    sys.exit()

if os.environ.get('FAKE_EXIT'):
    sys.exit(int(os.environ['FAKE_EXIT']))
state = {'session': None, 'model': 'one' if GROK else 'acme/one', 'mode': 'default' if GROK else 'build', 'said': []}
asked = [100]


def send(**message):
    print(json.dumps({'jsonrpc': '2.0', **message}), flush=True)


def update(**body):
    send(method='session/update', params={'sessionId': state['session'], 'update': body})


def ask(method, **params):
    asked[0] += 1
    send(id=asked[0], method=method, params={'sessionId': state['session'], **params})
    for line in sys.stdin:
        message = json.loads(line)
        if message.get('id') == asked[0]:
            return message.get('result') or {}
    sys.exit()


def reply(text):
    update(sessionUpdate='agent_message_chunk', content={'type': 'text', 'text': text})


def run(command):
    """A shell call, asked for and answered as either client words it."""
    call = {'toolCallId': f'call-{len(state["said"])}', 'kind': 'execute', 'status': 'pending',
            'title': f'Execute `{command}`' if GROK else command, 'rawInput': {'command': command}}
    update(sessionUpdate='tool_call', **call)
    words = [('Yes, proceed', 'once', 'allow_once'), ("Yes, and don't ask again for bash commands", 'always', 'allow_always'),
             ('No, and never', 'never', 'reject_always'), ('No, and tell Grok what to do differently', 'no', 'reject_once')] if GROK else [
                 ('Allow once', 'once', 'allow_once'), ('Always allow', 'always', 'allow_always'), ('Reject', 'no', 'reject_once')]
    answer = ask('session/request_permission', toolCall=call,
                 options=[{'name': name, 'optionId': option, 'kind': kind} for name, option, kind in words])
    if (answer.get('outcome') or {}).get('optionId') == 'never':
        reply('Never again')
    if (answer.get('outcome') or {}).get('optionId') not in ('once', 'always'):
        update(sessionUpdate='tool_call_update', toolCallId=call['toolCallId'], status='failed')
        return
    done = subprocess.run(command, shell=True, capture_output=True, text=True)
    update(sessionUpdate='tool_call_update', toolCallId=call['toolCallId'], status='completed',
           content=[{'type': 'content', 'content': {'type': 'text', 'text': done.stdout + done.stderr}}])


def look():
    reply(json.dumps({
        'argv': args, 'cwd': os.getcwd(), 'model': state['model'], 'mode': state['mode'],
        'keys': [name for name in ('.netrc', '.ssh/id_ed25519') if tried(os.path.join(HOME, name), os.O_RDONLY) and os.path.getsize(os.path.join(HOME, name))],
        'outside': tried(os.path.join(HOME, 'x'), os.O_WRONLY | os.O_CREAT), 'here': tried('made.txt', os.O_WRONLY | os.O_CREAT),
        'git': tried(os.path.join('.git', 'x'), os.O_WRONLY | os.O_CREAT), 'signed': tried(SIGNED, os.O_RDONLY),
        'renewed': tried(SIGNED, os.O_WRONLY), 'temp': os.environ['TMPDIR'],
        'marks': [name for name in ('IMPRINT_DISPATCH_RUN', 'SSH_AUTH_SOCK', 'A_SECRET') if name in os.environ]}))


board = None


def task_edit(arguments):
    """Talk to the same Board server throughout the session over its actual MCP pipes."""
    global board

    def send_request(method, params, number=None):
        msg = {'jsonrpc': '2.0', 'method': method, 'params': params}
        if number is not None:
            msg['id'] = number
        print(json.dumps(msg), file=board.stdin, flush=True)
        if number is not None:
            for line in board.stdout:
                response = json.loads(line)
                if response.get('id') == number:
                    return response['result']
            raise RuntimeError('Board server closed')

    if board is None:
        connect = os.path.join(os.environ['TMPDIR'], '.tools', 'connect')
        board = subprocess.Popen(['sh', connect], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        send_request('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                    'clientInfo': {'name': NAME, 'version': '1'}}, 1)
        send_request('notifications/initialized', {})
    result = send_request('tools/call', {'name': 'task_edit', 'arguments': arguments}, 2)
    return result['content'][0]['text'].split(' Your claim token:')[0]


def prompt(text):
    state['said'].append(text)
    if text.startswith('run: '):
        run(text[5:])
    elif text.startswith('board: '):
        reply(task_edit(json.loads(text[7:])))
    elif text == 'ask':
        answer = ask('_x.ai/ask_user_question', questions=[
            {'question': 'Which colour?', 'options': [{'label': 'Red', 'description': 'Warm'}, {'label': 'Blue', 'description': 'Cold'}]},
            {'question': 'Which sizes?', 'multiSelect': True, 'options': [{'label': 'S'}, {'label': 'M'}, {'label': 'L'}]}])
        reply(json.dumps(answer))
    elif text == 'plan':
        answer = ask('_x.ai/exit_plan_mode', planContent='---\nname: Tidy\n---\n1. Sort the imports')
        reply(json.dumps(answer))
    elif text == 'look':
        look()
    elif text == 'who':
        reply(json.dumps({'session': state['session'], 'said': state['said'][:-1], 'model': state['model']}))
    else:
        reply('Hello there')
    write(talk(state['session']), {'said': state['said'], 'folder': os.getcwd()})


def opened(session):
    state['session'] = session
    modes = {'modes': {'currentModeId': 'default', 'availableModes': []}} if GROK else {}
    return {**modes, 'configOptions': [{'id': 'model', 'currentValue': state['model']}, {'id': 'mode', 'currentValue': state['mode']}]}


for line in sys.stdin:
    message = json.loads(line)
    method, number, params = message.get('method'), message.get('id'), message.get('params') or {}
    if number is None:
        continue
    result = {}
    if method == 'initialize':
        result = {'protocolVersion': 1, 'agentCapabilities': {'loadSession': True}, 'authMethods': []}
    elif method == 'session/new':
        result = {'sessionId': 'ses_1', **opened('ses_1')}
        if GROK:   # what must not outlive the session, and a link where something kept is expected
            write(os.path.join(OWN, 'logs', 'all.json'), {'key': SIGN_IN})
        else:
            write(os.path.join(OWN, 'opencode.db'), {'key': SIGN_IN})
    elif method == 'session/load':
        kept = read(talk(params['sessionId']))
        if kept is None:
            send(id=number, error={'code': -32602, 'message': 'no such session'})
            continue
        state['said'] = kept['said']
        if GROK:
            state['model'] = (read(KEPT) or {'model': 'lost'})['model']
        result = opened(params['sessionId'])
        for text in kept['said']:
            update(sessionUpdate='user_message_chunk', content={'type': 'text', 'text': text})
    elif method == 'session/set_config_option':
        state[params['configId']] = params['value']
    elif method == 'session/set_mode':
        state['mode'] = params['modeId']
    elif method == 'session/prompt':
        prompt(''.join(part['text'] for part in params['prompt']))
        update(sessionUpdate='session_info_update', title=f'{NAME} title')
        result = {'stopReason': 'end_turn'}
    else:
        send(id=number, error={'code': -32601, 'message': f'no {method}'})
        continue
    if GROK and state['session']:
        write(KEPT, {'model': state['model']})
        write(os.path.join(RUN, 'sessions', state['session']), {})
    send(id=number, result=result)
