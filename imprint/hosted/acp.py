"""The client side of the Agent Client Protocol: JSON-RPC 2.0 over a
process's standard input and output, one JSON object per line (ADR 0278).

Imprint is the client and the hosted agent the server: Imprint sends
``initialize``, ``session/new``, ``session/prompt`` and the ``session/cancel``
notification; the agent streams ``session/update`` notifications and asks
the client, with requests of its own, for what it may not decide alone
(``session/request_permission``). A reader thread takes each line as it
comes: a response settles the request it answers, a notification and a
request from the agent go to the session's handlers, which answer requests
later through :meth:`Connection.respond`. Nothing here waits on the reader,
so a handler may send while it runs.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import Future
from typing import IO, Callable

PROTOCOL_VERSION = 1
CLIENT_VERSION = '1'          # Imprint's ACP client, as clientInfo names it
# JSON-RPC's code for a method the receiver does not implement.
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602      # and for a request the client cannot show, such as an elicitation form it cannot render
LINE_BYTES = 64 * 1024 * 1024   # a longer line ends the connection rather than memory


class AcpError(RuntimeError):
    """An error the agent answered a request with, or the end of the connection."""

    def __init__(self, message: str, code: int | None = None, data=None):
        super().__init__(message)
        self.code, self.data = code, data


class Closed(AcpError):
    """The agent's output ended before it answered."""


class Connection:
    """One agent process's ACP connection. ``on_notification(method, params)``
    and ``on_request(id, method, params)`` run on the reader thread;
    ``on_closed()`` once, when the agent's output ends."""

    def __init__(self, stdin: IO[bytes], stdout: IO[bytes], *, on_notification: Callable[[str, dict], None],
                 on_request: Callable[[object, str, dict], None], on_closed: Callable[[], None] = lambda: None):
        self._in, self._out = stdin, stdout
        self._on_notification, self._on_request, self._on_closed = on_notification, on_request, on_closed
        self._pending: dict[int, Future] = {}
        self._next = 1
        self._lock = threading.Lock()        # the pending requests and their numbers
        self._write = threading.Lock()       # one line at a time on the agent's input
        self._closed = False
        self._reader = threading.Thread(target=self._read, name='acp-reader', daemon=True)

    def start(self) -> None:
        self._reader.start()

    @property
    def closed(self) -> bool:
        return self._closed

    # ── Sending ───────────────────────────────────────────────────────

    def _send(self, message: dict) -> None:
        line = (json.dumps(message, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        with self._write:
            if self._closed:
                raise Closed('The agent has ended')
            try:
                self._in.write(line)
                self._in.flush()
            except (OSError, ValueError) as error:
                raise Closed(f'The agent has ended: {error}') from None

    def call(self, method: str, params: dict | None = None) -> Future:
        """Send a request; its Future holds the result, or AcpError."""
        future: Future = Future()
        with self._lock:
            number = self._next
            self._next += 1
            if self._closed:
                future.set_exception(Closed('The agent has ended'))
                return future
            self._pending[number] = future
        try:
            self._send({'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params or {}})
        except AcpError as error:
            with self._lock:
                self._pending.pop(number, None)
            if not future.done():
                future.set_exception(error)
        return future

    def request(self, method: str, params: dict | None = None, timeout: float | None = None):
        """Send a request and wait for its result; AcpError when the agent
        answers with an error, TimeoutError past ``timeout``. Never call it
        from a handler: the reader that would settle it is busy running it."""
        return self.call(method, params).result(timeout)

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({'jsonrpc': '2.0', 'method': method, 'params': params or {}})

    def respond(self, request_id, result=None, *, error: tuple[int, str] | None = None) -> None:
        """Answer a request the agent sent: its result, or ``error`` (code, message)."""
        message = {'jsonrpc': '2.0', 'id': request_id}
        if error is not None:
            message['error'] = {'code': error[0], 'message': error[1]}
        else:
            message['result'] = result
        try:
            self._send(message)
        except Closed:
            pass  # it ended meanwhile: nobody waits for the answer

    # ── Reading ───────────────────────────────────────────────────────

    def _read(self) -> None:
        try:
            while True:
                line = self._out.readline(LINE_BYTES)
                if not line:
                    break
                if not line.endswith(b'\n') and len(line) >= LINE_BYTES:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # not protocol: a stray line on its output
                if isinstance(message, dict):
                    self._dispatch(message)
        except (OSError, ValueError):
            pass
        finally:
            self._close()

    def _dispatch(self, message: dict) -> None:
        method = message.get('method')
        params = message.get('params') if isinstance(message.get('params'), dict) else {}
        if isinstance(method, str):
            if 'id' in message:
                try:
                    self._on_request(message['id'], method, params)
                except Exception as error:  # noqa: BLE001 - an answer, never a dead reader
                    self.respond(message['id'], error=(-32603, f'Istaryo could not handle {method}: {error}'))
            else:
                try:
                    self._on_notification(method, params)
                except Exception:  # noqa: BLE001 - one bad update must not end the session
                    pass
            return
        number = message.get('id')
        with self._lock:
            future = self._pending.pop(number, None) if isinstance(number, int) else None
        if future is None or future.done():
            return
        if isinstance(message.get('error'), dict):
            error = message['error']
            future.set_exception(AcpError(str(error.get('message') or 'The agent refused the request'),
                                          error.get('code'), error.get('data')))
        else:
            future.set_result(message.get('result'))

    def _close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            pending, self._pending = list(self._pending.values()), {}
        for future in pending:
            if not future.done():
                future.set_exception(Closed('The agent ended before it answered'))
        try:
            self._on_closed()
        except Exception:  # noqa: BLE001 - the session records its own end
            pass
