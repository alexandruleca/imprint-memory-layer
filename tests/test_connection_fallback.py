"""The model on this computer answers while a connection is away (ADR 0503)."""
import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import openai

from imprint import chat, chat_store, cli_summarize, config_schema, connections, tool_formats
from model_server import ModelServer
from test_chat_stream import LocalModel, llama_binding
from test_connections import KEY, ConnectionCase

ASLEEP = [{'id': 'big', 'asleep': True}]


def closed_port():
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        return f'http://127.0.0.1:{free.getsockname()[1]}/v1'


class FallbackCase(ConnectionCase):
    """A connection, and a downloaded local model that says "From here."."""
    local_ready = loadable = True

    def setUp(self):
        super().setUp()
        self.addCleanup(chat_store._close_all)
        self.local = LocalModel(*[['From here.']] * 5)
        self.loads = []

        def load(download=True):
            self.assertFalse(download and chat._is_remote_provider(), 'standing in never downloads')
            self.loads.append(1)
            return (self.local, None) if self.loadable else (None, 'damaged file')
        for patcher in (patch.object(chat, '_local_ready', lambda: self.local_ready), patch.object(chat, 'load_model', load),
                        patch.object(chat, '_local_format', lambda llm: (None, None)), patch.object(chat, '_llm', None),
                        patch.object(chat, '_model_missing', lambda: False),
                        patch.object(connections, '_sleepers', set()), patch.object(connections, '_waking', {}), llama_binding(),
                        patch('imprint.mlx_runtime.enabled', new=lambda: False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, **options):
        return list(chat.stream_reply([], 'What did we decide?', **options))

    def assert_local(self, events, why):
        notes = [event['text'] for event in events if event['type'] == 'fallback']
        self.assertEqual(len(notes), 1, events)
        self.assertIn(why, notes[0])
        self.assertIn('the model on this computer answered', notes[0])
        self.assertEqual(events[-2:], [{'type': 'assistant_message', 'text': 'From here.'}, {'type': 'done'}])

    def assert_refused(self, events, why):
        self.assertEqual(self.loads, [])
        self.assertEqual([event['type'] for event in events if event['type'] in ('fallback', 'token')], [])
        self.assertEqual(events[-2]['type'], 'error')
        self.assertIn(why, events[-2]['error'])


class ChatFallbackTests(FallbackCase):
    def test_an_unreachable_server_is_stood_in_for_in_chat_and_echo(self):
        self.add(closed_port(), use=['chat'])
        for options in ({}, {'read_only': True, 'spoken': True}):
            with self.subTest(options):
                self.assert_local(self.ask(**options), 'Home server could not be reached at 127.0.0.1')

    def test_an_overloaded_server_is_stood_in_for(self):
        for status in (502, 503, 504):
            with self.subTest(status), ModelServer(replies=[status]) as server:
                found = self.add(server.url, name=f'Server {status}', use=['chat'])
                self.assert_local(self.ask(), f'answered with error {status}')
                connections.remove(found.id)

    def test_a_silent_server_is_stood_in_for_and_its_late_answer_ignored(self):
        with ModelServer(replies=['Too late.'], delay=1.5) as server:
            self.add(server.url, use=['chat'])
            with patch.object(chat, '_cfg', self.config({'chat.fallback_after_sec': 0.3})), \
                 patch.object(chat, '_prompt_tokens', lambda *_: 100):
                self.assert_local(self.ask(), 'did not answer in time')

    def config(self, changes):
        real = chat._cfg
        return lambda key: changes[key] if key in changes else real(key)

    def test_a_server_gets_longer_for_a_longer_prompt(self):
        with ModelServer(replies=['In time.'], delay=.6) as server:
            self.add(server.url, use=['chat'])
            with patch.object(chat, '_cfg', self.config({'chat.fallback_after_sec': .1})), \
                 patch.object(chat, '_prompt_tokens', lambda *_: 5000):
                self.assertEqual(self.ask()[-2]['text'], 'In time.')

    def test_a_refusal_is_an_error_and_never_falls_back(self):
        for replies, key, why in (([404], KEY, 'no model named'), ([400], KEY, 'error 400'), ([429], KEY, 'limit'), ([500], KEY, 'error 500'),
                                  (['x'], 'wrong', 'refused the key')):
            with self.subTest(why), ModelServer(key=KEY, replies=replies) as server:
                found = self.add(server.url, key=key, use=['chat'])
                self.assert_refused(self.ask(), why)
                connections.remove(found.id)

    def test_a_connection_lost_after_text_is_reported_not_restarted(self):
        with ModelServer(replies=['One two three'], cut_after=2) as server:
            self.add(server.url, use=['chat'])
            events = self.ask()
            self.assertEqual(''.join(event['text'] for event in events if event['type'] == 'token'), 'One ')
            self.assertEqual((events[-2]['type'], self.loads), ('error', []))
            self.assertIn('was lost before the answer was finished', events[-2]['error'])
            self.assertNotIn('fallback', [event['type'] for event in events])

    def test_a_lookup_already_made_is_kept_when_the_server_goes_away(self):
        ran = []

        def run(name, args, *_):
            ran.append(name)
            return 'We chose SQLite.'
        with ModelServer(replies=[{'name': 'search', 'args': {'query': 'database'}}, 503]) as server, patch.object(chat, '_run_tool', run), \
             patch.object(chat, '_local_format', lambda llm: (tool_formats.FORMATS['qwen-xml'], None)):
            self.add(server.url, use=['chat'])
            events = self.ask()
            self.assert_local(events, 'error 503')
            self.assertEqual(ran, ['search'])
            # The local model reads what the server's lookup found, under an id its template accepts.
            asked = json.dumps(self.local.requests[-1])
            self.assertIn('We chose SQLite.', asked)
            self.assertIn('past00000', asked)
            self.assertNotIn('call-1', asked)

    def test_a_local_model_without_tool_calls_answers_from_what_was_found(self):
        with ModelServer(replies=[{'name': 'search', 'args': {'query': 'database'}}, 503]) as server, \
             patch.object(chat, '_run_tool', lambda *_: 'We chose SQLite.'):
            self.add(server.url, use=['chat'])
            events = self.ask()
            self.assert_local(events, 'error 503')
            asked = self.local.requests[-1]
            self.assertIn('We chose SQLite.', asked['messages'][-1]['content'])
            self.assertEqual({message['role'] for message in asked['messages']}, {'system', 'user'})

    def finish(self, replies, **server):
        """A reply whose research ends after one lookup; the next request is for its final answer."""
        with ModelServer(replies=[{'name': 'search', 'args': {'query': 'database'}}, *replies], **server) as server, \
             patch.object(chat, '_run_tool', lambda *_: 'We chose SQLite.'), \
             patch('imprint.chat_research.ResearchBudget.reason', lambda budget: 'tokens' if len(server.chats) else None):
            found = self.add(server.url, use=['chat'])
            events = self.ask()
            connections.remove(found.id)
            self.assertNotIn('tools', server.chats[-1])
            return events

    def test_a_server_that_goes_away_before_the_final_answer_is_stood_in_for(self):
        events = self.finish([503])
        self.assert_local(events, 'error 503')
        self.assertEqual(len([event for event in events if event.get('code') == 'research_complete']), 1)
        self.assertIn('We chose SQLite.', self.local.requests[-1]['messages'][-1]['content'])

    def test_a_server_silent_before_the_final_answer_is_stood_in_for(self):
        with patch.object(chat, '_cfg', self.config({'chat.fallback_after_sec': 1})), patch.object(chat, '_prompt_tokens', lambda *_: 100):
            self.assert_local(self.finish(['Too late.'], delay=2.5, trouble_from=1), 'did not answer in time')

    def test_a_server_that_refuses_the_final_answer_is_named_beside_what_was_found(self):
        for status, why in ((401, 'refused the key'), (404, 'no model named'), (429, 'limit is reached'), (500, 'error 500')):
            with self.subTest(status):
                events = self.finish([status])
                self.assertEqual((self.loads, events[-2]['type']), ([], 'error'))
                self.assertIn(why, events[-2]['error'])
                self.assertIn('We chose SQLite.', ''.join(event['text'] for event in events if event['type'] == 'token'))

    def test_a_final_answer_that_breaks_off_keeps_its_text(self):
        events = self.finish(['SQLite it was'], cut_after=2, trouble_from=1)
        said = ''.join(event['text'] for event in events if event['type'] == 'token')
        self.assertEqual(self.loads, [])
        self.assertTrue(said.startswith('SQLite '))
        self.assertIn('cut short', said)
        self.assertIn('was lost before the answer was finished', events[-2]['error'])

    def test_an_address_where_nothing_answers_is_given_up_on_soon(self):
        limits = []
        with patch.object(connections, 'complete', side_effect=lambda api, **request: limits.append(request['timeout']) or 1 / 0):
            self.add('http://127.0.0.1:9/v1', use=['chat'])
            with patch.object(connections, 'reach', lambda *_: 'ready'):
                self.ask()
        self.assertEqual(limits[0].connect, connections.CONNECT_TIMEOUT)
        self.assertGreater(limits[0].read, connections.CONNECT_TIMEOUT)

    def quick(self, seconds):
        return (patch.object(chat, '_cfg', self.config({'chat.fallback_after_sec': seconds})), patch.object(chat, '_prompt_tokens', lambda *_: 100))

    def test_a_limit_the_server_asks_to_wait_out_is_an_error_at_once(self):
        with ModelServer(replies=[429], retry_after=50) as server:
            self.add(server.url, use=['chat'])
            started = time.monotonic()
            self.assert_refused(self.ask(), 'limit is reached')
            self.assertLess(time.monotonic() - started, 10)
            self.assertEqual(len(server.chats), 1)

    def test_silence_after_the_first_thought_counts_too(self):
        config, tokens = self.quick(1)
        with ModelServer(replies=['Never said.'], stall_after=1) as server, config, tokens:
            self.add(server.url, use=['chat'])
            self.assert_local(self.ask(), 'did not answer in time')

    def test_a_server_that_thinks_for_long_is_waited_for(self):
        config, tokens = self.quick(1)
        with ModelServer(replies=['Done thinking.'], thoughts=8, pause=.2) as server, config, tokens, patch.object(chat, '_STILL_WAITING', .3):
            self.add(server.url, use=['chat'])
            events = self.ask()
        self.assertEqual((events[-2]['text'], self.loads), ('Done thinking.', []))
        self.assertTrue(any('Waiting for Home server' in event['text'] for event in events if event['type'] == 'analysis'))

    def test_a_silent_wait_says_so_before_this_computer_answers(self):
        config, tokens = self.quick(1)
        with ModelServer(replies=['Too late.'], delay=2) as server, config, tokens, patch.object(chat, '_STILL_WAITING', .3):
            self.add(server.url, use=['chat'])
            kinds = [event['type'] for event in self.ask()]
        self.assertLess(kinds.index('analysis'), kinds.index('fallback'))

    def test_a_silent_wait_with_nothing_to_stand_in_says_so_and_names_the_connection(self):
        self.local_ready = False
        limits = {'chat.research_timeout_sec': 1}
        with ModelServer(replies=['Too late.'], delay=3) as server, patch.object(chat, '_cfg', self.config(limits)), \
             patch.object(chat, '_STILL_WAITING', .3):
            self.add(server.url, use=['chat'])
            events = self.ask()
            self.assertEqual(len(server.chats), 1)
        self.assertTrue(any('Waiting for Home server' in event['text'] for event in events if event['type'] == 'analysis'))
        self.assertIn('Home server did not answer in time', events[-2]['error'])

    def test_a_silent_server_is_asked_once_whichever_limit_notices_first(self):
        self.local_ready = False
        self.add(closed_port(), use=['chat'])
        request = httpx.Request('POST', 'http://127.0.0.1/v1/chat/completions')
        for error in (connections.Silent('nothing arrived at all'), openai.APITimeoutError(request)):
            asked = []

            def turn(*_, deadline, **__):
                # Both limits end with the reply's time: the wait's own, and the one the request was sent with.
                asked.append(1)
                if len(asked) == 1:
                    time.sleep(max(0, deadline - time.monotonic()))
                raise error
                yield
            with self.subTest(type(error).__name__), patch.object(chat, '_remote_turn', turn), \
                 patch.object(chat, '_cfg', self.config({'chat.research_timeout_sec': 1})):
                events = self.ask()
                self.assertEqual(len(asked), 1)
                self.assertIn('Home server did not answer in time', events[-2]['error'])

    def test_a_local_model_that_says_nothing_is_an_error(self):
        self.local = LocalModel([], [])
        self.add(closed_port(), use=['chat'])
        events = self.ask()
        self.assertNotIn('fallback', [event['type'] for event in events])
        self.assertIn('could not be reached at 127.0.0.1, and the model on this computer gave no answer', events[-2]['error'])

    def test_a_local_model_that_does_not_load_is_never_said_to_have_answered(self):
        self.loadable = False
        self.add(closed_port(), use=['chat'])
        events = self.ask()
        self.assertNotIn('fallback', [event['type'] for event in events])
        self.assertIn('cannot be reached', events[-2]['error'])
        with ModelServer(models=ASLEEP, replies=['Hi', 'Awake now.']) as server:
            self.add(server.url, name='Sleeper', use=['chat'])
            self.assertEqual(self.ask()[-2]['text'], 'Awake now.')

    def test_a_local_model_that_fails_says_why_it_was_asked(self):
        self.add(closed_port(), use=['chat'])
        with patch.object(self.local, 'generate', side_effect=RuntimeError('out of memory')):
            events = self.ask()
        self.assertNotIn('fallback', [event['type'] for event in events])
        self.assertIn('could not be reached', events[-2]['error'])
        self.assertIn('out of memory', events[-2]['error'])

    def test_off_or_without_a_downloaded_model_it_is_an_error(self):
        self.add(closed_port(), use=['chat'])
        self.local_ready = False
        self.assert_refused(self.ask(), 'cannot be reached')
        self.local_ready = True
        config_schema.set_value('chat.fallback', 'false')
        self.assert_refused(self.ask(), 'cannot be reached')

    def test_the_local_model_never_falls_back_to_a_connection(self):
        with ModelServer(replies=['From there.']) as server:
            self.add(server.url)
            with patch.object(self.local, 'generate', side_effect=ConnectionError('broken')):
                self.assertIn('broken', self.ask()[-2]['error'])
            self.assertEqual(server.requests, [])

    def test_one_connection_never_falls_back_to_another(self):
        self.local_ready = False
        with ModelServer(replies=['From another.']) as other:
            self.add(closed_port(), use=['chat'])
            self.add(other.url, name='Another')
            self.assert_refused(self.ask(), 'cannot be reached')
            self.assertEqual(other.requests, [])

    def test_a_stop_is_noticed_while_the_server_is_silent(self):
        with ModelServer(replies=['Late.'], delay=3) as server:
            self.add(server.url, use=['chat'])
            stop = threading.Event()
            threading.Timer(.3, stop.set).start()
            started = time.monotonic()
            self.assertEqual([event for event in self.ask(cancel_event=stop) if event['type'] in ('token', 'error', 'fallback')], [])
            self.assertLess(time.monotonic() - started, 2.5)


class SleepTests(FallbackCase):
    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, 'never happened')
            time.sleep(.02)

    def test_a_sleeping_server_is_woken_while_this_computer_answers(self):
        with ModelServer(key=KEY, models=ASLEEP) as server:
            self.add(server.url, key=KEY, use=['chat'])
            self.assert_local(self.ask(), 'was asleep and is waking up')
            self.wait_for(lambda: server.chats)
            self.assertEqual((server.chats[0]['max_tokens'], len(server.chats)), (1, 1))
            # It never gets the question it did not answer.
            self.assertNotIn('What did we decide?', json.dumps(server.chats))

    def test_without_a_local_model_it_is_waited_for(self):
        self.local_ready = False
        with ModelServer(models=ASLEEP, replies=['Hi', 'Awake now.'], delay=.2) as server:
            self.add(server.url, use=['chat'])
            events = self.ask()
            self.assertIn('Waking Home server', next(event['text'] for event in events if event['type'] == 'analysis'))
            self.assertEqual(events[-2]['text'], 'Awake now.')

    def test_several_wakes_are_one_request(self):
        with ModelServer(models=ASLEEP, delay=.5) as server:
            found = self.add(server.url)
            jobs = {id(connections.wake(found)) for _ in range(5)}
            self.assertEqual(len(jobs), 1)
            self.assertTrue(connections.wake(found).done.wait(10))
            self.assertEqual(len(server.chats), 1)

    def test_warming_asks_only_a_server_that_says_it_is_asleep(self):
        for listed, asked in ((ASLEEP, 1), ([{'id': 'big', 'asleep': False}], 0), ([{'id': 'big'}], 0)):
            with self.subTest(listed), ModelServer(models=listed) as server:
                found = self.add(server.url, name=f'Server {server.url}')
                connections.warm(found)
                self.wait_for(lambda: server.requests)
                self.wait_for(lambda: not any(thread.name in ('warm-model', 'wake-model') for thread in threading.enumerate()))
                self.assertEqual(len(server.chats), asked)

    def test_each_sleeping_model_of_one_server_is_woken(self):
        with ModelServer(models=[{'id': name, 'asleep': True} for name in ('big', 'small')], delay=.3) as server:
            jobs = [connections.wake(self.add(server.url, name=name, model=name)) for name in ('big', 'small')]
            self.assertTrue(all(job.done.wait(10) for job in jobs))
            self.assertEqual(sorted(chat['model'] for chat in server.chats), ['big', 'small'])

    def test_a_public_server_is_not_looked_at_before_each_question(self):
        found = connections.Connection('a', 'x', 'server', 'https://models.example.com/v1', 'm')
        with patch.object(connections, 'models', side_effect=AssertionError('looked')):
            self.assertEqual(connections.reach(found), 'ready')
            self.assertEqual(connections.reach(connections.Connection('b', 'y', 'openai', 'https://api.openai.com/v1', 'm')), 'ready')
            connections._sleepers.add(found.url)
            with self.assertRaises(AssertionError):
                connections.reach(found)


class ReadyTests(unittest.TestCase):
    """What counts as a model this computer can answer with."""
    def test_only_a_model_that_is_there_counts_and_standing_in_never_downloads_one(self):
        from pathlib import Path
        for there in (True, False):
            path = Path(__file__ if there else 'nowhere.gguf')
            with self.subTest(there), patch.object(chat, '_resolve_local_model_path', lambda: (path, None)), \
                 patch.object(chat, '_model_source', lambda: {'path': str(path)}):
                self.assertEqual(chat._local_ready(), there)
        with patch.object(chat, '_resolve_local_model_path', lambda: (Path('nowhere.gguf'), None)), patch.object(chat, '_llm', None), \
             patch.object(chat, '_llama', lambda: object()), patch.object(chat, 'download_model', side_effect=AssertionError('downloaded')):
            self.assertEqual(chat.load_model(download=False), (None, 'the local model is not downloaded'))


class RecordTests(FallbackCase):
    def test_chat_history_keeps_which_model_answered(self):
        from imprint import api
        self.add(closed_port(), use=['chat'])
        sid = chat_store.create_session('default')
        list(api._chat_events(sid, [], 'hi', 'default'))
        message = chat_store.get_messages(sid)[-1]
        self.assertEqual(message['content'], 'From here.')
        self.assertIn('the model on this computer answered', message['note'])

    def test_a_chat_database_from_before_gains_the_column(self):
        sid = chat_store.create_session('default')
        conn = chat_store._get_conn('default')
        conn.execute('ALTER TABLE chat_messages DROP COLUMN note')
        conn.commit()
        chat_store._close_all()
        chat_store.append_message(sid, role='assistant', content='old', workspace='default')
        self.assertIsNone(chat_store.get_messages(sid, 'default')[-1]['note'])


class RecapFallbackTests(FallbackCase):
    def recap(self, ready=True):
        with patch.object(cli_summarize, '_local_ready', lambda: ready), \
             patch('imprint.tagger._load_tagger_model', return_value=(self.local, None)), \
             patch('imprint.local_llm.complete', return_value='{"summary": "here"}'):
            return cli_summarize._call_summarizer_llm('USER:\nhi')

    def test_an_unreachable_server_leaves_the_recap_to_this_computer(self):
        self.add(closed_port(), use=['recaps'])
        self.assertEqual(self.recap(), '{"summary": "here"}')
        with self.assertRaisesRegex(RuntimeError, 'cannot be reached'):
            self.recap(ready=False)
        config_schema.set_value('summarizer.fallback', 'false')
        with self.assertRaisesRegex(RuntimeError, 'cannot be reached'):
            self.recap()

    def test_a_silent_server_is_asked_once_and_a_slow_one_is_heard_out(self):
        with ModelServer(replies=['{"summary": "there"}'], delay=1) as server, patch.object(connections, 'WAKE_TIMEOUT', .3):
            found = self.add(server.url, use=['recaps'])
            self.assertEqual(self.recap(), '{"summary": "here"}')
            self.assertEqual(len(server.chats), 1)
            connections.remove(found.id)
        with ModelServer(replies=['{"summary": "from there"}'], pause=.2) as server, patch.object(connections, 'WAKE_TIMEOUT', .5):
            self.add(server.url, use=['recaps'])
            self.assertEqual(self.recap().strip(), '{"summary": "from there"}')

    def test_a_silent_server_holds_no_recap_for_longer_when_nothing_stands_in(self):
        with ModelServer(replies=['late'], delay=1) as server, patch.object(connections, 'WAKE_TIMEOUT', .3):
            self.add(server.url, use=['recaps'])
            with self.assertRaisesRegex(RuntimeError, 'did not answer in time'):
                self.recap(ready=False)
            self.assertEqual(len(server.chats), 1)

    def test_a_recap_that_breaks_off_is_written_here_from_the_start(self):
        with ModelServer(replies=['{"summary": "half of it"}'], cut_after=3) as server:
            self.add(server.url, use=['recaps'])
            self.assertEqual(self.recap(), '{"summary": "here"}')

    def test_a_refused_key_does_not(self):
        with ModelServer(key=KEY) as server:
            self.add(server.url, key='wrong', use=['recaps'])
            with self.assertRaisesRegex(RuntimeError, 'refused the key'):
                self.recap()


if __name__ == '__main__':
    unittest.main()
