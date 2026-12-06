import asyncio
import base64
import struct
import sys
import unittest
from unittest.mock import AsyncMock, patch

from imprint import voice_supertonic
from imprint.voice_memory import VoiceMemoryError


class SupertonicTests(unittest.IsolatedAsyncioTestCase):
    async def test_resampling_and_playback_chunks_preserve_duration(self):
        # A little more than two seconds at the model's 44.1 kHz.
        samples = struct.pack("<f", .125) * 89_082
        worker = voice_supertonic.SpeechWorker()
        with patch.object(worker, "synthesize", AsyncMock(return_value=voice_supertonic.pcm24k(samples))):
            events = [event async for event in worker.stream("Hello.", "echo", "en", 4)]
        self.assertEqual([len(base64.b64decode(event["data"])) for event in events], [48000, 48000, 960])
        self.assertTrue(all(event["sample_rate"] == 24000 and event["format"] == "pcm16" for event in events))

    async def test_cancel_reaps_the_child_during_a_phrase(self):
        worker = voice_supertonic.SpeechWorker()
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-u", "-c",
            "import sys, time; sys.stdin.readline(); print('started', file=sys.stderr); time.sleep(60)",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(worker.stop)
        worker.process = process
        task = asyncio.create_task(worker.synthesize("Hello.", "echo", "en", 4))
        self.assertEqual((await asyncio.wait_for(process.stderr.readline(), 10)).rstrip(), b"started")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 10)
        self.assertIsNone(worker.process)
        self.assertIsNotNone(process.returncode)

    async def test_missing_assets_are_actionable_and_do_not_launch_python(self):
        worker = voice_supertonic.SpeechWorker()
        with patch.object(voice_supertonic, "interpreter"), \
                patch.object(voice_supertonic, "verify_assets", side_effect=ValueError("asset missing")), \
                patch.object(asyncio, "create_subprocess_exec", new_callable=AsyncMock) as launch:
            with self.assertRaisesRegex(VoiceMemoryError, "asset missing.*setup"):
                await worker.synthesize("Hello.", "echo", "en", 4)
        launch.assert_not_awaited()
