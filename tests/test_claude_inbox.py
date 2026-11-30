"""Claude Code's cross-session inbox (ADR 0245): the session's own Imprint
server writes the person's message there, an auth line first, natively, to
a named pipe on Windows or relayed through the WSL distribution; the token
never leaves the process's environment."""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import mock_open, patch

from imprint import claude_inbox

TOKEN = 'tok-' + 'x' * 28


def parsed(data: bytes) -> list[dict]:
    return [json.loads(line) for line in data.decode('utf-8').splitlines() if line]


class AddressTests(unittest.TestCase):
    def test_the_inbox_is_the_sessions_own_from_its_environment(self):
        with patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_SOCKET': '', 'CLAUDE_CODE_MESSAGING_TOKEN': ''}):
            self.assertIsNone(claude_inbox.address())
        with patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_SOCKET': 'uds:/run/user/1000/cc-socks/42.sock',
                                     'CLAUDE_CODE_MESSAGING_TOKEN': TOKEN}), patch.object(sys, 'platform', 'linux'):
            self.assertEqual(claude_inbox.address(), {'socket': '/run/user/1000/cc-socks/42.sock', 'token': TOKEN, 'relay': None})

    def test_a_windows_server_reaches_a_wsl_socket_only_through_its_distribution(self):
        env = {'CLAUDE_CODE_MESSAGING_SOCKET': '/run/user/1000/cc-socks/42.sock', 'CLAUDE_CODE_MESSAGING_TOKEN': TOKEN}
        with patch.object(sys, 'platform', 'win32'):
            with patch.dict(os.environ, {**env, 'IMPRINT_WSL_DISTRO': ''}):
                self.assertIsNone(claude_inbox.address())
            with patch.dict(os.environ, {**env, 'IMPRINT_WSL_DISTRO': 'Ubuntu-26.04'}):
                self.assertEqual(claude_inbox.address()['relay'], 'Ubuntu-26.04')
            with patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_SOCKET': r'\\.\pipe\claude-42', 'IMPRINT_WSL_DISTRO': ''}):
                self.assertEqual(claude_inbox.address()['relay'], None)


class LineTests(unittest.TestCase):
    def test_an_auth_line_then_the_message_line_prefixed_for_the_agent(self):
        auth, message = parsed(claude_inbox.lines('Use the new tax table', {'socket': '/s.sock', 'token': TOKEN}))
        self.assertEqual(auth, {'type': 'auth', 'token': TOKEN})
        self.assertEqual((message['msgV'], message['type'], message['priority'], message['from']), (1, 'user', 'next', 'uds:/s.sock'))
        self.assertEqual(message['message'], {'role': 'user', 'content': f'{claude_inbox.PREFIX}\nUse the new tax table'})
        self.assertRegex(message['msg_id'], r'^[0-9a-f-]{36}$')
        [only] = parsed(claude_inbox.lines('Hi', {'socket': '/s.sock', 'token': None}))
        self.assertEqual(only['type'], 'user')


@unittest.skipIf(sys.platform == 'win32', 'a Unix socket')
class NativeSendTests(unittest.TestCase):
    def test_the_message_is_written_to_the_sessions_socket(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'inbox.sock')
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(path)
            server.listen(1)
            received = []

            def accept():
                connection, _ = server.accept()
                with connection:
                    chunks = []
                    while chunk := connection.recv(4096):
                        chunks.append(chunk)
                    received.append(b''.join(chunks))
            thread = threading.Thread(target=accept)
            thread.start()
            claude_inbox.send('Run the linter too', {'socket': path, 'token': TOKEN, 'relay': None})
            thread.join(5)
            server.close()
            auth, message = parsed(received[0])
            self.assertEqual((auth['token'], message['message']['content'].splitlines()[-1]), (TOKEN, 'Run the linter too'))
            with self.assertRaises(OSError):
                claude_inbox.send('Nobody listens', {'socket': path, 'token': None, 'relay': None})


class RelayAndPipeTests(unittest.TestCase):
    def test_a_wsl_session_is_reached_through_its_distribution_with_the_token_on_stdin_only(self):
        with patch.object(claude_inbox.subprocess, 'run') as run:
            run.return_value.returncode = 0
            claude_inbox.send('Pause after this step', {'socket': '/run/x.sock', 'token': TOKEN, 'relay': 'Ubuntu-26.04'})
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ['wsl.exe', '-d', 'Ubuntu-26.04', '-e', 'python3'])
        self.assertEqual(command[-1], '/run/x.sock')
        self.assertNotIn(TOKEN, ' '.join(command))
        self.assertEqual(parsed(run.call_args.kwargs['input'])[0]['token'], TOKEN)
        with patch.object(claude_inbox.subprocess, 'run') as run:
            run.return_value.returncode = 1
            run.return_value.stderr = b'ConnectionRefusedError: [Errno 111] Connection refused'
            with self.assertRaisesRegex(OSError, 'relay through Ubuntu-26.04 failed: ConnectionRefusedError'):
                claude_inbox.send('x', {'socket': '/run/x.sock', 'token': TOKEN, 'relay': 'Ubuntu-26.04'})

    def test_a_native_windows_session_gets_its_auth_line_through_the_named_pipe(self):
        opened = mock_open()
        with patch('builtins.open', opened):
            claude_inbox.send('Hello', {'socket': r'\\.\pipe\claude-42', 'token': TOKEN, 'relay': None})
        opened.assert_called_once_with(r'\\.\pipe\claude-42', 'wb', buffering=0)
        auth, message = parsed(opened().write.call_args.args[0])
        self.assertEqual((auth['type'], auth['token'], message['type']), ('auth', TOKEN, 'user'))

    def test_no_inbox_is_an_error_the_caller_falls_back_from(self):
        with patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_SOCKET': ''}):
            with self.assertRaises(OSError):
                claude_inbox.send('x')


if __name__ == '__main__':
    unittest.main()
