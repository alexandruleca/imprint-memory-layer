import contextlib
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from client_sessions import WORK, OpenCodeStore

from imprint import client_database, opencode_sessions, session_learn, session_log, transcripts


def _v2(path, sessions):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE session_v2 (id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, slug TEXT, directory TEXT,
                                 title TEXT, version TEXT, time_created INTEGER, time_updated INTEGER);
        CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
                                      time_created INTEGER, time_updated INTEGER, data TEXT);
        CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, call_id TEXT,
                                   time_created INTEGER, time_updated INTEGER, data TEXT);
    """)
    for session in sessions:
        conn.execute('INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?)',
                     (session['id'], 'prj', session.get('parent'), 's', session['cwd'], session.get('title', ''),
                      '2', 1, session.get('updated', 1)))
        for seq, (mid, kind, data, parts) in enumerate(session.get('messages', [])):
            conn.execute('INSERT INTO session_message VALUES (?,?,?,?,?,?,?)',
                         (mid, session['id'], kind, seq, 1000 + seq, 1000 + seq, json.dumps(data)))
            for ordinal, part in enumerate(parts):
                conn.execute('INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)',
                             (mid, session['id'], ordinal, part['type'], None, 1, 1, json.dumps(part)))
    conn.commit()
    conn.close()


def _v1(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, slug TEXT, directory TEXT,
                              title TEXT, version TEXT, time_created INTEGER, time_updated INTEGER);
        CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT);
        CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER,
                           time_updated INTEGER, data TEXT);
    """)
    conn.execute("INSERT INTO session VALUES ('ses_old1','prj',NULL,'s','/home/u/code/app','Old','1.19',1,5)")
    conn.execute("""INSERT INTO message VALUES ('msg_a','ses_old1',1,1,'{"role":"user"}')""")
    conn.execute("""INSERT INTO message VALUES ('msg_b','ses_old1',2,2,'{"role":"assistant"}')""")
    rows = [('prt_1', 'msg_a', {'type': 'text', 'text': 'Why does the build fail?'}),
            ('prt_2', 'msg_a', {'type': 'text', 'text': '<file contents>', 'synthetic': True}),
            ('prt_3', 'msg_a', {'type': 'text', 'text': 'ignored', 'ignored': True}),
            ('prt_4', 'msg_b', {'type': 'reasoning', 'text': 'Look at the log.'}),
            ('prt_5', 'msg_b', {'type': 'tool', 'callID': 'c1', 'tool': 'bash',
                                'state': {'status': 'completed', 'input': {'command': 'make'}, 'output': 'error 2'}}),
            ('prt_6', 'msg_b', {'type': 'text', 'text': 'A missing header.'})]
    for pid, mid, data in rows:
        conn.execute('INSERT INTO part VALUES (?,?,?,?,?,?)', (pid, mid, 'ses_old1', 1, 1, json.dumps(data)))
    conn.commit()
    conn.close()


class OpenCodeSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name) / 'opencode'
        self.store.mkdir()
        self.exports = Path(self.tmp.name) / 'exports'
        patcher = patch.object(opencode_sessions, 'export_root', return_value=self.exports)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {}, clear=False)
        env.start()
        os.environ.pop('OPENCODE_DB', None)
        self.addCleanup(env.stop)

    def messages(self, path):
        return [said for record in transcripts.records(path) if (said := transcripts.message(record)) and said[1]]

    def test_v2_session_is_exported_as_a_transcript(self):
        _v2(self.store / 'opencode.db', [{
            'id': 'ses_abc', 'cwd': '/home/u/code/app', 'title': 'Fix build', 'messages': [
                ('msg_1', 'user', {'text': 'Why does the build fail?', 'time': {'created': 1}}, []),
                ('msg_2', 'synthetic', {'text': 'Injected context', 'time': {'created': 1}}, []),
                ('msg_3', 'assistant', {'agent': 'build', 'content': []}, [
                    {'type': 'reasoning', 'text': 'Check the log.'},
                    {'type': 'tool', 'id': 'call_1', 'name': 'bash',
                     'state': {'status': 'completed', 'input': {'command': 'make'},
                               'content': [{'type': 'text', 'text': 'error 2'}]}},
                    {'type': 'text', 'text': 'A header is missing.'}]),
                ('msg_4', 'idle', {'outcome': 'succeeded'}, []),
            ]}, {'id': 'ses_child', 'parent': 'ses_abc', 'cwd': '/home/u/code/app'}])
        paths = opencode_sessions.export(self.store)
        self.assertEqual([path.name for path in paths], ['ses_abc.jsonl'])
        path = str(paths[0])
        self.assertEqual(transcripts.session(path), 'ses_abc')
        self.assertEqual(list(transcripts.cwds(path)), ['/home/u/code/app'])
        self.assertEqual(self.messages(path), [('user', 'Why does the build fail?'),
                                               ('assistant', 'A header is missing.')])
        records = list(transcripts.records(path))
        roles = [record.get('role') for record in records[1:]]
        self.assertEqual(roles, ['user', 'context', 'assistant', 'assistant', 'assistant', 'assistant', None, None])
        kinds = [record['content'][0]['type'] for record in records[3:7]]
        self.assertEqual(kinds, ['reasoning', 'tool_use', 'tool_result', 'text'])

    def test_a_running_session_is_exported_step_by_step_as_once_it_ended(self):
        store = OpenCodeStore(self.store)
        held, seen = b'', []
        for state in range(len(store.recording['states'])):
            store.show(state)
            path = opencode_sessions.export_session(store.session, self.store)
            now = path.read_bytes()
            self.assertTrue(now.startswith(held), f'state {state} changed what was there')
            held = now
            seen.append([json.loads(line) for line in now.splitlines()[1:]])
        self.assertEqual([record['role'] for record in seen[0]], ['user'], 'a text still empty waits')
        blocks = [[record['content'][0] for record in records if 'content' in record] for records in seen]
        self.assertEqual([block['type'] for block in blocks[1]], ['text', 'text', 'tool_use', 'tool_result', 'tool_use'],
                         'one of two calls has ended')
        self.assertTrue(blocks[-1][-2]['is_error'])
        self.assertEqual(blocks[-1][-1]['text'].strip(), 'The shop front lists every product now')
        self.assertEqual(transcripts.message(seen[-1][0])[1].splitlines()[1], f'read: {WORK}/ow/notes.txt')
        self.assertEqual([record['type'] for record in seen[-1][-2:]], ['opencode.usage', 'opencode.turn'])
        self.assertEqual(seen[-1][-2]['tokens'], {'new_input': 2600, 'cached_input': 1800, 'output': 60, 'thinking': 0})
        keys = [record['key'] for record in seen[-1]]
        path.unlink()
        whole = opencode_sessions.export(self.store)[0]
        self.assertEqual(sorted(json.loads(line)['key'] for line in whole.read_text(encoding='utf-8').splitlines()[1:]), sorted(keys))

    def test_one_reader_goes_on_from_where_it_was(self):
        store = OpenCodeStore(self.store)
        reader = opencode_sessions.Session(store.database, store.session)
        for state in range(len(store.recording['states'])):
            store.show(state)
            with client_database.connect(store.database) as conn:
                tables = client_database.tables(conn)
                session, = opencode_sessions._sessions(conn, tables)
                self.assertEqual(opencode_sessions.running(session), state < 4)
                self.assertTrue(reader.update(conn, tables, session))
        one = [json.loads(line)['key'] for line in reader.path.read_text(encoding='utf-8').splitlines()[1:]]
        reader.path.unlink()
        self.assertEqual(sorted(one), sorted(json.loads(line)['key'] for line in
                                             opencode_sessions.export(self.store)[0].read_text(encoding='utf-8').splitlines()[1:]))
        self.assertEqual(len(one), len(set(one)))

    def test_steps_whose_write_failed_are_written_by_the_next_look(self):
        store = OpenCodeStore(self.store)
        reader = opencode_sessions.Session(store.database, store.session)

        def look():
            with client_database.connect(store.database) as conn:
                tables = client_database.tables(conn)
                return reader.update(conn, tables, *opencode_sessions._sessions(conn, tables))
        store.show(1)
        look()
        store.show()
        with patch.object(session_log, '_trim', side_effect=OSError(28, 'No space left on device')), self.assertRaises(OSError):
            look()
        self.assertTrue(look())
        held = [json.loads(line)['key'] for line in reader.path.read_text(encoding='utf-8').splitlines()[1:]]
        self.assertTrue(held[-1].startswith('msg_') and len(held) == len(set(held)))
        reader.path.unlink()
        whole = opencode_sessions.export(self.store)[0].read_text(encoding='utf-8').splitlines()[1:]
        self.assertEqual(sorted(held), sorted(json.loads(line)['key'] for line in whole))

    def test_a_session_of_an_unknown_shape_does_not_keep_the_others_back(self):
        hello = [('msg_1', 'user', {'text': 'hello'}, [])]
        _v2(self.store / 'opencode.db', [{'id': 'ses_odd', 'cwd': '/w', 'messages': [('msg_0', 'assistant', {'content': 7}, [])]},
                                         {'id': 'ses_one', 'cwd': '/w', 'messages': hello}])
        with contextlib.redirect_stderr(io.StringIO()) as told:
            self.assertEqual([path.stem for path in opencode_sessions.export(self.store)], ['ses_one'])
            self.assertEqual([path.stem for path in opencode_sessions.export(self.store)], ['ses_one'])
        self.assertEqual(told.getvalue().count('could not read the OpenCode session ses_odd'), 2, 'it is tried again')

    def test_what_a_runs_command_made_of_its_database_holds_nobody_up(self):
        folder = Path(self.tmp.name) / '.imprint' / 'tmp' / '0123456789ab' / '.opencode' / 'data' / 'opencode'
        endless = ("CREATE VIEW {0} AS WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) "
                   "SELECT x AS ordinal, '{{}}' AS data, 0 AS time_created, 'm'||x AS message_id, x AS id, 'user' AS type, x AS seq, '{1}' AS session_id FROM n")
        for table in ('session_part', 'session_message', 'session_v2'):
            with self.subTest(table):
                store = OpenCodeStore(folder / table)
                store.show()
                with contextlib.closing(sqlite3.connect(store.database)) as conn:
                    conn.execute(f'DROP TABLE {table}')
                    conn.execute(endless.format(table, store.session))
                    conn.commit()
                began = time.monotonic()
                opencode_sessions.export_session(store.session, store.folder)
                self.assertLess(time.monotonic() - began, 5)
        store = OpenCodeStore(folder / 'slow')
        store.show()
        with patch.object(client_database, 'RUN_LIMIT', 0.2), client_database.connect(store.database) as conn:
            with self.assertRaisesRegex(sqlite3.OperationalError, 'interrupted'):
                conn.execute('WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT count(*) FROM n').fetchone()
            conn.allow()
            self.assertTrue(conn.execute('SELECT count(*) FROM session_v2').fetchone()[0])
        with patch.object(client_database, 'LARGEST', 1000), self.assertRaisesRegex(OSError, 'more than one conversation'):
            opencode_sessions.export_session(store.session, store.folder)
        (store.folder / 'opencode-more.db').write_bytes(b'')
        os.utime(store.folder / 'opencode-more.db', (1, 1))
        self.assertEqual(opencode_sessions.databases(store.folder), [store.database])

    def test_a_computed_column_is_not_read(self):
        with contextlib.closing(sqlite3.connect(self.store / 'opencode.db')) as conn:
            conn.executescript("CREATE TABLE plain (id TEXT); CREATE TABLE made (id TEXT, data TEXT AS (hex(zeroblob(1000)))); CREATE VIEW seen AS SELECT 1;")
        with client_database.connect(self.store / 'opencode.db') as conn:
            self.assertEqual(client_database.tables(conn), {'plain'})

    def test_unchanged_session_keeps_its_export_and_deleted_ones_go(self):
        _v2(self.store / 'opencode.db', [{'id': 'ses_one', 'cwd': '/w', 'messages': [
            ('msg_1', 'user', {'text': 'hello'}, [])]}])
        path = opencode_sessions.export(self.store)[0]
        os.utime(path, (1, 1))
        self.assertEqual(opencode_sessions.export(self.store)[0].stat().st_mtime, 1)
        (self.store / 'opencode.db').unlink()
        _v2(self.store / 'opencode.db', [])
        self.assertEqual(opencode_sessions.export(self.store), [])
        self.assertFalse(path.exists())

    def test_a_database_on_a_wsl_share_is_read_from_a_copy_with_what_its_log_holds(self):
        # SQLite cannot open a write-ahead database over \\\\wsl.localhost (ADR 0447).
        database = self.store / 'opencode.db'
        _v2(database, [{'id': 'ses_a', 'cwd': '/home/u/app', 'messages': [('msg_1', 'user', {'text': 'First'}, [])]}])
        writer = sqlite3.connect(database)
        self.addCleanup(writer.close)
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('INSERT INTO session_message VALUES (?,?,?,?,?,?,?)',
                       ('msg_2', 'ses_a', 'user', 1, 2000, 2000, json.dumps({'text': 'Only in the log'})))
        writer.commit()
        self.assertTrue((self.store / 'opencode.db-wal').stat().st_size)
        with patch.object(client_database, 'on_share', return_value=True), \
                patch.object(client_database.sqlite3, 'connect', wraps=sqlite3.connect) as connect:
            exported = opencode_sessions.export_session('ses_a', self.store)
        opened = Path(connect.call_args.args[0])
        self.assertNotEqual(opened.parent, self.store)
        self.assertFalse(opened.parent.exists(), 'the copy is removed')
        self.assertEqual(self.messages(exported), [('user', 'First'), ('user', 'Only in the log')])
        self.assertTrue(client_database.on_share(Path(r'\\wsl.localhost\Ubuntu\home\u\opencode.db')))
        self.assertFalse(client_database.on_share(database))

    def test_a_copy_is_taken_again_when_a_checkpoint_ran_during_it(self):
        database = self.store / 'opencode.db'
        _v2(database, [{'id': 'ses_a', 'cwd': '/home/u/app'}])
        with tempfile.TemporaryDirectory() as folder, patch.object(client_database.time, 'sleep'):
            changes = iter([True, False])

            def copy(source, target):
                Path(target).write_bytes(Path(source).read_bytes())
                if next(changes, False):
                    os.utime(source, (1, 1))
            with patch.object(client_database.shutil, 'copyfile', side_effect=copy) as copied:
                self.assertEqual(client_database.copy(database, Path(folder)).name, 'copy.db')
            self.assertEqual(copied.call_count, 2)
            times = iter(range(2, 100))
            with patch.object(client_database.shutil, 'copyfile', side_effect=lambda *_: os.utime(database, (next(times),) * 2)), \
                    self.assertRaises(sqlite3.OperationalError):
                client_database.copy(database, Path(folder))

    def test_a_copy_is_taken_again_when_opencode_quits_during_it(self):
        # Closing the last connection folds the log into the database and deletes it.
        database, log = self.store / 'opencode.db', self.store / 'opencode.db-wal'
        _v2(database, [{'id': 'ses_a', 'cwd': '/home/u/app', 'messages': [('msg_1', 'user', {'text': 'Kept'}, [])]}])
        writer = sqlite3.connect(database)
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('INSERT INTO session_message VALUES (?,?,?,?,?,?,?)',
                       ('msg_2', 'ses_a', 'user', 1, 2000, 2000, json.dumps({'text': 'From the log'})))
        writer.commit()
        self.assertTrue(log.exists())
        copyfile, copied = client_database.shutil.copyfile, []

        def copy(source, target):
            if Path(source) == log:
                writer.close()
                self.assertFalse(log.exists())
            copied.append(Path(source).name)
            return copyfile(source, target)
        with patch.object(client_database, 'on_share', return_value=True), patch.object(client_database.time, 'sleep'), \
                patch.object(client_database.shutil, 'copyfile', side_effect=copy):
            exported = opencode_sessions.export_session('ses_a', self.store)
        self.assertEqual(copied, ['opencode.db', 'opencode.db-wal', 'opencode.db'])
        self.assertEqual(self.messages(exported), [('user', 'Kept'), ('user', 'From the log')])

    def test_the_learners_log_says_why_a_session_could_not_be_exported(self):
        _v2(self.store / 'opencode.db', [{'id': 'ses_a', 'cwd': '/home/u/app'}])
        _v2(self.store / 'opencode-beta.db', [{'id': 'ses_b', 'cwd': '/home/u/app'}])
        log = io.StringIO()
        read = opencode_sessions._export_database

        def export(database, only=None):
            if database.name == 'opencode.db':
                raise sqlite3.OperationalError(f'{database} kept changing while it was copied')
            return read(database, only)
        with patch.object(opencode_sessions, '_export_database', side_effect=export), \
                patch.object(session_learn.time, 'sleep'), patch.object(session_learn, '_learn') as learned, \
                patch.object(session_learn.queue_lock, 'try_lock', return_value=1), patch.object(session_learn.queue_lock, 'unlock'), \
                patch.object(session_learn.queue_lock, 'acquire', return_value=1), patch.object(session_learn.queue_lock, 'release'), \
                patch.object(session_learn, '_log', return_value=contextlib.nullcontext(log)):
            session_learn.learn('opencode:ses_a', export=lambda: opencode_sessions.export_session('ses_a', self.store))
            learned.assert_not_called()
            self.assertIn('kept changing while it was copied', log.getvalue())
            self.assertNotIn('not found', log.getvalue())
            # Another channel's database that can be read still answers for its own sessions.
            self.assertEqual(opencode_sessions.export_session('ses_b', self.store).name, 'ses_b.jsonl')

    def test_v1_database_is_read_from_its_messages_and_parts(self):
        _v1(self.store / 'opencode-beta.db')
        path = str(opencode_sessions.export(self.store)[0])
        self.assertEqual(self.messages(path), [('user', 'Why does the build fail?'), ('assistant', 'A missing header.')])
        records = list(transcripts.records(path))
        self.assertEqual([record.get('role') for record in records[1:]], ['context', 'user', 'assistant'])

    def test_one_session_is_exported_by_id_and_foreign_ids_are_refused(self):
        _v2(self.store / 'opencode.db', [{'id': 'ses_x', 'cwd': '/w', 'messages': [('msg_1', 'user', {'text': 'q'}, [])]},
                                         {'id': 'ses_y', 'cwd': '/w'}])
        self.assertEqual(opencode_sessions.export_session('ses_y', self.store).name, 'ses_y.jsonl')
        self.assertIsNone(opencode_sessions.export_session('ses_missing', self.store))
        self.assertIsNone(opencode_sessions.export_session('../../etc/passwd', self.store))

    def test_wsl_data_dir_prefers_the_registered_opencode_path(self):
        # Idle learn under the WSL bridge must follow OpenCodeData, not only
        # the default under the home (T-1eqna review P2).
        with patch.dict(os.environ, {
                'IMPRINT_WSL_DISTRO': 'Ubuntu', 'IMPRINT_WSL_HOME': '/home/u',
                'IMPRINT_OPENCODE_DATA': '/home/u/xdg/opencode', 'XDG_DATA_HOME': '/wrong'}, clear=False), \
                patch('imprint.wsl_paths.sys.platform', 'linux'):
            self.assertEqual(opencode_sessions.data_dir(), Path('/home/u/xdg/opencode'))
        with patch.dict(os.environ, {
                'IMPRINT_WSL_DISTRO': 'Ubuntu', 'IMPRINT_WSL_HOME': '/home/u',
                'XDG_DATA_HOME': '/wrong'}, clear=False):
            os.environ.pop('IMPRINT_OPENCODE_DATA', None)
            with patch('imprint.wsl_paths.sys.platform', 'linux'):
                self.assertEqual(opencode_sessions.data_dir(), Path('/home/u/.local/share/opencode'))


if __name__ == '__main__':
    unittest.main()
