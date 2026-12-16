"""Claude Code's cross-session inbox, to wake a session idle at its prompt (ADR 0245).

Each Claude Code session binds an inbox (a Unix socket, a named pipe on
native Windows) and passes its address and token to its children in
``CLAUDE_CODE_MESSAGING_SOCKET`` and ``CLAUDE_CODE_MESSAGING_TOKEN``. The
session's own Imprint MCP server is one of them, so it can write the
person's message there: one line of JSON after an auth line. An idle
session starts a turn on it. Claude Code tells the agent it came from
another session, not from its user.

The format is Claude Code's own (read from 2.1.332), not a published API:
anything that fails here leaves the message to the notice path (ADR 0240).
In WSL, Imprint's launcher passes both variables to the Windows server,
which cannot reach a WSL socket itself, and the send is relayed through the
distribution's ``python3``. The token lives only in this process's
environment: it is never written, logged or passed as an argument.
"""

from __future__ import annotations

import json
import os
import socket as sockets
import subprocess
import sys
import uuid

PREFIX = "From the user, via Istaryo's dashboard:"
TIMEOUT = 5.0
# Writes the bytes on stdin to the Unix socket named in argv[1]: the relay
# a Windows server runs inside the session's WSL distribution.
_RELAY = ("import socket,sys\n"
          "s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
          "s.settimeout(5)\n"
          "s.connect(sys.argv[1])\n"
          "s.sendall(sys.stdin.buffer.read())\n"
          "s.close()\n")


def address() -> dict | None:
    """Where this server's session takes inbox messages: ``{socket, token,
    relay}``, with ``relay`` the WSL distribution when the socket is on the
    other side of it; None when the client passed no inbox."""
    path = os.environ.get('CLAUDE_CODE_MESSAGING_SOCKET', '').strip()
    if not path:
        return None
    if path.startswith('uds:'):
        path = path[4:]
    relay = None
    if sys.platform == 'win32' and path.startswith('/'):
        relay = os.environ.get('IMPRINT_WSL_DISTRO') or None
        if relay is None:
            return None  # A Unix socket a Windows process cannot reach.
    return {'socket': path, 'token': os.environ.get('CLAUDE_CODE_MESSAGING_TOKEN') or None, 'relay': relay}


def lines(text: str, inbox: dict) -> bytes:
    """The auth line, when there is a token, then the message line."""
    out = []
    if inbox.get('token'):
        out.append(json.dumps({'type': 'auth', 'token': inbox['token']}))
    out.append(json.dumps({'msgV': 1, 'msg_id': str(uuid.uuid4()), 'type': 'user', 'priority': 'next',
                           'message': {'role': 'user', 'content': f'{PREFIX}\n{text}'},
                           'from': f"uds:{inbox['socket']}"}, ensure_ascii=False))
    return ('\n'.join(out) + '\n').encode('utf-8')


def send(text: str, inbox: dict | None = None) -> None:
    """Write ``text`` into the session's inbox; OSError when it cannot be
    written (no inbox, nothing listening, a relay that failed)."""
    inbox = inbox or address()
    if inbox is None:
        raise OSError('This session passed no inbox')
    data = lines(text, inbox)
    path = inbox['socket']
    if inbox.get('relay'):
        done = subprocess.run(['wsl.exe', '-d', inbox['relay'], '-e', 'python3', '-I', '-c', _RELAY, path], input=data,
                              capture_output=True, timeout=TIMEOUT * 3,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if done.returncode != 0:
            reason = done.stderr.decode('utf-8', 'replace').strip().splitlines()[-1:] or [f'exit {done.returncode}']
            raise OSError(f'The relay through {inbox["relay"]} failed: {reason[0][:200]}')
        return
    if sys.platform == 'win32' or path.startswith('\\\\.\\pipe\\'):
        with open(path, 'wb', buffering=0) as pipe:  # A named pipe opens like a file.
            pipe.write(data)
        return
    with sockets.socket(sockets.AF_UNIX, sockets.SOCK_STREAM) as connection:
        connection.settimeout(TIMEOUT)
        connection.connect(path)
        connection.sendall(data)
