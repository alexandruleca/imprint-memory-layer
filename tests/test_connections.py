"""Model connections: the person's own servers and company APIs, and who uses them (imprint/connections.py)."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dashboard_client import person_headers
from imprint import chat, cli_summarize, config_schema, config_simple, connections
from model_server import ModelServer

KEY = 'sk-test-0123456789abcdef'


class Keychain:
    """A keychain in memory; ``broken`` refuses everything."""
    priority = 5

    def __init__(self, broken=False):
        self.kept, self.broken = {}, broken

    def _open(self):
        if self.broken:
            raise RuntimeError('locked')

    def set_password(self, service, name, key):
        self._open()
        self.kept[service, name] = key

    def get_password(self, service, name):
        self._open()
        return self.kept.get((service, name))

    def delete_password(self, service, name):
        self._open()
        del self.kept[service, name]


class ConnectionCase(unittest.TestCase):
    """A data directory of its own, and never the machine's real keychain."""
    keychain = None

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        env = {name: value for name, value in os.environ.items()
               if not name.startswith('IMPRINT_') and not name.endswith('_API_KEY')}
        for patcher in (patch.dict(os.environ, {**env, 'IMPRINT_DATA_DIR': directory.name}, clear=True),
                        patch.object(connections, '_keychain', lambda: self.keychain),
                        patch.object(connections, '_ways', {})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, url='http://10.0.0.5:8000/v1', **fields):
        return connections.save({'name': 'Home server', 'url': url, 'model': 'big', **fields})

    def everything_on_disk_but_keys(self):
        return ''.join(path.read_text() for path in self.data.glob('*.json') if path.name != 'connection-keys.json')


class ListTests(ConnectionCase):
    def test_a_key_is_kept_apart_from_the_list_and_never_shown(self):
        found = self.add(key=KEY)
        self.assertEqual((found.key_in, connections.key_of(found)), ('file', KEY))
        self.assertNotIn(KEY, self.everything_on_disk_but_keys())
        self.assertNotIn(KEY[-4:], json.dumps(connections.public(found)))
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE((self.data / 'connection-keys.json').stat().st_mode), 0o600)

    def test_the_system_keychain_holds_the_key_where_there_is_one(self):
        self.keychain = Keychain()
        found = self.add(key=KEY)
        self.assertEqual((found.key_in, connections.key_of(found)), ('keychain', KEY))
        self.assertFalse((self.data / 'connection-keys.json').exists())
        connections.remove(found.id)
        self.assertEqual(self.keychain.kept, {})

    def test_a_keychain_that_refuses_the_key_leaves_it_in_the_file(self):
        self.keychain = Keychain(broken=True)
        self.assertEqual(self.add(key=KEY).key_in, 'file')

    def test_a_key_in_a_locked_keychain_is_neither_replaced_elsewhere_nor_forgotten(self):
        self.keychain = Keychain()
        found = self.add(key=KEY, use=['chat'])
        self.keychain.broken = True
        for act in (lambda: connections.save({'key': 'sk-new'}, found.id), lambda: connections.save({'key': ''}, found.id),
                    lambda: connections.remove(found.id)):
            with self.assertRaisesRegex(ValueError, 'Unlock it'):
                act()
        self.assertFalse((self.data / 'connection-keys.json').exists())
        self.assertEqual(connections.chosen('chat'), found)  # nothing was half done
        self.keychain.broken = False
        connections.remove(found.id)
        self.assertEqual(self.keychain.kept, {})

    def test_a_connection_copied_from_another_computer_can_be_removed_or_given_a_key(self):
        self.keychain = Keychain()
        found = self.add(key=KEY)
        self.keychain.kept.clear()
        self.assertEqual(connections.key_of(connections.save({'key': 'sk-here'}, found.id)), 'sk-here')
        self.keychain.kept.clear()
        connections.remove(found.id)
        self.assertEqual(connections.every(), [])

    def test_a_key_is_not_left_behind_when_the_list_cannot_be_written(self):
        self.keychain = Keychain()
        with patch.object(connections, '_store', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.add(key=KEY)
        self.assertEqual(self.keychain.kept, {})
        # Nor is the key it had lost, when its address and key were being changed.
        found = self.add(key=KEY)
        with patch.object(connections, '_store', side_effect=OSError('disk full')), self.assertRaises(OSError):
            connections.save({'url': 'http://10.0.0.6:8000/v1', 'key': 'sk-for-six'}, found.id)
        self.assertEqual((list(self.keychain.kept.values()), connections.key_of(connections.get(found.id))), ([KEY], KEY))

    def test_a_key_that_cannot_be_deleted_keeps_the_connection_as_it_was(self):
        self.keychain = Keychain()
        found = self.add(key=KEY)
        real = self.keychain.delete_password

        def stuck(service, name):
            if '10.0.0.5' in name:
                raise RuntimeError('locked')
            real(service, name)
        with patch.object(self.keychain, 'delete_password', stuck), self.assertRaisesRegex(ValueError, 'Unlock it'):
            connections.save({'url': 'http://10.0.0.6:8000/v1', 'key': 'sk-for-six'}, found.id)
        self.assertEqual((connections.get(found.id), list(self.keychain.kept.values())), (found, [KEY]))

    def test_a_key_the_keychain_no_longer_gives_is_asked_for_again(self):
        self.keychain = Keychain()
        found = self.add(key=KEY)
        self.keychain.broken = True
        with self.assertRaisesRegex(connections.KeyUnavailable, 'Unlock it'):
            connections.key_of(found)

    def test_editing_keeps_replaces_or_removes_the_key(self):
        found = self.add(key=KEY)
        renamed = connections.save({'name': 'Attic'}, found.id)
        self.assertEqual((renamed.name, renamed.url, connections.key_of(renamed)), ('Attic', found.url, KEY))
        self.assertEqual(connections.key_of(connections.save({'key': 'sk-other'}, found.id)), 'sk-other')
        self.assertEqual(connections.key_of(connections.save({'key': ''}, found.id)), '')
        self.assertEqual(len(connections.every()), 1)

    def test_a_saved_key_never_follows_the_address_to_another_server(self):
        found = self.add(key=KEY)
        with self.assertRaisesRegex(ValueError, 'enter the key again'):
            connections.save({'url': 'http://10.0.0.6:8000/v1'}, found.id)
        self.assertEqual(connections.get(found.id).url, found.url)
        # Another path on the same server is the same server.
        self.assertEqual(connections.key_of(connections.save({'url': 'http://10.0.0.5:8000/api/v1'}, found.id)), KEY)
        with ModelServer() as other:
            connections.check({'url': other.url}, found.id)
            self.assertEqual([key for _, key, _ in other.requests], [''])

    def test_a_new_key_is_never_found_by_whoever_still_has_the_old_address(self):
        for chain in (None, Keychain()):
            with self.subTest(chain):
                self.keychain = chain
                before = self.add(name=f'Server {bool(chain)}', key=KEY)
                after = connections.save({'url': 'http://10.0.0.6:8000/v1', 'key': 'sk-for-six'}, before.id)
                self.assertEqual(connections.key_of(after), 'sk-for-six')
                with self.assertRaisesRegex(connections.KeyUnavailable, 'If you just changed the connection, ask again'):
                    connections.key_of(before)
                connections.remove(after.id)
                kept = chain.kept if chain else json.loads((self.data / 'connection-keys.json').read_text())
                self.assertEqual(kept, {})  # the key for the old address went when it changed

    def test_bad_entries_are_refused_in_plain_words(self):
        for fields, said in (({'url': 'ftp://x/v1'}, 'http'), ({'url': 'http://me:pw@x/v1'}, 'own field'), ({'url': 'http://x/v1?key=1'}, 'own field'),
                             ({'url': 'http://x:port/v1'}, 'not valid'), ({'url': ''}, 'address'), ({'name': ' '}, 'name'), ({'model': ''}, 'model'),
                             ({'key': 'two words'}, 'key'), ({'context': 12}, 'context'), ({'max_tokens': 60000}, 'half'), ({'kind': 'x'}, 'kind'),
                             ({'use': ['x']}, 'use'), ({'use': [['chat']]}, 'use'), ({'use': 'chat'}, 'use')):
            with self.subTest(fields), self.assertRaisesRegex(ValueError, f'(?i){said}'):
                self.add(**{'url': 'http://x/v1', **fields})
        self.assertEqual(connections.every(), [])
        self.add()
        with self.assertRaisesRegex(ValueError, 'already'):
            self.add(name='home SERVER')

    def test_a_dispatched_session_changes_and_tests_nothing(self):
        found = self.add(key=KEY)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r-1'}):
            for act in (lambda: self.add(name='Other'), lambda: connections.remove(found.id), lambda: connections.check({}, found.id)):
                with self.assertRaises(PermissionError):
                    act()

    def test_removing_one_in_use_sends_its_jobs_back_to_this_computer(self):
        found = self.add(use=['chat', 'recaps'])
        self.assertEqual(connections.used_by(found.id), ['chat', 'recaps'])
        self.assertEqual(connections.remove(found.id), ['chat', 'recaps'])
        self.assertEqual(config_schema.resolve('chat.provider')[0], 'local')
        self.assertEqual(config_schema.resolve('summarizer.provider')[0], 'local')

    def test_a_company_uses_its_environment_variable_without_a_key_of_its_own(self):
        found = connections.save({'kind': 'anthropic', 'name': 'Claude', 'model': 'claude-x', 'url': 'http://elsewhere/v1'})
        self.assertEqual(found.url, 'https://api.anthropic.com/v1')
        self.assertEqual(connections.key_of(found), '')
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'from-env'}):
            self.assertEqual(connections.key_of(found), 'from-env')
            self.assertEqual(connections.public(found)['key_from_env'], 'ANTHROPIC_API_KEY')

    def test_an_unencrypted_address_outside_the_persons_networks_is_marked(self):
        for host, exposed in (('10.8.0.1', False), ('192.168.1.9', False), ('100.101.102.103', False), ('localhost', False), ('bedrock', False),
                              ('nas.local', False), ('[::1]', False), ('8.8.8.8', True), ('models.example.com', True)):
            with self.subTest(host):
                found = connections.Connection('a', 'x', 'server', f'http://{host}:8000/v1', 'm')
                self.assertIs(connections.public(found)['exposed'], exposed)

    def test_a_list_that_cannot_be_read_is_not_overwritten(self):
        (self.data / 'connections.json').write_text('{broken')
        with self.assertRaises(ValueError):
            self.add()
        self.assertEqual((self.data / 'connections.json').read_text(), '{broken')
        # Chat says so, and answers with nothing else.
        config_schema.set_value('chat.provider', 'connection')
        self.assertIn('cannot be used', chat.status()['error'])
        self.assertEqual([event['type'] for event in chat.stream_reply([], 'hi')], ['error', 'done'])


class CheckTests(ConnectionCase):
    def test_it_lists_the_models_and_says_what_is_wrong(self):
        with ModelServer(key=KEY, models=[{'id': 'big', 'context_length': 524288, 'asleep': True}, {'id': 'small'}]) as server:
            good = connections.check({'url': server.url, 'key': KEY, 'model': 'big'})
            self.assertTrue(good['ok'])
            self.assertIn('asleep', good['text'])
            self.assertEqual(good['models'], [{'id': 'big', 'context': 524288}, {'id': 'small', 'context': None}])
            self.assertIn('refused the key', connections.check({'url': server.url, 'key': 'wrong'})['text'])
            self.assertIn('needs a key', connections.check({'url': server.url})['text'])
            self.assertIn('no model named huge', connections.check({'url': server.url, 'key': KEY, 'model': 'huge'})['text'])
            self.assertIn('/v1', connections.check({'url': server.url.removesuffix('/v1'), 'key': KEY})['text'])
        self.assertIn('Nothing answers', connections.check({'url': server.url, 'key': KEY})['text'])

    def test_anthropic_is_asked_its_own_way_and_a_company_by_its_key(self):
        for kind, header, value in (('anthropic', 'x-api-key', KEY), ('openai', 'authorization', f'Bearer {KEY}'),
                                    ('gemini', 'authorization', f'Bearer {KEY}')):
            with self.subTest(kind), ModelServer(key=KEY, models=[{'id': 'models/big' if kind == 'gemini' else 'big'}]) as server, \
                 patch.dict(connections.KINDS, {kind: connections.Kind('Company', server.url, 'COMPANY_API_KEY')}):
                self.assertEqual(connections.check({'kind': kind, 'key': KEY, 'model': 'big'})['ok'], True)
                self.assertEqual(server.headers[0].get(header), value)
                self.assertEqual('anthropic-version' in server.headers[0], kind == 'anthropic')
                with patch.dict(os.environ, {'COMPANY_API_KEY': KEY}):
                    self.assertTrue(connections.check({'kind': kind})['ok'])

    def test_a_saved_connection_is_tested_with_its_key(self):
        with ModelServer(key=KEY) as server:
            found = self.add(server.url, key=KEY)
            self.assertTrue(connections.check({}, found.id)['ok'])


class ChatTests(ConnectionCase):
    def ask(self, **options):
        with patch.object(chat, 'load_model', side_effect=AssertionError('the local model was loaded')):
            return list(chat.stream_reply([], 'What did we decide?', **options))

    def test_chat_and_echo_answer_through_the_chosen_connection(self):
        with ModelServer(key=KEY, replies=['We chose SQLite.']) as server:
            self.add(server.url, key=KEY, context=40000, max_tokens=3000, use=['chat'])
            for options in ({}, {'read_only': True, 'spoken': True}):
                with self.subTest(options):
                    events = self.ask(**options)
                    self.assertEqual(events[-2:], [{'type': 'assistant_message', 'text': 'We chose SQLite.'}, {'type': 'done'}])
                    # A model's reasoning is never shown as its answer.
                    self.assertNotIn('Let me think', json.dumps(events))
            self.assertEqual({key for _, key, _ in server.requests}, {KEY})
            asked = server.chats[0]
            self.assertEqual((asked['model'], asked['max_tokens'], asked['stream']), ('big', 3000, True))
            self.assertIn('search', [tool['function']['name'] for tool in asked['tools']])
            self.assertNotIn('locally and offline', asked['messages'][0]['content'])
            status = chat.status()
            self.assertEqual((status['connection'], status['model'], status['model_ready'], status['error']), ('Home server', 'big', True, None))

    def test_a_refused_key_and_an_unknown_model_are_said_plainly(self):
        with ModelServer(key=KEY, replies=[404]) as server:
            found = self.add(server.url, key='wrong', use=['chat'])
            self.assertIn('Home server refused the key', self.ask()[-2]['error'])
            connections.save({'key': KEY}, found.id)
            self.assertIn('no model named big', self.ask()[-2]['error'])

    def test_a_redirect_is_refused_and_nothing_is_sent_on(self):
        with ModelServer() as elsewhere, ModelServer() as server:
            server.redirect = elsewhere.url
            found = self.add(server.url, key=KEY, use=['chat'])
            self.assertIn('answered with error 307', self.ask()[-2]['error'])
            said = connections.check({}, found.id)
            self.assertIn(elsewhere.url.removesuffix('/v1'), said['text'])
            self.assertEqual((said['ok'], elsewhere.requests), (False, []))

    def test_a_choice_changed_mid_reply_never_moves_it_to_a_company(self):
        """A connection is kept to the reply's end; an older provider setting ends it. Neither becomes OpenAI."""
        import openai

        def connection(server):
            found = self.add(server.url, use=['chat'])
            return lambda: connections.remove(found.id)

        def older(server):
            config_schema.set_value('chat.provider', 'vllm')
            config_schema.set_value('chat.base_url', server.url)
            return lambda: config_schema.set_value('chat.provider', 'local')
        for choose, ends in ((connection, {'type': 'assistant_message', 'text': 'More.'}), (older, None)):
            with self.subTest(choose.__name__), ModelServer(replies=[{'name': 'search', 'args': {'query': 'x'}}, 'More.']) as server, \
                 patch.dict(os.environ, {'OPENAI_API_KEY': KEY}), patch('openai.OpenAI', wraps=openai.OpenAI) as made:
                change = choose(server)
                with patch.object(chat, '_run_tool', lambda *_: (change(), 'nothing')[1]):
                    last = self.ask()[-2]
                self.assertEqual(last, ends) if ends else self.assertIn('no longer chosen', last['error'])
                self.assertEqual({str(call.kwargs['base_url']) for call in made.call_args_list}, {server.url})

    def test_an_address_and_key_changed_mid_reply_never_meet_the_old_server(self):
        with ModelServer() as new, ModelServer(replies=[{'name': 'search', 'args': {'query': 'x'}}, 'More.']) as old:
            found = self.add(old.url, key=KEY, use=['chat'])
            change = lambda *_: (connections.save({'url': new.url, 'key': 'sk-for-new'}, found.id), 'nothing')[1]
            with patch.object(chat, '_run_tool', change):
                events = self.ask()
            self.assertEqual({key for _, key, _ in old.requests}, {KEY})
            self.assertEqual(new.requests, [])
            self.assertIn('If you just changed the connection, ask again', events[-2]['error'])

    def test_a_connection_that_is_gone_is_an_error_not_another_model(self):
        config_schema.set_value('chat.connection', 'gone')
        config_schema.set_value('chat.provider', 'connection')
        self.assertIn('no longer exists', self.ask()[-2]['error'])
        self.assertIn('no longer exists', chat.status()['error'])

    def test_a_model_that_refuses_a_field_is_asked_its_way(self):
        def refuse(body):
            if 'max_tokens' in body:
                return "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."
            return "Unsupported value: 'temperature'" if 'temperature' in body else None
        with ModelServer(replies=['Yes.'], refuse=refuse) as server:
            self.add(server.url, use=['chat'])
            for tries in (3, 1):  # what it refused is remembered
                before = len(server.chats)
                self.assertEqual(self.ask()[-2]['text'], 'Yes.')
                self.assertEqual(len(server.chats) - before, tries)
            self.assertEqual(server.chats[-1]['max_completion_tokens'], connections.MAX_TOKENS)

    def test_the_settings_that_were_there_before_still_work(self):
        with ModelServer(key=KEY, replies=['Still here.']) as server:
            config_schema.set_value('chat.provider', 'vllm')
            config_schema.set_value('chat.base_url', server.url)
            config_schema.set_value('chat.model', 'big')
            with patch.dict(os.environ, {'IMPRINT_CHAT_API_KEY': KEY}):
                self.assertEqual(self.ask()[-2]['text'], 'Still here.')


class RecapTests(ConnectionCase):
    def test_recaps_authenticate_to_the_connection_and_redact_first(self):
        with ModelServer(key=KEY, replies=['{"summary": "ok"}']) as server:
            self.add(server.url, key=KEY, use=['recaps'])
            secret = 'ghp_' + 'a1B2' * 9
            self.assertEqual(cli_summarize._call_summarizer_llm(f'USER:\nmy token is {secret}'), '{"summary": "ok"}')
            asked = server.chats[0]
            self.assertNotIn(secret, json.dumps(asked))
            self.assertGreaterEqual(asked['max_tokens'], 1500)

    def test_a_refused_key_says_which_connection(self):
        with ModelServer(key=KEY) as server:
            self.add(server.url, key='wrong', use=['recaps'])
            with self.assertRaisesRegex(RuntimeError, 'Home server refused the key'):
                cli_summarize._call_summarizer_llm('USER:\nhi')


class SimpleSettingsTests(ConnectionCase):
    def item(self, id):
        return next(item for group in config_simple.catalog() for item in group['items'] if item['id'] == id)

    def test_a_connection_is_an_option_of_each_job(self):
        found = self.add()
        runs = self.item('assistant-runs')
        self.assertEqual(runs['options'][-1]['label'], 'Home server')
        config_simple.apply('assistant-runs', option=len(runs['options']) - 1)
        self.assertEqual(connections.chosen('chat').id, found.id)
        self.assertEqual(self.item('assistant-runs')['selected'], len(runs['options']) - 1)
        config_schema.set_value('summarizer.enabled', 'true')
        config_simple.apply('tidy-recaps-model', option=1)
        lines = self.item('privacy-leaves')['lines']
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn('Home server (10.0.0.5)', line)
        # Standing in matters, and shows, only while a connection answers.
        config_simple.apply('assistant-fallback', on=False)
        self.assertIs(config_schema.resolve('chat.fallback')[0], False)
        config_simple.apply('assistant-runs', option=0)
        self.assertIsNone(connections.chosen('chat'))
        self.assertNotIn('assistant-fallback', [item['id'] for group in config_simple.catalog() for item in group['items']])


class APITests(ConnectionCase, unittest.IsolatedAsyncioTestCase):
    async def test_the_dashboard_adds_tests_edits_and_removes_without_seeing_the_key(self):
        import httpx
        from imprint.api import app
        answers = []
        with ModelServer(key=KEY) as server:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 1)), base_url='http://127.0.0.1:8420') as bare:
                body = {'name': 'Home server', 'url': server.url, 'model': 'big', 'key': KEY, 'use': ['chat']}
                for refused in (bare.post('/api/connections', json=body), bare.post('/api/connections/test', json=body),
                                bare.put('/api/connections/x', json=body), bare.delete('/api/connections/x')):
                    self.assertEqual((await refused).status_code, 403)
                self.assertEqual(connections.every(), [])
                bare.headers.update(person_headers(app))
                answers.append(await bare.post('/api/connections/test', json=body))
                self.assertTrue(answers[-1].json()['ok'])
                answers.append(await bare.post('/api/connections', json=body))
                id = answers[-1].json()['id']
                answers.append(await bare.post('/api/connections/test', json={'id': id}))
                self.assertTrue(answers[-1].json()['ok'])
                answers.append(await bare.put(f'/api/connections/{id}', json={'name': 'Attic'}))
                for path in ('/api/connections', '/api/config', '/api/settings/simple', '/api/chat/status', '/api/voice/status'):
                    answers.append(await bare.get(path))
                self.assertEqual(answers[-1].json()['chat_connection'], 'Attic')
                self.assertEqual((await bare.put('/api/connections/none', json={'name': 'x'})).status_code, 404)
                self.assertEqual((await bare.post('/api/connections', json={'name': 'y'})).status_code, 400)
                self.assertEqual((await bare.post('/api/connections', content=b'[]')).status_code, 400)
                answers.append(await bare.delete(f'/api/connections/{id}'))
                self.assertEqual((answers[-1].json()['stopped'], answers[-1].json()['connections']), (['chat'], []))
        for answer in answers:
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertNotIn(KEY, answer.text)
            self.assertNotIn(KEY[-8:], answer.text)

    async def test_echo_starts_with_a_connection_and_says_why_it_cannot(self):
        import httpx
        from imprint import voice_api
        from imprint.api import app
        headers = {**person_headers(app), 'origin': 'http://127.0.0.1:8420'}
        with patch.object(voice_api, 'status', return_value={'installed': True, 'supported': True}), \
             patch.object(connections, 'warm') as warm:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 1)), base_url='http://127.0.0.1:8420',
                                         headers=headers) as client:
                found = self.add(use=['chat'])
                self.assertEqual((await client.post('/api/voice/sessions', json={'engine': 'lfm'})).status_code, 200)
                warm.assert_not_called()
                # Opening Echo wakes the server it will ask.
                self.assertEqual((await client.post('/api/voice/sessions', json={'engine': 'chat'})).status_code, 200)
                warm.assert_called_once_with(found)
                # So does opening its window, before any conversation; another site cannot.
                self.assertEqual((await client.post('/api/voice/warm', json={})).status_code, 200)
                self.assertEqual(warm.call_count, 2)
                self.assertEqual((await client.post('/api/voice/warm', json={}, headers={'Origin': 'http://evil.example'})).status_code, 403)
                self.assertEqual(warm.call_count, 2)
                config_schema.set_value('chat.connection', 'gone')
                refused = await client.post('/api/voice/sessions', json={'engine': 'chat'})
                self.assertEqual(refused.status_code, 409)
                self.assertIn('no longer exists', refused.text)
                self.assertEqual((await client.post('/api/voice/sessions', json={'engine': 'lfm'})).status_code, 200)


class KeychainChoiceTests(unittest.TestCase):
    def test_linux_keeps_keys_in_the_file_and_a_useless_keychain_is_passed_over(self):
        with patch.object(connections.sys, 'platform', 'linux'):
            self.assertIsNone(connections._keychain())
        import keyring
        for found, expected in ((SimpleNamespace(priority=5), True), (SimpleNamespace(priority=0), False)):
            with patch.object(connections.sys, 'platform', 'win32'), patch.object(keyring, 'get_keyring', return_value=found):
                self.assertIs(connections._keychain() is found, expected)


if __name__ == '__main__':
    unittest.main()
