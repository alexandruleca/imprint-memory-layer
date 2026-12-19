import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from client_sessions import WORK, GrokSession, runs_below

from imprint import cli_conversations, cli_summarize, grok_sessions, learning_health, session_learn, session_log, transcripts


class GrokSessionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / '.grok'
        patcher = patch.object(grok_sessions, 'export_root', return_value=Path(folder.name) / 'grok_sessions')
        patcher.start()
        self.addCleanup(patcher.stop)
        runs_below(self, folder.name)

    def records(self, path):
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]

    def said(self, path):
        """Each record in short: (role or status, what its block holds)."""
        short = []
        for record in self.records(path)[1:]:
            if record['type'] == 'grok.message':
                block = record['content'][0]
                held = block.get('text') or block.get('input') or block.get('content')
                short.append((record['role'], block['type'], held))
            elif record['type'] == 'grok.turn':
                short.append((record['status'], 'turn', None))
        return short

    def test_a_session_is_exported_as_a_transcript_learning_reads(self):
        session = GrokSession(self.home)
        path, = grok_sessions.export(self.home)
        self.assertEqual(path.name, f'{session.id}.jsonl')
        self.assertEqual(list(transcripts.cwds(path))[0], f'{WORK}/w')
        talk = [said for record in transcripts.records(path) if (said := transcripts.message(record)) and said[1]]
        self.assertEqual(talk, [
            ('user', f'both: sleep 3; echo one || sleep 6; echo two\nread: {WORK}/w/notes.txt\n'
                     'slow: This reply comes in slowly word by word to see when it is kept'),
            ('assistant', 'Step 1: I run it.'), ('assistant', 'Step 2: I run it.'),
            ('assistant', 'This reply comes in slowly word by word to see when it is kept ')])

    def test_tools_their_results_times_and_tokens(self):
        GrokSession(self.home)
        path, = grok_sessions.export(self.home)
        records = self.records(path)
        calls = {record['content'][0]['id']: record for record in records if record.get('content', [{}])[0].get('type') == 'tool_use'}
        results = {record['content'][0]['tool_use_id']: record for record in records
                   if record.get('content', [{}])[0].get('type') == 'tool_result'}
        self.assertEqual(list(calls), ['call_3_0_0', 'call_3_0_1', 'call_6_1_0'])
        self.assertEqual(list(results), list(calls))
        self.assertEqual(calls['call_3_0_1']['content'][0]['input']['command'], 'sleep 6; echo two')
        self.assertEqual(round((results['call_3_0_1']['timestamp'] - calls['call_3_0_1']['timestamp']) / 1000), 6)
        self.assertTrue(results['call_6_1_0']['content'][0]['is_error'])
        self.assertNotIn('is_error', results['call_3_0_0']['content'][0])
        used = [record for record in records if record['type'] == 'grok.usage'][-1]
        self.assertEqual((used['model'], used['context'], used['window']), ('lab', 1820, 128000))
        self.assertEqual(used['tokens'], {'new_input': 2900, 'cached_input': 1800, 'output': 60, 'thinking': 0})

    def test_a_running_session_is_exported_step_by_step_as_once_it_ended(self):
        session = GrokSession(self.home).show(0)
        reader = grok_sessions.Session(session.folder)
        held, seen = b'', []
        for state in range(len(session.recording['roots'])):
            session.show(state)
            self.assertTrue(reader.update())
            now = reader.path.read_bytes()
            self.assertTrue(now.startswith(held), f'state {state} changed what was there')
            held = now
            seen.append(self.said(reader.path))
        self.assertIn(('assistant', 'tool_use', {'command': 'sleep 6; echo two', 'description': 'a lab command'}), seen[2],
                      'a call shows while it runs')
        self.assertFalse([step for step in seen[2] if step[1] == 'tool_result'])
        self.assertEqual(seen[-1][-1], ('done', 'turn', None))
        reader.path.unlink()
        path, = grok_sessions.export(self.home)
        self.assertEqual(self.said(path), seen[-1], 'the same as read in one go')

    def test_turns_a_cancelled_one_and_what_a_compaction_took_out(self):
        GrokSession(self.home, 'grok-turns.json')
        path, = grok_sessions.export(self.home)
        said = self.said(path)
        self.assertEqual([text for role, kind, text in said if role == 'user'],
                         ['run: sleep 12; echo finished-sleeping', 'run: sleep 14; echo second-turn', 'run: sleep 30; echo never',
                          'read: README.md', 'ask: Which colour do you want?'])
        self.assertEqual(sum(role == 'started' for role, *_ in said), 5)
        self.assertEqual(sum(kind == 'tool_use' for _, kind, _ in said), sum(kind == 'tool_result' for _, kind, _ in said))
        ends = [role for role, kind, _ in said if kind == 'turn' and role != 'started']
        self.assertEqual(len(ends), 5)
        self.assertEqual([role for role in ends if role != 'done'], ['ended'])

    def test_only_a_changed_session_is_read_again_and_a_deleted_one_goes(self):
        session = GrokSession(self.home).show(2)
        path, = grok_sessions.export(self.home)
        with patch.object(grok_sessions.Session, 'update', side_effect=AssertionError('read again')):
            self.assertEqual(grok_sessions.export(self.home), [path])
        size = path.stat().st_size
        session.show(6)
        grok_sessions.export(self.home)
        self.assertGreater(path.stat().st_size, size)
        (session.folder / 'session.sqlite').unlink()
        self.assertEqual(grok_sessions.export(self.home), [])
        self.assertFalse(path.exists())

    def test_a_subagents_session_is_left_out(self):
        session = GrokSession(self.home)
        (session.notes / 'grok-last-active-at').unlink()
        self.assertEqual(grok_sessions.export(self.home), [])

    def test_a_session_that_cannot_be_read_does_not_keep_the_others_back(self):
        GrokSession(self.home)
        broken = GrokSession(self.home, 'grok-turns.json')
        (broken.folder / 'session.sqlite').write_bytes(b'not a database')
        self.assertEqual([path.stem for path in grok_sessions.export(self.home)], ['602eeba1-052b-4c4a-ae39-21f3961eef90'])
        (self.home / 'agent-host' / 'sessions' / '602eeba1-052b-4c4a-ae39-21f3961eef90' / 'session.sqlite').unlink()
        with self.assertRaises(Exception):
            grok_sessions.export(self.home)

    def test_a_session_of_an_unknown_shape_keeps_no_others_back_from_learning(self):
        strings = json.dumps({'role': 'assistant', 'id': 'x', 'content': ['Hello']}).encode()
        for name, root, more in (('no protobuf', b'\x0f\x01', ()), ('a number for a message', b'\x08\x05', ()),
                                 ('text blocks as strings', b'\x0a\x20' + hashlib.sha256(strings).digest(), (strings,))):
            with self.subTest(name), contextlib.redirect_stderr(io.StringIO()) as told:
                home = self.home.with_name(name)
                odd, good = GrokSession(home, 'grok-turns.json'), GrokSession(home)
                odd.root(root, more)
                self.assertEqual([path.stem for path in cli_conversations.store_transcripts('grok', home)], [good.id])
                self.assertIn(f'could not read the Grok session {odd.folder}', told.getvalue())
                (good.folder / 'session.sqlite').unlink()
                with self.assertRaisesRegex(OSError, 'none of the Grok sessions'):
                    grok_sessions.export(home)

    def test_steps_whose_write_failed_are_written_by_the_next_look(self):
        session = GrokSession(self.home).show(1)
        whole = GrokSession(self.home.with_name('whole'))
        reader = grok_sessions.Session(session.folder)
        reader.update()
        session.show(len(session.recording['roots']) - 1)
        with patch.object(session_log, '_trim', side_effect=OSError(28, 'No space left on device')), self.assertRaises(OSError):
            reader.update()
        self.assertTrue(reader.update())
        self.assertEqual(self.said(reader.path), self.said(grok_sessions.export_session(whole.folder)))

    def test_a_session_under_the_persons_own_sandbox_profile_is_learned(self):
        session = GrokSession(self.home, store='daemon/run/careful/sessions')
        path, = grok_sessions.export(self.home)
        self.assertEqual(path.stem, session.id)
        self.assertIn('lab', [record.get('model') for record in self.records(path)])

    def test_sessions_of_a_dispatched_runs_profile_stay_after_the_run(self):
        run = self.home.parent / '.imprint' / 'tmp' / '0123456789ab' / '.grok'
        session = GrokSession(run, store='daemon/run/istaryo/sessions')
        kept = grok_sessions.export_session(session.folder)
        self.assertEqual(grok_sessions.folder_of(run, session.id), session.folder)
        own = GrokSession(self.home, 'grok-turns.json')
        self.assertEqual([path.stem for path in grok_sessions.export(self.home)], [own.id, session.id])
        self.assertTrue(kept.exists())

    def test_the_transcript_grok_names_leads_to_its_session(self):
        session = GrokSession(self.home)
        named = self.home / 'agent-host' / 'projects' / 'home-person' / 'agent-transcripts' / session.id / f'{session.id}.jsonl'
        self.assertEqual(grok_sessions.of_transcript(str(named)), session.folder)
        self.assertEqual(grok_sessions.home_of(session.folder), self.home)
        other = self.home / 'projects' / '-home-person' / f'{session.id}.jsonl'
        self.assertIsNone(grok_sessions.of_transcript(str(other)))
        self.assertIsNone(grok_sessions.folder_of(self.home, '../../etc'))

    def test_the_home_follows_the_session(self):
        with patch.dict(os.environ, {'IMPRINT_WSL_DISTRO': 'Ubuntu', 'IMPRINT_WSL_HOME': '/home/u', 'GROK_HOME': '/wrong'}), \
                patch('imprint.wsl_paths.sys.platform', 'linux'):
            self.assertEqual(grok_sessions.default_home(), Path('/home/u/.grok'))
        with patch.dict(os.environ, {'GROK_HOME': '/elsewhere/grok'}):
            os.environ.pop('IMPRINT_WSL_DISTRO', None)
            self.assertEqual(grok_sessions.default_home(), Path('/elsewhere/grok'))

    def test_learn_reads_the_store_and_the_stop_hook_the_same_session(self):
        session = GrokSession(self.home)
        path, = cli_conversations.store_transcripts('grok', self.home)
        self.assertEqual(cli_conversations.identify(str(path)), ('conversation/602eeba1', cli_conversations.derive_project(f'{WORK}/w')))
        named = self.home / 'agent-host' / 'projects' / 'home-person' / 'agent-transcripts' / session.id / f'{session.id}.jsonl'
        for argument, learned in ((named, path), (self.home / 'projects' / 'other.jsonl', None)):
            with patch.object(session_learn.sys, 'argv', ['session_learn', str(argument)]), patch.object(session_learn, 'learn') as learn, \
                    patch('imprint._cli_signals.install'):
                session_learn.main()
            self.assertEqual(learn.call_args.args, (str(argument),))
            export = learn.call_args.kwargs['export']
            self.assertEqual(export and export(), learned)
        self.assertEqual({learning_health.client_of(str(place)) for place in (named, path)}, {'grok'})
        self.assertEqual(learning_health._same(str(named)), learning_health._same(str(path)))

    def test_a_summary_reads_the_conversation(self):
        GrokSession(self.home, 'grok-turns.json')
        path, = grok_sessions.export(self.home)
        text = cli_summarize._extract_transcript_text(path, 10_000)
        self.assertTrue(text.startswith('USER:\nrun: sleep 12; echo finished-sleeping\n\nASSISTANT:\nStep 1: I run it.'), text[:200])
        self.assertNotIn('user_info', text)


if __name__ == '__main__':
    unittest.main()
