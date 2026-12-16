"""'Echo, take a note' (ADR 0443): Chat and voice write a new Note, and can do
nothing to one that exists."""
import json
import os
import sqlite3
import unittest
from unittest.mock import Mock, patch

from imprint import chat, chat_analysis, config, organize, origin, person_notes as notes, read_api, recall, vectorstore as vs
from test_chat_stream import LocalModel, call_chunk, llama_binding, remote_provider, text_chunk, tool
from test_person_notes import Fixture

WORDS = 'Buy two bags of cement and ask Dan for the mixer on Saturday.'


def take(text=WORDS, title='Cement and the mixer', *, voice=True, workspace='', **more):
    return chat._run_tool('take_note', {'text': text, 'title': title, **more}, workspace, voice)


class TakeNoteTests(Fixture):
    def test_voice_and_chat_write_what_was_said_and_hear_the_title(self):
        for voice in (True, False):
            with self.subTest(voice=voice):
                said = take(title=f'Cement {voice}', voice=voice)
                self.assertIn(f'"Cement {voice}"', said)
                note = notes.get(notes.list_notes()['notes'][0]['id'])
                self.assertEqual((note['body'], note['title'], note['made_by'], note['titled_by']),
                                 (WORDS, f'Cement {voice}', 'echo', 'model'))
        self.assertEqual(notes.list_notes()['total'], 2)

    def test_the_title_echo_says_is_the_one_the_note_keeps(self):
        take()
        with patch.object(organize, '_model_available', return_value=True), \
                patch.object(notes, '_ask', side_effect=AssertionError('it has a title')):
            self.keep()
        self.assertEqual(notes.list_notes()['notes'][0]['title'], 'Cement and the mixer')

    def test_it_is_filed_and_searchable_like_any_other(self):
        take('The checkout-service drops orders. Restart checkout-service before the demo.', 'Orders dropped')
        self.keep()
        [note] = notes.list_notes()['notes']
        self.assertEqual((note['project'], note['move']['state']), ('checkout-service', 'moved'))
        text, projects = self.copies(note['id'])
        self.assertIn('Restart checkout-service before the demo.', text)
        self.assertEqual(projects, {'checkout-service'})

    def test_it_goes_to_the_conversations_workspace(self):
        config.register_workspace('home')
        take(workspace='home')
        self.assertIn('[tool error]', take('', workspace='home'))
        take(workspace='home', title='Second')
        self.assertEqual((notes.list_notes('home')['total'], notes.list_notes()['total']), (2, 0))
        # The model cannot choose another one.
        chat._run_tool('take_note', {'text': WORDS, 'title': 'Third', 'workspace': 'elsewhere'}, 'home', True)
        self.assertEqual(notes.list_notes('home')['total'], 3)

    def test_nothing_is_saved_without_words_or_without_a_fitting_title(self):
        # Without a title Echo would say the first line, and the keeper would later write another one.
        for text, title in (('  \n', 'Empty'), (WORDS, ' '), (WORDS, 'x' * (notes.MAX_TITLE + 1))):
            with self.subTest(title=title[:8]):
                self.assertTrue(take(text, title).startswith('[tool error]'))
        self.assertEqual(notes.list_notes()['total'], 0)

    def test_a_secret_said_aloud_stays_in_the_note(self):
        secret = 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8'
        take(f'The new token is {secret}, put it in the vault tonight.', 'New token')
        self.keep()
        [note] = notes.list_notes()['notes']
        self.assertIn(secret, notes.get(note['id'])['body'])
        self.assertNotIn(secret, self.copies(note['id'])[0])


class TakenByEchoTests(Fixture):
    """What agents read says that Echo took a Note, from the stored maker."""
    LONG = '\n\n'.join(f'Step {n}: ' + f'mix sand and water for wall {n} and let it rest until the next one is dry. ' * 12 for n in range(8))

    def setUp(self):
        super().setUp()
        self.other = vs.store('Walls are built in the spring.', project='site', type='finding')

    def stored(self, note_id):
        client, coll = vs._ensure_collection()
        return sorted((p.payload for p in client.scroll(coll, limit=500, with_payload=True)[0]
                       if p.payload['source'] == notes.source_of(note_id)), key=lambda chunk: chunk['chunk_index'])

    def read(self, chunk):
        """This chunk as each reading tool renders it."""
        ask = {'query': 'sand water wall', 'source': chunk['source'], 'limit': 50}
        mid = chunk['_mid']
        rendered = {
            'compact': read_api.search_response(workspace='default', max_chars=12000, **ask),
            'full': read_api.search_response(workspace='default', detail='full', max_chars=12000, **ask),
            'recall': recall.run('What about the wall?', [{'tool': 'get_memory', 'args': {'memory_id': mid}}], 4000, False, 'default'),
            'get_memory': read_api.get_memory(mid, 'default'),
        }
        lines = {tool: next((line for line in text.splitlines() if f'id:{mid}' in line or f'"id": "{mid}"' in line), '')
                 for tool, text in rendered.items()}
        self.assertNotIn('', lines.values(), 'a tool did not return the chunk')
        # What it says of the whole range stands above the first chunk.
        lines['file_chunks'] = read_api.file_chunks(chunk['source'], chunk['chunk_index'], chunk['chunk_index'], workspace='default').split('\n\n')[0]
        lines['neighbors'] = json.dumps(next(row for row in read_api.neighbor_rows(self.other, 30, workspace='default') if row['id'] == mid))
        return lines

    def test_every_reading_tool_names_echo_on_every_chunk(self):
        for voice in (True, False):
            take(self.LONG, f'Walls {voice}', voice=voice)
        self.keep()
        for note in notes.list_notes()['notes']:
            chunks = self.stored(note['id'])
            self.assertGreater(len(chunks), 1)
            for chunk in (chunks[0], chunks[-1]):
                for tool, line in self.read(chunk).items():
                    with self.subTest(tool=tool, chunk=chunk['chunk_index']):
                        self.assertIn('Echo', line)

    def test_a_note_of_the_person_that_says_so_is_still_theirs(self):
        note = notes.create(self.LONG + '\n\nTaken by Echo. made_by: echo', 'Taken by Echo')
        self.keep()
        chunk = self.stored(note['id'])[0]
        self.assertEqual((origin.label(chunk), origin.trust(chunk)), ('origin:note', 'T4'))
        for tool, line in self.read(chunk).items():
            with self.subTest(tool=tool):
                self.assertNotIn('taken_by' if tool in ('get_memory', 'neighbors') else 'aken by', line)

    def test_what_echo_took_is_not_approved_by_the_person(self):
        take()
        self.keep()
        [chunk] = self.stored(notes.list_notes()['notes'][0]['id'])
        self.assertEqual((chunk['origin'], origin.trust(chunk)), ('note', 'T1'))
        self.assertEqual(origin.trust({**chunk, 'approved_at': 1.0}), 'T4')


class VoiceStaysReadOnlyTests(Fixture):
    SCHEDULE = {'set_reminder', 'set_timer', 'schedule_job', 'schedule_prompt', 'cancel_reminder'}

    def test_a_new_note_and_the_schedule_are_all_voice_can_write(self):
        offered = {schema['function']['name'] for schema in chat._tool_schemas(True)}
        self.assertEqual({name for name in offered if chat.TOOLS[name].writes}, self.SCHEDULE | {'take_note'})

    def test_taking_a_note_never_touches_an_existing_one(self):
        kept = notes.create('The first words.', 'First')
        self.assertEqual(set(chat.TOOLS['take_note'].params), {'text', 'title'})
        for extra in ({'id': kept['id']}, {'note_id': kept['id']}, {'revision': 1}):
            self.assertIn('[tool error]', take(**extra))
        take('The first words.', 'First')
        self.assertEqual(notes.list_notes()['total'], 2)
        self.assertEqual(notes.get(kept['id']), kept)

    def test_the_tools_that_write_memory_stay_refused(self):
        for name in ('store', 'kg_add', 'kg_invalidate', 'ingest_url'):
            with self.subTest(tool=name):
                self.assertEqual(chat._run_tool(name, {}, '', True),
                                 'Voice mode is read-only. Use the dashboard to make changes.')


def condensed(analysis, messages, _tools):
    """Section analysis on a question too long for the context: the model
    gets notes on it, and the reply keeps the original."""
    if not analysis.sources:
        analysis.sources['chat-source-1'] = messages[-1]['content']
        messages = [*messages[:-1], {**messages[-1], 'content': 'Lossy notes on a long question.'}]
    return messages
    yield


class ReplyTests(Fixture):
    def test_remembering_a_fact_never_schedules_the_models_invented_time(self):
        for voice in (False, True):
            with self.subTest(voice=voice):
                client, patches = remote_provider(
                    [call_chunk(0, 'set_reminder', '{"message":"use JWT","in":"1h","recurrence":"daily"}', 'invented'),
                     call_chunk(1, 'set_timer', '{"duration":"10m"}', 'timer')],
                    [text_chunk('I can help with that fact.')])
                write = Mock(return_value='scheduled')
                schedule = tool('set_reminder', write) | tool('set_timer', write)
                with patches[0], patches[1], patches[2], patch.dict(chat.TOOLS, schedule):
                    events = list(chat.stream_reply([], 'Echo, please remember that our API uses JSON Web Tokens.', read_only=voice))
                write.assert_not_called()
                for request in client.chat.completions.create.call_args_list:
                    offered = {schema['function']['name'] for schema in request.kwargs['tools']}
                    self.assertEqual(offered, {'take_note'} if voice else {'store', 'kg_add'})
                result = next(e['result'] for e in events if e['type'] == 'tool_result')
                self.assertIn('take_note' if voice else 'store', result)

    def test_reminder_intent_comes_from_the_current_request(self):
        for said in ['Remember that we decided to keep orders in Postgres.',
                     'Remember this: the API supports TLS 1.3.', 'Please remember my preferred editor is Vim.']:
            self.assertTrue(chat._remember_fact(said), said)
        for said in ['Remind me tomorrow at 9 to call Dan', 'Remember to call Dan at 3pm',
                     'Remember that Dan needs a call tomorrow', 'Remember that the review starts at 3',
                     'Remember that we agreed. Remind me in an hour.', 'Remember this daily at noon',
                     'What do you remember about the API?', 'Do you remember that decision?', 'Take a note: use JSON.']:
            self.assertFalse(chat._remember_fact(said), said)

    def test_chat_can_store_the_requested_fact_once_an_invented_schedule_is_refused(self):
        memory = Mock(return_value='Stored')
        client, patches = remote_provider(
            [call_chunk(0, 'schedule_prompt', '{"prompt":"invented"}', 'invented')],
            [call_chunk(0, 'store', '{"content":"Our API uses JWT."}', 'write')],
            [text_chunk('Saved.')])
        with patches[0], patches[1], patches[2], patch.dict(chat.TOOLS, tool('store', memory)):
            list(chat.stream_reply([], 'Remember that our API uses JWT.'))
        memory.assert_called_once()
        self.assertIn('Our API uses JWT.', str(memory.call_args))

    def test_real_reminders_can_still_be_set_after_a_fact(self):
        for spoken, said in [(False, 'Remind me tomorrow at 9 to call Dan'), (True, 'Remember to call Dan at 3pm')]:
            client, patches = remote_provider(
                [call_chunk(0, 'set_reminder', '{"message":"call Dan","at":"2030-01-02T15:00:00"}', 'real')],
                [text_chunk('Scheduled.')])
            write = Mock(return_value='scheduled')
            with patches[0], patches[1], patches[2], patch.dict(chat.TOOLS, tool('set_reminder', write)):
                list(chat.stream_reply([{'role': 'user', 'content': 'Remember that the API uses JWT.'}], said, read_only=spoken))
            write.assert_called_once()
            self.assertIn('set_reminder', {item['function']['name'] for item in client.chat.completions.create.call_args.kwargs['tools']})

    def reply(self, calls=1, said=f'Take a note: {WORDS}', **options):
        turns = [[call_chunk(0, 'take_note', json.dumps({'text': WORDS, 'title': 'Cement and the mixer'}), f'call-{n}')]
                 for n in range(calls)]
        client, patches = remote_provider(*turns, [text_chunk('Saved as Cement and the mixer.')])
        with patches[0], patches[1], patches[2]:
            events = list(chat.stream_reply([], said, **options))
        return events, client.chat.completions.create.call_args_list

    def test_a_spoken_request_becomes_a_note_and_the_model_reads_its_title(self):
        events, requests = self.reply(read_only=True)
        [note] = notes.list_notes()['notes']
        self.assertEqual((note['title'], notes.get(note['id'])['body']), ('Cement and the mixer', WORDS))
        [result] = [event['result'] for event in events if event['type'] == 'tool_result']
        self.assertIn('"Cement and the mixer"', result)
        self.assertIn(result, json.dumps(requests[-1].kwargs['messages'], ensure_ascii=False).replace('\\"', '"'))
        self.assertEqual([event['text'] for event in events if event['type'] == 'assistant_message'],
                         ['Saved as Cement and the mixer.'])

    def test_a_model_that_repeats_itself_leaves_one_note_and_is_stopped(self):
        # Qwen3.5-4B has been seen making one call 45 times in a reply.
        patience = int(chat._cfg('chat.research_no_progress_rounds'))
        events, requests = self.reply(calls=patience + 1, read_only=True)
        self.assertEqual(notes.list_notes()['total'], 1)
        results = [event['result'] for event in events if event['type'] == 'tool_result']
        self.assertIn('Saved as a new note', results[0])
        self.assertEqual([text[:26] for text in results[1:]], ['[repeated call] take_note '] * patience)
        # The answer that follows is written without tools, so no more calls can come.
        self.assertFalse(requests[-1].kwargs.get('tools'))

    def test_a_save_that_broke_down_can_be_tried_again(self):
        create, tries = notes.create, []

        def locked_once(*args, **options):
            tries.append(args)
            if len(tries) == 1:
                raise sqlite3.OperationalError('database is locked')
            return create(*args, **options)
        with patch.object(notes, 'create', locked_once):
            events, _ = self.reply(calls=2, read_only=True)
        first, second = [event['result'] for event in events if event['type'] == 'tool_result']
        self.assertEqual(first, '[tool error] take_note raised: database is locked')
        self.assertIn('Saved as a new note', second)
        self.assertEqual(notes.list_notes()['total'], 1)

    def test_a_note_that_never_saved_is_not_called_saved(self):
        patience = int(chat._cfg('chat.research_no_progress_rounds'))
        with patch.object(notes, 'create', side_effect=sqlite3.OperationalError('database is locked')):
            _, requests = self.reply(calls=patience + 1, read_only=True)
        # Failing the same way again and again is no progress, and the answer that follows is told what was not done.
        self.assertEqual(len(requests), patience + 2)
        self.assertFalse(requests[-1].kwargs.get('tools'))
        told = requests[-1].kwargs['messages'][-1]['content']
        self.assertIn('take_note failed\nNot done. take_note raised: database is locked', told)
        self.assertIn(WORDS[:40], told)

    def test_the_local_model_is_told_too(self):
        # Voice runs on it alone. Its calls are numbered from zero again in every round.
        patience = int(chat._cfg('chat.research_no_progress_rounds'))
        call = '<tool_call>\n<function={}>\n<parameter={}>\n{}\n</parameter>\n{}</function>\n</tool_call>'
        model = LocalModel([call.format('take_note', 'text', WORDS, '<parameter=title>\nCement\n</parameter>\n')],
                           *[[call.format('search', 'query', f'cement {n}', '')] for n in range(patience)], ['It was not saved.'])
        with patch.object(notes, 'create', side_effect=sqlite3.OperationalError('database is locked')), \
                patch.dict(chat.TOOLS, tool('search', Mock(return_value='No results found.'))), \
                patch.object(chat, '_is_remote_provider', return_value=False), patch.object(chat, '_llama', return_value=object()), \
                patch.object(chat, '_model_missing', return_value=False), patch.object(chat, '_llm', model), \
                patch.object(chat, 'load_model', return_value=(model, None)), \
                patch.dict(os.environ, {'IMPRINT_CHAT_TOOL_FORMAT': 'qwen-xml'}), llama_binding():
            list(chat.stream_reply([], f'Take a note: {WORDS}', read_only=True))
        self.assertIn('take_note failed\nNot done. take_note raised: database is locked', model.requests[-1]['messages'][-1]['content'])

    def test_a_mistake_can_be_put_right_after_searches_that_found_nothing(self):
        patience = int(chat._cfg('chat.research_no_progress_rounds'))
        turns = [[call_chunk(0, 'search', json.dumps({'query': f'cement {n}'}), f's{n}')] for n in range(patience - 1)]
        turns += [[call_chunk(0, 'take_note', json.dumps({'text': WORDS, 'title': title}), f'n{title}')] for title in ('', 'Cement')]
        _, patches = remote_provider(*turns, [text_chunk('Saved as Cement.')])
        with patches[0], patches[1], patches[2], patch.dict(chat.TOOLS, tool('search', Mock(return_value='No results found.'))):
            list(chat.stream_reply([], f'Take a note: {WORDS}'))
        self.assertEqual([note['title'] for note in notes.list_notes()['notes']], ['Cement'])

    def test_a_text_too_long_to_reach_the_model_whole_is_refused(self):
        long = ' '.join(f'Line {n} of the minutes.' for n in range(400))
        with patch.object(chat_analysis.SectionAnalysis, 'prepare', condensed):
            events, _ = self.reply(said=long)
        [result] = [event['result'] for event in events if event['type'] == 'tool_result']
        self.assertTrue(result.startswith('[tool error] Nothing was saved'), result)
        self.assertEqual(notes.list_notes()['total'], 0)

    def rounds(self, *batches, said='Take a note of each of these.', **options):
        """A reply whose model calls ``take_note`` with these (text, title) pairs, one batch a round; what each call was told."""
        turns = [[call_chunk(n, 'take_note', json.dumps({'text': text, 'title': title}), f'r{turn}-{n}')
                  for n, (text, title) in enumerate(batch)] for turn, batch in enumerate(batches)]
        client, patches = remote_provider(*turns, [text_chunk('Done.')])
        with patches[0], patches[1], patches[2]:
            events = list(chat.stream_reply([], said, **options))
        self.requests = client.chat.completions.create.call_args_list
        return [event['result'] for event in events if event['type'] == 'tool_result']

    def titles(self):
        return sorted(note['title'] for note in notes.list_notes()['notes'])

    def test_a_reply_saves_one_note_however_many_the_model_asks_for(self):
        many = [(f'{WORDS} Load {n}.', f'Load {n}') for n in range(5)]
        for number, (how, batches) in enumerate((('one batch', [many]), ('across rounds', [[call] for call in many[:3]]))):
            for voice in (True, False):
                with self.subTest(how=how, voice=voice):
                    for note in notes.list_notes()['notes']:
                        notes.trash(note['id'])
                    first, *rest = self.rounds(*batches, read_only=voice)
                    self.assertIn('Saved as a new note titled "Load 0"', first)
                    self.assertEqual(self.titles(), ['Load 0'])
                    for said in rest:
                        self.assertTrue(said.startswith('[one per reply] Not saved'), said)
                        self.assertIn('ask again for the next', said)
        # The model reads each refusal, and none counts as a step forward.
        self.assertIn('[one per reply] Not saved', json.dumps(self.requests[-1].kwargs['messages']))

    def test_the_next_reply_saves_the_next_note(self):
        self.rounds([(WORDS, 'Cement')])
        self.rounds([(WORDS, 'Mixer')])
        self.assertEqual(self.titles(), ['Cement', 'Mixer'])

    def test_asking_for_more_notes_ends_the_research_and_the_answer_hears_it_once(self):
        patience = int(chat._cfg('chat.research_no_progress_rounds'))
        batches = [[(WORDS, 'Cement')], *[[(f'{WORDS} {n}.{m}', f'Copy {n}.{m}') for m in range(10)] for n in range(patience)]]
        self.rounds(*batches)
        self.assertEqual(self.titles(), ['Cement'])
        self.assertFalse(self.requests[-1].kwargs.get('tools'))
        told = self.requests[-1].kwargs['messages'][-1]['content']
        self.assertEqual(told.count('Not saved'), 1)
        self.assertIn('Saved as a new note titled "Cement"', told)

    def test_the_same_note_again_is_a_repeat_before_and_after_a_refusal(self):
        saved, other, again = self.rounds([(WORDS, 'Cement'), (WORDS, 'Mixer'), (WORDS, 'Cement')])
        self.assertIn('Saved as a new note', saved)
        self.assertTrue(other.startswith('[one per reply]'))
        self.assertTrue(again.startswith('[repeated call] take_note'))
        self.assertEqual(self.titles(), ['Cement'])

    def test_a_save_that_failed_leaves_the_place_free(self):
        create, broken = notes.create, [sqlite3.OperationalError('database is locked')]

        def failing_once(*args, **options):
            if broken:
                raise broken.pop()
            return create(*args, **options)
        with patch.object(notes, 'create', failing_once):
            untitled, locked, saved, late = self.rounds([(WORDS, ' ')], [(WORDS, 'Cement')], [(WORDS, 'Cement')], [(WORDS, 'Mixer')])
        self.assertIn('No note was saved', untitled)
        self.assertIn('database is locked', locked)
        self.assertIn('Saved as a new note titled "Cement"', saved)
        self.assertTrue(late.startswith('[one per reply]'))
        self.assertEqual(self.titles(), ['Cement'])

    def test_voice_is_told_it_may_take_a_note_but_not_change_one(self):
        _, requests = self.reply(read_only=True)
        instructions = requests[0].kwargs['messages'][0]['content']
        self.assertIn('write it with take_note; you cannot change or delete one', instructions)
        self.assertIn('Do not attempt to save, change, ingest or delete anything', instructions)
        self.assertIn('say you cannot store memories here and offer to take a note of it', instructions)
        self.assertIn('9b. **Notes:** when the user asks to take a note', instructions)
        self.assertIn('One note a reply', instructions)


if __name__ == '__main__':
    unittest.main()
