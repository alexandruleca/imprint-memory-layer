"""The local dictation socket must never save a recording, submit a chat or fetch weights on a turn."""
import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from imprint import dictation, voice_api as voice
from test_lfm_audio import wav_bytes


class DictationSocketTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.root)}))
        self.enterContext(patch.object(voice, 'sessions', voice.Sessions()))
        app = FastAPI()
        app.state.dashboard_secret = 'secret'
        app.include_router(voice.router)
        self.client = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.addCleanup(self.client.close)

    def connect(self, origin='http://127.0.0.1:8420'):
        return self.client.websocket_connect('ws://127.0.0.1:8420/api/voice/dictation', headers={'origin': origin})

    def test_only_the_local_dashboard_gets_a_microphone_session(self):
        with self.assertRaises(WebSocketDisconnect), self.connect('http://localhost:9000'):
            pass
        with self.connect() as ws:
            ws.send_json({'secret': 'other', 'action': 'install'})
            self.assertEqual(ws.receive_json()['type'], 'error')
        self.assertFalse(voice.sessions.dictating)

    def test_missing_model_needs_explicit_install_with_real_byte_counts(self):
        with patch.object(dictation.audio, 'ensure_model') as install:
            with self.connect() as ws:
                ws.send_json({'secret': 'secret', 'action': 'start'})
                self.assertEqual(ws.receive_json()['type'], 'missing')
            install.assert_not_called()

            def download(model, *, progress):
                self.assertIs(model, dictation.MODEL)
                progress('downloading_transcription_model', 37, 99, 'bytes')

            install.side_effect = download
            with self.connect() as ws:
                ws.send_json({'secret': 'secret', 'action': 'install'})
                self.assertEqual(ws.receive_json(), {'type': 'progress', 'done': 37, 'total': 99})
                self.assertEqual(ws.receive_json()['type'], 'installed')
            self.assertFalse(voice.sessions.dictating)

    def test_busy_reasons_and_release_after_disconnect(self):
        for attr, reason in [('claimed', 'Echo'), ('recording_starts', 'recording'), ('dictating', 'dictation')]:
            with patch.object(voice.sessions, attr, True), self.connect() as ws:
                ws.send_json({'secret': 'secret', 'action': 'start'})
                self.assertIn(reason, ws.receive_json()['message'])
        self.assertFalse(voice.sessions.dictating)

    def test_multiple_phrases_use_one_local_recognizer_and_leave_no_files(self):
        data = base64.b64encode(wav_bytes()).decode()
        with patch.object(dictation, 'installed', return_value=True), patch.object(dictation, 'Recognizer') as make:
            hear = make.return_value.transcribe
            hear.side_effect = ['Salut!', 'Good morning.']
            with self.connect() as ws:
                ws.send_json({'secret': 'secret', 'action': 'start'})
                self.assertEqual(ws.receive_json()['type'], 'ready')
                self.assertTrue(voice.sessions.dictating)
                for phrase in ('Salut!', 'Good morning.'):
                    ws.send_text(data)
                    self.assertEqual(ws.receive_json(), {'type': 'text', 'text': phrase})
                ws.send_text('stop')
                self.assertEqual(ws.receive_json()['type'], 'stopped')
            make.assert_called_once()
            hear.assert_called_with(wav_bytes()[44:])
            self.assertFalse(voice.sessions.dictating)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_wave_fails_before_inference_and_frees_the_session(self):
        with patch.object(dictation, 'installed', return_value=True), patch.object(dictation, 'Recognizer') as make:
            with self.connect() as ws:
                ws.send_json({'secret': 'secret', 'action': 'start'})
                self.assertEqual(ws.receive_json()['type'], 'ready')
                ws.send_text('bad wave')
                self.assertEqual(ws.receive_json()['type'], 'error')
            make.return_value.transcribe.assert_not_called()
            self.assertFalse(voice.sessions.dictating)
