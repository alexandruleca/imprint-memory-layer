"""'Echo, take a note' (ADR 0443): Chat and voice write a new Note, and can do
nothing to one that exists."""
import json
import os
import sqlite3
import unittest
from unittest.mock import Mock, patch

from imprint import chat, chat_analysis, config, organize, person_notes as notes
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

    def test_two_different_notes_in_one_reply_are_both_written(self):
        ran = {}
        for title in ('Cement', 'Mixer'):
            self.assertEqual(chat._repeated({'name': 'take_note', 'args': {'text': WORDS, 'title': title}}, ran), '')

    def test_voice_is_told_it_may_take_a_note_but_not_change_one(self):
        _, requests = self.reply(read_only=True)
        instructions = requests[0].kwargs['messages'][0]['content']
        self.assertIn('write it with take_note; you cannot change or delete one', instructions)
        self.assertIn('Do not attempt to save, change, ingest or delete anything', instructions)
        self.assertIn('say you cannot store memories here and offer to take a note of it', instructions)
        self.assertIn('9b. **Notes:** when the user asks to take a note', instructions)


if __name__ == '__main__':
    unittest.main()
