"""Meeting recordings: stored raw, split by channel, transcribed locally (ADR 0131)."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from imprint import config, queue as job_queue, recordings


def webm(path: Path, left: np.ndarray, right: np.ndarray, rate: int = 48000, live: bool = False):
    """A stereo WebM/Opus file, the format the dashboard's recorder makes.
    ``live``: written as the browser writes it, without its length or seek
    index (ADR 0184)."""
    import av
    with av.open(str(path), 'w', format='webm', options={'live': '1'} if live else {}) as container:
        stream = container.add_stream('libopus', rate=rate, layout='stereo')
        frame = av.AudioFrame.from_ndarray(np.stack([left, right]).astype(np.float32), format='fltp', layout='stereo')
        frame.sample_rate = rate
        for packet in [*stream.encode(frame), *stream.encode(None)]:
            container.mux(packet)


def packets(path: Path) -> list[tuple[int, bytes]]:
    """The audio's packets as stored: their times and their bytes."""
    import av
    with av.open(str(path)) as container:
        return [(p.pts, bytes(p)) for p in container.demux(audio=0) if p.dts is not None]


def length(path: Path) -> float | None:
    """The length the file states, in seconds."""
    import av
    with av.open(str(path)) as container:
        return None if container.duration is None else container.duration / 1e6


CUES = b'\x1c\x53\xbb\x6b'  # The Matroska seek index's element ID.


def tone(seconds: float, hz: float = 440, rate: int = 48000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


class RecordingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        patcher = patch.object(config, 'get_data_dir', return_value=self.data)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Voices are told apart only where a test stubs the models (ADR 0180).
        diarize_off = patch.dict(os.environ, {'IMPRINT_AUDIO_DIARIZE': '0'})
        diarize_off.start()
        self.addCleanup(diarize_off.stop)

    def test_a_recording_needs_consent_and_keeps_its_pieces_until_stopped(self):
        with self.assertRaisesRegex(ValueError, 'knows it is being recorded'):
            recordings.start('Standup')
        meta = recordings.start('  Weekly   sync ', project='checkout-service', others=False, consent=True)
        self.assertEqual((meta['title'], meta['project'], meta['others'], meta['status']),
                         ('Weekly sync', 'checkout-service', False, 'recording'))
        self.assertTrue(recordings.start('', consent=True)['title'].startswith('Meeting '))
        recordings.append(meta['id'], b'abc')
        self.assertEqual(recordings.append(meta['id'], b'de'), {'audio_bytes': 5})
        # The recorder's duration counts, within the time that has passed.
        recordings.update(meta['id'], started_at=meta['started_at'] - 60)
        stopped = recordings.stop(meta['id'], duration=12.34)
        self.assertEqual((stopped['status'], stopped['duration'], stopped['audio_bytes']), ('stopped', 12.3, 5))
        self.assertEqual(recordings.stop(meta['id'])['duration'], 12.3)  # Stopping again changes nothing.
        late = recordings.start('Too long', consent=True)
        self.assertLess(recordings.stop(late['id'], duration=3600)['duration'], 10)
        with self.assertRaisesRegex(ValueError, 'stopped'):
            recordings.append(meta['id'], b'late')
        with self.assertRaises(KeyError):
            recordings.get('../../etc')
        # Newest first. Windows' clock can give recordings started together
        # one time, so the newest one is moved clearly ahead.
        recordings.update(late['id'], started_at=late['started_at'] + 60)
        titles = [m['title'] for m in recordings.list_all()]
        self.assertEqual((titles[0], titles[-1], len(titles)), ('Too long', 'Weekly sync', 3))

    def recorded_live(self, title: str, seconds: float = 2.0, index: bool = True) -> tuple[str, Path]:
        """A recording whose audio arrived in pieces as the browser writes it,
        stopped; ``index`` False stops it as a release before ADR 0184 did."""
        source = self.data / f'{title}.webm'
        webm(source, tone(seconds, 440), tone(seconds, 660), live=True)
        data = source.read_bytes()
        meta = recordings.start(title, consent=True)
        for start in range(0, len(data), 1000):
            recordings.append(meta['id'], data[start:start + 1000])
        if index:
            recordings.stop(meta['id'], duration=seconds)
        else:
            with patch.object(recordings, 'index_audio', return_value=False):
                recordings.stop(meta['id'], duration=seconds)
        return meta['id'], source

    def test_stopping_gives_the_audio_its_length_and_seek_index_without_changing_its_sound(self):
        rid, source = self.recorded_live('Standup', index=False)
        audio = recordings._folder(rid) / 'audio.webm'
        self.assertIsNone(length(audio))  # the browser's file states no length
        self.assertNotIn(CUES, audio.read_bytes())
        before = recordings.get(rid)['updated_at']
        self.assertTrue(recordings.index_audio(rid))
        self.assertAlmostEqual(length(audio), 2.0, delta=0.1)
        self.assertIn(CUES, audio.read_bytes())
        # The same packets, copied, not encoded again.
        self.assertEqual(packets(audio), packets(source))
        meta = recordings.get(rid)
        self.assertEqual(meta['audio_bytes'], audio.stat().st_size)
        self.assertGreater(meta['updated_at'], before)  # a newer version, for paired devices (ADR 0177)
        self.assertFalse((audio.parent / recordings.INDEXING).exists())
        # Audio that states its length is not written again.
        self.assertFalse(recordings.index_audio(rid))
        # Stopping indexes it.
        stopped, _ = self.recorded_live('Retro')
        self.assertAlmostEqual(length(recordings._folder(stopped) / 'audio.webm'), 2.0, delta=0.1)

    def test_earlier_recordings_are_indexed_and_other_audio_stays_as_it_was(self):
        earlier, _ = self.recorded_live('Earlier', index=False)
        recordings.update(earlier, status='ready')
        busy, _ = self.recorded_live('Busy', index=False)
        recordings.update(busy, status='transcribing')
        live = recordings.start('Live', consent=True)
        recordings.append(live['id'], (recordings._folder(busy) / 'audio.webm').read_bytes())
        odd = recordings.start('Not audio', consent=True)
        recordings.append(odd['id'], b'not-webm')
        recordings.stop(odd['id'])
        held = {rid: (recordings._folder(rid) / 'audio.webm').read_bytes() for rid in (busy, live['id'], odd['id'])}
        self.assertEqual(recordings.index_all(), 1)
        self.assertAlmostEqual(length(recordings._folder(earlier) / 'audio.webm'), 2.0, delta=0.1)
        # Being transcribed, still recording, or not audio: left as it was.
        for rid, data in held.items():
            self.assertEqual((recordings._folder(rid) / 'audio.webm').read_bytes(), data)
            self.assertFalse((recordings._folder(rid) / recordings.INDEXING).exists())
        self.assertEqual(recordings.index_all(), 0)

    def test_audio_that_cannot_be_replaced_stays_and_is_indexed_later(self):
        rid, _ = self.recorded_live('Playing', index=False)
        audio = recordings._folder(rid) / 'audio.webm'
        data, version = audio.read_bytes(), recordings.get(rid)['updated_at']
        replace = Path.replace

        def refused(path, target):
            if path.name == recordings.INDEXING:
                raise PermissionError(32, 'The process cannot access the file because it is being used by another process')
            return replace(path, target)

        # Windows refuses to replace a file another process has open, say being played.
        with patch.object(Path, 'replace', refused):
            self.assertFalse(recordings.index_audio(rid))
        self.assertEqual((audio.read_bytes(), recordings.get(rid)['updated_at']), (data, version))
        self.assertFalse((audio.parent / recordings.INDEXING).exists())
        self.assertEqual(recordings.index_all(), 1)

    def test_audio_stops_at_the_size_limit(self):
        meta = recordings.start('Long call', consent=True)
        with patch.dict(os.environ, {'IMPRINT_AUDIO_MAX_FILE_MB': '1'}):
            recordings.append(meta['id'], b'x' * (1024 * 1024 - 1))
            with self.assertRaisesRegex(ValueError, 'audio.max_file_size_mb'):
                recordings.append(meta['id'], b'xx')

    def test_channels_split_into_you_and_others_and_a_silent_side_is_skipped(self):
        audio = self.data / 'both.webm'
        webm(audio, tone(1.0, 440), tone(1.0, 660))
        channels = recordings.split_channels(audio, self.data)
        self.assertEqual([name for name, _ in channels], ['You', 'Others'])
        import wave
        with wave.open(str(channels[1][1])) as others:
            self.assertEqual((others.getnchannels(), others.getframerate()), (1, 16000))
            self.assertAlmostEqual(others.getnframes() / 16000, 1.0, delta=0.1)
        webm(audio, tone(1.0), np.zeros(48000, dtype=np.float32))
        self.assertEqual([name for name, _ in recordings.split_channels(audio, self.data)], ['You'])

    def test_a_phones_mono_recording_is_the_room_alone(self):
        # Android's recorder writes mono WebM/Opus (ADR 0512): mixed up to
        # stereo, the room would be transcribed a second time as the call.
        import av
        audio = self.data / 'phone.webm'
        with av.open(str(audio), 'w', format='webm') as container:
            stream = container.add_stream('libopus', rate=48000, layout='mono')
            frame = av.AudioFrame.from_ndarray(tone(1.0)[None, :], format='fltp', layout='mono')
            frame.sample_rate = 48000
            for packet in [*stream.encode(frame), *stream.encode(None)]:
                container.mux(packet)
        channels = recordings.split_channels(audio, self.data)
        self.assertEqual([name for name, _ in channels], ['You'])
        import wave
        with wave.open(str(channels[0][1])) as room:
            self.assertAlmostEqual(room.getnframes() / 16000, 1.0, delta=0.1)

    def test_the_transcript_names_speakers_in_time_order(self):
        meta = {'title': 'Planning', 'started_at': 0, 'duration': 95}
        spoken = [('Others', {'start': 5.0, 'end': 7.0, 'text': 'Can you take the booking bug?'}),
                  ('You', {'start': 1.0, 'end': 3.0, 'text': 'Morning.'}),
                  ('You', {'start': 8.0, 'end': 9.5, 'text': 'Yes,'}),
                  ('You', {'start': 10.0, 'end': 11.0, 'text': 'today.'}),
                  ('Others', {'start': 3700.0, 'end': 3701.0, 'text': 'Thanks.'})]
        text = recordings.transcript(meta, spoken, 'faster-whisper-large-v3-turbo')
        # Every turn is a paragraph of its own (ADR 0173).
        paragraphs = text.rstrip('\n').split('\n\n')
        self.assertEqual(paragraphs[0], '# Planning')
        self.assertIn('about 2 min, transcribed on this computer with faster-whisper-large-v3-turbo', paragraphs[1])
        self.assertNotIn('left out', paragraphs[1])
        self.assertEqual(paragraphs[2:], ['**You** (00:00:01): Morning.', '**Others** (00:00:05): Can you take the booking bug?',
                                          '**You** (00:00:08): Yes, today.', '**Others** (01:01:40): Thanks.'])
        self.assertIn('No speech was recognized.', recordings.transcript(meta, [], 'model'))

    def test_microphone_passages_that_repeat_the_computers_audio_are_left_out(self):
        # The microphone hears a call played through the speakers; Whisper
        # writes that echo a little differently from the clean computer audio.
        played = ('Others', {'start': 350.0, 'end': 356.0,
                             'text': 'Deci eu acum de când am rămas cu Daria la birou, nivelul de productivitate a crescut'})
        echo = ('You', {'start': 351.0, 'end': 357.5,
                        'text': 'Deci eu acum de când am rămas cu Daria la video, nivelul de productivitate'})
        reply = ('You', {'start': 358.0, 'end': 361.0, 'text': 'Da, se vede, și la mine la fel de bine'})
        short = ('You', {'start': 352.0, 'end': 352.5, 'text': 'Da, crescut.'})
        later = ('You', {'start': 400.0, 'end': 404.0, 'text': 'Deci eu acum de când am rămas cu Daria'})
        kept = recordings.without_echo([played, echo, reply, short, later])
        self.assertEqual(kept, [played, reply, short, later])
        text = recordings.transcript({'title': 'Sync', 'started_at': 0, 'duration': 404}, kept, 'model', echoes=1)
        self.assertIn("1 microphone passage that repeated the computer's audio is left out.", text)
        self.assertNotIn('la video', text)

    def test_transcribing_stores_the_transcript_as_a_replaceable_source(self):
        meta = recordings.start('Sync', project='meetings', consent=True)
        audio = recordings._folder(meta['id']) / 'audio.webm'
        webm(audio, tone(1.0, 440), tone(1.0, 660))
        recordings.stop(meta['id'], duration=60)

        def transcribe(path, force=False, words=False):
            speaker = Path(path).stem
            return [{'text': f'{speaker} speaking', 'start': 0.5 if speaker == 'you' else 2.0, 'end': 1.0 if speaker == 'you' else 3.0,
                     'language': 'en'}], {'transcription_model': 'Systran/faster-whisper-small'}

        with patch('imprint.audio_ingest.transcribe', side_effect=transcribe), \
                patch('imprint.ingest_core.store_inline_content', return_value=(2, 'stored')) as store:
            done = recordings.transcribe(meta['id'])
        self.assertEqual((done['status'], done['memories'], done['transcript']), ('ready', 2, True))
        text, kwargs = store.call_args.args[0], store.call_args.kwargs
        self.assertEqual((kwargs['source_key'], kwargs['project'], kwargs['source_type']),
                         (f"recording/{meta['id']}", 'meetings', 'recording'))
        self.assertIn('**You** (00:00:00): you speaking\n\n**Others** (00:00:02): others speaking', text)
        self.assertEqual((recordings._folder(meta['id']) / 'transcript.md').read_text(), text)

    def test_words_go_to_the_voice_whose_turn_they_overlap_and_a_one_voice_segment_stays_whole(self):
        turns = [(0.0, 4.0, 0), (4.2, 9.0, 1)]
        whole = {'start': 0.5, 'end': 3.5, 'text': 'Buna, ce faci?', 'words': [[0.5, 1.0, ' Buna,'], [1.2, 3.5, ' ce faci?']]}
        both = {'start': 3.0, 'end': 6.0, 'text': 'Bine. Si tu?',
                'words': [[3.0, 3.8, ' Bine.'], [4.4, 5.0, ' Si'], [5.1, 6.0, ' tu?']]}
        stray = {'start': 9.3, 'end': 9.6, 'text': 'Da.', 'words': [[9.3, 9.6, ' Da.']]}  # just after a turn
        parts = recordings.speaker_parts([whole, both, stray], turns)
        self.assertEqual([(p['voice'], p['text']) for p in parts],
                         [(0, 'Buna, ce faci?'), (0, 'Bine.'), (1, 'Si tu?'), (1, 'Da.')])
        self.assertEqual((parts[2]['start'], parts[2]['end']), (4.4, 6.0))
        # Without turns, everything is one voice.
        self.assertEqual({p['voice'] for p in recordings.speaker_parts([whole, both], [])}, {0})

    def test_a_sentence_stays_with_one_voice_when_the_turns_change_inside_it(self):
        # Turns changed voice a second into this sentence on a real call.
        said = {'start': 248.9, 'end': 253.4, 'text': 'Ma gandesc la chestia asta, apropo de birou. Da?',
                'words': [[248.9, 249.6, ' Ma gandesc'], [249.6, 250.1, ' la chestia'],
                          [250.1, 252.8, ' asta, apropo de birou.'], [253.0, 253.4, ' Da?']]}
        turns = [(249.2, 250.0, 0), (250.0, 252.9, 1), (252.95, 253.5, 0)]
        parts = recordings.speaker_parts([said], turns)
        self.assertEqual([(p['voice'], p['text']) for p in parts], [(1, 'Ma gandesc la chestia asta, apropo de birou.'),
                                                                    (0, 'Da?')])

    def test_sentences_whisper_likely_invented_are_left_out_in_any_language_the_recording_uses(self):
        def said(text, start, language='ro', logprob=-0.2, seconds=0.4, probability=0.9):
            words = [[start + n * seconds, start + (n + 1) * seconds, ' ' + word, probability]
                     for n, word in enumerate(text.split())]
            return {'text': text, 'start': start, 'end': words[-1][1], 'language': language,
                    'avg_logprob': logprob, 'words': words}
        romanian = [('Others', said('Am dat eu pe contul gresit si nu am auzit nimic.', n * 10.0)) for n in range(6)]
        # Heard on the user's meeting: an outro stretched over seconds of the
        # call's echo, after a real sentence of the same segment.
        outro = said('Da, sigur. Nu uitati sa va abonati la canal!', 70.0)
        for word in outro['words'][2:]:
            word[1] = word[0] + 3.0
        foreign = said('nao e?', 90.0, language='pt', logprob=-0.92)
        english = said('Okay, let us go.', 95.0, language='en', logprob=-0.2)
        bare = {'text': 'Without words.', 'start': 99.0, 'end': 100.0}
        kept, left_out = recordings.without_invented(romanian + [('You', outro), ('Others', foreign),
                                                                 ('Others', english), ('Others', bare)])
        self.assertEqual(left_out, 2)
        texts = [segment['text'] for _, segment in kept]
        self.assertIn('Da, sigur.', texts)
        self.assertNotIn('nao e?', texts)
        self.assertIn('Okay, let us go.', texts)   # Whisper was sure of it
        self.assertIn('Without words.', texts)
        shortened = next(segment for _, segment in kept if segment['text'] == 'Da, sigur.')
        self.assertEqual((shortened['start'], shortened['end']), (70.0, 70.8))
        # In a recording that speaks English too, English is not foreign.
        mixed = romanian + [('You', said('Thanks all for joining us today, really.', 80.0 + n, language='en',
                                         logprob=-0.6)) for n in range(4)]
        self.assertEqual(recordings.without_invented(mixed)[1], 0)

    def test_a_microphone_voice_heard_while_the_computer_plays_is_its_echo(self):
        played = [(0.0, 5.0, 0), (6.0, 9.0, 1)]
        mic = [(0.5, 4.5, 1), (5.0, 6.0, 0), (6.2, 8.8, 1), (9.0, 12.0, 0), (8.0, 9.5, 0)]
        self.assertEqual(recordings.echo_voices(mic, played), {1})
        self.assertEqual(recordings.echo_voices(mic, []), set())

    def test_default_names_follow_the_channel(self):
        part = lambda voice, start, end: {'voice': voice, 'start': start, 'end': end, 'text': 'x'}  # noqa: E731
        # On the microphone the voice with the most speech is "You", whoever spoke first.
        self.assertEqual(recordings.voice_names('mic', [part(1, 0, 2), part(0, 3, 30), part(2, 31, 33)]),
                         {0: 'You', 1: 'In the room 1', 2: 'In the room 2'})
        self.assertEqual(recordings.voice_names('call', [part(3, 5, 9)]), {3: 'Others'})
        self.assertEqual(recordings.voice_names('call', [part(1, 9, 20), part(0, 2, 4)]), {0: 'Speaker 1', 1: 'Speaker 2'})
        self.assertEqual(recordings.clean_name('  **Ana**  [Pop] '), 'Ana Pop')
        with self.assertRaises(ValueError):
            recordings.clean_name(' ** ')

    def transcribed_with_voices(self):
        """A recording transcribed with voices told apart, the models stubbed."""
        meta = recordings.start('Planning', project='meetings', consent=True)
        webm(recordings._folder(meta['id']) / 'audio.webm', tone(1.0, 440), tone(1.0, 660))
        recordings.stop(meta['id'], duration=60)
        # The microphone also heard "I can join" from the speakers, too short
        # to be found by its words: its voice is heard only while the call speaks.
        said = {'you': [{'text': 'Let us start.', 'start': 0.5, 'end': 1.5, 'words': [[0.5, 1.5, ' Let us start.']]},
                        {'text': 'I can join', 'start': 4.2, 'end': 5.5, 'words': [[4.2, 5.5, ' I can join']]}],
                'others': [{'text': 'Sure. I can join later.', 'start': 2.0, 'end': 6.0,
                            'words': [[2.0, 2.5, ' Sure.'], [4.0, 6.0, ' I can join later.']]},
                           # Whisper's classic: improbable, its first word too short.
                           {'text': 'Thank you.', 'start': 8.0, 'end': 8.3, 'language': 'en', 'avg_logprob': -0.9,
                            'words': [[8.0, 8.05, ' Thank', 0.07], [8.05, 8.3, ' you.', 0.9]]}]}
        turns = {'you': [(0.0, 2.0, 0), (4.0, 6.0, 1)], 'others': [(1.8, 3.0, 0), (3.5, 7.0, 1)]}

        def transcribe(path, force=False, words=False):
            return said[Path(path).stem], {'transcription_model': 'Systran/faster-whisper-large-v3'}

        def diarize_channel(samples, progress=None):
            channel = ['you', 'others'][len(diarize_channel.done)]
            diarize_channel.done.append(channel)
            return turns[channel]
        diarize_channel.done = []
        with patch.dict(os.environ, {'IMPRINT_AUDIO_DIARIZE': '1'}), \
                patch('imprint.audio_ingest.transcribe', side_effect=transcribe), \
                patch('imprint.diarize.ensure_models'), patch('imprint.diarize.diarize', side_effect=diarize_channel), \
                patch('imprint.ingest_core.store_inline_content', return_value=(2, 'stored')) as store:
            done = recordings.transcribe(meta['id'], workspace='default')
        return meta, done, store.call_args.args[0]

    def test_transcribing_tells_voices_apart_and_keeps_the_parts_for_renaming(self):
        meta, done, text = self.transcribed_with_voices()
        self.assertEqual(done['speakers'], {'mic-1': 'You', 'call-1': 'Speaker 1', 'call-2': 'Speaker 2'})
        self.assertIn('**You** (00:00:00): Let us start.', text)
        self.assertIn('**Speaker 1** (00:00:02): Sure.', text)
        self.assertIn('**Speaker 2** (00:00:04): I can join later.', text)
        self.assertIn('Voices were told apart on this computer', text)
        self.assertIn('1 microphone passage that repeated the computer\'s audio is left out', text)
        self.assertIn('1 sentence the speech model likely invented is left out', text)
        self.assertNotIn('Thank you', text)
        self.assertNotIn('**In the room', text)
        saved = json.loads((recordings._folder(meta['id']) / 'segments.json').read_text())
        self.assertEqual([e['speaker'] for e in saved['entries']], ['mic-1', 'call-1', 'call-2'])
        self.assertNotIn('words', saved['entries'][0])

    def test_renaming_a_speaker_rewrites_the_transcript_and_replaces_its_memories_everywhere(self):
        meta, _, _ = self.transcribed_with_voices()
        with patch('imprint.vectorstore.delete_by_source') as delete, \
                patch('imprint.ingest_core.store_inline_content', return_value=(2, 'stored')) as store:
            renamed = recordings.rename_speakers(meta['id'], {'call-2': '  *Ana*  '})
        self.assertEqual(renamed['speakers']['call-2'], 'Ana')
        text = store.call_args.args[0]
        self.assertIn('**Ana** (00:00:04): I can join later.', text)
        self.assertIn('1 sentence the speech model likely invented is left out', text)
        self.assertEqual((recordings._folder(meta['id']) / 'transcript.md').read_text(), text)
        # The old transcript's memories go on paired devices too (ADR 0176).
        self.assertEqual(delete.call_args.kwargs, {'propagate': 'all'})
        with self.assertRaisesRegex(ValueError, 'No speaker'):
            recordings.rename_speakers(meta['id'], {'call-9': 'Nobody'})

    def test_the_api_lists_speakers_with_the_transcript_and_renames_them(self):
        import httpx
        from imprint.api import app
        meta, _, _ = self.transcribed_with_voices()
        (recordings._folder(meta['id']) / 'transcript.md').write_text('# Planning\n', encoding='utf-8')

        async def run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8420') as client:
                listed = (await client.get(f"/api/recordings/{meta['id']}/transcript")).json()
                with patch('imprint.vectorstore.delete_by_source'), \
                        patch('imprint.ingest_core.store_inline_content', return_value=(2, 'stored')):
                    renamed = await client.patch(f"/api/recordings/{meta['id']}/speakers",
                                                 json={'speakers': {'call-1': 'Ana'}})
                unknown = await client.patch(f"/api/recordings/{meta['id']}/speakers",
                                             json={'speakers': {'call-7': 'Ana'}})
                empty = await client.patch(f"/api/recordings/{meta['id']}/speakers", json={'speakers': {}})
                missing = await client.patch(f"/api/recordings/{'0' * 32}/speakers", json={'speakers': {'mic-1': 'x'}})
                return listed, renamed, unknown, empty, missing

        listed, renamed, unknown, empty, missing = asyncio.run(run())
        self.assertEqual(listed['speakers'], {'mic-1': 'You', 'call-1': 'Speaker 1', 'call-2': 'Speaker 2'})
        self.assertEqual(renamed.json()['speakers']['call-1'], 'Ana')
        self.assertEqual([unknown.status_code, empty.status_code, missing.status_code], [400, 400, 404])
        self.assertIn('**Ana** (00:00:02): Sure.', (recordings._folder(meta['id']) / 'transcript.md').read_text())

    def test_without_the_models_each_channel_is_one_speaker(self):
        meta = recordings.start('Sync', consent=True)
        webm(recordings._folder(meta['id']) / 'audio.webm', tone(1.0, 440), tone(1.0, 660))
        recordings.stop(meta['id'], duration=60)

        def transcribe(path, force=False, words=False):
            said = {'you': 'Hello from here', 'others': 'Welcome to the call'}[Path(path).stem]
            return [{'text': said, 'start': 1.0, 'end': 2.0}], {'transcription_model': 'm'}
        with patch.dict(os.environ, {'IMPRINT_AUDIO_DIARIZE': '1'}), \
                patch('imprint.audio_ingest.transcribe', side_effect=transcribe), \
                patch('imprint.diarize.ensure_models', side_effect=OSError('offline')), \
                patch('imprint.ingest_core.store_inline_content', return_value=(1, 'stored')) as store:
            done = recordings.transcribe(meta['id'])
        self.assertEqual(done['speakers'], {'mic-1': 'You', 'call-1': 'Others'})
        self.assertIn('"You" is this computer\'s microphone', store.call_args.args[0])

    def test_a_failed_transcription_says_why_and_can_run_again(self):
        meta = recordings.start('Sync', consent=True)
        with self.assertRaisesRegex(ValueError, 'Stop the recording'):
            recordings.transcribe(meta['id'])
        recordings.stop(meta['id'])
        with self.assertRaisesRegex(ValueError, 'no audio'):
            recordings.transcribe(meta['id'])
        webm(recordings._folder(meta['id']) / 'audio.webm', tone(1.0), tone(1.0, 660))
        with patch('imprint.audio_ingest.transcribe', side_effect=ValueError('Audio ingestion is off')), \
                self.assertRaisesRegex(ValueError, 'Audio ingestion is off'):
            recordings.transcribe(meta['id'])
        self.assertEqual((recordings.get(meta['id'])['status'], recordings.get(meta['id'])['error']),
                         ('failed', 'Audio ingestion is off'))

    def test_deleting_removes_the_folder_and_its_memories_and_audio_can_go_alone(self):
        meta = recordings.start('Sync', consent=True)
        recordings.append(meta['id'], b'audio')
        with self.assertRaisesRegex(ValueError, 'stopped and transcribed'):
            recordings.remove_audio(meta['id'])
        recordings.stop(meta['id'])
        self.assertEqual(recordings.remove_audio(meta['id'])['audio_bytes'], 0)
        with patch('imprint.vectorstore.delete_by_source') as delete:
            recordings.delete(meta['id'])
        delete.assert_called_once_with(f"recording/{meta['id']}", None, propagate='all')  # On paired devices too (ADR 0176).
        self.assertFalse(recordings._folder(meta['id']).exists())

    def test_the_queue_runs_transcription_for_a_valid_id_only(self):
        self.assertEqual(job_queue._build_argv('transcribe-recording', {'id': 'a' * 32})[1:],
                         ['-P', '-m', 'imprint.recordings', 'transcribe', 'a' * 32])
        with self.assertRaisesRegex(ValueError, 'recording ID'):
            job_queue._build_argv('transcribe-recording', {'id': '../x'})

    def test_the_api_starts_records_and_stops_into_a_queued_transcription(self):
        import httpx
        from imprint.api import app

        async def run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8420') as client:
                refused = await client.post('/api/recordings', json={'title': 'Sync'})
                started = (await client.post('/api/recordings', json={'title': 'Sync', 'consent': True})).json()
                piece = await client.post(f"/api/recordings/{started['id']}/audio", content=b'opus-bytes',
                                          headers={'content-type': 'application/octet-stream'})
                with patch.object(job_queue, 'submit', return_value={'job_id': 'j1', 'merged': False}) as submit:
                    stopped = (await client.post(f"/api/recordings/{started['id']}/stop", json={'duration': 3})).json()
                listed = (await client.get('/api/recordings')).json()
                return refused, started, piece, stopped, submit, listed

        refused, started, piece, stopped, submit, listed = asyncio.run(run())
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(piece.json(), {'audio_bytes': 10})
        self.assertEqual((stopped['status'], stopped['job']), ('stopped', {'job_id': 'j1', 'merged': False}))
        submit.assert_called_once_with('transcribe-recording', {'id': started['id']})
        self.assertEqual(listed['recordings'][0]['id'], started['id'])

    def test_stopping_with_transcription_left_to_a_peer_queues_nothing_and_names_it(self):
        import time
        import httpx
        from imprint import sync_pairs
        from imprint.api import app
        peer = 'peerfingerprint01'
        workspace = config.get_active_workspace()
        sync_pairs.save({'id': 'pair-1', 'peer': {'fingerprint': peer, 'name': 'desk'},
                         'workspace': workspace, 'remote_workspace': 'default',
                         'state': 'active', 'enabled': True, 'last_seen': time.time(),
                         'peer_recordings': True})
        older = 'olderfingerprint1'
        sync_pairs.save({'id': 'pair-2', 'peer': {'fingerprint': older, 'name': 'laptop'},
                         'workspace': workspace, 'remote_workspace': 'default',
                         'state': 'active', 'enabled': True, 'last_seen': time.time() - 60,
                         'peer_recordings': True})

        async def run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8420') as client:
                started = (await client.post('/api/recordings', json={'title': 'Sync', 'consent': True})).json()
                await client.post(f"/api/recordings/{started['id']}/audio", content=b'opus-bytes',
                                  headers={'content-type': 'application/octet-stream'})
                with patch.dict(os.environ, {'IMPRINT_RECORDINGS_TRANSCRIBE_HERE': '0',
                                             'IMPRINT_SYNC_RECORDINGS': '1'}), \
                        patch.object(job_queue, 'submit', return_value={'job_id': 'j1', 'merged': False}) as submit:
                    stopped = (await client.post(f"/api/recordings/{started['id']}/stop", json={'duration': 3})).json()
                    named = (await client.patch(f"/api/recordings/{started['id']}",
                                                json={'transcribe_on': older})).json()
                    refused = await client.patch(f"/api/recordings/{started['id']}",
                                                 json={'transcribe_on': 'notpaireddevice'})
                return started, stopped, named, refused, submit

        started, stopped, named, refused, submit = asyncio.run(run())
        submit.assert_not_called()
        self.assertEqual((stopped['status'], stopped['job'], stopped['transcribe_on'], stopped['takes_recordings']),
                         ('stopped', None, peer, True))
        # The workspace as the named device's pair calls it there, not this device's name for it.
        self.assertEqual(stopped['transcribe_workspace'], 'default')
        self.assertEqual((named['transcribe_on'], named['takes_recordings'], named['status']), (older, True, 'stopped'))
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(recordings.get(started['id'])['status'], 'stopped')

    def test_the_named_device_is_reported_when_it_does_not_take_recordings(self):
        import time
        from imprint import sync_pairs
        peer = 'peerfingerprint01'
        sync_pairs.save({'id': 'pair-1', 'peer': {'fingerprint': peer, 'name': 'desk'},
                         'workspace': config.get_active_workspace(), 'remote_workspace': 'default',
                         'state': 'active', 'enabled': True, 'last_seen': time.time(),
                         'peer_recordings': False})
        meta = recordings.start('Sync', consent=True)
        recordings.append(meta['id'], b'opus-bytes')
        with patch.dict(os.environ, {'IMPRINT_RECORDINGS_TRANSCRIBE_HERE': '0', 'IMPRINT_SYNC_RECORDINGS': '1'}):
            stopped = recordings.stop(meta['id'])
            report = recordings.waiting_report(stopped)
        self.assertEqual((stopped['status'], stopped.get('transcribe_on'), report['takes_recordings']),
                         ('stopped', None, False))
        recordings.leave_waiting(meta['id'], peer)
        with patch.dict(os.environ, {'IMPRINT_SYNC_RECORDINGS': '1'}):
            self.assertFalse(recordings.waiting_report(recordings.get(meta['id']))['takes_recordings'])

    def test_off_takes_effect_only_while_recordings_travel_and_a_satellite_is_off_unless_set(self):
        clean = {k: v for k, v in os.environ.items()
                 if k not in ('IMPRINT_SYNC_SATELLITE', 'IMPRINT_RECORDINGS_TRANSCRIBE_HERE', 'IMPRINT_SYNC_RECORDINGS')}
        with patch.dict(os.environ, clean, clear=True):
            self.assertTrue(recordings.transcribe_here())
            with patch.dict(os.environ, {'IMPRINT_RECORDINGS_TRANSCRIBE_HERE': '0', 'IMPRINT_SYNC_RECORDINGS': '0'}):
                self.assertTrue(recordings.transcribe_here(), 'nothing would carry the recording to a paired device')
            with patch.dict(os.environ, {'IMPRINT_RECORDINGS_TRANSCRIBE_HERE': '0', 'IMPRINT_SYNC_RECORDINGS': '1'}):
                self.assertFalse(recordings.transcribe_here())
            with patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': '1'}):
                self.assertFalse(recordings.transcribe_here())
            with patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': '1', 'IMPRINT_RECORDINGS_TRANSCRIBE_HERE': '1'}):
                self.assertTrue(recordings.transcribe_here())

    def test_an_explicit_workspace_persists_when_a_recording_is_transcribed(self):
        with patch.object(config, 'get_known_workspaces', return_value=['default', 'reviews']):
            meta = recordings.start('Design review', consent=True, workspace='reviews')
            webm(recordings._folder(meta['id']) / 'audio.webm', tone(1), tone(1, 660))
            recordings.stop(meta['id'])
            with patch('imprint.audio_ingest.transcribe', return_value=(
                [{'text': 'A decision from the design review.', 'start': 0, 'end': 1}], {'transcription_model': 'm'}
            )), patch('imprint.ingest_core.store_inline_content', return_value=(1, 'stored')) as store:
                done = recordings.transcribe(meta['id'])
        self.assertEqual(done['workspace'], 'reviews')
        self.assertEqual(store.call_args.kwargs['workspace'], 'reviews')

    def test_the_audio_downloads_as_a_file_named_after_the_recording(self):
        import httpx
        from imprint.api import app
        meta = recordings.start('Meeting 2026-11-11 09:58', consent=True)
        recordings.append(meta['id'], b'opus-bytes')
        recordings.stop(meta['id'], duration=3)

        async def run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8420') as client:
                return (await client.get(f"/api/recordings/{meta['id']}/audio"),
                        await client.get(f"/api/recordings/{meta['id']}/audio?download=1"),
                        await client.get(f"/api/recordings/{'0' * 32}/audio?download=1"))

        played, saved, missing = asyncio.run(run())
        self.assertEqual((played.content, played.headers.get('content-disposition')), (b'opus-bytes', None))
        self.assertEqual(saved.content, b'opus-bytes')
        # The time's colon is not allowed in a Windows file name. A name with
        # spaces is sent percent-encoded (RFC 5987), which browsers decode.
        from urllib.parse import unquote
        disposition = saved.headers['content-disposition']
        self.assertTrue(disposition.startswith('attachment;'))
        self.assertIn('Meeting 2026-11-11 09-58.webm', unquote(disposition))
        self.assertEqual(missing.status_code, 404)


if __name__ == '__main__':
    unittest.main()
