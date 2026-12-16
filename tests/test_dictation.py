"""The optional speech recognizer takes only validated PCM and never downloads on a turn."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import httpx

from imprint import api, config_simple, dictation
from imprint.config_schema import SETTINGS_BY_KEY, cli_set, set_value


class DictationTests(unittest.TestCase):
    def test_a_missing_model_stays_offline_and_gives_setup_and_rollback(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"IMPRINT_DATA_DIR": root}), \
                patch("httpx.stream") as network, patch("faster_whisper.WhisperModel") as load:
            with self.assertRaisesRegex(dictation.SetupError, "imprint.dictation install.*LFM"):
                dictation.Recognizer().transcribe(bytes(48000))
            network.assert_not_called()
            load.assert_not_called()

    def test_questions_share_a_local_model_and_strip_window_labels(self):
        with patch.object(dictation.audio, "ensure_model", return_value=Path("installed")) as check, \
                patch("faster_whisper.WhisperModel") as load:
            hear = load.return_value.transcribe
            hear.return_value = ([SimpleNamespace(text=" [S"), SimpleNamespace(text="1] Salut! [S2] Hello!")], None)
            trial = dictation.Recognizer()
            for _ in range(2):
                self.assertEqual(trial.transcribe(bytes(48000)), "Salut! Hello!")
            self.assertEqual(check.call_count, 1)
            self.assertFalse(check.call_args.kwargs["download"])
            self.assertTrue(load.call_args.kwargs["local_files_only"])
            self.assertEqual(hear.call_count, 2)
            self.assertEqual(hear.call_args.args[0].shape, (16000,))
            self.assertFalse(hear.call_args.kwargs["condition_on_previous_text"])


class ChosenInSettingsTests(unittest.TestCase):
    """Choosing the model downloads it, and the choice says how that goes (ADR 0468)."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith("IMPRINT_") and k != "HF_TOKEN"}
        self.enterContext(patch.dict(os.environ, {**env, "IMPRINT_DATA_DIR": self.root.name}, clear=True))
        self.enterContext(patch.multiple(dictation, _downloading=False, _state=""))

    def choice(self, key):
        return next(c for c in SETTINGS_BY_KEY[key].options() if c.value == dictation.BACKEND)

    def simple(self, item):
        return next(i for g in config_simple.catalog() for i in g["items"] if i["id"] == item)["options"][-1]

    def files(self, *_, **__):
        root = dictation.audio.model_root(dictation.MODEL)
        root.mkdir(parents=True, exist_ok=True)
        for name in dictation.MODEL.files:
            (root / name).write_bytes(b"")
        return root

    def test_choosing_it_in_either_place_downloads_once_and_shows_how_far(self):
        started, finish = threading.Event(), threading.Event()

        def download(spec, progress):
            progress("downloading_transcription_model", 42, 100, "bytes")
            started.set()
            self.assertTrue(finish.wait(10))
            return self.files()

        self.assertEqual((self.choice("audio.model").unavailable, self.choice("audio.model").working), ("", False))
        with patch.object(dictation.audio, "ensure_model", side_effect=download) as ensure:
            dictation.install_if_chosen()
            ensure.assert_not_called()  # nothing chose it
            for key in dictation.SETTINGS:
                set_value(key, dictation.BACKEND)
                dictation.install_if_chosen()
            self.assertTrue(started.wait(10))
            self.assertEqual(ensure.call_count, 1)
            echo = self.choice("voice.stt_backend")
            self.assertEqual((echo.unavailable, echo.working),
                             ("Downloading Eek Whisper (42%). Echo hears with LFM until it is here.", True))
            shown = self.simple("recordings-quality")
            self.assertEqual((shown["unavailable"], shown["working"]),
                             ("Downloading Eek Whisper (42%). Recordings and audio files wait for it.", True))
            finish.set()
            for thread in threading.enumerate():
                if thread.name == "install-eek-whisper":
                    thread.join(10)
        for key in dictation.SETTINGS:
            ready = self.choice(key)
            self.assertEqual((ready.unavailable, ready.working), ("", False))
            self.assertIn("on this device", ready.detail)

    def test_a_refused_download_says_what_to_do_and_a_token_tries_again(self):
        answers = [SimpleNamespace(status_code=401)]
        with patch("httpx.stream") as network:
            network.return_value.__enter__.side_effect = answers
            set_value("voice.stt_backend", dictation.BACKEND)
            dictation.install_if_chosen(wait=True)
        refused = self.choice("voice.stt_backend")
        self.assertRegex(refused.unavailable, "Request access at https://huggingface.co/eek/.*huggingface.token.*"
                                              r"speech model\. Echo hears with LFM until it is here\.$")
        self.assertFalse(refused.working)
        self.assertEqual(self.choice("audio.model").unavailable, "")  # it did not choose the model
        self.assertTrue(self.simple("echo-hears")["unavailable"].startswith("Could not install Eek Whisper."))
        with patch.object(dictation, "install_if_chosen") as again:
            api._optional_tool_changed("huggingface.token", "hf_new")
            api._optional_tool_changed("audio.language", "ro")
            again.assert_called_once_with()
        with patch.object(dictation.audio, "ensure_model", side_effect=self.files):
            dictation.install_if_chosen(wait=True)
        self.assertEqual(self.choice("voice.stt_backend").unavailable, "")

    def test_the_command_line_downloads_before_it_answers(self):
        out = io.StringIO()
        with patch.object(dictation.audio, "ensure_model", side_effect=httpx.ConnectError("offline")), \
                contextlib.redirect_stdout(out):
            cli_set("voice.stt_backend", dictation.BACKEND)
        self.assertIn("Could not download Eek Whisper from Hugging Face.", out.getvalue())
