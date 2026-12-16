"""A client that gave up on server/discover while the server started still gets in."""

import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = textwrap.dedent('''
    from fastmcp import FastMCP
    from imprint.stdio_opening import accept_late_handshake
    mcp = FastMCP('probe-test', instructions='Read me.')

    @mcp.tool
    def ping(text: str) -> str:
        return 'pong ' + text

    accept_late_handshake(mcp._mcp_server)
    mcp.run(transport='stdio', show_banner=False)
''')
MODERN = {'io.modelcontextprotocol/protocolVersion': '2026-07-28',
          'io.modelcontextprotocol/clientInfo': {'name': 'probe', 'version': '1'},
          'io.modelcontextprotocol/clientCapabilities': {}}
CALL = {'name': 'ping', 'arguments': {'text': 'x'}}


def discover(number):
    return {'jsonrpc': '2.0', 'id': number, 'method': 'server/discover', 'params': {'_meta': MODERN}}


def initialize(number):
    return {'jsonrpc': '2.0', 'id': number, 'method': 'initialize', 'params': {
        'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'probe', 'version': '1'}}}


INITIALIZED = {'jsonrpc': '2.0', 'method': 'notifications/initialized'}


class StdioOpeningTests(unittest.TestCase):
    def setUp(self):
        self.server = subprocess.Popen(
            [sys.executable, '-c', SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, 'PYTHONPATH': str(ROOT)}, text=True, encoding='utf-8')
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.stdin.close()
        self.server.stdout.close()
        self.server.kill()
        self.server.wait(30)

    def send(self, *messages):
        for message in messages:
            self.server.stdin.write(json.dumps(message) + '\n')
        self.server.stdin.flush()

    def answer(self, number):
        for line in self.server.stdout:
            message = json.loads(line)
            if message.get('id') == number:
                return message
        self.fail(f'the server ended without an answer to {number}')

    def legacy_call(self, number):
        self.send(INITIALIZED, {'jsonrpc': '2.0', 'id': number, 'method': 'tools/call', 'params': CALL})
        return self.answer(number)['result']['content'][0]['text']

    def test_a_handshake_after_an_abandoned_probe_is_accepted(self):
        # Both wait in the pipe before the server reads, as after a slow start.
        self.send(discover(1), {'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 1}},
                  initialize(2))
        result = self.answer(2)['result']
        self.assertEqual(result['protocolVersion'], '2025-06-18')
        self.assertEqual(result['instructions'], 'Read me.')
        self.assertEqual(self.legacy_call(3), 'pong x')

    def test_a_handshake_after_an_answered_probe_is_accepted(self):
        self.send(discover(1))
        self.assertIn('result', self.answer(1))
        self.send(initialize(2))
        self.assertIn('result', self.answer(2))
        self.assertEqual(self.legacy_call(3), 'pong x')

    def test_a_plain_handshake_is_unchanged(self):
        self.send(initialize(1))
        self.assertIn('result', self.answer(1))
        self.assertEqual(self.legacy_call(2), 'pong x')

    def test_a_client_that_took_the_answer_stays_on_the_new_protocol(self):
        self.send(discover(1))
        self.assertIn('result', self.answer(1))
        self.send({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {**CALL, '_meta': MODERN}})
        self.assertEqual(self.answer(2)['result']['content'][0]['text'], 'pong x')
        self.send(initialize(3))
        self.assertIn('error', self.answer(3))  # the connection had settled

    def test_the_server_ends_with_its_client(self):
        self.send(discover(1), initialize(2))
        self.answer(2)
        self.server.stdin.close()
        self.assertEqual(self.server.wait(30), 0)


if __name__ == '__main__':
    unittest.main()
