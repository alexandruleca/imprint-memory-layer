"""'Echo, take a note' (ADR 0443): Chat and voice write a new Note, and can do
nothing to one that exists."""
import json
import unittest
from unittest.mock import patch

from imprint import chat, config, organize, person_notes as notes
from test_chat_stream import call_chunk, remote_provider, text_chunk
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

    def test_nothing_is_saved_without_words_or_with_a_title_too_long(self):
        for text, title in (('  \n', 'Empty'), (WORDS, 'x' * (notes.MAX_TITLE + 1))):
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


class ReplyTests(Fixture):
    def reply(self, calls=1, **options):
        turns = [[call_chunk(0, 'take_note', json.dumps({'text': WORDS, 'title': 'Cement and the mixer'}), f'call-{n}')]
                 for n in range(calls)]
        client, patches = remote_provider(*turns, [text_chunk('Saved as Cement and the mixer.')])
        with patches[0], patches[1], patches[2]:
            events = list(chat.stream_reply([], f'Take a note: {WORDS}', **options))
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

    def test_two_different_notes_in_one_reply_are_both_written(self):
        ran = {}
        for title in ('Cement', 'Mixer'):
            self.assertEqual(chat._repeated({'name': 'take_note', 'args': {'text': WORDS, 'title': title}}, ran), '')

    def test_voice_is_told_it_may_take_a_note_but_not_change_one(self):
        _, requests = self.reply(read_only=True)
        instructions = requests[0].kwargs['messages'][0]['content']
        self.assertIn('write it with take_note; you cannot change or delete one', instructions)
        self.assertIn('Do not attempt to save, change, ingest or delete anything', instructions)


if __name__ == '__main__':
    unittest.main()
