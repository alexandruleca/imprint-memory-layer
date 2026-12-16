import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from imprint import queue_lock, session_log

HEADER = {'type': 'lab.session', 'id': 'one'}


def event(key, text):
    return key, {'type': 'lab.message', 'text': text}


class SessionLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'exports' / 'one.jsonl'

    def texts(self):
        return [json.loads(line).get('text') for line in self.path.read_text(encoding='utf-8').splitlines()[1:]]

    def test_an_update_adds_what_is_new_and_leaves_the_rest_byte_for_byte(self):
        session_log.update(self.path, HEADER, [event('a', 'first'), event('b', 'zweite Ü')], whole=True)
        before = self.path.read_bytes()
        self.assertEqual(json.loads(before.splitlines()[0]), {**HEADER, 'format': session_log.FORMAT})
        session_log.update(self.path, HEADER, [event('a', 'changed'), event('b', 'x'), event('c', 'third')], whole=True)
        self.assertTrue(self.path.read_bytes().startswith(before))
        self.assertEqual(self.texts(), ['first', 'zweite Ü', 'third'])

    def test_nothing_new_leaves_the_file_as_it_is(self):
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        os.utime(self.path, (1, 1))
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        self.assertEqual(self.path.stat().st_mtime, 1)

    def test_what_another_process_added_is_not_added_again(self):
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        with open(self.path, 'ab') as file:
            file.write(b'{"key": "b", "type": "lab.message", "text": "second"}\n')
        session_log.update(self.path, HEADER, [event('b', 'second'), event('c', 'third')], whole=False)
        self.assertEqual(self.texts(), ['first', 'second', 'third'])

    def test_threads_of_one_process_take_turns_even_when_they_do_not_wait_for_others(self):
        from concurrent.futures import ThreadPoolExecutor
        texts = [event(f'k{n}', 'x' * 1000) for n in range(300)]
        with ThreadPoolExecutor(8) as pool:
            done = list(pool.map(lambda n: session_log.update(self.path.with_name(f'{n}.jsonl'), HEADER, texts, whole=True, wait=False), range(40)))
        self.assertEqual(done, [True] * 40)

    def test_a_line_a_crash_left_unfinished_is_written_again(self):
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        with open(self.path, 'ab') as file:
            file.write(b'{"type": "lab.mess')
        session_log.update(self.path, HEADER, [event('b', 'second')], whole=False)
        self.assertEqual(self.texts(), ['first', 'second'])

    def test_a_line_cut_off_after_its_key_is_written_again(self):
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        with open(self.path, 'ab') as file:
            file.write(b'{"key": "b", "type": "lab.message", "text": "sec')
        session_log.update(self.path, HEADER, [event('a', 'first'), event('b', 'second'), event('c', 'third')], whole=True)
        self.assertEqual(self.texts(), ['first', 'second', 'third'])

    def test_a_file_that_went_or_is_of_another_format_is_written_from_the_whole_history(self):
        with self.assertRaises(session_log.Gone):
            session_log.update(self.path, HEADER, [event('b', 'second')], whole=False)
        self.assertFalse(self.path.exists())
        self.path.write_text('{"type": "lab.session", "id": "one"}\n{"text": "old"}\n', encoding='utf-8')
        session_log.update(self.path, HEADER, [event('a', 'first')], whole=True)
        self.assertEqual(self.texts(), ['first'])

    def test_anew_replaces_what_the_file_holds(self):
        session_log.update(self.path, HEADER, [event('a', 'half')], whole=True)
        session_log.update(self.path, HEADER, [event('a', 'whole')], whole=True, anew=True)
        self.assertEqual(self.texts(), ['whole'])

    def test_one_writer_at_a_time(self):
        self.path.parent.mkdir()
        fd = queue_lock.try_lock(self.path.parent / '.lock')
        self.assertFalse(session_log.update(self.path, HEADER, [event('a', 'first')], whole=True, wait=False))

        def let_go():
            queue_lock._unlock(fd)
            os.close(fd)
        timer = threading.Timer(0.2, let_go)
        timer.start()
        self.addCleanup(timer.join)
        self.assertTrue(session_log.update(self.path, HEADER, [event('a', 'first')], whole=True))
        self.assertEqual(self.texts(), ['first'])

    def test_exports_from_a_dispatched_runs_folder_are_kept_apart(self):
        root = Path('/data/exports')
        self.assertEqual(session_log.directory(root, Path('/home/u/.imprint/tmp/0123456789ab/.grok')), root / 'dispatched')
        self.assertEqual(session_log.directory(root, Path(r'\\wsl.localhost\Ubuntu\home\u\.imprint\tmp\0123456789ab\.grok')),
                         root / 'dispatched-Ubuntu')
        own = session_log.directory(root, Path('/home/u/.grok'))
        self.assertEqual(len(own.name), 16)
        self.assertNotEqual(own, session_log.directory(root, Path('/home/v/.grok')))


if __name__ == '__main__':
    unittest.main()
