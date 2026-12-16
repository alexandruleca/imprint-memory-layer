"""The optional speech recognizer takes only validated PCM and never downloads on a turn."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from imprint import dictation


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
