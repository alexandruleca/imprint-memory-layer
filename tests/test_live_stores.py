"""Grok's and OpenCode's sessions on Live, in the conversation panel and in
History (ADR 0478), from recordings of real sessions."""
import contextlib
import io
import os
import time
import unittest
from unittest.mock import patch

from client_sessions import WORK, GrokSession, OpenCodeStore
from test_agents_live import LiveCase

from imprint import agent_activity as aa, agent_messages, agents_live, live_stores, live_transcripts as lt, opencode_sessions, session_env

BEGAN = 1_797_430_000.0         # when the Grok recording's session started
FOLDER = f'{WORK}/w'


class StoreCase(LiveCase):
    def setUp(self):
        super().setUp()
        live_stores.forget()
        self.addCleanup(live_stores.forget)
        for name in ('GROK_HOME', 'XDG_DATA_HOME', 'OPENCODE_DB', 'IMPRINT_WSL_DISTRO'):
            os.environ.pop(name, None)  # LiveCase puts the environment back
        self.runs = []
        for patcher in (patch.object(live_stores, 'WAIT', 10),  # a busy computer reads slowly
                        patch.object(live_stores, 'PAUSE', 0),
                        patch.object(agents_live, '_runs', side_effect=lambda: self.runs)):
            patcher.start()
            self.addCleanup(patcher.stop)
        agents_live._projects.update({f'{WORK}/w': 'shop-front', f'{WORK}/ow': 'shop-front'})  # folders that are not here

    def live(self, now):
        return agents_live.live(now)['agents']

    def page(self):
        live_stores.settle(self.now)
        sessions = aa.page_sessions(50, substantial=True)
        return {s['id']: s for s in agents_live.history([*sessions['running'], *sessions['sessions']], self.now)}


class GrokTests(StoreCase):
    now = BEGAN + 60

    def setUp(self):
        super().setUp()
        self.grok = self.home / '.grok'

    def server(self, above='900,800', **given):
        """Istaryo's server of a Grok window, started below the processes ``above``."""
        sid = self.session('grok', FOLDER, started=BEGAN, **given)
        aa._write('UPDATE agent_sessions SET client_pids = ? WHERE id = ?', (above, sid))
        return sid

    def lease(self, conversation, worker, at):
        path = self.grok / 'agent-host' / 'session-leases' / f'{conversation.id}.lock'
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'1546969\n/x/daemon.sock\n{worker}\n852141\n2e892a55\n', encoding='utf-8')
        os.utime(path, (at, at))
        os.utime(path.parent, (at, at))

    def test_a_card_follows_the_session_and_the_panel_shows_it(self):
        sid = self.server()
        conversation = GrokSession(self.grok).show(2)
        self.lease(conversation, 800, BEGAN + 1)
        [card] = self.live(BEGAN + 5)
        self.assertEqual((card['client'], card['project'], card['state']), ('grok', 'shop-front', 'working'))
        self.assertEqual((card['activity']['label'], card['activity']['detail']), ('Running', 'sleep 3; echo one'))
        self.assertAlmostEqual(card['activity']['since'], BEGAN + 3.289, places=2)
        shown = agents_live.conversation(sid)
        self.assertEqual([entry['kind'] for entry in shown['entries']], ['context', 'prompt', 'reply', 'tool', 'tool'])
        conversation.show(6)
        [card] = self.live(BEGAN + 60)
        self.assertEqual((card['state'], card['activity']['label'], card['model']), ('waiting', 'Waiting for you', 'lab'))
        self.assertEqual([action['label'] for action in card['actions']], ['Reading code', 'Running', 'Running'])
        self.assertEqual({key: card['tokens'][key] for key in ('context', 'window', 'new_input', 'cached_input', 'output')},
                         {'context': 1820, 'window': 128000, 'new_input': 2900, 'cached_input': 1800, 'output': 60})
        later = agents_live.conversation(sid, after=shown['next'])
        self.assertEqual([(entry['kind'], entry.get('error')) for entry in later['entries']],
                         [('result', False), ('result', False), ('reply', None), ('tool', None), ('result', True), ('reply', None)])
        self.assertEqual((later['client'], later['conversation']), ('grok', conversation.id))
        self.assertTrue(all(entry['at'] for entry in (*shown['entries'][1:], *later['entries'])), 'the context Grok gives has no time')

    def test_after_new_the_card_shows_the_conversation_on_screen(self):
        sid = self.server()
        first, second = GrokSession(self.grok), GrokSession(self.grok, 'grok-turns.json')
        self.lease(first, 800, BEGAN + 1)
        self.live(self.now)
        self.assertEqual(agents_live.conversation(sid)['conversation'], first.id)
        self.lease(second, 800, BEGAN + 30)
        self.live(self.now)
        self.assertEqual(agents_live.conversation(sid)['conversation'], second.id)

    def test_after_new_the_card_stands_for_the_conversation_on_screen_though_it_has_not_called_yet(self):
        """The hook names a conversation to the server as it calls (ADR 0475)."""
        first, second = GrokSession(self.grok), GrokSession(self.grok, 'grok-turns.json')
        sid = self.server(board=f'conversation:{first.id}')
        self.lease(first, 800, BEGAN + 1)
        [card] = self.live(BEGAN + 20)
        self.assertEqual((live_stores.name_of(sid), card['board_session']), (first.id, f'conversation:{first.id}'))
        self.lease(second, 800, BEGAN + 30)
        [card] = self.live(BEGAN + 60)
        self.assertEqual((live_stores.name_of(sid), card['board_session']), (second.id, f'conversation:{second.id}'))
        sent = agent_messages.send(agent_messages.board_session_of(sid), 'Use the new table')
        self.assertEqual(sent['board_session'], f'conversation:{second.id}')
        self.assertEqual([m['text'] for m in agents_live.conversation(sid)['messages']], ['Use the new table'])
        self.assertEqual([m['text'] for m in self.live(BEGAN + 61)[0]['messages']], ['Use the new table'])

    def test_a_conversation_the_hook_named_is_shown_where_no_lease_tells(self):
        conversation = GrokSession(self.grok)
        sid = self.server(above='', board=f'conversation:{conversation.id}')
        self.assertTrue(self.live(BEGAN + 60)[0]['transcript'])
        self.assertEqual(live_stores.name_of(sid), conversation.id)

    def test_a_subagents_lease_does_not_take_the_card(self):
        sid = self.server()
        own, subagent = GrokSession(self.grok), GrokSession(self.grok, 'grok-turns.json')
        (subagent.notes / 'grok-last-active-at').unlink()
        self.lease(own, 800, BEGAN + 1)
        self.lease(subagent, 800, BEGAN + 30)
        self.live(self.now)
        self.assertEqual(agents_live.conversation(sid)['conversation'], own.id)

    def test_a_conversation_opened_again_is_found_by_the_lease_written_in_place(self):
        sid = self.server()
        conversation = GrokSession(self.grok)
        self.lease(conversation, 555, BEGAN - 4000)  # the window it was in before
        self.assertFalse(self.live(self.now)[0]['transcript'])
        folder = self.grok / 'agent-host' / 'session-leases'
        before = folder.stat()
        self.lease(conversation, 800, BEGAN + 2)
        os.utime(folder, ns=(before.st_atime_ns, before.st_mtime_ns))
        with patch.object(live_stores, '_LEASES', -1):  # due even within one tick of the clock
            self.live(self.now)
        self.assertEqual(agents_live.conversation(sid)['conversation'], conversation.id)

    def test_windows_in_one_folder_keep_their_own_conversations(self):
        one, other = self.server('900,800'), self.server('901,801')
        first, second = GrokSession(self.grok), GrokSession(self.grok, 'grok-turns.json')
        self.lease(first, 801, BEGAN + 1)
        self.lease(second, 800, BEGAN + 2)
        self.live(self.now)
        self.assertEqual({sid: live_stores.name_of(sid) for sid in (one, other)}, {one: second.id, other: first.id})

    def test_without_a_lease_the_hooks_record_names_the_conversation(self):
        from imprint import hook_entry
        sid = self.server(above='')
        conversation = GrokSession(self.grok)
        hook_entry.remember_transcript({'session_id': conversation.id, 'hookEventName': 'session_start', 'workspaceRoot': FOLDER, 'cwd': FOLDER})
        aa._write('UPDATE agent_transcripts SET recorded_at = ?', (BEGAN + 2,))
        self.live(self.now)
        self.assertEqual(live_stores.name_of(sid), conversation.id)
        probe = self.server(above='')  # started after it in the same folder, and has none
        aa._write('UPDATE agent_sessions SET started_at = started_at + 40 WHERE id = ?', (probe,))
        self.live(self.now)
        self.assertEqual((live_stores.name_of(sid), live_stores.name_of(probe)), (conversation.id, None))

    def test_a_conversation_a_lease_gave_is_not_also_given_by_the_hooks_record(self):
        from imprint import hook_entry
        window, probe = self.server('900,800'), self.server('901,801')
        conversation = GrokSession(self.grok)
        self.lease(conversation, 800, BEGAN + 1)
        hook_entry.remember_transcript({'session_id': conversation.id, 'hookEventName': 'session_start', 'workspaceRoot': FOLDER, 'cwd': FOLDER})
        aa._write('UPDATE agent_transcripts SET recorded_at = ?', (BEGAN + 2,))
        self.live(self.now)
        self.end(probe, self.now)
        self.assertEqual(list(self.page()), [window, probe])
        self.assertEqual((live_stores.name_of(window), live_stores.name_of(probe)), (conversation.id, None))

    def test_a_grok_session_records_the_processes_above_it_and_no_other_client_is_asked(self):
        for client, above in (('grok', '31,20'), ('opencode', None)):
            with patch.object(session_env, '_client', client), patch.object(aa, 'ancestors', return_value=[31, 20]) as ask:
                sid = self.session(client, FOLDER)
                self.assertEqual(ask.called, client == 'grok')
            with aa.connection() as conn:
                self.assertEqual(conn.execute('SELECT client_pids FROM agent_sessions WHERE id = ?', (sid,)).fetchone()[0], above)

    def test_a_lease_from_before_the_session_is_not_its_own(self):
        self.server()
        self.lease(GrokSession(self.grok), 800, BEGAN - 4000)  # a process id that is used again
        [card] = self.live(self.now)
        self.assertFalse(card['transcript'])

    def test_a_dispatched_run_is_read_from_its_own_home_and_after_it_from_what_was_kept(self):
        run = '0123456789ab'
        home = self.home / '.imprint' / 'tmp' / run / '.grok'
        conversation = GrokSession(home, store='daemon/run/istaryo/sessions')
        sid = self.server(above='', board=f'conversation:{conversation.id}')
        self.runs = [{'id': run, 'role': 'work', 'conversation': conversation.id, 'session': None}]
        [card] = self.live(self.now)
        self.assertEqual((card['transcript'], card['model'], card['dispatched']['role']), (True, 'lab', 'work'))
        self.runs = []
        (conversation.folder / 'session.sqlite').unlink()
        live_stores.forget()
        self.end(sid, BEGAN + 100)
        row = self.page()[sid]
        self.assertEqual((row['model'], row['tokens']['output']), ('lab', 60))

    def test_history_keeps_a_session_that_ended(self):
        from imprint import source_snapshots
        sid = self.server()
        self.lease(GrokSession(self.grok), 800, BEGAN + 1)
        self.live(self.now)
        self.end(sid, self.now)
        with source_snapshots._db() as conn:
            conn.execute("INSERT INTO heads VALUES ('default', 'shop', 'conversation/602eeba1', 'v1', 0, '{}', x'00')")
        row = self.page()[sid]
        self.assertEqual(row['tokens'], {'new_input': 2900, 'cached_input': 1800, 'output': 60})
        self.assertEqual((row['client'], row['model'], row['conversation']['source']), ('grok', 'lab', 'conversation/602eeba1'))

    def test_one_that_called_nothing_and_that_live_never_saw_is_in_history_when_someone_talked_to_it(self):
        talked, unused, probe = self.server('900,800'), self.server('901,801'), self.server('902,802')
        first, second = GrokSession(self.grok), GrokSession(self.grok, 'grok-turns.json')
        (second.folder / 'grok-last-active-at').unlink()
        self.lease(first, 800, BEGAN + 1)
        self.lease(second, 801, BEGAN + 1)
        for sid in (talked, unused, probe):
            aa._write('UPDATE agent_sessions SET last_seen = started_at, ended_at = ? WHERE id = ?', (self.now, sid))
        page = self.page()
        self.assertEqual({sid: row['tokens']['output'] for sid, row in page.items()}, {talked: 60})
        with patch.object(live_stores, '_workers', side_effect=AssertionError('looked again')):
            live_stores.settle(self.now)

    def test_an_unchanged_session_is_not_read_again(self):
        self.server()
        conversation = GrokSession(self.grok)
        self.lease(conversation, 800, BEGAN + 1)
        self.live(self.now)
        with patch.object(live_stores._Grok, 'take', side_effect=AssertionError('read again')) as take:
            [card] = self.live(self.now + 1)
            self.assertEqual((take.call_count, card['transcript']), (0, True))
            conversation.show(6, at=BEGAN + 90)
            self.live(self.now + 2)
            self.assertEqual(take.call_count, 1)

    def test_a_slow_read_does_not_hold_live_up(self):
        self.server()
        self.lease(GrokSession(self.grok), 800, BEGAN + 1)
        real = live_stores._Grok.take

        def slow(source):
            time.sleep(0.6)
            return real(source)
        with patch.object(live_stores._Grok, 'take', slow):
            started = time.monotonic()
            [card] = live_cards(self.now, 0.05)
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertFalse(card['transcript'])
            deadline = time.monotonic() + 10
            while not self.live(self.now)[0]['transcript']:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)

    def test_a_question_waits_for_the_person(self):
        self.server()
        self.lease(GrokSession(self.grok, 'grok-turns.json'), 800, BEGAN + 1)
        [card] = self.live(1_797_429_420)
        self.assertEqual((card['state'], card['question']), ('needs_answer', 'Which colour do you want?'))

    def test_a_wsl_sessions_home_is_its_distributions(self):
        session = {'directory': r'\\wsl.localhost\Ubuntu\home\u\app'}
        self.assertEqual(str(live_stores._place(session, None, 'grok')), r'\\wsl.localhost\Ubuntu\home\u\.grok')
        self.assertEqual(str(live_stores._place(session, None, 'opencode')), r'\\wsl.localhost\Ubuntu\home\u\.local\share\opencode')
        self.assertEqual(str(live_stores._place(session, {'id': '0123456789ab'}, 'opencode')),
                         r'\\wsl.localhost\Ubuntu\home\u\.imprint\tmp\0123456789ab\.opencode\data\opencode')

    def test_a_wsl_session_outside_every_home_has_the_distributions(self):
        from imprint.dispatch import wsl
        session = {'directory': r'\\wsl.localhost\Ubuntu\srv\app'}
        with patch.object(wsl, 'home', side_effect=RuntimeError('not now')):
            self.assertIsNone(live_stores._place(session, None, 'grok'), "never this computer's own")
        with patch.object(wsl, 'home', return_value='/home/u') as asked:
            for _ in range(2):
                self.assertEqual(str(live_stores._place(session, None, 'grok')), r'\\wsl.localhost\Ubuntu\home\u\.grok')
        asked.assert_called_once_with('Ubuntu')


def live_cards(now, wait):
    """Live's cards when a read may hold a request up for ``wait`` seconds only."""
    real = live_stores.find
    with patch.object(live_stores, 'find', side_effect=lambda *given, **named: real(*given, **{**named, 'patience': wait})):
        return agents_live.live(now)['agents']


class OpenCodeTests(StoreCase):
    folder = f'{WORK}/ow'

    def setUp(self):
        super().setUp()
        self.store = OpenCodeStore(self.home / '.local' / 'share' / 'opencode')
        self.began = min(row['time_busy'] for rows in self.store.recording['states'] for table, row in rows if table == 'session_v2') / 1000
        self.now = self.began + 60

    def server(self, **given):
        return self.session('opencode', self.folder, started=self.began - 5, **given)

    def test_a_card_follows_the_session_and_the_panel_shows_it(self):
        sid = self.server()
        self.store.show(1)
        [card] = self.live(self.began + 3)
        self.assertEqual((card['client'], card['project'], card['state']), ('opencode', 'shop-front', 'working'))
        self.assertEqual((card['activity']['label'], card['activity']['detail']), ('Running', 'sleep 4; echo two'))
        self.assertEqual([action['running'] for action in card['actions']], [True, False])
        shown = agents_live.conversation(sid)
        self.assertEqual([entry['kind'] for entry in shown['entries']], ['prompt', 'reply', 'tool', 'result', 'tool'])
        self.store.show(4)
        [card] = self.live(self.now)
        self.assertEqual((card['state'], card['model'], card['tokens']['context'], card['tokens']['window']), ('waiting', 'one', 1700, None))
        later = agents_live.conversation(sid, after=shown['next'])
        self.assertEqual([(entry['kind'], entry.get('error')) for entry in later['entries']],
                         [('result', False), ('reply', None), ('tool', None), ('result', True), ('reply', None)])
        self.assertEqual(later['entries'][2]['label'], 'Reading code')
        self.assertEqual(later['conversation'], self.store.session)

    def test_a_command_that_runs_long_is_not_taken_for_a_question(self):
        self.server()
        self.store.show(1)
        [card] = self.live(self.began + 300)
        self.assertEqual((card['state'], card['activity']['long']), ('working', True))

    def test_conversations_in_other_folders_and_from_before_the_server_are_not_its_own(self):
        self.server()
        self.store.show(cwd='/home/person/elsewhere')
        self.store.show(session='ses_earlier', shift=-3_600_000)
        [card] = self.live(self.now)
        self.assertFalse(card['transcript'])

    def test_two_conversations_at_once_have_a_card_each(self):
        sid = self.server()
        self.store.show(1)
        self.store.show(1, session='ses_other', shift=2000)
        cards = {card['id']: card for card in self.live(self.began + 6)}
        self.assertEqual({live_stores.name_of(key) for key in cards}, {self.store.session, 'ses_other'})
        own = next(key for key in cards if key != sid)
        self.assertEqual((own, cards[own]['served_by'], cards[own]['state']), (f'{sid}~{live_stores.name_of(own)}', sid, 'working'))
        self.assertIsNone(agent_messages.board_session_of(own), 'a message would reach the server, not this conversation')
        self.assertEqual(agents_live.conversation(own)['entries'][0]['kind'], 'prompt')
        self.assertEqual(cards[sid]['served_by'], sid, 'nor is one for the server sure to reach the one it shows')
        shown = live_stores.name_of(sid)
        self.store.show(3, session='ses_other', shift=2000)
        self.live(self.began + 8)
        self.assertEqual(live_stores.name_of(sid), shown, 'a card keeps its conversation while that works')

    def test_each_conversation_takes_its_own_messages_once_the_server_is_told_whose_call_it_answers(self):
        """ADR 0475: the server's record names the one that called last, here one that shows beside the server's."""
        sid = self.server(board='conversation:ses_other')
        self.store.show(1, session='ses_other', shift=-2000)
        self.store.show(1)
        self.live(self.began + 3)
        with patch('imprint.tasks.names.name_of', side_effect={f'conversation:{self.store.session}': 'smelter'}.get):
            cards = {live_stores.name_of(card['id']): card for card in self.live(self.began + 4)}
        self.assertEqual(set(cards), {self.store.session, 'ses_other'})
        for name, card in cards.items():
            self.assertEqual((card['board_session'], card.get('served_by')), (f'conversation:{name}', None))
            agent_messages.send(agent_messages.board_session_of(card['id']), f'for {name}')
            self.assertEqual([m['text'] for m in agents_live.conversation(card['id'])['messages']], [f'for {name}'])
            waiting = agent_messages._section({'session': f'conversation:{name}'}, None)
            self.assertEqual(len(waiting.keys), 1, 'it is told to that conversation alone')
        self.assertEqual(cards[self.store.session]['name'], 'smelter')
        aa._write('UPDATE agent_sessions SET ended_at = ?, last_seen = ? WHERE id = ?', (self.began + 5, self.began + 5, sid))
        with self.assertRaises(LookupError):
            agent_messages.send('conversation:ses_other', 'too late')

    def test_history_has_each_conversation_of_a_server_that_was_told_them(self):
        sid = self.server(board=f'conversation:{self.store.session}')
        self.store.show(4)
        self.store.show(4, session='ses_other', shift=2000)
        aa._write('UPDATE agent_sessions SET ended_at = ?, last_seen = ? WHERE id = ?', (self.now, self.now, sid))
        self.now += 60
        self.assertLessEqual({self.store.session, 'ses_other'}, set(self.page()))

    def test_the_only_conversation_of_a_server_takes_messages(self):
        self.server()
        self.store.show(1)
        self.assertNotIn('served_by', self.live(self.began + 6)[0])

    def test_one_that_cannot_be_read_hides_none_of_the_others(self):
        self.server()
        self.store.show(1)
        self.store.show(1, session='ses_0odd', shift=-500)
        real = opencode_sessions.Session.update

        def update(reader, *given, **named):
            if reader.id == 'ses_0odd':
                raise AttributeError('a shape nobody knows')
            return real(reader, *given, **named)
        with patch.object(opencode_sessions.Session, 'update', update), contextlib.redirect_stderr(io.StringIO()) as told:
            [card] = self.live(self.began + 6)
        self.assertTrue(card['transcript'])
        self.assertIn('a shape nobody knows', told.getvalue())

    def test_a_conversation_that_is_over_is_in_history_while_its_server_goes_on(self):
        sid = self.server()
        self.store.show()
        self.live(self.now)
        self.assertEqual(list(self.page()), [sid])
        self.now = self.began + 3600
        rows = self.page()
        self.assertEqual(set(rows), {sid, self.store.session})
        row = rows[self.store.session]
        self.assertEqual((row['client'], row['model'], row['project'], row['connected']), ('opencode', 'one', 'shop-front', False))
        self.assertEqual(row['tokens'], {'new_input': 2600, 'cached_input': 1800, 'output': 60})
        self.end(sid, self.began + 7200)
        self.assertEqual(list(self.page()), [self.store.session], 'a server that called nothing says nothing more')

    def test_one_that_ended_unseen_is_in_history_all_the_same(self):
        sid = self.server()
        self.store.show()
        self.end(sid, self.now)
        live_stores.forget()
        row = self.page()[self.store.session]
        self.assertEqual((row['tokens']['output'], row['served_by']), (60, sid))
        with patch.object(live_stores, 'find', side_effect=AssertionError('looked again')):
            live_stores.settle()

    def test_the_server_inside_a_hosted_session_does_not_take_the_persons_conversation(self):
        own, hosted = self.server(), self.server()
        aa._write("UPDATE agent_sessions SET hosted_run = 'hosted-1' WHERE id = ?", (hosted,))
        self.store.show()
        for sid in (own, hosted):
            self.end(sid, self.now)
        live_stores.forget()
        self.assertEqual([session['id'] for session in aa.unsettled()], [own])
        self.assertEqual(self.page()[self.store.session]['served_by'], own)

    def test_a_conversation_used_again_is_counted_once_today_and_anew_in_history(self):
        noon = time.mktime((*time.localtime(self.began)[:3], 12, 0, 0, 0, 0, -1))  # one day, in every time zone
        shift, self.began = round((noon - self.began) * 1000), noon
        self.server()
        self.store.show(shift=shift)
        self.now = self.began + 3600
        self.assertEqual(self.page()[self.store.session]['tokens']['output'], 60)
        self.store.show(shift=shift + 4_000_000, turn=1)
        self.now = self.began + 4020
        [card] = self.live(self.now)
        self.assertEqual(card['state'], 'waiting')
        [today] = agents_live.live(self.now)['today']
        self.assertEqual((today['client'], today['output']), ('opencode', 120), 'both turns, each once')
        self.now += 3600
        self.assertEqual(self.page()[self.store.session]['tokens']['output'], 120)

    def test_the_report_for_needs_you_reads_them_too(self):
        self.server()
        self.store.show(1)
        self.assertEqual(agents_live.answer_report(self.began + 3)['agents'], [])


class ReaderTests(unittest.TestCase):
    def test_tools_are_named_as_the_rules_read_them(self):
        named = lambda client, name, **given: lt.classify(*lt.exported_tool(client, {'name': name, 'input': given}))['label']
        self.assertEqual(named('opencode', 'imprint_task_edit'), 'Updating the Board')
        self.assertEqual(named('opencode', 'edit', filePath='/w/src/cart.py'), 'Editing cart.py')
        self.assertEqual(named('opencode', 'subagent', description='x'), 'Delegating')
        self.assertEqual(named('grok', 'CallDynamicTool', namespace='imprint', toolName='search', arguments={}), 'Searching Istaryo Imprint')
        self.assertEqual(named('grok', 'CallMcpTool', server='imprint', toolName='store', arguments={}), 'Saving to Istaryo Imprint')
        self.assertEqual(named('grok', 'StrReplace', path='/w/src/cart.py'), 'Editing cart.py')
        self.assertEqual(lt.asked('AskQuestion', {'questions': [{'prompt': 'Which?', 'options': [{'id': 'a', 'label': 'Red'}]}]}),
                         {'question': 'Which?', 'options': ['Red']})


if __name__ == '__main__':
    unittest.main()
