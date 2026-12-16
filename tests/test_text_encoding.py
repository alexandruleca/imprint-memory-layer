"""Text is UTF-8 wherever Imprint reads or writes it.

Without an encoding Python takes the system's: a Windows code page that has
no place for most of UTF-8. A file then comes back garbled or not at all, and
the output of another program is lost without a word, since the thread that
decodes it dies and its caller sees nothing.
"""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import cli_ingest_url, cli_summarize, config_schema, extractors, text_files
from imprint.dispatch import github

RUNTIME = Path(__file__).resolve().parents[1] / 'imprint'
OWN_ENCODING = 'getencoding' if sys.version_info >= (3, 11) else 'getpreferredencoding'
WORDS = 'Łukasz’s café – naïve “quotes” ✓ 東京'


def _constant(node):
    return node.value if isinstance(node, ast.Constant) else None


def without_encoding(tree: ast.AST) -> list[int]:
    """The lines of ``tree`` that read or write text without naming its encoding."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        given = {keyword.arg: keyword.value for keyword in node.keywords}
        method = isinstance(node.func, ast.Attribute)
        name = node.func.attr if method else getattr(node.func, 'id', '')
        owner = getattr(node.func.value, 'id', None) if method else None
        if any(_constant(given.get(key)) is True for key in ('text', 'universal_newlines')):
            if _constant(given.get('encoding')) != 'utf-8' or _constant(given.get('errors')) != 'replace':
                found.append(node.lineno)
            continue
        if 'encoding' in given:
            continue
        if name == 'read_text' and not node.args or name == 'write_text' and len(node.args) == 1:
            found.append(node.lineno)
        elif name in ('open', 'fdopen') and owner not in ('av', 'webbrowser') and (name, owner) != ('open', 'os'):
            # path.open(mode) takes the mode first; open(path, mode) and os.fdopen(descriptor, mode) second.
            own = method and owner not in ('io', 'os')
            at = 0 if own else 1
            mode = given.get('mode', node.args[at] if len(node.args) > at else None)
            text = mode is None or isinstance(_constant(mode), str) and 'b' not in _constant(mode)
            if own and mode is not None and not isinstance(_constant(mode), str):
                text = False  # an archive's entry or a cipher's frame, not a file's mode
            if text:
                found.append(node.lineno)
    return found


class TextEncodingTests(unittest.TestCase):
    def test_every_text_read_and_write_names_its_encoding(self):
        found = []
        for path in sorted(RUNTIME.rglob('*.py')):
            if 'node_modules' not in path.parts:
                tree = ast.parse(path.read_text(encoding='utf-8'))
                found += [f'{path.relative_to(RUNTIME.parent).as_posix()}:{line}' for line in without_encoding(tree)]
        self.assertEqual(found, [], "name the encoding: encoding='utf-8', with errors='replace' for another program's output")

    def test_the_check_finds_each_way_to_leave_it_out(self):
        left_out = ["open(path)", "open(path, 'a')", "open(path, mode='w')", "path.open()", "path.open('r')", "os.fdopen(fd, 'w')",
                    "path.read_text()", "path.write_text(words)", "subprocess.run(command, text=True)",
                    "subprocess.Popen(command, universal_newlines=True)",
                    "subprocess.check_output(command, text=True, errors='replace')",
                    "subprocess.run(command, text=True, encoding='utf-8')",
                    "subprocess.run(command, text=True, encoding='cp1252', errors='replace')"]
        for code in left_out:
            self.assertEqual(without_encoding(ast.parse(code)), [1], code)
        for code in ["open(path, 'rb')", "open(path, encoding='utf-8')", "path.open('wb')", "os.open(path, os.O_RDONLY)", "archive.open(entry)",
                     "path.read_text('utf-8')", "path.write_text(words, encoding='utf-8')", "subprocess.run(command)",
                     "subprocess.run(command, text=True, encoding='utf-8', errors='replace')"]:
            self.assertEqual(without_encoding(ast.parse(code)), [], code)

    def test_what_github_answers_keeps_every_character(self):
        real = subprocess.run
        answer = [sys.executable, '-c', 'import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())']
        with patch.object(github.subprocess, 'run', side_effect=lambda command, **options: real(answer, **options)):
            self.assertEqual(github._run(('api', 'graphql'), WORDS, 30), WORDS)

    def test_a_text_file_is_read_as_utf_8_and_an_old_ones_in_the_systems_own_encoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'note.txt'
            path.write_bytes(WORDS.encode('utf-8'))
            self.assertEqual(extractors.read_text(str(path)), WORDS)
            path.write_bytes('café'.encode('cp1252'))
            with patch.object(text_files.locale, OWN_ENCODING, return_value='cp1252'):
                self.assertEqual(extractors.read_text(str(path)), 'café')

    def test_settings_and_url_lists_saved_in_the_systems_own_encoding_are_read(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'IMPRINT_DATA_DIR': folder}), \
                patch.object(text_files.locale, OWN_ENCODING, return_value='cp1252'):
            Path(folder, 'config.json').write_bytes('{"model": {"name": "café"}}'.encode('cp1252'))
            self.assertEqual(config_schema.read_config(), {'model': {'name': 'café'}})
            Path(folder, 'config.json').write_text('{}', encoding='utf-16')  # as Windows PowerShell's > writes it
            self.assertEqual(config_schema.read_config(), {})
            urls = Path(folder, 'urls.txt')
            urls.write_bytes('# café\nhttps://example.com/a\n'.encode('cp1252'))
            self.assertEqual(cli_ingest_url._parse_args(['--from-file', str(urls)])[0], ['https://example.com/a'])

    def test_cursors_conversations_are_read_though_their_turns_end_in_a_record_like_codexs(self):
        records = [{'role': 'user', 'message': {'content': [{'type': 'text', 'text': WORDS}]}},
                   {'role': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Done.'}]}}, {'type': 'turn_ended', 'status': 'completed'}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'session.jsonl'
            for order in (records, records[::-1]):
                path.write_text('\n'.join(json.dumps(record, ensure_ascii=False) for record in order), encoding='utf-8')
                text = cli_summarize._extract_transcript_text(path, 1000)
                self.assertIn(f'USER:\n{WORDS}', text)
                self.assertIn('ASSISTANT:\nDone.', text)

    def test_a_transcript_that_starts_with_claude_codes_own_records_is_read_as_claude_codes(self):
        records = [{'type': 'session-owner', 'sessionId': 's'}, {'type': 'queue-operation', 'operation': 'enqueue'}, ['odd'],
                   {'type': 'user', 'message': {'content': WORDS}},
                   {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Done.'}]}}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'session.jsonl'
            path.write_text('\n'.join(json.dumps(record, ensure_ascii=False) for record in records), encoding='utf-8')
            with patch('sys.stderr') as said:
                text = cli_summarize._extract_transcript_text(path, 1000)
        self.assertIn(WORDS, text)
        self.assertIn('Done.', text)
        said.write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
