"""A satellite and its home device over the loopback relay (ADR 0510)."""
import asyncio
import base64
import contextlib
import json
import os
import threading
import time
from unittest.mock import patch

from imprint import chat, config, extractors, imprint_graph, live_link, person_notes, sync_pairs
from imprint.live_link import LinkError, Refused
from emulation import slack, until
from test_chat_stream import call_chunk, remote_provider, text_chunk
from test_live_link import A, B, LinkHarness, pair, scope
from test_source_snapshots import SourceFixture

TOKEN = 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8'
PHONE = scope(('p1', 'default', 'team'))
HOME = scope(('p1', 'team', 'default'))


class SatelliteTests(LinkHarness, SourceFixture):
    """Use the source fixture's disposable store and deterministic embeddings."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        config.register_workspace('team')
        self.enterContext(patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.]))
        self.enterContext(patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': 'false', 'IMPRINT_RECALL_LLM': '0',
                                                   'IMPRINT_SYNC_HOME_DEVICE': ''}))
        self.enterContext(patch.object(live_link, '_links', {}))
        self.enterContext(patch.object(live_link, '_loop', asyncio.get_running_loop()))
        sync_pairs.save(pair('p1', A, workspace='team'))

    async def satellite(self, *, old=False):
        phone = self.link(A, B, pairs=PHONE)
        home = self.link(B, A, pairs=HOME)
        with patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': 'true'}):
            hello = phone._capabilities()
        self.assertEqual(hello, {'satellite': True})
        phone._capabilities = lambda: {**hello, 'future_key': ['ignored']}
        if old:
            home._capabilities = lambda: {}
        self.assertTrue(await until(lambda: phone.online and home.online), (phone.error, home.error))
        self.assertTrue(home.peer_satellite)
        self.assertFalse(home.serves)
        self.assertEqual(phone.serves, set() if old else set(live_link.HOME_OPS))
        live_link._links[B] = phone
        return phone, home

    def records(self):
        lines = (self.root / 'live-requests.jsonl').read_text(encoding='utf-8').splitlines()
        records = [json.loads(line) for line in lines]
        for record in records:
            self.assertEqual(record['remote_device'], 'device-a')
            self.assertEqual(record['workspace'], 'team')
            self.assertEqual(set(record), {'at', 'op', 'remote_device', 'workspace'})
        return [r['op'] for r in records]

    async def test_only_a_satellite_can_ask(self):
        a, b = await self.linked()
        for op in live_link.HOME_OPS:
            with self.assertRaisesRegex(Refused, 'Only a satellite'):
                await a.request(op, {'satellite': True})
        self.assertTrue(a.online and b.online)
        self.assertFalse((self.root / 'live-requests.jsonl').exists())

    async def test_older_device_refuses_each_unknown_op_and_stays_linked(self):
        phone, home = await self.satellite(old=True)
        with patch.dict(live_link.HANDLERS):
            for op in live_link.HOME_OPS:
                del live_link.HANDLERS[op]
                with self.assertRaisesRegex(Refused, f"unknown op '{op}'"):
                    await phone.request(op)
        self.assertTrue(phone.online and home.online)
        self.assertTrue((await phone.request('watch', {'on': True}))['watching'])
        self.assertEqual((await phone.request('live'))['agents'], [])
        self.assertEqual(self.relay.connections, 2)

    async def test_home_search_and_recall_read_only_the_shared_workspace(self):
        phone, home = await self.satellite()
        await asyncio.to_thread(self.store, 'The launch codename is Heron. ' + TOKEN, workspace='team')
        await asyncio.to_thread(self.store, 'The launch codename is Private.', workspace='default')
        for workspace, name in [('team', 'Heron'), ('default', 'Private')]:
            imprint_graph.add('launch', 'named', name, workspace=workspace)
        search = {'query': 'launch', 'limit': 1, 'project': 'project', 'remote_device': 'forged'}
        recall = {'question': 'Which launch?', 'plan': [{'tool': 'kg_query', 'args': {'subject': 'launch'}}]}
        result = await live_link.home_request('search', search)
        self.assertIn('[1] id:', result)
        self.assertIn('[REDACTED:', result)
        self.assertNotIn(TOKEN, result)
        facts = await live_link.home_request('recall', recall)
        self.assertIn('fact:', facts)
        for text in (result, facts):
            self.assertIn('Heron', text)
            self.assertNotIn('Private', text)
        self.assertEqual(self.records(), ['search', 'recall'])
        for op, args in [('search', search), ('recall', recall)]:
            with self.assertRaisesRegex(Refused, 'not shared'):
                await phone.request(op, {**args, 'workspace': 'default'})
        recall['plan'][0]['args']['workspace'] = 'default'
        self.assertIn('invalid plan', await live_link.home_request('recall', recall))
        self.assertTrue(home.online)

    async def test_recall_redacts_both_prompts_for_a_linked_turn(self):
        await self.satellite()
        imprint_graph.add('launch', 'named', 'Heron', workspace='team')
        plan = json.dumps({'steps': [{'tool': 'kg_query', 'args': {'subject': 'launch'}}]})
        with patch('imprint.recall.local_model', return_value=('local', '')), \
             patch('imprint.recall._generate', side_effect=[plan, 'Heron [1].']) as generate:
            answer = await live_link.home_request('recall', {'question': 'Which launch? ' + TOKEN})
        self.assertIn('Heron [1]', answer)
        self.assertEqual(generate.call_count, 2)
        for call in generate.call_args_list:
            self.assertNotIn(TOKEN, call.args[1])
            self.assertIn('[REDACTED:', call.args[1])

    async def test_capture_stores_text_file_and_fetched_url_only_in_the_paired_workspace(self):
        await self.satellite()
        url = 'https://example.test/guide'
        file = {'name': 'directions.txt', 'base64': base64.b64encode(b'Walk towards the gate.').decode()}
        with patch('imprint.extractors.url.fetch', return_value=[extractors.ExtractedDoc('Ride the blue tram.')]) as fetch:
            for body, expected in [({'text': 'Find the station. ' + TOKEN}, 'station'),
                                   ({'file': file}, 'gate'), ({'url': url}, 'tram')]:
                answer = await live_link.home_request('ingest', body)
                self.assertEqual((answer['status'], answer['workspace'], answer['chunks']), ('stored', 'team', 1))
                found = await live_link.home_request('search', {'query': expected, 'source': answer['source']})
                self.assertIn(expected, found)
                self.assertNotIn(TOKEN, found)
            fetch.assert_called_once_with(url)
        self.assertEqual(self.records().count('ingest'), 3)
        from imprint import vectorstore
        self.assertEqual(vectorstore.search('station', workspace='default'), [])
        with self.assertRaisesRegex(Refused, 'file name'):
            await live_link.home_request('ingest', {'file': {**file, 'name': '../secrets.txt'}})
        with patch('imprint.extractors.url.fetch') as fetch:
            for url in ('file:///etc/hosts', 'https://user:password@example.test/'):
                with self.assertRaisesRegex(Refused, 'HTTP'):
                    await live_link.home_request('ingest', {'url': url})
            fetch.assert_not_called()

    async def test_a_url_on_the_home_devices_networks_is_never_fetched(self):
        await self.satellite()
        with patch('imprint.vectorstore.replace_source') as store:
            for url in ('http://127.0.0.1:9/admin', 'http://169.254.169.254/latest/meta-data/'):
                with self.assertRaisesRegex(Refused, 'is not a public address'):
                    await live_link.home_request('ingest', {'url': url})
            store.assert_not_called()

    async def test_one_way_sharing_allows_reads_but_never_ingest(self):
        phone, home = await self.satellite()
        phone.set_scope(live_link.Scope((('p2', 'other'),), PHONE.receives, receive_only=PHONE.sends))
        home.set_scope(live_link.Scope(HOME.sends, (('p2', 'other'),)))
        self.assertTrue(await until(lambda: 'p2' in home.theirs['sends'] and 'p2' in phone.theirs['receives']))
        self.assertEqual(live_link.home_device('search'), B)
        self.assertIn('No relevant', await live_link.home_request('search', {'query': 'launch'}))
        with self.assertRaisesRegex(LinkError, 'No linked device'):
            await live_link.home_request('ingest', {'text': 'Not two-way.'})
        with self.assertRaisesRegex(Refused, 'two-way'):
            await phone.request('ingest', {'text': 'Not two-way.'})

    async def test_ingest_rechecks_the_two_way_pair_after_fetching(self):
        phone, home = await self.satellite()
        sync_pairs.update('p1', direction='send')
        with self.assertRaisesRegex(Refused, 'two-way'):
            await live_link.home_request('ingest', {'text': 'One way only.'})
        sync_pairs.update('p1', direction='both')

        def pause(url):
            sync_pairs.update('p1', enabled=False)
            return [extractors.ExtractedDoc('Fetched after a pause.')]

        with patch('imprint.extractors.url.fetch', side_effect=pause), patch('imprint.vectorstore.replace_source') as store:
            with self.assertRaisesRegex(Refused, 'two-way'):
                await live_link.home_request('ingest', {'url': 'https://example.test/'})
            store.assert_not_called()
        self.assertTrue(phone.online and home.online)

    async def test_note_suggestions_use_the_existing_redacted_prompts_without_editing_a_note(self):
        await self.satellite()
        text = 'Meet at the station on Tuesday for the last train, and bring all three tickets. ' + TOKEN

        def model(prompt, schema, limit):
            self.assertNotIn(TOKEN, prompt)
            self.assertIn('[REDACTED:', prompt)
            return {'title': 'Tuesday tickets', 'summary': 'Bring tickets.', 'text': prompt.split('NOTE:\n')[1]}

        with patch.object(person_notes, '_ask', side_effect=model), patch.object(person_notes, '_db') as db:
            for action, expected in [('title', 'Tuesday tickets'), ('summarize', 'Bring tickets.'), ('tidy', text)]:
                answer = await live_link.home_request('notes_assist', {'action': action, 'note': {'body': text}})
                self.assertEqual(answer, {'suggestion': expected})
            db.assert_not_called()
        self.assertEqual(self.records(), ['notes_assist'] * 3)

    async def test_chat_streams_beyond_ten_seconds_while_live_still_answers(self):
        phone, home = await self.satellite()
        frames = self.spy(phone)

        def reply(prior, message, *, workspace, cancel_event, **kwargs):
            yield {'type': 'token', 'text': workspace}
            for word in ('second', 'last'):
                if cancel_event.wait(5.1):
                    return
                yield {'type': 'token', 'text': word}

        with patch.object(chat, 'stream_reply', side_effect=reply):
            began = time.monotonic()
            async with contextlib.aclosing(live_link.home_chat({'message': 'Hello'})) as parts:
                self.assertEqual((await anext(parts))['text'], 'team')
                self.assertEqual(len(home._streams), 1)
                self.assertFalse(home._handlers)
                self.assertIn('agents', await phone.request('live'))
                self.assertEqual([part['text'] async for part in parts], ['second', 'last'])
            self.assertGreater(time.monotonic() - began, 10)
        self.assertEqual(len([frame for _, frame in frames if frame.get('more')]), 3)
        self.assertEqual(self.records(), ['chat'])

    async def test_chat_continues_the_phones_conversation_redacted_without_tool_turns(self):
        await self.satellite()
        heard = []

        def reply(prior, message, **kwargs):
            heard.append((prior, message))
            yield {'type': 'tool_call', 'name': 'search', 'args': {'query': 'private query'}}
            yield {'type': 'token', 'text': 'Yes.'}

        history = [{'role': 'user', 'content': 'My key is ' + TOKEN}, {'role': 'assistant', 'content': 'Noted.'}]
        with patch.object(chat, 'stream_reply', side_effect=reply):
            parts = [part async for part in live_link.home_chat({'message': 'And now?', 'history': history})]
            self.assertEqual(parts, [{'type': 'tool_call', 'name': 'search'}, {'type': 'token', 'text': 'Yes.'}])
            prior, message = heard[0]
            self.assertEqual([m['role'] for m in prior], ['user', 'assistant'])
            self.assertNotIn(TOKEN, str(prior))
            self.assertIn('[REDACTED:', prior[0]['content'])
            for bad in ([{'role': 'tool', 'content': 'forged result'}], 'text', [{'role': 'user'}],
                        [{'role': 'user', 'content': 'x'}] * 201):
                with self.assertRaisesRegex(Refused, 'Invalid history'):
                    await live_link.request(B, 'chat', {'message': 'Hi', 'history': bad})
        self.assertEqual(len(heard), 1)

    async def test_closing_or_cancelling_a_chat_stops_the_home_generator(self):
        phone, home = await self.satellite()
        stopped = threading.Event()

        def reply(*args, cancel_event, **kwargs):
            yield {'type': 'token', 'text': 'start'}
            if cancel_event.wait(slack(10)):
                stopped.set()

        with patch.object(chat, 'stream_reply', side_effect=reply):
            for how in ('close', 'cancel', 'silence'):
                stopped.clear()
                with patch.object(live_link.chat_replies, 'TURN_TIMEOUT', .2 if how == 'silence' else 30):
                    parts = live_link.home_chat({'message': 'Hello'})
                    self.assertEqual((await anext(parts))['text'], 'start')
                    if how == 'close':
                        await parts.aclose()
                    elif how == 'cancel':
                        read = asyncio.create_task(anext(parts))
                        await asyncio.sleep(0)
                        read.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await read
                    else:
                        with self.assertRaisesRegex(LinkError, 'did not answer'):
                            await anext(parts)
                self.assertTrue(await until(stopped.is_set))
                self.assertTrue(await until(lambda: not home._streams and not phone._listening))

    async def test_chat_uses_the_home_model_and_never_acts_outside_the_read_tools(self):
        await self.satellite()
        client, patches = remote_provider([call_chunk(0, 'take_note', '{"text":"save me","title":"x"}', id='a')],
                                          [text_chunk('One '), text_chunk('answer.')])
        for item in patches:
            self.enterContext(item)
        with patch.object(person_notes, 'create') as save:
            parts = [part async for part in live_link.home_chat({'message': 'Hi ' + TOKEN})]
            save.assert_not_called()
        self.assertEqual(''.join(p['text'] for p in parts if p['type'] == 'token'), 'One answer.')
        requests = client.chat.completions.create.call_args_list
        self.assertEqual(len(requests), 2)
        self.assertNotIn(TOKEN, str(requests))
        self.assertIn('[REDACTED:', str(requests))
        self.assertIn('unavailable over the live link', str(requests[1]))
        self.assertEqual({tool['function']['name'] for tool in requests[0].kwargs['tools']}, chat._LINKED_READS)

    async def test_home_choice_respects_capability_seen_time_and_the_setting_without_retry(self):
        phone, home = await self.satellite()
        other = 'cccccccc'
        second = self.link(A, other, pairs=PHONE, secret='3a' * 32)
        second._capabilities = phone._capabilities
        laptop = self.link(other, A, pairs=HOME, secret='3a' * 32)
        laptop._capabilities = lambda: {'serves': ['ingest']}
        self.assertTrue(await until(lambda: second.online and laptop.online))
        live_link._links[other] = second
        second.seen_at = phone.seen_at + 1
        self.assertEqual(live_link.home_device('ingest'), other)
        self.assertEqual(live_link.home_device('search'), B)
        os.environ['IMPRINT_SYNC_HOME_DEVICE'] = B
        self.assertEqual(live_link.home_device('ingest'), B)
        first_frames, second_frames = self.spy(home), self.spy(laptop)
        # Losing the first answer must never trigger a second write.
        with patch('imprint.live_home.ingest', side_effect=LinkError('lost answer')):
            with self.assertRaisesRegex(Refused, 'lost answer'):
                await live_link.home_request('ingest', {'text': 'Only sent once.'})
        self.assertEqual([frame['op'] for _, frame in first_frames], ['ingest'])
        self.assertFalse(second_frames)
        phone.set_scope(live_link.Scope())
        self.assertEqual(live_link.home_device('ingest'), other)
        with self.assertRaisesRegex(LinkError, 'No linked device'):
            await live_link.home_request('search', {'query': 'launch'})

    async def test_a_queued_result_and_the_next_chat_part_are_refused_after_a_pause(self):
        phone, home = await self.satellite()
        frames = self.spy(phone)
        queued = asyncio.Event()
        send = home._send_scoped

        async def sending(*args):
            queued.set()
            return await send(*args)

        home._send_scoped = sending
        with patch('imprint.live_home.search', return_value='private result'):
            async with home._send_lock:
                result = asyncio.create_task(live_link.home_request('search', {'query': 'launch'}))
                await asyncio.wait_for(queued.wait(), slack(5))
                home.set_scope(live_link.Scope())
            with self.assertRaisesRegex(Refused, 'not shared'):
                await result
        home.set_scope(HOME)
        self.assertTrue(await until(lambda: phone.received == {'team'}))
        proceed, stopped = threading.Event(), threading.Event()

        def reply(*args, cancel_event, **kwargs):
            yield {'type': 'token', 'text': 'first'}
            proceed.wait(slack(5))
            yield {'type': 'token', 'text': 'private result'}
            if cancel_event.wait(slack(5)):
                stopped.set()

        with patch.object(chat, 'stream_reply', side_effect=reply):
            parts = live_link.home_chat({'message': 'Hello'})
            self.assertEqual((await anext(parts))['text'], 'first')
            queued.clear()
            async with home._send_lock:
                proceed.set()
                await asyncio.wait_for(queued.wait(), slack(5))
                phone.set_scope(live_link.Scope())
                self.assertTrue(await until(lambda: not home.workspaces))
            with self.assertRaisesRegex(Refused, 'not shared'):
                await anext(parts)
            self.assertTrue(await until(stopped.is_set))
        self.assertNotIn('private result', str(frames))

    async def test_chat_first_part_is_timed_and_large_unicode_deltas_fit_the_wire(self):
        phone, home = await self.satellite()
        stopped = threading.Event()

        def silent(*args, cancel_event, **kwargs):
            if cancel_event.wait(slack(5)):
                stopped.set()
            return iter(())

        with patch.object(chat, 'stream_reply', side_effect=silent):
            with self.assertRaisesRegex(LinkError, 'did not answer'):
                await anext(phone.chat({'message': 'Hello'}, timeout=slack(.3)))
            self.assertTrue(await until(stopped.is_set))
        frames = self.spy(phone)
        text = '🪐' * 1500
        with patch.object(live_link, 'FRAME_LIMIT', 4096), \
             patch.object(chat, 'stream_reply', return_value=iter([{'type': 'token', 'text': text}])):
            parts = [piece async for piece in live_link.home_chat({'message': 'Hello'})]
        self.assertGreater(len(parts), 1)
        self.assertEqual(''.join(p['text'] for p in parts), text)
        self.assertTrue(all(len(live_link._compact(m)) <= 4096 for _, m in frames))
        self.assertTrue(home.online)

    async def test_a_queued_chat_send_keeps_its_first_part_deadline(self):
        phone, home = await self.satellite()
        async with phone._send_lock:
            with self.assertRaisesRegex(LinkError, 'did not answer'):
                await asyncio.wait_for(anext(phone.chat({'message': 'Hello'}, timeout=.1)), slack(2))
        self.assertFalse(home._streams)

    async def test_two_streams_leave_the_regular_slots_free_and_a_drop_stops_them(self):
        phone, home = await self.satellite()
        stopped = threading.Event()

        def reply(*args, cancel_event, **kwargs):
            yield {'type': 'token', 'text': 'start'}
            if cancel_event.wait(slack(10)):
                stopped.set()

        with patch.object(chat, 'stream_reply', side_effect=reply):
            first, second = (phone.chat({'message': 'Hello'}) for _ in range(2))
            self.assertEqual((await anext(first))['type'], 'token')
            self.assertEqual((await anext(second))['type'], 'analysis')
            self.assertEqual(len(home._streams), 2)
            self.assertFalse(home._handlers)
            frames = self.spy(phone)
            await phone._send({'id': 'third', 'op': 'chat', 'body': {'message': 'again'}})
            self.assertTrue(await until(lambda: any(m.get('error') == 'busy' for _, m in frames)))
            self.assertIn('agents', await phone.request('live'))
            await self.relay.drop()
            for parts in (first, second):
                with self.assertRaisesRegex(LinkError, 'closed'):
                    await anext(parts)
            self.assertTrue(await until(stopped.is_set))
            self.assertTrue(await until(lambda: not home._streams))
