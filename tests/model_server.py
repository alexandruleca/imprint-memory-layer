"""A small OpenAI-style model server for tests: what it was asked, and what it answers."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ModelServer:
    """``with ModelServer(key=...) as server``: ``server.url`` ends in /v1.
    ``requests`` holds (path, key, body) of every request. ``replies`` are the
    texts it streams, the last one again once they ran out; a dict is a tool
    call ``{"name", "args"}`` and an int an error status. ``delay`` holds a
    reply's first byte back, ``pause`` each later chunk, and ``cut_after`` drops
    the connection after that many chunks; ``trouble_from`` spares the replies
    before that one. ``thoughts`` is how often it reasons before its answer,
    ``stall_after`` the chunks after which it goes silent with the connection
    open, and ``retry_after`` the seconds an error status asks to wait."""

    def __init__(self, key='', replies=('Hello.',), models=None, delay=0.0, refuse=None, cut_after=None,
                 pause=0.0, trouble_from=0, thoughts=1, stall_after=None, retry_after=None):
        self.thoughts, self.stall_after, self.retry_after = thoughts, stall_after, retry_after
        self.left = threading.Event()
        self.pause, self.trouble_from = pause, trouble_from
        self.key, self.replies, self.delay, self.refuse, self.cut_after = key, list(replies), delay, refuse, cut_after
        self.models = models if models is not None else [{'id': 'big', 'max_model_len': 65536}]
        self.requests, self.headers, self.asked = [], [], 0
        self.redirect = ''  # where every request is sent on to

    @property
    def chats(self):
        return [body for path, _, body in self.requests if path.endswith('/chat/completions')]

    def __enter__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, value):
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                if status >= 400 and outer.retry_after is not None:
                    self.send_header('Retry-After', str(outer.retry_after))
                self.end_headers()
                self.wfile.write(data)

            def allowed(self, body):
                key = (self.headers.get('x-api-key') or self.headers.get('Authorization') or '').removeprefix('Bearer ')
                outer.requests.append((self.path, key, body))
                outer.headers.append({name.lower(): value for name, value in self.headers.items()})
                if outer.redirect:
                    self.send_response(307)
                    self.send_header('Location', outer.redirect + self.path.removeprefix('/v1'))
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return False
                if outer.key and key != outer.key:
                    self.reply(401, {'error': {'message': 'bad key'}})
                    return False
                return True

            def do_GET(self):
                if self.allowed(None):
                    self.reply(200, {'data': outer.models}) if self.path == '/v1/models' else self.reply(404, {})

            def handle_one_request(self):
                try:
                    super().handle_one_request()
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True  # whoever asked has left

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if not self.allowed(body):
                    return
                if outer.refuse and (said := outer.refuse(body)):
                    return self.reply(400, {'error': {'message': said}})
                answer = outer.replies[min(outer.asked, len(outer.replies) - 1)]
                trouble = outer.asked >= outer.trouble_from
                cut_after = outer.cut_after if trouble else None
                outer.asked += 1
                time.sleep(outer.delay if trouble else 0)
                if isinstance(answer, int):
                    return self.reply(answer, {'error': {'message': 'no'}})
                if not body.get('stream'):
                    return self.reply(200, {'id': 'a', 'object': 'chat.completion', 'created': 0, 'model': body['model'],
                                            'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': answer}}]})
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                if cut_after is not None:
                    self.send_header('Content-Length', '1000000')  # promised, never sent
                self.end_headers()
                if isinstance(answer, dict):
                    deltas = [{'tool_calls': [{'index': 0, 'id': 'call-1', 'type': 'function', 'function': {
                        'name': answer['name'], 'arguments': json.dumps(answer['args'])}}]}]
                else:
                    deltas = [*[{'reasoning_content': 'Let me think.'}] * outer.thoughts, *({'content': word} for word in re.findall(r'\S+\s*', answer))]
                for number, delta in enumerate(deltas[:cut_after]):
                    if number == outer.stall_after:
                        outer.left.wait(20)
                        return
                    chunk = {'id': 'a', 'object': 'chat.completion.chunk', 'created': 0, 'model': body['model'],
                             'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]}
                    self.wfile.write(f'data: {json.dumps(chunk)}\n\n'.encode())
                    self.wfile.flush()
                    time.sleep(outer.pause)
                if cut_after is None:
                    self.wfile.write(b'data: [DONE]\n\n')

        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.http.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.http.server_port}/v1'
        self.thread = threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.left.set()
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(5)
